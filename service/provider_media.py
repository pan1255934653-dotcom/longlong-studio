"""Encode authorized workspace media for provider data URLs and multipart requests."""
import base64
from contextlib import contextmanager, ExitStack
import errno
import os
from tempfile import SpooledTemporaryFile
from threading import BoundedSemaphore
from urllib.parse import quote
from uuid import uuid4

import workspace_media
import workspace_runtime


def data_url(media_id):
    m=workspace_media.media_record(media_id)
    raw=(workspace_runtime.store.DATA/'media'/m['file']).read_bytes()
    # macOS may register WAV as x-wav; provider media allowlists use audio/wav.
    mime = 'audio/wav' if m['mime'] == 'audio/x-wav' else m['mime']
    return f'data:{mime};base64,'+base64.b64encode(raw).decode()


CHUNK_SIZE = 256 * 1024
# Each concurrent upload needs one handle. Limit the extra handles held for
# multi-file requests across the process, including custom providers with no slot limit.
_extra_file_slots = BoundedSemaphore(16)


def _chunks(sources):
    for source, remaining in sources:
        if isinstance(source, bytes):
            yield source
            continue
        while remaining:
            chunk = source.read(min(remaining, CHUNK_SIZE))
            if not chunk:
                raise OSError('素材在上传过程中被截短。')
            remaining -= len(chunk)
            yield chunk


def _open_parts(parts, opened):
    sources = []
    files = 0
    for part in parts:
        if isinstance(part, bytes):
            sources.append((part, len(part)))
            continue
        if files:
            if not _extra_file_slots.acquire(blocking=False):
                return None
            opened.callback(_extra_file_slots.release)
        source = opened.enter_context(part.open('rb'))
        sources.append((source, os.fstat(source.fileno()).st_size))
        files += 1
    return sources


@contextmanager
def upload_body(parts):
    """Prepare all bytes before submission, using bounded memory and file handles."""
    with ExitStack() as opened:
        try:
            sources = _open_parts(parts, opened)
        except OSError as error:
            if error.errno not in (errno.EMFILE, errno.ENFILE):
                raise
            sources = None
        if sources is not None:
            yield _chunks(sources), sum(size for _, size in sources)
            return

    # Release partial reservations before staging. Large requests spill to disk,
    # and any missing or shortened source still fails before a network submission.
    with SpooledTemporaryFile(max_size=CHUNK_SIZE) as staged:
        for part in parts:
            if isinstance(part, bytes):
                staged.write(part)
                continue
            with part.open('rb') as source:
                for chunk in _chunks([(source, os.fstat(source.fileno()).st_size)]):
                    staged.write(chunk)
        size = staged.tell()
        staged.seek(0)
        yield _chunks([(staged, size)]), size


@contextmanager
def multipart(body, ids, *, file_field='input_reference', filename_for=None, after_files=None):
    boundary = 'longlong-' + uuid4().hex
    parts = []
    def add_fields(fields):
        for key, value in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    add_fields(body)
    for identifier in ids:
        media = workspace_media.media_record(identifier)
        filename = filename_for(identifier, media) if filename_for else quote(media['name'], safe='.-_')
        parts.extend([
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\nContent-Type: {media["mime"]}\r\n\r\n'.encode(),
            workspace_runtime.store.DATA/'media'/media['file'], b'\r\n',
        ])
    add_fields(after_files or {})
    parts.append(f'--{boundary}--\r\n'.encode())
    with upload_body(parts) as (stream, size):
        yield stream, 'multipart/form-data; boundary=' + boundary, size
