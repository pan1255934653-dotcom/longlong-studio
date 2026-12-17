"""Portable types for media formats accepted by the workspace."""
from pathlib import Path

MIME_BY_SUFFIX = {
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
    '.webp': 'image/webp', '.gif': 'image/gif', '.svg': 'image/svg+xml',
    '.mp4': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm',
    '.mp3': 'audio/mpeg', '.wav': 'audio/x-wav', '.m4a': 'audio/mp4', '.ogg': 'audio/ogg',
}


EXPLICIT_TYPES = frozenset(MIME_BY_SUFFIX.values()) | {
    'audio/webm', 'video/ogg', 'audio/wav', 'audio/x-m4a', 'audio/mp4a-latm',
}


def media_mime(name, recorded=None):
    """Keep known media roles and emit a safe Content-Type on every host."""
    if isinstance(recorded, str) and '\r' not in recorded and '\n' not in recorded:
        essence = recorded.partition(';')[0].strip().lower()
        if essence in EXPLICIT_TYPES:
            return essence
    suffix = Path(name).suffix.lower() if isinstance(name, str) else ''
    return MIME_BY_SUFFIX.get(suffix, 'application/octet-stream')


def registered_media(row):
    record = dict(row)
    record['mime'] = media_mime(record['name'], record['mime'])
    return record
