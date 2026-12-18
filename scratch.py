"""Account for work files without traversing the library or following links."""
import os
import re
import shutil
import stat
import time

HOURS=(0,1,24,168)
TEMP=re.compile(r'(?:result\.mkv|preview\.mkv|pair\.webm|rftune-\d+-\d+\.mkv)')


class Scratch:
    def __init__(self,root):
        self.root=root
        self.cached=None
        self.next_check=0
        self.last=None

    def inspect(self,protected=(),*,age=None):
        """Caller owns the queue lock, or is the worker's single idle loop."""
        protected=frozenset(protected)
        now=time.monotonic()
        if age is None and self.cached and self.cached[0]==protected and self.cached[1]>now:
            return self.cached[2]
        data=dict(path=str(self.root),working=0,logs=0,leftovers=0,count=0,other=0)
        removed=0
        try:
            if self.root.resolve(strict=True)!=self.root:
                raise OSError('Invalid working directory')
            # Only operate on direct files in private job folders. Anchor lookups
            # to open directory handles even if an entry changes during a scan.
            with os.scandir(self.root) as dirs:
                for job in dirs:
                    if not re.fullmatch('[0-9a-f]{16}',job.name) or not job.is_dir(follow_symlinks=False):
                        continue
                    try:
                        fd=os.open(job.path,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
                    except FileNotFoundError:
                        continue
                    try:
                        for name in os.listdir(fd):
                            try:
                                s=os.stat(name,dir_fd=fd,follow_symlinks=False)
                                if not stat.S_ISREG(s.st_mode):continue
                                if name in ('job.log','handbrake.log'):
                                    key='logs'
                                elif not TEMP.fullmatch(name) or s.st_nlink!=1:
                                    key='other'
                                elif job.name in protected:
                                    key='working'
                                else:
                                    if age is not None and time.time()-s.st_mtime>=age*3600:
                                        os.unlink(name,dir_fd=fd)
                                        removed+=s.st_size
                                        continue
                                    key='leftovers'
                                    data['count']+=1
                                data[key]+=s.st_size
                            except FileNotFoundError:
                                continue
                    finally:
                        os.close(fd)
            disk=shutil.disk_usage(self.root)
            data.update(total=disk.total,free=disk.free,used=disk.used)
        except OSError:
            data=dict(error=True,path=str(self.root))
        if age is not None and (removed or age==0):
            self.last=dict(at=int(time.time()),removed=removed)
        data['last']=self.last
        self.cached=(protected,now+6,data)
        return data

    def automatic(self,hours,protected=()):
        if hours in HOURS and hours and time.monotonic()>=self.next_check:
            self.next_check=time.monotonic()+300
            return self.inspect(protected,age=hours)


def remote_stats(data):
    """Accept only bounded telemetry, never a worker-supplied cleanup path."""
    if not isinstance(data,dict):return None
    if data.get('error'):return dict(error=True)
    keys=('total','free','used','working','logs','leftovers','count','other')
    if not all(type(data.get(k)) is int and 0<=data[k]<2**63 for k in keys):return None
    result={k:data[k] for k in keys}
    result['path']=str(data.get('path',''))[:256]
    last=data.get('last')
    if isinstance(last,dict) and all(type(last.get(k)) is int and 0<=last[k]<2**53 for k in ('at','removed')):
        result['last']={k:last[k] for k in ('at','removed')}
    return result
