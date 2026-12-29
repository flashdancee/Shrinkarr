"""Outbound-only worker. The coordinator alone publishes files."""
from concurrent.futures import ThreadPoolExecutor, wait
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import signal
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit

import delivery
import encoders
from scratch import Scratch
from pool import VERSION,SOFTWARE,REVISION,CHUNK,require
from resources import metrics
import worker as w


class CoordinatorDisconnected(ConnectionError):
    """Transport loss only. A media or local I/O error is not a disconnect."""


@contextlib.contextmanager
def sleep_guard():
    # Native workers can use logind directly. In Docker only the optional
    # single-purpose host socket is visible, never a desktop or system bus.
    path=w.LAB/'inhibit.sock'
    if not path.is_socket():
        holder=w.inhibit() if os.getenv('JT_CONTAINER')!='1' else None
        try:
            yield
        finally:
            w.release(holder)
        return
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as lock:
        lock.settimeout(4)
        try:
            lock.connect(str(path))
            if lock.recv(1)!=b'1':
                raise OSError('Sleep lock unavailable')
        except OSError as e:
            lock.close()
            print('Desktop sleep protection unavailable:',e,flush=True)
        yield


class Agent:
    def __init__(self):
        self.url=urlsplit(os.environ['JT_COORDINATOR'])
        require(self.url.scheme in ('http','https') and self.url.hostname and not self.url.username
                and self.url.path in ('','/'),'Invalid coordinator URL')
        self.token=Path(os.getenv('JT_TOKEN_FILE','/run/secrets/worker_token')).read_text().strip()
        self.session=secrets.token_hex(16)
        self.storage=Scratch(w.JOBS)
        self.cleaned=None
        self.hardware=encoders.detect()
        self.codecs=[k for k,v in self.hardware.items() if v['available']]
        for kind in encoders.CPU:
            try:
                subprocess.run(['ffmpeg','-v','error','-nostdin','-f','lavfi','-i','color=s=128x72',
                    '-frames:v','1','-pix_fmt','yuv420p10le' if kind=='x265' else 'yuv420p',
                    '-c:v','lib'+kind,'-f','null','-'],capture_output=True,timeout=15,check=True)
                self.codecs.append(kind)
            except (subprocess.SubprocessError,OSError):
                pass
        print('Verified encoders:',', '.join(self.codecs),flush=True)

    def send(self,data,headers):
        cls=http.client.HTTPSConnection if self.url.scheme=='https' else http.client.HTTPConnection
        conn=cls(self.url.hostname,self.url.port,timeout=20)
        try:
            conn.request('POST','/api/worker',data,dict(headers,Authorization='Bearer '+self.token))
            response=conn.getresponse()
            if response.status!=200:
                raise ValueError('Coordinator returned HTTP '+str(response.status))
            result=json.loads(response.read(65536))
        except (OSError,http.client.HTTPException) as e:
            raise CoordinatorDisconnected(str(e)) from e
        finally:
            conn.close()
        (w.LAB/'heartbeat').touch()
        return result

    def poll(self,**fields):
        protected=[fields['job']] if fields.get('job') else []
        body=dict(session=self.session,version=VERSION,software=SOFTWARE,revision=REVISION,
                  metrics=metrics(),codecs=self.codecs,studio=True,healthModes=True,
                  storage=self.storage.inspect(protected),cleaned=self.cleaned,**fields)
        return self.send(json.dumps(body).encode(),{'Content-Type':'application/json'})

    def upload(self,job,path):
        digest=hashlib.sha256()
        with path.open('rb') as f:
            while True:
                offset=f.tell()
                chunk=f.read(CHUNK)
                if not chunk:break
                digest.update(chunk)
                result=self.send(chunk,{'Content-Type':'application/octet-stream','X-Job':job,
                    'X-Session':self.session,'X-Offset':str(offset)})
                require(result.get('offset')==f.tell())
        return digest.hexdigest()

    def probe_source(self,job,src):
        # The probe can outlive the coordinator's assignment lease. Keep
        # reporting while it reads the file, without starting a second job.
        executor=ThreadPoolExecutor(max_workers=1)
        task=executor.submit(w.probe,src,timeout=90)
        try:
            while not wait([task],timeout=2).done:
                if self.poll(job=job)['action'] not in ('pause','continue'):return None
            while True:
                action=self.poll(job=job)['action']
                if action=='continue':return task.result()
                if action!='pause':return None
                time.sleep(1)
        finally:
            executor.shutdown(wait=task.done(),cancel_futures=True)

    def encode(self,msg):
        job=msg['job']
        d=w.folder(w.safe_dir(job))
        path=d/'result.mkv'
        proc=None
        checking_mount=False
        try:
            root=w.DEFAULT_FOLDER
            rel=Path(msg['path'])
            require(root and root.is_absolute() and root!=Path('/') and not rel.is_absolute()
                    and '..' not in rel.parts and rel.suffix.lower() in w.EXT,'Invalid relative media path')
            src=root/rel
            checking_mount=True
            stamp=w.stamp(src,root)
            require(stamp[2]==msg['size'],'Source size differs. Check that both mounts share the same root.')
            require(stamp[3]==msg['mtime'],'Source timestamp differs. Check SMB/NFS timestamp precision on both mounts.')
            if 'fingerprint' in msg:
                require(delivery.media_fingerprint(src,stamp[2])==msg['fingerprint'],
                        'Source contents differ. Check the relative file path and media mounts.')
            checking_mount=False
            p=msg['profile']
            c=w.initial()
            c['profiles'].append(dict(p,base=msg['index'],name='Assigned job'))
            w.validate(c,{},None)
            w.integer(msg['minimum'],0,100)
            require(p['encoder'] in self.codecs and type(msg['tune']) is bool and msg['scope'] in ('series','file'))
            shared=msg.get('seriesTuning',False)
            require(type(shared) is bool)
            # Health commands probe once in studio.diagnose. Only encodes and
            # Quality Lab previews need engine arguments and source duration.
            needed=0
            if msg.get('task')=='health':
                from studio import task_command
                cmd=task_command(msg,src,None,None)
            else:
                result=self.probe_source(job,src)
                if result is None:return
                seconds,v=result
                args=w.engine_args(src,p,msg['index'],v.get('color_transfer') in ('smpte2084','arib-std-b67'),
                                   msg['minimum'],seconds,msg['tune'],False,40,msg['scope'],self.hardware,shared)
                if msg.get('task'):
                    from studio import task_command
                    cmd=task_command(msg,src,args,seconds)
                else:
                    estimate=(p['max']+max(768,p['audio']))*seconds*125
                    needed=estimate*1.5 if msg['tune'] or shared else stamp[2]
                    cmd=['/usr/bin/bash',str(w.ROOT/'engine.sh'),*map(str,args)]
            if shutil.disk_usage(d).free<=max(500_000_000,needed):raise OSError('Worker scratch space is low')
            env=dict(os.environ,TMPDIR=str(d),HOME=str(d),XDG_CACHE_HOME=str(d),XDG_CONFIG_HOME=str(d),LC_ALL='C')
            proc=subprocess.Popen(cmd,cwd=d,env=env,
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,
                errors='replace',start_new_session=True)
            lines=queue.Queue(maxsize=1024)
            stop_reading=threading.Event()
            def read(pipe):
                def enqueue(item):
                    while not stop_reading.is_set():
                        try:
                            lines.put(item,timeout=.2)
                            return
                        except queue.Full:
                            continue
                for line in pipe:
                    if stop_reading.is_set():break
                    if line.strip():enqueue(line.strip()[:4096])
                enqueue(None)
            threading.Thread(target=read,args=(proc.stdout,),daemon=True).start()
            paused=done=False
            while not done:
                batch=[]
                until=time.monotonic()+1.5
                while len(batch)<100 and time.monotonic()<until:
                    try:line=lines.get(timeout=max(0,until-time.monotonic()))
                    except queue.Empty:break
                    if line is None:
                        done=True
                        break
                    batch.append(line)
                action=self.poll(job=job,lines=batch,bytes=path.stat().st_size if path.exists() else 0)['action']
                if action not in ('continue','pause'):return
                if not done and paused!=(action=='pause'):
                    paused=not paused
                    os.killpg(proc.pid,signal.SIGSTOP if paused else signal.SIGCONT)
                if shutil.disk_usage(d).free<=150_000_000:raise OSError('Worker disk full')
            rc=proc.wait()
            if rc:
                self.poll(job=job,exit=rc,probeTimeout=rc==124 and (d/'.probe-timeout').exists())
                return
            require(w.stamp(src,root)==stamp,'Worker source changed')
            require(path.is_file() and path.resolve()==path)
            checksum=self.upload(job,path)
            self.poll(job=job,exit=0,bytes=path.stat().st_size,digest=checksum)
        except Exception as e:
            print('Job failed',job,type(e).__name__,flush=True)
            timeout=isinstance(e,subprocess.TimeoutExpired) and e.cmd[0]=='ffprobe'
            detail=f'FFprobe timed out after {e.timeout} seconds.' if timeout else str(e)[:250]
            with contextlib.suppress(Exception):
                self.poll(job=job,exit=1,disconnected=isinstance(e,CoordinatorDisconnected),
                          storageFailure=checking_mount or (isinstance(e,OSError) and not isinstance(e,CoordinatorDisconnected)),
                          probeTimeout=timeout,lines=['Worker error: '+detail])
        finally:
            if 'stop_reading' in locals():stop_reading.set()
            if proc and proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):os.killpg(proc.pid,signal.SIGKILL)
                proc.wait()
            if proc:proc.stdout.close()
            w.cleanup(job)
            with contextlib.suppress(OSError):d.rmdir()

    def run(self):
        last=None
        while True:
            try:
                msg=self.poll(waitForJob=True)
                action=msg['action']
                if action!=last:
                    print('Coordinator:',action,flush=True)
                    last=action
                if action=='idle':
                    if msg.get('clean') and msg['clean']!=self.cleaned:
                        self.storage.inspect(age=0)
                        self.cleaned=msg['clean']
                        continue
                    self.storage.automatic(msg.get('hours'))
                    if msg.get('waited'):continue
                if action=='encode':
                    with sleep_guard():
                        self.encode(msg)
                    continue
            except (ValueError,OSError,KeyError,http.client.HTTPException) as e:
                if last!='offline':print('Coordinator unavailable:',str(e)[:150],flush=True)
                last='offline'
            time.sleep(3 if last=='idle' else 8)


if __name__=='__main__':
    os.umask(0o077)
    w.folder(w.LAB)
    w.folder(w.JOBS)
    with (w.LAB/'server.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        for d in w.JOBS.iterdir():
            if w.JOB_ID.fullmatch(d.name) and d.is_dir() and not d.is_symlink():
                w.cleanup(d.name)
                with contextlib.suppress(OSError):d.rmdir()
        def shutdown(*_):
            raise SystemExit
        signal.signal(signal.SIGTERM,shutdown)
        Agent().run()
