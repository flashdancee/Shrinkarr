"""Single administrator, one-time host enrollment and revocable browser sessions."""
import hashlib
from http.cookies import CookieError,SimpleCookie
import json
import os
import secrets
import threading
import time

LIFETIME=12*3600
COOKIE='shrinkarr_session'


def derive(password,salt):
    return hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=32768,r=8,p=3,
                          maxmem=64*1024*1024,dklen=32).hex()


def private_write(path,value):
    temp=path.with_name('.'+secrets.token_hex(16))
    try:
        with os.fdopen(os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class DashboardAuth:
    def __init__(self,folder):
        self.file=folder/'admin.json'
        self.bootstrap=folder/'setup-code'
        self.lock=threading.RLock()
        self.submit_lock=threading.Lock()
        self.sessions={}
        self.failures={}
        self.account=None
        if self.file.exists():
            self.account=json.loads(self.file.read_text())
            if self.account['format']!=1 or not self.account['salt'] or not self.account['hash']:
                raise ValueError('Invalid administrator record')
            self.bootstrap.unlink(missing_ok=True)
        else:
            self.code=secrets.token_urlsafe(18)
            private_write(self.bootstrap,self.code+'\n')

    def session(self,headers):
        cookie=SimpleCookie()
        try: cookie.load(headers.get('Cookie',''))
        except CookieError: return None
        item=cookie.get(COOKIE)
        with self.lock:
            if item and self.sessions.get(item.value,0)>time.monotonic():
                return item.value
        return None

    def submit(self,body,headers,peer):
        op=body.get('action')
        if op=='logout':
            with self.lock:
                session=self.session(headers)
                self.sessions.pop(session,None)
            return ''
        with self.submit_lock:
            with self.lock:
                session=self.session(headers)
                account=self.account
                code=getattr(self,'code',None)
            if op=='change' and not session:
                raise PermissionError('Sign in again.')
            if op not in ('setup','login','change') or (op=='setup')!=(account is None):
                raise ValueError('Reload this page to continue.')
            now=time.monotonic()
            self.failures={ip:[v for v in times if v>now-60] for ip,times in self.failures.items() if times[-1]>now-60}
            if len(self.failures.get(peer,[]))>=5 or sum(map(len,self.failures.values()))>=25:
                raise PermissionError('Too many attempts. Wait one minute before trying again.')
            current=body.get('code' if op=='setup' else 'password')
            if not isinstance(current,str) or len(current)>256:
                raise ValueError('Enter valid credentials.')
            # Run CPU-intensive scrypt outside self.lock so active sessions stay responsive.
            if op=='setup':
                valid=code is not None and secrets.compare_digest(current.strip().encode(),code.encode())
            else:
                valid=secrets.compare_digest(derive(current,account['salt']),account['hash'])
            if not valid:
                self.failures.setdefault(peer,[]).append(now)
                raise PermissionError('Incorrect setup code.' if op=='setup' else 'Incorrect password.')
            self.failures.pop(peer,None)
            new_account=None
            if op in ('setup','change'):
                password=body.get('newPassword')
                if not isinstance(password,str) or not 4<=len(password)<=256 or not password.strip():
                    raise ValueError('Use 4 to 256 characters for the new password.')
                salt=secrets.token_hex(16)
                new_account=dict(format=1,salt=salt,hash=derive(password,salt))
                private_write(self.file,json.dumps(new_account))
            with self.lock:
                if new_account is not None:
                    self.account=new_account
                    self.sessions.clear()
                    if op=='setup':
                        if hasattr(self,'code'):del self.code
                        self.bootstrap.unlink(missing_ok=True)
                self.sessions={k:v for k,v in self.sessions.items() if v>now}
                if len(self.sessions)>=16: self.sessions.pop(next(iter(self.sessions)))
                token=secrets.token_urlsafe(32)
                self.sessions[token]=now+LIFETIME
                return token
