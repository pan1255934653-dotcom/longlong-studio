"""Reentrant lock shared by processes on the same local workspace volume."""
from contextlib import contextmanager
import os
import threading


class WorkspaceLock:
    def __init__(self, path, *, shared=None):
        self.path = path
        self.shared = shared
        self.thread_lock = threading.RLock()
        self.local = threading.local()

    def __enter__(self):
        self.thread_lock.acquire()
        depth = getattr(self.local,'depth',0)
        try:
            if depth == 0:
                import database
                self.local.shared = bool(database.configured()) if self.shared is None else self.shared
                if self.local.shared:
                    target = self.path()
                    target.parent.mkdir(parents=True,exist_ok=True)
                    self.local.file = target.open('a+b')
                if not self.local.shared:pass
                elif os.name=='nt':
                    import msvcrt
                    self.local.file.seek(0);self.local.file.write(b'0');self.local.file.flush();self.local.file.seek(0)
                    msvcrt.locking(self.local.file.fileno(),msvcrt.LK_LOCK,1)
                else:
                    import fcntl
                    fcntl.flock(self.local.file.fileno(),fcntl.LOCK_EX)
            self.local.depth = depth+1
            return self
        except BaseException:
            file=getattr(self.local,'file',None)
            if depth==0 and file:file.close()
            self.thread_lock.release()
            raise

    def __exit__(self,*error):
        self.local.depth -= 1
        try:
            if not self.local.depth:
                if not self.local.shared:return
                if os.name=='nt':
                    import msvcrt
                    self.local.file.seek(0);msvcrt.locking(self.local.file.fileno(),msvcrt.LK_UNLCK,1)
                else:
                    import fcntl
                    fcntl.flock(self.local.file.fileno(),fcntl.LOCK_UN)
                self.local.file.close()
        finally:self.thread_lock.release()
