"""Local dashboard with optional private IPv4 subnet access. No input or output paths are exposed for download."""
import argparse
import fcntl
import json
import ipaddress
import os
import re
import signal
import subprocess
import threading
from resources import metrics
from pool import CHUNK
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
import encoders
from dashboard_auth import DashboardAuth, COOKIE, LIFETIME
from replacements import Problem
from worker import browse_folders, folder_type, ROOT, LAB, Lab, folder, check, safe_dir

TYPES={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8',
       '.css':'text/css; charset=utf-8','.svg':'image/svg+xml','.ttf':'font/ttf'}
FILES={'/'+n:ROOT/'live'/n for n in ('index.html','login.html','login.js','setup.js','studio.js','studio.css','app.js','icons.js','style.css','api.js')}
FILES.update({'/assets/'+n:ROOT/'web/assets'/n for n in ('mark.svg','shrinkarr.svg','tmdb.svg','favicon.svg','AdwaitaSans-Regular.ttf')})
FILES['/']=FILES['/index.html']
FILES['/license']=ROOT/'LICENSE'
TYPES['']='text/plain; charset=utf-8'


def private_subnet(value):
    if not value:
        return None
    subnet=ipaddress.IPv4Network(value)
    if not any(subnet.subnet_of(ipaddress.IPv4Network(block))
               for block in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
        raise ValueError('JT_ALLOWED_CIDR must be a private IPv4 network.')
    return subnet


def private_client(value):
    if not value:
        return None
    try:
        client=ipaddress.IPv4Address(value)
        private_subnet(str(client))
    except ValueError as exc:
        raise ValueError('JT_ALLOWED_CLIENT must be a single private IPv4 address.') from exc
    return client


def trusted_origins(value):
    """Exact browser origins, one scheme per authority. Never trust forwarded headers."""
    origins={}
    if not value:
        return origins
    for raw in value.split(','):
        origin=raw.strip().lower()
        match=re.fullmatch(r'(https?)://([a-z0-9.-]+)(?::([0-9]{1,5}))?',origin)
        if not match:
            raise ValueError('JT_TRUSTED_ORIGINS needs comma-separated HTTP(S) origins without paths.')
        scheme,name,number=match.groups()
        if len(name)>253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',part)
                                   for part in name.split('.')):
            raise ValueError('Invalid trusted hostname.')
        default=443 if scheme=='https' else 80
        port=int(number) if number else default
        if not 1<=port<=65535:
            raise ValueError('Invalid trusted port.')
        host=name if port==default else f'{name}:{port}'
        if host in origins and origins[host]!=scheme:
            raise ValueError('Use only one scheme for a trusted host and port.')
        origins[host]=scheme
    return origins


def permitted(peer,host,port,subnet,client=None,origins=None,public_port=None):
    # The base Compose mapping is loopback only. LAN mode also checks the TCP peer.
    if not host:return False
    host=host.lower()
    if peer!='127.0.0.1':
        try:
            source=ipaddress.IPv4Address(peer)
        except ValueError:
            return False
        if subnet is not None:
            if source not in subnet and source!=client:
                return False
        elif not any(source in ipaddress.IPv4Network(block)
                     for block in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
            return False
    if host in (origins or {}):
        return True
    if peer=='127.0.0.1' and host==f'127.0.0.1:{port}':
        return True
    port=public_port or port
    if subnet is None or peer=='127.0.0.1':
        return host==('127.0.0.1' if port==80 else f'127.0.0.1:{port}')
    addr,sep,number=host.partition(':')
    if not sep:number='80'
    if number!=str(port):
        return False
    try:
        ip=ipaddress.IPv4Address(addr)
    except ValueError:
        return False
    # A private numeric Host also works when DHCP changes the guest address.
    return ip in subnet or ip.is_loopback


class Handler(BaseHTTPRequestHandler):
    def log_request(self,code='-',size='-'):
        if str(code) not in ('200','206'):
            super().log_request(code,size)

    def reply(self,data,kind='application/json',code=200,attachment=None,cookie=None):
        if isinstance(data,dict):
            data=json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type',kind)
        if cookie is not None:
            age=LIFETIME if cookie else 0
            secure='; Secure' if self.request_origin().startswith('https://') else ''
            self.send_header('Set-Cookie',f'{COOKIE}={cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}{secure}')
        if attachment: self.send_header('Content-Disposition',f'attachment; filename="{attachment}"')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','private, max-age=300' if kind in ('image/webp','image/jpeg','image/png') else 'no-store')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        if self.command!='HEAD':
            self.wfile.write(data)

    def request_origin(self):
        host=self.headers['Host'].lower()
        return self.server.origins.get(host,'http')+'://'+host

    def allowed(self):
        hosts=self.headers.get_all('Host',[])
        return len(hosts)==1 and permitted(self.client_address[0],hosts[0],self.server.server_port,
                                           self.server.allowed_subnet,self.server.allowed_client,
                                           self.server.origins,self.server.public_port)

    def do_GET(self):
        if not self.allowed():
            return self.send_error(403)
        url=urlsplit(self.path)
        auth=self.server.auth
        if url.path=='/api/session':
            return self.reply(dict(setup=auth.account is None,signedIn=bool(auth.session(self.headers))))
        if url.path not in FILES or url.path in ('/','/index.html'):
            if not auth.session(self.headers):
                if url.path in ('/','/index.html'):
                    return self.reply(FILES['/login.html'].read_bytes(),TYPES['.html'])
                return self.reply(dict(error='Sign in to continue.'),code=401)
        if url.path=='/api/backup':
            return self.reply(lab.configuration(),attachment='shrinkarr-config.json')
        if url.path=='/api/events':
            args=parse_qs(url.query)
            if args.get('download')==['1']:
                return self.reply(lab.events.download(),'text/plain; charset=utf-8',attachment='shrinkarr.log')
            return self.reply(lab.events.snapshot(args.get('version',[''])[0]))
        if url.path=='/api/log':
            args=parse_qs(url.query)
            job=args.get('job',[''])[0]
            try:
                if args.get('download')==['1']:
                    return self.reply(lab.job_log(job,download=True),'text/plain; charset=utf-8',attachment=f'{job}.log')
                return self.reply(lab.job_log(job,args.get('version',[''])[0]))
            except (OSError,ValueError):
                return self.reply(dict(error='Detailed log unavailable.'),code=404)
        if url.path=='/api/folders':
            try:
                args=parse_qs(url.query)
                storage=args.get('storage')==['1']
                data=browse_folders(args.get('path',[''])[0],storage)
                if not storage:
                    data['mediaType']=folder_type(Path(data['path']),lab.scan_types)
                return self.reply(data)
            except ValueError as e:
                return self.reply(dict(error=str(e)),code=400)
            except (OSError,RuntimeError):
                return self.reply(dict(error='Cannot open this directory. Check the path, mount and permissions.'),code=400)
        if url.path=='/api/state':
            rev=parse_qs(url.query).get('rev',[None])[0]
            catalog=parse_qs(url.query).get('catalog',[None])[0]
            return self.reply(dict(**lab.snapshot(rev,catalog),connections=lab.replacements.public(),jellyfin=lab.art.public(),metrics=metrics()))
        if url.path.startswith('/art/'):
            try:
                image=lab.thumbnail(url.path[5:])
                if not image: return self.reply(b'','image/webp',code=204)
                kind='image/jpeg' if image.startswith(b'\xff\xd8\xff') else 'image/png' if image.startswith(b'\x89PNG') else 'image/webp'
                return self.reply(image,kind)
            except (OSError,subprocess.SubprocessError):
                lab.events.emit('Warning','Artwork','Could not read or generate a thumbnail. Check media and cache access.',throttle=True)
                return self.send_error(404)
            except ValueError:
                return self.send_error(404)
        if url.path.startswith('/comparison/'):
            job=url.path[12:]
            with lab.lock:
                if job in lab.studio.clips:
                    path=lab.studio.clips[job]
                elif lab.preview and job==lab.preview['job']:
                    path=safe_dir(job)/'pair.webm'
                else:return self.send_error(404)
                if path.resolve()!=path or not path.is_file():
                    return self.send_error(404)
                f=path.open('rb')
            with f:
                total=os.fstat(f.fileno()).st_size
                start,end=0,total-1
                match=re.fullmatch(r'bytes=(\d+)-(\d*)',self.headers.get('Range',''))
                if match:
                    start=int(match[1])
                    if match[2]: end=min(int(match[2]),end)
                    if start>end:return self.send_error(416)
                self.send_response(206 if match else 200)
                if match:self.send_header('Content-Range',f'bytes {start}-{end}/{total}')
                self.send_header('Content-Type','video/webm')
                self.send_header('Cache-Control','private, no-store')
                self.send_header('Cross-Origin-Resource-Policy','same-origin')
                self.send_header('Accept-Ranges','bytes')
                self.send_header('Content-Length',str(end-start+1))
                self.end_headers()
                if self.command=='HEAD':return
                f.seek(start)
                try:
                    while start<=end:
                        chunk=f.read(min(65536,end-start+1))
                        if not chunk:break
                        self.wfile.write(chunk)
                        start+=len(chunk)
                except (BrokenPipeError,ConnectionResetError):pass
            return
        file=FILES.get(url.path)
        if not file or file.resolve()!=file or not file.is_file():
            return self.send_error(404)
        self.reply(file.read_bytes(),TYPES[file.suffix])

    do_HEAD=do_GET

    def worker_post(self):
        if not self.allowed() or 'Origin' in self.headers:
            return self.send_error(403)
        try:
            auth=self.headers.get('Authorization','')
            if not auth.startswith('Bearer '):raise PermissionError()
            wid=lab.pool.auth(auth[7:])
            self.connection.settimeout(20)
            size=int(self.headers['Content-Length'])
            check(0<size<=CHUNK)
            payload=self.rfile.read(size)
            check(len(payload)==size)
            if self.headers['Content-Type']=='application/octet-stream':
                result=lab.pool.upload(wid,self.headers['X-Job'],self.headers['X-Session'],
                                       int(self.headers['X-Offset']),payload)
            else:
                check(self.headers['Content-Type']=='application/json')
                result=lab.pool.poll(wid,json.loads(payload),self.client_address[0])
            self.reply(result)
        except PermissionError:
            self.send_error(403)
        except (OSError,TypeError,ValueError,KeyError,IndexError,AttributeError):
            self.reply(dict(error='Worker request rejected'),code=400)

    def do_POST(self):
        if self.path=='/api/worker':
            return self.worker_post()
        if (not self.allowed() or self.path not in ('/api/session','/api/action','/api/jellyfin','/api/workers','/api/review','/api/studio','/api/replacements') or
            self.headers.get_all('Origin',[])!=[self.request_origin()] or
            self.headers.get('Content-Type')!='application/json'):
            return self.send_error(403)
        auth=self.server.auth
        login=self.path=='/api/session'
        if not login and not auth.session(self.headers):
            return self.reply(dict(error='Sign in to continue.'),code=401)
        try:
            self.connection.settimeout(20)
            size=int(self.headers['Content-Length'])
            check(0<size<=(8192 if login else 4*1024*1024))
            body=json.loads(self.rfile.read(size))
            check(isinstance(body,dict))
            if login:
                try:
                    token=auth.submit(body,self.headers,self.client_address[0])
                    return self.reply(dict(ok=True),cookie=token)
                except PermissionError as e:
                    return self.reply(dict(error=str(e)),code=403)
                except OSError:
                    return self.reply(dict(error='Could not save administrator settings.'),code=500)
            if self.path=='/api/studio': return self.reply(lab.studio.request(body))
            if self.path=='/api/replacements':
                try:
                    return self.reply(lab.replacements.request(lab,body))
                except Problem as e:
                    return self.reply(dict(error=str(e)),code=400)
            if self.path=='/api/review':
                try:
                    clip=lab.studio.review(body) if body.get('health') else lab.review_clip(body)
                except (TypeError,KeyError,ValueError,OSError,IndexError,RuntimeError,subprocess.SubprocessError):
                    return self.reply(dict(error='Clip unavailable'),code=422)
                return self.reply(clip,'video/mp4')
            if self.path=='/api/workers':
                return self.reply(lab.pool.configure(body))
            if self.path=='/api/jellyfin':
                try:
                    return self.reply(lab.art.configure(body))
                except OSError:
                    lab.events.emit('Error','Jellyfin','Could not save artwork settings. Check storage permissions.')
                    return self.reply(dict(error='Could not update the private artwork files.'),code=400)
            data=lab.request(body)
            self.reply(dict(**data,metrics=metrics()))
        except (TypeError,KeyError,ValueError,OSError,IndexError,AttributeError,RecursionError,OverflowError) as e:
            self.reply(dict(error=str(e) or 'Invalid submission'),code=400)


if __name__=='__main__':
    os.umask(0o077)
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('--port',type=int,default=8765)
    bind='0.0.0.0' if os.environ.get('JT_CONTAINER')=='1' else '127.0.0.1'
    with ThreadingHTTPServer((bind,args.parse_args().port),Handler) as server:
        server.daemon_threads=True
        with (folder(LAB)/'server.lock').open('a') as mutex:
            fcntl.flock(mutex,fcntl.LOCK_EX|fcntl.LOCK_NB)
            server.origins=trusted_origins(os.environ.get('JT_TRUSTED_ORIGINS'))
            server.public_port=int(os.environ.get('JT_PORT',server.server_port))
            if not 1<=server.public_port<=65535:
                raise ValueError('JT_PORT must be between 1 and 65535.')
            server.allowed_subnet=private_subnet(os.environ.get('JT_ALLOWED_CIDR'))
            server.allowed_client=private_client(os.environ.get('JT_ALLOWED_CLIENT'))
            if server.allowed_client and not server.allowed_subnet:
                raise ValueError('JT_ALLOWED_CLIENT requires JT_ALLOWED_CIDR.')
            server.auth=DashboardAuth(LAB)
            lab=Lab()
            lab.hardware=encoders.detect()
            threading.Thread(target=lab.studio.loop,daemon=True).start()
            threading.Thread(target=lab.pool.maintenance,daemon=True).start()
            threading.Thread(target=lab.replacements.monitor,args=(lab,),daemon=True).start()
            lab.lock_fds=(mutex.fileno(),)
            def shutdown(*_):
                threading.Thread(target=server.shutdown,daemon=True).start()
            signal.signal(signal.SIGTERM,shutdown)
            access=str(server.allowed_subnet or "loopback")
            if server.allowed_client:
                access+=f" and {server.allowed_client}"
            print(f'Dashboard on port {server.server_port}, access: {access}',flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                with lab.lock:
                    proc=lab.proc
                if proc and proc.poll() is None:
                    try:os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
