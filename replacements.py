"""Coordinator-only, explicitly confirmed replacement requests for playback warnings."""
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import urlsplit, urlencode

from artwork import base_url
import delivery
import playback
import subprocess


class Problem(ValueError):
    """Only these messages may cross the API boundary."""


def require(condition, message):
    if not condition:
        raise Problem(message)


def api(config, route, params=None, payload=None):
    # No redirects, proxy environment variables, query-string keys or client-provided routes.
    url=urlsplit(config['url'])
    cls=http.client.HTTPSConnection if url.scheme=='https' else http.client.HTTPConnection
    conn=cls(url.hostname,url.port,timeout=110 if route=='release' else 20)
    try:
        path=url.path+'/api/v3/'+route
        if params: path+='?'+urlencode(params)
        conn.request('POST' if payload else 'GET',path,json.dumps(payload) if payload else None,
                     {'X-Api-Key':config['key'],'Content-Type':'application/json'})
        response=conn.getresponse()
        require(response.status not in (401,403),'API key rejected. Check the key and server permissions.')
        require(200<=response.status<300,f'Server returned HTTP {response.status}. Check the base URL and server logs.')
        if payload: return
        data=response.read(32*1024*1024+1)
        require(len(data)<=32*1024*1024,'Server response exceeded 32 MB.')
        return json.loads(data)
    finally:
        conn.close()


def parts(path):
    return path.replace('\\','/').rstrip('/').casefold().split('/')


def manager_item(config,tv,path):
    # Container mount prefixes often differ. Require a unique matching library
    # directory and the complete relative file path inside it.
    local=parts(str(path))
    matches=[]
    for item in api(config,'series' if tv else 'movie'):
        folder=parts(item.get('path') or '')[-1]
        if folder and folder in local[:-1]:
            matches.append(item)
    if len(matches)>1:
        # Narrow down collisions (e.g. a show named after a root folder) by exact path suffix.
        exact=[]
        for item in matches:
            if tv:
                folder=parts(item.get('path') or '')[-1]
                # Series directory is either the parent or grandparent (above Season N).
                if folder in local[-3:-1]:
                    exact.append(item)
            elif matches_path(path,item,item.get('movieFile') or {}):
                exact.append(item)
        if len(exact)==1:
            return exact[0]
    require(len(matches)==1,'No unique matching library folder. Check the connection and folder names.')
    return matches[0]


def matches_path(path,item,file):
    rel=file.get('relativePath')
    if not rel:return False
    suffix=[parts(item['path'])[-1]]+parts(rel)
    return parts(str(path))[-len(suffix):]==suffix


def resolve(config,tv,path):
    item=manager_item(config,tv,path)
    files=api(config,'episodefile',{'seriesId':item['id']}) if tv else [item.get('movieFile') or {}]
    found=[f for f in files if matches_path(path,item,f)]
    require(len(found)==1,'File path does not match. Refresh the title in the media manager and try again.')
    f=found[0]
    title=item['title']
    if tv:
        episodes=[e for e in api(config,'episode',{'seriesId':item['id']}) if e.get('episodeFileId')==f['id']]
        require(len(episodes)==1,'Only single-episode files with an exact match can be replaced.')
        e=episodes[0]
        title+=f" · S{e['seasonNumber']:02}E{e['episodeNumber']:02}"
        query={'episodeId':e['id']}
    else:
        e=None
        title+=f" ({item['year']})"
        query={'movieId':item['id']}
    return item['id'],f,e,query,title


def normalized(name):
    return re.sub(r'[\W_]+','',name.casefold())


def episode_number(path):
    """Only match a single, explicit episode. Reject ranges and multi-episode files."""
    stem=path.stem.replace('_',' ')
    codes=list(re.finditer(r'(?i)\b(?:s(\d{1,3})e|(\d{1,2})x)(\d{1,4})\b',stem))
    if not codes:
        season=re.fullmatch(r'(?i)(?:season|series|s)[ ._-]*(\d+)',path.parent.name)
        numbers=re.findall(r'(?i)\bep(?:isode)?[ .-]*(\d{1,4})\b',stem)
        if season and len(numbers)==1 and not re.search(r'\d\s*-\s*\d+\b',stem):
            return int(season[1]),int(numbers[0])
    if len(codes)!=1:return None
    code=codes[0]
    if re.match(r'(?i)(?:[ ._-]+E\d+|\s*-\s*\d+\b)',stem[code.end():]):return None
    return int(code[1] or code[2]),int(code[3])


def manager_file(config,tv,old,episode):
    from worker import EXT
    item=manager_item(config,tv,old)
    if tv:
        episodes=api(config,'episode',{'seriesId':item['id']})
        ids=[e.get('episodeFileId') for e in episodes if (e['seasonNumber'],e['episodeNumber'])==episode]
        if len(ids)!=1 or not ids[0]:return None
        require(sum(e.get('episodeFileId')==ids[0] for e in episodes)==1,'Shared episode file.')
        file=api(config,'episodefile/'+str(ids[0]))
        require(file['id']==ids[0],'Episode file changed.')
    else:file=item.get('movieFile')
    if not file:return None
    path=old.with_name(file['relativePath'].replace('\\','/').split('/')[-1])
    if (matches_path(path,item,file) and path.suffix.lower() in EXT and not path.name.startswith('.')
            and not path.is_symlink() and path.is_file() and path.stat().st_size==file['size']):
        return path


def current_file(config,tv,old):
    """Resolve a renamed file in the original directory, never a manager-supplied path."""
    from worker import EXT,SEASON_FOLDER,EPISODE_CODE,EPISODE_NUMBER
    episode=episode_number(old) if tv else None
    if config and (not tv or episode):
        try:
            path=manager_file(config,tv,old,episode)
            if path:return path
        except (ValueError,OSError,http.client.HTTPException,KeyError,TypeError,AttributeError):
            pass  # Manual imports can appear on disk before the manager knows about them.
    if not episode:return None
    def series(path):
        stem=path.stem.replace('_',' ')
        code=EPISODE_CODE.search(stem) or EPISODE_NUMBER.search(stem)
        return normalized(stem[:code.start()]) if code else ''
    season=SEASON_FOLDER.fullmatch(old.parent.name)
    matches=[p for p in old.parent.iterdir() if p.suffix.lower() in EXT and not p.name.startswith('.')
             and episode_number(p)==episode and (season or series(old) and series(p)==series(old))
             and not re.search(r'(?i)\b(?:sample|trailer|extras?)\b',p.stem.replace('_',' '))
             and not p.is_symlink() and p.is_file()]
    require(len(matches)<=1,'Multiple files match this episode. Check the season folder and rescan it.')
    return matches[0] if matches else None


# Only bypass an existing-file decision for an equivalent release. Never
# override a blocklist, language, size, seed, or other indexer rejection.
EXISTING=re.compile(r'^existing file (?:meets cutoff:|on disk (?:is of equal or higher (?:preference|revision):|meets (?:quality|custom format) cutoff:|has (?:a |an )?equal or higher custom format score:))',re.I)


def eligible(r,manager_id,f,episode,path):
    if not r.get('guid') or not r.get('indexerId') or not r.get('title') or r.get('temporarilyRejected'):
        return False
    if episode:
        if r.get('fullSeason') or r.get('mappedSeriesId')!=manager_id: return False
        numbers=r.get('mappedEpisodeNumbers') or r.get('episodeNumbers')
        season=r.get('mappedSeasonNumber')
        if season is None: season=r.get('seasonNumber')
        if len(r.get('episodeNumbers') or [])>1: return False
        if numbers!=[episode['episodeNumber']] or season!=episode['seasonNumber']: return False
    elif r.get('mappedMovieId')!=manager_id: return False
    names=[path.stem,f.get('sceneName') or '',Path(f.get('originalFilePath') or '').stem]
    if normalized(r['title']) in {normalized(n) for n in names}: return False
    reasons=r.get('rejections') or []
    if not reasons:
        return r.get('approved') is True and not r.get('rejected')
    if not all(EXISTING.match(reason) for reason in reasons): return False
    old,new=f['quality'],r['quality']
    if old['quality']['id']!=new['quality']['id']: return False
    def revision(q):
        rev=q.get('revision') or {}
        return (rev.get('real',0),rev.get('version',1))
    return revision(new)>=revision(old) and r.get('customFormatScore',0)>=f.get('customFormatScore',0)


def source_kind(title,record=None):
    info=(record or {}).get('quality',{}).get('quality',{})
    for value in (info.get('name',''),title,info.get('source','')):
        for label,pattern in [('WEB-DL',r'web[ ._-]?dl'),('WEBRip',r'web[ ._-]?rip'),
                              ('HDTV',r'hdtv|television'),('Blu-ray',r'blu[ ._-]?ray|bdremux'),
                              ('DVD',r'dvd'),('WEB',r'web')]:
            if re.search(r'(?i)(?<![a-z])(?:'+pattern+r')(?![a-z])',value or ''):
                return label
    return 'Unknown'


def source_rank(old,new):
    if 'Unknown' in (old,new): return 1
    web=('WEB','WEB-DL','WEBRip')
    return 2 if old==new or (old in web and new in web) else 0


def imported_file(config,request,old):
    """Look up the manager's imported file. Resolve only a basename in the original directory."""
    from worker import EXT
    tv=request['service']=='Sonarr'
    target=request.get('target')
    if target:
        if tv:
            episode=api(config,'episode/'+str(target['episodeId']))
            file_id=episode.get('episodeFileId')
            if not file_id or file_id==target['oldId']: return None
            f=api(config,'episodefile/'+str(file_id))
        else:
            f=api(config,'movie/'+str(target['movieId'])).get('movieFile') or {}
            if not f or f['id']==target['oldId']: return None
    else:
        # Older requests predate stored manager IDs. Require an exact release match.
        parents=parts(str(old))[:-1]
        matches=[]
        for item in api(config,'series' if tv else 'movie'):
            if parts(item['path'])[-1] not in parents: continue
            files=api(config,'episodefile',{'seriesId':item['id']}) if tv else [item.get('movieFile') or {}]
            for candidate in files:
                titles=[candidate.get('sceneName') or '',Path(candidate.get('relativePath','')).stem]
                if normalized(request['title']) in {normalized(t) for t in titles}: matches.append(candidate)
        if len(matches)!=1: return None
        f=matches[0]
    filename=f['relativePath'].replace('\\','/').split('/')[-1]
    require(Path(filename).suffix.lower() in EXT,'Unsupported import format.')
    path=old.with_name(filename)
    if not path.is_file() or path.stat().st_size!=f['size']: return None
    _,current,episode,query,_=resolve(config,tv,path)
    require(current['id']==f['id'] and (not target or all(target[k]==v for k,v in query.items())),
            'Import does not match the selected title.')
    return path,source_kind(filename,current)


def preserve(path,backup,signature):
    delivery.require_directory(backup.parent,True)
    require(not os.path.lexists(backup),'A safety copy already exists. Check the archive before retrying.')
    stage=backup.with_name('.review-'+secrets.token_hex(12)+'.partial')
    with stage.open('x+b') as stream:
        try:
            delivery.copy_checked(path,stream,None)
            require(delivery.matches(path,signature),'The encode changed while copying.')
            delivery.install_new(stage,backup)
            delivery.sync_directory(backup.parent)
        finally:
            stage.unlink(missing_ok=True)


PENDING_IMPORT=('Requested','Waiting for import','Verifying','Retrying import check')


class Replacements:
    def __init__(self,folder):
        self.file=folder/'integrations.json'
        self.config={}
        if self.file.is_file():
            try:
                self.config=json.loads(self.file.read_text())
            except (OSError,ValueError):
                try:self.file.replace(self.file.with_suffix('.corrupt'))
                except OSError:pass
        self.lock=threading.Lock()
        self.offers={}
        self.wake=threading.Event()

    def public(self):
        return {name:c['url'] for name,c in self.config.items()}

    def settings(self,b):
        name=b['service']
        require(name in ('Sonarr','Radarr'),'Unknown service.')
        updated=self.config.copy()
        if b['action']=='disconnect':
            updated.pop(name,None)
        else:
            try: url=base_url(b['url'])
            except ValueError: raise Problem('Enter the server base URL without credentials or query parameters.')
            old=self.config.get(name,{})
            key=b['key'].strip() or (old.get('key') if url==old.get('url') else None)
            require(key and re.fullmatch(r'[a-zA-Z0-9_-]{8,128}',key),'Enter an API key for this server address.')
            config=dict(url=url,key=key)
            status=api(config,'system/status')
            require(status.get('appName','').casefold()==name.lower(),f'This server did not identify itself as {name}.')
            if b['action']=='test': return dict(message=f"{name} {status['version']} connected.")
            updated[name]=config
        tmp=self.file.with_suffix('.'+secrets.token_hex(8))
        with os.fdopen(os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w') as stream:
            json.dump(updated,stream)
        tmp.replace(self.file)
        self.config=updated
        self.offers.clear()
        return dict(connections=self.public(),message=name+(' disconnected.' if name not in updated else ' connected.'))

    def request(self,lab,b):
        require(self.lock.acquire(blocking=False),'Another media manager request is in progress.')
        try:
            if b['action'] in ('save','test','disconnect'): return self.settings(b)
            return self.replace(lab,b)
        except Problem: raise
        except (OSError,http.client.HTTPException,ValueError,KeyError,TypeError,AttributeError,RuntimeError):
            raise Problem('Could not verify the connection, response or files. Check the server URL, media paths and archive permissions.') from None
        finally:
            self.lock.release()

    def replace(self,lab,b):
        from worker import media_path,media_root,stamp
        with lab.lock:
            h=next((x for x in lab.history if x['job']==b['job']),None)
            require(h and (h.get('playback',{}).get('windows') or h.get('healthReview') and h.get('audioIssue')) and (h.get('healthReview') or
                    h['status']=='Completed' and ' · Original archived at ' in h['detail']),'Select a completed replacement with playback warnings.')
            previous=h.get('replacement')
            if b['action']=='recheck':
                require(previous and previous.get('result',{}).get('incomplete') and previous['status']!='Verifying',
                        'Select an incomplete replacement check.')
                require(lab.checking_playback!=h['job'],'Wait for the original check to finish.')
                h.pop('cleared',None)
                previous['status']='Verifying'
                lab.save()
                self.wake.set()
                return dict(message='Rechecking the imported file. No download requested.')
            if b['action']=='verify':
                require(previous and not previous.get('result') and previous['status']!='Verifying','No pending replacement to check.')
                h.pop('cleared',None)
                previous.update(status='Requested',deadline=time.time()+86400)
                lab.save()
                self.wake.set()
                return dict(message='Checking the media manager for an import.')
            require(not previous or previous.get('result') and previous['status']!='Verifying',
                    'Wait for verification before requesting another release.')
            m=lab.items[str(h['id'])]
            tv=m['type']=='TV'
            name='Sonarr' if tv else 'Radarr'
            require(name in self.config,f'Connect {name} under Settings → Media integrations first.')
            config=self.config[name]
            path=media_path(m).with_suffix('.mkv')
            root=Path(lab.destination['archive'])
            if h.get('healthReview'):
                path=media_path(m)
                require(path.suffix.lower()=='.mkv','Health replacements currently require MKV files.')
                archive=root/path.name
            else:archive=lab.archived_path(h,m,root)
            backup=archive.with_name('shrinkarr-'+h['job']+'-pre-replacement.mkv')
            require(str(path)==h['detail'].rsplit(' · Original archived at ',1)[0],'Unexpected output path.')
            if previous:
                path=path.with_name(previous['result']['file'])
                backup=archive.with_name('shrinkarr-'+h['job']+'-'+str(len(h.get('priorReplacements',[]))+2)+'-pre-replacement.mkv')
        signature=stamp(path,media_root(m))[:4]
        if h.get('healthReview') and not previous: require(signature==m['signature'][:4],'File changed. Scan again.')
        require((signature==previous['result']['signature'] if previous else signature[2]==round(h['out']*1e9)),'The library file has changed. Refresh the library.')
        manager_id,f,episode,query,title=resolve(config,tv,path)
        identity=(name,manager_id,f['id'],query,signature,str(backup))
        if b['action']=='search':
            rows=api(config,'release',query)
            self.offers={k:v for k,v in self.offers.items() if v[0]>time.monotonic() and v[1]!=h['job']}
            choices=[]
            source=previous['result']['source'] if previous else source_kind(archive.name,f)
            avoid={normalized(archive.stem)}
            for past in h.get('priorReplacements',[])+([previous] if previous else []):
                avoid.add(normalized(past['title']))
            def rank(r):
                new=source_kind(r['title'],r)
                return (playback.description_hint(r['title']),source_rank(source,new),
                        0 if source=='HDTV' and new=='WEB-DL' else 1,r.get('releaseWeight',0))
            for r in sorted(rows,key=rank):
                if normalized(r['title']) in avoid: continue
                if not eligible(r,manager_id,f,episode,path): continue
                token=secrets.token_hex(16)
                payload=dict(query,guid=r['guid'],indexerId=r['indexerId'])
                self.offers[token]=(time.monotonic()+300,h['job'],identity,payload,r['title'])
                hint,priority,*_=rank(r)
                choices.append(dict(source=source_kind(r['title'],r),diverse=priority==0,descriptive=hint,token=token,title=r['title'],size=r.get('size',0),
                                quality=r['quality']['quality']['name'],equivalent=bool(r.get('rejections'))))
                if len(choices)==10: break
            return dict(source=source,service=name,title=title,choices=choices,backup=str(backup),size=signature[2])
        require(b['action']=='grab' and b.get('confirm') is True,'Confirm the selected release.')
        offer=self.offers.pop(b['token'],None)
        require(offer and offer[0]>time.monotonic() and offer[1:3]==(h['job'],identity),
                'The result expired or the file changed. Search again.')
        def ready():
            require(any(x is h for x in lab.history) and not lab.scan_info['running'] and
                    not any(media_path(lab.items[str(i)]).with_suffix('.mkv')==path
                            for i in lab.settings['queue']+[a['id'] for a in lab.jobs()]),
                    'Wait for scanning to finish and remove this file from the queue.')
        with lab.lock: ready()
        preserve(path,backup,signature)
        require(delivery.matches(path,signature),'The encode changed. Check the safety copy before continuing.')
        with lab.lock:
            ready()
            if hasattr(lab,'studio'):
                lab.studio.data.setdefault('backups',[]).append(str(backup))
                lab.studio.save()
            if previous: h.setdefault('priorReplacements',[]).append(previous)
            h.pop('cleared',None)
            h['replacement']=dict(target=dict(query,oldId=f['id']),deadline=time.time()+86400,service=name,title=offer[4],backup=str(backup),status='Check download client')
            lab.save()
        try:
            api(config,'release',payload=offer[3])
        except (Problem,OSError,http.client.HTTPException):
            raise Problem(f'Could not confirm the request. Check {name} activity. The safety copy was retained.') from None
        with lab.lock:
            h.pop('cleared',None)
            h['replacement']['status']='Requested'
            lab.save()
        self.wake.set()
        return dict(message=f'Request sent to {name}. Check Activity there for download and import progress.')

    def monitor(self,lab):
        # One low-priority verification at a time, without holding the queue lock during I/O.
        next_audio=0
        while True:
            self.wake.clear()
            with lab.lock:
                pending=[h for h in lab.history if h.get('replacement',{}).get('status') in
                         PENDING_IMPORT]
            for h in pending:
                self.verify(lab,h)
            if time.monotonic()>=next_audio:
                lab.studio.watch_audio()
                next_audio=time.monotonic()+60
            self.wake.wait(60)

    def verify(self,lab,h):
        from worker import media_root,media_path,stamp,probe
        request=h['replacement']
        prior_result=request.get('result')
        def update(status,result=None,filename=None):
            with lab.lock:
                if not any(x is h for x in lab.history) or h['replacement'] is not request:
                    return
                if result is not None:
                    request['result']=result
                    issue=result['identical'] or result.get('audioStatus') in playback.AUDIO_ISSUES or any(w['kinds'] for w in result['windows'])
                    lab.events.emit('Warning' if issue or result['incomplete'] else 'Info','Queue',
                                    f"Replacement · {status} · {request['title']}"[:210])
                elif status==request['status'] and filename==request.get('importedFile'): return
                if filename: request['importedFile']=filename
                else: request.pop('importedFile',None)
                request['status']=status
                lab.save()
        def inspect(path):
            # A metadata finding has no corruption timestamp. Check the
            # imported tracks independently of any actual decoder warnings.
            audio=None
            audio_review=h.get('audioIssue') or (prior_result or {}).get('audioStatus')
            if audio_review or not prior_result and lab.studio.data.get('audioGuard',True):
                try:status=probe(path)[1]['audioStatus']
                except (ValueError,KeyError,OSError,subprocess.SubprocessError):status='unknown'
                if audio_review or status in playback.AUDIO_ISSUES:audio=status
            windows,partial=playback.check_windows(path,h) if h['playback']['windows'] else ([],False)
            return dict(windows=windows,incomplete=partial or audio in ('possible','unknown','preferred'),audioStatus=audio)
        def finish(result):
            issue=any(w['kinds'] for w in result['windows'])
            problem={'only':'Descriptive audio only','missing':'No audio track','preferred':'No standard English audio detected',
                     'possible':'Possible descriptive audio','unknown':'Audio type unconfirmed'}.get(result.get('audioStatus'))
            status=('Playback errors detected' if issue else problem or ('Check incomplete' if result['incomplete'] else
                    'Identical audio' if result['identical'] else 'Standard English audio detected' if result.get('audioStatus')=='standard'
                    else 'No errors detected at checked times'))
            update(status,result)
            if h.get('healthReview') and h.get('audioIssue'):
                try:
                    lab.studio.recheck_audio(str(h['id']),imported=path,expected=before)
                except (ValueError,OSError,RuntimeError,TypeError,KeyError,IndexError,subprocess.SubprocessError):
                    # The import verdict stands even if the catalog is busy or already refreshed.
                    # The background check can retry after a scan or queue job finishes.
                    pass
        try:
            if prior_result:
                # Reuse fingerprints only while the imported file is unchanged.
                with lab.lock:
                    m=lab.items[str(h['id'])]
                    path=media_path(m).with_name(prior_result['file'])
                    media=media_root(m)
                before=stamp(path,media)
                require(before[:4]==prior_result['signature'],'Import changed.')
                checks=inspect(path)
                require(before==stamp(path,media),'Import changed.')
                return finish(dict(prior_result,**checks))
            with lab.lock:
                config=self.config.get(request['service'])
                if not config: return update('Connection required')
                if time.time()>request.setdefault('deadline',time.time()+86400): return update('Import not confirmed')
                m=lab.items[str(h['id'])]
                old=media_path(m).with_suffix('.mkv')
                root=Path(lab.destination['archive'])
                original=Path(request['backup']) if h.get('healthReview') else lab.archived_path(h,m,root)
            found=imported_file(config,request,old)
            if not found: return update('Waiting for import')
            path,source=found
            before=stamp(path,media_root(m))
            update('Verifying',filename=path.name)
            checks=inspect(path)
            def digest(file):
                try: return playback.audio_digest(file)
                except (OSError,subprocess.TimeoutExpired): return None
            new=digest(path)
            try:
                saved=stamp(original,root,storage=True)
                prior=digest(original) if saved[2]==round(m['size']*1e9) else None
                if saved!=stamp(original,root,storage=True): prior=None
            except (ValueError,OSError):
                prior=None
            require(before==stamp(path,media_root(m)),'Import changed.')
            same=bool(new and prior and new==prior)
            finish(dict(file=path.name,signature=before[:4],source=source,originalHash=prior,
                        importedHash=new,identical=same,**checks))
        except (Problem,OSError,http.client.HTTPException,ValueError,TypeError,AttributeError,
                KeyError,RuntimeError,subprocess.SubprocessError):
            update('Recheck failed' if prior_result else 'Retrying import check')
