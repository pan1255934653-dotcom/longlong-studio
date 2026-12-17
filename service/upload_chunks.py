"""Sequential uploads for one web process. Only the last part enters the normal write path."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import re
import tempfile
import threading
from typing import BinaryIO

from media_attachment import MAX_TARGET_BYTES
from workspace_archive import MAX_BACKUP_UPLOAD

TARGETS = {'/api/media', '/api/media/attach', '/api/restore'}
PART_LIMIT = 16 * 1024**2
IDLE_SECONDS = 15 * 60
MAX_PENDING = 32
MAX_PER_USER = 6


@dataclass
class Pending:
    stream: BinaryIO
    binding: tuple
    busy: bool = False
    timer: threading.Timer | None = None


_pending = {}
_lock = threading.Lock()


def expire(key, upload):
    with _lock:
        if _pending.get(key) is upload and not upload.busy and upload.timer is threading.current_thread():
            del _pending[key]
            upload.stream.close()


@contextmanager
def receive(handler, path, store):
    headers = handler.headers
    identifier = headers.get('X-Upload-Id', '')
    offset = int(headers.get('X-Upload-Offset', '-1'))
    total = int(headers.get('X-Upload-Length', '-1'))
    size = handler.body_length(PART_LIMIT)
    limits = {'/api/media': store.MAX_MEDIA, '/api/media/attach': store.MAX_MEDIA + MAX_TARGET_BYTES,
              '/api/restore': MAX_BACKUP_UPLOAD}
    if (not re.fullmatch('[a-f0-9]{32}', identifier) or size <= 0 or offset < 0
            or not offset + size <= total <= limits[path] or size == total):
        raise ValueError('文件大小或上传位置无效，请重新选择文件。')
    owner = handler.user['id'] if handler.user else None
    key = (owner, identifier)
    session = hashlib.sha256(store.AUTH.token(handler).encode()).digest()
    binding = (session, handler.path, total, headers.get('X-Longlong-Target-Bytes'))
    with _lock:
        upload = _pending.get(key)
        if upload is None and offset == 0:
            if len(_pending) >= MAX_PENDING or sum(k[0] == owner for k in _pending) >= MAX_PER_USER:
                raise ValueError('正在上传的文件较多，请稍后再试。')
            upload = Pending(tempfile.TemporaryFile(dir=store.DATA), binding)
            _pending[key] = upload
        if not upload or upload.busy or upload.binding != binding or upload.stream.tell() != offset:
            raise ValueError('文件上传已中断，请重新选择文件。')
        upload.busy = True
        if upload.timer:
            upload.timer.cancel()

    stream = upload.stream
    keep = False
    try:
        handler.copy_body(stream, PART_LIMIT)
        if stream.tell() < total:
            received = stream.tell()
            with _lock:
                upload.busy = False
                upload.timer = threading.Timer(IDLE_SECONDS, expire, (key, upload))
                upload.timer.daemon = True
                upload.timer.start()
                keep = True
            handler.json_response({'received': received})
            yield False
            return
        stream.seek(0)
        original = handler.rfile
        handler.rfile = stream
        headers.replace_header('Content-Length', str(total))
        try:
            yield True
        finally:
            handler.rfile = original
            headers.replace_header('Content-Length', str(size))
    finally:
        if not keep:
            with _lock:
                del _pending[key]
                stream.close()
