"""Bounded playback warnings, independent of transcode success or failure."""
import re
import subprocess
import threading
import time

# Match decoder symptoms, not generic severity tags (e.g. x265 NUMA errors).
DAMAGE = re.compile(
    r'error (?:(?:while|when|during) )?decoding|corrupt(?:ed)? (?:decoded |input )?(?:frame|packet)|'
    r'packet corrupt|concealing .* errors|missing reference picture|invalid nal unit|'
    r'invalid data found when processing input|decode_slice_header error|'
    r'could not find ref with poc|damaged (?:frame|macroblock)|crc mismatch', re.I)
TIMING = re.compile(r'non[- ]?monoton(?:ic|ous|ically increasing) (?:dts|timestamps)|'
                    r'(?:dts|timestamp) discontinuity|invalid dts', re.I)
AUDIO = re.compile(r'\b(?:audio|aist|aost|aac|ac3|eac3|dca|mp3|flac|opus|vorbis|truehd)\b', re.I)
VIDEO = re.compile(r'\b(?:video|vist|vost|h264|hevc|mpeg[124]video|av1|vp9|vp8|nal|macroblock)\b', re.I)
LIMIT = 32

# A release name is a hint only. In particular, "AD" on its own can be a
# year suffix, a release group or part of the title.
DESCRIPTION = re.compile(r'\b(?:audio (?:descript(?:ion|ive)|described)|descriptive (?:audio|video)|described (?:audio|video)|video description|visually impaired)\b',re.I)
AUDIO_ISSUES = ('only','preferred','possible','missing')


def description_hint(text):
    return bool(DESCRIPTION.search(re.sub(r'[\W_]+',' ',text)))


def audio_tracks(streams):
    """Keep audio stream order so list positions match FFmpeg's 0:a:N."""
    tracks=[]
    for s in streams:
        if s.get('codec_type')!='audio': continue
        tags={k.lower():v for k,v in s.get('tags',{}).items()}
        flags=s.get('disposition',{})
        language=tags.get('language','und').strip().lower()[:24] or 'und'
        visual=bool(flags.get('visual_impaired'))
        described=visual
        commentary=bool(flags.get('comment'))
        reasons=['Visual impairment flag set.' if visual else 'No visual impairment flag.']
        if commentary:reasons.append('Commentary flag set.')
        for k,label in [('title','Title'),('handler_name','Handler')]:
            t=tags.get(k,'').strip()
            if not t:continue
            reasons.append(f'{label} “{t[:100]}”.')
            if description_hint(t) or re.search(r'(?i:\bdescriptive\b)|\bAD\b',t):described=True
            if re.search(r'\bcommentary\b',t,re.I):commentary=True
        if described:kind='Descriptive'
        elif commentary:kind='Commentary'
        elif language not in ('und','unk','zxx') and re.search(r'\b(?:main|standard|original|regular)\b',tags.get('title',''),re.I):
            kind='Standard'
        else:
            kind='Unknown'
            reasons.append('No clear track type in the metadata.')
        tracks.append(dict(language=language,codec=s.get('codec_name','')[:24],
                           channels=s.get('channels'),layout=s.get('channel_layout','')[:32],
                           default=bool(flags.get('default')),kind=kind,reason=' '.join(reasons)))
    return tracks


def track_status(tracks,name):
    """Classify the entire file, independently of which track is default."""
    if not tracks:return 'missing'
    if all(t['kind']=='Descriptive' for t in tracks):return 'only'
    english={t['kind'] for t in tracks if t['language'].split('-')[0] in ('eng','en','english')}
    regular=bool(english & {'Standard','Unknown'})
    if any(t['kind']=='Descriptive' for t in tracks):
        if regular:return 'standard'
        if 'Descriptive' in english:return 'preferred'
        return 'unknown'
    if description_hint(name):return 'possible'
    return 'standard' if regular else 'unknown'


def audio_status(streams,name):
    return track_status(audio_tracks(streams),name)


def observe(report, line, seconds=None):
    if TIMING.search(line):
        kind = 'timing'
    elif DAMAGE.search(line):
        kind = 'audio' if AUDIO.search(line) else 'video' if VIDEO.search(line) else 'media'
    else:
        return
    windows = report.setdefault('windows', [])
    t = None if seconds is None else round(max(0, seconds), 3)
    for window in reversed(windows):
        if window['kind'] != kind:
            continue
        if t is None and window['start'] is None:
            return
        if t is not None and window['start'] is not None and window['start']-2 <= t <= window['end']+8:
            window['start'] = min(window['start'], t)
            window['end'] = max(window['end'], t)
            return
    if len(windows) < LIMIT:
        windows.append(dict(kind=kind, start=t, end=t))
    else:
        report['truncated'] = True


def retained(lines):
    # Old logs omit progress. Sample percentages are relative to a short clip.
    report = {}
    for line in lines:
        observe(report, line)
    return report


def locate(path, kinds, expected=None, *, clip=None, progress=None):
    """Decode only the affected streams to a null sink. No temporary media."""
    audio = bool(kinds - {'video'})
    video = bool(kinds - {'audio'})
    args = ['nice', '-n', '19', 'ffmpeg', '-nostdin', '-hide_banner', '-nostats',
            '-loglevel', 'repeat+level+info', '-protocol_whitelist', 'file',
            '-threads', '1', '-i', str(path), '-filter_threads', '1']
    offset=0
    if clip:
        offset,duration=clip
        args[args.index('-i'):args.index('-i')]=['-ss',str(offset),'-t',str(duration)]
    if audio:
        args += ['-map', '0:a?', '-af', 'ashowinfo']
    if video:
        args += ['-map', '0:V:0?', '-vf', 'showinfo=checksum=0']
    report = {}
    pts = {}
    mark=0
    with subprocess.Popen([*args, '-f', 'null', '-'], stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, text=True, errors='replace') as proc:
        timer = threading.Timer(3600, proc.kill)
        timer.start()
        try:
            for line in proc.stderr:
                if 'showinfo' in line and 'pts_time:' in line:
                    match = re.search(r'pts_time:\s*(-?\d+(?:\.\d+)?)', line)
                    if match:
                        stream='audio' if 'ashowinfo' in line else 'video'
                        seconds=float(match[1])
                        if expected and stream=='video' and stream in pts and abs(seconds-pts[stream])>3:
                            observe(report,'timestamp discontinuity',pts[stream])
                        pts[stream]=seconds
                        if progress and stream=='video' and seconds-mark>=10:
                            progress(seconds)
                            mark=seconds
                elif '[error]' in line or '[warning]' in line or '[fatal]' in line:
                    kind = 'audio' if AUDIO.search(line) else 'video' if VIDEO.search(line) else None
                    at=pts.get(kind, max(pts.values(), default=None))
                    if at is not None:at+=offset
                    observe(report, line, at)
                    if expected and ('[error]' in line or '[fatal]' in line) and not DAMAGE.search(line):
                        observe(report,'error decoding media',at)
            rc=proc.wait()
            if expected:
                if rc or 'video' not in pts: raise ValueError('Incomplete decode')
                if 'audio' not in pts: report.setdefault('windows',[]).append(dict(kind='no audio',start=0,end=0))
                if pts['video']+min(3,expected*.5)<expected:
                    report.setdefault('windows',[]).append(dict(kind='short video',start=offset+pts['video'],end=offset+pts['video']))
            elif rc: raise ValueError('Playback check failed')
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
    return report


_review_slot = threading.BoundedSemaphore(1)


def review_clip(path, seconds, *, track=None, cancel=None):
    """Produce a short, browser-playable copy in memory, one request at a time."""
    # Let a cancelled preview release its slot when switching scenes or tracks.
    if not _review_slot.acquire(timeout=2 if cancel else 0):
        raise ValueError('Another review clip is being prepared.')
    try:
        if cancel and cancel.is_set():raise ValueError('Review cancelled.')
        args=[
            'ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file',
            '-ss', str(max(0, seconds - 7) if track is None else seconds), '-threads', '2', '-i', str(path),
            '-t', '20', '-map', '0:V:0', '-map', '0:a:0?' if track is None else f'0:a:{track}', '-map_metadata', '-1',
            '-vf', "scale=-2:'min(720,ih)'", '-c:v', 'libx264', '-threads', '2',
            '-preset', 'veryfast', '-crf', '19', '-maxrate', '5M', '-bufsize', '5M',
            '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ac', '2', '-b:a', '160k',
            '-movflags', 'frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4', 'pipe:1'
        ]
        with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
            deadline=time.monotonic()+60
            try:
                while True:
                    if cancel and cancel.is_set():raise ValueError('Review cancelled.')
                    try:
                        clip,_=proc.communicate(timeout=.15 if cancel else 60)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic()>=deadline:raise
            finally:
                if proc.poll() is None:proc.kill()
        if proc.returncode or b'mdat' not in clip:
            raise ValueError('No playable frames.')
        return clip
    finally:
        _review_slot.release()


def audio_digest(path):
    """Hash the first compressed audio stream, independent of the video and container."""
    result = subprocess.run([
        'nice','-n','19','ffmpeg','-nostdin','-v','error','-protocol_whitelist','file',
        '-i',str(path),'-map','0:a:0','-c:a','copy','-f','hash','-hash','sha256','-'
    ],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=900)
    match = re.fullmatch(rb'SHA256=([0-9a-f]{64})\s*',result.stdout)
    if result.returncode or result.stderr or not match:
        return None
    return match[1].decode()


def check_windows(path, history):
    """Check the reported intervals, merging overlaps and bounding total work."""
    points=set()
    incomplete=False
    original=history.get('originalCheck') or {}
    # Encoder progress can be missing before the first frame. A complete
    # archive decode supplies the locations for that specific warning type.
    located={w.get('kind') for w in original.get('windows',[]) if w.get('start') is not None}
    located.intersection_update(('audio','video','timing'))
    for report in (history.get('playback'),original):
        if not report: continue
        incomplete |= bool(report.get('truncated') or report.get('failed'))
        for w in report.get('windows',[]):
            if w.get('start') is None:
                if report is original or w.get('kind') not in located:
                    incomplete=True
                continue
            start=w['start']
            end=w.get('end') or start
            points.update((start,end))
            if end-start>14: incomplete=True
    windows=[]
    for t in sorted(points):
        if windows and t-windows[-1][0]<=10:
            windows[-1][1]=t
        else:
            windows.append([t,t])
    checked=[]
    for first,last in windows[:LIMIT]:
        start=max(0,first-7)
        result=subprocess.run([
            'nice','-n','19','ffmpeg','-nostdin','-v','level+warning','-nostats','-progress','pipe:1',
            '-protocol_whitelist','file','-ss',str(start),'-threads','2','-i',str(path),
            '-t',str(last-start+8),'-map','0:V:0','-map','0:a:0?','-f','null','-'
        ],capture_output=True,text=True,errors='replace',timeout=90)
        errors=retained(result.stderr.splitlines())
        kinds=sorted({w['kind'] for w in errors.get('windows',[])})
        times=re.findall(r'^out_time_us=(\d+)',result.stdout,re.M)
        frames=re.findall(r'^frame=(\d+)',result.stdout,re.M)
        covered=bool(times and frames and int(frames[-1]) and int(times[-1])/1e6>=last-start)
        if result.returncode or (re.search(r'\[(error|fatal)\]',result.stderr) and not kinds):
            covered=False
        if not covered: incomplete=True
        checked.append(dict(start=first,end=last,kinds=kinds,covered=covered))
    return checked, bool(incomplete or not windows or len(windows)>LIMIT)
