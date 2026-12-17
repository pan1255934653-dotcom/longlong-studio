"""Match JSON draft references to local media and recognize older QuickTime containers."""
import hashlib
import json
import media_types
from media_references import media_references
import os
from pathlib import Path
import re
import stat
import subprocess
from uuid import uuid4


def movie_data_ranges(path):
    """Yield local QuickTime sample-data ranges without reading their payload."""
    with path.open('rb') as movie:
        end = os.fstat(movie.fileno()).st_size
        while movie.tell() < end:
            start = movie.tell()
            header = movie.read(8)
            if len(header) < 8:
                return
            size, kind = int.from_bytes(header[:4], 'big'), header[4:]
            if size == 1:
                extended = movie.read(8)
                if len(extended) < 8:
                    return
                size = int.from_bytes(extended, 'big')
            elif size == 0:
                size = end - start
            limit = start + size
            if not movie.tell() <= limit <= end:
                return
            if kind == b'mdat':
                yield movie.tell(), limit
            elif kind == b'wide' and limit - movie.tell() >= 8:
                # Older muxers wrapped a zero-sized mdat inside a wide atom.
                if movie.read(8) == bytes(4) + b'mdat':
                    yield movie.tell(), limit
            movie.seek(limit)


def check_movie(path, suffix):
    if suffix not in {'.mp4', '.mov'}:
        return

    def probe(*options):
        try:
            result = subprocess.run([
                'ffprobe', '-v', 'error', '-protocol_whitelist', 'file',
                '-enable_drefs', '0', '-use_absolute_path', '0', '-f', 'mov',
                '-read_intervals', '%+#8', *options, '-show_entries',
                'stream=index,codec_type:packet=stream_index,pos,size', '-of', 'json', str(path)
            ], capture_output=True, timeout=30)
            return json.loads(result.stdout) if result.returncode == 0 else {}
        except (OSError, subprocess.TimeoutExpired, ValueError) as error:
            raise ValueError('无法核对备份中的 MP4/MOV 素材：' + path.name) from error

    def contains_sample(packets, tracks):
        spans = []
        for packet in packets:
            if packet.get('stream_index') not in tracks:
                continue
            pos, size = packet.get('pos'), packet.get('size')
            if str(pos).isdigit() and str(size).isdigit() and int(size) > 0:
                spans.append((int(pos), int(pos) + int(size)))
        # A demuxer may also report packets pointing into headers or unused padding.
        return bool(spans) and any(start <= pos and stop <= limit
                                   for start, limit in movie_data_ranges(path) for pos, stop in spans)

    sample = probe()
    tracks = {s['index'] for s in sample.get('streams', []) if s.get('codec_type') in {'video', 'audio'}}
    packets = sample.get('packets', [])
    if contains_sample(packets, tracks):
        return
    if len(packets) >= 8:
        # Initial timecode or subtitle packets can precede all picture and sound.
        for track in sorted(tracks - {p.get('stream_index') for p in packets}):
            if contains_sample(probe('-select_streams', str(track)).get('packets', []), {track}):
                return
    raise ValueError('备份素材没有可读取的 MP4/MOV 画面或声音：' + path.name)


def media_type(record):
    name=record.get('name') or record.get('file') or ''
    suffix=Path(name).suffix.lower() if isinstance(name,str) else ''
    mime = media_types.media_mime(name, record.get('mime'))
    family = mime.partition('/')[0] if mime.startswith(('audio/', 'image/', 'video/')) else ''
    return family,mime,suffix


def json_media_links(records, rows, directory, state):
    """Match source references to verified files, keeping unresolved ID collisions separate."""
    local = {row['id']: row for row in rows}
    by_hash, unindexed = {}, {}
    for row in rows:
        if row['sha256']:
            by_hash.setdefault(str(row['sha256']).lower(), []).append(row)
        else:
            unindexed.setdefault(row['size'], []).append(row)
    if not isinstance(records, list):
        raise ValueError('JSON 备份的媒体清单需要数组。')
    descriptors = {}
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get('id'), str) or not record['id']:
            raise ValueError('JSON 备份包含无效的媒体编号。')
        identifier, digest, size = record['id'], record.get('sha256'), record.get('size')
        if size is not None and (type(size) is not int or size < 0):
            raise ValueError('JSON 备份含无效的媒体大小：' + identifier)
        if digest not in (None, '') and (not isinstance(digest, str) or not re.fullmatch('[0-9a-fA-F]{64}', digest)):
            raise ValueError('JSON 备份含无效的媒体 SHA-256：' + identifier)
        descriptor = (digest.lower() if digest else None, size, *media_type(record))
        if identifier in descriptors and descriptors[identifier] != descriptor:
            raise ValueError('JSON 备份含相同编号但内容不同的媒体记录。')
        descriptors[identifier] = descriptor
    links, unavailable, checked = {}, {}, {}
    referenced = media_references(state['projects'], local.keys() | descriptors.keys())
    for identifier in sorted(referenced):
        digest, size, family, mime, suffix = descriptors.get(identifier, (None, None, '', '', ''))
        if digest is None:
            # Older drafts have only the original ID. Verify the destination's own
            # registration and bytes; a different ID of the same size proves nothing.
            matches = [local[identifier]] if identifier in local else []
        else:
            unknown = ([*unindexed.get(size, []), *unindexed.get(None, [])] if size is not None
                       else [row for group in unindexed.values() for row in group])
            matches = by_hash.get(digest, []) + unknown
        matches = [row for row in matches if not family or media_type(row)[0] == family]
        if not family and len({media_type(r)[0] for r in matches}) > 1:
            matches = [row for row in matches if row['id'] == identifier]

        def rank(row):
            _, local_mime, local_suffix = media_type(row)
            return bool(mime and local_mime != mime), bool(suffix and local_suffix != suffix), row['id'] != identifier

        for row in sorted(matches, key=rank):
            if size is not None and row['size'] not in (size, None):
                continue
            if row['id'] not in checked:
                checked[row['id']] = file_identity(directory / row['file'], row['size'])
            identity = checked[row['id']]
            expected = digest or str(row['sha256'] or '').lower()
            if identity and (not expected or identity[1] == expected) and (size is None or identity[0] == size):
                links[identifier] = row['id']
                break
        if identifier not in links and identifier in local:
            unavailable[identifier] = uuid4().hex
    return links, unavailable


def file_identity(path, size):
    try:
        if not path.is_file():return None
        with path.open('rb') as source:
            before=os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size == 0 or (size is not None and size!=before.st_size):return None
            actual=hashlib.sha256()
            while block:=source.read(1024*1024):actual.update(block)
            after=os.fstat(source.fileno())
            if before.st_ctime_ns!=after.st_ctime_ns or not os.path.samestat(before,path.stat()):return None
            return before.st_size,actual.hexdigest()
    except (FileNotFoundError,PermissionError):
        return None
