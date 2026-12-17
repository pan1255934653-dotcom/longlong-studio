"""PostgreSQL job ownership across rolling worker versions.

Leases never imply an external request can safely be submitted again. Expired
owners are fenced before the existing recovery rules examine their receipts.
"""
import workspace_runtime
from contextlib import contextmanager
from functools import wraps
import os
import logging
import threading
import time
from uuid import uuid4

import database


OWNER = uuid4().hex
CONTEXT = threading.local()
LEASE_SECONDS = 60
HEALTHY = threading.Event()


class LostLease(Exception):
    pass


@contextmanager
def connection():
    with database.open_connection(workspace_runtime.store.DATA) as db, db:
        yield db


def initialize(db):
    db.lock_writer()
    db.raw.execute('''CREATE TABLE IF NOT EXISTS job_leases(
      job_id text PRIMARY KEY, owner text NOT NULL, expires double precision NOT NULL,
      worker_version text NOT NULL, provider_id text NOT NULL, workflow_id text NOT NULL)''')
    db.raw.execute('CREATE INDEX IF NOT EXISTS job_leases_owner ON job_leases(owner)')
    db.raw.execute('CREATE TABLE IF NOT EXISTS login_attempts(address text NOT NULL,attempted double precision NOT NULL)')
    db.raw.execute('CREATE INDEX IF NOT EXISTS login_attempts_time ON login_attempts(attempted)')
    db.raw.execute('''CREATE TABLE IF NOT EXISTS worker_status(
      owner text PRIMARY KEY, version text NOT NULL, heartbeat double precision NOT NULL,
      accepting boolean NOT NULL, active bigint NOT NULL)''')


def report(accepting=True):
    with connection() as db:
        db.raw.execute('''INSERT INTO worker_status VALUES(%s,%s,%s,%s,
          (SELECT count(*) FROM job_leases WHERE owner=%s)) ON CONFLICT(owner)
          DO UPDATE SET heartbeat=EXCLUDED.heartbeat,accepting=EXCLUDED.accepting,active=EXCLUDED.active''',
          (OWNER,os.environ.get('LONGLONG_BUILD_COMMIT','development'),time.time(),accepting,OWNER))
    HEALTHY.set()


def healthy():
    return not database.configured() or HEALTHY.is_set()


def execution(function):
    @wraps(function)
    def run(identifier):
        if not database.configured():return function(identifier)
        CONTEXT.job = identifier
        try:return function(identifier)
        finally:CONTEXT.job = None
    return run


def fence(db):
    identifier = getattr(CONTEXT,'job',None)
    if identifier and getattr(db,'dialect',None)=='postgres':
        row=db.raw.execute('SELECT owner FROM job_leases WHERE job_id=%s FOR SHARE',(identifier,)).fetchone()
        if not row or row[0] != OWNER:raise LostLease('任务已交由新的执行进程管理，旧进程停止写入。')


def check():
    if getattr(CONTEXT,'job',None):
        with connection() as db:fence(db)


class SchedulerProbe:
    """One autocommit connection per scheduler. Idle checks hold no snapshot or lease."""

    def __init__(self):
        self.connection = None
        self.url = None
        self.unavailable = False

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def needs_pass(self):
        url = database.configured()
        if url != self.url:
            self.close()
            self.url = url
        if not url:
            return True
        import psycopg
        try:
            if self.connection is None:
                self.connection = database.Connection(url)
                self.connection.raw.autocommit = True
            active = self.connection.raw.execute("""
                SELECT EXISTS (SELECT 1 FROM job_leases)
                    OR EXISTS (SELECT 1 FROM jobs WHERE json_extract(data, '$.status')='queued')
            """).fetchone()[0]
        except psycopg.OperationalError:
            self.close()
            if not self.unavailable:
                logging.getLogger(__name__).warning('调度器暂时无法读取队列，将重新连接。')
                self.unavailable = True
            return False
        self.unavailable = False
        return active


def running_ids():
    if not database.configured():return None
    with connection() as db:
        return [row[0] for row in db.raw.execute('SELECT job_id FROM job_leases JOIN jobs ON jobs.id=job_leases.job_id')]


def protected(identifier):
    if not database.configured():return False
    with connection() as db:
        return db.raw.execute('SELECT 1 FROM job_leases WHERE job_id=%s',(identifier,)).fetchone() is not None


def claim(job):
    if not database.configured():return True
    if not HEALTHY.is_set():return False
    workflow=job['request'].get('workflow') or {}
    with connection() as db:
        db.lock_writer()
        result=db.raw.execute('''INSERT INTO job_leases VALUES(%s,%s,%s,%s,%s,%s)
          ON CONFLICT(job_id) DO NOTHING RETURNING job_id''',
          (job['id'],OWNER,time.time()+LEASE_SECONDS,os.environ.get('LONGLONG_BUILD_COMMIT','development'),job['providerId'],workflow.get('id') or workflow.get('workflowId') or ''))
        return result.fetchone() is not None


def release(identifier):
    if database.configured():
        with connection() as db:
            db.raw.execute('DELETE FROM job_leases WHERE job_id=%s AND owner=%s',(identifier,OWNER))


def reap():
    if not database.configured():return []
    with connection() as db:
        db.lock_writer()
        rows=db.raw.execute('DELETE FROM job_leases WHERE expires<%s OR NOT EXISTS(SELECT 1 FROM jobs WHERE jobs.id=job_leases.job_id) RETURNING job_id',(time.time(),))
        identifiers=[row[0] for row in rows]
        return [identifier for identifier in identifiers if db.raw.execute('SELECT 1 FROM jobs WHERE id=%s',(identifier,)).fetchone()]


def heartbeat(stop, drain):
    """Separate from scheduler/file locks so long providers keep their ownership."""
    while not stop.wait(5):
        try:
            with connection() as db:
                db.raw.execute('UPDATE job_leases SET expires=%s WHERE owner=%s',(time.time()+LEASE_SECONDS,OWNER))
            report(not drain.is_set())
        except Exception:
            # Never claim more work on a failed heartbeat. The scheduler's next
            # database operation also fails; fencing protects old completions.
            HEALTHY.clear()
