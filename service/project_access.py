"""Account-owned projects and explicit company sharing at the HTTP boundary.

Workers retain their complete store view. HTTP editors receive a projection and
their saves are merged into the complete workspace under the existing write lock.
Projects predating ownership remain shared; they are never silently reassigned.
"""
import json
from threading import local
from urllib.parse import parse_qs, urlsplit

from auth import AuthError
from media_references import job_media_references, media_references
from workspace_changes import differences


context = local()
UPLOAD_OWNERS = 'media-access'
SYSTEM_PROMPT_FIELDS = ('promptLibrary', 'promptAssignments', 'promptPreset', 'promptChoices', 'templates')


def video_ratio_category(project_id):
    return 'personal-video-ratio/' + project_id


def video_ratio_notation(value):
    """Preserve decimal aspect ratios such as 2.39:1 using ASCII digits."""
    from project_metadata import normalize_ratio
    normalize_ratio(value)
    compact = ''.join(value.split()).replace('：', ':')
    return ''.join(str(int(c)) if c.isdecimal() else c for c in compact)


def personal_video_ratio(store, data):
    """Initialize once from the project under the same lock as project edits."""
    actor = user()
    if not actor:
        raise AuthError('个人视频画幅需要登录账号。', 401, 'login_required')
    if not isinstance(data, dict):
        raise ValueError('请提交视频画幅设置。')
    project_id = data.get('projectId')
    if not isinstance(project_id, str) or not project_id:
        raise ValueError('请选择项目。')
    key = (video_ratio_category(project_id), actor['id'])
    with store.connect() as db:
        read_only = data.get('readOnly') is True
        if not read_only:
            store.begin_write(db)
        project = permissions(db)['projects'].get(project_id)
        if project is None:
            raise AuthError('项目不存在或未向你共享。', 403, 'project_access_denied')
        require_project(project)
        if read_only or 'ratio' not in data:
            saved = db.execute('SELECT data FROM configuration WHERE category=? AND id=?', key).fetchone()
            if saved:
                return {'ratio': video_ratio_notation(json.loads(saved[0])['ratio'])}
            if read_only:
                return {'ratio': None}
            try:
                ratio = video_ratio_notation(project.get('ratio'))
            except ValueError:
                ratio = '16:9'
        else:
            ratio = video_ratio_notation(data['ratio'])
        result = {'ratio': ratio}
        db.execute('INSERT OR REPLACE INTO configuration VALUES (?,?,?)', (*key, json.dumps(result)))
        return result


def user():
    return getattr(context, 'user', None)


def begin(handler, store):
    context.user = getattr(handler, 'user', None)
    context.store = store
    context.handler = handler
    handler.project_targets = set()
    handler.media_targets = set()
    handler.deleted_project = None
    if not user():return
    parsed = urlsplit(handler.path)
    data = {k:v[0] for k,v in parse_qs(parsed.query).items()}
    if parsed.path.startswith('/media/'):
        # The route checks the ID from the path together with its database row.
        data.pop('mediaId', None)
    parts = parsed.path.split('/')
    if len(parts) == 5 and parts[1:3] == ['api', 'jobs']:
        data['jobId'] = parts[3]
    if data:
        bind(data)


def end():
    context.__dict__.clear()


def visible(project, actor=None):
    actor = user() if actor is None else actor
    if not actor:return True
    access = project.get('access') or {}
    return (not access.get('ownerId') or access.get('ownerId') == actor['id']
            or access.get('visibility') == 'shared')


def manageable(project, actor=None):
    actor = user() if actor is None else actor
    if not actor:return True
    owner = (project.get('access') or {}).get('ownerId')
    return owner == actor['id'] or not owner and actor['role'] == 'admin'


def personal(project):
    if user():
        project['access'] = dict(ownerId=user()['id'], ownerName=user()['displayName'], visibility='private')
    else:
        project.pop('access', None)


def require_project(project, *, manage=False):
    if not visible(project):
        raise AuthError('项目不存在或未向你共享。', 403, 'project_access_denied')
    if manage and not manageable(project):
        raise AuthError('只有项目创建者可以管理共享、归档或删除项目。', 403, 'project_owner_required')
    return project


def find_project(state, project_id, *, manage=False):
    p = next((p for p in state['projects'] if p['id'] == project_id), None)
    if not p:
        raise ValueError('项目不存在。')
    return require_project(p, manage=manage)



def raw_state(db):
    return json.loads(db.execute('SELECT state FROM workspace WHERE id=1').fetchone()[0])


def permissions(db):
    """Reuse one permission projection per database version within this request."""
    version = tuple(tuple(r) for r in db.execute('SELECT resource,instance,version FROM response_versions ORDER BY resource'))
    cached = getattr(context, 'permissions', None)
    if cached is None or cached['version'] != version:
        state = raw_state(db)
        cached = dict(version=version, state=state, projects={p['id']:p for p in state['projects']})
        context.permissions = cached
    return cached


def project_ids(db):
    return {p['id'] for p in permissions(db)['state']['projects'] if visible(p)}


def view(state):
    if not user():return state
    result = dict(state, projects=[p for p in state['projects'] if visible(p)])
    if not any(p['id'] == result.get('activeProjectId') for p in result['projects']):
        result['activeProjectId'] = next((p['id'] for p in result['projects'] if not p.get('archived')),
                                       next((p['id'] for p in result['projects']), None))
    return result


def media_ids(db, state=None):
    """Visible references plus the actor's unattached uploads; never all media."""
    if not user():return {r[0] for r in db.execute('SELECT id FROM media')}
    cached = permissions(db)
    if 'media' in cached:return cached['media']
    identifiers = {r[0] for r in db.execute('SELECT id FROM media')}
    if not identifiers:
        cached['media'] = set()
        return cached['media']
    owned = {r[0] for r in db.execute(
        "SELECT id FROM configuration WHERE category=? AND json_extract(data,'$.ownerId')=?",
        (UPLOAD_OWNERS,user()['id']))} & identifiers
    visible_projects = set()
    references = set()
    for project in cached['state']['projects']:
        if visible(project):
            visible_projects.add(project['id'])
            references.update(media_references(project, identifiers))
        else:
            owned.difference_update(media_references(project, owned))
    for project_id, refs in job_media_references(db, identifiers).items():
        if project_id in visible_projects:
            references.update(refs)
        else:
            owned.difference_update(refs)
    for row in db.execute("SELECT data FROM configuration WHERE category IN ('connections','workflows','plugins','capabilities')"):
        references.update(media_references(json.loads(row[0]), identifiers))
    cached['media'] = references | owned
    return cached['media']


def record_upload(db, identifier):
    if user():
        db.execute('INSERT OR REPLACE INTO configuration VALUES (?,?,?)',
                   (UPLOAD_OWNERS, identifier, json.dumps(dict(ownerId=user()['id']))))
        context.permissions = None


def require_media(db, identifier, *, missing=False, single=False):
    """Call after checking the media row; only visible project/job refs may expose a missing file."""
    if not user():return
    cached = permissions(db)
    # Direct file reads need one ID. Exports and validation reuse the complete
    # permission projection across every media row in the request.
    if missing or (single and 'media' not in cached):
        projects = [p for p in cached['state']['projects'] if visible(p)]
        if any(media_references(p, {identifier}) for p in projects):
            return
        if missing:
            allowed = {p['id'] for p in projects}
            if allowed:
                sql = 'SELECT data FROM jobs'
                args = ()
                if identifier.isascii() and identifier.isalnum():
                    contains = 'strpos' if getattr(db, 'dialect', None) == 'postgres' else 'instr'
                    # An ID can also occur inside a percent-encoded /media/ URL or Unicode escape.
                    sql += f' WHERE {contains}(data,?)>0 OR {contains}(data,?)>0 OR {contains}(data,?)>0'
                    args = (identifier, '%', '\\u')
                for row in db.execute(sql,args):
                    job = json.loads(row[0])
                    if job.get('projectId') in allowed and media_references(job, {identifier}):
                        return
    if missing or identifier not in media_ids(db):
        raise AuthError('素材不存在或所在项目未向你共享。', 403, 'project_access_denied')


def bind(data, *, references=False):
    """Resolve explicit request targets before execution; writes recheck at lock time."""
    if not user() or not isinstance(data, dict):return
    handler, store = context.handler, context.store
    for key in ('projectId', 'project'):
        if isinstance(data.get(key), str) and data[key]:handler.project_targets.add(data[key])
    with store.connect() as db:
        if references:
            identifiers = {r[0] for r in db.execute('SELECT id FROM media')}
            handler.media_targets.update(media_references(data, identifiers))
        if data.get('jobId'):
            if not isinstance(data['jobId'], str):raise ValueError('任务编号需要文字。')
            row = db.execute("SELECT json_extract(data,'$.projectId') FROM jobs WHERE id=?", (data['jobId'],)).fetchone()
            if row and row[0]:
                handler.project_targets.add(row[0])
        if data.get('mediaId'):
            if not isinstance(data['mediaId'], str):raise ValueError('素材编号需要文字。')
            handler.media_targets.add(data['mediaId'])
        check_bound(db, handler)


def check_bound(db, handler):
    if not user():return
    if not getattr(handler, 'project_targets', ()) and not getattr(handler, 'media_targets', ()):return
    projects = permissions(db)['projects']
    manage = urlsplit(handler.path).path in {'/api/projects/delete', '/api/projects/share'}
    for identifier in getattr(handler, 'project_targets', ()):
        project = projects.get(identifier)
        # Deletion rechecks the session at commit, after its target has been removed.
        if project is None:
            if getattr(handler, 'deleted_project', None) == identifier:continue
            raise AuthError('项目不存在或未向你共享。', 403, 'project_access_denied')
        require_project(project, manage=manage)
    targets = getattr(handler, 'media_targets', ())
    if targets:
        allowed = media_ids(db)
        if any(identifier not in allowed for identifier in targets):
            raise AuthError('素材不存在或所在项目未向你共享。', 403, 'project_access_denied')


def response(payload):
    """Project full-state receipts, conflict responses and card lists consistently."""
    if not user() or not isinstance(payload, dict):return payload
    if not any(k in payload for k in ('state', 'media', 'jobs', 'projects')):return payload
    result = dict(payload)
    with context.store.connect() as db:
        state = permissions(db)['state']
        allowed = {p['id'] for p in state['projects'] if visible(p)}
        if isinstance(result.get('state'), dict):
            result['state'] = view(dict(result['state'], projects=[p for p in result['state']['projects'] if p['id'] in allowed]))
        if isinstance(result.get('projects'), list):
            result['projects'] = [p for p in result['projects'] if p['id'] in allowed]
        if isinstance(result.get('jobs'), list):result['jobs'] = [j for j in result['jobs'] if j.get('projectId') in allowed]
        if isinstance(result.get('media'), list):
            permitted = media_ids(db, state)
            result['media'] = [m for m in result['media'] if m['id'] in permitted]
    return result


def check_prompt_settings(base, submitted):
    """Compare the same workspace and project settings that prompt_templates reads."""
    actor = user()
    if not actor or actor['role'] == 'admin' or not isinstance(submitted, dict):
        return

    def check(before, after, *, workspace=False):
        original = {key: before[key] for key in SYSTEM_PROMPT_FIELDS if key in before}
        incoming = {key: after[key] for key in SYSTEM_PROMPT_FIELDS if key in after}
        if workspace and 'templates' in incoming:
            # The editor fills in this empty default when opening older workspaces.
            original.setdefault('templates', {})
        if differences(original, incoming):
            raise AuthError('系统提示词由管理员设置，请联系管理员。', 403, 'prompt_admin_required')

    check(base, submitted, workspace=True)
    projects = submitted.get('projects')
    if isinstance(projects, list):
        originals = {p['id']: p for p in base['projects']}
        for project in projects:
            if isinstance(project, dict) and isinstance(project.get('id'), str):
                check(originals.get(project['id'], {}), project)


def merge_save(db, previous, submitted):
    """The submitted array uses the actor's visible indices, never global indices."""
    if not user():return submitted
    originals = {p['id']:p for p in previous['projects']}
    incoming = {p['id']:p for p in submitted['projects']}
    if len(incoming) != len(submitted['projects']):raise ValueError('项目编号重复。')
    permitted_media = media_ids(db, previous)
    all_media = {r[0] for r in db.execute('SELECT id FROM media')}
    added = media_references(submitted, all_media) - media_references(view(previous), all_media)
    if added - permitted_media:
        raise AuthError('工作区包含无权使用的素材。', 403, 'project_access_denied')
    for project in submitted['projects']:
        old = originals.get(project['id'])
        if old is not None:
            require_project(old)
            if project.get('access') != old.get('access'):
                raise AuthError('请通过项目的共享设置更改可见范围。', 403, 'project_owner_required')
            if bool(project.get('archived')) != bool(old.get('archived')):require_project(old, manage=True)
        else:
            personal(project)
        # Check additions only: old missing files remain recoverable references.
        added = media_references(project, all_media) - media_references(old, all_media)
        if added - permitted_media:
            raise AuthError('项目包含无权使用的素材。', 403, 'project_access_denied')
    for old in previous['projects']:
        if visible(old) and old['id'] not in incoming:
            raise AuthError('请通过项目菜单删除项目。', 403, 'project_owner_required')
    result = dict(submitted)
    result['projects'] = [incoming.get(p['id'], p) for p in previous['projects']]
    result['projects'].extend(p for p in submitted['projects'] if p['id'] not in originals)
    return result
