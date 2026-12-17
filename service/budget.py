"""Quote-based generation budgets; no built-in vendor prices or paid calls.

All admission and first-submission decisions use SQLite write transactions so
parallel workers cannot spend the same remaining allowance. ``spent`` is the
sum of known submission quotes, not a provider billing reconciliation.
"""
from timestamps import utc_timestamp
from copy import deepcopy
from decimal import Decimal
from workspace_transactions import begin_write
import job_status
import json
import math



def _number(value, label, *, integer=False, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(label + '需要有限非负数。')
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite or value < 0 or (positive and value == 0):
        raise ValueError(label + ('需要有限正数。' if positive else '需要有限非负数。'))
    if integer and int(value) != value:
        raise ValueError(label + '需要非负整数。')
    return value


def validate_project(project):
    """Validate optional project budget and server-managed spent counters."""
    if project.get('budget') is not None:
        _number(project['budget'], '项目budget')
    if 'spent' in project:
        _number(project['spent'], '项目spent')
    if 'spentUnknown' in project:
        _number(project['spentUnknown'], '项目spentUnknown', integer=True)


def validate_connection(connection):
    """Validate a manually supplied price table without assuming its accuracy."""
    table = connection.get('priceTable')
    if table is None:
        return
    if not isinstance(table, dict) or not isinstance(table.get('entries'), list):
        raise ValueError('priceTable需要包含entries数组的对象。')
    if 'source' in table and (not isinstance(table['source'], str) or not table['source'].strip()):
        raise ValueError('priceTable.source需要非空文字。')
    seen = set()
    for entry in table['entries']:
        if not isinstance(entry, dict):
            raise ValueError('报价项需要JSON对象。')
        if not isinstance(entry.get('kind'), str) or entry['kind'] not in {'image', 'video', 'audio', '*'}:
            raise ValueError('报价kind需要image、video、audio或*。')
        for field in ('model', 'resolution'):
            if not isinstance(entry.get(field, '*'), str) or not entry.get(field, '*').strip():
                raise ValueError('报价' + field + '需要非空文字或*。')
        duration = entry.get('duration', '*')
        if duration != '*':
            _number(duration, '报价duration', positive=True)
        _number(entry.get('cost'), '报价cost')
        key = (entry['kind'], entry.get('model', '*').casefold(),
               entry.get('resolution', '*').casefold(), duration)
        if key in seen:
            raise ValueError('价格表存在重复的模型、分辨率和时长报价。')
        seen.add(key)


def _sum(*values):
    # Avoid 0.1 + 0.2 accidentally crossing a budget of 0.3.
    total = float(sum((Decimal(str(v)) for v in values), Decimal(0)))
    if not math.isfinite(total):
        raise ValueError('累计报价超过可表示范围。')
    return total


def estimate(job):
    """Resolve a frozen request to a known quote or an explicit unknown value."""
    if job['kind'] == 'text':
        return dict(estimatedCost=0, costSource='exempt:text', costDetails=None)
    request = job['request']
    connection = request['provider']
    validate_connection(connection)
    params = request.get('parameters') or {}
    compiled = request.get('compiled') or {}
    kind = job['kind']
    default_model = {'image': 'image-01', 'video': 'MiniMax-H3'}.get(kind) if connection.get('type') == 'minimax' else None
    model = params.get('model') or connection.get(kind + 'Model') or default_model
    resolution = params.get('resolution', '768P') if kind == 'video' and connection.get('type') == 'minimax' else params.get('resolution')
    duration = params.get('duration', compiled.get('duration')) if kind == 'video' else None
    count = params.get('count', 1) if kind == 'image' else 1
    _number(count, '图片count', integer=True, positive=True)
    if duration is not None:
        _number(duration, '任务duration', positive=True)
    details = dict(kind=kind, model=model, resolution=resolution, duration=duration, count=count)
    if connection.get('type') == 'dreamina-cli':
        return dict(estimatedCost=None, costSource='dreamina:pending', costDetails=details)
    table = connection.get('priceTable') or {}
    choices = []
    for index, entry in enumerate(table.get('entries', [])):
        score = 0
        for field in ('kind', 'model', 'resolution', 'duration'):
            expected = entry.get(field, '*')
            actual = details[field]
            if expected == '*':
                continue
            matches = str(expected).casefold() == str(actual).casefold() if field != 'duration' else expected == actual
            if not matches:
                break
            score += 1
        else:
            choices.append((score, -index, entry))
    if not choices:
        return dict(estimatedCost=None, costSource='unknown', costDetails=details)
    entry = max(choices, key=lambda x: (x[0], x[1]))[2]
    cost = float(Decimal(str(entry['cost'])) * Decimal(str(count)))
    if not math.isfinite(cost):
        raise ValueError('本次报价超过可表示范围。')
    details['priceEntry'] = deepcopy(entry)
    return dict(estimatedCost=cost, costSource=table.get('source') or 'unspecified', costDetails=details)


def _read_state(db):
    row = db.execute('SELECT state FROM workspace WHERE id=1').fetchone()
    if row is None:
        raise ValueError('工作区不存在。')
    return json.loads(row['state'])


def _project(state, identifier):
    project = next((p for p in state.get('projects', []) if p['id'] == identifier), None)
    if project is None:
        raise ValueError('项目不存在。')
    validate_project(project)
    return project


def _write_job(db, job, *, insert=False):
    if insert:
        db.execute('INSERT INTO jobs VALUES (?,?)', (job['id'], json.dumps(job, ensure_ascii=False)))
    else:
        db.execute('UPDATE jobs SET data=? WHERE id=?', (json.dumps(job, ensure_ascii=False), job['id']))


def _job(db, identifier):
    row = db.execute('SELECT data FROM jobs WHERE id=?', (identifier,)).fetchone()
    if row is None:
        raise ValueError('任务不存在。')
    return json.loads(row['data'])


def _status(job, value):
    if job.get('status') != value:
        job.setdefault('events', []).append(dict(at=utc_timestamp(), status=value))
    job['status'] = value
    job['updatedAt'] = utc_timestamp()


def _reservation(job):
    if (job.get('status') in {'queued', 'submitting'} and job.get('kind') != 'text'
            and job.get('costSource') != 'dreamina:quote' and not job.get('budgetChargedAt')
            and not job.get('remoteId') and not job.get('result')):
        return job.get('estimatedCost') or 0
    return 0


def _reserved(db, project_id, *, before_id=None):
    sql = ("SELECT data FROM jobs WHERE json_extract(data,'$.status') IN ('queued','submitting') "
           "AND json_extract(data,'$.projectId')=?")
    args = [project_id]
    if before_id is not None:
        # before_submit has read this job under the same write lock.
        sql += " AND rowid < (SELECT rowid FROM jobs WHERE id=?)"
        args.append(before_id)
    total = 0
    for row in db.execute(sql + ' ORDER BY rowid', args):
        total = _sum(total, _reservation(json.loads(row['data'])))
    return total


def direct_submission(job):
    request = job['request']
    return request.get('submitDirectly') is True or request.get('submitVideoDirectly') is True


def _gate(project, job, reserved):
    job['budgetSnapshot']=dict(budget=project.get('budget'),spent=project.get('spent',0),spentUnknown=project.get('spentUnknown',0),reserved=reserved,checkedAt=utc_timestamp())
    if job['kind'] == 'text' or job.get('budgetConfirmation'):
        return None
    if job.get('costSource') == 'dreamina:pending':
        return None  # The worker can quote the saved Dreamina draft without generating.
    direct = direct_submission(job)
    if job.get('costSource') == 'dreamina:quote':
        return None if direct else 'dreamina_credits'
    if job.get('estimatedCost') is None:
        return None if direct else 'unknown_price'
    if project.get('budget') is not None and _sum(project.get('spent', 0), reserved, job['estimatedCost']) > project['budget']:
        return 'over_budget'
    return None


RESET_FIELDS = ('budgetConfirmation', 'budgetChargedAt', 'budgetChargedCost', 'budgetGate', 'dreaminaPlan')
DIRECT_BUDGET_ERROR = '项目预算不足，生成未开始。请联系管理员调整预算。'


def preview_jobs(store,jobs):
    """Compute the same batch admission decisions without reserving or submitting."""
    with store.connect() as db:
        db.execute('BEGIN')
        state=_read_state(db);reserved={}
        for job in jobs:
            project=_project(state,job['projectId'])
            if project['id'] not in reserved:reserved[project['id']]=_reserved(db,project['id'])
            job.update(estimate(job));gate=_gate(project,job,reserved[project['id']])
            blocked = gate == 'over_budget' and direct_submission(job)
            job.update(status='failed' if blocked else 'needs_confirm' if gate else 'queued',budgetGate=gate,preview=True)
            if blocked:
                job['error'] = DIRECT_BUDGET_ERROR
            if not gate and job['kind']!='text' and job['estimatedCost'] is not None:
                reserved[project['id']]=_sum(reserved[project['id']],job['estimatedCost'])
    return jobs


def _replacement_id(original):
    """The job that already replaced ``original``, rechecked inside the insert transaction."""
    if original.get('supersededBy'):
        return original['supersededBy']
    if job_status.phase(original).get('exit') != 'retry':
        raise ValueError('原任务状态已变化，请刷新生成记录。')
    return None


def register_jobs(store, jobs, *, replaces=None):
    """Quote and insert an entire batch atomically, reserving queued costs."""
    with store.connect() as db:
        begin_write(db)
        original = _job(db, replaces) if replaces else None
        if original:
            replacement_id = _replacement_id(original)
            if replacement_id:
                return [_job(db, replacement_id)]
        state = _read_state(db)
        reservations = {}
        for job in jobs:
            project = _project(state, job['projectId'])
            for field in RESET_FIELDS:
                job.pop(field, None)
            job.update(estimate(job))
            project_id = project['id']
            if project_id not in reservations:
                reservations[project_id] = _reserved(db, project_id)
            gate = _gate(project, job, reservations[project_id])
            if gate == 'over_budget' and direct_submission(job):
                raise ValueError(DIRECT_BUDGET_ERROR)
            if gate:
                job['budgetGate'] = gate
            _status(job, 'needs_confirm' if gate else 'queued')
            _write_job(db, job, insert=True)
            reservations[project_id] = _sum(reservations[project_id], _reservation(job))
        if original:
            original.update(supersededBy=jobs[0]['id'], updatedAt=utc_timestamp())
            _write_job(db, original)
    return jobs


def before_submit(store, identifier):
    """Recheck limits and book a first generation attempt exactly once.

    Return False without network work when the queued request needs approval.
    Unknown prices increment ``spentUnknown``. Direct submissions
    do not wait for a second click, but known costs still honor the project cap.
    """
    with store.connect() as db:
        begin_write(db)
        job = _job(db, identifier)
        if job['status'] != 'queued':
            return False
        if job['kind'] == 'text' or job.get('budgetChargedAt') or job.get('remoteId') or job.get('result'):
            return True
        state = _read_state(db)
        project = _project(state, job['projectId'])
        # Jobs created before the budget module are quoted before first submit.
        if 'estimatedCost' not in job:
            job.update(estimate(job))
        gate = _gate(project, job, _reserved(db, project['id'], before_id=identifier))
        if gate:
            job['budgetGate'] = gate
            if gate == 'over_budget' and direct_submission(job):
                job['error'] = DIRECT_BUDGET_ERROR
                _status(job, 'failed')
            else:
                _status(job, 'needs_confirm')
            _write_job(db, job)
            return False
        if direct_submission(job):
            job.pop('budgetGate', None)
        cost = job['estimatedCost']
        if job.get('costSource') == 'dreamina:quote':
            # Dreamina credits belong to the chosen external account.
            return True
        project.setdefault('spent', 0)
        project.setdefault('spentUnknown', 0)
        if cost is None:
            project['spentUnknown'] += 1
        else:
            project['spent'] = _sum(project['spent'], cost)
        job.update(budgetChargedAt=utc_timestamp(), budgetChargedCost=cost, updatedAt=utc_timestamp())
        _write_job(db, job)
        # Accounting is server-owned and protected by save_state's transaction.
        # It must not invalidate a user's unchanged content revision mid-edit.
        db.execute('UPDATE workspace SET state=? WHERE id=1',
                   (json.dumps(state, ensure_ascii=False),))
        return True


def confirm(store, identifier):
    """Approve one pending quote; repeated approval never queues it twice."""
    with store.connect() as db:
        begin_write(db)
        job = _job(db, identifier)
        if job.get('supersededBy'):
            raise ValueError('这条任务已有重新生成的记录，请查看新任务。')
        if job.get('budgetConfirmation'):
            return job
        if not job_status.allows(job, 'confirm'):
            raise ValueError('此任务不在needs_confirm状态，无需确认报价。')
        job['budgetConfirmation'] = dict(at=utc_timestamp(), reason=job.get('budgetGate', 'unknown_price'),
                                         estimatedCost=job.get('estimatedCost'), costSource=job.get('costSource', 'unknown'))
        _status(job, 'queued')
        _write_job(db, job)
        return job


def protect_spent(previous, state, db):
    """Keep backend counters when an older frontend submits a state snapshot."""
    old = {p['id']: p for p in previous.get('projects', [])}
    # The caller holds its workspace write transaction. Use its latest row so
    # a separately supplied stale previous snapshot cannot erase new charges.
    latest = _read_state(db)
    old.update({p['id']: p for p in latest.get('projects', [])})
    copy_spent(old, state)


def copy_spent(old, state):
    for project in state.get('projects', []):
        source = old.get(project['id'], {})
        project['spent'] = source.get('spent', 0)
        project['spentUnknown'] = source.get('spentUnknown', 0)
