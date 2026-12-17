"""Persistent jobs with frozen requests, explicit resume and independent downloads."""
import generation_plan
import writing_requests
import configuration_catalog
import text_provider
import postgres_streams
import reference_evidence
import workspace_media
import workspace_runtime
from timestamps import utc_timestamp
import project_access
import storyboard_result
import model_result
import job_errors
import workspace_state
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, ExitStack
from copy import deepcopy
from datetime import datetime
from workspace_transactions import begin_write, transaction
import hashlib
import job_status
import job_history
import json
import re
import threading
import time
from uuid import uuid4

import providers as P
import contracts as C
import storyboard as SB
import budget as B
import faces
import asset_adoption
import asset_catalog as A
import asset_scope as AS
import generation_contracts as GC
import text_contracts as TC
import work_queue
from process_lock import WorkspaceLock

EXECUTOR=None
THREAD=None
ACTIVE={}
LOCK=WorkspaceLock(lambda:workspace_runtime.store.DATA / '.jobs.lock')
STOP=threading.Event()
DRAIN=threading.Event()
RETIRED_PROMPT_LOCALIZE='提示词语言同步已停用，仅保留历史记录。'



def project_filter(db, identifiers):
    identifiers = tuple(identifiers)
    if not identifiers:
        return '0=1', ()
    if len(identifiers) <= 400:
        values = ','.join('?' for _ in identifiers)
        return "json_extract(data,'$.projectId') IN (" + values + ')', identifiers
    if getattr(db, 'dialect', None) == 'postgres':
        values = 'SELECT json_array_elements_text(CAST(? AS json))'
    else:
        values = 'SELECT value FROM json_each(?)'
    return "json_extract(data,'$.projectId') IN (" + values + ')', (json.dumps(identifiers),)


def list_jobs(project_id=None, *, status=None, operation=None, chat_turn=None, visible_only=False):
    with workspace_runtime.store.connect() as db:
        if visible_only and project_access.user():
            db.execute('BEGIN')
        filters = []
        args = []
        if project_id:
            filters.append("json_extract(data,'$.projectId')=?")
            args.append(project_id)
        if operation is not None:
            filters.append("json_extract(data,'$.operation')=?")
            args.append(operation)
        if chat_turn is not None:
            filters.append("json_extract(data,'$.chatTurnId')=?")
            args.append(chat_turn)
        if status is not None:
            statuses=(status,) if isinstance(status,str) else tuple(status)
            if not statuses:return []
            filters.append("json_extract(data,'$.status') IN ("+','.join('?' for _ in statuses)+')')
            args.extend(statuses)
        if visible_only and project_access.user():
            allowed=sorted(project_access.project_ids(db))
            if not allowed or (project_id and project_id not in allowed):return []
            if not project_id:
                clause, values = project_filter(db, allowed)
                filters.append(clause)
                args.extend(values)
        where=' WHERE '+' AND '.join(filters) if filters else ''
        query = 'SELECT data FROM jobs'+where+' ORDER BY rowid DESC'
        # Only a submitting text job has pending fragments. Keep other status
        # scans, especially the idle scheduler, on the physical status index.
        if status is not None and 'submitting' not in statuses and getattr(db,'dialect',None) == 'postgres':
            rows = db.execute(query, args, physical_jobs=True)
        else:
            rows = db.execute(query, args)
        return [json.loads(r['data']) for r in rows]


def poll_response(previous=None, *, delta=False, project_id=None, raw_history=False, compact=False, cache=None, scope=None, encoding='gzip', media_metadata=False):
    """Read one consistent revision; opt-in polling preserves complete job records."""
    with workspace_runtime.store.connect() as db:
        db.execute('BEGIN')
        row = db.execute("SELECT instance,version FROM response_versions WHERE resource='jobs'").fetchone()
        prefix = '"jobs-v2-' + row['instance'] + '-'
        if media_metadata:prefix+='media-meta-'
        actor = project_access.user()
        allowed = None
        if actor:
            state_version = tuple(db.execute("SELECT instance,version FROM response_versions WHERE resource='state'").fetchone())
            principal = (actor['id'], actor.get('role'))
            if media_metadata:
                def read_scope():
                    visible = frozenset(project_access.project_ids(db))
                    signature = hashlib.sha256(json.dumps(sorted(visible)).encode()).hexdigest()
                    return visible, signature
                key = (principal, state_version)
                allowed, signature = cache.visible_scope(key, read_scope) if cache is not None else read_scope()
                scope = (principal, state_version[0], signature, project_id)
            else:
                scope = (principal, state_version, project_id)
        if actor or project_id:
            prefix += hashlib.sha256(repr((scope,project_id)).encode()).hexdigest()[:24] + '-'
        tag = prefix + str(row['version']) + '"'
        if previous == tag:
            return tag, None
        # A different database/session baseline gets a full snapshot. Filtered
        # legacy consumers also retain the original complete-list contract.
        before = None
        if delta and not project_id and isinstance(previous, str) and previous.startswith(prefix) and previous.endswith('"'):
            try:
                value = int(previous[len(prefix):-1])
                if 0 <= value < row['version']: before = value
            except ValueError: pass
        if before is not None and actor:
            # A deletion has no project ID. An invisible job could have moved
            # from a visible project. Both require replacing the client's list.
            if allowed is None:allowed = project_access.project_ids(db)
            ownership=db.execute("SELECT c.deleted,json_extract(j.data,'$.projectId') "
                                 "FROM job_changes c LEFT JOIN jobs j ON j.id=c.id WHERE c.version>?",(before,))
            if any(deleted or project not in allowed for deleted,project in ownership):before=None
        if before is None:
            def stored_rows():
                # The validator and the history cache already include this account and state revision.
                # Only a fresh snapshot needs the project permissions from this transaction.
                where, parameters = '', ()
                if actor:
                    clause, parameters = project_filter(db, allowed if allowed is not None else project_access.project_ids(db))
                    where = ' WHERE ' + clause
                if project_id:
                    where += (" AND " if where else " WHERE ") + "json_extract(data,'$.projectId')=?"
                    parameters += (project_id,)
                rows = db.execute('SELECT data FROM jobs' + where + ' ORDER BY rowid DESC', parameters)
                return (job_history.public_row(db,row[0],media_metadata=media_metadata) for row in rows)
            if raw_history and not project_id:
                def read():
                    def serialize(rows, compact):
                        if cache is not None and encoding:
                            return job_history.network_snapshot(rows, compact, encoding=encoding)
                        return job_history.full_history(rows, compact)
                    if compact:
                        try:
                            return serialize(stored_rows(), compact=True)
                        except (ValueError, OverflowError, RecursionError):
                            # Imported numbers and nesting may exceed Python's JSON limits.
                            pass
                    return serialize(stored_rows(), compact=False)
                if cache is not None and encoding:
                    version = (row['instance'], row['version'])
                    return tag, cache.get((version, scope, compact, encoding, media_metadata), read)
                return tag, read()
            records = [json.loads(raw) for raw in stored_rows()]
            return tag, dict(jobs=[r for r in records if not project_id or r['projectId'] == project_id])
        changes = db.execute('SELECT c.id,c.deleted,j.data FROM job_changes c LEFT JOIN jobs j ON j.id=c.id WHERE c.version>? ORDER BY j.rowid DESC', (before,)).fetchall()
        return tag, dict(delta=True, jobs=[json.loads(job_history.public_row(db,r['data'],media_metadata=media_metadata)) for r in changes if not r['deleted'] and r['data']],
                         removedJobIds=[r['id'] for r in changes if r['deleted']])


def stored_job(db, identifier):
    row=db.execute('SELECT data FROM jobs WHERE id=?',(identifier,)).fetchone()
    if not row:raise ValueError('任务不存在。')
    job=json.loads(row['data'])
    if project_access.user() and job.get('projectId') not in project_access.project_ids(db):
        from auth import AuthError
        raise AuthError('任务不存在或所在项目未向你共享。', 403, 'project_access_denied')
    return job


def get_job(identifier):
    with workspace_runtime.store.connect() as db:return stored_job(db,identifier)


def write_job(db, job):
    db.execute('INSERT OR REPLACE INTO jobs VALUES (?,?)',(job['id'],json.dumps(job,ensure_ascii=False)))


def put_job(job):
    with workspace_runtime.store.connect() as db:write_job(db,job)


class TextProgressWriter:
    """Keep each checkpoint readable by existing workers, direct SQL and v1 backups."""

    def __init__(self, identifier):
        self.identifier = identifier
        self.version = None
        self.prefix_chars = 0
        self.prefix_bytes = 0
        self.page_size = None
        self.connection = None
        self.url = None
        self.stack = ExitStack()
        self.partial = ''
        self.escaped_chars = 0
        self.escaped_bytes = 0

    def close(self):
        self.stack.close()
        self.connection = None
        self.version = None

    @contextmanager
    def checkpoint(self):
        import database
        with LOCK:
            url = database.configured()
            if url != self.url:
                self.close()
                self.url = url
            if not url:
                with workspace_runtime.store.connect() as db:
                    yield db
                return
            if self.connection is None:
                self.connection = self.stack.enter_context(database.open_connection(workspace_runtime.store.DATA))
            with transaction(self.connection) as db:
                yield db

    def __call__(self, partial, progress):
        try:
            self.save(partial, progress)
        except Exception as error:
            if not self.url:
                raise
            import psycopg
            connection_errors = (psycopg.OperationalError, psycopg.InterfaceError)
            if not isinstance(error, connection_errors) and not isinstance(error.__cause__, connection_errors):
                raise
            # A network error can mean either a lost session or a lost COMMIT reply.
            # Retry only this cumulative checkpoint and revalidate the live job and lease.
            self.close()
            self.save(partial, progress, retry=True)

    def save(self, partial, progress, *, retry=False):
        with self.checkpoint() as db:
            begin_write(db)
            if STOP.is_set():
                raise job_errors.Stopped()
            sqlite = getattr(db, 'dialect', None) != 'postgres'
            fields = 'r.instance,c.version'
            schema = ''
            if not sqlite:
                from psycopg.sql import Identifier
                layout = db.job_layout()
                schema = Identifier(layout.schema).as_string(db.raw) + '.'
                fields += ',2' if layout.journal else ',1'
            revision_sql = f"""SELECT {fields} FROM {schema}response_versions r
                               LEFT JOIN {schema}job_changes c ON c.id=? WHERE r.resource='jobs'"""
            version = tuple(db.execute(revision_sql, (self.identifier,)).fetchone())
            job = None
            if version != self.version or project_access.user():
                job = stored_job(db, self.identifier)
                if job['status'] != 'submitting' or (job.get('textProgress') or {}).get('attempt') != progress['attempt']:
                    raise job_errors.Stopped()
                if retry and job.get('partial') == partial and job.get('textProgress') == progress:
                    return
            journal = not sqlite and version[2] == 2
            if journal:
                keep = job is None and partial.startswith(self.partial)
                chunk = partial[len(self.partial):] if keep else partial
                fragment = json.dumps(chunk, ensure_ascii=False)[1:-1]
                postgres_streams.checkpoint(db, self.identifier, fragment, progress, utc_timestamp(), append=keep)
            else:
                boundary = self.save_row(db, job, partial, progress, sqlite)
            next_version = tuple(db.execute(revision_sql, (self.identifier,)).fetchone())
        # Advance the local append boundary only after the database confirms COMMIT.
        self.version, self.partial = next_version, partial
        if not journal:
            self.prefix_chars, self.prefix_bytes, self.escaped_chars, self.escaped_bytes = boundary

    def save_row(self, db, job, partial, progress, sqlite):
        prefix = None
        if job is not None:
            for field in ('partial','textProgress','updatedAt'):
                job.pop(field, None)
            prefix = json.dumps(job, ensure_ascii=False)[:-1] + ', "partial": "'
            chars = len(prefix)
            size = len(prefix.encode('utf-8')) if sqlite else 0
        else:
            chars, size = self.prefix_chars, self.prefix_bytes
        # JSON string escaping is composable at Unicode character boundaries.
        # On an ordinary append, transmit only newly received characters.
        keep = prefix is None and partial.startswith(self.partial)
        chunk = partial[len(self.partial):] if keep else partial
        escaped = json.dumps(chunk, ensure_ascii=False)[1:-1]
        old_chars = self.escaped_chars if keep else 0
        old_bytes = self.escaped_bytes if keep else 0
        tail = escaped + '", ' + json.dumps(dict(textProgress=progress,updatedAt=utc_timestamp()),ensure_ascii=False)[1:]
        if sqlite:
            # SQLite compares unchanged overflow pages when updating a same-sized row.
            # JSON whitespace reserves at most one page until the next regular job save.
            if self.page_size is None:
                self.page_size = db.execute('PRAGMA page_size').fetchone()[0]
            if size >= 2 * self.page_size:
                tail += ' ' * (-(size + old_bytes + len(tail.encode('utf-8'))) % self.page_size)
        if prefix is not None:
            expression, parameters = '?', (prefix + tail,)
        else:
            expression, parameters = 'substr(data,1,?) || ?', (chars + old_chars,tail)
        parameters += (self.identifier,)
        # SQLite traditionally moves an updated job to the front of history. Keep
        # that order when another job is newer. PostgreSQL upserts keep their rowid.
        if sqlite and db.execute('SELECT id FROM jobs ORDER BY rowid DESC LIMIT 1').fetchone()[0] != self.identifier:
            db.execute('INSERT OR REPLACE INTO jobs SELECT id,' + expression + ' FROM jobs WHERE id=?',parameters)
        else:
            db.execute('UPDATE jobs SET data=' + expression + ' WHERE id=?',parameters)
        return chars, size, old_chars + len(escaped), old_bytes + len(escaped.encode('utf-8')) if sqlite else 0


def update(identifier,**changes):
    with LOCK, workspace_runtime.store.connect() as db:
        begin_write(db)
        job=stored_job(db,identifier)
        if job['status'] in {'paused','cancelled'} and changes.get('status') not in {'paused','cancelled'}:
            changes.pop('status',None)
        if changes.get('error'):
            if 'errorCategory' not in changes:
                changes.update(job_errors.error_details(ValueError(changes['error']), 'runtime'))
            changes['errorAt']=utc_timestamp()
        if (changes.get('status') and changes['status']!=job['status']) or changes.get('errorCategory'):
            job['events'].append(dict(at=utc_timestamp(),status=changes.get('status',job['status']),
                **{k:changes[k] for k in ('errorCategory','errorSummary','errorStage','errorNextStep','providerError') if k in changes}))
        job.update(changes);job['updatedAt']=utc_timestamp();write_job(db,job)
        return job


def failure_ledger(project_id=None, limit=100):
    try: limit=int(limit)
    except (TypeError,ValueError):raise ValueError('limit需要1至1000的整数。') from None
    if not 1<=limit<=1000:raise ValueError('limit需要1至1000的整数。')
    entries=[]
    for job in list_jobs(project_id, visible_only=True):
        job=job_history.public_job(job)
        events=[e for e in job.get('events',[]) if e.get('errorCategory')]
        # Read-only compatibility for older persisted jobs; no migration rewrites.
        if not events and job.get('error'):
            category='network' if job['status']=='unknown' else 'provider' if job['status']=='remote_failed' else 'cancelled' if job['status']=='cancelled' else None
            events=[dict(at=job.get('updatedAt'),status=job['status'],**job_errors.error_details(ValueError(job['error']),'legacy',category))]
        for event in events:
            entries.append(dict(jobId=job['id'],projectId=job['projectId'],providerId=job.get('providerId'),
                operation=job.get('operation'),kind=job['kind'],remoteId=job.get('remoteId'),**event))
    entries.sort(key=lambda e:e.get('at') or '',reverse=True)
    return dict(entries=entries[:limit],limit=limit,total=len(entries))


def plan_jobs(data):
    if not isinstance(data,dict):raise ValueError('生成任务需要JSON对象。')
    state=workspace_runtime.store.load_state()['state']
    if 'assetRequests' in data:
        import asset_voices as AV
        entries=data['assetRequests']
        if not isinstance(entries,list) or not entries or any(not isinstance(e,dict) for e in entries):raise ValueError('批量资产任务需要非空列表。')
        if any(data.get(k) for k in ('episodeIds','shotIds','assetId','canvasNodeId')):raise ValueError('批量资产任务不能混用镜头、画布或分集目标。')
        p=project_access.find_project(state,data.get('projectId'));seen=set();result=[]
        retry_ids=data.get('retryUnknownJobIds',[])
        if not isinstance(retry_ids,list) or any(not isinstance(x,str) for x in retry_ids):raise ValueError('重试任务编号需要数组。')
        import voice_identity as VI
        by_id = {a['id']: a for a in p['assets']}
        pending={(VI.owner(p, by_id[j['assetId']])['id'] if j['kind']=='audio' and j.get('assetId') in by_id else j.get('assetId'),j['kind'],j.get('assetLookId') if j['kind']=='image' else None) for j in (list_jobs(p['id']) if data.get('missingOnly') else []) if AS.pending(j,retry_ids)}
        eid=data.get('episodeId') or p.get('activeEpisodeId')
        for entry in entries:
            aid=entry.get('assetId');kind=entry.get('kind')
            if kind == 'audio' and isinstance(aid,str) and aid in by_id: aid = VI.owner(p, by_id[aid])['id']
            key=(aid,kind)
            if data.get('missingOnly') and key in seen: continue
            if not isinstance(aid,str) or not isinstance(kind,str) or kind not in {'image','audio'} or key in seen:raise ValueError('资产目标或生成类型无效，或重复出现。')
            seen.add(key)
            a=by_id.get(aid)
            if not a:raise ValueError('目标资产不存在。')
            if kind=='image' and a.get('kind')=='voice':raise ValueError('声音资产不生成参考图。')
            if kind=='audio' and a.get('kind') not in {'character','voice'}:raise ValueError('只有人物和独立声音资产可以生成音色。')
            view=AS.effective(a,eid) if kind=='image' else a
            pending_key=(aid,kind,view.get('assetLookId') if kind=='image' else None)
            if data.get('missingOnly') and ((AV.media_id(p,a) if kind=='audio' else view.get('mediaId')) or pending_key in pending):continue
            body={k:deepcopy(entry[k]) for k in ('providerId','workflowId','prompt','parameters') if k in entry}
            body.update(projectId=p['id'],episodeId=data.get('episodeId') or p['activeEpisodeId'],assetId=aid,kind=kind,operation='generate',shotIds=[],autoAdopt=True)
            if data.get('submitDirectly') is True:
                body['submitDirectly']=True
            result.extend(generation_plan.build_jobs(body,state))
        if not result:raise ValueError('本次缺少的素材已有任务或待采用结果，可在任务中心查看进度；已具备素材的项目会跳过。')
        return result
    if 'episodeIds' not in data:return generation_plan.build_jobs(data,state)
    ids=data['episodeIds']
    if not isinstance(ids,list) or not ids or any(not isinstance(x,str) or not x for x in ids) or len(ids)!=len(set(ids)):raise ValueError('episodeIds需要非空、不重复的分集编号数组。')
    if data.get('episodeId') or data.get('assetId') or data.get('canvasNodeId') or data.get('shotIds') or data.get('operation')=='memory':raise ValueError('批量分集任务不能混用单集、镜头、资产、画布或故事记忆目标。')
    # One state snapshot and one insertion transaction for the entire batch.
    result=[]
    for eid in ids:result.extend(generation_plan.build_jobs(dict(data,episodeId=eid),state))
    return result


def planned_with_split_limit(data,limit):
    token=generation_plan.SPLIT_LIMIT.set(limit)
    try:return plan_jobs(data)
    finally:generation_plan.SPLIT_LIMIT.reset(token)


def create_jobs(data,actor=None):
    # The Dreamina catalog can be slow, so it is read once here, before the shared lock.
    limit=generation_plan.lookup_split_limit(data) if isinstance(data,dict) else generation_plan.NOT_LOOKED_UP
    # Keep the missing-only pending check and insertion together across handlers.
    with LOCK:
        planned=planned_with_split_limit(data,limit)
        reused=[];fresh=[]
        # The automatic extraction runs once per episode: any earlier whole-episode extraction, automatic or manual,
        # in any state, answers a late request from another tab. A scene-only supplement (parameters.kind) is not one.
        # Manual re-extraction omits autoExtract.
        if data.get('autoExtract') and data.get('operation')=='assets':
            targets={(c['projectId'],c['episodeId']) for c in planned}
            previous=next((j for j in list_jobs(data.get('projectId'),operation='assets') if not j.get('assetId')
                           and not ((j.get('request') or {}).get('parameters') or {}).get('kind')
                           and (j.get('projectId'),j.get('episodeId')) in targets),None)
            if previous:return [job_history.public_job(previous)]
        # Only reuse after the normal project, input and route checks.
        if data.get('chatTurnId'):
            if data.get('operation')!='canvas' or data['chatTurnId']!=data.get('canvasNodeId'):
                raise ValueError('会话轮次与任务目标不一致。')
            previous=next((j for j in list_jobs(data.get('projectId'),chat_turn=data['chatTurnId'])
                           if j.get('projectId')==data.get('projectId')),None)
            if previous:
                return [job_history.public_job(previous)]
            for job in planned:job['chatTurnId']=data['chatTurnId']
        relations={}
        for candidate in planned:
            follow=candidate['request'].get('relationFollowup')
            if not follow:
                fresh.append(candidate)
                continue
            project_id=candidate['projectId']
            if project_id not in relations:relations[project_id]=list_jobs(project_id,status=('queued','submitting','polling','done'),operation='asset_relations')
            frozen=candidate.get('snapshot',{}).get('assetRelations')
            match=next((old for old in relations[project_id] if old.get('operation')=='asset_relations' and not old.get('applied')
                and not old.get('discarded') and old['status'] in {'queued','submitting','polling','done'}
                and not old.get('autoAdoptError') and not old.get('applyError') and old.get('errorStage')!='apply'
                and old.get('applyStatus') not in {'error','needs_review'}
                and old.get('projectId')==candidate['projectId'] and old.get('episodeId')==candidate['episodeId'] and old.get('planId')==candidate.get('planId')
                and old.get('providerId')==candidate['providerId'] and old['request'].get('parameters')==candidate['request'].get('parameters')
                and old['request'].get('workflow')==candidate['request'].get('workflow')
                and old.get('snapshot',{}).get('assetRelations')==frozen),None)
            if match:
                follows=match.setdefault('relationFollowups',[match['request']['relationFollowup']] if match['request'].get('relationFollowup') else [])
                if follow not in follows:follows.append(follow)
                put_job(match);reused.append(match)
            else:fresh.append(candidate)
        planned=fresh
        if actor:
            for job in planned:
                job['createdBy']={key:actor[key] for key in ('id','username','displayName')}
        return [job_history.public_job(job) for job in [*reused,*B.register_jobs(workspace_runtime.store,planned)]]


def preview_jobs(data):
    limit=generation_plan.lookup_split_limit(data) if isinstance(data,dict) else generation_plan.NOT_LOOKED_UP
    return B.preview_jobs(workspace_runtime.store,planned_with_split_limit(data,limit))


def prompt_source_preview(identifier):
    """A read-only check, so a saved source revision can unlock its candidate."""
    job=get_job(identifier)
    if job.get('operation')!='prompt' or not job.get('request',{}).get('promptFidelity'):
        raise ValueError('这不是分镜保真候选。')
    import storyboard_prose as SP
    p=project_access.find_project(workspace_runtime.store.load_state()['state'],job['projectId'])
    try:ep=workspace_state.job_episode(p,job)
    except ValueError:return dict(matches=False,requiresSourceAdoption=True)
    target=next((s for s in ep['shots'] if s['id']==job.get('targetId')),None)
    matches=generation_plan.prompt_source_matches(target,SB.prompt_source_shot(job))
    return dict(matches=matches,requiresSourceAdoption=not matches)


def job_status_for_check(identifier):
    with workspace_runtime.store.connect() as db:
        work_queue.fence(db)
        if project_access.user():return stored_job(db,identifier)['status']
        row=db.execute("SELECT json_extract(data,'$.status') FROM jobs WHERE id=?",(identifier,)).fetchone()
        if row is None:raise ValueError('任务不存在。')
        return row[0]


def check(identifier):
    if STOP.is_set():
        work_queue.check()
        raise job_errors.Stopped()
    if job_status_for_check(identifier) in {'paused','cancelled','needs_confirm'}:raise job_errors.Stopped()


@work_queue.execution
def run(identifier):
    job=get_job(identifier)
    if job.get('operation')=='prompt_localize':
        return
    c=job['request']['provider'];stage='submit'
    dreamina=__import__('dreamina_cli') if c['type']=='dreamina-cli' else None
    change=lambda **kw:update(identifier,**kw)
    check_job=lambda:check(identifier)
    try:
        with LOCK:
            if not job.get('remoteId') and not job.get('result'):
                if workspace_state.job_scoped(job):
                    try:workspace_state.owner(project_access.find_project(workspace_runtime.store.load_state()['state'],job['projectId']),job.get('episodeId'))
                    except ValueError:
                        change(status='cancelled',error='原分集已删除，任务未发送。');return
            check_job()
        # A pause can arrive as an adapter returns. Persist its completed result
        # before checking cancellation, then resume adoption without another call.
        completed=job.get('result') or {}
        if (job['kind']=='text' or c['type']=='plugin') and (completed.get('text') or completed.get('media')):
            completed=faces.inspect_result(job,completed,check_job)
            change(status='done',result=completed,partial=completed.get('text',job.get('partial','')),
                   error=None if job.get('errorStage')=='recovery' else job.get('error'));return
        if not job.get('remoteId') and not job.get('result'):
            stage='preflight';GC.validate_submission_enabled(job);GC.validate_frozen_media(job);stage='submit'
        if dreamina and not job.get('dreaminaPlan') and not job.get('remoteId'):
            stage='quote'
            change(status='submitting')
            plan=dreamina.quote(c,job,check_job)
            if B.direct_submission(job):
                stage='submit'
                job=change(status='queued',dreaminaPlan=plan,estimatedCost=plan['points'],costSource='dreamina:quote')
                check_job()
            else:
                change(status='needs_confirm',dreaminaPlan=plan,estimatedCost=plan['points'],
                       costSource='dreamina:quote',budgetGate='dreamina_credits')
                return
        if job['kind']!='text' and not job.get('remoteId') and not job.get('result'):
            if c['type']=='comfyui':
                import comfy_workflows as CW
                stage='route'
                c=CW.select_server(c,job['request']['parameters'].get('serverId'))
                check_job()
                stage='submit'
            if not B.before_submit(workspace_runtime.store,identifier):return
            check_job();job=get_job(identifier)
        if job['kind']=='text':
            change(status='submitting')
            if c['type']=='plugin':
                result=P.plugin(c,job,check_job)
            else:
                with closing(TextProgressWriter(identifier)) as writer:
                    result=text_provider.text(c,job,change,check_job,writer)
            if job['request'].get('promptFidelity'):
                import prompt_fidelity as PF
                raw=result.get('text','')
                candidate=PF.assemble(job['request']['promptFidelity'],raw)
                SB.validate_prompt_result(candidate['text'],SB.prompt_source_shot(job),job['request'].get('target'),
                    job['request']['compiled'],job['request']['promptMaxLength'],**SB.prompt_validation_options(job))
                result.update(text=candidate['text'],rawText=raw,fidelityComparison=candidate['comparison'],
                    fidelityProvenance=candidate['provenance'],validationStatus='valid',
                    validationScope='storyboard_compiler',modelValidationStatus='suggestion_only')
            if c['type']=='plugin' and TC.active(job):
                try:
                    if job['request']['outputContract'].get('semanticRevision',1)>=2:
                        result.setdefault('rawText',result.get('text',''))
                    result['text']=TC.validate(result.get('text',''),job,render=True);result['validationStatus']='valid'
                except ValueError as exc:result.update(validationStatus='invalid',validationError=str(exc))
            if job.get('operation')=='assets' and job['request'].get('assetFormatVersion'):
                reviewed=review_asset_output({**job,'result':result})
                parsing=reviewed['parsing'];result.setdefault('rawText',result.get('text',''))
                result['parsingStatus']=parsing['status']
                result['validationStatus']='invalid' if parsing['status']=='unrecognized' else 'partial' if parsing['status']=='partial' or reviewed['needsReview'] else 'valid'
                result['validationScope']='asset-output-and-source'
                if parsing['status']=='unrecognized':result['validationError']='结果尚未识别：'+'；'.join(parsing['warnings'])
            change(result=result,partial=result.get('text',''),usage=result.get('usage',{}))
            check_job();change(status='done');return
        if c['type']=='plugin':
            change(status='submitting');result=P.plugin(c,job,check_job)
            change(result=result,usage=result.get('usage',{}));check_job();change(status='checking')
            result=__import__('voice_audio').finish(job,result,check_job)
            result=faces.inspect_result(job,result,check_job)
            check_job();change(status='done',result=result);return
        if not job.get('remoteId') and not job.get('result'):
            if c['type']=='comfyui':
                # Persist only after the budget check, which uses SQLite rowid for queue order.
                stage='route'
                c['outputNodeIds']=deepcopy(job['request']['workflow'].get('outputNodeIds',[]))
                request=deepcopy(job['request']);request['provider']=c
                job=change(request=request);check_job()
            stage='submit'
            change(status='submitting')
            if dreamina:
                result=dreamina.submit(c,job,lambda remote:change(remoteId=remote),check_job)
            else:
                result=P.submit(c,job,check_job)
            change(remoteId=result.get('remoteId'),result=result)
            check_job();job=get_job(identifier)
        previous=job.get('result') or {}
        refresh=previous.get('refreshUrls') and not dreamina
        if job.get('remoteId') and not ((previous.get('urls') and not refresh) or
                                       dreamina and (job.get('result') or {}).get('dreaminaResource')):
            stage='poll';change(status='polling',remoteStatus=None,remoteStatusAt=None,pollRecovery=None)
            poll_deadline=time.monotonic()+float(c.get('pollTimeout',1800))
            poll_errors=0
            while True:
                check_job()
                if time.monotonic()>=poll_deadline:
                    raise TimeoutError('查询等待已达上限，任务编号已保存，可稍后继续查询。')
                try:
                    result=dreamina.poll(c,job) if dreamina else P.poll(c,job['remoteId'])
                except Exception as error:
                    check_job()
                    if refresh and isinstance(error,job_errors.ProviderHTTPError) and error.status==410:
                        raise job_errors.RemoteFailure('服务商已移除原任务结果，无法继续下载。') from error
                    if not dreamina or not dreamina.retryable_poll_error(error):raise
                    poll_errors+=1
                    delay=min(3*2**min(poll_errors-1,4),30,max(0,poll_deadline-time.monotonic()))
                    # Keep the original account/submit ID and last successful
                    # cloud receipt. A lookup outage never re-enters submission.
                    change(pollRecovery=dict(attempt=poll_errors,delaySeconds=delay))
                    retry_at=time.monotonic()+delay
                    while time.monotonic()<retry_at:
                        check_job()
                        if STOP.wait(min(1,max(0,retry_at-time.monotonic()))):raise job_errors.Stopped()
                    continue
                check_job()
                if poll_errors:
                    change(pollRecovery=None)
                    poll_errors=0
                if result['done']:
                    if refresh:result=P.refreshed_result(previous,result)
                    change(result=result,usage=result.get('usage',{}));break
                change(remoteStatus=result.get('remoteStatus') or 'unknown',remoteStatusAt=utc_timestamp())
                if STOP.wait(float(c.get('pollInterval',3))):raise job_errors.Stopped()
        check_job();stage='download';change(status='downloading',downloadProgress=None)
        download_job=get_job(identifier)
        if dreamina:
            result=dreamina.download(c,download_job,check_job)
            change(result=result)
        else:
            result=P.download(c,download_job,check_job,change)
        result=__import__('voice_audio').finish(get_job(identifier),result,check_job)
        change(result=result)
        change(downloadProgress=None,status='checking')
        result=__import__('video_settings').normalize_result(get_job(identifier),result,check_job,change)
        change(result=result,status='checking')
        result=faces.inspect_result(job,result,check_job)
        check_job();change(status='done',result=result,usage=result.get('usage',get_job(identifier).get('usage',{})))
    except job_errors.Stopped as e:
        if getattr(e,'submission_unknown',False):
            message='插件本机等待已停止，远端提交状态未知；请核对供应商，重新生成会创建新任务。'
            change(submissionUnknown=True,error=message,**job_errors.error_details(job_errors.Stopped(message),stage,'cancelled'))
    except job_errors.RemotePending as e:
        change(status='paused' if job['kind']=='text' else 'unknown',error=str(e),submissionUnknown=bool(getattr(e,'submission_unknown',False) or job['kind']!='text'),**job_errors.error_details(e,stage))
    except job_errors.RemoteFailure as e:
        change(status='remote_failed',error=str(e)[:1500],**job_errors.error_details(e,stage))
    except Exception as e:
        # Timeout during submission is deliberately ambiguous; never auto-resubmit.
        import socket
        import http.client
        from urllib.error import URLError
        network=isinstance(e,(TimeoutError,socket.timeout,URLError,http.client.RemoteDisconnected,ConnectionResetError,BrokenPipeError))
        text_continuation=network and job['kind']=='text' and c['type']!='plugin' and bool(get_job(identifier).get('partial'))
        ambiguous=stage=='submit' and network and not text_continuation
        state='paused' if text_continuation else 'unknown' if ambiguous else {'poll':'poll_failed','download':'download_failed'}.get(stage,'failed')
        changes=dict(status=state,error=str(e)[:1500],**job_errors.error_details(e,stage))
        if ambiguous:changes['submissionUnknown']=True
        change(**changes)
    finally:
        auto_adopt_ready(identifier)


def auto_adopt_ready(identifier):
    """Finish opted-in writing chains without depending on an open browser."""
    with LOCK:
        job=get_job(identifier)
        if STOP.is_set() or not job.get('serverAutoAdopt') or not job.get('autoAdopt') or job.get('operation') not in {'asset_relations','prompt'}:
            return
        request=job.get('request',{})
        if request.get('promptFidelity') and not request.get('autoApplyPrompt'):
            return
        if job['status']!='done' or job.get('applied') or job.get('discarded') or job.get('error') or job.get('applyError') or job.get('applyStatus')=='needs_review':
            return
        try:apply(identifier)
        except Exception as exc:
            # Keep the successful provider receipt. Adoption is a separate stage;
            # it must never turn into another paid generation or an endless loop.
            if not get_job(identifier).get('error'):
                update(identifier,error=str(exc),**job_errors.error_details(exc,'apply'))


# Partial index stores only IDs that might need a server-side adoption.
# auto_adopt_ready rechecks the live receipt under LOCK before changing it.
SERVER_RECOVERY = """
    json_extract(data,'$.status')='done'
    AND json_extract(data,'$.operation') IN ('asset_relations','prompt')
    AND json_extract(data,'$.serverAutoAdopt') IS NOT NULL
    AND json_extract(data,'$.autoAdopt') IS NOT NULL
    AND coalesce(CAST(json_extract(data,'$.applied') AS TEXT),'0') IN ('0','0.0','')
    AND coalesce(CAST(json_extract(data,'$.discarded') AS TEXT),'0') IN ('0','0.0','')
    AND json_extract(data,'$.applyStatus') IS DISTINCT FROM 'needs_review'
"""


def recover_auto_adoptions():
    with workspace_runtime.store.connect() as db:
        identifiers = [row[0] for row in db.execute(
            f'SELECT id FROM jobs INDEXED BY jobs_server_recovery WHERE {SERVER_RECOVERY} ORDER BY rowid DESC')]
    for identifier in identifiers:
        auto_adopt_ready(identifier)


def schedule_pending():
    """Called under LOCK; both connection and per-connection workflow caps apply."""
    import release_updates
    if DRAIN.is_set() or not work_queue.healthy() or release_updates.scheduling_paused():return
    pending=sorted((job for job in list_jobs(status='queued') if job.get('operation')!='prompt_localize'),
        key=lambda j:(not bool(j.get('remoteId') or j.get('result')),j.get('createdAt',''),j['id']))
    if not pending:return
    shared=work_queue.running_ids()
    running=[get_job(identifier) for identifier in (shared if shared is not None else ACTIVE)]
    connections={c['id']:c for c in configuration_catalog.config('connections')}
    workflows={w['id']:w for w in configuration_catalog.config('workflows')}
    def workflow(j):return (j['request'].get('workflow') or {}).get('id') or (j['request'].get('workflow') or {}).get('workflowId')
    for job in pending:
        if len(running)>=32:break  # Do not hide extra work in the executor's own queue.
        if job['id'] in ACTIVE or any(j['id']==job['id'] for j in running):continue
        peers=[j for j in running if j['providerId']==job['providerId']]
        # Concurrency is a live scheduling setting; generation inputs stay frozen.
        connection=connections.get(job['providerId'])
        cap=int(connection['concurrency']) if connection and 'concurrency' in connection else min(int(j['request']['provider'].get('concurrency',2)) for j in [job,*peers])
        if len(peers)>=cap:continue
        lane=[j for j in peers if workflow(j)==workflow(job)]
        current_workflow=workflows.get(workflow(job))
        caps=[current_workflow.get('concurrency')] if current_workflow is not None else [(j['request'].get('workflow') or {}).get('concurrency') for j in [job,*lane]]
        if any(c is not None for c in caps) and len(lane)>=min(c for c in caps if c is not None):continue
        if release_updates.CONTROL and not release_updates.CONTROL.reserve_task(job['id']):break
        if not work_queue.claim(job):
            if release_updates.CONTROL:release_updates.CONTROL.finish_task(job['id'])
            continue
        ACTIVE[job['id']]=EXECUTOR.submit(run,job['id']);running.append(job)


def execution_ledger(project_id=None):
    entries=[]
    for job in list_jobs(project_id, visible_only=True):
        job=job_history.public_job(job)
        events=job.get('events',[]);queued=execution=0.0
        for event,following in zip(events,events[1:]+[dict(at=utc_timestamp())]):
            try:elapsed=max(0,(datetime.fromisoformat(following['at'])-datetime.fromisoformat(event['at'])).total_seconds())
            except (KeyError,TypeError,ValueError):continue
            if event.get('status')=='queued':queued+=elapsed
            elif event.get('status') in job_status.EXECUTING:execution+=elapsed
        cost=job.get('cost');actual=cost.get('actual') if isinstance(cost,dict) else cost
        entries.append(dict(jobId=job['id'],parentJobId=job.get('parentJobId'),projectId=job['projectId'],
            providerId=job['providerId'],workflowId=(job['request'].get('workflow') or {}).get('id'),kind=job['kind'],
            status=job['status'],applyStatus=job.get('applyStatus'),discarded=bool(job.get('discarded')),
            queuedSeconds=round(queued,3),executionSeconds=round(execution,3),
            failures=[e for e in events if e.get('errorCategory')],estimatedCost=job.get('estimatedCost'),
            budgetChargedCost=job.get('budgetChargedCost'),actualCost=actual,costSource=job.get('costSource','unknown')))
    return dict(entries=entries,total=len(entries),costNote='预算记账和报价不等于供应商实扣；actualCost=null表示未知。')


def reference_review(identifier):
    """Read-only: no apply, save, media probing, or validation receipt is written."""
    job=get_job(identifier)
    workspace=workspace_runtime.store.load_state();p=project_access.find_project(workspace['state'],job['projectId'])
    ep=workspace_state.job_episode(p,job);target=next((s for s in ep['shots'] if s['id']==job.get('targetId')),None)
    return dict(GC.reference_review(job,p,target),revision=workspace['revision'],reviewToken=GC.asset_review_token(job,p))


def recover_job(job, *, lost_owner=False):
    if job.get('operation')=='prompt_localize':return
    if lost_owner and job['status'] in {'paused','cancelled'} and not(job.get('partial') or job.get('remoteId') or job.get('result')):
        # A pause/cancel can hide an already submitted call while its owner is
        # still waiting for the first byte. Losing that owner is ambiguous too.
        update(job['id'],submissionUnknown=True,error='原执行进程失去连接，请先核实供应商提交结果。')
        return
    if job['status']=='submitting':
        if job['request']['provider']['type']=='dreamina-cli':
            job['status']='queued'
            put_job(job)
            return
        plugin=job['request']['provider']['type']=='plugin'
        completed=bool((job.get('result') or {}).get('media') or (job.get('result') or {}).get('text'))
        received_text=job['kind']=='text' and bool(job.get('partial'))
        job['status']='queued' if completed else 'unknown' if plugin else 'paused' if received_text else 'queued' if job.get('remoteId') else 'unknown'
        if not completed and not received_text and not job.get('remoteId'):job['submissionUnknown']=True
        job['error']='服务重启，已保存输入和现有结果。';put_job(job)
        update(job['id'],error=job['error'],**job_errors.error_details(RuntimeError(job['error']),'recovery','network'))
    elif job['status'] in {'polling','downloading','checking'}:
        job['status']='queued';put_job(job)
    elif job['status']=='queued':
        # An expired claim can have crossed the external submission boundary.
        if job.get('remoteId') or job.get('result'):return
        update(job['id'],status='unknown',submissionUnknown=True,error='原执行进程失去连接，请先核实供应商提交结果。')


def execution_busy(identifier):
    future = ACTIVE.get(identifier)
    return work_queue.protected(identifier) or (future is not None and not future.done())


def reap_finished(identifier):
    """Release all reservations for a finished local job under the scheduler lock."""
    import release_updates
    future = ACTIVE.get(identifier)
    if future is not None and future.done():
        if release_updates.CONTROL:
            release_updates.CONTROL.finish_task(identifier)
        work_queue.release(identifier)
        del ACTIVE[identifier]


def start(*, reset_drain=True):
    global EXECUTOR,THREAD
    if THREAD and THREAD.is_alive():return
    STOP.clear()
    if reset_drain:DRAIN.clear()
    if __import__('database').configured():work_queue.report(not DRAIN.is_set())
    EXECUTOR=ThreadPoolExecutor(max_workers=32,thread_name_prefix='longlong-job')
    # Recover only resumable work. An in-flight submission without an ID stays unknown.
    with LOCK:
        for snapshot in list_jobs(status=job_status.EXECUTING):
            job=get_job(snapshot['id'])
            if job['status'] in job_status.EXECUTING and not work_queue.protected(job['id']):recover_job(job)
    recover_auto_adoptions()
    def schedule():
        import release_updates
        with closing(work_queue.SchedulerProbe()) as probe:
            while not STOP.wait(.2):
                with LOCK:
                    has_work = bool(ACTIVE) or probe.needs_pass()
                    for identifier in (work_queue.reap() if has_work else ()):
                        if release_updates.CONTROL and release_updates.CONTROL.mailbox:
                            with release_updates.CONTROL.mailbox.connect() as db:db.execute('DELETE FROM tasks WHERE id=?',(identifier,))
                        recover_job(get_job(identifier),lost_owner=True)
                    for identifier in list(ACTIVE):
                        reap_finished(identifier)
                    if DRAIN.is_set() and not ACTIVE:return
                    if has_work:schedule_pending()
                    if release_updates.CONTROL:release_updates.CONTROL.heartbeat(len(ACTIVE))
    THREAD=threading.Thread(target=schedule,daemon=True,name='longlong-scheduler');THREAD.start()
    if __import__('database').configured():
        threading.Thread(target=work_queue.heartbeat,args=(STOP,DRAIN),daemon=True,name='longlong-worker-heartbeat').start()


def adoption_preview(identifier):
    job=get_job(identifier)
    if job['operation'] not in {'split','novel'}:raise ValueError('此任务没有分集或分镜方案。')
    p=project_access.find_project(workspace_runtime.store.load_state()['state'],job['projectId']);ep=workspace_state.owner(p,job['episodeId'])
    parts=storyboard_result.generated_parts(job)
    return dict(kind='episodes' if job['operation']=='novel' else 'plan',episodeName=ep['name'],
                parts=[dict(name=x['name'],shots=len(x['shots']),script=x.get('script',''),preview=[{key:deepcopy(s[key]) for key in ('id','sourceId','characters','props','issues',*SB.SHOT_FIELDS) if key in s} for s in x['shots']]) for x in parts])


def apply(identifier,revalidate=False,storyboard_review=None,asset_review_token=None,save_as_candidate=False):
    if get_job(identifier).get('operation')=='prompt_localize':raise ValueError(RETIRED_PROMPT_LOCALIZE)
    try:
        result=_apply(identifier,revalidate=revalidate,storyboard_review=storyboard_review,asset_review_token=asset_review_token,save_as_candidate=save_as_candidate)
    except ValueError as error:
        if storyboard_review is None:
            update(identifier,error=str(error),**job_errors.error_details(error,'apply'))
        raise
    if result['job'].get('applyStatus')=='needs_review':
        raise GC.ReferenceChanged(result['job']['applyError'])
    return result


def _apply(identifier,revalidate=False,storyboard_review=None,asset_review_token=None,save_as_candidate=False):
    with LOCK, workspace_runtime.store.connect() as db:
        begin_write(db)
        row=db.execute('SELECT * FROM workspace WHERE id=1').fetchone();state=workspace_state.normalize(json.loads(row['state']))
        job=get_job(identifier)
        if job.get('operation')=='prompt_localize':raise ValueError(RETIRED_PROMPT_LOCALIZE)
        if job['applied']:return dict(job=job,revision=row['revision'])
        if job.get('discarded') and not revalidate:raise ValueError('结果已放弃；请先重新校验后采用。')
        if job['status']!='done' and not (job['kind']=='text' and job.get('partial')):raise ValueError('此任务还没有可采用的结果。')
        previous=deepcopy(state)
        p=project_access.find_project(state,job['projectId']);workspace_state.sync(p);ep=workspace_state.job_episode(p,job)
        import asset_relations as AR
        relation_fingerprint=AR.source_fingerprint(p,{**ep,'id':job['episodeId'],'script':ep.get('script',ep.get('sourceScript',''))})
        target=next((s for s in ep['shots'] if s['id']==job.get('targetId')),None)
        # A finished shot video is an additional candidate, not an edit to its
        # current inputs or selected version. Reference changes must not hold it.
        save_as_candidate=save_as_candidate or (job['kind']=='video' and job['operation']=='generate' and not job.get('assetId') and not job.get('canvasNodeId'))
        if save_as_candidate:
            if job['kind'] not in {'image','video'} or job['operation']!='generate' or job.get('assetId') or job.get('canvasNodeId'):
                raise ValueError('仅镜头生成的图片或视频可以保留为候选。')
            if target is None:raise ValueError('原镜头已移除，媒体保留在任务结果中。')
            if not (job.get('result') or {}).get('media'):raise ValueError('结果尚未下载完成，不能保留为候选。')
            for item in job['result']['media']:
                record=workspace_media.media_record(item['id'])
                if not record['mime'].startswith(('image/','video/')) or not (workspace_runtime.store.DATA/'media'/record['file']).is_file():
                    raise ValueError('候选图片或视频文件不可用，请先重新下载。')
        review_draft=None;review_parts=None
        if storyboard_review is not None:
            data=storyboard_review
            if job['operation']!='split' or data.get('projectId')!=p['id'] or data.get('episodeId')!=job['episodeId']:
                raise ValueError('生成结果不属于当前分集。')
            if data.get('revision')!=row['revision']:
                raise ValueError('工作区已有新版本，请刷新后重新确认。')
            review_draft=workspace_state.owner(p,job['episodeId']).get('storyboardDraft',{})
            if review_draft.get('id')!=data.get('draftId') or review_draft.get('sourceJobId')!=identifier:
                raise ValueError('当前待确认分镜已变化，请重新核对。')
            if review_draft.get('parts')!=data.get('parts') or review_draft.get('reviewText')!=data.get('reviewText') or review_draft.get('sourceText')!=data.get('sourceText'):
                raise ValueError('分镜修改尚未保存，请保存后重新确认。')
            review_parts=storyboard_result.reviewed_parts(review_draft,job,allow_warnings=data.get('allowWarnings') is True)
        elif job['operation']=='split' and not job.get('canvasNodeId'):
            owner=workspace_state.owner(p,job['episodeId'])
            drafts=[owner.get('storyboardDraft'),*owner.get('storyboardImportHistory',[])]
            review_draft=next((d for d in drafts if d and d.get('sourceJobId')==identifier and not d.get('confirmedAt')),None)
            if review_draft is not None:review_parts=storyboard_result.reviewed_parts(review_draft,job)
        accept_asset=asset_review_token is not None
        if accept_asset:
            if job.get('operation')!='asset_prompt' or job.get('kind')!='text' or not job.get('assetId'):
                raise ValueError('此操作仅用于资产生图词。')
            if not isinstance(asset_review_token,str) or asset_review_token!=GC.asset_review_token(job,p):
                raise ValueError('内容已再次更新，请重新打开处理页后选择。')
        changed=GC.changed_references(job,p,target)
        if changed and not (accept_asset or save_as_candidate):
            message='本次引用素材已变化：'+'、'.join(dict.fromkeys(r['name'] for r in changed))+'；结果保留在任务中，请查看差异；当前内容未覆盖。'
            job.update(applyStatus='needs_review',applyError=message,changedReferences=changed,updatedAt=utc_timestamp())
            db.execute('UPDATE jobs SET data=? WHERE id=?',(json.dumps(job,ensure_ascii=False),identifier))
            return dict(job=job,revision=row['revision'])
        result=job.get('result') or dict(text=job['partial'])
        # A recovered draft has already validated its corrected source against
        # the frozen contract in reviewed_parts. The original response remains
        # unchanged evidence and must not block this explicit confirmation.
        reviewed_recovery=review_draft is not None and isinstance(review_draft.get('recoveredText'),str)
        manual_storyboard=storyboard_review is not None and storyboard_review.get('allowWarnings') is True
        if TC.active(job) and not reviewed_recovery and not manual_storyboard:
            # Older split results can carry the former aggregate-only failure.
            # Revalidate those locally; other recorded failures retain their gate.
            old_timing_error=job['operation']=='split' and result.get('validationError') in (
                '生成段duration须等于各internalShots正数时长之和','生成段时长与段内画面合计不一致。')
            if result.get('validationError') and not old_timing_error:raise ValueError(result['validationError'])
            TC.validate(result.get('text',''),job)
            if old_timing_error:
                job['localValidation']=dict(status='valid',scope='split_duration_summary',
                    previousError=result['validationError'],validatedAt=utc_timestamp(),
                    resultSha256=hashlib.sha256(result.get('text','').encode()).hexdigest())
                if job.get('error')==result['validationError']:
                    job['error']=None
                    for field in ('errorCategory','errorSummary','errorStage','errorNextStep','errorAt'):job.pop(field,None)
        if job.get('canvasNodeId'):
            node=next((n for n in p['canvas']['nodes'] if n['id']==job['canvasNodeId']),None)
            if not node:raise ValueError('画布节点已移除；任务结果仍保留。')
            node.setdefault('results',[]).append(dict(jobId=identifier,**result))
            fingerprint=job['snapshot'].get('canvasFingerprint')
            if fingerprint and fingerprint!=C.canvas_fingerprint(p['canvas'],job['canvasNodeId']):
                node['stale']=True
            else:
                if result.get('media'):node['mediaId']=result['media'][0]['id']
                if result.get('text'):node['text']=result['text']
        elif job.get('assetId'):
            a=next((a for a in p['assets'] if a['id']==job['assetId']),None)
            if not a:raise ValueError('原资产已移除，媒体仍保留在任务中。')
            effective_asset=AS.effective(a,job.get('episodeId')) if job.get('assetLookId') else a
            if job['kind']!='audio':a=AS.job_record(p,a,job)
            if job['operation']=='asset_prompt':
                text=result.get('text')
                if not isinstance(text,str) or not text.strip():raise ValueError('资产生图提示词正文为空，原提示词保持不变。')
                a.setdefault('imagePromptVersions',[])
                original=job['snapshot'].get('asset',{})
                if accept_asset and a.get('imagePrompt') and a['imagePrompt']!=text.strip() and not any(v.get('text')==a['imagePrompt'] for v in a['imagePromptVersions']):
                    a['imagePromptVersions'].append(dict(text=a['imagePrompt'],createdAt=utc_timestamp(),origin='before-review'))
                a['imagePromptVersions'].append(dict(text=text.strip(),jobId=identifier,createdAt=utc_timestamp()))
                if accept_asset or writing_requests.asset_fields(effective_asset)==writing_requests.asset_fields(original):
                    a['imagePrompt']=text.strip();a['imagePromptJobId']=identifier;a['imagePromptStale']=False;a['imagePromptOrigin']='generated'
                else:a['imagePromptStale']=True
            if job['kind']=='audio':
                import asset_voices as AV
                AV.adopt(p,a,job,result)
            else:
                for m in result.get('media',[]):
                    version=dict(id=uuid4().hex,mediaId=m['id'],name='生成候选',createdAt=utc_timestamp(),jobId=identifier)
                    if job['kind']=='image':
                        version['imagePrompt']=job['request']['prompt']
                        if job.get('assetLookId'):version.update(episodeId=job['episodeId'],assetLookId=job['assetLookId'])
                    a.setdefault('versions',[]).append(version)
                if not a.get('mediaId') and result.get('media'):
                    a['mediaId']=result['media'][0]['id'];a['currentVersionId']=next(v['id'] for v in a['versions'] if v['mediaId']==a['mediaId'])
        elif job['operation']=='reference_align':
            import reference_alignment as RA
            job['adoption']=RA.apply(p,ep,job)
        elif job['operation']=='asset_relations':
            import asset_relations as AR
            job['adoption']=AR.apply(p,ep,job)
        elif job['operation']=='memory':
            text=result.get('text','').strip()
            if not text:raise ValueError('故事记忆正文为空，已有底稿保持不变。')
            p.setdefault('storyMemoryVersions',[]).append(dict(id=uuid4().hex,text=text,jobId=identifier,createdAt=utc_timestamp()))
            input_only='memoryInputFingerprint' in job['snapshot']
            if generation_plan.memory_fingerprint(p,input_only=input_only)==job['snapshot'].get('memoryInputFingerprint' if input_only else 'memoryFingerprint'):
                p['storyMemory']=text;p['storyMemoryJobId']=identifier;p['storyMemoryStale']=False
            else:p['storyMemoryStale']=True
        elif job['operation']=='assets':
            review=review_asset_output(job,p['assets'])
            if review.get('parsing',{}).get('status')=='unrecognized':
                raise ValueError('结果尚未识别，原文已保留：'+'；'.join(review['parsing']['warnings']))
            previous_assets=p['assets']
            p['assets'],job['assetAdoption']=asset_adoption.merge_extracted(previous_assets,review['assets'],identifier,job['request'].get('parameters',{}).get('kind'))
            asset_adoption.fill_extracted_prompts(p,p['assets'],job['assetAdoption'],previous_assets,identifier,
                                     fallback=not job['request'].get('assetFormatVersion'))
            AS.adopt_extraction(p,job['episodeId'],review['assets'],job['assetAdoption'],previous_assets,identifier)
            import voice_identity as VI
            VI.normalize(p)
            job['assetAdoption']['skipped'] += len(review['rejected'])+len(review.get('needsReview',[]))
            job['assetAdoption'].update({k:v for k,v in review.items() if k!='assets'})
        elif job['operation'] in {'split','novel'}:
            generated=review_parts if review_parts is not None else storyboard_result.generated_parts(job)
            if job['operation']=='split':
                owner=workspace_state.owner(p,job['episodeId'])
                baseline=job['snapshot'].get('storyboardFingerprint')
                draft_baseline=job['snapshot'].get('storyboardDraftFingerprint')
                unchanged=(not baseline or baseline==generation_plan.storyboard_fingerprint(p,job['episodeId'])) and (not draft_baseline or draft_baseline==generation_plan.storyboard_draft_fingerprint(p,job['episodeId']))
                activate=not job.get('autoAdopt') or review_draft is not None or unchanged
                plans=workspace_state.ensure_plans(owner)
                plan=dict(id=uuid4().hex,name='AI 分镜 '+str(len(plans)),createdAt=utc_timestamp(),jobId=identifier,
                          sourceScript=job['snapshot'].get('script',''),shots=[s for part in generated for s in part['shots']],
                          storyboardContext=deepcopy(generated[0].get('storyboardContext',{})))
                if len(generated)>1:plan['sections']=[dict(name=part['name'],storyboardContext=part.get('storyboardContext',{})) for part in generated]
                if owner.get('script','') != plan['sourceScript']:
                    for shot in plan['shots']:shot.update(stale=True,staleReason='本方案基于提交任务时的旧稿，请核对当前剧本')
                plans.append(plan)
                if activate:
                    draft=owner.get('storyboardDraft')
                    if draft and draft is not review_draft:
                        owner.setdefault('storyboardImportHistory',[]).append(owner.pop('storyboardDraft'))
                    owner.update(activePlanId=plan['id'],shots=deepcopy(plan['shots']),storyboardContext=deepcopy(plan['storyboardContext']))
                    if owner['id']==p.get('activeEpisodeId'):workspace_state.activate(p,owner['id'])
                job['adoption']=dict(episodeId=owner['id'],planId=plan['id'],active=activate)
                if not activate and job['request'].get('preparePrompts'):
                    job['adoption']['deferredPrompts']=[dict(shotId=s['id'],reason='当前分镜已修改，新方案已保存；切换到新方案后可写词。') for s in plan['shots']]
                if review_draft is not None:
                    shot_ids=[shot['id'] for shot in plan['shots']]
                    review_draft.update(confirmedAt=utc_timestamp(),shotIds=shot_ids,planId=plan['id'])
                    plan['sourceDraftId']=review_draft['id']
                    job['adoption'].update(draftId=review_draft['id'],shotIds=shot_ids)
            else:
                created=[]
                for part in generated:
                    script=part.get('script') or '\n\n'.join('\n'.join(filter(None,(s.get('action',''),s.get('dialogue','')))) for s in part['shots'])
                    new=dict(id=uuid4().hex,name=part['name'],script=script,scriptRevisions=[],shots=part['shots'],generatedFrom=identifier,
                             source=dict(kind='ai',jobId=identifier,episodeId=job['episodeId']),storyboardContext=deepcopy(part.get('storyboardContext',{})))
                    p['episodes'].append(new);created.append(new['id'])
                if not job.get('autoAdopt'):workspace_state.activate(p,created[0])
                job['adoption']=dict(episodeIds=created,episodeId=created[0])
        elif job['kind']=='text':
            if job['request'].get('promptFidelity'):
                import prompt_fidelity as PF
                import storyboard_prose as SP
                source=SB.prompt_source_shot(job)
                if target is not None and not generation_plan.prompt_source_matches(target,source):
                    raise ValueError('此候选包含尚未采用的分镜修订，请先在分镜中确认画面与时长；当前提示词保持不变。')
                expected=PF.assemble(job['request']['promptFidelity'])
                if SB.prompt_result(result['text'])!=SB.prompt_result(expected['text']):
                    raise ValueError('保真候选与冻结分镜不一致，请重新整理候选；当前提示词保持不变。')
            structured=SB.validate_prompt_result(result['text'],SB.prompt_source_shot(job),job['request'].get('target'),
                job['request'].get('compiled',{}),**SB.prompt_validation_options(job)) if job['operation']=='prompt' else None
            text=structured['prompt'] if structured else result['text'].strip()
            if len(text)>int(p.get('promptMaxLength',job['request'].get('promptMaxLength',7000))):raise ValueError('本镜生成提示词超过项目长度设置，正文已保留；请编辑后采用或调整长度设置。')
            if len(re.findall(r'(?m)^\s*@\s*$',text))>0:raise ValueError('当前单镜结果混入多段分镜，正文已保留，请整理当前镜的提示词。')
            if target is None:raise ValueError('原镜头已移除，生成结果仍可复制采用。')
            blocking=job['operation']=='blocking'
            version=dict(id=uuid4().hex,text=result['text'],jobId=identifier,createdAt=utc_timestamp(),**(structured or {}))
            target.setdefault('blockingPromptVersions' if blocking else 'promptVersions',[]).append(version)
            original=job['snapshot'].get('shot')
            if not blocking:
                version['promptMode']=job['request'].get('promptMode','generate')
                version['label']={'generate':'首次生成','refine':'AI优化','regenerate':'重新生成'}.get(version['promptMode'],'AI生成')
                # A delayed result belongs to the submitted references, even if the
                # user has since replaced an image without changing the visible text.
                import prompt_documents as PD
                source=original if isinstance(original,dict) else target
                PD.sync(version,PD.create(text,{**AS.project_view(p,job.get('episodeId')),'activeEpisodeId':job.get('episodeId')} if job.get('assetScopeVersion') else p,source.get('referenceBindings',[]),source.get('referenceBindingDecisions'),
                    (job['request'].get('promptFidelity') or {}).get('referencePolicy')))
                for field in ('referenceBindingDecisions','promptParams','splitPlan'):
                    if field in source:version[field]=deepcopy(source[field])
                if structured:
                    version['promptParams']=deepcopy(structured['params'])
                    version['splitPlan']=deepcopy(structured['splitPlan'])
            if job['operation']=='prompt' and original and original.get('prompt','').strip():
                # Keep the submitted manuscript and exact mention bindings recoverable.
                history=target['promptVersions']
                if not any(v.get('sourceJobId')==identifier for v in history):
                    history.insert(len(history)-1,dict(id=uuid4().hex,text=original['prompt'],prompt=original['prompt'],
                        label='本次修改前',sourceJobId=identifier,createdAt=utc_timestamp(),
                        promptOrigin=original.get('promptOrigin','manual'),
                        **{k:deepcopy(original[k]) for k in ('promptDoc','referenceBindings','referenceBindingDecisions','promptParams','splitPlan') if k in original}))
            fingerprint=generation_plan.shot_fingerprint(original,job['operation']) if isinstance(original,dict) else job['snapshot'].get('fingerprint')
            context_matches=job['operation'] not in {'prompt','blocking'} or workspace_state.storyboard_context(p,ep)==job['snapshot'].get('storyboardContext',{})
            current_shot=AS.shot_view(p,job.get('episodeId'),target) if job.get('assetScopeVersion') else target
            input_matches=generation_plan.shot_fingerprint(current_shot,job['operation'] if isinstance(original,dict) else None)==fingerprint
            if job['request'].get('promptFidelity'):
                input_matches=generation_plan.prompt_manuscript_fingerprint(current_shot)==generation_plan.prompt_manuscript_fingerprint(original)
            if input_matches and context_matches:
                target['blockingPrompt' if blocking else 'prompt']=text
                if not blocking:
                    target['promptOrigin']='generated'
                if p.get('workbenchAutomation'):target['_generatedFields']=['blockingPrompt' if blocking else 'prompt']
                if not blocking:
                    PD.sync(target,version['promptDoc'])
                if structured:
                    target['promptParams']=deepcopy(structured['params'])
                    target['splitPlan']=deepcopy(structured['splitPlan'])
                    target.setdefault('issues',[]).extend(SB.issue(x,'prompt',identifier) for x in structured['issues'] if x.strip())
                if not p.get('workbenchAutomation'):
                    for later in ep['shots'][ep['shots'].index(target)+1:]:later['stale']=True
            else:
                target['stale']=True
                references_changed=not blocking and not PD.same_references(target,version)
                if p.get('workbenchAutomation') and (target.get('blockingPrompt' if blocking else 'prompt','')!=text or references_changed):
                    version['needsChoice']=True
        elif job['kind']=='audio':
            if target is None:raise ValueError('原镜头已移除，配音保留在任务结果中。')
            for m in result.get('media',[]):
                if not m['mime'].startswith('audio/'):raise ValueError('配音结果不是音频。')
                target.setdefault('audioVersions',[]).append(dict(id=uuid4().hex,mediaId=m['id'],jobId=identifier,createdAt=utc_timestamp(),voiceSelection=deepcopy(job['request'].get('voiceSelection'))))
            original=job['snapshot']['shot']
            audio_fields=('audioSource','audioMediaId','audioOffset')
            audio_unchanged=(target.get('audioMediaId')==original.get('audioMediaId') and
                all(target.get('edit',{}).get(k)==original.get('edit',{}).get(k) for k in audio_fields))
            if result.get('media') and audio_unchanged:
                if target.get('audioMediaId') and not any(v['mediaId']==target['audioMediaId'] for v in target['audioVersions']):
                    target['audioVersions'].insert(0,dict(id=uuid4().hex,mediaId=target['audioMediaId'],createdAt=utc_timestamp()))
                target['audioMediaId']=result['media'][0]['id']
                target.setdefault('edit',{}).update(audioSource='independent',audioMediaId=target['audioMediaId'],audioOffset=target.get('audioOffset',0))
        else:
            if target is None:raise ValueError('原镜头已移除，媒体保留在任务结果中。')
            # Candidate saving appends the frozen output; it never restores old
            # inputs or replaces the user's selected candidate.
            if save_as_candidate:job['adoption']=dict(mode='candidate',changedReferences=deepcopy(changed))
            for m in result.get('media',[]):
                target['candidates'].append(dict(id=uuid4().hex,mediaId=m['id'],createdAt=utc_timestamp(),jobId=identifier,inputSnapshot=job['snapshot'],requestSnapshot=job['request'],**{k:deepcopy(m[k]) for k in ('faceCheck','faceFlags') if k in m}))
        if job['operation']=='prompt':
            AR.accept_generated(p,{**ep,'id':job['episodeId'],'script':ep.get('script',ep.get('sourceScript',''))},relation_fingerprint)
        workspace_state.normalize(state,sync=True)
        import workbench
        workbench.prepare(previous,state)
        if job['operation']=='asset_relations' and (job.get('relationFollowups') or job['request'].get('relationFollowup')):
            owner=workspace_state.owner(p,job['episodeId'])
            if job.get('planId') and job['planId']!=owner.get('activePlanId',owner['id']+'-plan'):
                job['adoption']['followupDeferred']='已切换分镜方案，关系保存在原方案；未向新方案写词。'
            else:
                follows=job.get('relationFollowups') or [job['request']['relationFollowup']];children=[];deferred=[];built=set()
                for follow in follows:
                    for shot in owner['shots']:
                        if follow.get('shotIds') and shot['id'] not in follow['shotIds']:continue
                        body={**follow,'shotIds':[shot['id']]};signature=reference_evidence.digest(body)
                        if signature in built:continue
                        built.add(signature)
                        try:
                            if follow.get('validateVideoInputs'):
                                generation_plan.build_jobs(dict(kind='video',operation='generate',projectId=p['id'],episodeId=owner['id'],
                                    shotIds=[shot['id']],providerId=follow['targetProviderId'],workflowId=follow.get('targetWorkflowId'),
                                    parameters=follow.get('targetParameters',{})),state)
                            children.extend(generation_plan.build_jobs(body,state))
                        except ValueError as exc:deferred.append(dict(shotId=shot['id'],reason=str(exc)))
                for child in children:
                    child['sourceJobId']=identifier
                    if job.get('createdBy'):child['createdBy']=deepcopy(job['createdBy'])
                    child.update(B.estimate(child))
                    db.execute('INSERT INTO jobs VALUES (?,?)',(child['id'],json.dumps(child,ensure_ascii=False)))
                job['adoption']['promptJobIds']=[child['id'] for child in children]
                job['adoption']['deferredPrompts']=deferred
        if job['operation']=='split' and job['request'].get('preparePrompts') and job['adoption'].get('active',True):
            follow=job['request']['preparePrompts'];owner=workspace_state.owner(p,job['episodeId'])
            children=[];deferred=[]
            import asset_relations as AR
            script_changed=owner.get('script','')!=job['snapshot'].get('script','')
            pending_relations=not script_changed and follow.get('prepareRelations') and len(AR.assets_for(p,owner))>1 and not AR.current(p,owner)
            if pending_relations:
                relation=generation_plan.build_jobs(dict(kind='text',operation='asset_relations',autoAdopt=True,
                    projectId=p['id'],episodeId=owner['id'],providerId=follow['providerId'],workflowId=follow.get('workflowId'),parameters=follow.get('parameters',{})),state)[0]
                relation['request']['relationFollowup']=dict(kind='text',operation='prompt',promptMode='generate',autoAdopt=True,
                    projectId=p['id'],episodeId=owner['id'],**{**follow,'prepareRelations':False,'validateVideoInputs':True})
                relation['sourceJobId']=identifier
                if job.get('createdBy'):relation['createdBy']=deepcopy(job['createdBy'])
                relation.update(B.estimate(relation))
                db.execute('INSERT INTO jobs VALUES (?,?)',(relation['id'],json.dumps(relation,ensure_ascii=False)))
                children.append(relation['id'])
            # Child jobs and the adopted plan commit together; repeated adoption is idempotent.
            for shot in ([] if pending_relations else owner['shots']):
                try:
                    if owner.get('script','')!=job['snapshot'].get('script',''):
                        raise ValueError('剧本已修改，先核对本次分镜，再生成提示词。')
                    generation_plan.build_jobs(dict(kind='video',operation='generate',projectId=p['id'],episodeId=owner['id'],
                        shotIds=[shot['id']],providerId=follow['targetProviderId'],workflowId=follow.get('targetWorkflowId'),
                        parameters=follow.get('targetParameters',{})),state)
                    child=generation_plan.build_jobs(dict(kind='text',operation='prompt',promptMode='generate',autoAdopt=True,
                        projectId=p['id'],episodeId=owner['id'],shotIds=[shot['id']],**follow),state)[0]
                except ValueError as exc:
                    deferred.append(dict(shotId=shot['id'],reason=str(exc)));continue
                child['sourceJobId']=identifier
                if job.get('createdBy'):child['createdBy']=deepcopy(job['createdBy'])
                child.update(B.estimate(child))
                db.execute('INSERT INTO jobs VALUES (?,?)',(child['id'],json.dumps(child,ensure_ascii=False)))
                children.append(child['id'])
            job['adoption']['promptJobIds']=children
            job['adoption']['deferredPrompts']=deferred
        C.mark_downstream(previous,state);workspace_runtime.store.validate_state(state)
        db.execute('UPDATE workspace SET revision=revision+1,state=? WHERE id=1',(json.dumps(state,ensure_ascii=False),))
        job.pop('discarded',None);job['applied']=True;job['applyStatus']='applied';job.pop('applyError',None);job.pop('changedReferences',None);job['updatedAt']=utc_timestamp()
        if job['operation']=='asset_relations':
            frozen=job['snapshot']['assetRelations']
            for old_row in db.execute("SELECT data FROM jobs WHERE json_extract(data,'$.operation')='asset_relations'").fetchall():
                old=json.loads(old_row['data']);prior=old.get('snapshot',{}).get('assetRelations',{})
                if old['id']==identifier or old.get('applied') or old.get('supersededBy') or old.get('status') not in {'done','failed','remote_failed'} or not (old.get('error') or (old.get('result') or {}).get('validationError')):continue
                if any(old.get(k)!=job.get(k) for k in ('projectId','episodeId','planId')):continue
                if prior.get('fingerprint')!=frozen['fingerprint'] or prior.get('instructions','')!=frozen.get('instructions',''):continue
                if not set(prior.get('requested',[])).issubset(frozen['requested']):continue
                old['supersededBy']=identifier
                db.execute('UPDATE jobs SET data=? WHERE id=?',(json.dumps(old,ensure_ascii=False),old['id']))
        if job.get('errorStage')=='apply':
            job['error']=None
            for field in ('errorCategory','errorSummary','errorStage','errorNextStep','errorAt'):job.pop(field,None)
        db.execute('UPDATE jobs SET data=? WHERE id=?',(json.dumps(job,ensure_ascii=False),identifier))
        return dict(job=job,revision=row['revision']+1)


def action(identifier,action_name,actor=None,review_token=None,submit_directly=False):
    result=_action(identifier,action_name,actor,review_token,submit_directly)
    return {**result,'job':job_history.public_job(result['job'])}


def _action(identifier,action_name,actor,review_token,submit_directly):
    with LOCK:
        job=get_job(identifier)
        if job.get('operation')=='prompt_localize':raise ValueError(RETIRED_PROMPT_LOCALIZE)
        if action_name in {'retry','confirm'} or action_name=='resume' and not job.get('remoteId') and not job.get('result'):
            if workspace_state.job_scoped(job):
                project=project_access.find_project(workspace_runtime.store.load_state()['state'],job['projectId'])
                workspace_state.owner(project,job.get('episodeId'))
                if job.get('targetId'):workspace_state.job_episode(project,job)
        if action_name=='confirm':return dict(job=B.confirm(workspace_runtime.store,identifier))
        if action_name=='accept_asset_prompt':
            if review_token is None:raise ValueError('请先查看当前稿与生成结果。')
            return apply(identifier,revalidate=True,asset_review_token=review_token)
        if action_name=='save_candidate':return apply(identifier,revalidate=True,save_as_candidate=True)
        if action_name in {'apply','revalidate'}:return apply(identifier,revalidate=action_name=='revalidate')
        if action_name=='discard':
            if job.get('applied'):raise ValueError('已采用的结果不能在任务中放弃。')
            if not job.get('discarded') and job.get('applyStatus')!='needs_review' and not (job.get('operation')=='split' and (job.get('status')=='done' or job.get('partial')) and job.get('status') not in job_status.ACTIVE):raise ValueError('只有已完成的分镜方案或待复核结果可以放弃。')
            job.pop('applyStatus',None);job['discarded']=True;job['updatedAt']=utc_timestamp();put_job(job)
            return dict(job=job)
        if action_name not in job_status.ACTIONS:raise ValueError('任务操作不正确。')
        # Repeating an action that already took effect answers with the record it produced.
        if action_name=='retry' and job.get('supersededBy'):return dict(job=get_job(job['supersededBy']))
        if action_name in job_status.CONTINUE and job['status']=='done':return dict(job=job)
        if not job_status.allows(job,action_name):raise ValueError(refusal(job,action_name))
        if action_name in job_status.CONTROLS:
            status='paused' if action_name=='pause' else 'cancelled'
            message='已停止等待，模型端可能仍在生成。' if action_name=='pause' else '已取消任务。'
            return dict(job=update(identifier,status=status,error=message,**job_errors.error_details(job_errors.Stopped(message),'control')))
        if action_name=='retry':
            # A stopped worker can still write back the task number of a send it already made.
            if job_status.phase(job).get('exit')=='retry' and execution_busy(identifier):raise ValueError('上一操作仍在收尾，请稍后继续。')
            # An unsubmitted quote is replaced by a job that runs without asking again.
            replacing=job['status']=='needs_confirm'
            GC.validate_submission_enabled(job)
            request=job.get('request',{})
            configuration_catalog.active_workflow((request.get('workflow') or {}).get('id'))
            configuration_catalog.active_workflow((request.get('target') or {}).get('workflowId'))
            retry_adopt=True if job.get('operation')!='prompt' else bool(job.get('autoAdopt')) and (not request.get('promptFidelity') or bool(request.get('autoApplyPrompt')))
            new=deepcopy(job);new.update(id=uuid4().hex,autoAdopt=retry_adopt,status='queued',remoteId=None,result=None,partial='',usage={},cost=None,applied=False,error=None,submissionUnknown=False,parentJobId=identifier,createdAt=utc_timestamp(),updatedAt=utc_timestamp(),events=[dict(at=utc_timestamp(),status='queued')])
            # A new generation keeps the frozen input, not the parent's receipts
            # or creator. Resume/poll/download continue to use the original job.
            for field in ('textResponses','textRecovery','textProgress','downloadProgress','localValidation','finishReason','continuations','remoteStatus','remoteStatusAt','pollRecovery','createdBy','errorCategory','errorSummary','errorStage','errorNextStep','errorAt','providerError','applyStatus','applyError','changedReferences','discarded'):
                new.pop(field,None)
            new.pop('supersededBy',None)
            new.pop('serverAutoAdopt',None)
            if new.get('autoAdopt') and new['operation'] in {'asset_relations','prompt'} and not new.get('assetId') and not new.get('canvasNodeId'):
                new['serverAutoAdopt']=True
            if actor:
                new['createdBy']={key:actor[key] for key in ('id','username','displayName')}
            new['request']['provider']['priceTable']=current_price_table(new)
            if (submit_directly or replacing) and new['kind']!='text':
                new['request']['submitDirectly']=True
            GC.preflight(new)
            p=project_access.find_project(workspace_runtime.store.load_state()['state'],new['projectId'])
            if new['operation']=='split' and not new['snapshot'].get('storyboardFingerprint'):
                new['snapshot']['storyboardFingerprint']=generation_plan.storyboard_fingerprint(p,new.get('episodeId'))
            if new['operation']=='split' and 'storyboardDraftFingerprint' not in new['snapshot']:
                new['snapshot']['storyboardDraftFingerprint']=generation_plan.storyboard_draft_fingerprint(p,new.get('episodeId'))
            refs=[*new.get('snapshot',{}).get('references',[]),*new['request']['compiled'].get('references',[]),*new['request']['compiled'].get('voices',[])]
            referenced={r['assetId'] for r in refs if r.get('assetId')}
            if new.get('assetId'):referenced.add(new['assetId'])
            if referenced-{a['id'] for a in p['assets']}:raise ValueError('原任务引用的资产已删除，请按当前素材新建任务。')
            if 'references' not in new['snapshot']:
                new['snapshot']['references']=GC.reference_snapshot(new,p)
            GC.validate_frozen_media(new)
            # A failed original is marked replaced in the same transaction, so a second click returns
            # this job. Another version of a finished result leaves the original as it is.
            replaces=identifier if job_status.phase(job).get('exit')=='retry' else None
            return dict(job=B.register_jobs(workspace_runtime.store,[new],replaces=replaces)[0])
        # Continue the original where it stopped: the worker queries, downloads, or sends it once.
        if job['kind']!='text' and not B.direct_submission(job) and job.get('budgetGate') and not job.get('budgetConfirmation') and not job.get('budgetChargedAt') and not job.get('remoteId') and not job.get('result'):
            job['status']='needs_confirm';job['updatedAt']=utc_timestamp();put_job(job)
            return dict(job=job)
        if not any(job_status.fact(job,name) for name in ('remote','download','received')):GC.validate_submission_enabled(job)
        if execution_busy(identifier):raise ValueError('上一操作仍在收尾，请稍后继续。')
        if job_status.phase(job)['name']=='unsent' and job.get('providerId'):
            # Never booked or sent: it is priced like a regenerated job, from the connection's current table,
            # so a job stopped by the budget goes through once an admin lowers the price.
            before=job.get('estimatedCost')
            job['request']['provider']['priceTable']=current_price_table(job);job.update(B.estimate(job))
            # A confirmation covers the quote it was given for; a changed price is checked against the budget again.
            if job.get('budgetConfirmation') and job.get('estimatedCost')!=before:job.pop('budgetConfirmation',None)
        # Old workers recorded only the HTTP diagnostic, without the refresh marker.
        if (job.get('remoteId') and (job.get('result') or {}).get('urls') and job.get('errorStage')=='download'
                and str(job.get('error')).startswith(tuple(f'结果下载HTTP {code}，' for code in (401,403,404,410)))):
            job['result']['refreshUrls']=True
        job['status']='queued';job['error']=None;job['updatedAt']=utc_timestamp();job['events'].append(dict(at=utc_timestamp(),status='queued'));put_job(job)
        return dict(job=job)


def current_price_table(job):
    return deepcopy(configuration_catalog.get_config('connections',job['providerId']).get('priceTable'))


def refusal(job,action_name):
    """Why the lifecycle table refuses this action for the stored record."""
    entry=job_status.phase(job) or {}
    if entry.get('name')=='superseded':return '这条任务已有重新生成的记录，请查看新任务。'
    if action_name=='poll' and not job_status.fact(job,'remote'):return '当前没有远程任务号，不能查询。'
    if action_name=='download' and not job_status.fact(job,'download'):return '当前没有可下载的媒体。'
    if action_name=='retry' and entry.get('exit')=='continue':
        if job['request']['provider']['type']=='dreamina-cli':return '请先用原账号查询 Dreamina 任务，确认结果后再重新生成。'
        return '原任务可以接着做，不用重新生成，以免多花一次钱。请刷新生成记录后再试。'
    if action_name in job_status.CONTINUE and entry.get('name')=='submit_unknown':
        return '提交结果未知且缺少远程编号，请先在供应商确认；重新生成会创建新任务。'
    if action_name in job_status.CONTINUE and entry.get('exit')=='retry':return '此任务不能直接继续，请选择重新生成。'
    return '任务状态已变化，请刷新生成记录。'


def review_asset_records(records,job,library=None):
    import asset_sources
    if TC.active(job):result=TC.review_assets(records,job)
    else:
        resolver=asset_sources.review if job['request'].get('assetResolutionVersion') else A.review_extraction
        result=resolver(records,job['snapshot'].get('assetSource',dict(script=job['snapshot'].get('script',''))),job['request'].get('parameters',{}).get('kind'))
    return asset_sources.review_library(result,library) if library is not None and result.get('resolutionVersion') else result


def review_asset_output(job,library=None):
    result=job.get('result') or dict(text=job.get('partial',''))
    if job['request'].get('assetFormatVersion'):
        import asset_output
        source=job['snapshot'].get('assetSource',dict(script=job['snapshot'].get('script','')))
        text=result.get('text','')
        if result.get('finishReason') in {'length','max_tokens'}:
            report=asset_output.review('',source,job['request'].get('parameters',{}).get('kind'),library)
            report['parsing']['warnings']=['模型结果因长度限制被截断，不能当作完整清单采用。']
            return report
        return asset_output.review(text,source,job['request'].get('parameters',{}).get('kind'),library)
    parsed=model_result.parse_json(result.get('text',''))
    records=parsed.get('assets',[]) if isinstance(parsed,dict) else parsed
    if TC.active(job):TC.check_schema(parsed,job['request']['outputContract']['schema'])
    return review_asset_records(records,job,library)


def asset_preview(identifier):
    job=get_job(identifier)
    if job.get('operation')!='assets':raise ValueError('这不是资产提取任务。')
    project=project_access.find_project(workspace_runtime.store.load_state()['state'],job['projectId'])
    return review_asset_output(job,project['assets'])
