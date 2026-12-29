"""Small pull-based encoder pool. All assignments are owned by the Lab lock."""
import contextlib
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import threading
import time

import delivery
import encoders
import scratch

VERSION=1  # Wire protocol. Compatible releases can run together.
SOFTWARE='1.2.2'
REVISION=os.getenv('JT_REVISION','')
if not re.fullmatch('[0-9a-f]{40}',REVISION):
    REVISION=''
CHUNK=4*1024**2
# Idle workers poll every three seconds. Withhold new assignments after
# two missed polls, but give an existing attempt longer to finish or recover.
LATE=7
OFFLINE=15
STALE=45


def require(ok,message='Invalid worker request'):
    if not ok:
        raise ValueError(message)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Pool:
    def __init__(self,lab,directory,root):
        self.lab=lab
        self.path=directory/'workers.json'
        self.root=root
        self.config=dict(local=True,workers={})
        if self.path.exists():
            try:
                self.config=json.loads(self.path.read_text())
            except (OSError,ValueError):
                with contextlib.suppress(OSError):
                    self.path.replace(self.path.with_suffix('.corrupt'))
                lab.events.emit('Error','Workers','Saved worker configuration was unreadable and backed up.')
        self.workers=self.config['workers']
        self.live={}
        self.tickets={}
        self.changed=threading.Condition(lab.lock)
        self.storage=scratch.Scratch(directory/'jobs')
        self.clean_requests={}

    def protected(self):
        diagnostics=self.lab.studio.active.values() if hasattr(self.lab,'studio') else ()
        return [a['job'] for a in [*self.lab.jobs(),self.lab.preview,*diagnostics] if a]

    def maintenance(self):
        while True:
            with self.lab.lock:
                self.check_connections()
                self.storage.automatic(self.config.get('cleanupHours',24),self.protected())
            time.sleep(3)

    def check_connections(self):
        now=time.monotonic()
        for wid,r in self.live.items():
            if now-r['seen']>=OFFLINE and not r.get('offline'):
                r['offline']=True
                self.lab.events.emit('Warning','Workers',self.workers[wid]['name']+' offline · no heartbeat for 15 seconds')

    def save(self):
        tmp=self.path.with_name('workers-'+secrets.token_hex(8))
        with os.fdopen(os.open(tmp,os.O_EXCL|os.O_CREAT|os.O_WRONLY,0o600),'w') as f:
            json.dump(self.config,f)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(self.path)

    def configure(self,body):
        with self.lab.lock:
            action=body['action']
            wid=body.get('id')
            out={}
            if action=='cleanupPolicy':
                hours=body['hours']
                require(type(hours) is int and hours in scratch.HOURS)
                self.config['cleanupHours']=hours
                self.storage.next_check=0
            elif action=='clean':
                if wid not in ('',None):
                    require(wid in self.workers and self.online(wid) and wid not in self.lab.remotes
                            and self.live[wid].get('storage') and not self.live[wid]['storage'].get('error'),
                            'Worker must be online and idle with storage available.')
                    self.clean_requests[wid]=secrets.token_hex(8)
                else:
                    result=self.storage.inspect(self.protected(),age=0)
                    require(not result.get('error'),'Could not clean every temporary file. Check permissions.')
                self.lab.events.emit('Info','Workers','Temporary file cleanup requested on '+(self.workers[wid]['name'] if wid else 'coordinator'))
                return dict(pool=self.public())
            elif action=='add':
                name=body['name'].strip()
                require(re.fullmatch(r'[\w][\w .()-]{0,39}',name),'Choose a worker name of 1–40 characters.')
                require(self.root is not None and self.root!=Path('/'),'Set a media root before pairing a worker.')
                require(len(self.workers)<32 and all(w['name'].casefold()!=name.casefold() for w in self.workers.values()),'Worker name taken or worker limit reached.')
                wid=secrets.token_hex(8)
                token=wid+'.'+secrets.token_urlsafe(32)
                self.workers[wid]=dict(name=name,enabled=True,hash=digest(token))
                out=dict(token=token,id=wid)
            elif action=='local':
                require(type(body['enabled']) is bool)
                self.config['local']=body['enabled']
            else:
                require(wid in self.workers,'Unknown worker')
                if action=='remove':
                    require(wid not in self.lab.remotes,'Stop the assigned job first.')
                    del self.workers[wid]
                    self.live.pop(wid,None)
                    self.clean_requests.pop(wid,None)
                else:
                    require(action=='enable' and type(body['enabled']) is bool)
                    self.workers[wid]['enabled']=body['enabled']
            self.save()
            self.lab.events.emit('Info','Workers','Worker settings updated · '+action)
            return dict(pool=self.public(),**out)

    def online(self,wid):
        row=self.live.get(wid)
        return bool(row and time.monotonic()-row['seen']<LATE and row['version']==VERSION)

    def public(self):
        rows=[]
        now=time.monotonic()
        for wid,w in self.workers.items():
            r=self.live.get(wid,{})
            age=max(0,int(now-r['seen'])) if r else None
            online=age is not None and age<LATE and r['version']==VERSION
            status=('Awaiting heartbeat' if not r else 'Offline' if age>=OFFLINE else
                    'Update required' if r['version']!=VERSION else 'Delayed' if age>=LATE else
                    'Working' if wid in self.lab.remotes else 'Ready' if w['enabled'] else 'Disabled')
            rows.append(dict(id=wid,name=w['name'],enabled=w['enabled'],status=status,
                software=r.get('software',''),revision=r.get('revision',''),version=r.get('version'),
                online=online,lastSeenSeconds=age,address=r.get('address',''),codecs=r.get('codecs',[]),
                storage=r.get('storage') if online else None,cleaning=wid in self.clean_requests,
                cpu=r.get('cpu'),ram=r.get('ram'),cores=r.get('cores')))
        return dict(storage=self.storage.inspect(self.protected()),cleanupHours=self.config.get('cleanupHours',24),
                    local=self.config['local'],root=str(self.root or ''),workers=rows,version=VERSION,
                    software=SOFTWARE,revision=REVISION)

    def eligible(self,kind,src=None):
        if not self.root or self.root==Path('/') or (src and not src.is_relative_to(self.root)):
            return []
        return [wid for wid,w in self.workers.items() if w['enabled'] and self.online(wid)
                and kind in self.live[wid]['codecs']]

    def auth(self,token):
        wid=token.partition('.')[0]
        with self.lab.lock:
            if wid not in self.workers or not hmac.compare_digest(self.workers[wid]['hash'],digest(token)):
                raise PermissionError('Unknown worker.')
        return wid

    def poll(self,wid,msg,address):
        with self.changed:
            require(wid in self.workers)
            session=msg['session']
            require(re.fullmatch('[0-9a-f]{32}',session))
            r=self.live.get(wid)
            now=time.monotonic()
            if r and r['session']!=session and now-r['seen']<OFFLINE:
                return dict(action='duplicate')
            codecs=[k for k in (*encoders.CPU,*encoders.HARDWARE) if k in msg['codecs']]
            metrics=msg.get('metrics',{})
            # Optional since protocol 1 also covers agents predating version reports.
            def label(key,pattern):
                value=msg.get(key)
                return value if isinstance(value,str) and re.fullmatch(pattern,value) else ''
            require(type(msg['version']) is int and 0<=msg['version']<=65535)
            def number(k):
                n=metrics.get(k)
                return n if type(n) in (float,int) and 0<=n<=1024 else None
            recovered=not self.online(wid) or r['codecs']!=codecs
            if not r or now-r['seen']>=OFFLINE:
                self.lab.events.emit('Info','Workers',self.workers[wid]['name']+' connected · '+', '.join(codecs))
            self.live[wid]=dict(seen=now,address=address,session=session,codecs=codecs,studio=msg.get('studio') is True,
                healthModes=msg.get('healthModes') is True,
                software=label('software',r'[0-9]{1,5}(?:\.[0-9]{1,5}){2}'),
                revision=label('revision',r'[0-9a-f]{40}'),
                storage=scratch.remote_stats(msg.get('storage')),
                version=msg['version'],cpu=number('cpu'),ram=number('ram'),cores=number('cores'))
            if msg['version']!=VERSION:
                return dict(action='upgrade')
            t=self.tickets.get(wid)
            job=msg.get('job')
            if not job and not t and recovered and self.workers[wid]['enabled'] and wid not in self.lab.remotes:
                # A worker may finish starting just after the user starts a queue.
                # Fill before waiting so it picks up the ticket immediately.
                self.lab.fill()
                if wid in self.lab.remotes:
                    self.lab.events.emit('Info','Workers',self.workers[wid]['name']+' joined the running queue')
                t=self.tickets.get(wid)
            waited=False
            if not job and msg.get('waitForJob') is True and (not t or t['done'] or t['active']['cancelled']):
                # Keep the normal three-second heartbeat cadence but let a new
                # assignment wake the idle worker, even during ticket cleanup.
                def ready():
                    ticket=self.tickets.get(wid)
                    return (wid not in self.workers or wid in self.clean_requests or
                            bool(ticket and not ticket['done'] and not ticket['active']['cancelled']))
                waited=not self.changed.wait_for(ready,timeout=3)
                require(wid in self.workers and self.live[wid]['session']==session)
                now=time.monotonic()
                self.live[wid]['seen']=now
                t=self.tickets.get(wid)
                if t and (t['done'] or t['active']['cancelled']):t=None
            if not t:
                if job:return dict(action='stop')
                if wid in self.clean_requests and msg.get('cleaned')==self.clean_requests[wid]:
                    self.clean_requests.pop(wid)
                    report=self.live[wid]['storage']
                    failed=not report or report.get('error')
                    self.lab.events.emit('Warning' if failed else 'Info','Workers',
                        self.workers[wid]['name']+(' cleanup failed' if failed else ' cleanup complete'))
                return dict(action='idle',hours=self.config.get('cleanupHours',24),clean=self.clean_requests.get(wid),waited=waited)
            a=t['active']
            if t['done'] or a['cancelled']:
                return dict(action='stop')
            if not job:
                if t['spec'].get('task') and (msg.get('studio') is not True or
                        (t['spec'].get('depth','deep')!='deep' and msg.get('healthModes') is not True)):
                    t.update(done=True,rc=1)
                    self.changed.notify_all()
                    return dict(action='idle')
                if t['session'] or a['profile']['encoder'] not in codecs:
                    return dict(action='idle')
                t['session']=session
                t['seen']=now
                return dict(action='encode',job=a['job'],**t['spec'])
            if job!=a['job'] or t['session']!=session:
                return dict(action='stop')
            t['seen']=now
            for line in msg.get('lines',[])[:512]:
                if not isinstance(line,str):continue
                line=line[:4096]
                if not line.startswith('Encoding:'):
                    t['write'](line)
                if not t['spec'].get('task'): self.lab.report(line,a)
            if type(msg.get('bytes')) is int and msg['bytes']>=0:
                a['bytes']=msg['bytes']
            if 'exit' in msg:
                rc=msg['exit']
                require(type(rc) is int)
                if rc==0:
                    require(t['offset']>0 and msg['bytes']==t['offset'] and
                            msg['digest']==t['digest'].hexdigest(),'Incomplete upload')
                    t['file'].flush()
                # Only an explicit probe timeout can use the bounded retry
                # path. Old agents and ordinary encoder exits do not opt in.
                if rc and not t['spec'].get('task'):
                    if msg.get('storageFailure') is True:a['storageFailure']=True
                    elif msg.get('probeTimeout') is True:a['probeTimeout']=True
                t.update(done=True,rc=rc,disconnected=rc!=0 and msg.get('disconnected') is True)
                self.changed.notify_all()
                return dict(action='accepted')
            return dict(action='pause' if a['paused'] else 'continue')

    def upload(self,wid,job,session,offset,chunk):
        with self.changed:
            t=self.tickets.get(wid)
            require(t and t['session']==session and t['active']['job']==job and not t['done']
                    and not t['active']['cancelled'] and not t.get('uploading')
                    and offset==t['offset'] and 0<len(chunk)<=CHUNK,
                    'Expired or out-of-order upload')
            require(offset+len(chunk)<=t['limit'],'Transfer exceeds storage limit')
            t['uploading']=True
            stream=t['file']
            digest=t['digest']
        try:
            if shutil.disk_usage(stream.name).free<=len(chunk)+150_000_000:
                raise OSError('Coordinator storage is full.')
            stream.write(chunk)
            digest.update(chunk)
        except OSError as e:
            with self.changed:
                t['uploading']=False
                t['storage_error']=str(e)
                t['done']=True
                self.changed.notify_all()
            raise ValueError('Transfer exceeds storage limit') from e
        with self.changed:
            t['uploading']=False
            self.changed.notify_all()
            now=time.monotonic()
            if wid in self.live:
                self.live[wid].update(seen=now,offline=False)
            t['offset']+=len(chunk)
            t['seen']=now
            t['active']['stage']='Receiving encode'
            t['active']['pct']=100*t['offset']/max(t['offset'],t['active'].get('bytes',0))
            return dict(offset=t['offset'])

    def run(self,a,src,tmp,spec,write):
        wid=a['worker']
        info=src.stat()
        spec.update(path=str(src.relative_to(self.root)),size=info.st_size,mtime=info.st_mtime_ns,
                    fingerprint=delivery.media_fingerprint(src,info.st_size))
        with tmp.open('xb') as f, self.changed:
            while wid in self.tickets:
                self.changed.wait(.2)
            if a['cancelled']:return 1
            a['stage']='Waiting for worker'
            t=self.tickets[wid]=dict(active=a,spec=spec,seen=time.monotonic(),session=None,done=False,
                uploading=False,write=write,file=f,offset=0,limit=max(spec['size']*2,512*1024**2),digest=hashlib.sha256())
            self.changed.notify_all()
            if spec.get('task')=='health': t['limit']=32768
            elif spec.get('task')=='sample': t['limit']=128*1024**2
            try:
                while not t['done'] and not a['cancelled']:
                    if time.monotonic()-t['seen']>STALE:
                        t['disconnected']=True
                        break
                    self.changed.wait(1)
                while t['uploading']:
                    self.changed.wait(.1)
                if 'storage_error' in t:raise OSError(t['storage_error'])
                if t.get('disconnected') and not a['cancelled']:
                    a['lost']=True
                    raise ValueError('Worker disconnected. Job returned to the queue.')
                return t.get('rc',1)
            finally:
                while t['uploading']:
                    self.changed.wait(.1)
                del self.tickets[wid]
                self.changed.notify_all()
