"""Read-only distributed diagnostics and explicit, opt-in queue scheduling."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import copy
import json
import math
import os
import sqlite3
from contextlib import closing
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

import encoders
from health import Health, DEPTHS, merge_result
import playback
import replacements
import worker as w

DEFAULTS=dict(enabled=False,scan=False,enqueue=False,start=False,health=False,folder='',
              begin=1,end=6,age=24,bitrate=6000,height=1080,savings=30,kind='All',profile=-1)
SCORE=shutil.which('ffmpeg-vmaf') or 'ffmpeg'


def window(c,now):
    """Return the start date of this local window, including after midnight."""
    a,b=c['begin'],c['end']
    if (now.hour-a)%24 < (b-a)%24:
        return str((now-timedelta(days=int(now.hour<a))).date())


def task_command(spec,src,args,seconds):
    if spec['task']=='health':
        depth=spec.get('depth','deep')
        w.check(depth in DEPTHS)
        return ['nice','-n','19',sys.executable,'-E','-s',str(w.ROOT/'studio.py'),str(src),depth]
    at=spec['offset']
    w.check(spec['task']=='sample' and type(at) is int and 0<=at<=seconds-6)
    p=spec['profile']
    return ['nice','-n','10',sys.executable,'-E','-s',str(w.ROOT/'encoders.py'),
            p['encoder'],args[18],str(src),'result.mkv',str(p['rf']),'0','preview',str(at),'6',str(p['height'])]


def score(src,sample,at,d,m):
    # Measure the actual encode, before making a browser-compatible proxy.
    factor=min(1,1920/m['width'],1080/m['height'])
    norm=f"setpts=PTS-STARTPTS,scale={int(m['width']*factor/2)*2}:{int(m['height']*factor/2)*2}:flags=lanczos,setsar=1,format=yuv420p"
    graph=f'[0:V:0]{norm}[ref];[1:V:0]{norm}[dist];[dist][ref]libvmaf=log_fmt=json:log_path=score.json:n_threads=2:shortest=1'
    subprocess.run([SCORE,'-nostdin','-v','error','-ss',str(at),'-t','6','-protocol_whitelist','file','-i',str(src),
                    '-protocol_whitelist','file','-i',str(sample),'-filter_complex',graph,'-an','-f','null','-'],
                   cwd=d,check=True,timeout=180)
    values=[f['metrics']['vmaf'] for f in json.loads((d/'score.json').read_text())['frames']]
    w.check(len(values)>=6 and all(map(math.isfinite,values)),'No valid VMAF scores.')
    return [round(sum(part)/len(part),2) for i in range(6)
            for part in [values[i*len(values)//6:(i+1)*len(values)//6]]]


def proxy(sources,out):
    cmd=['ffmpeg','-nostdin','-v','error']
    for path,at in sources:
        cmd+=['-ss',str(at),'-t','6','-protocol_whitelist','file','-i',str(path)]
    parts=''.join(f'[{i}:V:0]setpts=PTS-STARTPTS,scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1[v{i}];' for i in range(len(sources)))
    parts+=''.join(f'[v{i}]' for i in range(len(sources)))+f'concat=n={len(sources)}:v=1:a=0'
    subprocess.run(cmd+['-filter_complex',parts,'-an','-c:v','libvpx-vp9','-deadline','realtime','-cpu-used','5',
                        '-threads','3','-crf','15','-b:v','0','-pix_fmt','yuv420p',str(out)],timeout=240,check=True)


def checked_file(m):
    src=w.media_path(m)
    w.check(w.stamp(src,w.media_root(m))==m['signature'],'File changed. Scan the folder again.')
    return src


def validate_report(data):
    windows=data.get('windows',[])
    w.check(isinstance(windows,list) and len(windows)<=34)
    for v in windows:
        w.check(v['kind'] in ('timing','audio','video','media','short video','no audio'))
        for key in ('start','end'):
            x=v[key]
            w.check(x is None or type(x) in (float,int) and 0<=x<1e8)
    return [dict(kind=v['kind'],start=v['start'],end=v['end']) for v in windows]


class Studio(Health):
    def __init__(self,lab,ledger):
        self.lab=lab
        self.ledger=ledger if ledger is not None else {}
        if ledger is None:
            for h in lab.history:
                if h['status']=='Completed' and not h.get('preview'):self.record(h)
        self.file=w.LAB/'studio.json'
        self.data=dict(config=DEFAULTS.copy(),runs=[])
        if self.file.exists():
            try:
                self.data=json.loads(self.file.read_text())
            except (OSError,ValueError):
                try:self.file.replace(self.file.with_suffix('.corrupt'))
                except OSError:pass
                lab.events.emit('Error','App','Saved studio state was unreadable and backed up. Starting fresh.')
        # A large scan should write one small record per file instead of
        # rewriting the reports for the entire library after every decode.
        self.db=w.LAB/'health.sqlite'
        self.checks={}
        self.previews={}
        self.audio_cursor=0
        # Old indexes lack track data. Mark explicit release names for review
        # until the next scan reads the streams, without opening the NAS at boot.
        self.audio_hints={k for k,m in lab.items.items() if 'audioStatus' not in m and
                          playback.description_hint(Path(m['path']).name)}
        if self.db.exists() and self.db.stat().st_size:
            with closing(sqlite3.connect(self.db)) as db:
                self.checks={k:json.loads(v) for k,v in db.execute('SELECT id, report FROM checks')}
        self.active={}
        self.init_health()
        for h in lab.history:
            for r in h.get('priorReplacements',[])+[h.get('replacement')]:
                if r and r.get('backup') and r['backup'] not in self.data.setdefault('backups',[]):
                    self.data['backups'].append(r['backup'])
        self.bench=None
        self.clips={}
        self.expires=0
        self.batch=None
        self.auto_ids=set()
        self.vmaf=None
        self.cache=w.folder(w.LAB/'comparisons')
        for entry in self.cache.glob('*.webm'):
            if w.JOB_ID.fullmatch(entry.stem): entry.unlink()

    def save(self):
        tmp=self.file.with_name('studio-'+secrets.token_hex(8)+'.tmp')
        try:
            with os.fdopen(os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w') as f:
                f.write(json.dumps(self.data,allow_nan=False))
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(self.file)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise

    def record(self,h):
        m=self.lab.items.get(str(h['id']))
        if not m:return
        _,sep,archive=h.get('detail','').rpartition(' · Original archived at ')
        self.ledger[h['job']]=dict(id=m['id'],title=m.get('title','Unknown'),kind=m.get('type','Movie'),
            worker=h.get('machine') or 'Coordinator',encoder=(h.get('profile') or {}).get('encoder','Unknown'),
            at=h['at'],seconds=h.get('duration',0),source=m['size'],output=h.get('out') or 0,archive=archive if sep else '')

    def analytics(self):
        with self.lab.lock:
            rows=list(self.ledger.values())
            backups=list(self.data.get('backups',[]))
            c=self.lab.settings
            skip=set(c['keep']+c['queue']+[a['id'] for a in self.lab.jobs()])|{r['id'] for r in rows}
            projected=sum(self.estimate(m)[0] for m in self.lab.items.values() if m['available'] and m['id'] not in skip)
            overall=self.lab.overall.copy()
        daily={}
        groups={k:{} for k in ('worker','encoder','kind','title')}
        archive=copies=retained=unknown=0
        def size(path):
            nonlocal unknown
            try:return Path(path).stat().st_size/1e9
            except FileNotFoundError:return 0
            except OSError:
                unknown+=1
                return 0
        for r in rows:
            gain=r['source']-r['output']
            day=str(datetime.fromtimestamp(r['at']/1000).date())
            daily[day]=daily.get(day,0)+gain
            for key,group in groups.items():
                bucket=group.setdefault(r[key],dict(count=0,gb=0,seconds=0))
                bucket['count']+=1
                bucket['gb']+=gain
                bucket['seconds']+=r['seconds'] or 0
            if r['archive']:archive+=size(r['archive'])
            else:retained+=r['source']
        for path in set(backups):copies+=size(path)
        return dict(overall=overall,daily=daily,groups={k:sorted(v.items(),key=lambda x:-x[1]['gb'])[:20] for k,v in groups.items()},
                    archive=archive,copies=copies,retained=retained,unknown=unknown,tracked=len(rows),projected=projected,
                    net=sum(daily.values())-archive-copies-retained)

    def nodes(self,m,kind):
        lab=self.lab
        if lab.pool.config['local'] and (kind in encoders.CPU or lab.hardware.get(kind,{}).get('available')):
            yield ''
        for wid in lab.pool.eligible(kind,w.media_path(m)):
            if lab.pool.live[wid].get('studio'):yield wid

    def reserve(self,wid,m,task,p,index):
        a=dict(worker=wid,machine=self.lab.pool.workers[wid]['name'] if wid else w.NAME,
               id=m['id'],job=secrets.token_hex(8),cancelled=False,paused=False,task=task,profile=p,index=index)
        self.active[wid]=a
        if task=='health' and wid not in self.health_workers:
            since=self.run['seconds'] if self.run else 0
            self.health_workers[wid]=dict(worker=a['machine'],speeds=deque(maxlen=16),
                                          completed=deque(),since=since,sampled=since)
        return a

    def execute(self,a,m,out,offset=0):
        src=checked_file(m)
        p=a['profile']
        spec=dict(task=a['task'],profile=p,index=a['index'],minimum=0,tune=False,scope='file',offset=offset)
        def progress(line):
            if line.startswith('health-speed '):
                try:rate=float(line.split()[1])
                except (ValueError,IndexError):return
                if 0<rate<100000:a['speed']=round(rate,2)
        if a['task']=='health':spec['depth']=a.get('depth','deep')
        if a['worker']:
            rc=self.lab.pool.run(a,src,out,spec,progress)
        else:
            args=w.engine_args(src,p,a['index'],False,0,m['min']*60,False,True,0,'file',self.lab.hardware)
            cmd=task_command(spec,src,args,m['min']*60)
            with subprocess.Popen(cmd,cwd=out.parent,start_new_session=True,text=True,
                                  stdout=subprocess.PIPE if a['task']=='health' else subprocess.DEVNULL) as proc:
                if proc.stdout:
                    def read_speed():
                        for line in proc.stdout:progress(line)
                    threading.Thread(target=read_speed,daemon=True).start()
                deadline=time.monotonic()+(3700 if a['task']=='health' else 300)
                while proc.poll() is None:
                    if a['cancelled'] or time.monotonic()>deadline:
                        try:os.killpg(proc.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                        break
                    time.sleep(.15)
                rc=proc.wait()
        w.check(not rc and not a['cancelled'],'Worker could not finish this sample or decode.')
        checked_file(m)

    def sample(self,m,run,a):
        p=a['profile']
        timeline=[]
        total=0
        spent=0
        paths=[]
        with tempfile.TemporaryDirectory(dir=w.JOBS) as temp:
            d=Path(temp)
            for at in run['offsets']:
                start=time.monotonic()
                out=d/'result.mkv'
                self.execute(a,m,out,at)
                spent+=time.monotonic()-start
                total+=out.stat().st_size
                timeline.extend(score(w.media_path(m),out,at,d,m))
                paths.append((out.rename(d/f'clip{len(paths)}.mkv'),0))
                with self.lab.lock:run['done']+=1
            key=secrets.token_hex(8)
            proxy(paths,self.cache/(key+'.webm'))
        return dict(profile=p,worker=a['machine'],kbps=round(total*8/len(timeline)/1000),
                    score=round(sum(timeline)/len(timeline),2),timeline=timeline,clip=key,seconds=round(spent,1))

    def benchmark(self,m,run,plans):
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                while plans:
                    tasks=[]
                    with self.lab.lock:
                        for plan in plans[:]:
                            index,p=plan
                            wid=next((n for n in self.nodes(m,p['encoder']) if n not in self.active),None)
                            if wid is None:continue
                            a=self.reserve(wid,m,'sample',p,p.get('base',index))
                            tasks.append(pool.submit(self.sample,m,run,a))
                            plans.remove(plan)
                    w.check(tasks,'Compatible worker unavailable.')
                    try:
                        for task in tasks:
                            result=task.result()
                            with self.lab.lock:run['results'].append(result)
                    except Exception:
                        with self.lab.lock:
                            for a in self.active.values():a['cancelled']=True
                        raise
                    with self.lab.lock:self.active.clear()
            run['original']=secrets.token_hex(8)
            proxy([(checked_file(m),at) for at in run['offsets']],self.cache/(run['original']+'.webm'))
            with self.lab.lock:
                for key in [run['original']]+[row['clip'] for row in run['results']]:
                    self.clips[key]=self.cache/(key+'.webm')
                self.expires=time.monotonic()+3600
                self.data['runs']=[run,*self.data['runs'][:19]]
                self.save()
        except Exception as e:
            self.lab.events.emit('Error','Queue','Quality Lab failed. Check source, encoder and libvmaf support.')
            with self.lab.lock:
                self.message=str(e) if isinstance(e,ValueError) else 'Could not encode, score or prepare previews. Check FFmpeg and disk space.'
                self.discard()
        finally:
            with self.lab.lock:
                self.active.clear()
                self.bench=None

    def discard(self):
        self.clips.clear()
        for path in self.cache.glob('*.webm'):
            if w.JOB_ID.fullmatch(path.stem):path.unlink(missing_ok=True)

    def compare(self,b):
        w.check(self.vmaf,'Quality Lab requires FFmpeg with libvmaf on the coordinator.')
        w.check(not self.bench and not self.lab.running and not self.lab.jobs() and not self.active,'Pause health checks and wait for active jobs to finish.')
        m=self.lab.items[str(b['id'])]
        w.check(m['available'] and not m['hdr'] and m['min']*60>=6,'Choose an available SDR file at least 6 seconds long.')
        ids=b['profiles']
        w.check(type(ids) is list and 2<=len(ids)<=4 and len(set(ids))==len(ids),'Choose two to four different profiles.')
        profiles=self.lab.settings['profiles']
        plans=[]
        for i in ids:
            w.integer(i,0,len(profiles)-1)
            p=profiles[i].copy()
            w.check(list(self.nodes(m,p['encoder'])),'No compatible online node for '+p['name'])
            plans.append((i,p))
        last=int(m['min']*60)-6
        if b.get('at') is None:offsets=sorted({int(last*f) for f in (.15,.5,.85)})
        else:
            w.integer(b['at'],0,last)
            offsets=[b['at']]
        self.discard()
        self.message=''
        self.bench=dict(title=m['title']+' · '+m['subtitle'],at=int(time.time()*1000),offsets=offsets,
                        done=0,total=len(plans)*len(offsets),results=[])
        threading.Thread(target=self.benchmark,args=(m,self.bench,plans),daemon=True).start()

    def interrupt(self):
        w.check(not self.bench,'Wait for the Quality Lab comparison to finish.')
        for a in self.active.values():a['cancelled']=True

    def check_one(self,a,m):
        key=str(m['id'])
        result=dict(worker=a['machine'],depth=a.get('depth','deep'),at=int(time.time()*1000),windows=[])
        try:
            with tempfile.TemporaryDirectory(dir=w.JOBS) as d:
                out=Path(d)/'result.mkv'
                self.execute(a,m,out)
                w.check(out.stat().st_size<32768)
                report=json.loads(out.read_text())
                result.update(windows=validate_report(report),truncated=bool(report.get('truncated')))
                status=report.get('audioStatus')
                if status in (*playback.AUDIO_ISSUES,'standard','unknown'):
                    result['audioStatus']=status
        except Exception:
            result['error']='Check incomplete. Verify access or rescan the file.'
        with self.lab.lock:
            if self.run:self.advance_health()
            del self.active[a['worker']]
            if a['cancelled'] or a.get('lost'):
                if self.scanning:self.pending.appendleft(key)
            else:
                before=self.audio_issue(key)
                merged=merge_result(self.checks.get(key),result.copy())
                self.checks[key]=merged
                if self.run:self.health_result(a,m,result)
                if before!=self.audio_issue(key):
                    self.lab.catalog_rev=secrets.token_hex(8)
                    self.lab.rev=secrets.token_hex(8)
                self.store_report(key,merged)
                # Refill short checks immediately. dispatch still enforces the
                # scan limit, pause state, queue priority and worker eligibility.
                if a.get('depth')=='metadata':self.dispatch()

    def store_report(self,key,report):
        try:
            with closing(sqlite3.connect(self.db,timeout=1)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS checks (id TEXT PRIMARY KEY, report TEXT NOT NULL)')
                db.execute('INSERT OR REPLACE INTO checks VALUES (?,?)',(key,json.dumps(report)))
        except sqlite3.Error:
            self.lab.events.emit('Warning','Library','Could not save health results. Check coordinator storage.',throttle=True)

    def prune_checks(self,valid_keys):
        stale=[k for k in self.checks if k not in valid_keys]
        ignored=self.data.get('audioIgnored')
        if ignored:
            for k in [k for k in ignored if k not in valid_keys]:
                ignored.pop(k,None)
        if not stale:return
        for k in stale:
            self.checks.pop(k,None)
            self.audio_hints.discard(k)
        if self.db.exists() and self.db.stat().st_size:
            try:
                with closing(sqlite3.connect(self.db,timeout=1)) as db, db:
                    db.executemany('DELETE FROM checks WHERE id = ?',((k,) for k in stale))
            except sqlite3.Error:
                pass

    def dispatch(self):
        if not self.scanning:return
        self.advance_health()
        if self.run['plan']['depth']=='metadata':self.metadata_rates()
        self.run['busy']=False
        if self.paused or self.bench or self.lab.jobs() or self.lab.running or self.lab.scan_info['running']:return
        if not self.pending and not self.active:
            self.finish_health('Completed')
            return
        depth=self.run['plan']['depth']
        # Rotate past titles outside a worker's mount without repeatedly
        # walking the entire library while all nodes are occupied.
        pool=self.lab.pool
        seats=int(pool.config['local'])+sum(pool.online(k) and pool.live[k].get('studio',False)
                                          and (depth=='deep' or pool.live[k].get('healthModes',False))
                                          and v['enabled'] for k,v in pool.workers.items())
        limit=self.run['plan'].get('maxWorkers',0)
        if limit:seats=min(seats,limit)
        for _ in range(min(200,len(self.pending))):
            if len(self.active)>=seats:break
            key=self.pending.popleft()
            m=self.lab.items.get(key)
            if not m or not m['available'] or any(w.media_path(m).is_relative_to(p) for p in self.lab.storage_roots()):
                self.run['total']-=1
                continue
            wid=next((n for n in self.nodes(m,'x265') if n not in self.active and
                      (not n or depth=='deep' or pool.live[n].get('healthModes'))),None)
            if wid is None:
                self.pending.append(key)
                continue
            a=self.reserve(wid,m,'health',w.initial()['profiles'][0],0)
            self.run['busy']=True
            a.update(depth=depth,started=time.monotonic())
            threading.Thread(target=self.check_one,args=(a,m),daemon=True).start()

    def audio_tracks(self,key):
        # Older indexes and worker health reports only have the file verdict.
        # Read missing details on demand, outside the queue lock.
        with self.lab.lock:
            m=self.lab.items[key]
            w.check(m['available'] and self.audio_issue(key),'Audio finding no longer active.')
            if 'audioTracks' in m:return m['audioTracks']
        try:
            tracks=w.probe(checked_file(m))[1]['audioTracks']
            checked_file(m)
        except (OSError,subprocess.SubprocessError):
            raise ValueError('Could not read audio tracks. Check the source file.') from None
        with self.lab.lock:
            w.check(self.lab.items.get(key) is m,'Library changed. Refresh Library Health.')
            m['audioTracks']=tracks
        return tracks

    def review(self,b):
        with self.lab.lock:
            key=str(b['health'])
            m=self.lab.items[key]
            if b['index']!='audio':
                windows=self.checks[key]['windows']
                w.integer(b['index'],0,len(windows)-1)
                at=windows[b['index']]['start']
            else:
                w.check(self.audio_issue(key) not in (None,'missing'))
                token=b.get('preview')
                cancel=threading.Event()
                if token is not None:
                    w.check(isinstance(token,str) and 1<=len(token)<=64 and token not in self.previews)
                    self.previews[token]=cancel
        if b['index']!='audio':return playback.review_clip(checked_file(m),at or 0)
        try:
            tracks=self.audio_tracks(key)
            track=b.get('track',0)
            w.integer(track,0,len(tracks)-1)
            duration=m['min']*60
            start=b.get('start',min(30,int(duration/2)))
            w.integer(start,0,int(duration))
            return playback.review_clip(checked_file(m),min(start,max(0,int(duration)-20)),track=track,cancel=cancel)
        finally:
            if token is not None:
                with self.lab.lock:self.previews.pop(token,None)

    def validate(self,c):
        w.check(type(c) is dict and c.keys()==DEFAULTS.keys())
        for k in ('enabled','scan','enqueue','start','health'):w.check(type(c[k]) is bool)
        for k,lo,hi in [('begin',0,23),('end',0,23),('bitrate',0,1000000),('age',0,87600),
                        ('savings',0,100),('profile',-1,len(self.lab.settings['profiles'])-1)]:
            w.integer(c[k],lo,hi)
        w.check(c['begin']!=c['end'],'Choose a different end hour.')
        w.check(c['height'] in (0,720,1080,2160) and c['kind'] in ('All','TV','Movie'))
        w.check(not c['enabled'] or not c['start'] or c['enqueue'] and self.lab.destination['mode']=='copy',
                'Automatic start requires automatic queuing and copy mode.')
        w.check(c['folder'] in [str(w.MEDIA),*self.lab.recent] or c['folder'] and c['folder']==self.data['config']['folder'],
                'Choose a scanned folder.')
        if c['enabled']:w.directory(c['folder'])

    def estimate(self,m,index=-1):
        settings=self.lab.settings
        if index<0 or str(m['id']) in settings['choices'] or m['scope'] in settings['saved'] or settings['ranges'].get(str(m['id'])):
            index,p=w.plan(settings,m)
        else:p=settings['profiles'][index]
        rate=(p['min']+p['max'])/2+(p['audio'] if p.get('base',index)>=2 else 0)
        return max(0,m['size']-rate*m['min']*60/8e6),index

    def matches(self,c):
        lab=self.lab
        skip=set(lab.settings['keep']+lab.settings['queue']+[a['id'] for a in lab.jobs()])
        skip.update(r['id'] for r in self.ledger.values())
        skip.update(h['id'] for h in lab.history if h.get('replacement'))
        cutoff=(time.time()-c['age']*3600)*1e9
        storage=lab.storage_roots()
        for key,m in lab.items.items():
            if self.audio_issue(key) or (self.data.get('audioGuard',True) and m.get('meta')==2 and
                                         not self.audio_status(key) and key not in self.data.get('audioIgnored',{})):
                continue
            if (not m['available'] or m['id'] in skip or m['kbps']<c['bitrate'] or
                m['signature'][3]>cutoff or c['kind'] not in ('All',m['type']) or
                not w.media_path(m).is_relative_to(c['folder']) or
                any(w.media_path(m).is_relative_to(p) for p in storage)):continue
            if m['height']<c['height'] and m['width']<c['height']*16/9:continue
            gb,index=self.estimate(m,c['profile'])
            if gb>0 and gb*100>=m['size']*c['savings']:yield dict(id=m['id'],gb=gb,index=index)

    def stop_auto(self):
        if self.auto_ids:
            self.lab.pause_queue('The scheduled automation window ended.')
            self.lab.save()
            self.auto_ids.clear()
        if self.scheduled and self.scanning:
            self.finish_health('Window closed')
        self.batch=None

    def automate(self,now):
        lab=self.lab
        c=self.data['config']
        day=window(c,now) if c['enabled'] else None
        if not day:
            self.stop_auto()
            return
        if self.auto_ids and not lab.running:self.auto_ids.clear()
        if lab.jobs() or lab.scan_info['running'] or lab.preview or self.bench or self.active:return
        if self.data.get('last')!=day:
            self.data.update(last=day,status='Processing scheduled rules')
            self.save()
            self.validate(c)
            if c['scan']:
                lab.begin_scan(w.directory(c['folder']))
                self.batch=lab.scan_info
                return
        elif self.batch is not None:
            scan=self.batch
            self.batch=None
            w.check(scan is lab.scan_info and scan['message']=='Scan complete' and not scan['errors'],
                    'Scheduled scan incomplete. No files queued.')
        else:return
        if c['health'] and not self.scanning:self.health(scheduled=True)
        rows=list(self.matches(c)) if c['enqueue'] else []
        empty=not lab.settings['queue']
        if rows:
            settings=copy.deepcopy(lab.settings)
            for row in rows:
                settings['queue'].append(row['id'])
                if c['profile']>=0:settings['choices'][str(row['id'])]=row['index']
            w.validate(settings,lab.items,None,lab.settings)
            lab.settings=settings
            lab.save()
        self.data['status']=f"{day} · Added {len(rows)} files to the queue."
        self.save()
        if rows and empty and c['start'] and lab.destination['mode']=='copy':
            self.auto_ids={r['id'] for r in rows}
            lab.start_batch()

    def loop(self):
        try:
            self.vmaf=' libvmaf ' in subprocess.check_output([SCORE,'-hide_banner','-filters'],text=True,timeout=10)
        except (OSError,subprocess.SubprocessError):self.vmaf=False
        while True:
            time.sleep(1)
            with self.lab.lock:
                try:
                    if self.clips and time.monotonic()>self.expires:self.discard()
                    now=datetime.now()
                    self.automate(now)
                    self.tick_health(now)
                    if self.scanning:self.dispatch()
                except Exception as e:
                    self.stop_auto()
                    self.data['status']=str(e) if isinstance(e,ValueError) else 'Scheduled task failed. Check folders and profiles.'
                    self.lab.events.emit('Warning','Queue',self.data['status'],throttle=True)

    def audio_status(self,key):
        return self.checks.get(key,{}).get('audioStatus') or self.lab.items[key].get('audioStatus')

    def audio_issue(self,key):
        if not self.data.get('audioGuard',True) or key in self.data.get('audioIgnored',{}):return None
        status=self.audio_status(key)
        if status in playback.AUDIO_ISSUES:return status
        if not status and key in self.audio_hints:return 'possible'
        return None

    def recheck_audio(self,key,*,imported=None,expected=None,background=False):
        """Refresh just one finding. Never transfer a job or its approval to a new file."""
        lab=self.lab
        with lab.lock:
            m=lab.items.get(key)
            w.check(m and m['available'] and self.audio_issue(key),'Finding changed. Refresh Library Health.')
            old=w.media_path(m)
            root=w.media_root(m)
            tv=m['type']=='TV'
            config=lab.replacements.config.get('Sonarr' if tv else 'Radarr')
            w.check(not any(old.is_relative_to(p) for p in lab.storage_roots()),'File is in a storage folder.')
            if background:
                # A confirmed import may have arrived during a scan or while the job was in use.
                for h in lab.history:
                    if h['id']==m['id'] and h.get('healthReview'):
                        result=h.get('replacement',{}).get('result')
                        if result and result.get('file'):
                            imported=old.with_name(result['file'])
                            expected=result['signature']
                        break
        # Do not hold the coordinator lock over network reads or ffprobe.
        path=imported or old
        if not os.path.lexists(path):
            w.directory(str(old.parent))
            path=replacements.current_file(None if background else config,tv,old)
            w.check(path,'Replacement not found. Check the import or rescan the folder.')
            expected=None
        w.check(path.parent==old.parent and not any(c in path.name for c in '\r\n\t'),'Invalid replacement location.')
        signature=w.stamp(path,root)
        w.check(expected is None or expected==signature[:len(expected)],'Import changed. Try again.')
        changed=path!=old or signature!=m['signature']
        if background and (not changed or max(signature[3:])>time.time_ns()-60_000_000_000):return
        if changed:
            entry=w.media_entry(path,signature,root,m['type'])
        else:
            entry={**m,**w.audio_fields(w.probe(path)[1])}
            if entry['audioStatus'] not in playback.AUDIO_ISSUES:entry.pop('audioTracks',None)
        w.check(w.stamp(path,root)==signature and (path==old or not os.path.lexists(old)),
                'Both copies are present or the file changed. Check the folder and try again.')
        newkey=str(entry['id'])
        with lab.lock:
            w.check(lab.items.get(key) is m and m['available'] and self.audio_issue(key),
                    'Finding changed. Refresh Library Health.')
            w.check(not lab.scanner.locked(),'Wait for the library scan to finish and try again.')
            if changed:
                ids={entry['id'],m['id']}
                w.check(not ids.intersection(lab.settings['queue']) and
                        not any(a['id'] in ids for a in lab.jobs()+list(self.active.values())) and
                        not (lab.preview and lab.preview['id'] in ids),
                        'File is queued or in use. Finish or remove its job before rechecking.')
                w.check(not any(k!=key and v['available'] and w.media_path(v)==path and k!=newkey
                                for k,v in lab.items.items()),'Library changed. Rescan the folder.')
                # History and safety copies still reference the old identity.
                m['available']=False
                if self.run and key in self.pending:self.run['total']-=1
                self.pending=deque(k for k in self.pending if k!=key)
            if newkey==key and key in self.checks:
                self.checks[key]['audioStatus']=entry['audioStatus']
                self.store_report(key,self.checks[key])
            lab.items[newkey]=entry
            lab.by_scope={v['scope']:v for v in lab.items.values() if v['available']}
            lab.catalog_rev=secrets.token_hex(8)
            lab.save()
            status=entry['audioStatus']
            message={'standard':'Standard English audio detected','unknown':'Audio type unconfirmed. Listen to verify.'}
            lab.events.emit('Info','Library',f"Audio recheck · {message.get(status,'Still flagged')} · {path.name}"[:210])
            return dict(status=status,file=path.name,changed=changed)

    def watch_audio(self):
        """Catch manual imports without scanning whole libraries or polling external APIs."""
        with self.lab.lock:
            if self.lab.scanner.locked() or not self.data.get('audioGuard',True):return
            keys=[k for k,m in self.lab.items.items() if m['available'] and self.audio_issue(k)]
            if not keys:return
            start=self.audio_cursor%len(keys)
            batch=(keys[start:]+keys[:start])[:12]
            self.audio_cursor=start+len(batch)
        for key in batch:
            try:self.recheck_audio(key,background=True)
            except (ValueError,OSError,RuntimeError,KeyError,TypeError,IndexError,subprocess.SubprocessError):
                continue  # Keep missing, busy and ambiguous findings for the next pass.

    def health_job(self,key):
        m=self.lab.items[key]
        checked_file(m)
        report=self.checks.get(key,dict(at=int(time.time()*1000),worker='Library scan',windows=[]))
        audio=self.audio_issue(key)
        w.check(report['windows'] or audio,'No playback issue to review.')
        for h in self.lab.history:
            if h.get('healthReview') and h['id']==m['id']:
                if not h.get('replacement'):
                    h.update(audioIssue=audio,playback=dict(windows=report['windows']))
                    self.lab.save()
                return h['job']
        h=dict(healthReview=True,job=secrets.token_hex(8),id=m['id'],at=report['at'],status='Health review',
               detail=str(w.media_path(m)),profile=w.plan(self.lab.settings,m)[1],machine=report['worker'],
               audioIssue=audio,playback=dict(windows=report['windows']),log=[],rounds=[],duration=0,out=m['size'])
        self.lab.history.insert(0,h)
        self.lab.save()
        return h['job']

    def request(self,b):
        action=b['action']
        if action=='analytics':return self.analytics()
        if action=='audioTracks':return dict(tracks=self.audio_tracks(str(b['id'])))
        if action=='recheckAudio':
            try:return self.recheck_audio(str(b['id']))
            except (OSError,RuntimeError,KeyError,TypeError,IndexError,subprocess.SubprocessError):
                raise ValueError('Unable to read the file. Check the folder and try again.') from None
        with self.lab.lock:
            if action=='cancelReview':
                event=self.previews.get(b['preview'])
                if event:event.set()
                return dict(ok=True)
            if action in ('config','dry','save'):
                if action!='config':
                    c=b['config']
                    self.validate(c)
                    if action=='dry':
                        rows=list(self.matches(c))
                        return dict(rows=rows[:100],count=len(rows),gb=sum(r['gb'] for r in rows))
                    w.check(not c['health'] or self.data['config']['health'],'Schedule checks in Library Health.')
                    self.stop_auto()
                    self.data['config']=c.copy()
                    self.save()
                return dict(config=self.data['config'],status=self.data.get('status','No scheduled runs yet.'))
            if action=='healthJob':return dict(job=self.health_job(str(b['id'])))
            if action in ('audioGuard','ignoreAudio','restoreAudio'):
                if action=='audioGuard':
                    w.check(type(b['enabled']) is bool)
                    self.data['audioGuard']=b['enabled']
                elif action=='ignoreAudio':
                    key=str(b['id'])
                    w.check(self.audio_issue(key),'Warning no longer active.')
                    self.data.setdefault('audioIgnored',{})[key]=True
                else:self.data.pop('audioIgnored',None)
                self.save()
                self.lab.catalog_rev=secrets.token_hex(8)
                self.lab.rev=secrets.token_hex(8)
                return dict(ok=True)
            if action in ('check','cancel','health','pauseHealth','queueHealth','removeHealth','healthPlan','healthSchedule'):
                response=self.health_action(action,b)
                if response is not None:return response
                checks=self.checks
                keys=[k for k,m in self.lab.items.items() if m['available']]
                done=[k for k in keys if k in checks]
                audio={k:s for k in keys if (s:=self.audio_issue(k))}
                issues=list(audio)+[k for k in done if k not in audio and (checks[k].get('error') or checks[k]['windows'])]
                total_issues=len(issues)
                if b.get('audioOnly'):issues=list(audio)
                offset=b.get('offset',0)
                w.integer(offset,0,10**8)
                return dict(**self.health_info(),total=len(keys),checked=len(done),issues=len(issues),
                            allIssues=total_issues,
                            folders=self.folders()[1] if b.get('folders') else None,
                            needsUpdate=sum(self.lab.pool.online(k) and not v.get('healthModes') for k,v in self.lab.pool.live.items()),
                            audioGuard=self.data.get('audioGuard',True),audioCount=len(audio),
                            audioIgnored=len(self.data.get('audioIgnored',{})),
                            unprobed=sum(not self.audio_status(k) for k in keys),
                            rows=[dict(id=k,audioIssue=audio.get(k),tracks=self.lab.items[k].get('audioTracks'),
                                       **checks.get(k,dict(windows=[]))) for k in issues[offset:offset+50]])
            if action=='compare':self.compare(b)
            elif action=='discard':
                w.check(not self.bench)
                self.discard()
            else:w.check(action=='quality')
            return dict(vmaf=self.vmaf,running=copy.deepcopy(self.bench),error=getattr(self,'message',''),
                        clips=list(self.clips),runs=self.data['runs'])


def diagnose(path,depth):
    seconds,video=w.probe(path)
    start=time.monotonic()
    def progress(position):
        print('health-speed',position/max(.001,time.monotonic()-start),flush=True)
    report={}
    if depth=='deep' or (depth=='sample' and seconds<=60):
        report=playback.locate(path,{'audio','video'},seconds,progress=progress)
    elif depth=='sample':
        for i in range(6):
            offset=(i+.5)*seconds/6-5
            part=playback.locate(path,{'audio','video'},10,clip=(offset,10))
            progress((i+1)*10)
            for warning in part.get('windows',[]):
                if warning not in report.setdefault('windows',[]):
                    if len(report['windows'])<playback.LIMIT:report['windows'].append(warning)
                    else:report['truncated']=True
            if part.get('truncated'):report['truncated']=True
    else:w.check(depth=='metadata')
    report['audioStatus']=video['audioStatus']
    return report


if __name__=='__main__':
    report=diagnose(Path(sys.argv[1]),sys.argv[2] if len(sys.argv)>2 else 'deep')
    with open('result.mkv','x') as f:json.dump(report,f)
