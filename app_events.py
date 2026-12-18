"""Bounded application events. Callers supply messages, never raw request data."""
from collections import deque
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone

MAX_EVENTS=500


class AppEvents:
    def __init__(self,lab):
        self.path=lab/'application.json'
        self.lock=threading.Lock()
        self.rows=deque(maxlen=MAX_EVENTS)
        self.cooldowns={}
        self.version=secrets.token_hex(8)
        self.saved=True
        if self.path.is_file() and not self.path.is_symlink():
            try:
                if self.path.stat().st_size>1024*1024: raise ValueError
                rows=json.loads(self.path.read_text())
                for row in rows[-MAX_EVENTS:]:
                    if not isinstance(row,dict) or set(row)!={'at','level','source','message'}:
                        raise ValueError
                    if not all(isinstance(v,str) and len(v)<=220 for v in row.values()):
                        raise ValueError
                    self.rows.append(row)
            except (OSError,ValueError,TypeError,KeyError):
                self.emit('Warning','App','Could not read previous application events. Starting a new log.')

    def emit(self,level,source,message,*,throttle=False):
        with self.lock:
            now=time.monotonic()
            if throttle:
                self.cooldowns={key:end for key,end in self.cooldowns.items() if end>now}
                key=(source,message)
                if key in self.cooldowns: return
                self.cooldowns[key]=now+60
            self.rows.append(dict(at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                                  level=level,source=source,message=message[:220]))
            self._persist()

    def clear(self,version,indices):
        # UI indices are newest-first and only valid for one event snapshot.
        with self.lock:
            if version!=self.version:
                raise ValueError('Application logs changed. Select the entries again.')
            if not isinstance(indices,list) or not indices or not all(
                    type(i) is int and 0<=i<len(self.rows) for i in indices):
                raise ValueError('Select valid application log entries.')
            remove=set(indices)
            old=self.rows
            self.rows=deque((row for i,row in enumerate(old) if len(old)-1-i not in remove),
                            maxlen=old.maxlen)
            self._persist()
            if not self.saved:
                self.rows=old
                raise ValueError('Could not save application logs. Nothing was cleared.')

    def _persist(self):
        self.version=secrets.token_hex(8)
        temp=self.path.with_name('events-'+self.version)
        try:
            with os.fdopen(os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w') as stream:
                json.dump(list(self.rows),stream,ensure_ascii=False)
            temp.replace(self.path)
            self.saved=True
        except OSError:
            # Keep the UI usable even if storage is full or read-only.
            self.saved=False
            try: temp.unlink(missing_ok=True)
            except OSError: pass

    def snapshot(self,version=''):
        with self.lock:
            data=dict(version=self.version,saved=self.saved,limit=MAX_EVENTS)
            if version!=self.version:
                data['events']=list(reversed(self.rows))
            return data

    def download(self):
        with self.lock:
            return ''.join(f"{r['at']} [{r['level']}] {r['source']} | {r['message']}\n"
                           for r in self.rows).encode()
