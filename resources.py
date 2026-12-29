"""Report the guest allocation if mounted, otherwise the Docker cgroup or native host."""
import os
import socket
import threading
import time
from pathlib import Path

NAME=os.getenv("JT_MACHINE_NAME","").strip() or socket.gethostname()
CG=Path('/sys/fs/cgroup')
GUEST=Path('/run/jt-cpu')
lock=threading.Lock()
previous=None
usage=None


def counters(path):
    result={}
    for line in path.read_text().splitlines():
        parts=line.split()
        if len(parts)>=2:
            try:result[parts[0]]=int(parts[1])
            except ValueError:continue
    return result


def capacity():
    cores=len(os.sched_getaffinity(0))
    try:
        if (CG/'cpu.max').exists():
            quota,period=(CG/'cpu.max').read_text().split()
            if quota!='max' and int(period)>0:
                return min(cores,int(quota)/int(period))
    except (OSError,ValueError):
        pass
    return cores


def sample():
    guest=GUEST.is_file() and GUEST.with_name('jt-memory').is_file()
    mem=counters(GUEST.with_name('jt-memory') if guest else Path('/proc/meminfo'))
    total_mem=max(1,mem.get('MemTotal:',1))
    ram=1-mem.get('MemAvailable:',total_mem)/total_mem
    cores=max(1,capacity())
    # LXCFS MemAvailable can reflect the caller's nested Docker cgroup.
    # Use the guest cgroup's working set, excluding filesystem cache.
    if guest and GUEST.with_name('jt-usage').exists() and GUEST.with_name('jt-stat').exists():
        used=int(GUEST.with_name('jt-usage').read_text())-counters(GUEST.with_name('jt-stat')).get('file',0)
        ram=used/(total_mem*1024)
    if guest or (os.getenv('JT_CONTAINER')=='1' and (CG/'cpu.stat').exists()):
        busy=counters(GUEST if guest else CG/'cpu.stat').get('usage_usec',0)/1e6
        if not guest and (CG/'memory.max').exists():
            limit=(CG/'memory.max').read_text().strip()
            if limit!='max' and int(limit)>0:
                stat=counters(CG/'memory.stat') if (CG/'memory.stat').exists() else {}
                ram=(int((CG/'memory.current').read_text())-stat.get('inactive_file',0))/int(limit)
        return time.monotonic(),busy/cores,ram,cores,'Guest' if guest else 'Container'
    cpu=list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    total=sum(cpu)/os.sysconf('SC_CLK_TCK')/cores
    return total,total-(cpu[3]+cpu[4])/os.sysconf('SC_CLK_TCK')/cores,ram,cores,'Host'


def percent(fraction):
    return max(0,min(100,round(100*fraction)))


def metrics():
    global previous,usage
    with lock:
        try:
            now,busy,ram,cores,scope=sample()
        except (OSError,ValueError,KeyError,IndexError,ZeroDivisionError):
            return dict(machine=NAME,cpu=usage,ram=None,cores=capacity(),scope='Host')
        if not previous:
            previous=now,busy
        elif now-previous[0]>=.4:
            usage=percent((busy-previous[1])/(now-previous[0]))
            previous=now,busy
        return dict(machine=NAME,cpu=usage,ram=percent(ram),cores=cores,scope=scope)
