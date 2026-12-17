"""One reusable MP4 per process; concurrent readers have independent offsets."""
from concurrent.futures import Future
import tempfile
import threading
import weakref


class Artifact:
    def __init__(self):
        self.file = tempfile.TemporaryFile()
        self.close = weakref.finalize(self, self.file.close)
        self.lock = threading.Lock()
        self.size = 0


class Reader:
    def __init__(self, artifact):
        self.artifact = artifact
        self.position = 0

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        self.position = (0, self.position, self.artifact.size)[whence] + offset
        return self.position

    def read(self, size):
        with self.artifact.lock:
            self.artifact.file.seek(self.position)
            chunk = self.artifact.file.read(size)
        self.position += len(chunk)
        return chunk


class PreviewCache:
    def __init__(self, limit=256 * 1024**2):
        self.limit = limit
        self.lock = threading.Lock()
        self.latest = None
        self.pending = {}

    def open(self, key, render):
        with self.lock:
            if self.latest and self.latest[0] == key:
                return Reader(self.latest[1])
            owner = key not in self.pending
            future = self.pending.setdefault(key, Future())
        if owner:
            artifact = None
            try:
                artifact = Artifact()
                render(artifact.file)
                artifact.size = artifact.file.seek(0, 2)
                with self.lock:
                    if 0 < artifact.size <= self.limit:
                        self.latest = key, artifact
                    future.set_result(artifact)
                    del self.pending[key]
            except BaseException as error:
                if artifact is not None:
                    try:
                        artifact.close()
                    except OSError:
                        # Preserve the render error and wake all waiters even if
                        # flushing a full filesystem fails again during close.
                        pass
                with self.lock:
                    future.set_exception(error)
                    del self.pending[key]
                raise
        return Reader(future.result())
