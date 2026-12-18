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
    return {k:int(v) for k,v in (line.split()[:2] for line in path.read_text().splitlines())}


def capacity():
    cores=len(os.sched_getaffinity(0))
    if (CG/'cpu.max').exists():
        quota,period=(CG/'cpu.max').read_text().split()
        if quota!='max':
            return min(cores,int(quota)/int(period))
    return cores


def sample():
    guest=GUEST.is_file() and GUEST.with_name('jt-memory').is_file()
    mem=counters(GUEST.with_name('jt-memory') if guest else Path('/proc/meminfo'))
    ram=1-mem['MemAvailable:']/mem['MemTotal:']
    cores=capacity()
    # LXCFS MemAvailable can reflect the caller's nested Docker cgroup.
    # Use the guest cgroup's working set, excluding filesystem cache.
    if guest and GUEST.with_name('jt-usage').exists() and GUEST.with_name('jt-stat').exists():
        used=int(GUEST.with_name('jt-usage').read_text())-counters(GUEST.with_name('jt-stat'))['file']
        ram=used/(mem['MemTotal:']*1024)
    if guest or (os.getenv('JT_CONTAINER')=='1' and (CG/'cpu.stat').exists()):
        busy=counters(GUEST if guest else CG/'cpu.stat')['usage_usec']/1e6
        if not guest and (CG/'memory.max').exists():
            limit=(CG/'memory.max').read_text().strip()
            if limit!='max':
                ram=(int((CG/'memory.current').read_text())-counters(CG/'memory.stat')['inactive_file'])/int(limit)
        return time.monotonic(),busy/cores,ram,cores,'Guest' if guest else 'Container'
    cpu=list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    total=sum(cpu)/os.sysconf('SC_CLK_TCK')/cores
    return total,total-(cpu[3]+cpu[4])/os.sysconf('SC_CLK_TCK')/cores,ram,cores,'Host'


def percent(fraction):
    return max(0,min(100,round(100*fraction)))


def metrics():
    global previous,usage
    with lock:
        now,busy,ram,cores,scope=sample()
        if not previous:
            previous=now,busy
        elif now-previous[0]>=.4:
            usage=percent((busy-previous[1])/(now-previous[0]))
            previous=now,busy
        return dict(machine=NAME,cpu=usage,ram=percent(ram),cores=cores,scope=scope)
