"""Reversible PostgreSQL storage for durable text checkpoints."""
from contextlib import contextmanager
import argparse
import json
import os
import re

import database


VIEW = 'longlong_live_jobs'
PLAIN_VIEW = 'CREATE OR REPLACE VIEW longlong_live_jobs WITH (security_invoker=true) AS SELECT id,data,rowid FROM jobs'

# Keep the unchanged side of the union indexable. Only live streams assemble JSON.
# json_each(json) retains the lexical values of other fields, including frozen requests.
LIVE_VIEW = """
CREATE OR REPLACE VIEW longlong_live_jobs WITH (security_invoker=true) AS
SELECT j.id,j.data,j.rowid FROM jobs j WHERE NOT EXISTS (SELECT 1 FROM longlong_read_chunks c WHERE c.job_id=j.id)
UNION ALL
SELECT j.id, (
    SELECT json_object_agg(key,value)::text FROM (
        SELECT key,value FROM json_each(j.data::json)
         WHERE key NOT IN ('partial','textProgress','updatedAt')
        UNION ALL
        SELECT 'partial', ('"' || (
            SELECT string_agg(c.fragment,'' ORDER BY c.seq)
              FROM longlong_read_chunks c WHERE c.job_id=j.id
        ) || '"')::json
        UNION ALL
        SELECT key,value FROM json_each((
            SELECT c.details::json FROM longlong_read_chunks c WHERE c.job_id=j.id
             ORDER BY c.seq DESC LIMIT 1
        ))
    ) fields
),j.rowid FROM (SELECT DISTINCT job_id FROM longlong_read_chunks) active JOIN jobs j ON j.id=active.job_id
"""

INSTALL = """
ALTER TABLE jobs ADD COLUMN longlong_streaming boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX longlong_single_schema_version ON longlong_schema ((true));
CREATE INDEX longlong_active_text ON jobs(id) WHERE longlong_streaming;
CREATE TABLE longlong_text_chunks (
    job_id text REFERENCES jobs(id) ON DELETE CASCADE,
    seq bigint NOT NULL, fragment text NOT NULL, details text NOT NULL,
    PRIMARY KEY(job_id,seq)
);
ALTER TABLE longlong_text_chunks ENABLE ROW LEVEL SECURITY;
CREATE POLICY visible_job_chunks ON longlong_text_chunks FOR SELECT USING (
    has_column_privilege(current_user,'jobs'::regclass,'data','SELECT')
    AND EXISTS (SELECT 1 FROM jobs WHERE id=job_id)
);
-- Nested invoker views check the caller's original table and row access even
-- inside the owner-rights view that reads the private fragments. The explicit
-- column check also applies to non-superuser roles with BYPASSRLS.
CREATE VIEW longlong_readable_job_ids WITH (security_invoker=true) AS
    SELECT id FROM jobs WHERE has_column_privilege(current_user,'jobs'::regclass,'data','SELECT');
CREATE VIEW longlong_read_chunks WITH (security_barrier=true) AS
    SELECT c.job_id,c.seq,c.fragment,c.details FROM longlong_text_chunks c
    JOIN longlong_readable_job_ids j ON j.id=c.job_id;
CREATE FUNCTION longlong_fold_stream() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE event json;
BEGIN
    IF TG_RELID <> {jobs_name}::regclass THEN RAISE EXCEPTION 'Unexpected checkpoint table'; END IF;
    IF TG_OP='UPDATE' THEN
        event := nullif(current_setting('longlong.text_event',true),'')::json;
    END IF;
    IF event IS NOT NULL THEN
        IF event->>'id' IS DISTINCT FROM NEW.id OR
           (SELECT relrowsecurity FROM pg_catalog.pg_class WHERE oid=TG_RELID) THEN
            RAISE EXCEPTION 'Unsupported text checkpoint target';
        END IF;
        IF NOT (event->>'append')::boolean THEN
            DELETE FROM {chunks} WHERE job_id=NEW.id;
        END IF;
        INSERT INTO {chunks}(job_id,seq,fragment,details)
        SELECT NEW.id, COALESCE(max(seq),0)+1, event->>'fragment', (event->'details')::text
        FROM {chunks} WHERE job_id=NEW.id;
        NEW.longlong_streaming := true;
        RETURN NEW;
    END IF;
    IF OLD.longlong_streaming AND current_setting('longlong.text_storage',true) IS DISTINCT FROM '2' THEN
        RAISE EXCEPTION 'Fold active text checkpoints before writing with an older client';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    IF OLD.longlong_streaming THEN
        DELETE FROM {chunks} WHERE job_id=OLD.id;
        NEW.longlong_streaming := false;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER longlong_fold_stream BEFORE UPDATE OF data OR DELETE ON jobs FOR EACH ROW
EXECUTE FUNCTION longlong_fold_stream();
REVOKE ALL ON FUNCTION longlong_fold_stream() FROM PUBLIC;
"""


def checkpoint(db, identifier, fragment, progress, timestamp, *, append):
    from psycopg import sql
    event = json.dumps(dict(id=identifier, append=append, fragment=fragment,
                            details=dict(textProgress=progress, updatedAt=timestamp)),ensure_ascii=False)
    # Native UPDATE permission and the row lock are checked before the private
    # trigger records any fragment. An unchanged TOAST value reuses its pages.
    table = sql.Identifier(db.job_layout().schema, 'jobs')
    result = db.raw.execute(sql.SQL("""
        WITH event AS MATERIALIZED (SELECT set_config('longlong.text_event',%s,true) AS value),
        updated AS (
            UPDATE {} j SET data=j.data FROM event WHERE j.id=%s AND event.value IS NOT NULL RETURNING j.id
        )
        SELECT id,set_config('longlong.text_event','',true) FROM updated
    """).format(table), (event,identifier))
    if result.fetchone() is None:
        raise ValueError('任务不存在或当前数据库角色无权更新。')


def grant_chunk_reads(db):
    from psycopg import sql
    # A site's default grants must not expose the private write path (including
    # TRUNCATE, which bypasses row policies). The trigger owner performs all DML.
    grants = db.raw.execute("""
        WITH objects(kind,owner,acl) AS (
            SELECT 'table',relowner,relacl FROM pg_catalog.pg_class WHERE oid='longlong_text_chunks'::regclass
            UNION ALL
            SELECT 'trigger',proowner,proacl FROM pg_catalog.pg_proc WHERE oid='longlong_fold_stream()'::regprocedure
        )
        SELECT DISTINCT kind,a.grantee,pg_catalog.pg_get_userbyid(a.grantee)
        FROM objects, LATERAL pg_catalog.aclexplode(acl) a WHERE a.grantee<>owner
    """).fetchall()
    targets = dict(table=sql.SQL('TABLE longlong_text_chunks'), trigger=sql.SQL('FUNCTION longlong_fold_stream()'))
    for kind, grantee, name in grants:
        role = sql.Identifier(name) if grantee else sql.SQL('PUBLIC')
        db.raw.execute(sql.SQL('REVOKE ALL ON {} FROM {}').format(targets[kind],role))
    # No direct grants on the private fragments. Only the views expose reads.
    db.raw.execute('GRANT SELECT ON longlong_readable_job_ids,longlong_read_chunks,longlong_live_jobs TO PUBLIC')


@contextmanager
def workspace_schema(db):
    from psycopg.pq import TransactionStatus
    schema = db.job_layout(refresh=True).schema
    previous = db.raw.execute("SELECT current_setting('search_path')").fetchone()[0]
    db.raw.execute("SELECT set_config('search_path',quote_ident(%s)||', pg_catalog, pg_temp',true)", (schema,))
    try:
        yield
    finally:
        if db.raw.info.transaction_status != TransactionStatus.INERROR:
            db.raw.execute("SELECT set_config('search_path',%s,true)", (previous,))


def prepare(db, *, optional=False, active=False):
    layout = db.job_layout(refresh=True)
    if active and not (layout.has_view and layout.readable):
        raise ValueError('当前工作区的分块正文视图缺失或无法读取。')
    if layout.has_view or (optional and not layout.can_create):
        return
    db.lock_writer()
    with workspace_schema(db):
        if not db.raw.execute("SELECT to_regclass('longlong_live_jobs')").fetchone()[0]:
            db.raw.execute(PLAIN_VIEW)
    db._layout = None


def storage_version(db):
    from psycopg import sql
    table = sql.Identifier(db.job_layout().schema, 'longlong_schema')
    return db.raw.execute(sql.SQL('SELECT version FROM {}').format(table)).fetchone()[0]


def capability():
    return dict(commit=os.environ.get('LONGLONG_BUILD_COMMIT', ''), textCheckpointStorage=2)


def check_rollout(db, rollback):
    current = capability()
    if not isinstance(rollback, dict) or rollback.get('textCheckpointStorage') != 2:
        raise ValueError('回退镜像尚不支持读取分块正文。')
    commits = (current['commit'], rollback.get('commit'))
    if not all(isinstance(value,str) and re.fullmatch('[0-9a-f]{40}',value) for value in commits):
        raise ValueError('需要现役应用和回退镜像的准确提交。')
    if commits[0] == commits[1]:
        raise ValueError('请核对上一个可回退版本的独立镜像。')
    # Block a third live worker, including one still finishing a pre-upgrade job.
    unknown = db.raw.execute("""
        SELECT EXISTS(SELECT 1 FROM worker_status WHERE heartbeat>extract(epoch FROM now())-60
                      AND version NOT IN (%s,%s)) OR
               EXISTS(SELECT 1 FROM job_leases WHERE expires>extract(epoch FROM now())
                      AND worker_version NOT IN (%s,%s))
    """, commits + commits).fetchone()[0]
    if unknown:
        raise ValueError('仍有其他版本的工作进程在线，请等其退出后再启用。')


def change(db, action):
    db.lock_writer()
    with workspace_schema(db):
        return change_in_schema(db, action)


def change_in_schema(db, action):
    current = db.raw.execute('SELECT version FROM longlong_schema FOR UPDATE').fetchone()[0]
    if current not in (1, 2):
        raise ValueError('共享数据库尚未就绪。')
    prepare(db, active=current == 2)
    folded = 0
    if action == 'enable' and current == 1:
        if db.raw.execute("SELECT relrowsecurity FROM pg_catalog.pg_class WHERE oid='jobs'::regclass").fetchone()[0]:
            raise ValueError('任务表已配置自定义行级策略，继续使用格式 1。')
        from psycopg import sql
        schema = db.job_layout().schema
        db.raw.execute(sql.SQL(INSTALL).format(
            chunks=sql.Identifier(schema,'longlong_text_chunks'),
            jobs_name=sql.Literal(sql.Identifier(schema,'jobs').as_string(db.raw))))
        db.raw.execute(LIVE_VIEW)
        grant_chunk_reads(db)
        db.raw.execute('UPDATE longlong_schema SET version=2')
        current = 2
    elif action == 'disable' and current == 2:
        # Abort if a maintenance role cannot see all rows it needs to fold.
        db.raw.execute("SET LOCAL row_security=off")
        # A single snapshot includes every committed fragment. The normal job update
        # invalidates polls and clears that job's header and fragments atomically.
        folded = db.raw.execute("""
            UPDATE jobs j SET data=(SELECT live.data FROM longlong_live_jobs live WHERE live.id=j.id)
             WHERE j.longlong_streaming
        """).rowcount
        if db.raw.execute('SELECT EXISTS(SELECT 1 FROM longlong_text_chunks)').fetchone()[0]:
            raise ValueError('仍有尚未合回任务的正文，已撤销本次切换。')
        db.raw.execute(PLAIN_VIEW)
        db.raw.execute('DROP TRIGGER longlong_fold_stream ON jobs')
        db.raw.execute('DROP FUNCTION longlong_fold_stream()')
        db.raw.execute('DROP VIEW longlong_read_chunks,longlong_readable_job_ids')
        db.raw.execute('DROP TABLE longlong_text_chunks')
        db.raw.execute('DROP INDEX longlong_single_schema_version')
        db.raw.execute('ALTER TABLE jobs DROP COLUMN longlong_streaming')
        db.raw.execute('UPDATE longlong_schema SET version=1')
        current = 1
    return dict(version=current, folded=folded)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('capability','status','prepare','enable','disable'))
    parser.add_argument('--rollback-capability', help='JSON returned by the actual rollback image')
    args = parser.parse_args()
    action = args.action
    if action == 'capability':
        print(json.dumps(capability()))
        return
    url = database.configured()
    if not url:
        parser.error('需要配置共享 PostgreSQL 工作区。')
    with database.open_connection('.') as db, db:
        if action == 'status':
            value = dict(version=storage_version(db))
        else:
            db.lock_writer()
            if action == 'enable':
                with workspace_schema(db):
                    check_rollout(db, json.loads(args.rollback_capability) if args.rollback_capability else None)
            value = change(db, action)
    print(json.dumps(value))


if __name__ == '__main__':
    main()
