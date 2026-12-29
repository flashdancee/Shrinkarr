"""Library Health plans and scheduling. All state transitions use the Lab lock."""
from collections import deque
from datetime import datetime, timedelta
import re
import time

import worker as w

DEPTHS=('metadata','sample','deep')
PLAN=dict(depth='sample',folder='',days=7,include=False,skip=True)
SCHEDULE=dict(enabled=False,repeat='daily',at='02:00',plan=PLAN)


def next_run(rule, now):
    """Next local wall-clock occurrence, strictly after now."""
    h,m=map(int,rule['at'].split(':'))
    start=now.replace(hour=h,minute=m,second=0,microsecond=0)
    for i in range(33):
        at=start+timedelta(days=i)
        if at<=now:continue
        if rule['repeat']=='weekly' and at.weekday()!=6:continue
        if rule['repeat']=='monthly' and at.day!=1:continue
        return at.timestamp()


def health_date(item,now):
    """Use indexed dates only. A plan preview must never walk the media share."""
    for field,source in (('addedAt','discovered'),('createdAt','created')):
        value=item.get(field)
        if type(value) in (int,float) and 0<value<=now:return source,value
    # The fourth stamp field is mtime in nanoseconds. ctime tracks metadata changes.
    stamp=item.get('signature')
    if isinstance(stamp,list) and len(stamp)>3:
        ns=stamp[3]
        if type(ns) is int and 0<ns<=now*1e9:return 'modified',ns/1e9
    return None,None


def merge_result(previous,result):
    # A lighter scan cannot clear existing playback findings or grant deep coverage.
    if not previous:return result
    prior=previous.get('depth','deep')
    level=result['depth']
    if result.get('error') or level=='metadata' or (prior=='deep' and level=='sample'):
        if previous.get('windows'):
            if not result['windows']:
                for field in ('worker','at'):
                    if field in previous:result[field]=previous[field]
            combined=previous['windows']+[v for v in result['windows'] if v not in previous['windows']]
            result['windows']=combined[:34]
            result['truncated']=bool(previous.get('truncated') or result.get('truncated') or len(combined)>34)
        if previous.get('error') and DEPTHS.index(level)<DEPTHS.index(prior):
            result['error']=previous['error']
        if not previous.get('error') and DEPTHS.index(level)<DEPTHS.index(prior):
            result['depth']=prior
        if 'audioStatus' not in result and 'audioStatus' in previous:
            result['audioStatus']=previous['audioStatus']
    return result


class Health:
    def init_health(self):
        self.pending=deque()
        self.scanning=self.scheduled=self.paused=False
        self.run=None
        self.health_workers={}
        self.scope_cache=None
        self.data.setdefault('healthRuns',[])

    def folders(self):
        # Only offer directories represented in the index. No filesystem walk.
        if not self.scope_cache or self.scope_cache[0]!=self.lab.catalog_rev:
            paths=set()
            for m in self.lab.items.values():
                if not m['available']:continue
                root=w.media_root(m)
                for p in w.media_path(m).parents:
                    if not p.is_relative_to(root):break
                    if p in paths:break
                    paths.add(p)
            self.scope_cache=(self.lab.catalog_rev,sorted(map(str,paths)),set(map(str,paths)))
        return self.scope_cache

    def validate_plan(self,p,*,saved=False):
        # Existing queued plans and schedules predate the optional worker cap.
        w.check(type(p) is dict and p.keys()-{'maxWorkers'}==PLAN.keys() and p['depth'] in DEPTHS)
        w.integer(p.get('maxWorkers',0),0,33)
        w.integer(p['days'],0,3650)
        w.check(type(p['skip']) is bool and type(p['include']) is bool)
        w.check(isinstance(p['folder'],str) and (not p['folder'] or saved or p['folder'] in self.folders()[2]),
                'Choose a folder from the current library.')

    def select_health(self,p,*,saved=False):
        self.validate_plan(p,saved=saved)
        prefix=p['folder'].rstrip('/')+'/'
        storage=tuple(str(x).rstrip('/')+'/' for x in self.lab.storage_roots())
        now=time.time()
        cutoff=now-p['days']*86400
        sources=dict(discovered=0,created=0,modified=0)
        depth=DEPTHS.index(p['depth'])
        keys=deque()
        unknown=skipped=0
        for k,m in self.lab.items.items():
            if not m['available']:continue
            path=str(w.media_path(m))
            if not path.startswith(prefix) or path.startswith(storage):continue
            if p['days']:
                source,when=health_date(m,now)
                if not source:
                    unknown+=1
                    if not p['include']:continue
                elif when<cutoff:continue
                else:sources[source]+=1
            last=self.checks.get(k)
            if (p['skip'] and last and not last.get('error') and
                DEPTHS.index(last.get('depth','deep'))>=depth and
                (m.get('meta')!=2 or self.audio_status(k))):
                skipped+=1
                continue
            keys.append(k)
        return keys,dict(count=len(keys),unknown=unknown,skipped=skipped,dateSources=sources)

    def schedule_info(self):
        rule=self.data.get('healthSchedule',SCHEDULE)
        due=self.data.get('healthDue')
        return dict(schedule=rule,nextRun=datetime.fromtimestamp(due).strftime('%Y-%m-%d %H:%M') if due else '',
                    zone=time.strftime('%Z'),legacy=self.data['config']['health'])

    def set_schedule(self,rule,now):
        w.check(type(rule) is dict and rule.keys()==SCHEDULE.keys() and type(rule['enabled']) is bool)
        w.check(rule['repeat'] in ('daily','weekly','monthly') and isinstance(rule['at'],str) and
                re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',rule['at']),'Choose a valid schedule.')
        self.validate_plan(rule['plan'],saved=not rule['enabled'] and
                           rule['plan']==self.data.get('healthSchedule',SCHEDULE)['plan'])
        # Explicitly saving a dedicated rule replaces the old Automation action.
        before=self.data
        self.data=dict(before,healthSchedule=rule,config=dict(before['config'],health=False),
                       healthDue=next_run(rule,now) if rule['enabled'] else None)
        try:self.save()
        except OSError:
            self.data=before
            raise
        return self.schedule_info()

    def tick_health(self,now):
        if self.scanning or self.active or self.bench or self.lab.scan_info['running']:return
        if self.data.get('nextHealth'):
            plan=self.data.pop('nextHealth')
            self.save()
            self.health(plan=plan,source='Queued')
            return
        rule=self.data.get('healthSchedule',SCHEDULE)
        if not rule['enabled']:return
        due=self.data.get('healthDue')
        if type(due) not in (int,float):
            self.data['healthDue']=next_run(rule,now)
            self.save()
            return
        if now.timestamp()<due:return
        if self.lab.running or self.lab.jobs():return
        self.data['healthDue']=next_run(rule,now)
        self.save()
        self.health(plan=rule['plan'],source='Scheduled')

    def health(self,full=False,scheduled=False,*,plan=None,source='Manual'):
        w.check(not self.scanning and not self.active and not self.bench,'Diagnostics are already running.')
        if plan is None:plan=dict(PLAN,days=0,depth='deep',skip=not full)
        self.pending,info=self.select_health(plan,saved=source in ('Scheduled','Queued'))
        self.scheduled=scheduled  # legacy Automation window only
        self.scanning=True
        self.paused=False
        self.health_workers.clear()
        self.run=dict(plan=plan,source='Automation' if scheduled else source,at=int(time.time()*1000),
                      total=info['count'],done=0,flagged=0,failed=0,seconds=0)
        self.ticked=time.monotonic()
        if not self.pending:self.finish_health('No matches')

    def finish_health(self,status):
        if not self.scanning:return
        self.scanning=self.paused=self.scheduled=False
        self.pending.clear()
        self.health_workers.clear()
        for a in self.active.values():
            if a['task']=='health':a['cancelled']=True
        if self.run:
            r=self.run
            r.pop('busy',None)
            r.update(status=status,seconds=round(r['seconds'],2),ended=int(time.time()*1000))
            self.data['healthRuns']=[r,*self.data['healthRuns'][:49]]
            self.run=None
            self.save()

    def advance_health(self):
        now=time.monotonic()
        if not self.paused and (self.active or self.run.get('busy')):
            self.run['seconds']+=now-self.ticked
        self.ticked=now

    def metadata_rates(self):
        # Sample once per second of scan time, including waits for assignment.
        # Keep only the last 30 seconds of completions, even on very long runs.
        now=self.run['seconds']
        for stats in self.health_workers.values():
            times=stats['completed']
            while times and times[0]<=now-30:times.popleft()
            elapsed=now-stats['since']
            if elapsed<1 or now-stats['sampled']<1:continue
            stats['speeds'].append(round(60*len(times)/min(30,elapsed),2))
            stats['sampled']=now

    def health_result(self,a,m,result):
        if not self.run:return
        self.run['done']+=1
        if result.get('error'):self.run['failed']+=1
        if result['windows'] or self.audio_issue(str(m['id'])):self.run['flagged']+=1
        if result.get('error'):return
        stats=self.health_workers[a['worker']]
        if a['depth']=='metadata':
            stats['completed'].append(self.run['seconds'])
        else:
            elapsed=max(.01,time.monotonic()-a['started'])
            seconds=m['min']*60
            if a['depth']=='sample':seconds=min(seconds,60)
            stats['speeds'].append(round(seconds/elapsed,2))

    def health_info(self):
        # A poll can land entirely between two short metadata probes. Keep
        # the run's worker order and samples separate from current assignments.
        workers=[]
        active=[]
        for wid,stats in self.health_workers.items():
            row=dict(worker=stats['worker'],speeds=list(stats['speeds']),id=None)
            a=self.active.get(wid)
            if a and a['task']=='health' and not a['cancelled']:
                row['id']=a['id']
                if a.get('speed'):row['speeds'].append(a['speed'])
                active.append(row)
            workers.append(row)
        rate=None
        if self.run and self.run['done'] and self.run['seconds']>0:
            rate=3600*self.run['done']/self.run['seconds']
        in_flight=sum(a['task']=='health' for a in self.active.values()) if self.scanning else 0
        return dict(running=self.scanning,paused=self.paused,rate=rate,active=active,workers=workers,
                    remaining=len(self.pending)+in_flight,run=self.run.copy() if self.run else None,
                    recentRuns=self.data['healthRuns'],upNext=self.data.get('nextHealth'),**self.schedule_info())

    def health_action(self,action,b):
        if action=='healthPlan':
            p=b['plan']
            _,info=self.select_health(p)
            runs=[r for r in self.data['healthRuns'] if r['plan']['depth']==p['depth'] and
                  r['done']>r['failed'] and r['seconds']>0][:5]
            seconds=sum(r['seconds'] for r in runs)
            estimate=seconds*info['count']/sum(r['done'] for r in runs) if seconds else None
            return dict(**info,estimate=estimate)
        if action=='healthSchedule':
            return self.set_schedule(b['schedule'],datetime.now())
        if action=='check':self.health(b.get('full') is True,plan=b.get('plan'))
        if action=='cancel':self.finish_health('Stopped')
        if action=='pauseHealth':
            w.check(self.scanning and type(b['paused']) is bool,'No active check.')
            self.advance_health()
            self.paused=b['paused']
            if self.paused:self.interrupt()
        if action=='queueHealth':
            w.check(self.scanning,'The previous check has finished. Start a new check.')
            self.validate_plan(b['plan'])
            self.data['nextHealth']=b['plan']
            self.save()
        if action=='removeHealth':
            self.data.pop('nextHealth',None)
            self.save()
