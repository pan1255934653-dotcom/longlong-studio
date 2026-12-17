"""Bind HTTP mutations to a session without changing the identity of queued jobs."""
from contextlib import contextmanager
from threading import local


http_write = local()


def require_current_write(db):
    import work_queue
    work_queue.fence(db)
    request = getattr(http_write, 'request', None)
    if request is not None:
        access, handler, path = request
        access.require_write(db, handler, path)
        import project_access
        project_access.check_bound(db, handler)


def begin_write(db):
    """Check identity after taking the lock, including idempotent no-write returns."""
    db.execute('BEGIN IMMEDIATE')
    require_current_write(db)


@contextmanager
def transaction(db):
    with db:
        yield db
        if db.in_transaction:
            require_current_write(db)
