"""Publish verified MKVs, including destinations on other mounted filesystems."""
import contextlib
import ctypes
import errno
import hashlib
import os
from pathlib import Path
import shutil
import stat


def media_fingerprint(path,size):
    """Bound network reads for catalog matching. Never use this as a publication checksum."""
    chunk=16384
    digest=hashlib.sha256()
    windows=[(0,size)] if size<=chunk*3 else [(at,chunk) for at in (0,(size-chunk)//2,size-chunk)]
    with path.open('rb',buffering=0) as f:
        for at,count in windows:
            f.seek(at)
            data=f.read(count)
            if len(data)!=count:
                raise ValueError('Source changed while reading media samples.')
            digest.update(data)
    return digest.hexdigest()


def require_directory(path, write=False):
    if path.resolve(strict=True)!=path or not path.is_dir():
        raise ValueError('Choose a directory without symbolic links.')
    if write and (not os.access(path,os.W_OK|os.X_OK) or os.statvfs(path).f_flag & os.ST_RDONLY):
        raise ValueError(f'Folder is read-only or not writable: {path}')
    return path


def sync_directory(path):
    fd=os.open(path,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def archive_target(root,relative,job):
    # Create only the source's relative folders, checking each level before descending.
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Invalid archive path.')
    parent=require_directory(root,True)
    for part in relative.parts[:-1]:
        child=parent/part
        if not os.path.lexists(child):
            child.mkdir()
            sync_directory(parent)
        parent=require_directory(child,True)
    target=parent/relative.name
    if os.path.lexists(target):
        target=parent/f'{relative.stem} - {job}{relative.suffix}'
    if os.path.lexists(target):
        raise ValueError('Archive filename already exists.')
    return target


_LIBC=ctypes.CDLL(None,use_errno=True)
_RENAMEAT2=getattr(_LIBC,'renameat2',None)
if _RENAMEAT2:
    _RENAMEAT2.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    _RENAMEAT2.restype=ctypes.c_int


def install_new(stage,target):
    # Linux RENAME_NOREPLACE also works on mounts that disallow hard links.
    if _RENAMEAT2:
        if _RENAMEAT2(-100,os.fsencode(stage),-100,os.fsencode(target),1)==0:
            return
        code=ctypes.get_errno()
        if code not in (errno.ENOSYS,errno.EINVAL,errno.EOPNOTSUPP):
            raise OSError(code,os.strerror(code),str(target))
    os.link(stage,target,follow_symlinks=False)
    stage.unlink()


def identity(path):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise ValueError('Expected a regular media file.')
    return [st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns]


def matches(path,expected):
    try:
        return path.resolve(strict=True)==path and identity(path)[:len(expected)]==expected
    except (OSError,ValueError,RuntimeError):
        return False


def cleanup_stages(job,publication):
    for kind in ('output','archive'):
        if kind not in publication: continue
        target=Path(publication[kind])
        stage=target.parent/f'.jt-{job}-{kind}.partial'
        signature=publication.get(kind+'Stage')
        if signature and matches(stage,signature[:2]):
            stage.unlink()


def copy_checked(source,stream,permissions):
    # Hash the bytes written and read them back before publishing on another mount.
    digest=hashlib.sha256()
    with source.open('rb') as src:
        while chunk:=src.read(4*1024*1024):
            digest.update(chunk)
            stream.write(chunk)
    stream.flush()
    if stream.tell()!=source.stat().st_size:
        raise ValueError('Incomplete file copy.')
    if permissions:
        with contextlib.suppress(PermissionError,OSError):
            os.fchown(stream.fileno(),permissions.st_uid,permissions.st_gid)
        with contextlib.suppress(PermissionError,OSError):
            os.fchmod(stream.fileno(),permissions.st_mode & 0o777)
    os.fsync(stream.fileno())
    stream.seek(0)
    check=hashlib.sha256()
    while chunk:=stream.read(4*1024*1024):
        check.update(chunk)
    if check.digest()!=digest.digest():
        raise ValueError('File copy failed checksum verification.')
    return digest.hexdigest()


def verified(path,record,kind):
    expected=record[kind+'Stage']
    if matches(path,expected):
        return True
    # SMB can finalize mtime on close or rename. Accept only the same device,
    # inode and size, with identical content and stable metadata during the read.
    digest=record.get(kind+'Sha256')
    if not digest or not matches(path,expected[:3]):
        return False
    try:
        current=identity(path)
        if current[:3]!=expected[:3]:
            return False
        check=hashlib.sha256()
        with path.open('rb') as stream:
            while chunk:=stream.read(4*1024*1024):
                check.update(chunk)
        if check.hexdigest()!=digest or not matches(path,current):
            return False
        record[kind+'Stage']=current
        return True
    except (OSError,ValueError,RuntimeError):
        return False


def publish(src,result,target,archive,job,check_source,checkpoint,progress):
    """Stage in each destination. The source remains in place until its backup is durable."""
    check_source()
    permissions=src.stat() if archive else None
    if archive and result.stat().st_size>=permissions.st_size:
        raise ValueError('The encode is not smaller. Original retained.')
    targets={'output':target}
    if archive: targets['archive']=archive
    record={k:str(path) for k,path in targets.items()}
    stages={}
    try:
        with contextlib.ExitStack() as stack:
            for kind,path in targets.items():
                require_directory(path.parent,True)
                if path!=src and os.path.lexists(path):
                    raise FileExistsError(f'Destination exists: {path}')
                stage=path.parent/f'.jt-{job}-{kind}.partial'
                stream=stack.enter_context(stage.open('x+b'))
                stages[kind]=(stage,stream)
                record[kind+'Stage']=identity(stage)
            checkpoint(record.copy())
            if archive and target.parent.stat().st_dev==archive.parent.stat().st_dev:
                needed=src.stat().st_size+result.stat().st_size
                if shutil.disk_usage(target.parent).free<needed:
                    raise ValueError(f'Insufficient space in {target.parent}')
            for kind,(stage,stream) in stages.items():
                original=kind=='archive'
                progress('Archiving original' if original else 'Copying verified MKV')
                source=src if original else result
                if shutil.disk_usage(stage.parent).free<source.stat().st_size:
                    raise ValueError(f'Insufficient space in {stage.parent}')
                record[kind+'Sha256']=copy_checked(source,stream,permissions)
                stream.close()
                previous=record[kind+'Stage']
                if not matches(stage,previous[:2]):
                    raise ValueError('Destination changed during copy.')
                record[kind+'Stage']=identity(stage)
        check_source()
        checkpoint(record.copy())
        if archive:
            install_new(stages['archive'][0],archive)
            sync_directory(archive.parent)
            if not verified(archive,record,'archive'):
                raise ValueError('Could not verify the published archive. Original retained.')
        progress('Publishing verified MKV')
        stage=stages['output'][0]
        if not verified(stage,record,'output'):
            raise ValueError('Staged output changed. Original retained.')
        if archive and not verified(archive,record,'archive'):
            raise ValueError('Archive changed before publication. Original retained.')
        check_source()
        if target==src:
            if not archive:
                raise ValueError('Replacement requires an archive.')
            os.replace(stage,src)
        else:
            install_new(stage,target)
        sync_directory(target.parent)
        if archive and target!=src:
            # For non-MKV sources the new name must exist before retiring the old one.
            if not verified(target,record,'output') or not verified(archive,record,'archive'):
                raise ValueError('Check the published files. Original retained.')
            check_source()
            src.unlink()
            sync_directory(src.parent)
    finally:
        cleanup_stages(job,record)
