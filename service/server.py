#!/usr/bin/env python3
"""Local production workspace with SQLite persistence and optional media tools."""
import storyboard_result
import media_publication
import workspace_media
import asset_extraction
import workspace_state
import argparse
from contextlib import contextmanager
import gzip
import io
import json
import mimetypes
import media_types
import os
from pathlib import Path
import re
import sqlite3
import sys
import subprocess
import socket
import signal
import tempfile
from threading import Thread
from workspace_transactions import begin_write, http_write, require_current_write, transaction

import auth
import asset_releases
import database
import release_updates
import voice_credentials
import card_covers
import project_covers
import download_receipts
from portable_draft import DraftAccessError
import export_staging
import http_compression
import prompt_templates
import workspace_changes
import workspace_routes
import upload_chunks
from process_lock import WorkspaceLock
import project_access
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit, unquote, quote
import zipfile

import workspace_bootstrap
import project_home

from timeline_composition import original_muted

ROOT = Path(__file__).resolve().parent.parent
# Always use the standalone local workspace. Ignore deployment credentials.
if __name__ == '__main__':
    # Isolate the desktop process from shell credentials and deployment settings.
    for key in list(os.environ):
        if key.upper() not in {'PATH','HOME','TEMP','TMP','TMPDIR','USERPROFILE','SYSTEMROOT','WINDIR',
                               'LANG','LC_ALL','LC_CTYPE','APPDATA','LOCALAPPDATA','PATHEXT','COMSPEC',
                               'VIRTUAL_ENV','SSL_CERT_FILE','SSL_CERT_DIR'}:
            os.environ.pop(key)
DATA = ROOT / 'data'
voice_credentials.bind_workspace(lambda: DATA)
MEDIA_LOCK = WorkspaceLock(lambda: DATA / '.media.lock')
MAX_JSON = 8 * 1024 * 1024
# Whole workspaces include multiple episodes, plans and recoverable history.
MAX_STATE_JSON = 64 * 1024 * 1024
MAX_MEDIA = 256 * 1024 * 1024
ALLOWED = frozenset(media_types.MIME_BY_SUFFIX)
AUTH = None


@contextmanager
def connect():
    with database.open_connection(DATA) as conn, transaction(conn):
        yield conn


def initialize(*, acquire_owner=False, bootstrap=None, schema_ready=True):
    global AUTH
    postgres = bool(database.configured())
    if bootstrap is None:bootstrap = not postgres
    release_updates.initialize(sys.modules[__name__])
    if acquire_owner and not database.configured():release_updates.CONTROL.own()
    DATA.mkdir(parents=True, exist_ok=True)
    if bootstrap:export_staging.reap(DATA / 'exports')
    (DATA / 'media').mkdir(exist_ok=True)
    workspace_bootstrap.initialize(sys.modules[__name__], bootstrap=bootstrap, postgres=postgres)
    if bootstrap:media_publication.reap(sys.modules[__name__])
    AUTH = auth.Access(sys.modules[__name__],
                       required=os.environ.get('LONGLONG_REQUIRE_LOGIN') == '1',
                       public_origin=os.environ.get('LONGLONG_PUBLIC_ORIGIN', ''),
                       additional_origins=os.environ.get('LONGLONG_ADDITIONAL_ORIGINS', ''), initialize=bootstrap)
    if bootstrap and postgres:
        with connect() as db:
            db.raw.execute('CREATE TABLE IF NOT EXISTS longlong_schema(version bigint PRIMARY KEY)')
            db.raw.execute('INSERT INTO longlong_schema SELECT %s WHERE NOT EXISTS (SELECT 1 FROM longlong_schema) ON CONFLICT DO NOTHING',(1 if schema_ready else 0,))
    global BUILD_IDENTITY
    BUILD_IDENTITY = release_updates.CONTROL.current


def load_state(db=None, row=None):
    if db is None:
        with connect() as connection:
            return load_state(connection)
    if row is None:
        row = db.execute('SELECT * FROM workspace WHERE id=1').fetchone()
    media = [media_types.registered_media(x) for x in db.execute('SELECT id,name,mime,size,sha256 FROM media')]
    return dict(revision=row['revision'], state=workspace_state.normalize(json.loads(row['state'])), media=media)


def validate_state(state):
    from contracts import validate_workspace
    validate_workspace(state)


def state_tag(db):
    row = db.execute("SELECT instance,version FROM response_versions WHERE resource='state'").fetchone()
    scope = '-' + project_access.user()['id'] if project_access.user() else ''
    return f'"state-{row["instance"]}-{row["version"]}{scope}"'


def save_locked(db, revision, previous, state, reference_edits):
    """All writers reconcile against the row read in their write transaction."""
    validate_state(state)
    workspace_state.normalize(state, sync=True)
    validate_state(state)
    import budget
    budget.copy_spent({p['id']:p for p in previous.get('projects', [])}, state)
    import reference_bindings
    # previous is private to this transaction and only read by reconciliation below.
    original = workspace_state.normalize(previous, sync=True, readonly_mirrors=True)
    prompt_templates.protect_versions(original, state)
    import project_metadata
    import voice_identity
    for project in state.get('projects', []):
        project_metadata.reconcile(project)
        voice_identity.normalize(project)
    import prompt_documents
    prompt_documents.reconcile(original, state)
    reference_bindings.preserve_choices(original, state, manual=reference_edits)
    import workbench
    workbench.prepare(original, state)
    from contracts import mark_downstream
    mark_downstream(original, state)
    validate_state(state)
    result = db.execute('UPDATE workspace SET revision=revision+1,state=? WHERE id=1 AND revision=?', (json.dumps(state, ensure_ascii=False), revision))
    return revision + 1 if result.rowcount == 1 else None


def save_state(revision, state, *, reference_edits=True):
    with connect() as db:
        begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        if row['revision'] != revision:return None
        return save_locked(db, revision, json.loads(row['state']), state, reference_edits)


def save_workspace_request(request):
    revision = request['revision']
    patch = request.get('patchVersion') == 1 and 'changes' in request
    with connect() as db:
        begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        updated = None
        # Legacy callers may echo the GET payload, including its advertised baseTag.
        # A full request explicitly opts into the same validator with ifBaseTag.
        tag_field = 'baseTag' if patch else 'ifBaseTag'
        if row['revision'] == revision and (not patch and tag_field not in request or request.get(tag_field) == state_tag(db)):
            previous = json.loads(row['state'])
            base = project_access.view(previous)
            if patch:
                submitted = workspace_state.normalize(workspace_changes.copy_json_tree(base))
                state = workspace_changes.copy_json_tree(submitted)
                # The canonical pass copies incoming values. Run it first so a later
                # nested edit in the submitted view cannot mutate the shared request.
                workspace_changes.apply(state, request['changes'], project_append=True, preserve_numbers=True)
                workspace_changes.apply(submitted, request['changes'], project_append=True)
            else:
                state = workspace_changes.preserve_number_forms(base, request['state'])
            project_access.check_prompt_settings(base, state)
            validate_state(state)
            state = project_access.merge_save(db, previous, state)
            updated = save_locked(db, revision, previous, state, True)
        tag = state_tag(db)
        if updated is None:
            return dict(error='其他成员或窗口已保存新版本。当前输入未保存，请保留后再处理冲突。',
                        code='revision_conflict', patchVersion=1, projectAppend=True, baseTag=tag, **load_state(db, row)), 409
        ack = dict(revision=updated, patchVersion=1, projectAppend=True, baseTag=tag)
    if patch:ack['changes'] = workspace_changes.differences(submitted, project_access.view(state))
    else:ack['state'] = project_access.view(state)
    return ack, 200


def timestamp(seconds):
    ms = round(seconds * 1000)
    return f'{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}'


def build_export(project, ep=None, output=None):
    import exporter
    import review_handoff
    ep=ep or project
    items,total=exporter.timeline(ep)
    buffer=output if output is not None else io.BytesIO();srt=[]
    notes=review_handoff.review_rows(ep,items)
    repairs=review_handoff.repair_rows(ep,items,project)
    manifest=dict(project=project['name'],episode=exporter.episode_name(project,ep),ratio=project['ratio'],scope='selected_shots',totalShots=len(ep['shots']),includedShots=len(items),duration=total,shots=[],reviewNotes=notes,reviewRepairs=repairs)
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as z:
        for item in items:
            shot=item['shot'];candidate=item['candidate'];media=item['media'];i=item['order']
            name=f'media/SH{i:02d}_{media["file"]}'
            digest=exporter.write_archive_media(z,DATA/'media'/media['file'],name,media.get('sha256'))
            record=dict(order=i,shotId=shot['id'],title=shot['title'],candidateId=candidate['id'],file=name,sha256=digest,plannedDuration=shot['duration'],dialogue=shot['dialogue'],issues=shot['issues'],inputSnapshot=candidate.get('inputSnapshot'),sourceIn=item['start'],duration=item['duration'],targetStart=item['targetStart'],track=item['track'],insertFor=shot.get('insertFor'),muteOriginal=original_muted(item),faceFlags=candidate.get('faceFlags',[]),faceCheck=candidate.get('faceCheck'))
            import segments
            record['internalPlanning']=dict(basis='planned-not-observed',shots=segments.timeline(shot))
            if shot.get('audioMediaId'):
                audio=workspace_media.media_record(shot['audioMediaId']);audio_path=f'media/SH{i:02d}_audio_{audio["file"]}'
                digest=exporter.write_archive_media(z,DATA/'media'/audio['file'],audio_path,audio.get('sha256'))
                record.update(audioFile=audio_path,audioSha256=digest,audioOffset=shot.get('audioOffset',shot.get('edit',{}).get('audioOffset',0)))
            manifest['shots'].append(record)
            srt.extend(exporter.subtitle_cues(item))
        subtitle='\n'.join(f'{i+1}\n{timestamp(start)} --> {timestamp(start+duration)}\n{text}\n' for i,(start,duration,text) in enumerate(sorted(srt)))
        z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
        z.writestr('字幕草稿_按实际时间线.srt',subtitle)
        # Retain the historical filename for existing handoff readers.
        z.writestr('字幕草稿_按计划时长.srt',subtitle)
        z.writestr('交接说明.txt',f'项目：{project["name"]}\n包含 {len(items)}/{len(ep["shots"])} 个已选镜头及独立声音。\n清单记录实际入出点、主镜与插入特写轨道、声音偏移；字幕按实际选用范围裁切；段内字幕使用规划时点，不代表已对齐真实发声，逐句时点仍需剪辑核对。\n请在剪辑账号的私有目录解压素材包。\n'+review_handoff.review_text(notes,repairs))
    return buffer.getvalue() if output is None else None


class Handler(BaseHTTPRequestHandler):
    def json_response(self, value, status=200, extra=None):
        value = project_access.response(value)
        raw = json.dumps(value, ensure_ascii=False).encode()
        self.send_bytes(raw, 'application/json; charset=utf-8', status, extra)

    def host_allowed(self):
        # The optional no-login mode is for loopback only, including the Host
        # header; a DNS name resolving to loopback must not bypass this boundary.
        if AUTH.enabled():
            return True
        try:
            host = urlsplit('http://' + self.headers.get('Host', '')).hostname
        except ValueError:
            host = None
        if not host or not auth.loopback(host):
            self.json_response(dict(error='单机模式仅接受本机地址；共享使用请启用登录。'), 403)
            return False
        return True

    def resource_validator(self):
        tag = self.headers.get('If-None-Match', '')
        return tag.removeprefix('W/')

    def network_encoding(self, *, immutable_asset=False):
        # The local gateway reaches the API over loopback, but forwards browser
        # traffic. This header affects encoding only, never authentication.
        if auth.loopback(self.client_address[0]) and not self.headers.get('X-Forwarded-For'):
            return None
        startup_read = getattr(self, 'command', None) == 'GET' and urlsplit(self.path).path in {
            '/api/state', '/api/jobs', '/api/home', '/api/catalog', '/api/templates'}
        return http_compression.negotiate(self.headers.get('Accept-Encoding', ''), allow_brotli=startup_read or immutable_asset)

    def send_bytes(self, raw, mime, status=200, extra=None):
        path = urlsplit(self.path).path
        tagged_read = extra and 'ETag' in extra and path in {'/api/jobs','/api/state','/api/home'}
        conflict = status == 409 and path == '/api/state'
        if tagged_read or conflict:
            vary = 'Accept-Encoding, X-Longlong-Job-History, X-Longlong-Job-Media' if path == '/api/jobs' else 'Accept-Encoding'
            extra = dict(extra or {}, Vary=vary)
        compressible = mime.split(';', 1)[0] in {
            'application/json', 'application/javascript', 'text/javascript',
            'text/html', 'text/css', 'image/svg+xml', 'text/plain'}
        if compressible:
            extra = dict(extra or {})
            vary = [v.strip() for v in extra.get('Vary', '').split(',') if v.strip()]
            if not any(v.lower() == 'accept-encoding' for v in vary):vary.append('Accept-Encoding')
            extra['Vary'] = ', '.join(vary)
            # Preserve JSON, conflict bases and immutable assets byte-for-byte
            # after decoding. Media and range transfers keep their original wire format.
            encoding = None if 'Content-Encoding' in extra else self.network_encoding()
            if encoding:
                if status in (200, 409) and len(raw) >= 16 * 1024:
                    raw = (http_compression.brotli_body((raw,)) if encoding == 'br'
                           else gzip.compress(raw, compresslevel=1, mtime=0))
                    extra['Content-Encoding'] = encoding
                    if extra.get('ETag') and not extra['ETag'].startswith('W/'):
                        extra['ETag'] = 'W/' + extra['ETag']
                elif status == 304 and tagged_read and self.headers.get('If-None-Match','').startswith('W/'):
                    extra['ETag'] = 'W/' + extra['ETag']
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(raw)))
        if not extra or 'Cache-Control' not in extra:
            self.send_header('Cache-Control', 'no-store' if mime.startswith('application/json') else 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def send_file(self, stream, mime, extra=None):
        """Send a completed temporary artifact without retaining its bytes in RAM."""
        parsed = urlsplit(self.path)
        if AUTH is not None and parsed.path in download_receipts.PATHS:
            # A local workspace can enable login while an anonymous archive is being prepared.
            if not self.host_allowed() or not AUTH.authorize(self, parsed.path, 'GET'):
                return
            project_access.bind({k:v[0] for k,v in parse_qs(parsed.query).items()})
        stream.seek(0, 2)
        size = stream.tell()
        stream.seek(0)
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(size))
        self.send_header('Cache-Control', 'private, no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        query = parse_qs(parsed.query)
        token = query.get('downloadToken', [''])[0]
        if parsed.path in download_receipts.PATHS and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', token):
            # A non-sensitive, short-lived receipt lets the initiating page
            # distinguish preparing an artifact from handing it to the browser.
            self.send_header('Set-Cookie', f'longlong_download_{token}=started; Path=/; Max-Age=60; SameSite=Strict')
        headers = dict(extra or {})
        if parsed.path in download_receipts.PATHS and 'Content-Disposition' in headers:
            name = query.get('downloadName', [''])[0].replace('\\', '/').rsplit('/', 1)[-1]
            name = re.sub(r'[\r\n\x00-\x1f"]', '', name)[:200].strip()
            if name:headers['Content-Disposition'] += "; filename*=UTF-8''" + quote(name, safe='')
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        download_receipts.finish(getattr(self, 'download_receipt', None), 'started')
        self.download_receipt = None  # The transfer no longer owns an active reservation.
        while chunk := stream.read(1024 * 1024):
            self.wfile.write(chunk)

    @release_updates.tracked
    def do_GET(self):
        path = urlsplit(self.path).path
        self.download_receipt = None
        try:
            if not self.host_allowed():
                return
            if AUTH.dispatch(self, path, 'GET'):
                return
            if not AUTH.authorize(self, path, 'GET'):
                return
            project_access.begin(self, sys.modules[__name__])
            if release_updates.dispatch(self, path, 'GET', sys.modules[__name__]):
                return
            if path in download_receipts.PATHS or path == '/api/download-status':
                query = parse_qs(urlsplit(self.path).query)
                receipt = download_receipts.key(AUTH.token(self), query.get('downloadToken', [''])[0])
                if path == '/api/download-status':
                    return self.json_response(download_receipts.details(receipt))
                admission = download_receipts.reserve(receipt)
                if admission == 'duplicate':
                    return self.json_response({'error':'这次下载已经受理，请先检查浏览器下载记录。'}, 409)
                if admission == 'busy':
                    return self.json_response({'error':'正在准备的下载较多，请稍后再试。'}, 503)
                self.download_receipt = receipt
            if workspace_routes.dispatch_get(self, path, sys.modules[__name__]):
                return
            if path == '/api/home':
                with connect() as db:
                    db.execute('BEGIN')
                    versions = db.execute('SELECT resource,instance,version FROM response_versions ORDER BY resource').fetchall()
                    tag = '"home-' + '-'.join(f"{r['instance']}-{r['version']}" for r in versions) + '"'
                    if self.user:tag = tag[:-1] + '-' + self.user['id'] + '"'
                    if self.resource_validator() == tag:
                        return self.send_bytes(b'', 'application/json', 304, {'ETag': tag})
                    state_version = next((r['instance'], r['version']) for r in versions if r['resource'] == 'state')
                    allowed = project_access.project_ids(db) if self.user else None
                    summary = project_home.summary(db, state_version, load_state, allowed)
                return self.json_response(summary, extra={'ETag': tag})
            if path == '/api/projects/cover':
                project_id = parse_qs(urlsplit(self.path).query).get('projectId', [''])[0]
                return project_covers.serve(self, sys.modules[__name__], project_id)
            if path == '/api/state':
                with connect() as db:
                    db.execute('BEGIN')
                    tag = state_tag(db)
                    if self.resource_validator() == tag:
                        return self.send_bytes(b'', 'application/json', 304, {'ETag': tag})
                    payload = load_state(db)
                return self.json_response(dict(**payload, patchVersion=1, projectAppend=True, baseTag=tag), extra={'ETag': tag})
            if path == '/api/templates':
                return self.json_response(prompt_templates.load(ROOT))
            if path == '/api/export':
                project_id = parse_qs(urlsplit(self.path).query).get('project', [''])[0]
                project = next((p for p in load_state()['state']['projects'] if p['id'] == project_id), None)
                if not project:
                    return self.json_response(dict(error='项目不存在。'), 404)
                ep=workspace_state.working_episode(project,parse_qs(urlsplit(self.path).query).get('episode',[None])[0])
                with tempfile.TemporaryFile() as output:
                    build_export(project, ep, output=output)
                    return self.send_file(output, 'application/zip', extra={'Content-Disposition': 'attachment; filename="longlong-handoff.zip"'})
            if path.startswith('/media/'):
                file = unquote(path.removeprefix('/media/'))
                with connect() as db:
                    media = workspace_media.media_row(db, file, single=True)
                if not media:
                    return self.json_response(dict(error='素材不存在。'), 404)
                media = media_types.registered_media(media)
                full = DATA / 'media' / media['file']
                variants = parse_qs(urlsplit(self.path).query).get('preview')
                if variants in (['cover'], ['asset']):
                    preview = card_covers.preview(full, media, variants[0])
                    if preview is not None:
                        data, mime = preview
                        return self.send_bytes(data, mime, extra={'Cache-Control': 'private, no-store'})
                size = full.stat().st_size
                start, end, status = 0, size - 1, 200
                byte_range = self.headers.get('Range')
                if byte_range:
                    match = re.fullmatch(r'bytes=(\d*)-(\d*)', byte_range)
                    if not match or not any(match.groups()):
                        return self.send_bytes(b'', 'text/plain', 416, {'Content-Range': f'bytes */{size}'})
                    a, b = match.groups()
                    if a:
                        start, end = int(a), min(int(b) if b else size-1, size-1)
                    else:
                        start = max(0, size - int(b))
                    if start > end or start >= size:
                        return self.send_bytes(b'', 'text/plain', 416, {'Content-Range': f'bytes */{size}'})
                    status = 206
                self.send_response(status)
                self.send_header('Content-Type', media['mime'])
                self.send_header('X-Content-Type-Options', 'nosniff')
                if media['mime'] == 'image/svg+xml':
                    self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; sandbox")
                self.send_header('Content-Length', str(end - start + 1))
                self.send_header('Accept-Ranges', 'bytes')
                self.send_header('Cache-Control', 'private, no-store')
                if status == 206:
                    self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                self.end_headers()
                with full.open('rb') as f:
                    f.seek(start)
                    remaining = end-start+1
                    while remaining:
                        chunk = f.read(min(1024*1024, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                return
            if path.startswith(asset_releases.PREFIX):
                full=asset_releases.resolve(unquote(path),ROOT,release_updates.CONTROL.current)
                if full is None:return self.json_response(dict(error='该版本的页面资源不可用，请保存后刷新。'),404)
                body, headers = http_compression.asset_body(full, self.network_encoding(immutable_asset=True))
                headers['Cache-Control'] = 'public, max-age=31536000, immutable'
                return self.send_bytes(body, mimetypes.guess_type(full.name)[0] or 'application/octet-stream', extra=headers)
            full = (ROOT / 'app' / ('index.html' if path == '/' else unquote(path).lstrip('/'))).resolve()
            if not full.is_relative_to(ROOT / 'app') or not full.is_file():
                return self.json_response(dict(error='页面不存在。'), 404)
            raw = full.read_bytes()
            if full.name == 'index.html':
                meta = '<meta name="longlong-build" content="' + release_updates.CONTROL.current['buildId'] + '">'
                raw = raw.replace(b'</head>', meta.encode() + b'</head>')
                if (ROOT/'app'/'prompt-editor.bundle.js').is_file():
                    raw = raw.replace(b'<!-- OPTIONAL_EDITOR -->', b'<script src="/prompt-editor.bundle.js" defer></script>')
                raw = asset_releases.index(raw,ROOT,release_updates.CONTROL.current)
            return self.send_bytes(raw, mimetypes.guess_type(full.name)[0] or 'application/octet-stream')
        except auth.AuthError as e:
            self.json_response(dict(error=str(e)), e.status)
        except sqlite3.DatabaseError:
            self.json_response(dict(error='本机数据库操作失败，本次更改未提交，请稍后重试。'), 500)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except DraftAccessError as e:
            download_receipts.finish(self.download_receipt, 'failed', str(e))
            self.json_response(dict(error=str(e)), 400)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as e:
            self.json_response(dict(error=str(e)), 400)
        finally:
            # A closed socket can prevent even the error headers from being written.
            # finish() only transitions pending requests and preserves a prior 'started'.
            download_receipts.finish(self.download_receipt, 'failed')
            project_access.end()

    def mutation_allowed(self):
        origin = self.headers.get('Origin')
        if (origin and not AUTH.origin_allowed(origin, self.headers.get('Host'))) or self.headers.get('Sec-Fetch-Site') == 'cross-site':
            self.json_response(dict(error='不接受跨站修改。'), 403)
            return False
        return True

    def body_length(self, limit):
        length = int(self.headers.get('Content-Length', '0'))
        if length < 0 or length > limit:
            raise ValueError(f'请求超过允许的 {limit // (1024 * 1024)}MB。')
        return length

    def body_received(self):
        if getattr(http_write, 'request', None) is not None:
            with connect() as db:
                require_current_write(db)

    def read_body(self, limit):
        length = self.body_length(limit)
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError('上传未完成，请重新导入。')
        self.body_received()
        if urlsplit(self.path).path not in {'/api/media', '/api/import/file', '/api/plugins/inspect', '/api/plugins/install'}:
            project_access.bind(json.loads(body), references=urlsplit(self.path).path != '/api/state')
        return body

    def copy_body(self, stream, limit, digest=None, *, length=None):
        size = remaining = self.body_length(limit) if length is None else length
        while remaining:
            chunk = self.rfile.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise ValueError('上传未完成，请重新导入。')
            stream.write(chunk)
            if digest is not None:
                digest.update(chunk)
            remaining -= len(chunk)
        self.body_received()
        return size

    def receive_upload(self, path, store):
        if path == '/api/restore':
            workspace_routes.dispatch_post(self, path, store)
            return
        if path == '/api/media/attach':
            import media_attachment
            return self.json_response(media_attachment.receive(self, store))
        query = parse_qs(urlsplit(self.path).query)
        name = Path(query.get('name', ['media'])[0]).name
        return self.json_response(workspace_media.receive_upload(self, store, name))

    @release_updates.tracked
    def do_POST(self):
        try:
            if not self.host_allowed() or not self.mutation_allowed():
                return
            path = urlsplit(self.path).path
            if AUTH.dispatch(self, path, 'POST'):
                return
            chunked = path.endswith('/chunks') and path.removesuffix('/chunks') in upload_chunks.TARGETS
            if chunked:
                path = path.removesuffix('/chunks')
            if not AUTH.authorize(self, path, 'POST'):
                return
            project_access.begin(self, sys.modules[__name__])
            http_write.request = (AUTH, self, path)
            if release_updates.dispatch(self, path, 'POST', sys.modules[__name__]):
                return
            if path in upload_chunks.TARGETS:
                store = sys.modules[__name__]
                if chunked:
                    with upload_chunks.receive(self, path, store) as complete:
                        if complete:
                            if path == '/api/restore':
                                import workspace_archive
                                self.json_response(workspace_archive.restore(store, self.rfile))
                            else:
                                self.receive_upload(path, store)
                    return
                return self.receive_upload(path, store)
            if workspace_routes.dispatch_post(self, path, sys.modules[__name__]):
                return
            if path == '/api/templates/read-result':
                data = json.loads(self.read_body(MAX_STATE_JSON))
                state = load_state()['state']
                project = project_access.find_project(state, data['projectId'])
                purpose = data.get('purpose', 'assets')
                text = data.get('text', '')
                if purpose not in prompt_templates.PURPOSES or not isinstance(text,str):raise ValueError('试读用途或正文无效。')
                if purpose.startswith('assets'):
                    import asset_output
                    episode = workspace_state.working_episode(project, data.get('episodeId'))
                    selected = purpose.split(':',1)[1] if ':' in purpose else None
                    return self.json_response(asset_output.review(text, asset_extraction.snapshot(episode), selected, project['assets']))
                if purpose in {'novel','split'}:
                    job=dict(operation=purpose,request={},snapshot={},result=dict(text=text))
                    return self.json_response(dict(parts=storyboard_result.generated_parts(job)))
                if not text.strip():raise ValueError('请粘贴已有结果。')
                return self.json_response(dict(text=text, status='text', note='正文已保留；正式采用时还会核对当前对象和目标模型要求。'))
            if path == '/api/state':
                request = json.loads(self.read_body(MAX_STATE_JSON))
                result, status = save_workspace_request(request)
                return self.json_response(result, status)
            if path == '/api/projects/video-ratio':
                return self.json_response(project_access.personal_video_ratio(sys.modules[__name__], json.loads(self.read_body(MAX_JSON))))
            return self.json_response(dict(error='接口不存在。'), 404)
        except auth.AuthError as e:
            self.json_response(dict(error=str(e), **({'code':e.code} if e.code else {})), e.status)
        except sqlite3.DatabaseError:
            self.json_response(dict(error='本机数据库操作失败，本次更改未提交，请稍后重试。'), 500)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as e:
            self.json_response(dict(error=str(e)), 400)
        finally:
            http_write.request = None
            project_access.end()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', default=8768, type=int)
    args = parser.parse_args()
    initialize(acquire_owner=True)
    import jobs
    jobs.start()
    print(f'龙龙AI · http://127.0.0.1:{args.port}', flush=True)
    class WorkbenchServer(ThreadingHTTPServer):
        # A first page load opens dozens of connections at once. With the default backlog of 5,
        # macOS resets the overflow and the page starts without some of its scripts.
        request_queue_size = socket.SOMAXCONN
    with WorkbenchServer(('127.0.0.1',args.port),Handler) as server:
        server.serve_forever()
