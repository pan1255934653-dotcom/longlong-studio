"""Find registered media IDs in current and historical workspace JSON."""
import json
import re
from threading import Lock
from urllib.parse import unquote


_MEDIA_PATH = re.compile(r'''/media/([^/?#\s"'<>]+)''')


def media_references(value, identifiers):
    """Include historical versions, recycle bins and frozen job inputs/outputs."""
    found = set()
    def visit(node):
        if isinstance(node, dict):
            for item in node.values():
                visit(item)
        elif isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, str):
            if node in identifiers:
                found.add(node)
            decoded = unquote(node) if '%' in node else node
            if '/media/' in decoded:
                found.update(key for key in _MEDIA_PATH.findall(decoded) if key in identifiers)

    if identifiers:
        visit(value)
    return found


# Cache reference facts, not access decisions. Each request applies its current
# project ownership and sharing settings and current configuration to these IDs.
_job_lock = Lock()
_job_snapshot = None


def job_media_references(db, identifiers):
    global _job_snapshot
    revision_sql = "SELECT instance,version FROM response_versions WHERE resource='jobs'"
    revision = tuple(db.execute(revision_sql).fetchone())
    inventory = frozenset(identifiers)
    publish = not getattr(db, 'total_changes', 0)
    if getattr(db, 'dialect', None) == 'postgres':
        publish = not db.write_locked and db.raw.execute('SELECT pg_current_xact_id_if_assigned() IS NULL').fetchone()[0]
    # Keep only the most recent bounded snapshot. A transaction with its own
    # writes must never publish an index for a revision that might roll back.
    with _job_lock:
        last = _job_snapshot if publish else None
    if last and (last[0][0] != revision[0] or last[0][1] > revision[1] or last[1] != inventory):
        last = None
    if last and last[0] == revision:
        return last[3]
    if last:
        by_job = last[2].copy()
        rows = db.execute("""SELECT c.id,j.data FROM job_changes c LEFT JOIN jobs j ON j.id=c.id
                             WHERE c.version>?""", (last[0][1],))
    else:
        by_job = {}
        rows = db.execute('SELECT id,data FROM jobs')
    for identifier, raw in rows:
        by_job.pop(identifier, None)
        if raw is not None:
            job = json.loads(raw)
            refs = media_references(job, identifiers)
            if refs:
                by_job[identifier] = (job.get('projectId'), refs)
    observed = tuple(db.execute(revision_sql).fetchone())
    if last and (observed[0] != revision[0] or observed[1] < revision[1]):
        # A database replacement between two READ COMMITTED statements may
        # reset the change log. Derive this response from one complete SELECT.
        groups = {}
        for row in db.execute('SELECT data FROM jobs'):
            job = json.loads(row[0])
            groups.setdefault(job.get('projectId'), set()).update(media_references(job, identifiers))
        return groups
    groups = {}
    for project_id, refs in by_job.values():
        groups.setdefault(project_id, set()).update(refs)
    if (publish and len(inventory) <= 32768 and len(by_job) <= 32768
            and sum(len(refs) for _, refs in by_job.values()) <= 65536
            and observed == revision):
        with _job_lock:
            _job_snapshot = revision, inventory, by_job, groups
    return groups
