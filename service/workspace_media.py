"""Read authorized media, register generator output, and verify cached probes against stored bytes."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from uuid import uuid4

import media_publication
import media_types
import project_access
import workspace_runtime


def media_row(db, media_id, *, single=False):
    row = db.execute('SELECT * FROM media WHERE id=?', (media_id,)).fetchone()
    project_access.require_media(db, media_id, missing=row is None, single=single)
    return row


def media_record(media_id):
    with workspace_runtime.store.connect() as db:
        row = media_row(db, media_id)
    if not row or not (workspace_runtime.store.DATA / 'media' / row['file']).is_file():
        raise ValueError('素材文件缺失。')
    return media_types.registered_media(row)


def generated_suffix(store, name, size, header):
    suffix = Path(name).suffix.lower()
    if suffix not in store.ALLOWED or not size:
        raise ValueError('生成器返回的媒体类型无效或文件为空。')
    if suffix in {'.mp4', '.mov'} and b'ftyp' not in header:
        raise ValueError('返回文件没有有效的MP4/MOV文件头。')
    return suffix


def register_generated_file(store, staged, name, size, digest):
    with staged.open('rb') as source:
        suffix = generated_suffix(store, name, size, source.read(128))
    return register_new(store, staged, Path(name).name, suffix, size, digest)


def import_media(raw, name):
    store = workspace_runtime.store
    suffix = generated_suffix(store, name, len(raw), raw[:128])
    with media_publication.stage(store) as stage:
        staged = stage/'file'
        staged.write_bytes(raw)
        return register_new(store, staged, Path(name).name, suffix, len(raw), hashlib.sha256(raw).hexdigest())


def import_media_file(path, name):
    store = workspace_runtime.store
    with media_publication.stage(store) as stage:
        staged = stage/'file'
        digest = hashlib.sha256()
        with path.open('rb') as source, staged.open('xb') as output:
            while chunk := source.read(1024 * 1024):
                output.write(chunk)
                digest.update(chunk)
            size = output.tell()
        return register_generated_file(store, staged, name, size, digest.hexdigest())


def receive_upload(handler, store, name):
    suffix = Path(name).suffix.lower()
    if suffix not in store.ALLOWED:
        raise ValueError('请选择常见图片、视频或声音文件。')
    with media_publication.stage(store) as stage:
        staged = stage/'file'
        digest = hashlib.sha256()
        with staged.open('xb') as stream:
            size = handler.copy_body(stream, store.MAX_MEDIA, digest)
            if not size:
                raise ValueError('不能导入空文件。')
        return register_new(store, staged, name, suffix, size, digest.hexdigest())


def register_new(store, staged, name, suffix, size, digest):
    identifier = uuid4().hex
    filename = identifier + suffix
    mime = media_types.media_mime(name)
    with store.connect() as db:
        db.execute('INSERT INTO media VALUES (?,?,?,?,?,?)', (identifier,name,mime,size,digest,filename))
        project_access.record_upload(db, identifier)
        media_publication.publish(store, staged, identifier, filename, size, digest)
    return dict(id=identifier, name=name, mime=mime, size=size, sha256=digest)


def inspect_media(media_id, *, record=None):
    m = media_record(media_id) if record is None else record
    if m['id'] != media_id:
        raise ValueError('素材标识与探测记录不一致。')
    with workspace_runtime.store.connect() as db:
        cached = db.execute('SELECT data FROM media_info WHERE id=?', (media_id,)).fetchone()
    path=workspace_runtime.store.DATA/'media'/m['file']
    stat=path.stat()
    fingerprint=[stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]
    if cached:
        value=json.loads(cached['data'])
        if value.get('fileFingerprint')==fingerprint and value.get('sha256')==m['sha256']:return value
    # Recheck bytes after a file changes; an old probe must not bless a damaged export.
    hasher=hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024*1024),b''):
            hasher.update(block)
    digest=hasher.hexdigest()
    if digest!=m['sha256']:raise ValueError('素材文件已损坏或被替换，与导入记录不一致，请重新导入。')
    if not shutil.which('ffprobe'):
        raise ValueError('本机需要ffprobe才能读取真实尺寸、时长和音轨。')
    proc = subprocess.run(['ffprobe','-v','error','-show_format','-show_streams','-of','json',str(workspace_runtime.store.DATA/'media'/m['file'])], capture_output=True, timeout=30)
    if proc.returncode:
        raise ValueError('媒体无法解码，请检查导入的文件。')
    result = json.loads(proc.stdout)
    video = next((x for x in result.get('streams',[]) if x.get('codec_type')=='video'), {})
    audio = [x for x in result.get('streams',[]) if x.get('codec_type')=='audio']
    info = dict(mediaId=media_id, fileFingerprint=fingerprint, readable=True, duration=float(result.get('format',{}).get('duration') or 0),width=video.get('width'),height=video.get('height'),audioTracks=len(audio),videoCodec=video.get('codec_name'),audioCodecs=[x.get('codec_name') for x in audio],size=m['size'],sha256=m['sha256'])
    with workspace_runtime.store.connect() as db:
        written = db.execute('INSERT OR REPLACE INTO media_info SELECT ?,? '
                             'WHERE EXISTS (SELECT 1 FROM media WHERE id=? AND file=? AND sha256=?)',
                             (media_id,json.dumps(info),media_id,m['file'],m['sha256']))
        if not written.rowcount:
            raise ValueError('素材已删除或更新，本次检测结果未保存。')
    return info


def media_tool(data):
    m = media_record(data['mediaId'])
    if not shutil.which('ffmpeg'):
        raise ValueError('本机需要ffmpeg执行抽帧和声音分离。')
    with tempfile.TemporaryDirectory(prefix='longlong-media-') as temp:
        action = data['action']
        out = Path(temp) / ('frame.jpg' if action == 'frame' else 'audio.wav')
        cmd = ['ffmpeg','-y','-v','error']
        if action == 'frame':
            t = max(0,float(data.get('time',0)))
            cmd += ['-ss',str(t),'-i',str(workspace_runtime.store.DATA/'media'/m['file']),'-frames:v','1',str(out)]
        elif action == 'audio':
            cmd += ['-i',str(workspace_runtime.store.DATA/'media'/m['file']),'-vn','-acodec','pcm_s16le',str(out)]
        else:
            raise ValueError('不支持的媒体操作。')
        done = subprocess.run(cmd,capture_output=True,timeout=120)
        if done.returncode or not out.is_file():
            raise ValueError('此位置无法抽帧，或当前媒体没有可提取音轨。')
        return dict(media=import_media_file(out, out.name))
