"""Project sharing, deletion and cleanup of exclusively referenced media."""
import workspace_state
import json
import sqlite3
from pathlib import Path
from media_references import media_references

import job_status
import job_history
import jobs
from auth import AuthError
import project_access


def cleanup_media(store):
    """A durable outbox makes file cleanup retryable after a crash or I/O error."""
    pending = set()
    with store.MEDIA_LOCK, store.connect() as db:
        store.begin_write(db)
        for row in db.execute('SELECT file FROM media_deletions').fetchall():
            name = row['file']
            # Never interpret a stored filename as a path outside the media folder.
            if not name or name in {'.', '..'} or Path(name).name != name:
                pending.add(name)
                continue
            if db.execute('SELECT 1 FROM media WHERE file=?', (name,)).fetchone():
                db.execute('DELETE FROM media_deletions WHERE file=?', (name,))
                continue
            try:
                (store.DATA / 'media' / name).unlink(missing_ok=True)
            except OSError:
                pending.add(name)
                continue
            db.execute('DELETE FROM media_deletions WHERE file=?', (name,))
    return pending


def delete(store, data, *, media_metadata=False):
    with store.MEDIA_LOCK, jobs.LOCK, store.connect() as db:
        store.begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        if data.get('revision') != row['revision']:
            return dict(error='工作区已更新，请刷新后再确认删除。', code='revision_conflict'), 409
        state = workspace_state.normalize(json.loads(row['state']))
        project = next((p for p in state['projects'] if p['id'] == data.get('projectId')), None)
        if project is None:
            return dict(error='项目不存在或已删除。'), 404
        project_access.require_project(project, manage=True)
        if data.get('confirmName') != project['name']:
            raise ValueError('请输入完整项目名称以确认永久删除。')
        records = [dict(r) for r in db.execute('SELECT * FROM media')]
        identifiers = {r['id'] for r in records}
        owned_media = media_references(project, identifiers)
        owned_ids, remaining_jobs, shared = [], [], set()
        for job_row in db.execute('SELECT data FROM jobs'):
            job = json.loads(job_row[0])
            if job.get('projectId') == project['id']:
                if job.get('status') in job_status.EXECUTING or jobs.execution_busy(job['id']):
                    return dict(error='项目仍有任务正在执行，请等待结束或停止等待后再删除。',
                                code='project_busy'), 409
                owned_ids.append(job['id'])
                owned_media.update(media_references(job, identifiers))
            else:
                shared.update(media_references(job, identifiers))
                remaining_jobs.append(job_history.media_summary(job) if media_metadata else job)
        state['projects'] = [p for p in state['projects'] if p['id'] != project['id']]
        if project_access.user():project_access.context.handler.deleted_project = project['id']
        if state.get('activeProjectId') == project['id'] or not any(
                p['id'] == state.get('activeProjectId') for p in state['projects']):
            next_project = next((p for p in state['projects'] if not p.get('archived')),
                                next(iter(state['projects']), None))
            state['activeProjectId'] = next_project['id'] if next_project else None
        configuration = [json.loads(r['data']) for r in db.execute('SELECT data FROM configuration')]
        shared.update(media_references([state, configuration], identifiers))
        removed = owned_media - shared
        remaining_media = [r for r in records if r['id'] not in removed]
        retained_files = {r['file'] for r in remaining_media}
        files = {r['file'] for r in records if r['id'] in removed} - retained_files
        store.validate_state(state)
        db.execute('DELETE FROM configuration WHERE category=?', (project_access.video_ratio_category(project['id']),))
        db.execute('UPDATE workspace SET revision=revision+1,state=? WHERE id=1',
                   (json.dumps(state, ensure_ascii=False),))
        for identifier in owned_ids:
            db.execute('DELETE FROM jobs WHERE id=?', (identifier,))
            # The scheduler may not yet have reaped an already completed future.
            jobs.reap_finished(identifier)
        for identifier in removed:
            db.execute('DELETE FROM configuration WHERE category=? AND id=?', (project_access.UPLOAD_OWNERS, identifier))
            db.execute('DELETE FROM media_info WHERE id=?', (identifier,))
            db.execute('DELETE FROM face_checks WHERE media_id=?', (identifier,))
            db.execute('DELETE FROM media WHERE id=?', (identifier,))
        db.executemany('INSERT OR IGNORE INTO media_deletions VALUES (?)', [(f,) for f in files])
        result = dict(revision=row['revision'] + 1, state=state,
                      media=[{k: v for k, v in r.items() if k != 'file'} for r in remaining_media],
                      jobs=remaining_jobs,
                      deleted=dict(projectId=project['id'], jobs=len(owned_ids), media=len(removed)))
    try:
        pending = cleanup_media(store) & files
    except (OSError, sqlite3.DatabaseError):
        pending = files
    if pending:
        result['cleanupWarning'] = f'项目数据已删除，{len(pending)} 个媒体文件暂未清理，将在服务重启或下次删除时重试。'
    return result, 200


def share(store, data):
    if not project_access.user():raise AuthError('请先登录后设置项目共享。', 403)
    if type(data.get('shared')) is not bool:raise ValueError('请选择共享或个人项目。')
    with store.connect() as db:
        store.begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        if data.get('revision') != row['revision']:
            return dict(error='项目已更新，请刷新后再修改共享设置。', code='revision_conflict', **store.load_state(db)), 409
        state = json.loads(row['state'])
        project = project_access.find_project(state, data.get('projectId'), manage=True)
        access = dict(project.get('access') or {})
        # An administrator can take a legacy shared project into their own workspace.
        if not access.get('ownerId'):
            project_access.personal(project)
            access = project['access']
        access['visibility'] = 'shared' if data['shared'] else 'private'
        project['access'] = access
        db.execute('UPDATE workspace SET revision=revision+1,state=? WHERE id=1', (json.dumps(state, ensure_ascii=False),))
        return store.load_state(db), 200
