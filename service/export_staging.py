"""Temporary draft folders leased by their exporting process, including across restarts."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import re
from portable_draft import remove_staging_tree
from uuid import uuid4

_PREFIX = '.longlong-export-'
_LEASE = re.compile(r'\.longlong-export-([0-9a-f]{32})\.lease')


def _lock(stream):
    stream.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise


def _signature(uid):
    return ('longlong-draft-staging-v1 '+uid).encode('ascii')


def _unlink_lease(file):
    try:
        file.unlink(missing_ok=True)
    except PermissionError:
        if os.name != 'nt':
            raise
        # Another Windows reader can briefly hold the small, already retired lease.


def reap(root, before_remove=None):
    """Only reclaim our marked folders after their process has released its OS lock."""
    for file in root.glob(_PREFIX+'*.lease'):
        match = _LEASE.fullmatch(file.name)
        if not match or file.is_symlink() or not file.is_file():
            continue
        uid = match[1]
        folder = root/(_PREFIX+uid)
        try:
            with file.open('r+b', buffering=0) as lease:
                # Byte zero is the Windows lock. Markers are published after locking.
                lease.seek(1)
                if lease.read(96) != _signature(uid) or not _lock(lease):
                    continue
                if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
                    continue
                if folder.is_dir():
                    if before_remove is not None:
                        before_remove(folder)
                    remove_staging_tree(folder)
        except (FileNotFoundError, PermissionError):
            continue
        _unlink_lease(file)


@contextmanager
def draft_stage(root, before_remove=None):
    reap(root, before_remove)
    uid = uuid4().hex
    folder = root/(_PREFIX+uid)
    file = root/(folder.name+'.lease')
    with os.fdopen(os.open(file, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600), 'r+b', buffering=0) as lease:
        try:
            lease.write(b'\0')
            if not _lock(lease):
                raise OSError('无法锁定新建的导出目录。')
            lease.seek(1)
            lease.write(_signature(uid))
            folder.mkdir(mode=0o700)
            try:
                yield folder
            finally:
                if before_remove is not None:
                    before_remove(folder)
                remove_staging_tree(folder)
        finally:
            lease.close()  # Close before unlinking on Windows; the lock covers folder removal.
            if not folder.exists():
                _unlink_lease(file)
