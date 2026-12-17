"""Publish workspace media in the same transaction as its registration and recover abandoned files."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
from uuid import UUID

import export_staging


def file_digest(path):
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
        return digest.hexdigest()


def recover_publication(store, stage):
    """Roll back only the file identified by this abandoned stage, never another import."""
    marker = stage/'publication.json'
    if not marker.is_file() or marker.is_symlink():
        return
    try:
        data = json.loads(marker.read_bytes())
        filename = data['filename']
        suffix = Path(filename).suffix
        if suffix not in store.ALLOWED or filename != UUID(data['id']).hex + suffix:
            return
        identity = (data['device'],data['inode'],data['size'])
        expected = data['sha256']
    except (KeyError, ValueError, TypeError, AttributeError):
        return  # Publication only starts after a complete marker has been written.
    path = store.DATA/'media'/filename
    with store.connect() as db:
        # Hold the writer lock for the row lookup and unlink. This maintenance
        # transaction always rolls back. An expired uploader may leave a staged
        # file, but must never authorize or commit a workspace mutation here.
        db.execute('BEGIN IMMEDIATE')
        try:
            if db.execute('SELECT 1 FROM media WHERE id=? OR file=?',(data['id'],filename)).fetchone():
                return
            try:
                actual = path.lstat()
            except FileNotFoundError:
                return
            if stat.S_ISREG(actual.st_mode) and (actual.st_dev,actual.st_ino,actual.st_size)==identity and file_digest(path)==expected:
                path.unlink()
        finally:
            db.rollback()


def reap(store):
    export_staging.reap(store.DATA/'media',lambda folder: recover_publication(store,folder))


@contextmanager
def stage(store):
    """Lease a same-volume directory until publication commits or rolls back."""
    with export_staging.draft_stage(store.DATA/'media', lambda folder: recover_publication(store, folder)) as folder:
        yield folder
        # All participating registrars have left their DB contexts successfully.
        (folder/'publication.json').unlink(missing_ok=True)


def publish(store, staged, media_id, filename, size, digest):
    """Call inside the inserting transaction. The marker precedes the final rename."""
    destination = store.DATA/'media'/filename
    if os.path.lexists(destination):
        raise ValueError('导入文件名与已有内容冲突，请核对工作区。')
    info = staged.stat()
    with (staged.parent/'publication.json').open('x') as marker:
        json.dump(dict(id=media_id, filename=filename, device=info.st_dev, inode=info.st_ino,
                       size=size, sha256=digest), marker)
        marker.flush()
        os.fsync(marker.fileno())
    os.replace(staged, destination)
