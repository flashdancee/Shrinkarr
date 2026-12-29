"""Optional, read-only artwork providers. The encoder never needs this connection."""
from collections import OrderedDict
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
import unicodedata
from urllib.parse import urlencode, urlsplit

DEFAULT_URL='http://localhost:8096'
MB=1_000_000
SOURCES=('tmdb','jellyfin','frame')
IMAGE=re.compile(r'(?:(?:jf-[0-9a-f]{12}-)?[0-9a-f]{20}\.webp|tmdb-[0-9a-f]{20}\.img)')


def base_url(value):
    if not isinstance(value,str): raise ValueError('Enter a Jellyfin server URL.')
    url=value.strip().rstrip('/')
    parts=urlsplit(url)
    if (parts.scheme not in ('http','https') or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or not re.fullmatch(r'[\w.:\[\]-]+',parts.netloc)
            or not re.fullmatch(r'[/a-zA-Z0-9_.~-]*',parts.path) or '..' in parts.path
            or parts.port==0):
        raise ValueError('Enter the Jellyfin base URL without credentials or query parameters.')
    return url


class JellyfinError(ValueError):
    """A safe diagnostic for the application log."""


def fetch(url,token,route,params,*,image=False):
    # Direct connection only. Do not send credentials to a proxy or follow redirects.
    parts=urlsplit(url)
    conn=(http.client.HTTPSConnection if parts.scheme=='https' else http.client.HTTPConnection)(
        parts.hostname,parts.port,timeout=4)
    auth='MediaBrowser Client="Shrinkarr", Device="Shrinkarr", DeviceId="shrinkarr", Version="1.2", Token="'+token+'"'
    try:
        conn.request('GET',parts.path+route+'?'+urlencode(params),headers={'Authorization':auth})
        response=conn.getresponse()
        if response.status in (401,403):
            raise JellyfinError('Jellyfin rejected this key. Check the API key and server address.')
        if image and response.status==404:
            return None
        if response.status!=200:
            raise JellyfinError(f'Jellyfin returned HTTP {response.status}. Check the server URL.')
        data=response.read(1048577)
        if len(data)>1048576:
            raise JellyfinError('Jellyfin response too large.')
        if image:
            if data[:4]!=b'RIFF' or data[8:12]!=b'WEBP':
                raise JellyfinError('Invalid artwork response.')
            return data
        try:
            items=json.loads(data)['Items']
            if not isinstance(items,list): raise TypeError
            return items
        except (KeyError,TypeError,ValueError):
            raise JellyfinError('Expected a Jellyfin library response. Check the server address.') from None
    except (OSError,http.client.HTTPException):
        raise JellyfinError('Jellyfin server unreachable. Check the address and network.') from None
    finally:
        conn.close()


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKD',text.casefold()) if c.isalnum())


# Release names often append a bare year before edition, source and codec tags.
# Parse the last year before those tags so titles like "1917" keep their digits.
RELEASE=re.compile(r'(?i)\s+(?:480[pi]|576[pi]|720[pi]|1080[pi]|2160p|4320p|'
                   r'REPACK|PROPER|BluRay|BDRip|BRRip|WEB[ -]?DL|WEBRip|HDTV|[xh] ?26[45]|HEVC)\b')
YEAR=re.compile(r'(?<!\w)((?:18|19|20)\d{2})(?!\w)')


def movie_identity(path):
    label=re.sub(r'[._\s]+',' ',path.stem).strip()
    label=RELEASE.split(label,maxsplit=1)[0]
    # A dated movie folder gives a cleaner name than the file inside it.
    folder=path.parent
    if folder.name.casefold() in ('sample','samples'): folder=folder.parent
    if label.startswith(folder.name+' [') and label.endswith(']'):
        label=folder.name
    dated=re.fullmatch(r'(.+?)\s*\(((?:18|19|20)\d{2})\)',folder.name)
    if dated:
        title,year=dated.groups()
        title=re.sub(r'[._\s]+',' ',title).strip()
        # Keep a conflicting file year or a different title separate from its folder.
        key=normalize(title)
        name=normalize(label)
        if key and (name in (key,year+key) or
                    (name.startswith(key) and year in YEAR.findall(label))):
            return title,int(year)
    for match in reversed(list(YEAR.finditer(label))):
        title=label[:match.start()].rstrip(' ([{-')
        if title:
            return title,int(match[1])
    return label.strip(' -'),None


def identity(m):
    path=Path(m['path'])
    if m['type']=='Movie':
        title,year=movie_identity(path)
        return title,year,path.stem
    folder=path.parent
    if re.fullmatch(r'(?i)(season|series|s)[ ._-]*\d+|specials?',folder.name):
        folder=folder.parent
    label=folder.name or path.stem
    year=re.search(r'\((\d{4})\)',label)
    return m['title'].strip(' ._-'),int(year[1]) if year else None,label


def choose(items,m):
    title,year,label=identity(m)
    matches=[]
    for item in items:
        if item.get('Type')!=('Series' if m['type']=='TV' else 'Movie'): continue
        path=(item.get('Path') or '').replace('\\','/').rstrip('/')
        name=Path(path).name if m['type']=='TV' else Path(path).stem
        path_match=normalize(name)==normalize(label)
        if not path_match and normalize(item['Name'])!=normalize(title): continue
        actual=item.get('ProductionYear')
        if year and actual and actual!=year: continue
        matches.append(((bool(year and actual==year),path_match),item))
    if not matches: return None
    best=max(score for score,_ in matches)
    winners=[i for s,i in matches if s==best]
    return winners[0] if len(winners)==1 else None


def tmdb_request(token,route,params=None,*,image=False):
    # Never send API credentials to the image CDN or follow redirects.
    host='image.tmdb.org' if image else 'api.themoviedb.org'
    headers={}
    query=dict(params or {})
    if not image:
        if re.fullmatch('[a-fA-F0-9]{32}',token):
            query['api_key']=token
        else:
            headers['Authorization']='Bearer '+token
    conn=http.client.HTTPSConnection(host,timeout=4)
    try:
        conn.request('GET',route+('?' + urlencode(query) if query else ''),headers=headers)
        r=conn.getresponse()
        if r.status in (401,403):
            raise ValueError('TMDB rejected the API key or read token.')
        if image and r.status==404: return None
        if r.status!=200:
            raise ValueError(f'TMDB returned HTTP {r.status}.')
        data=r.read(1048577)
        if len(data)>1048576: raise ValueError('TMDB response too large.')
        if image:
            if not data.startswith((b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n')):
                raise ValueError('Invalid TMDB image.')
            return data
        try:
            result=json.loads(data)
            if not isinstance(result,dict): raise TypeError
            return result
        except (TypeError,ValueError):
            raise ValueError('Invalid TMDB response.') from None
    except (OSError,http.client.HTTPException):
        raise ValueError('TMDB unreachable. Check network access.') from None
    finally:
        conn.close()


def tmdb_image(token,m):
    title,year,_=identity(m)
    if not title: return None
    movie=m['type']=='Movie'
    kind='movie' if movie else 'tv'
    params={'query':title,'include_adult':'false'}
    if year: params['primary_release_year' if movie else 'first_air_date_year']=year
    result=tmdb_request(token,'/3/search/'+kind,params)
    field='title' if movie else 'name'
    date='release_date' if movie else 'first_air_date'
    matches=[]
    for item in result.get('results',[]):
        if not isinstance(item,dict): continue
        if year and str(item.get(date))[:4]!=str(year): continue
        if any(normalize(str(item.get(key,'')))==normalize(title) for key in (field,'original_'+field)):
            matches.append(item)
    if len(matches)!=1: return None
    for key,size in [('backdrop_path','w780'),('poster_path','w342')]:
        path=matches[0].get(key)
        if isinstance(path,str) and re.fullmatch(r'/[A-Za-z0-9_-]+\.(?:jpg|png)',path):
            data=tmdb_request(None,'/t/p/'+size+path,image=True)
            if data: return data
    return None


def sources(value):
    if (not isinstance(value,list) or not value or any(k not in SOURCES for k in value)
            or len(set(value))!=len(value)):
        raise ValueError('Choose at least one artwork source.')
    return [k for k in SOURCES if k in value]


def cache_limit(value):
    if type(value) is not int or not 1<=value<=1000:
        raise ValueError('Choose a whole number from 1 to 1,000 MB.')
    return value


class ArtworkCache:
    """One bounded cache for all sources. Writes run under the thumbnail lock."""
    def __init__(self,directory,limit):
        self.directory=directory
        self.limit=limit
        self.refresh()

    def refresh(self,clear=False):
        entries=[]
        for path in self.directory.iterdir():
            if not IMAGE.fullmatch(path.name) or path.is_symlink() or not path.is_file(): continue
            info=path.stat()
            entries.append((info.st_mtime_ns,path,info.st_size))
        self.files=OrderedDict((p,n) for _,p,n in sorted(entries))
        self.used=sum(self.files.values())
        self.trim(clear)

    def trim(self,clear=False):
        while self.files and (clear or self.used>self.limit*MB):
            self.discard(next(iter(self.files)))

    def discard(self,path):
        path.unlink(missing_ok=True)
        self.used-=self.files.pop(path)

    def save(self,path,data):
        temp=path.with_name('.art-'+secrets.token_hex(8))
        try:
            with os.fdopen(os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'wb') as stream:
                stream.write(data)
            temp.replace(path)
        except OSError:
            temp.unlink(missing_ok=True)
            raise
        self.used+=len(data)-self.files.pop(path,0)
        self.files[path]=len(data)
        self.trim()


class Artwork:
    def __init__(self,lab,cache,lock,emit=None):
        self.emit=emit or (lambda *args,**kwargs: None)
        self.file=lab/'jellyfin.json'
        self.cache=cache
        self.lock=lock
        self.serial=threading.Lock()
        self.env_token=os.environ.get('JT_TMDB_TOKEN','').strip()
        self.config=dict(url=DEFAULT_URL,key='',version=secrets.token_hex(6),
                         sources=list(SOURCES),limitMB=100,tmdb='')
        if self.file.is_file() and not self.file.is_symlink():
            try:
                conf=json.loads(self.file.read_text())
                if (not re.fullmatch('[0-9a-f]{12}',conf['version']) or
                        not re.fullmatch('[A-Za-z0-9_.~-]{0,256}',conf['key']) or
                        not re.fullmatch('[A-Za-z0-9_.~-]{0,2048}',conf.get('tmdb',''))):
                    raise ValueError
                self.config.update(url=base_url(conf['url']),key=conf['key'],version=conf['version'],
                    sources=sources(conf.get('sources',list(SOURCES))),limitMB=cache_limit(conf.get('limitMB',100)),
                    tmdb=conf.get('tmdb',''))
            except (OSError,ValueError,TypeError,KeyError,AttributeError):
                self.emit('Warning','Artwork','Saved settings could not be read. Check artwork settings.')
        self.images=ArtworkCache(cache,self.config['limitMB'])
        self.retry={}
        self.offline=0
        self.tmdb_retry={}
        self.tmdb_offline=0

    def public(self):
        c=self.config
        return dict(url=c['url'],configured=bool(c['key']),version=c['version'],
                    tmdbConfigured=bool(self.env_token or c['tmdb']),tmdbManaged=bool(self.env_token),
                    sources=c['sources'],limitMB=c['limitMB'],usedBytes=self.images.used,
                    imageCount=len(self.images.files))

    def persist(self,c):
        if not c['key'] and not c['tmdb'] and c['limitMB']==100 and c['sources']==list(SOURCES):
            self.file.unlink(missing_ok=True)
            return
        temp=self.file.with_name('jellyfin-'+secrets.token_hex(8))
        with os.fdopen(os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w') as f:
            json.dump(c,f)
        temp.replace(self.file)

    def configure(self,body):
        with self.serial:
            op=body['action']
            c=dict(self.config)
            if op in ('test','connect'):
                url=base_url(body['url'])
                if not isinstance(body.get('key',''),str): raise ValueError('Invalid Jellyfin key.')
                key=body.get('key','').strip()
                if not key and url==c['url']: key=c['key']
                if not re.fullmatch('[A-Za-z0-9_.~-]{1,256}',key):
                    raise ValueError('Enter an API key for this server.')
                try:
                    fetch(url,key,'/Items',dict(Recursive='true',IncludeItemTypes='Series',Limit=1,EnableImages='false'))
                except ValueError as exc:
                    reason=str(exc) if isinstance(exc,JellyfinError) else 'Check the server and API key.'
                    self.emit('Error','Jellyfin','Connection test failed. '+reason)
                    raise
                if op=='test':
                    if url==c['url'] and key==c['key']: self.offline=0
                    self.emit('Info','Jellyfin','Connection test passed. Library access verified.')
                    return self.public()
                c.update(url=url,key=key)
            elif op=='disconnect':
                c.update(key='',url=DEFAULT_URL)
            elif op in ('tmdbTest','tmdbConnect','tmdbDisconnect'):
                if self.env_token and op!='tmdbTest':
                    raise ValueError('TMDB credentials are managed by JT_TMDB_TOKEN.')
                if op=='tmdbDisconnect':
                    c['tmdb']=''
                else:
                    if not isinstance(body.get('token',''),str): raise ValueError('Invalid TMDB credential.')
                    token=self.env_token or body.get('token','').strip() or c['tmdb']
                    if not re.fullmatch('[A-Za-z0-9_.~-]{1,2048}',token):
                        raise ValueError('Enter a TMDB API key or API Read Access Token.')
                    if not tmdb_request(token,'/3/configuration').get('images'):
                        raise ValueError('TMDB did not return image settings.')
                    if op=='tmdbTest': return self.public()
                    c['tmdb']=token
            elif op=='preferences':
                c.update(sources=sources(body.get('sources')),limitMB=cache_limit(body.get('limitMB')))
            elif op!='clear':
                raise ValueError('Unknown artwork action.')
            with self.lock:
                if op!='preferences': c['version']=secrets.token_hex(6)
                self.persist(c)
                self.config=c
                self.retry.clear()
                self.tmdb_retry.clear()
                self.offline=self.tmdb_offline=0
                self.images.limit=c['limitMB']
                self.images.refresh(clear=op!='preferences')
                message={'connect':'Connection saved. Library access verified.',
                         'disconnect':'Disconnected and cleared saved Jellyfin credentials.',
                         'clear':'Artwork cache cleared.','preferences':'Artwork preferences saved.',
                         'tmdbConnect':'TMDB connection saved.','tmdbDisconnect':'TMDB disconnected.'}[op]
                self.emit('Info','Jellyfin' if op in ('connect','disconnect') else 'Artwork',message)
                return self.public()

    def invalidate(self,scopes):
        """Forget only successfully rescanned titles, under the thumbnail lock."""
        for scope in scopes:
            self.retry.pop(scope,None)
            self.tmdb_retry.pop(scope,None)
        # Managed names all end in the movie or series key before the extension.
        for path in list(self.images.files):
            if path.stem.rsplit('-',1)[-1] in scopes:
                self.images.discard(path)

    def cached(self,m):
        """Serve an already-cached image without waiting on slow provider I/O."""
        c=self.config
        enabled=c['sources']
        scope=m['scope']
        now=time.monotonic()
        def read(path):
            if path.is_symlink() or not path.is_file():return None
            try:
                data=path.read_bytes()
                return data or None
            except OSError:
                return None
        token=self.env_token or c['tmdb']
        if 'tmdb' in enabled and token:
            data=read(self.cache/('tmdb-'+scope+'.img'))
            if data:return data
            if now>=max(self.tmdb_offline,self.tmdb_retry.get(scope,0)):return None
        if 'jellyfin' in enabled and c['key']:
            data=read(self.cache/('jf-'+c['version']+'-'+scope+'.webp'))
            if data:return data
            if now>=max(self.offline,self.retry.get(scope,0)):return None
        if 'frame' in enabled:
            return read(self.cache/(scope+'.webp'))
        return None

    def lookup(self,m):
        enabled=self.config['sources']
        token=self.env_token or self.config['tmdb']
        if 'tmdb' in enabled and token:
            data=self.lookup_tmdb(m,token)
            if data: return data
        if 'jellyfin' in enabled:
            return self.lookup_jellyfin(m)
        return None

    def lookup_tmdb(self,m,token):
        scope=m['scope']
        path=self.cache/('tmdb-'+scope+'.img')
        if path.is_symlink(): return None
        if path.is_file(): return path.read_bytes()
        now=time.monotonic()
        if now<max(self.tmdb_offline,self.tmdb_retry.get(scope,0)): return None
        try:
            data=tmdb_image(token,m)
            if data:
                self.images.save(path,data)
                return data
            self.tmdb_retry[scope]=now+3600
        except (ValueError,OSError,TypeError,AttributeError):
            self.tmdb_offline=now+60
            self.emit('Warning','Artwork','TMDB lookup failed. Check credentials, connectivity and cache storage. Retrying in a minute.',throttle=True)
        return None


    def recovered(self):
        if self.offline:
            self.offline=0
            self.emit('Info','Jellyfin','Jellyfin server reachable again. Artwork lookups resumed.')

    def lookup_jellyfin(self,m):
        # Called under the thumbnail lock. No metadata or episode list is stored.
        c=self.config
        if not c['key']: return None
        scope=m['scope']
        path=self.cache/('jf-'+c['version']+'-'+scope+'.webp')
        if path.is_symlink(): return None
        if path.is_file(): return path.read_bytes()
        now=time.monotonic()
        if now<max(self.offline,self.retry.get(scope,0)): return None
        title,_,_=identity(m)
        if not title: return None
        def get(route,params,**kwargs):
            return fetch(c['url'],c['key'],route,params,**kwargs)
        try:
            items=get('/Items',dict(SearchTerm=title,Recursive='true',Limit=30,
                IncludeItemTypes='Series' if m['type']=='TV' else 'Movie',Fields='Path',
                EnableUserData='false',EnableImages='true',ImageTypeLimit=1))
            item=choose(items,m)
            if item and re.fullmatch('[0-9a-fA-F-]{32,36}',item['Id']):
                for kind in ('Thumb','Primary','Backdrop'):
                    if 'ImageTags' in item and kind not in (item['ImageTags'] or {}) and not (
                            kind=='Backdrop' and item.get('BackdropImageTags')): continue
                    data=get('/Items/'+item['Id']+'/Images/'+kind,
                             dict(maxWidth=640,maxHeight=360,quality=82,format='Webp'),image=True)
                    if data:
                        self.recovered()
                        self.images.save(path,data)
                        return data
            self.recovered()
            reason='No usable cover image.' if item else 'No unique library match.'
            self.emit('Warning','Artwork',reason+' Retry after one hour.',throttle=True)
            self.retry[scope]=now+3600
        except JellyfinError as exc:
            self.offline=now+60
            self.emit('Error','Jellyfin',str(exc)+' Artwork lookups paused for one minute.',throttle=True)
        except OSError:
            self.retry[scope]=now+60
            self.emit('Warning','Artwork','Could not save artwork. Check cache permissions and free space.',throttle=True)
        except (ValueError,KeyError,AttributeError,TypeError):
            self.offline=now+60
            self.emit('Error','Jellyfin','Unexpected library response. Artwork lookups paused for one minute.',throttle=True)
        return None
