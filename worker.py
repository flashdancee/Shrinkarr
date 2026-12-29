"""Local lab queue. Only server-issued IDs are accepted from the UI."""
import encoders
import playback
from replacements import PENDING_IMPORT, Replacements
import tuning
from pool import Pool
from resources import NAME
import delivery
import scratch
from artwork import Artwork, sources, cache_limit
from app_events import AppEvents

import copy
import contextlib
import select
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
import shutil
import subprocess
import threading
import time

ROOT = Path(__file__).resolve().parent
DATA = ROOT/'data' if os.environ.get('JT_CONTAINER')=='1' else ROOT
MEDIA = DATA / 'test-media'
LAB = DATA / '.lab'
JOBS = LAB / 'jobs'
OUTPUT = DATA / 'output'
CONFIG = LAB/'media-root'
_location=os.environ.get('JT_MEDIA_ROOT') or (CONFIG.read_text().strip() if CONFIG.is_file() else '')
DEFAULT_FOLDER=Path(_location) if _location else None
STATE = LAB / 'queue.json'
EXT = {'.mkv','.mp4','.m4v','.avi','.mpg','.mpeg','.ts','.m2ts','.wmv'}
PROFILES = [('Standard TV',800,1100,26,128),('Standard Movie',1400,1800,24,192),
            ('High TV',1400,1800,24,320),('High Movie',2800,3500,22,320),
            ('High HDR',3000,4000,21,320)]
DEFAULT_PROFILES = {'TV':0,'Movie':1}


def check(ok, message='Invalid request'):
    if not ok:
        raise ValueError(message)


def folder(path):
    check(path.resolve() == path and path.is_relative_to(ROOT), 'Unsafe project directory')
    path.mkdir(mode=0o700, exist_ok=True)
    check(path.is_dir() and not path.is_symlink(), 'Expected a local directory')
    return path


PORTABLE=('profiles','defaults','auto','tune','minSavings','threshold','codecFilter','resolutionFilter')


def initial():
    return dict(queue=[], keep=[], choices={}, ranges={}, saved={}, auto=True, threshold=3000,
                codecFilter='', resolutionFilter='', defaults=DEFAULT_PROFILES.copy(),
                minSavings=0, tune=True, profiles=[
                    dict(name=n,min=lo,max=hi,rf=rf,audio=a,height=720,audioMode='auto',encoder='x265')
                    for n,lo,hi,rf,a in PROFILES])


def integer(v,lo,hi):
    check(type(v) is int and lo<=v<=hi,'Invalid numeric setting')


def limits(p,previous=None):
    integer(p['min'],100,99999)
    integer(p['max'],p['min'],99999)
    # An unchanged legacy range must not block unrelated settings or queue edits.
    if p!=previous:
        check(p['max']-p['min']>=200,
              'Keep at least 200 kbps between minimum and maximum. Sampling can miss a narrower target.')


def validate(c, items, active,previous=None):
    check(type(c) is dict and set(c)==set(initial()))
    check(type(c['auto']) is bool and type(c['tune']) is bool)
    integer(c['threshold'],0,1000000)
    check(c['threshold']%100==0,'Choose a minimum bitrate in steps of 0.1 Mbps.')
    check(isinstance(c['codecFilter'],str) and re.fullmatch(r'[A-Za-z0-9_.-]{0,48}',c['codecFilter']),
          'Invalid video codec filter.')
    check(c['resolutionFilter'] in ('','sd','720','1080','1440','2160','720+','1080+'),
          'Invalid resolution filter.')
    integer(c['minSavings'],0,100)
    profiles=c['profiles']
    check(type(profiles) is list and len(PROFILES)<=len(profiles)<=64)
    check(type(c['defaults']) is dict and c['defaults'].keys()==DEFAULT_PROFILES.keys(),
          'Choose a default profile for both shows and movies.')
    for index in c['defaults'].values():
        integer(index,0,len(profiles)-1)
    names=set()
    fields=set(initial()['profiles'][0])
    for index,p in enumerate(profiles):
        if index<len(PROFILES):
            check(set(p)==fields and p['name']==PROFILES[index][0])
        else:
            check(set(p)==fields|{'base'})
            integer(p['base'],0,len(PROFILES)-1)
            check(re.fullmatch(r'[\w][\w .()+-]{0,39}',p['name']),'Invalid profile name.')
        check(p['name'].casefold() not in names,'That profile name is already in use.')
        names.add(p['name'].casefold())
        old=previous['profiles'] if previous else []
        limits(p,old[index] if index<len(old) else None)
        check(type(p['height']) is int and p['height'] in (480,720,1080))
        check(p['encoder'] in (*encoders.CPU,*encoders.HARDWARE))
        hw=p['encoder'] in encoders.HARDWARE
        check(not hw or p['height']==720,'Hardware profiles require 720p.')
        check(tuning.valid_rf(p,p['rf']),'Invalid quality for selected encoder.')
        integer(p['audio'],64,512)
        check(p['audioMode'] in ('auto','stereo','surround','copy'))
    for k in ('queue','keep'):
        ids=c[k]
        check(type(ids) is list and all(type(i) is int and str(i) in items for i in ids))
        check(len(set(ids))==len(ids))
    check(not set(c['queue']).intersection(c['keep']))
    for i in c['queue']:
        check(items[str(i)]['available'] and i!=active,'Title unavailable. Rescan the library.')
    for k in ('choices','ranges','saved'):
        check(type(c[k]) is dict)
        for key,v in c[k].items():
            prior=previous[k].get(key) if previous else None
            if k=='saved':
                check(re.fullmatch('[a-f0-9]{20}',key) and set(v)=={'index','range'})
                integer(v['index'],0,len(profiles)-1)
                v=v['range']
                prior=prior and prior['range']
            else:
                check(key in items)
            if k=='choices':
                integer(v,0,len(profiles)-1)
            else:
                check(isinstance(v,dict) and set(v) in (set(),{'min','max'}))
                if v:
                    limits(v,prior)


def plan(c,m):
    key=str(m['id'])
    saved=c['saved'].get(m['scope'],{})
    i=c['choices'].get(key,saved.get('index',c['defaults'][m['type']]))
    p=c['profiles'][i].copy()
    if i==saved.get('index'):
        p.update(saved['range'])
    p.update(c['ranges'].get(key,{}))
    return i,p


def visible_dir(name,storage=False):
    return not name.startswith(('.', '@', '#')) and name.casefold() not in ('$recycle.bin','lost+found') and (storage or name.casefold()!='handbrake')


def allowed_folder(path,storage=False):
    if storage and any(path.is_relative_to(root) for root in (OUTPUT,OUTPUT.parent/'archive')):
        return all(visible_dir(part,True) for part in path.relative_to(OUTPUT.parent).parts)
    # Directory lookups and recursive scans share the same boundaries.
    if path.is_relative_to(MEDIA):
        parts=path.relative_to(MEDIA).parts
    else:
        if path.is_relative_to(ROOT): return False
        parts=path.parts[1:]
        if parts and parts[0] in {'dev','proc','sys','etc','boot','root','usr','bin','sbin','lib','lib64'}:
            return False
        if len(parts)>1 and parts[0]=='run' and parts[1]!='media': return False
    return all(visible_dir(part,storage) and not any(ord(c)<32 for c in part) for part in parts)


def directory(value,browse=False,storage=False):
    check(isinstance(value,str) and value.startswith('/') and not value.startswith('//')
          and len(value)<=4096 and '..' not in Path(value).parts,'Enter an absolute folder path.')
    path=Path(value)
    check(allowed_folder(path,storage),'Choose a media folder outside hidden, system and app directories.')
    check(browse or path!=Path('/'),'Choose a media folder first.')
    try:
        resolved=path.resolve(strict=True)
    except (OSError,RuntimeError) as exc:
        raise ValueError('Cannot open this directory. Check the path, mount and permissions.') from exc
    check(resolved==path and path.is_dir() and os.access(path,os.R_OK|os.X_OK),
          'Select a readable folder without symbolic links.')
    return path


def browse_folders(value,storage=False):
    path=directory(value,browse=True,storage=storage)
    folders=[]
    with os.scandir(path) as entries:
        for d in entries:
            if d.is_dir(follow_symlinks=False) and allowed_folder(path/d.name,storage):
                folders.append(d.name)
    return dict(path=str(path),parent=str(path.parent) if path!=Path('/') and allowed_folder(path.parent,storage) else '',
                folders=sorted(folders,key=str.casefold))


def default_destination():
    return dict(mode='copy',output=str(OUTPUT),archive=str(OUTPUT.parent/'archive'))


def writable_folder(value):
    return delivery.require_directory(directory(value,storage=True),True)


def delivery_paths(destination,m,p,job):
    src=media_path(m)
    if destination['mode']=='copy':
        output=writable_folder(destination['output'])
        check(shutil.disk_usage(output).free>0,'Output storage is full.')
        return output/output_name(m,p,job),None
    check(destination['mode']=='replace','Unknown destination mode.')
    archive=writable_folder(destination['archive'])
    check(not src.is_relative_to(archive),'Choose an archive folder outside the source path.')
    delivery.require_directory(src.parent,True)
    target=src if src.suffix.lower()=='.mkv' else src.with_suffix('.mkv')
    check(target==src or not os.path.lexists(target),'An MKV already exists alongside this source.')
    check(shutil.disk_usage(archive).free>src.stat().st_size,'Not enough space to archive the original.')
    return target,archive


def publication_detail(pub):
    return pub['output']+(' · Original archived at '+pub['archive'] if pub.get('archive') else '')


def media_root(m):
    return Path(m['root']) if m.get('root') else MEDIA


def media_path(m):
    return media_root(m)/m['path']


def archive_relative(m):
    """Keep library folders even when a scan starts at one movie or season."""
    src=media_path(m)
    root=media_root(m)
    if DEFAULT_FOLDER and src.is_relative_to(DEFAULT_FOLDER):
        return src.relative_to(DEFAULT_FOLDER)
    # The built-in library is a container for media, like the configured mount.
    # For other mounts retain the name of the folder selected in the picker.
    return src.relative_to(root if root==MEDIA else root.parent)


def stamp(path,root=None,*,storage=False):
    root=root or MEDIA
    check(root.is_absolute() and root!=Path('/') and path.is_relative_to(root)
          and allowed_folder(path.parent,storage) and path.resolve(strict=True)==path and path.is_file(),
          'Input missing or outside media folder')
    s=path.stat()
    check(s.st_size>0,'Empty input file')
    return [s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns]


class FileIssue(ValueError):
    """An individual input failed while the indexed volume was accessible."""


def check_queued_source(m):
    src=media_path(m)
    root=media_root(m)
    try:
        current=stamp(src,root)
    except (FileNotFoundError,ValueError) as exc:
        # An absent share can expose an empty local mount point. Don't drain
        # the queue if the indexed filesystem or mount root is no longer here.
        parent=src.parent
        while not parent.exists() and parent!=root and parent!=parent.parent:
            parent=parent.parent
        if parent.stat().st_dev!=m['signature'][0]:raise
        raise FileIssue('File missing, empty or unreadable. Rescan the library.') from exc
    check(current[0]==m['signature'][0],'Source filesystem changed. Check the mount and rescan.')
    if current!=m['signature']:raise FileIssue('Source changed. Scan the library again.')


def cache_creation_dates(items):
    """Collect optional birth times for legacy entries in one GNU stat call per batch."""
    if not items:return
    # Linux Python stat results lack birth time. Match by stamp even when a file
    # disappears and stat returns fewer rows. Unsupported shares report zero.
    try:
        result=subprocess.run(['stat','-c','%W %d %i %s %Y %Z','--',*(media_path(m) for m in items)],
                              capture_output=True,timeout=10)
    except (OSError,subprocess.SubprocessError):
        return
    dates={}
    for line in result.stdout.splitlines():
        try:
            birth,dev,ino,size,mtime,ctime=map(int,line.split())
        except ValueError:
            continue
        if 0<birth<=time.time():dates[dev,ino,size,mtime,ctime]=birth
    for m in items:
        dev,ino,size,mtime,ctime=m['signature']
        birth=dates.get((dev,ino,size,mtime//10**9,ctime//10**9))
        if birth:m['createdAt']=birth


def probe(path,timeout=35):
    result=subprocess.run(['ffprobe','-v','error','-protocol_whitelist','file',
        '-show_entries',
        'format=duration:stream=codec_type,codec_name,profile,height,width,color_transfer,pix_fmt,avg_frame_rate,field_order'
        ',channels,channel_layout:stream_disposition=attached_pic,timed_thumbnails,still_image,visual_impaired,comment,default:stream_tags=language,title,handler_name',
        '-of','json','--',str(path)],capture_output=True,timeout=timeout,check=True)
    doc=json.loads(result.stdout)
    seconds=float(doc['format']['duration'])
    streams=doc.get('streams',[])
    video=next((s for s in streams if s.get('codec_type')=='video' and
                not any(s.get('disposition',{}).get(k) for k in ('attached_pic','timed_thumbnails','still_image'))),None)
    check(math.isfinite(seconds) and seconds>0 and video,'Unreadable video')
    tracks=playback.audio_tracks(streams)
    return seconds,dict(video,audioStatus=playback.track_status(tracks,Path(path).name),audioTracks=tracks)


def audio_fields(video):
    status=video.get('audioStatus','unknown')
    fields=dict(audioStatus=status)
    if status in playback.AUDIO_ISSUES and 'audioTracks' in video:
        fields['audioTracks']=video['audioTracks']
    return fields


def folder_type(directory,types):
    for parent in (directory,*directory.parents):
        if str(parent) in types:
            return types[str(parent)]
    return 'auto'


SEASON_FOLDER=re.compile(r'(?i)(?:season|series|s)[ ._-]*\d+|specials?')
EPISODE_CODE=re.compile(r'(?i)\bS\d{1,3}E\d{1,4}(?:-E?\d+)?')
EPISODE_NUMBER=re.compile(r'(?i)\b(?:\d{1,2}x\d{2,4}|ep(?:isode)?[ .-]*\d{1,4})\b')


def classify(path,root,media_type):
    """Compute display and grouping fields independently of cached stream metadata."""
    local=root==MEDIA
    stem=path.stem.replace('_',' ')
    season=SEASON_FOLDER.fullmatch(path.parent.name)
    match=EPISODE_CODE.search(stem) or EPISODE_NUMBER.search(stem)
    tv=media_type=='TV' or (media_type=='auto' and bool(season or match))
    title=path.stem
    if tv:
        series=path.parent.parent if season else path.parent
        # Keep single-digit episode labels for known TV without treating a movie
        # title like "4x4" as enough evidence to switch its media type.
        if not match:
            match=re.search(r'(?i)\b\d{1,2}x\d\b',stem)
        label=title[:match.start()].strip(' ._-') if match else ''
        in_series=series.is_relative_to(root) and series!=root
        if not local:
            # Selecting the parent or a season must yield the same series key.
            in_series=series!=path.parent or not label or series.name.casefold()==label.casefold()
        title=series.name if in_series or not label else label
        title=re.sub(r'\s*\(\d{4}\)$','',title).strip(' ._-')
        if match:
            episode=re.split(r'(?i)[ ._-]+(?:\d{3,4}[pi]|WEBRip|WEB-DL|EAC3|BluRay|x26[45]|HEVC)\b',
                             path.stem[match.end():],maxsplit=1)[0].strip(' ._-')
            subtitle=match.group().upper()+(' · '+episode.replace('.',' ') if episode else '')
        else:
            subtitle=stem.replace('.',' ')
    else:
        subtitle='Movie'
    scope=str(series.relative_to(root)) if tv and local and in_series else title
    if not local:
        scope=str(series if tv and in_series else path.parent/title)
    return dict(title=title.replace('.',' ') or path.stem,subtitle=subtitle,
                scope=hashlib.sha256(scope.encode()).hexdigest()[:20],type='TV' if tv else 'Movie')


def media_entry(path,signature,root,media_type='auto'):
    # Use the absolute location for external identities, independent of the scan starting point.
    local=root==MEDIA
    prefix='' if local else str(root)+'/'
    relative=str(path.relative_to(root))
    seconds,v=probe(path)
    fingerprint=delivery.media_fingerprint(path,signature[2])
    check(signature==stamp(path,root),'File changed while scanning')
    digest=hashlib.sha256((prefix+relative+str(signature)).encode()).hexdigest()
    num,den=v.get('avg_frame_rate','0/1').split('/')
    fps=float(num)/max(1,float(den))
    return dict(meta=2,addedAt=time.time(),fingerprint=fingerprint,root=str(root) if not local else '',fps=round(fps,3),interlaced=v.get('field_order') in ('tt','bb','tb','bt'),id=int(digest[:12],16),path=relative,signature=signature,available=True,
        **classify(path,root,media_type),**audio_fields(v),
        size=signature[2]/1e9,kbps=round(signature[2]*8/seconds/1000),min=seconds/60,
        height=int(v['height']),width=int(v['width']),hdr=v.get('color_transfer') in ('smpte2084','arib-std-b67'),
        codec={'h264':'H.264','hevc':'HEVC'}.get(v['codec_name'],v['codec_name'].upper()))



HISTORY_LIMIT=100
LOG_LIMIT=8*1024*1024
LOG_VIEW=128*1024
KEEP_LOGS=20
JOB_ID=re.compile('[0-9a-f]{16}')


def elapsed(a):
    return max(0,round(((a.get('pauseStart') or time.time()*1000)-a['at']-a.get('pausedMs',0))/1000))


def safe_dir(job):
    check(JOB_ID.fullmatch(job) and (JOBS/job).resolve()==JOBS/job,'Invalid job directory')
    return JOBS/job


def cleanup(job,keep_pair=False):
    # Only known scratch names inside this application's private job directory.
    d=safe_dir(job)
    for pattern in ('.probe-timeout','result.mkv','preview.mkv','rftune-*.mkv','.runtime-preset-*','handbrake-*','pair.webm'):
        for f in d.glob(pattern):
            if keep_pair and f.name=='pair.webm':
                continue
            if f.is_dir() and not f.is_symlink():
                if f.name.startswith('handbrake-'):
                    shutil.rmtree(f)
            else:
                f.unlink(missing_ok=True)


def log_line(log,line):
    # Keep the setup and newest diagnostics when a noisy decoder fills the log.
    chunk=(line[:4096]+'\n').encode(errors='replace')
    if log.tell()+len(chunk)>LOG_LIMIT:
        log.seek(0)
        head=log.read(16*1024)
        log.seek(-LOG_LIMIT//2,2)
        tail=log.read()
        log.seek(0)
        log.write(head+b'\n[Earlier output trimmed at the size limit]\n'+tail)
        log.truncate()
    log.write(chunk)
    log.flush()


def maintain(history,preview,active=()):
    keep={h['job'] for h in history[:KEEP_LOGS]}
    keep.update(a["job"] for a in active)
    if preview: keep.add(preview['job'])
    for d in JOBS.iterdir():
        if not JOB_ID.fullmatch(d.name) or d.is_symlink() or not d.is_dir(): continue
        for name in ('handbrake.log','job.log'):
            log=d/name
            if not log.is_file() or log.is_symlink(): continue
            if d.name not in keep:
                log.unlink()
            elif log.stat().st_size>LOG_LIMIT:
                with log.open('rb') as src:
                    src.seek(-LOG_LIMIT,2)
                    tail=src.read()
                log.unlink()
                with log.open('xb') as out: out.write(tail)
        if not any(d.iterdir()): d.rmdir()
    cache=LAB/'rf-tuned.tsv'
    if cache.is_file() and not cache.is_symlink() and cache.stat().st_size>1024*1024:
        unique={}
        for line in cache.read_text().splitlines():
            fields=line.split('\t')
            if len(fields)==6:
                key=tuple(fields[-2:])
                unique.pop(key,None)
                unique[key]=line
        tmp=LAB/('cache-'+secrets.token_hex(8))
        with tmp.open('x') as f:
            f.write('\n'.join(list(unique.values())[-2000:])+'\n')
        tmp.replace(cache)


def inhibit():
    # The helper holds the inhibitor only as long as our write end stays open.
    for what in ('sleep:idle','sleep'):
        try:
            holder=subprocess.Popen(['systemd-inhibit','--what='+what,'--mode=block',
                '--who=Shrinkarr','--why=Encoding local media',
                'sh','-c','echo ready; exec cat >/dev/null'],stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        except OSError:
            return None
        if select.select([holder.stdout],[],[],3)[0] and holder.stdout.readline()==b'ready\n':
            return holder
        release(holder)
    return None


def release(holder):
    if holder:
        holder.stdin.close()
        holder.stdout.close()
        try: holder.wait(timeout=2)
        except subprocess.TimeoutExpired:
            holder.terminate()
            holder.wait()


def remote_duration(path,expected):
    # A long subtitle packet may extend the container beyond the video track.
    result=subprocess.run(['ffprobe','-v','error','-select_streams','V:0','-show_entries',
        'stream_tags=DURATION','-of','json','--',str(path)],capture_output=True,check=True,timeout=90)
    parts=json.loads(result.stdout)['streams'][0].get('tags',{}).get('DURATION','').split(':')
    return len(parts)==3 and abs(sum(float(t)*factor for t,factor in zip(parts,(3600,60,1)))-expected)<=2


def verify_video(p,v):
    expected=('h264','High','yuv420p') if p['encoder']=='x264' else ('hevc','Main 10','yuv420p10le')
    check((v['codec_name'],v.get('profile'),v.get('pix_fmt'))==expected and
          v['height']<=p['height'] and v['width']<={480:854,720:1280,1080:1920}[p['height']],
          'Output format verification failed')


def output_name(m,p,job):
    label=f"{m['title'][:38]} {m['subtitle'][:42]}".replace('/','-')
    label=label.encode()[:180].decode(errors='ignore')
    codec='H264' if p.get('encoder')=='x264' else 'HEVC'
    return f"{label} - {p['height']}p {codec} - {job}.mkv"


def totals():
    return dict(count=0,source=0,output=0,seconds=0,fpsSum=0,fpsCount=0)


def add_completed(stats,h,source):
    stats['count']+=1
    stats['source']+=source
    stats['output']+=h.get('out') or 0
    stats['seconds']+=h.get('duration') or 0
    if h.get('average'):
        stats['fpsSum']+=h['average']
        stats['fpsCount']+=1


def record(a,status,detail,out=None):
    return dict(id=a['id'],machine=a.get('machine'),status=status,out=out,at=int(time.time()*1000),detail=detail,
        job=a['job'],profile=a['profile'],log=a.get('log',[])[-24:],rf=a.get('rf'),
        playback=a.get('playback',{}),
        duration=elapsed(a),average=a.get('encodeFPS') or a.get('average'),rounds=a.get('rounds',[]),
        preview=a.get('preview',False),tune=a.get('tune',True),sharedRF=a.get('sharedRF'))


def engine_args(src,p,index,hdr,minimum,seconds,tune,preview,position,scope,hardware,shared=False):
    width={480:854,720:1280,1080:1920}[p['height']]
    return [src,int(index in (1,3)),'high' if index>=2 else 'standard',int(hdr),
            width,p['height'],p['min'],p['max'],p['rf'],p['audio'],minimum,seconds,int(tune),
            p['audioMode'],int(preview),position,scope,p['encoder'],hardware.get(p['encoder'],{}).get('node',''),int(shared)]


class Lab:
    def __init__(self):
        for path in (MEDIA,LAB,JOBS,OUTPUT,OUTPUT.parent/'archive'):
            folder(path)
        self.lock=threading.RLock()
        self.scanner=threading.Lock()
        self.active=self.proc=None
        self.confirmed_replacements=set()
        self.retry_exclusions={}
        self.probe_attempts={}
        self.worker_failures={}
        self.rev=secrets.token_hex(8)
        self.errors=0
        self.scanned=None
        self.events=AppEvents(LAB)
        data={}
        if STATE.exists():
            try:
                data=json.loads(STATE.read_text())
            except (OSError,ValueError):
                with contextlib.suppress(OSError):
                    STATE.replace(STATE.with_suffix('.corrupt'))
                self.events.emit('Error','App','Saved queue state was unreadable and backed up. Starting fresh.')
        self.series_tuning=data.get('seriesTuning',{})
        self.destination=data.get('destination',default_destination())
        self.setup_done=data.get('setupDone',False)
        self.settings=data.get('settings',initial())
        self.settings.setdefault('defaults',DEFAULT_PROFILES.copy())
        self.settings.setdefault('codecFilter','')
        self.settings.setdefault('resolutionFilter','')
        # Older versions allowed single-kbps changes in the Library.
        self.settings['threshold']=(self.settings['threshold']+50)//100*100
        for p in self.settings['profiles']:
            p.setdefault('audioMode','auto')
            p.setdefault('encoder','x265')
        self.hardware={}
        self.cancel_scan=threading.Event()
        self.scan_control=threading.Condition(self.lock)
        self.scan_art={}
        self.scan_latest=None
        self.scan_discovery=None
        self.scan_info={'running':False}
        self.items=data.get('items',{})
        self.recent=data.get('recent',[])[:10]
        self.scan_types=data.get('scanTypes',{})
        for m in self.items.values():
            if m.pop('nas',False):
                m['root']=str(DEFAULT_FOLDER or '/')
                if not DEFAULT_FOLDER: m['available']=False
        self.history=data.get('history',[])[:HISTORY_LIMIT]
        from studio import Studio
        self.studio=Studio(self,data.get('ledger'))
        self.overall=data.get('overall')
        if self.overall is None:
            # Older versions retained individual jobs only. Seed once before recovery.
            self.overall=totals()
            for h in self.history:
                if h.get('status')=='Completed' and not h.get('preview'):
                    add_completed(self.overall,h,self.items.get(str(h['id']),{}).get('size',0))
        self.last_run=data.get('lastRun')
        self.current_run=None
        self.checking_playback=None
        for h in self.history:
            if 'playback' in h: continue
            h['playback']=playback.retained(h.get('log',[]))
            with contextlib.suppress(OSError,ValueError):
                path=safe_dir(h['job'])/'job.log'
                if path.is_file() and not path.is_symlink():
                    with path.open('rb') as log:
                        h['playback']=playback.retained(log.read(LOG_LIMIT).decode(errors='replace').splitlines())
        self.preview=data.get('preview')
        self.thumbs=threading.Lock()
        self.remotes={}
        self.pool=Pool(self,LAB,DEFAULT_FOLDER)
        self.start_cache=None
        self.running=False
        self.queue_pause=data.get('queuePause','')
        self.replacements=Replacements(LAB)
        self.art=Artwork(LAB,folder(LAB/'art'),self.thumbs,self.events.emit)
        if self.preview and 'encoder' not in self.preview['profile']:
            self.preview=None
        if self.preview and not (safe_dir(self.preview['job'])/'pair.webm').is_file():
            self.preview=None
        for pending in data.get('remotes',[]):
            self.recover(pending)
        interrupted=data.get('active')
        if interrupted:
            self.recover(interrupted)
            self.events.emit('Warning','Queue','Recovered an interrupted job. See History for its outcome.')
        # Sweep leftovers from stopped jobs too, never touch a published output.
        for d in JOBS.iterdir():
            if d.is_dir() and not d.is_symlink() and JOB_ID.fullmatch(d.name):
                cleanup(d.name,bool(self.preview and self.preview['job']==d.name))
        self.prune_stale()
        maintain(self.history,self.preview)
        self.scan()
        self.events.emit('Info','App',f"Worker started. {sum(m['available'] for m in self.items.values())} indexed files, {len(self.settings['queue'])} queued.")

    def recover(self,a):
        job=a['job']
        safe_dir(job)
        i=a['id']
        pub=a.get('publication',{})
        if pub:
            with contextlib.suppress(OSError):
                delivery.cleanup_stages(job,pub)
            target=Path(pub['output'])
            existing=target if delivery.verified(target,pub,'output') else None
        else:
            # Legacy jobs and separate copies on the local filesystem use a unique hard link.
            existing=next((f for f in OUTPUT.glob(f'*- {job}.mkv') if f.is_file() and not f.is_symlink()),None)
        if existing and not a.get('preview'):
            detail=publication_detail(pub) if pub else str(existing.relative_to(ROOT))
            if pub.get('archive'):
                src=media_path(self.items[str(i)])
                if src!=existing and os.path.lexists(src):
                    detail+=' · Interrupted before retiring the source. Review both files.'
                self.items[str(i)]['available']=False
            entry=record(a,'Completed',detail,existing.stat().st_size/1e9)
            for key in ('choices','ranges'): self.settings[key].pop(str(i),None)
        else:
            detail='Partial files removed on launch. Restart from the beginning.'
            if pub.get('archive') and delivery.verified(Path(pub['archive']),pub,'archive'):
                detail+=' Archive retained at '+pub['archive']
            entry=record(a,'Interrupted',detail)
            entry['duration']=None
            if not a.get('preview') and i not in self.settings['queue']:
                self.settings['queue'].insert(0,i)
        self.remember(entry)

    def remember(self,entry):
        # Called under the queue lock after removing this assignment, before save.
        self.history.insert(0,entry)
        if entry.get('preview'): return
        if entry['status']=='Completed':
            source=self.items[str(entry['id'])]['size']
            add_completed(self.overall,entry,source)
            if hasattr(self,'studio'): self.studio.record(entry)
            if self.current_run is not None:
                add_completed(self.current_run,entry,source)
        if self.current_run is None or self.jobs(): return
        if self.running and self.settings['auto'] and self.settings['queue']: return
        if self.running and self.current_run['count']:
            self.last_run=dict(self.current_run,finished=entry['at'])
        self.current_run=None

    def save(self):
        self.rev=secrets.token_hex(8)
        del self.history[HISTORY_LIMIT:]
        temp=LAB/('state-'+self.rev)
        with temp.open('x') as f:
            json.dump(dict(queuePause=self.queue_pause,ledger=self.studio.ledger,destination=self.destination,setupDone=self.setup_done,settings=self.settings,items=self.items,recent=self.recent,scanTypes=self.scan_types,history=self.history,overall=self.overall,lastRun=self.last_run,active=self.active,remotes=list(self.remotes.values()),preview=self.preview,seriesTuning=self.series_tuning),f)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(STATE)
        # Persist the rename before a child can start writing media.
        fd=os.open(LAB,os.O_RDONLY|os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)

    def scan(self):
        check(self.scanner.acquire(False),'A scan is already running.')
        try:
            folder(MEDIA)
            ready,errors=self.collect(MEDIA,False,self.scan_types)
            with self.lock:
                self.errors=errors
                self.scanned=int(time.time()*1000)
                self.commit_scan(ready,MEDIA)
        finally:
            self.scanner.release()

    def scan_checkpoint(self):
        # Pause between filesystem operations and probes, never inside ffprobe.
        with self.scan_control:
            while self.scan_info['paused'] and not self.cancel_scan.is_set():
                self.scan_control.wait()
            if self.cancel_scan.is_set():
                raise InterruptedError

    def scan_snapshot(self):
        status=self.scan_info.copy()
        if status['running']:
            # Keep a bounded set of thumbnails actually advertised to browsers.
            m=self.scan_latest
            if status['phase']=='counting' and self.scan_discovery:
                # Only parse the filename shown in this poll. No probe or index
                # mutation is needed to preview a title during discovery.
                path,root,kind=self.scan_discovery
                m=dict(root=str(root),path=str(path.relative_to(root)),
                       **classify(path,root,kind))
            if m:
                status['latest']={k:m[k] for k in ('title','subtitle','scope','type')}
                self.scan_art[m['scope']]=m
                if len(self.scan_art)>12:
                    del self.scan_art[next(iter(self.scan_art))]
            now=self.scan_paused_at if status['paused'] else time.monotonic()
            status['elapsed']=int(now-self.scan_started)
            if status['phase']=='checking':
                duration=now-self.check_started
                if status['checked'] and duration>=2:
                    rate=status['checked']/duration
                    status['rate']=round(rate,2)
                    status['remaining']=math.ceil((status['total']-status['checked'])/rate)
        return status

    def storage_roots(self):
        return tuple(Path(self.destination[key]) for key in ('archive','output'))

    def collect(self,start,background,types,*,fresh=False):
        root=MEDIA if start.is_relative_to(MEDIA) else start
        known={media_path(m):m for m in list(self.items.values()) if m['available']}
        ready={}
        errors=0
        def fail(exc):
            raise exc
        storage=self.storage_roots()
        check(not any(start.is_relative_to(p) for p in storage),
              'Choose a media folder outside the archive and output folders.')
        # Keep names grouped by directory. Never walk a network share twice for a total.
        batches=[]
        total=0
        for base,dirs,files in os.walk(start,onerror=fail,followlinks=False):
            if background:
                self.scan_checkpoint()
                with self.lock:self.scan_info['folders']+=1
            base=Path(base)
            if base.resolve(strict=True)!=base: raise ValueError('Folder changed during scan.')
            dirs[:]=sorted(d for d in dirs if base/d not in storage and allowed_folder(base/d) and not (base/d).is_symlink())
            names=[]
            media_type=folder_type(base,types)
            for name in sorted(files):
                if background: self.scan_checkpoint()
                path=base/name
                if path.suffix.lower() not in EXT or name.startswith('.') or path.is_symlink():
                    continue
                names.append(name)
                total+=1
                if background:
                    with self.lock:
                        self.scan_info['discovered']=total
                        self.scan_discovery=(path,root,media_type)
            if names:
                batches.append((base,names,media_type))
        if background:
            with self.lock:
                self.scan_checkpoint()
                self.check_started=time.monotonic()
                self.scan_info.update(phase='checking',total=total)
        legacy=[]
        for base,names,media_type in batches:
            for name in names:
                if background: self.scan_checkpoint()
                path=base/name
                try:
                    check(not any(c in str(path) for c in '\r\n\t'))
                    sig=stamp(path,root)
                    old=known.get(path)
                    unchanged=old and old.get('signature')==sig
                    if not fresh and unchanged and old.get('meta')==2:
                        m={**old,**classify(path,media_root(old),media_type)}
                        if 'audioStatus' not in m:
                            m.update(audio_fields(probe(path)[1]))
                            check(sig==stamp(path,root),'File changed during scan.')
                        # Seed pre-1.1 entries once, only while the original stamp still matches.
                        if not m.get('fingerprint'):
                            m['fingerprint']=delivery.media_fingerprint(path,sig[2])
                            check(sig==stamp(path,root),'File changed during scan.')
                    else:
                        m=media_entry(path,sig,media_root(old) if old else root,media_type)
                        if old and old['signature'][2:4]==sig[2:4]:
                            # File handles and ctime can change across NAS remounts. Retain
                            # logical selections only. Always use the new full stamp for I/O.
                            if old.get('fingerprint')==m['fingerprint'] or (unchanged and not old.get('fingerprint')):
                                m['id']=old['id']
                                m['addedAt']=old.get('addedAt')
                                if unchanged and old.get('createdAt'):m['createdAt']=old['createdAt']
                                if old.get('reviewSource'):m['reviewSource']=True
                            else:
                                # Ambiguous replacement (including a legacy entry without a
                                # baseline). Never silently inherit the old queue or approval.
                                m['id']=int(hashlib.sha256((str(m['id'])+m['fingerprint']).encode()).hexdigest()[:12],16)
                                m['reviewSource']=True
                    key=str(m['id'])
                    ready[key]={**m,'available':True}
                    if not m.get('addedAt') and not m.get('createdAt'):
                        legacy.append(ready[key])
                        if len(legacy)==128:
                            cache_creation_dates(legacy)
                            legacy.clear()
                except (ValueError,OSError,IndexError,KeyError,subprocess.SubprocessError,TypeError):
                    errors+=1
                    m=None
                if background:
                    with self.lock:
                        if m: self.scan_latest=m
                        self.scan_info.update(found=len(ready),checked=len(ready)+errors,errors=errors)
        cache_creation_dates(legacy)
        return ready,errors

    def commit_scan(self,ready,start):
        # A folder reclassification should not change a waiting job's encode plan.
        c=self.settings
        held=set()
        for key,m in ready.items():
            prior=self.items.get(key)
            if prior and prior.get('signature')!=m['signature']:
                self.confirmed_replacements.discard(m['id'])
                if self.preview and self.preview['id']==m['id']:self.discard()
            if m.get('reviewSource') and not (prior and prior.get('reviewSource')):
                held.add(m['id'])
        if held:
            c['keep'].extend(sorted(held.difference(c['keep'])))
            self.events.emit('Warning','Library',f'{len(held)} files could not be matched after a source change. Review them in Library → Excluded.')
        for i in c['queue']:
            key=str(i)
            if key not in ready: continue
            index,profile=plan(c,self.items[key])
            if (index,profile)!=plan(c,ready[key]):
                c['choices'][key]=index
                c['ranges'][key]={field:profile[field] for field in ('min','max')}
        now=time.time()
        for m in self.items.values():
            if media_path(m).is_relative_to(start):
                if m.get('available'):
                    m['available']=False
                    m['unavailableAt']=now
        for m in ready.values():
            m.pop('unavailableAt',None)
        self.items.update(ready)
        self.by_scope={m['scope']:m for m in self.items.values() if m['available']}
        self.catalog_rev=secrets.token_hex(8)
        c['queue']=[i for i in c['queue'] if i not in held and self.items[str(i)]['available']]
        self.confirmed_replacements.intersection_update(c['queue'])
        self.prune_stale()
        self.save()
        return len(held)

    def prune_stale(self,max_age=7*86400):
        """Remove long-unavailable items no longer referenced by history, jobs or settings."""
        cutoff=time.time()-max_age
        keep_ids={str(i) for i in self.settings['queue']+self.settings['keep']}
        keep_ids.update(str(h['id']) for h in self.history)
        keep_ids.update(str(a['id']) for a in self.jobs())
        if self.preview:keep_ids.add(str(self.preview['id']))
        if hasattr(self,'studio'):
            keep_ids.update(str(a['id']) for a in self.studio.active.values())
        removed=[]
        for key,m in list(self.items.items()):
            if m.get('available') or key in keep_ids:continue
            gone=m.get('unavailableAt')
            if gone is None:
                m['unavailableAt']=time.time()
                continue
            if gone<=cutoff:
                removed.append(key)
                del self.items[key]
                self.settings['choices'].pop(key,None)
                self.settings['ranges'].pop(key,None)
        if hasattr(self,'studio'):
            self.studio.prune_checks(set(self.items))
        return len(removed)

    def scan_folder(self,start,types):
        status=self.scan_info
        refresh=status['scanMode'] in ('artwork','fresh')
        try:
            ready,errors=self.collect(start,True,types,fresh=status['scanMode']=='fresh')
            # Wait for any in-flight thumbnail before publishing the new catalog.
            # Never wait for a provider while holding the queue lock.
            with (self.thumbs if refresh else contextlib.nullcontext()), self.lock:
                self.scan_checkpoint()
                if not ready:
                    status['message']='No readable videos found. Previous index retained.'
                    self.events.emit('Warning','Library',f"{status['message']} {errors} unreadable.")
                    return
                check(start.is_dir(),'Folder unavailable. Previous index retained.')
                if refresh:
                    scopes={m['scope'] for m in ready.values()}
                    revision=secrets.token_hex(6)
                    for m in ready.values():
                        m['artRevision']=revision
                    # Scanning a single season refreshes that series' shared image.
                    for m in self.items.values():
                        if m['scope'] in scopes: m['artRevision']=revision
                self.scan_types=types
                self.recent=([str(start)]+[p for p in self.recent if p!=str(start)])[:10]
                if start==MEDIA:
                    self.errors=errors
                    self.scanned=int(time.time()*1000)
                status['held']=self.commit_scan(ready,start)
                status['message']='Scan complete'
                if refresh:
                    try:
                        folder(LAB/'art')
                        self.art.invalidate(scopes)
                    except (OSError,ValueError):
                        status['message']='Scan complete. Some artwork could not be refreshed.'
                        self.events.emit('Warning','Artwork','Check artwork cache permissions.')
                self.events.emit('Warning' if errors else 'Info','Library',
                    f'Scan complete. {len(ready)} ready, {errors} unreadable.')
        except InterruptedError:
            status['message']='Scan cancelled. Previous index retained.'
            self.events.emit('Info','Library',status['message'])
        except (ValueError,OSError,RuntimeError) as e:
            status['message']=str(e)
            self.events.emit('Error','Library','Scan failed. Check the media mount, permissions and available storage.')
        finally:
            with self.lock:
                status.update(running=False,paused=False)
                self.scan_latest=None
                self.scan_discovery=None
                self.scan_art.clear()
            self.scanner.release()

    def begin_scan(self,start,media_type=None,scan_mode='quick'):
        check(scan_mode in ('quick','artwork','fresh'),'Choose a valid scan mode.')
        types=self.scan_types.copy()
        if media_type is not None:
            check(media_type in ('auto','TV','Movie'),'Choose Automatic, TV Shows or Movies.')
            if media_type=='auto' and folder_type(start.parent,types)=='auto':
                types.pop(str(start),None)
            else:
                types[str(start)]=media_type
        check(self.scanner.acquire(False),'A scan is already running.')
        self.cancel_scan.clear()
        self.events.emit('Info','Library','Folder scan started.')
        self.scan_started=time.monotonic()
        self.scan_info=dict(running=True,message='Scanning',folder=str(start),found=0,errors=0,
                            phase='counting',discovered=0,folders=0,checked=0,paused=False,
                            mediaType=folder_type(start,types),scanMode=scan_mode)
        threading.Thread(target=self.scan_folder,args=(start,types),daemon=True).start()

    def jobs(self):
        return ([self.active] if self.active else [])+list(self.remotes.values())

    def snapshot(self,rev=None,catalog=None):
        with self.lock:
            jobs=copy.deepcopy(self.jobs())
            pool=self.pool.public()
            # Large queues only need another projection when the queue or
            # available encoders change, never for a heartbeat age tick.
            key=(self.rev,pool['local'],tuple(k for k,v in self.hardware.items() if v.get('available')),
                 tuple((w['id'],tuple(w['codecs'])) for w in pool['workers'] if w['online'] and w['enabled']))
            if not self.start_cache or self.start_cache[0]!=key:
                self.start_cache=(key,self.starting_nodes(),self.waiting_for_tuning())
            result=dict(rev=self.rev,checkingPlayback=self.checking_playback,active=jobs[0] if jobs else None,others=jobs[1:],pool=pool,
                        starting=self.start_cache[1],samplingWait=self.start_cache[2],running=self.running,queuePause=self.queue_pause,
                        scanInfo=self.scan_snapshot(),hardware=self.hardware,eventsVersion=self.events.version)
            for a in jobs:
                a['elapsed']=elapsed(a)
                if not a.get('worker'):
                    tmp=safe_dir(a['job'])/('preview.mkv' if a['preview'] else 'result.mkv')
                    a['bytes']=0
                    with contextlib.suppress(FileNotFoundError):
                        a['bytes']=tmp.stat().st_size
            if rev!=self.rev:
                result.update(setupDone=self.setup_done,destination=self.destination.copy(),destinationDefaults=default_destination(),localFolder=str(MEDIA),defaultFolder=str(DEFAULT_FOLDER or MEDIA),recent=self.recent.copy(),
                    preview=copy.deepcopy(self.preview),settings=copy.deepcopy(self.settings),catalogRev=self.catalog_rev,
                    overall=self.overall.copy(),lastRun=copy.copy(self.last_run),
                    retryable=list(self.retryable_jobs()),history=copy.deepcopy(self.history),scanned=self.scanned,errors=self.errors)
                for h in result['history']:h.pop('failedSignature',None)
                if catalog!=self.catalog_rev:
                    result['items']={k:dict({f:v for f,v in m.items() if f not in ('signature','meta','fingerprint','audioStatus','audioTracks')},
                                            audioIssue=self.studio.audio_issue(k))
                                     for k,m in self.items.items()}
            return result

    def configuration(self):
        with self.lock:
            art=self.art.config
            return dict(format='shrinkarr-config',version=1,
                        settings={k:copy.deepcopy(self.settings[k]) for k in PORTABLE},
                        artwork=dict(sources=art['sources'][:],limitMB=art['limitMB']),
                        cleanupHours=self.pool.config.get('cleanupHours',24))

    def restore_configuration(self,body):
        config=body['config']
        check(type(config) is dict and set(config)=={'format','version','settings','artwork','cleanupHours'}
              and config['format']=='shrinkarr-config' and type(config['version']) is int
              and config['version']==1,'Choose a Shrinkarr configuration backup (version 1).')
        opts=config['settings']
        check(type(opts) is dict and set(opts)==set(PORTABLE),'Invalid configuration fields.')
        art=config['artwork']
        check(type(art) is dict and set(art)=={'sources','limitMB'})
        prefs=dict(sources=sources(art['sources']),limitMB=cache_limit(art['limitMB']))
        hours=config['cleanupHours']
        check(type(hours) is int and hours in scratch.HOURS)
        validate(dict(initial(),**opts),{},None)
        # Respect the same lock order as artwork configuration and thumbnails.
        with self.art.serial,self.thumbs,self.lock:
            check(body['rev']==self.rev,'Settings changed. Review the backup again.')
            check(not self.jobs() and not self.preview and not self.scan_info['running'] and
                  not self.running and not self.settings['queue'] and not self.checking_playback,
                  'Restore requires an empty queue and no active scan, preview or playback check.')
            old=self.settings
            new=copy.deepcopy(old)
            new.update(opts)
            # Choices reference profile positions, which may differ on another host.
            names={p['name']:i for i,p in enumerate(opts['profiles'])}
            def remap(index):
                name=old['profiles'][index]['name']
                check(name in names,'A profile used by a library override is missing from this backup.')
                return names[name]
            new['choices']={k:remap(i) for k,i in old['choices'].items()}
            for v in new['saved'].values(): v['index']=remap(v['index'])
            validate(new,self.items,None,old)
            for i in new['defaults'].values(): self.require_encoder(new['profiles'][i])
            old_art=self.art.config
            updated=dict(old_art,**prefs)
            old_hours=self.pool.config.get('cleanupHours',24)
            try:
                self.art.persist(updated)
                self.pool.config['cleanupHours']=hours
                self.pool.save()
                self.settings=new
                self.save()
            except OSError:
                self.settings=old
                self.pool.config['cleanupHours']=old_hours
                with contextlib.suppress(OSError):self.pool.save()
                with contextlib.suppress(OSError):self.art.persist(old_art)
                raise
            self.pool.storage.next_check=0
            self.art.config=updated
            self.art.retry.clear()
            self.art.tmdb_retry.clear()
            self.art.images.limit=updated['limitMB']
            self.art.images.refresh(clear=False)
            self.events.emit('Info','App','Configuration restored.')

    def request(self,body):
        action=body['action']
        if action=='restoreConfig':
            self.restore_configuration(body)
            return self.snapshot(catalog=body.get('catalogRev'))
        if action=='scanFolder':
            try: start=directory(body.get('folder'))
            except (ValueError,OSError):
                self.events.emit('Warning','Library','Scan folder unavailable. Check the path and permissions.',throttle=True)
                raise
        with self.lock:
            check(body['rev']==self.rev,'The queue changed. Refresh and try again.')
            if action=='destination':
                check(not self.jobs() and not self.scan_info['running'],'Wait for the job or scan to finish.')
                mode=body.get('mode')
                check(mode in ('copy','replace'),'Select a destination mode.')
                key='archive' if mode=='replace' else 'output'
                path=writable_folder(body.get('folder'))
                other=Path(self.destination['output' if mode=='replace' else 'archive'])
                check(not path.is_relative_to(other) and not other.is_relative_to(path),
                      'Keep output and archive folders separate.')
                check(not MEDIA.is_relative_to(path) and not (DEFAULT_FOLDER and DEFAULT_FOLDER.is_relative_to(path))
                      and not any(m['available'] and media_path(m).is_relative_to(path) for m in self.items.values()),
                      f'Choose a dedicated {key} folder outside indexed titles.')
                self.destination=dict(self.destination,mode=mode,**{key:str(path)})
                self.save()
            elif action=='checkPlayback':
                check(not self.checking_playback,'Another original is already being checked.')
                h=next((h for h in self.history if h['job']==body.get('job')),None)
                check(h and h['status']=='Completed' and h.get('playback') and
                      ' · Original archived at ' in h['detail'],'No archived original for this warning.')
                self.checking_playback=h['job']
                threading.Thread(target=self.check_original,args=(h,self.items[str(h['id'])],
                    Path(self.destination['archive'])),daemon=True).start()
            elif action=='appendConfirmed':
                check(self.running and self.jobs() and self.settings['auto'] and
                      self.destination['mode']=='replace','The automatic replacement run ended.')
                ids=body['ids']
                check(body.get('confirmReplacement') is True and type(ids) is list and ids,
                      'Confirm archiving and replacing the selected files.')
                c=dict(self.settings,queue=self.settings['queue']+ids)
                validate(c,self.items,None,self.settings)
                check(not set(ids).intersection(a['id'] for a in self.jobs()),'Already encoding this file.')
                self.settings=c
                self.confirmed_replacements.update(ids)
                self.save()
                self.fill()
            elif action=='clearEvents':
                self.events.clear(body.get('version'),body.get('indices'))
            elif action in ('clearHistory','restoreHistory'):
                ids=body.get('jobs')
                check(isinstance(ids,list) and ids and all(isinstance(i,str) for i in ids))
                wanted=set(ids)
                rows=[h for h in self.history if h['job'] in wanted]
                clearing=action=='clearHistory'
                check(len(rows)==len(ids) and all(bool(h.get('cleared'))!=clearing for h in rows),
                      'History changed. Review your selection.')
                for h in rows:
                    replacement=h.get('replacement',{})
                    check(h['job']!=self.checking_playback and replacement.get('status') not in PENDING_IMPORT,
                          'Wait for pending imports and verification to finish.')
                for h in rows:
                    if clearing: h['cleared']=True
                    else: h.pop('cleared',None)
                self.save()
            elif action=='retryFailed':
                jobs=body.get('jobs')
                eligible=self.retryable_jobs()
                check(type(jobs) is list and jobs and all(isinstance(j,str) and j in eligible for j in jobs)
                      and len(set(jobs))==len(jobs),'Failed jobs changed. Refresh History.')
                ids=[eligible[j] for j in jobs]
                check(not self.studio.auto_ids,'Wait for the scheduled run to finish.')
                c=dict(self.settings,queue=self.settings['queue']+ids)
                validate(c,self.items,None,self.settings)
                if self.running and c['auto'] and self.destination['mode']=='replace':
                    check(body.get('confirmReplacement') is True,'Confirm replacement for these files.')
                    self.confirmed_replacements.update(ids)
                self.settings=c
                for i in ids:
                    self.probe_attempts.pop(i,None)
                    self.retry_exclusions.pop(i,None)
                self.save()
                self.fill()
            elif action=='clearQueue':
                self.queue_pause=''
                self.probe_attempts.clear()
                self.settings['queue'].clear()
                self.confirmed_replacements.clear()
                for a in self.jobs(): a['noRetry']=True
                self.save()
            elif action=='skipSetup':
                self.setup_done=True
                self.save()
            elif action in ('save','finishSetup'):
                if action=='finishSetup':
                    c=copy.deepcopy(self.settings)
                    c.update(defaults=body['defaults'],threshold=body['threshold'])
                else:
                    c=body['settings']
                for key in ('codecFilter','resolutionFilter','defaults'):
                    c.setdefault(key,self.settings[key])
                old_by_name={p['name'].casefold():p for p in self.settings['profiles']}
                for index,p in enumerate(c.get('profiles',[])):
                    old=old_by_name.get(str(p.get('name','')).casefold()) or (
                        self.settings['profiles'][index] if index<len(self.settings['profiles']) else None)
                    if old:
                        p.setdefault('audioMode',old['audioMode'])
                        p.setdefault('encoder',old['encoder'])
                        if p['encoder']!=old['encoder']: self.require_encoder(p)
                validate(c,self.items,None,self.settings)
                check(not set(c['queue']).intersection(a['id'] for a in self.jobs()),'Already encoding this file.')
                for p in c['profiles']:
                    if p['name'].casefold() not in old_by_name:
                        self.require_encoder(p)
                for kind,index in c['defaults'].items():
                    previous=self.settings['defaults'][kind]
                    if previous==index: continue
                    self.require_encoder(c['profiles'][index])
                    # Preserve the previous implicit choice for waiting jobs only.
                    for i in set(self.settings['queue']).intersection(c['queue']):
                        m=self.items[str(i)]
                        if m['type']==kind and m['scope'] not in c['saved']:
                            c['choices'].setdefault(str(i),previous)
                if action=='finishSetup': self.setup_done=True
                self.confirmed_replacements.intersection_update(c['queue'])
                for i in set(self.settings['keep']).difference(c['keep']):
                    if self.items[str(i)].pop('reviewSource',None):
                        self.catalog_rev=secrets.token_hex(8)
                self.settings=c
                self.save()
            elif action=='scanFolder':
                check(not self.jobs() or self.destination['mode']!='replace',
                      'Wait for replacement to finish before scanning.')
                self.begin_scan(start,body.get('mediaType'),body.get('scanMode','quick'))
            elif action in ('pauseScan','resumeScan'):
                status=self.scan_info
                check(status['running'] and not self.cancel_scan.is_set(),'No active scan.')
                if action=='pauseScan' and not status['paused']:
                    self.scan_paused_at=time.monotonic()
                    status['paused']=True
                elif action=='resumeScan' and status['paused']:
                    delay=time.monotonic()-self.scan_paused_at
                    self.scan_started+=delay
                    if status['phase']=='checking': self.check_started+=delay
                    status['paused']=False
                    self.scan_control.notify_all()
            elif action=='cancelScan':
                self.cancel_scan.set()
                self.scan_control.notify_all()
            elif action=='detect':
                check(not self.jobs(),'Run detection while idle.')
            elif action=='preview':
                i=body['id']
                check(not self.jobs() and type(i) is int and str(i) in self.items and
                      self.items[str(i)]['available'],'Select an available title while idle.')
                integer(body['position'],0,100)
                self.start(i,body['position'])
            elif action=='discard':
                check(self.preview and not self.jobs())
                self.discard()
                self.save()
            elif action=='approve':
                check(self.preview and not self.jobs())
                self.confirm_destination(body)
                i=self.preview['id']
                m=self.items[str(i)]
                check(m['available'] and plan(self.settings,m)[1]==self.preview['profile'] and
                      self.settings['tune']==self.preview['tune'],'Settings changed. Generate a new preview.')
                check(i not in self.settings['keep'],'Include this file before encoding.')
                self.require_encoder(self.preview['profile'])
                check(stamp(media_path(m),media_root(m))==m['signature'],'Source changed. Scan again.')
                self.start(approved_id=i)
                self.fill()
            elif action=='resumeQueue':
                check(not self.running and self.jobs() and self.settings['auto'] and self.settings['queue']
                      and not self.preview and not self.scan_info['running'] and
                      not any(a['paused'] or a['cancelled'] or a['preview'] for a in self.jobs()),
                      'Resume paused encodes or wait for the current operation to finish.')
                self.confirm_destination(body)
                self.studio.auto_ids.clear()
                self.worker_failures.clear()
                self.running=True
                self.queue_pause=''
                self.save()
                self.fill()
            elif action=='start':
                check(not self.preview,'Review or discard the current preview first.')
                check(not self.jobs() and self.settings['queue'],'Queue empty or already running')
                self.confirm_destination(body)
                self.start_batch()
            elif action in ('pause','stop'):
                a=next((a for a in self.jobs() if a['job']==body.get('job',a['job'])),None)
                check(a and not a.get('publication') and not a['cancelled'],'Job is finishing')
                remote=a.get('worker')
                check(remote in self.pool.tickets if remote else self.proc and self.proc.poll() is None,'Job is finishing')
                if action=='stop':
                    a['cancelled']=True
                    self.pause_queue('An encode was stopped manually.')
                    if not remote: os.killpg(self.proc.pid,signal.SIGKILL)
                else:
                    if not remote: os.killpg(self.proc.pid,signal.SIGCONT if a['paused'] else signal.SIGSTOP)
                    now=int(time.time()*1000)
                    if a['paused']:
                        a['pausedMs']+=now-a.pop('pauseStart')
                    else:
                        a['pauseStart']=now
                    a['paused']=not a['paused']
                    if not a['paused']:self.fill()
                self.save()
            else:
                check(action=='scan' and not self.jobs())
        if action=='detect':
            self.hardware=encoders.detect()
            self.events.emit('Info','App','Hardware detection finished. See Hardware detection for details.')
        if action=='scan':
            self.scan()
        return self.snapshot(catalog=body.get('catalogRev'))

    def require_encoder(self,p):
        kind=p['encoder']
        if kind in encoders.HARDWARE:
            check(self.hardware.get(kind,{}).get('available') or self.pool.eligible(kind), 'Encoder unavailable. Detect hardware or edit the profile.')

    def discard(self):
        if self.preview:
            cleanup(self.preview['job'])
            self.preview=None

    def review_clip(self,body):
        # Resolve both the time and the path from completed job records only.
        with self.lock:
            h=next((x for x in self.history if x['job']==body['job']),None)
            check(h and (h['status']=='Completed' or h.get('healthReview') and h.get('replacement',{}).get('result')))
            report=body['report']
            index=body['index']
            if report=='audioIssue' and h.get('audioIssue') and h.get('healthReview') and index==0:
                seconds=min(37,self.items[str(h['id'])]['min']*30)
            else:
                check(report in ('playback','originalCheck') and type(index) is int and 0<=index<34)
                seconds=h[report]['windows'][index]['start']
            check(type(seconds) in (int,float) and seconds>=0)
            m=self.items[str(h['id'])]
            output=h['detail'].rsplit(' · Original archived at ',1)[0]
            check(body['copy'] in ('original','encoded','replacement'))
            original=body['copy']=='original'
            if original:
                root=Path(self.destination['archive'])
                if h.get('healthReview'):
                    first=(h.get('priorReplacements') or [h['replacement']])[0]
                    path=Path(first['backup'])
                    check(path==root/('shrinkarr-'+h['job']+'-pre-replacement.mkv'))
                else:path=self.archived_path(h,m,root)
                size=m['size']
            elif body['copy']=='replacement':
                result=h['replacement']['result']
                root=media_root(m)
                path=media_path(m).with_name(result['file'])
                check(path.suffix.lower() in EXT and delivery.matches(path,result['signature']))
                size=result['signature'][2]/1e9
            else:
                root=media_root(m)
                path=Path(output)
                check(not h.get('healthReview') and ' · Original archived at ' in h['detail'])
                check(path==media_path(m).with_suffix('.mkv'))
                size=h['out']
        before=stamp(path,root,storage=original)
        check(before[2]==round(size*1e9))
        clip=playback.review_clip(path,seconds)
        check(before==stamp(path,root,storage=original))
        return clip

    @staticmethod
    def archived_path(h,m,root):
        src=Path(h['detail'].rsplit(' · Original archived at ',1)[1])
        expected=root/archive_relative(m)
        alternate=expected.with_name(f"{expected.stem} - {h['job']}{expected.suffix}")
        check(src in (expected,alternate) and src.suffix.lower() in EXT)
        return src

    def check_original(self,h,m,root):
        # The client supplies only a job ID. Restrict reads to the original
        # archive layout, including the collision suffix used by delivery.
        try:
            src=self.archived_path(h,m,root)
            before=stamp(src,root,storage=True)
            check(before[2]==round(m['size']*1e9))
            result=playback.locate(src,{w['kind'] for w in h['playback']['windows']})
            check(before==stamp(src,root,storage=True))
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            result={'failed':True}
        with self.lock:
            self.checking_playback=None
            if any(entry is h for entry in self.history):
                h['originalCheck']=result
                self.save()

    def job_log(self,job,version='',download=False):
        check(JOB_ID.fullmatch(job))
        with self.lock:
            known=[*self.jobs(),self.preview,*self.history[:KEEP_LOGS]]
            check(any(h and h['job']==job for h in known))
            path=safe_dir(job)/'job.log'
            check(path.is_file() and not path.is_symlink())
            stream=path.open('rb')
        with stream:
            info=os.fstat(stream.fileno())
            token=f'{info.st_mtime_ns}-{info.st_size}'
            if download: return stream.read(LOG_LIMIT)
            if token==version: return dict(version=token)
            start=max(0,info.st_size-LOG_VIEW)
            stream.seek(start)
            return dict(version=token,partial=bool(start),text=stream.read(LOG_VIEW).decode(errors='replace'))

    def thumbnail(self,scope):
        check(re.fullmatch('[a-f0-9]{20}',scope))
        with self.lock:
            m=self.by_scope.get(scope) or self.scan_art.get(scope)
            check(m)
        cached=self.art.cached(m)
        if cached:return cached
        # One low-priority extraction at a time, only for visible series.
        with self.thumbs:
            with self.lock:
                m=self.by_scope.get(scope) or self.scan_art.get(scope)
                check(m)
            cache=folder(LAB/'art')
            data=self.art.lookup(m)
            if data: return data
            if 'frame' not in self.art.config['sources']: return None
            path=cache/(scope+'.webp')
            check(path.resolve()==path)
            if not path.is_file():
                src=media_path(m)
                signature=stamp(src,media_root(m))
                if 'signature' in m:
                    check(signature==m['signature'])
                # During discovery a newly seen file has no duration yet.
                # Only read a frame on demand and check the file again afterwards.
                seek=m['min']*19.8 if 'min' in m else 1
                frame=subprocess.run(['nice','-n','19','ffmpeg','-nostdin','-v','error','-threads','2',
                    '-protocol_whitelist','file','-ss',str(seek),'-i',str(src),'-map','0:V:0',
                    '-frames:v','1','-vf','scale=384:216:force_original_aspect_ratio=increase,crop=384:216',
                    '-c:v','libwebp','-quality','68','-f','image2pipe','pipe:1'],
                    capture_output=True,timeout=20,check=True).stdout
                check(frame[:4]==b'RIFF' and len(frame)<160000 and stamp(src,media_root(m))==signature)
                self.art.images.save(path,frame)
                return frame
            return path.read_bytes()

    def retryable_jobs(self):
        # Only the latest attempt at each current library entry can be retried.
        seen=set(self.settings['queue']+self.settings['keep']+[a['id'] for a in self.jobs()])
        result={}
        for h in self.history:
            i=h['id']
            if h.get('preview') or h.get('healthReview') or i in seen:continue
            seen.add(i)
            m=self.items.get(str(i))
            if (h['status']=='Failed' and not h.get('cleared') and not h.get('reviewPublication')
                    and m and m['available'] and not m.get('reviewSource')
                    and h.get('failedSignature',m['signature'])==m['signature']):
                result[h['job']]=i
        return result

    def pause_queue(self,reason):
        self.running=False
        self.queue_pause=reason
        self.events.emit('Warning','Queue','Queue paused. '+reason)

    def confirm_destination(self,body):
        if self.destination['mode']=='replace':
            check(body.get('confirmReplacement') is True,'Confirm archiving and replacing the originals in Queue.')
            first=self.preview['id'] if body['action']=='approve' else self.settings['queue'][0]
            self.confirmed_replacements={first}
            if self.settings['auto']:
                self.confirmed_replacements.update(self.settings['queue'])

    def pending_series(self):
        # Active jobs own their reservation. A stopped, failed or lost job
        # automatically releases it when removed from the running jobs.
        return {a['seriesKey'] for a in self.jobs() if a.get('seriesKey') and 'tuningVersion' not in a}

    def waiting_for_tuning(self):
        pending=self.pending_series()
        if not pending:return 0
        c=self.settings
        return sum(tuning.series_key(m,plan(c,m)[1],c['tune']) in pending
                   for m in (self.items[str(i)] for i in c['queue']))

    def starting_nodes(self):
        """Project the first dispatch using the same ordering and slots as start/fill."""
        if self.jobs() or self.preview:return []
        c=self.settings
        nodes=[]
        pending=set()
        capacity=int(self.pool.config['local'])+sum(
            w['enabled'] and self.pool.online(wid) for wid,w in self.pool.workers.items())
        for i in c['queue']:
            if len(nodes)>=capacity:break
            m=self.items[str(i)]
            p=plan(c,m)[1]
            key=tuning.series_key(m,p,c['tune'])
            if key in pending:continue
            wid=self.slot(m,p,reserved=nodes)
            if wid is not None:
                nodes.append(wid)
                if key and key not in self.series_tuning:pending.add(key)
            # A blocked first title prevents the queue from starting.
            if not nodes or not c['auto']:break
        return nodes

    def slot(self,m,p,preview=False,reserved=()):
        kind=p['encoder']
        local=kind in encoders.CPU or self.hardware.get(kind,{}).get('available')
        if preview:
            return '' if local and not self.active else None
        # Never retry a disconnected assignment on the same worker in this run.
        excluded=self.retry_exclusions.get(m.get('id'),()) if self.running else ()
        ready=[]
        if self.pool.config['local'] and local and not self.active and '' not in reserved:
            ready.append('')
        ready.extend(w for w in self.pool.eligible(kind,media_path(m))
                     if w not in self.remotes and w not in reserved and w not in excluded)
        tried=self.probe_attempts.get(m.get('id'),[]) if self.running else []
        return min(ready,key=tried.count,default=None)

    def fill(self):
        c=self.settings
        if not self.running or not c['auto'] or any(a['paused'] for a in self.jobs()):return
        if self.active and not self.pool.workers:return
        pending=self.pending_series()
        for i in list(c['queue']):
            if self.studio.auto_ids and i not in self.studio.auto_ids:continue
            if self.destination['mode']=='replace' and i not in self.confirmed_replacements:continue
            m=self.items[str(i)]
            p=plan(c,m)[1]
            if self.slot(m,p) is None:continue
            key=tuning.series_key(m,p,c['tune'])
            if key in pending:continue
            try:
                self.start(queued=i)
                if key and key not in self.series_tuning:pending.add(key)
            except FileIssue as e:
                self.skip_file(m,p,str(e))
                continue
            except (ValueError,OSError,KeyError) as e:
                self.pause_queue(f"Could not start {m['title']}. {e}")
                self.save()
                break
            if self.active and len(self.remotes)>=len(self.pool.workers):break

    def skip_file(self,m,p,reason):
        i=m['id']
        self.settings['queue'].remove(i)
        self.confirmed_replacements.discard(i)
        a=dict(id=i,job=secrets.token_hex(8),profile=p,at=int(time.time()*1000))
        entry=record(a,'Failed',reason)
        entry['failedSignature']=m['signature']
        self.remember(entry)
        self.events.emit('Error','Queue',f"{m['title']} skipped. {reason}")
        self.save()

    def start_batch(self):
        try:
            self.start()
        except FileIssue as e:
            m=self.items[str(self.settings['queue'][0])]
            self.running=self.settings['auto']
            self.probe_attempts.clear()
            self.retry_exclusions.clear()
            self.queue_pause=''
            self.current_run=dict(totals(),started=int(time.time()*1000))
            self.skip_file(m,plan(self.settings,m)[1],str(e))
        except (OSError,ValueError) as e:
            self.pause_queue(str(e))
            self.save()
            raise
        self.fill()
        if not self.jobs():
            if self.running and self.settings['queue']:
                self.pause_queue('No compatible encoder is available. Check the workers and media mounts.')
                self.save()
            self.running=False

    def start(self,preview_id=None,position=40,approved_id=None,queued=None):
        self.studio.interrupt()
        c=self.settings
        preview=preview_id is not None
        i=preview_id if preview else (approved_id if approved_id is not None else queued if queued is not None else c['queue'][0])
        m=self.items[str(i)]
        check(not any(media_path(m).is_relative_to(p) for p in self.storage_roots()),
              'This source is inside an output or archive folder. Check the destination and rescan.')
        check_queued_source(m)
        index,p=plan(c,m)
        key=tuning.series_key(m,p,c['tune'])
        check(key not in self.pending_series(),'Already sampling this series.')
        self.require_encoder(p)
        wid=self.slot(m,p,preview)
        check(wid is not None,'Previews need a local encoder.' if preview else
              'No idle compatible encoder for this source. Check Settings and the shared media root.')
        check(all(media_path(self.items[str(other['id'])])!=media_path(m) for other in self.jobs()),'Already encoding this path.')
        job=secrets.token_hex(8)
        if not preview:
            if self.destination['mode']=='replace':
                check(i in self.confirmed_replacements,'Confirm the next replacement in Queue.')
                check(not self.scan_info['running'],'Wait for the scan to finish.')
                self.confirmed_replacements.remove(i)
            delivery_paths(self.destination,m,p,job)
        d=folder(JOBS/job)
        self.discard()
        a=dict(id=i,profile=p,job=job,worker=wid,machine=self.pool.workers[wid]['name'] if wid else NAME,stage='Preparing',pct=0,fps='',eta='',
            paused=False,cancelled=False,at=int(time.time()*1000),log=[],pausedMs=0,
            preview=preview,position=position,tune=c['tune'],rounds=[],protected=None,
            destination=self.destination.copy() if not preview else {})
        if key:
            a.update(seriesKey=key,highTier=p.get('base',index)>=2)
            entry=self.series_tuning.get(key)
            if entry:
                a.update(sharedRF=entry['rf'],rf=entry['rf'],tuningVersion=entry['version'])
        if wid:self.remotes[wid]=a
        else:self.active=a
        if not self.running:
            self.retry_exclusions.clear()
            self.probe_attempts.clear()
            self.worker_failures.clear()
            self.queue_pause=''
            self.current_run=None if preview else dict(totals(),started=a['at'])
        self.running=not preview
        if not preview and i in c['queue']: c['queue'].remove(i)
        self.save()
        threading.Thread(target=self.encode,args=(d,m,index,c['minSavings'],c['tune'],a),daemon=True).start()

    def report(self,line,a=None):
        a=a or self.active
        progress=re.search(r'Encoding: task (\d+) of (\d+),\s*([\d.]+)\s*%',line)
        if progress:
            sampling=a.get('stage','').startswith('Sampling') and progress[2]=='1'
            if not sampling:
                a['stage']='Subtitle scan' if progress[1]!=progress[2] else (
                    'Preview encode' if a.get('preview') else 'Encoding')
            pct=float(progress[3])
            if sampling and a.get('sample'):
                a['samplePct']=pct
                a['pct']=((a['sample']-1)*100+pct)/a['samples']
            else:
                a['pct']=pct
            fps=re.search(r'([0-9.]+) fps',line)
            avg=re.search(r'avg ([0-9.]+) fps',line)
            eta=re.search(r'ETA (\d+)h(\d+)m(\d+)s',line)
            if fps: a['fps']=fps[1]+' fps'
            if avg: a['average']=float(avg[1])
            if eta:
                a['eta']=eta[0]
                a['remaining']=int(eta[1])*3600+int(eta[2])*60+int(eta[3])
            if not sampling and a['stage']=='Encoding' and 'encodeStart' not in a and 'at' in a:
                a['encodeStart']=elapsed(a)
            return
        if line.startswith('@stage '):
            if line=='@stage Verifying' and a.get('average'): a['encodeFPS']=a['average']
            a.update(stage=line[7:],pct=0,fps='',eta='',remaining=None,sample=None,average=None)
        if line.startswith('@sample '):
            _,i,n,*more=line.split()
            a.update(pct=100*(int(i)-1)/int(n),sample=int(i),samples=int(n),samplePct=0,
                     remaining=None,fps='',average=None,eta=f'Sample {i}/{n}')
            if more: a['rf']=float(more[0])
        if line.startswith('@measured '):
            _,rf,kbps=line.split()
            rf,kbps=float(rf),int(kbps)
            check(tuning.valid_rf(a['profile'],rf) and 0<=kbps<=100000000,'Invalid sampling result.')
            a['rounds'].append(dict(rf=rf,kbps=kbps))
        if line.startswith('@plan '):
            _,rf,audio=line.split()
            rf,audio=float(rf),int(audio)
            check(tuning.valid_rf(a['profile'],rf) and 0<=audio<=1000000,'Invalid quality plan.')
            check('audioBudget' not in a and rf==a.get('sharedRF',rf),'Unexpected quality plan.')
            a.update(rf=rf,audioBudget=audio)
            key=a.get('seriesKey')
            if key and 'tuningVersion' not in a and not a['cancelled'] and any(j is a for j in self.jobs()):
                # Both the local process and authenticated workers report this
                # before full encoding. Publish under the same lock as dispatch.
                self.series_tuning[key]=tuning.calibration(a)
                a['tuningVersion']=a['job']
                self.save()
                self.fill()
        # Progress in preview, subtitle and sampling stages is clip-relative.
        seconds=None
        if a.get('stage')=='Encoding' and not a.get('preview') and a.get('pct',0)>0:
            seconds=self.items[str(a['id'])]['min']*60*min(a['pct'],100)/100
        report=a.setdefault('playback',{})
        first=not report
        playback.observe(report,line,seconds)
        if first and report:
            self.events.emit('Warning','Queue',f"Playback issue detected in job {a['job']}. Review the timestamps in Transcode logs.")
        a['log']=(a['log']+[line[:500]])[-35:]

    def publish(self,a,m,tmp):
        src=media_path(m)
        dest,archive=delivery_paths(a['destination'],m,a['profile'],a['job'])
        def verify_source():
            check(stamp(src,media_root(m))==m['signature'],'Source changed during publication. Check the files.')
        def checkpoint(pub):
            with self.lock:
                a['publication']=pub
                self.save()
        def progress(stage):
            with self.lock:
                a.update(stage=stage,pct=0,remaining=None,eta='Finishing',fps='')
        verify_source()
        if archive is None and dest.parent==OUTPUT and tmp.stat().st_dev==OUTPUT.stat().st_dev:
            os.link(tmp,dest)
            return str(dest.relative_to(ROOT))
        backup=delivery.archive_target(archive,archive_relative(m),a['job']) if archive else None
        delivery.publish(src,tmp,dest,backup,a['job'],verify_source,checkpoint,progress)
        return publication_detail(a['publication'])

    def retire(self,m):
        item=self.items[str(m['id'])]
        item['available']=False
        item['unavailableAt']=time.time()
        self.by_scope={item['scope']:item for item in self.items.values() if item['available']}
        self.catalog_rev=secrets.token_hex(8)

    def encode(self,d,m,index,minimum,tune,a):
        wid=a['worker']
        p=a['profile']
        tmp=d/'result.mkv'
        status='Failed'
        out=holder=proc=None
        detail=''
        isolated=False
        publishing=False
        try:
            src=media_path(m)
            check_queued_source(m)
            estimate=(p['max']+max(768,p['audio']))*m['min']*60*125
            reserve=300_000_000 if a['preview'] else max(500_000_000,estimate*1.5 if tune else m['signature'][2])
            check(shutil.disk_usage(d).free>reserve,'Insufficient free space')
            holder=inhibit()
            with self.lock:
                a['protected']=holder is not None
                if not holder:
                    a['log'].append('Sleep protection unavailable. Check host power settings.')
            if not holder:
                self.events.emit('Warning','App','Sleep protection unavailable. Check host power settings.',throttle=True)
            # Protocol 1 workers already accept fixed quality. Send a job-only
            # override, keeping the user's profile and estimates unchanged.
            shared=bool(a.get('seriesKey'))
            if 'sharedRF' in a:
                p=dict(p,rf=a['sharedRF'])
                tune=False
            scope='file' if shared or m['type']=='Movie' or src.parent==media_root(m) else 'series'
            index=p.get('base',index)
            args=engine_args(src,p,index,m['hdr'],minimum,m['min']*60,tune,a['preview'],a['position'],scope,self.hardware,shared)
            env=dict(os.environ,JT_MEDIA_ROOT=str(media_root(m)),TMPDIR=str(d),HOME=str(d),XDG_CACHE_HOME=str(d),XDG_CONFIG_HOME=str(d),LC_ALL='C')
            with (d/'job.log').open('x+b') as log:
                log_line(log,f"{time.strftime('%Y-%m-%d %H:%M:%S %Z')} · {a['job']} · {p['name']} · {p['encoder']} · {p['height']}p")
                log_line(log,f"Input: {src} · {m['codec']} {m['width']}x{m['height']} · {m['kbps']} kbps")
                log_line(log,f"Audio: {p['audioMode']} · Target: {p['min']}–{p['max']} kbps · Sampling: {tune}")
                with self.lock:initial_log=list(a['log'])
                for line in initial_log: log_line(log,line)
                log_line(log,'Encoder: '+a['machine'])
                if shared:
                    log_line(log,'Shared series quality: '+(str(p['rf'])+' reused' if not tune else 'sampling for the cluster'))
                if wid:
                    spec=dict(profile=p,index=index,minimum=minimum,tune=tune,scope=scope,seriesTuning=shared)
                    rc=self.pool.run(a,src,tmp,spec,lambda line:log_line(log,line))
                else:
                    proc=subprocess.Popen(['/usr/bin/bash',str(ROOT/'engine.sh'),*map(str,args)],cwd=d,env=env,
                          stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          text=True,errors='replace',start_new_session=True,
                          pass_fds=getattr(self,'lock_fds',()))
                    with self.lock:
                        self.proc=proc
                    last_check=time.monotonic()
                    for line in proc.stdout:
                        line=line.strip()
                        if not line: continue
                        if not line.startswith('Encoding:'):
                            log_line(log,line)
                        with self.lock:
                            self.report(line)
                        if time.monotonic()-last_check>10:
                            last_check=time.monotonic()
                            with self.lock:a['protected']=bool(holder and holder.poll() is None)
                            check(shutil.disk_usage(d).free>150_000_000,'Disk space low. Encode stopped.')
                    rc=proc.wait()
                log_line(log,f'Encoder process exited with status {rc}')
            check(not a['cancelled'],'Stopped by user')
            if rc==3: status='Rejected'
            if rc and rc!=3:
                # Confirm that a failing encoder still has a reachable source.
                # Storage or publication failures must stop further assignments.
                check_queued_source(m)
                check(shutil.disk_usage(d).free>150_000_000,'Encoder storage is full.')
                check(not a.get('storageFailure'),next((line for line in reversed(a['log'])
                    if line.startswith('Worker error:')),'Worker storage unavailable. Check the mount and free space.'))
                isolated=True
                if a.get('probeTimeout') or (not wid and rc==124 and (d/'.probe-timeout').exists()):
                    a['probeTimeout']=True
                    raise ValueError('FFprobe timed out after 90 seconds.')
            check(rc==0,next((s for s in reversed(a['log']) if 'REJECT:' in s or 'Worker error:' in s),'Encoder failed. See job log.'))
            check(stamp(src,media_root(m))==m['signature'],'Source changed during the encode. Output discarded.')
            if a['preview']:
                verify_video(p,probe(d/'preview.mkv')[1])
                pair=d/'pair.webm'
                seconds,v=probe(pair)
                check(v['codec_name']=='vp9' and seconds>0.5 and pair.stat().st_size<64*1024*1024,
                      'Comparison clip verification failed')
                status='Preview'
                detail='Comparison ready'
            else:
                isolated=True
                seconds,v=probe(tmp,timeout=90)
                verify_video(p,v)
                if wid:
                    check(abs(seconds-m['min']*60)<=2 or remote_duration(tmp,m['min']*60),
                          'Remote duration verification failed.')
                    check(tmp.stat().st_size<=m['signature'][2]*(100-minimum)/100 or not minimum,
                          'Remote output missed the minimum savings.')
                check(tmp.resolve()==tmp and tmp.is_file())
                size=tmp.stat().st_size
                if a['destination']['mode']=='replace' and size>=m['signature'][2]:
                    status='Rejected'
                    raise ValueError('The encode is not smaller. Original retained.')
                isolated=False
                publishing=True
                detail=self.publish(a,m,tmp)
                out=size/1e9
                status='Completed'
        except Exception as e:
            if a['cancelled']: status='Stopped'
            elif a.get('lost'): status='Interrupted'
            detail=str(e)
            if isinstance(e,FileIssue) and not publishing:isolated=True
            if isinstance(e,OSError):isolated=False
            if isinstance(e,subprocess.TimeoutExpired) and not publishing and e.cmd[0]=='ffprobe':
                isolated=True
                a['probeTimeout']=True
                detail=f'FFprobe timed out after {e.timeout} seconds.'
            pub=a.get('publication',{})
            if pub.get('archive') and delivery.verified(Path(pub['archive']),pub,'archive'):
                detail+=' · Archive retained at '+pub['archive']
            if pub and delivery.verified(Path(pub['output']),pub,'output'):
                detail+=' · Review published file at '+pub['output']
            if isinstance(e,subprocess.CalledProcessError) and e.stderr:
                detail+=' · '+e.stderr[-1000:].decode(errors='replace')
        finally:
            if not wid and proc:
                if proc.poll() is None:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid,signal.SIGKILL)
                    proc.wait()
                if proc.stdout:proc.stdout.close()
            release(holder)
            try:
                cleanup(a['job'],status=='Preview')
            except OSError as e:
                detail+=f' · Cleanup deferred until launch ({e})'
            with self.lock:
                if wid:self.remotes.pop(wid)
                else:self.proc=self.active=None
                c=self.settings
                i=m['id']
                retryable=(not publishing and not a.get('publication') and not a['preview']
                           and not a['paused'] and not a.get('noRetry') and not a['cancelled'])
                disconnected=status=='Interrupted' and wid and retryable
                timed_out=status=='Failed' and isolated and a.get('probeTimeout') and retryable
                unchanged=((timed_out or disconnected) and m['available']
                           and self.items.get(str(i),{}).get('signature')==m['signature']
                           and a['destination']==self.destination and plan(c,m)[1]==a['profile'])
                if timed_out and self.running and c['auto'] and unchanged:
                    attempts=self.probe_attempts.setdefault(i,[])
                    if len(attempts)<2:
                        attempts.append(wid)
                        status='Interrupted'
                        detail+=f' Requeued for retry {len(attempts)} of 2.'
                    else:
                        detail+=' Both retries failed. Review this file in History.'
                with contextlib.suppress(OSError):
                    path=d/'job.log'
                    with path.open('r+b' if path.is_file() and not path.is_symlink() else 'x+b') as log:
                        log.seek(0,2)
                        log_line(log,f"{time.strftime('%Y-%m-%d %H:%M:%S %Z')} · {status} · {detail}")
                if status=='Failed' and not isolated and not a['preview']:
                    self.pause_queue(f"{m['title']} on {a['machine']}: {detail[:220]}")
                elif status=='Failed' and isolated and not a['preview']:
                    failed=self.worker_failures.setdefault(wid,set())
                    failed.add(i)
                    if len(failed)>=3 and self.running:
                        self.pause_queue(f"{a['machine']} failed {len(failed)} different files in a row. Check its encoder and logs.")
                elif (status=='Stopped' and self.running) or (status=='Interrupted' and not (disconnected or timed_out)):
                    self.pause_queue(detail)
                if status in ('Stopped','Interrupted') and m['available'] and not a['preview']:
                    if i not in c['queue']: c['queue'].insert(0,i)
                    if self.running and c['auto']:
                        if disconnected:
                            self.retry_exclusions.setdefault(i,set()).add(wid)
                            self.events.emit('Warning','Workers',f"{a['machine']} disconnected. Job {a['job']} requeued. Other compatible nodes can continue.")
                        if unchanged and self.destination['mode']=='replace':
                            self.confirmed_replacements.add(i)
                if status=='Completed':
                    self.worker_failures.pop(wid,None)
                    if a.get('tuningVersion'):
                        entry=self.series_tuning.get(a['seriesKey'])
                        adjusted=tuning.refine(entry,a,int(size*8/seconds/1000))
                        if adjusted is not None:
                            self.events.emit('Info','Queue',f"Shared series quality adjusted from {a['rf']} to {adjusted} after job {a['job']}")
                    if a['destination']['mode']=='replace':
                        self.retire(m)
                    for k in ('choices','ranges'):
                        c[k].pop(str(m['id']),None)
                if status in ('Failed','Rejected','Interrupted'):
                    self.events.emit('Error' if status=='Failed' else 'Warning','Queue',
                                     f"Job {a['job']} {status.lower()}. See Transcode logs for details.")
                entry=record(a,status,detail,out)
                if status=='Failed':
                    entry['failedSignature']=m['signature']
                    if publishing or a.get('publication'):entry['reviewPublication']=True
                if status=='Preview':
                    self.preview=entry
                else:
                    self.remember(entry)
                self.save()
                with contextlib.suppress(OSError):
                    maintain(self.history,self.preview,self.jobs())
                self.fill()
                if not self.jobs():
                    if self.running and c['auto'] and c['queue']:
                        self.pause_queue('Check worker availability and confirm remaining replacements.')
                        self.save()
                    self.running=False
