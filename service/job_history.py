"""Serialize a complete job list, optionally sharing large repeated strings for LAN clients."""
import gzip
import io
import json
import re
import sys
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from itertools import chain
from threading import Lock
from typing import NamedTuple
import http_compression


MIN_HISTORY_CHARS = 1024 * 1024
MIN_STRING_CHARS = 256
MAX_POOL_BYTES = 32 * 1024 * 1024
MAX_CACHE_BYTES = 48 * 1024 * 1024
LEGACY_ERROR_FIELD = re.compile(r'"error(?:Summary)?"\s*:\s*"(?:工作流节点校验失败：|ComfyUI执行失败：|供应商返回|远程生成)')
ESCAPED_UNICODE = re.compile(r'\\u')


def display_error(provider, value):
    if not isinstance(value,str) or provider not in ('comfyui','minimax','openai'):return value
    if provider=='comfyui' and value.startswith(('工作流节点校验失败：','ComfyUI执行失败：')):
        prefix=value.partition('：')[0]
    elif value.startswith(('供应商返回错误：','远程生成failed：','远程生成error：','远程生成cancelled：','远程生成canceled：')):
        prefix=value.partition('：')[0]
    elif value.startswith('供应商返回') and '：' in value:
        prefix='供应商返回错误'
    else:return value
    return prefix+'：请在供应商端查看详情。'


def public_job(job):
    """Project an action or ledger receipt without changing the stored job or its events."""
    provider=((job.get('request') or {}).get('provider') or {}).get('type')
    if provider not in ('comfyui','minimax','openai'):return job
    result=job.copy()
    for key in ('error','errorSummary'):
        if key in result:result[key]=display_error(provider,result[key])
    if job.get('events'):
        result['events']=[{**event,'errorSummary':display_error(provider,event['errorSummary'])}
                          if isinstance(event,dict) and 'errorSummary' in event else event for event in job['events']]
    return result


def media_summary(job):
    result = job.get('result')
    if not isinstance(result, dict) or not isinstance(result.get('base64'), list):
        return job
    summary = result.copy()
    summary['hasEncodedMedia'] = bool(summary.pop('base64'))
    return {**job, 'result': summary}


def public_row(db, raw, *, media_metadata=False):
    """Hide opaque vendor dumps in historical job diagnostics; preserve frozen inputs and results."""
    encoded=media_metadata and ('"base64"' in raw or ESCAPED_UNICODE.search(raw))
    if getattr(db,'dialect',None)=='postgres':
        # The existing SQLite JSON text editor preserves numeric lexemes in
        # frozen requests. Use it only as a local text processor, not a second
        # business store; JSONB round-trips would rewrite those raw tokens.
        from contextlib import closing
        import sqlite3
        if not (encoded or LEGACY_ERROR_FIELD.search(raw) or ESCAPED_UNICODE.search(raw)):return raw
        with closing(sqlite3.connect(':memory:')) as editor:return public_row(editor,raw,media_metadata=media_metadata)
    if encoded:
        # Only the media store and backups need the recovery bytes.
        raw=db.execute('''SELECT CASE WHEN json_type(?1,'$.result.base64')='array' THEN
            json_set(json_remove(?1,'$.result.base64'),'$.result.hasEncodedMedia',
                     json(CASE WHEN json_array_length(?1,'$.result.base64')>0 THEN 'true' ELSE 'false' END))
            ELSE ?1 END''',(raw,)).fetchone()[0]
    if not (LEGACY_ERROR_FIELD.search(raw) or ESCAPED_UNICODE.search(raw)):
        return raw
    provider=db.execute("SELECT json_extract(?, '$.request.provider.type')",(raw,)).fetchone()[0]
    if provider not in ('comfyui','minimax','openai'):
        return raw
    fields=db.execute("""
        SELECT '$.error', json_extract(?1, '$.error')
        UNION ALL SELECT '$.errorSummary', json_extract(?1, '$.errorSummary')
        UNION ALL SELECT '$.events[' || e.key || '].errorSummary', json_extract(e.value, '$.errorSummary')
          FROM json_each(?1, '$.events') e WHERE e.type='object'
    """,(raw,)).fetchall()
    for path, value in fields:
        safe=display_error(provider,value)
        if safe!=value:
            # SQLite retains JSON number tokens and nested frozen inputs without decoding them in Python.
            raw=db.execute('SELECT json_replace(?,?,?)',(raw,path,safe)).fetchone()[0]
    return raw


def raw_pieces(rows):
    yield b'{"jobs":['
    for index, raw in enumerate(rows):
        if index:
            yield b','
        yield raw.encode('utf-8')
    yield b']}'


def history_pieces(rows, compact):
    if not compact:
        yield from raw_pieces(rows)
        return
    rows = iter(rows)
    preview = []
    chars = 0
    for raw in rows:
        preview.append(raw)
        chars += len(raw)
        if chars >= MIN_HISTORY_CHARS:
            break
    if chars < MIN_HISTORY_CHARS:
        yield from raw_pieces(preview)
        return

    strings = {}
    pool_size = 0
    repeated_chars = 0

    def encode(value):
        nonlocal pool_size, repeated_chars
        if isinstance(value, str):
            if len(value) >= MIN_STRING_CHARS:
                index = strings.get(value)
                if index is not None:
                    repeated_chars += len(value)
                    return '\x00' + str(index)
                cost = sys.getsizeof(value) + 128
                if pool_size + cost <= MAX_POOL_BYTES:
                    strings[value] = index = len(strings)
                    pool_size += cost
                    return '\x00' + str(index)
            return '\x00' + value if value.startswith('\x00') else value
        if isinstance(value, list):
            for index, item in enumerate(value):
                value[index] = encode(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                value[key] = encode(item)
        return value

    def integer(token):
        # JSON.parse preserves the sign of zero. Python int does not.
        return -0.0 if token == '-0' else int(token)

    def record_bytes(raw):
        record = encode(json.loads(raw, parse_int=integer))
        text = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        return text.encode('utf-8', errors='backslashreplace')

    sample = [record_bytes(raw) for raw in preview]
    if repeated_chars * 10 < chars:
        strings.clear()
        del sample
        yield from raw_pieces(chain(preview, rows))
        return
    del preview
    yield b'{"jobs":['
    yield b','.join(sample)
    del sample
    for raw in rows:
        yield b','
        yield record_bytes(raw)
    yield b'],"jobStrings":['
    for index, string in enumerate(strings):
        if index:
            yield b','
        yield json.dumps(string, ensure_ascii=False).encode('utf-8', errors='backslashreplace')
    yield b']}'


def full_history(rows, compact=False):
    output = io.BytesIO()
    for piece in history_pieces(rows, compact):
        output.write(piece)
    return output.getvalue()


def history_chunks(rows, compact):
    buf = io.BytesIO()
    for piece in history_pieces(rows, compact):
        buf.write(piece)
        if buf.tell() >= 256 * 1024:
            yield buf.getvalue()
            buf = io.BytesIO()
    if buf.tell():
        yield buf.getvalue()


class NetworkSnapshot(NamedTuple):
    body: bytes
    compressed: bool


def network_snapshot(rows, compact=True, encoding='gzip'):
    chunks = history_chunks(rows, compact)
    first = next(chunks)
    if len(first) < 256 * 1024:
        return NetworkSnapshot(first, False)
    if encoding == 'br':
        return NetworkSnapshot(http_compression.brotli_body(chain((first,), chunks)), True)
    # Encode the next batch on the SQLite reader while zlib compresses the previous batch.
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=output, mode='wb', compresslevel=1, mtime=0) as zipped:
        with ThreadPoolExecutor(max_workers=1) as worker:
            pending = worker.submit(zipped.write, first)
            for chunk in chunks:
                pending.result()
                pending = worker.submit(zipped.write, chunk)
            pending.result()
    if not compact:
        # Match gzip.compress's fixed 10-byte header on this Python/platform.
        # The raw JSON, DEFLATE stream and checksum remain the same.
        output.seek(0)
        output.write(gzip.compress(b'', compresslevel=1, mtime=0)[:10])
    return NetworkSnapshot(output.getvalue(), True)


class HistoryCache:
    """Bound full responses by bytes and authorization scope, coalescing identical in-flight reads."""
    def __init__(self):
        self.lock = Lock()
        self.revision = None
        self.entries = OrderedDict()
        self.size = 0
        self.pending = {}
        self.access = OrderedDict()

    def visible_scope(self, key, read):
        with self.lock:
            if key in self.access:
                self.access.move_to_end(key)
                return self.access[key]
        scope = read()
        with self.lock:
            self.access[key] = scope
            if len(self.access) > 16:
                self.access.popitem(last=False)
        return scope

    def get(self, key, read):
        with self.lock:
            version = key[0]
            if (self.revision is None or self.revision[0] != version[0] or
                    self.revision[1] < version[1]):
                self.revision = version
                self.entries.clear()
                self.size = 0
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]
            future = self.pending.get(key)
            owner = future is None
            if owner:
                self.pending[key] = future = Future()
        if not owner:
            return future.result()
        try:
            result = read()
            with self.lock:
                size = len(result.body)
                if self.revision == key[0] and result.compressed and size <= MAX_CACHE_BYTES:
                    while self.size + size > MAX_CACHE_BYTES:
                        _, old = self.entries.popitem(last=False)
                        self.size -= len(old.body)
                    self.entries[key] = result
                    self.size += size
            future.set_result(result)
            return result
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self.lock:
                del self.pending[key]
