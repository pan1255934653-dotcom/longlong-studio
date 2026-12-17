"""Initialize or validate the workspace schema, then run ordered data migrations."""
import workspace_runtime
from copy import deepcopy
import json
import sqlite3
from uuid import uuid4

import asset_scope
import database
import work_queue
import project_home
import postgres_streams
from seed import initial_state
from workspace_transactions import begin_write


def initialize(store, *, bootstrap, postgres):
    if bootstrap:
        with store.connect() as db:
            if postgres:database.postgres_functions(db)
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS workspace (id INTEGER PRIMARY KEY, revision INTEGER, state TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS media (id TEXT PRIMARY KEY, name TEXT, mime TEXT, size INTEGER, sha256 TEXT, file TEXT)')
            db.execute('INSERT OR IGNORE INTO workspace VALUES (1, 0, ?)', (json.dumps(initial_state(), ensure_ascii=False),))
    elif postgres:
        with store.connect() as db:
            try:ready=postgres_streams.storage_version(db)
            except sqlite3.DatabaseError as error:raise ValueError('共享数据库尚未准备，请先完成独立迁移。') from error
            if ready not in (1,2):raise ValueError('共享数据库格式与当前程序不兼容。')
            postgres_streams.prepare(db, optional=ready == 1, active=ready == 2)
    workspace_runtime.store = store
    if not bootstrap:return
    import jobs
    with store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS configuration (category TEXT,id TEXT,data TEXT,PRIMARY KEY(category,id))')
        db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY,data TEXT)')
        # Persist invalidation alongside the actual writes, including restore and
        # budget updates. Polls need not decode frozen requests to detect changes.
        db.execute('CREATE TABLE IF NOT EXISTS response_versions (resource TEXT PRIMARY KEY, instance TEXT, version INTEGER NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS job_changes (id TEXT PRIMARY KEY, version INTEGER NOT NULL, deleted INTEGER NOT NULL)')
        db.execute('CREATE INDEX IF NOT EXISTS job_changes_version ON job_changes(version)')
        db.execute("CREATE INDEX IF NOT EXISTS jobs_status ON jobs(json_extract(data, '$.status'))")
        db.execute(f"CREATE INDEX IF NOT EXISTS jobs_home_adoption ON jobs(json_extract(data,'$.projectId')) WHERE {project_home.HOME_ADOPTION}")
        db.execute(f"CREATE INDEX IF NOT EXISTS jobs_server_recovery ON jobs(id) WHERE {jobs.SERVER_RECOVERY}")
        for resource in ('state', 'jobs'):
            db.execute('INSERT OR IGNORE INTO response_versions VALUES (?,?,0)', (resource, uuid4().hex))
        for table, resource in (() if getattr(db,'dialect',None)=='postgres' else (('workspace', 'state'), ('media', 'state'), ('jobs', 'jobs'))):
            for operation in ('INSERT', 'UPDATE', 'DELETE'):
                change = ''
                if table == 'jobs':
                    row = 'OLD' if operation == 'DELETE' else 'NEW'
                    change = f"INSERT OR REPLACE INTO job_changes VALUES ({row}.id, (SELECT version FROM response_versions WHERE resource='jobs'), {int(operation == 'DELETE')});"
                db.execute(f"CREATE TRIGGER IF NOT EXISTS poll_{table}_{operation.lower()} AFTER {operation} ON {table} BEGIN UPDATE response_versions SET version=version+1 WHERE resource='{resource}'; {change} END")
        db.execute('CREATE TABLE IF NOT EXISTS media_info (id TEXT PRIMARY KEY,data TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS face_checks (media_id TEXT PRIMARY KEY,sha256 TEXT,detector TEXT,data TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS media_deletions (file TEXT PRIMARY KEY)')
        if getattr(db,'dialect',None)=='postgres':
            database.postgres_triggers(db)
            work_queue.initialize(db)
            postgres_streams.prepare(db)
    import projects
    projects.cleanup_media(store)
    import builtin_capabilities
    builtin_capabilities.migrate(store)
    asset_scope.migrate(store)
    # Persist ownership once so old browser tabs encounter a normal revision conflict.
    import voice_identity
    with store.connect() as db:
        begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        state = json.loads(row['state']); before = deepcopy(state)
        for project in state.get('projects', []): voice_identity.normalize(project)
        if state != before:
            db.execute('UPDATE workspace SET state=?,revision=revision+1 WHERE id=1', (json.dumps(state, ensure_ascii=False),))
