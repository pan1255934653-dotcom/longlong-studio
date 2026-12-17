"""SQLite's local interface and PostgreSQL's shared transactional workspace.

Application SQL keeps positional values and raw JSON text. This small adapter
handles placeholders, the known upsert tables and insertion order; PostgreSQL
schema/triggers are explicit rather than emulating SQLite migrations.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import sqlite3
from typing import NamedTuple


TABLES = {
    'workspace': (('id','revision','state'), ('id',)),
    'media': (('id','name','mime','size','sha256','file'), ('id',)),
    'configuration': (('category','id','data'), ('category','id')),
    'jobs': (('id','data'), ('id',)),
    'response_versions': (('resource','instance','version'), ('resource',)),
    'job_changes': (('id','version','deleted'), ('id',)),
    'media_info': (('id','data'), ('id',)),
    'face_checks': (('media_id','sha256','detector','data'), ('media_id',)),
    'media_deletions': (('file',), ('file',)),
    'users': (('id','username','display_name','role','password_hash','disabled'), ('id',)),
    'sessions': (('token_hash','user_id','expires'), ('token_hash',)),
}
WRITE_LOCK = 4071682705001
JOB_RELATION = re.compile(r'\b(FROM|JOIN)(\s+)jobs\b', re.I)
JOB_LAYOUT = """
    SELECT n.nspname, v.relkind='v' AND 'security_invoker=true'=ANY(v.reloptions), pg_catalog.has_table_privilege(v.oid,'SELECT'),
           pg_catalog.has_schema_privilege(n.oid,'CREATE'),
           EXISTS(SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid=j.oid
                  AND a.attname='longlong_streaming' AND NOT a.attisdropped)
    FROM pg_catalog.pg_class j JOIN pg_catalog.pg_namespace n ON n.oid=j.relnamespace
    LEFT JOIN pg_catalog.pg_class v ON v.relnamespace=j.relnamespace AND v.relname='longlong_live_jobs'
    WHERE j.oid=pg_catalog.to_regclass('jobs')
"""


class JobLayout(NamedTuple):
    schema: str
    has_view: bool
    readable: bool
    can_create: bool
    journal: bool


def job_reads(query, relation):
    pattern = JOB_RELATION.pattern + r'|\bjobs\.'
    return re.sub(pattern, lambda m: m[1] + m[2] + relation if m[1] else relation + '.', query, flags=re.I)


def configured():
    filename = os.environ.get('LONGLONG_DATABASE_URL_FILE')
    if 'LONGLONG_DATABASE_URL_FILE' in os.environ:
        if not filename:raise ValueError('共享数据库连接文件尚未配置。')
        value=Path(filename).read_text().strip()
        if not value:raise ValueError('共享数据库连接文件为空，拒绝切回旧数据库。')
        return value
    return os.environ.get('LONGLONG_DATABASE_URL', '')


class Row:
    """Match sqlite3.Row's indexed and named access without exposing rowid."""
    def __init__(self, names, values):
        self.names = tuple(names)
        self.values = tuple(values)
    def keys(self):return self.names
    def __getitem__(self, key):return self.values[key if isinstance(key,int) else self.names.index(key)]
    def __iter__(self):return iter(self.values)
    def __len__(self):return len(self.values)


def row_factory(cursor):
    names = [column.name for column in cursor.description or []]
    indices = [i for i,name in enumerate(names) if name != 'rowid']
    return lambda values: Row([names[i] for i in indices],[values[i] for i in indices])


def bind(sql, parameters, *, live_jobs=None):
    parts = re.split(r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\")", sql)
    values = []
    offset = 0
    relation = live_jobs.replace('%','%%') if live_jobs and parameters else live_jobs
    for index in range(0,len(parts),2):
        piece = parts[index]
        if parameters:piece = piece.replace('%','%%')
        def parameter(match):
            nonlocal offset
            number = match.group(1)
            position = int(number)-1 if number else offset
            if not number:offset += 1
            values.append(parameters[position])
            return '%s'
        piece = re.sub(r'\?(\d*)',parameter,piece)
        parts[index] = job_reads(piece, relation) if relation else piece
    # psycopg interprets percent placeholders inside quoted SQL too.
    if parameters:
        for index in range(1,len(parts),2):parts[index]=parts[index].replace('%','%%')
    return ''.join(parts),tuple(values)


def translate(sql):
    sql = re.sub(r'\s+INDEXED BY\s+[A-Za-z_]\w*','',sql,flags=re.I)
    insert = re.match(r'\s*INSERT(?: OR (IGNORE|REPLACE))? INTO (\w+)\s*(?=VALUES|SELECT|\()',sql,re.I)
    if insert:
        mode,table = insert.groups();columns,primary = TABLES[table]
        prefix = 'INSERT INTO ' + table
        rest = sql[insert.end():]
        if not rest.startswith('('):prefix += '('+','.join(columns)+') '
        sql = prefix + rest
        if mode == 'IGNORE':sql += ' ON CONFLICT DO NOTHING'
        elif mode == 'REPLACE':
            updates = [column+'=EXCLUDED.'+column for column in columns if column not in primary]
            sql += ' ON CONFLICT('+','.join(primary)+') DO ' + ('UPDATE SET '+','.join(updates) if updates else 'NOTHING')
    if re.match(r'\s*CREATE TABLE',sql,re.I):
        sql = re.sub(r'\bINTEGER\b','BIGINT',sql,flags=re.I)
        sql = re.sub(r'\bREAL\b','DOUBLE PRECISION',sql,flags=re.I)
        sql = sql.rstrip().removesuffix(')') + ',rowid BIGSERIAL UNIQUE)'
    return sql


class Connection:
    dialect = 'postgres'
    def __init__(self, url):
        import psycopg
        self.raw = psycopg.connect(url, row_factory=row_factory, connect_timeout=10)
        self._layout = None
        self.write_locked = False

    @property
    def in_transaction(self):
        from psycopg.pq import TransactionStatus
        return self.raw.info.transaction_status != TransactionStatus.IDLE

    def job_layout(self, *, refresh=False):
        if refresh or self._layout is None:
            row = self.raw.execute(JOB_LAYOUT).fetchone()
            if not row:
                raise ValueError('共享任务表尚未准备。')
            self._layout = JobLayout(*row)
        return self._layout

    def job_view(self):
        from psycopg.sql import Identifier
        layout = self.job_layout()
        if layout.has_view and layout.readable:
            return Identifier(layout.schema, 'longlong_live_jobs').as_string(self.raw)
        if layout.journal:
            raise ValueError('当前工作区的分块正文视图缺失或无法读取。')
        return None

    def execute(self, sql, parameters=(), *, physical_jobs=False):
        import psycopg
        try:
            upper = sql.strip().upper()
            if upper.startswith(('SET ', 'RESET ', 'DISCARD ')):
                self._layout = None
            if upper.startswith('PRAGMA '):
                if upper == 'PRAGMA JOURNAL_MODE=WAL':return self.raw.execute("SELECT 'wal'")
                raise ValueError('SQLite maintenance SQL is unavailable on PostgreSQL')
            if upper in {'BEGIN','BEGIN IMMEDIATE'}:
                if upper == 'BEGIN':
                    self.raw.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                else:self.lock_writer()
                return self.raw.cursor()
            if re.match(r'\s*(INSERT|UPDATE|DELETE|CREATE|ALTER|DROP)',sql,re.I):self.lock_writer()
            live_jobs = self.job_view() if not physical_jobs and upper.startswith('SELECT') and JOB_RELATION.search(sql) else None
            sql,arguments = bind(translate(sql),parameters,live_jobs=live_jobs)
            return self.raw.execute(sql,arguments or None)
        except psycopg.IntegrityError as error:
            raise sqlite3.IntegrityError('共享数据库约束校验失败。') from error
        except psycopg.Error as error:
            raise sqlite3.DatabaseError('共享数据库操作失败。') from error

    def lock_writer(self):
        if not self.write_locked:
            self.raw.execute("SELECT pg_advisory_xact_lock(%s), set_config('longlong.text_storage','2',true)",(WRITE_LOCK,))
            self.write_locked = True

    def executemany(self, sql, rows):
        result=None
        for values in rows:result=self.execute(sql,values)
        return result
    def commit(self):self.raw.commit();self.write_locked=False;self._layout=None
    def rollback(self):self.raw.rollback();self.write_locked=False;self._layout=None
    def close(self):self.raw.close()
    def __enter__(self):return self
    def __exit__(self,kind,error,traceback):
        if kind:self.rollback()
        else:self.commit()


@contextmanager
def open_connection(directory):
    url = configured()
    connection = Connection(url) if url else sqlite3.connect(Path(directory)/'workspace.sqlite',timeout=15)
    if not url:connection.row_factory=sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def ordered_job_rows(db):
    """Iterate one backup snapshot without buffering a whole PostgreSQL result in libpq."""
    sql = 'SELECT data FROM jobs ORDER BY rowid DESC'
    if getattr(db, 'dialect', None) == 'postgres':
        with db.raw.cursor(name='longlong_backup_jobs') as rows:
            rows.itersize = 1
            relation = db.job_view()
            rows.execute(job_reads(sql, relation) if relation else sql)
            yield from rows
    else:
        yield from db.execute(sql)


def postgres_functions(connection):
    # Scalar extraction intentionally returns SQLite-compatible boolean strings.
    # Application predicates cast/compare explicitly so PostgreSQL never needs
    # SQLite's implicit TEXT/INTEGER coercions.
    connection.lock_writer()
    connection.raw.execute('''
        CREATE OR REPLACE FUNCTION json_extract(raw text, path text) RETURNS text
        LANGUAGE sql IMMUTABLE STRICT AS $$
          SELECT CASE WHEN value='true'::jsonb THEN '1' WHEN value='false'::jsonb THEN '0'
            ELSE value #>> '{}' END
          FROM (SELECT jsonb_extract_path(raw::jsonb,VARIADIC string_to_array(substring(path FROM 3),'.')) value) source
        $$;
        CREATE OR REPLACE FUNCTION json_array_length(raw text, path text) RETURNS integer
        LANGUAGE sql IMMUTABLE STRICT AS $$
          SELECT CASE WHEN value IS NULL THEN NULL WHEN jsonb_typeof(value)='array'
            THEN jsonb_array_length(value) ELSE 0 END
          FROM (SELECT jsonb_extract_path(raw::jsonb,VARIADIC string_to_array(substring(path FROM 3),'.')) value) source
        $$;
    ''')


def postgres_triggers(connection):
    connection.raw.execute('''
        CREATE OR REPLACE FUNCTION longlong_poll_changed() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE resource_name text; current_version bigint; identifier text;
        BEGIN
          resource_name := CASE WHEN TG_TABLE_NAME='jobs' THEN 'jobs' ELSE 'state' END;
          UPDATE response_versions SET version=version+1 WHERE resource=resource_name RETURNING version INTO current_version;
          IF TG_TABLE_NAME='jobs' THEN
            identifier := CASE WHEN TG_OP='DELETE' THEN OLD.id ELSE NEW.id END;
            INSERT INTO job_changes(id,version,deleted) VALUES(identifier,current_version,CASE WHEN TG_OP='DELETE' THEN 1 ELSE 0 END)
            ON CONFLICT(id) DO UPDATE SET version=EXCLUDED.version,deleted=EXCLUDED.deleted;
          END IF;
          RETURN NULL;
        END $$;
    ''')
    for table in ('workspace','media','jobs'):
        connection.raw.execute(f'DROP TRIGGER IF EXISTS poll_{table} ON {table}')
        connection.raw.execute(f'CREATE TRIGGER poll_{table} AFTER INSERT OR UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION longlong_poll_changed()')
