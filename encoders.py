"""Live FFmpeg device checks and the HEVC Main 10 hardware pipeline."""
import json
import math
import os
from resources import capacity
from pathlib import Path
import re
import subprocess
import sys

HARDWARE={'qsv':'Intel QSV', 'radeon':'AMD Radeon · VA-API', 'nvenc':'NVIDIA NVENC'}
CPU=('x265','x264')


def video(encoder,node,quality,hdr=False,height=720):
    if encoder not in (*CPU,*HARDWARE) or not 1<=float(quality)<=51:
        raise ValueError('Invalid encoder settings')
    q=str(quality) if encoder in CPU else str(int(float(quality)))
    width={480:854,720:1280,1080:1920}[height]
    if encoder in HARDWARE and height!=720:
        raise ValueError('Invalid hardware encoder or quality')
    init=[]
    fmt='format=p010le'
    if encoder in CPU:
        fmt='format=yuv420p10le' if encoder=='x265' else 'format=yuv420p'
        args=['-c:v','lib'+encoder,'-preset','slow','-crf',q]
        if encoder=='x265':
            # In nested containers x265 can silently disable WPP without a pool.
            params='log-level=error'
            if os.getenv('JT_CONTAINER')=='1':
                params+=f':pools={max(1,math.floor(capacity()))}'
            args+=['-x265-params',params]
    elif encoder in ('radeon','qsv'):
        if not re.fullmatch(r'/dev/dri/renderD\d+',node):
            raise ValueError('Missing render device')
        init=['-init_hw_device','vaapi=va:'+node]
        if encoder=='qsv':
            init+=['-init_hw_device','qsv=qs@va','-filter_hw_device','qs']
            args=['-c:v','hevc_qsv','-preset','veryslow','-global_quality',q]
        else:
            args=['-c:v','hevc_vaapi','-rc_mode','CQP','-qp',q,'-compression_level','1']
        fmt+=',hwupload=extra_hw_frames=64'
    else:
        args=['-c:v','hevc_nvenc','-preset','p6','-tune','hq','-rc','vbr','-cq',q,'-b:v','0']
    # Keep display aspect ratio including anamorphic inputs. Never enlarge.
    vf=['bwdif=mode=send_frame:deint=interlaced']
    if hdr:
        vf+=['zscale=t=linear:npl=100','format=gbrpf32le','zscale=p=bt709',
             'tonemap=tonemap=hable','zscale=t=bt709:m=bt709:r=tv']
        args+=['-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709']
    vf+=[f"scale=w='max(2,trunc(min({width},min(ih,{height})*dar)/2)*2)':h='max(2,trunc(min(min(ih,{height}),{width}/dar)/2)*2)':flags=lanczos",
         'setsar=1',fmt]
    return init,['-vf',','.join(vf),*args,'-profile:v','high' if encoder=='x264' else 'main10','-fps_mode','vfr']


def devices(kind):
    if kind=='nvenc':
        yield ''
        return
    for dev in sorted(Path('/dev/dri').glob('renderD*')):
        try:
            vendor=(Path('/sys/class/drm')/dev.name/'device/vendor').read_text().strip()
        except OSError:
            # Avoid attributing an unknown or Intel VA-API encoder to AMD.
            continue
        if vendor=={'qsv':'0x8086','radeon':'0x1002'}[kind]:
            yield str(dev)


def probe_encoder(kind,node):
    init,options=video(kind,node,28)
    p=subprocess.run(['ffmpeg','-nostdin','-v','error',*init,'-f','lavfi','-i',
        'testsrc2=s=1280x720:r=25','-frames:v','6',*options,'-f','hevc','pipe:1'],
        capture_output=True,timeout=12)
    if p.returncode or not p.stdout:
        raise ValueError(p.stderr.decode(errors='replace').strip()[:1000] or 'No output from GPU test')
    r=subprocess.run(['ffprobe','-v','error','-f','hevc','-i','pipe:0','-show_entries',
        'stream=codec_name,profile,pix_fmt,width,height','-of','json'],input=p.stdout,
        capture_output=True,timeout=5,check=True)
    v=json.loads(r.stdout)['streams'][0]
    return (v['codec_name'],v['profile'],v['pix_fmt'],v['width'],v['height'])==(
        'hevc','Main 10','yuv420p10le',1280,720)


def detect():
    result={}
    for kind in HARDWARE:
        reason='No matching render device'
        diagnostics=[]
        for node in devices(kind):
            reason='Main 10 test failed. Check drivers and device access.'
            try:
                if probe_encoder(kind,node):
                    result[kind]=dict(available=True,node=node,detail='Main 10 verified')
                    break
            except (OSError,subprocess.SubprocessError,KeyError,IndexError,ValueError) as e:
                diagnostics.append(f"{node or kind}: {str(e)[:1000]}")
        result.setdefault(kind,dict(available=False,detail=reason,diagnostics=diagnostics))
    return result


COPY_SUBTITLES={'subrip','srt','ass','ssa','webvtt','hdmv_pgs_subtitle','dvd_subtitle'}
TEXT_SUBTITLES={'mov_text','tx3g','eia_608'}


def subtitles(src):
    info=subprocess.run(['ffprobe','-v','error','-protocol_whitelist','file','-select_streams','s',
        '-show_entries','stream=index,codec_name:stream_tags=language,title:stream_disposition=forced','-of','json','--',src],
        stdout=subprocess.PIPE,check=True,timeout=45)
    args=[]
    index=0
    for s in json.loads(info.stdout)['streams']:
        tags=s.get('tags') or {}
        lang=tags.get('language','und').strip().lower()
        cname=s.get('codec_name','unknown').lower()
        track=f"Subtitle #{s['index']} · {cname} · {lang}"
        if lang.split('-')[0] not in ('eng','en','english'):
            print(track+' · skipped by language',file=sys.stderr)
            continue
        if cname in TEXT_SUBTITLES:
            codec='srt'
        elif cname in COPY_SUBTITLES:
            codec='copy'
        else:
            print(track+' · skipped unsupported MKV subtitle codec',file=sys.stderr)
            continue
        forced=s.get('disposition',{}).get('forced') or re.search(r'(?i)forced|foreign',tags.get('title',''))
        print(track+' · '+codec+(' · forced' if forced else ''),file=sys.stderr)
        args+=['-map','0:'+str(s['index']),f'-c:s:{index}',codec,
               f'-disposition:s:{index}','-default+forced' if forced else '-default']
        index+=1
    print(f'Selectable English subtitles: {index}',file=sys.stderr)
    return args


def encode(kind,node,src,out,q,hdr,mode,offset,length,height,*audio):
    init,options=video(kind,node,q,hdr=='1',int(height))
    args=['ffmpeg','-hide_banner','-loglevel','level+warning','-nostdin','-nostats','-progress','pipe:1','-n',*init]
    if mode!='full': args+=['-ss',offset]
    args+=['-protocol_whitelist','file','-i',src,'-map','0:V:0',*options]
    # Drop passthrough audio packets between the previous keyframe and sample start.
    if mode=='sample': args+=['-ss','0']
    if mode!='full': args+=['-t',length,'-map_chapters','-1']
    if mode!='preview': args+=audio
    if mode=='full': args+=subtitles(src)
    print(f"FFmpeg {mode} · {' '.join(init+options)}",file=sys.stderr,flush=True)
    duration=max(0.001,float(length))
    with subprocess.Popen([*args,out],stdout=subprocess.PIPE,text=True) as proc:
        fps='0'
        for line in proc.stdout:
            k,_,value=line.strip().partition('=')
            if k=='fps': fps=value
            if k=='out_time_us' and value.isdigit():
                pct=min(100,int(value)/10000/duration)
                print(f'Encoding: task 1 of 1, {pct:.2f} % ({fps} fps, avg {fps} fps)',flush=True)
        return proc.wait()


if __name__=='__main__':
    if len(sys.argv)==1:
        print(json.dumps(detect(),indent=2))
    else:
        sys.exit(encode(*sys.argv[1:]))
