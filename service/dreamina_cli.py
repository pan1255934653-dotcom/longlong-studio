"""Dreamina Canvas CLI accounts and resumable video jobs on local machines."""
import workspace_media
import workspace_runtime
import provider_inputs
import job_errors
from dreamina_profiles import IDENTITY, PROFILE_ID, TYPE
from functools import lru_cache
import hashlib
import http.client
import json
from pathlib import Path
import re
import shutil
import subprocess
import stat
import sys
import media_publication
from time import monotonic
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid5


DEFAULT_MODEL = 'seedance_pro_fast'
MODEL_LABELS = {
    'seedance_pro_fast': 'Seedance 1.0 Pro Fast',
    'seedance_2.0': 'Seedance 2.0',
    'seedance_2.0_fast': 'Seedance 2.0 Fast',
    'seedance_2.0_mini': 'Seedance 2.0 Mini',
    'seedance_2.5': 'Seedance 2.5',
    'seedance_2.5_flash': 'Seedance 2.5 Flash',
    'gemini_omni_1.1_flash': 'Gemini Omni 1.1 Flash',
    'happyhorse_1.1': 'HappyHorse 1.1',
    'wan_3.0': 'Wan 3.0',
}
NAMESPACE = UUID('92db97dc-8e69-4e62-a973-234d8714ac67')
MODEL_ID = re.compile(r'[a-zA-Z0-9_.-]{1,100}')
SPLIT_CATALOG_CACHE_SECONDS = 180


def executable():
    return None  # The public build does not discover local account profiles.


def profile(identifier):
    if not isinstance(identifier, str) or not PROFILE_ID.fullmatch(identifier):
        raise ValueError('Dreamina 账号编号格式不正确。')
    return 'longlong-dreamina-' + identifier


def configure(connection):
    profile(connection['id'])
    model = connection.get('videoModel') or DEFAULT_MODEL
    if not isinstance(model, str) or not MODEL_ID.fullmatch(model):
        raise ValueError('Dreamina 模型名称格式不正确。')
    identity = connection.get('dreaminaIdentity')
    if not isinstance(identity, str) or not IDENTITY.fullmatch(identity):
        raise ValueError('请先在 Dreamina 页面授权此账号。')
    connection.update(videoModel=model, concurrency=1)
    for field in ('baseUrl', 'keyEnv', 'priceTable', 'keyConfigured'):
        connection.pop(field, None)


class CLIError(ValueError):
    def __init__(self, error):
        code = error.get('serviceCode') or error.get('code')
        self.code = str(code) if code else ''
        self.kind = str(error.get('class', ''))
        self.retryable = error.get('retryable') is True
        self.action = error.get('requiredAction')
        # Read the message only to select a local explanation. Never expose the
        # provider's raw payload, filenames, access material or prompts.
        reason = ' '.join(str(error.get(key, '')) for key in ('reason', 'message', 'code')).lower()
        self.insufficient = any(word in reason for word in ('insufficient credits', 'not enough credits', 'credit balance', '积分不足', '点数不足', '點數不足'))
        self.auth_required = self.action in ('login', 'reauthorize') or self.kind in ('auth', 'authentication', 'auth_required') or 'login_required' in reason
        self.upgrade_required = 'member' in reason or 'vip' in reason or '订阅' in reason
        if self.code == 'cli.login_expired':
            message = '授权链接已过期，请重新打开官方授权页。'
        elif self.auth_required:
            message = '请在 AI 服务中重新授权原 Dreamina 账号。'
        elif self.insufficient:
            message = 'Dreamina 账号点数不足。可以切换已授权的账号，再发起生成。'
        elif self.upgrade_required:
            message = '当前 Dreamina 账号没有所选模型或分辨率的会员权限。'
        else:
            message = 'Dreamina 未能完成本次操作。'
        if re.fullmatch(r'[A-Za-z0-9_.-]{1,60}', self.code):
            message += f'（{self.code}）'
        super().__init__(message)


def retryable_poll_error(error):
    """Only retry read-only observation; never use this to replay node run."""
    if isinstance(error, CLIError):
        if (error.insufficient or error.auth_required or error.upgrade_required or error.code == 'cli.login_expired'
                or error.action not in (None, '', 'retry')
                or error.kind in {'auth', 'authentication', 'auth_required', 'permission_denied',
                                  'invalid_input', 'invalid_response', 'policy', 'upgrade_required'}):
            return False
        # Codes 1 and 40008 have interrupted status lookup for accepted jobs
        # which subsequently completed, without retryable metadata. Retry only
        # observation within the existing deadline, after the exclusions above.
        return error.retryable or error.code in {'1', '40008'}
    if isinstance(error, HTTPError):
        return error.code == 429 or 500 <= error.code < 600
    return isinstance(error, (TimeoutError, ConnectionError, URLError, http.client.RemoteDisconnected))


def invoke(identifier, *args, timeout=35):
    command = executable()
    if not command:
        raise ValueError('运行龙龙AI的设备未安装 Dreamina Canvas CLI，请更新到包含 CLI 的版本。')
    # The local runtime user's home is in its existing persistent /data volume.
    # API and worker containers (including replacement releases) share it.
    # The volume shadows image-layer directories, so create it as the runtime user.
    if sys.platform == 'linux':
        Path.home().mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [command, *args, '--profile', profile(identifier), '--format', 'json', '--non-interactive'],
            capture_output=True, timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError('Dreamina CLI 等待超时。') from None
    for output in (proc.stdout, proc.stderr):
        try:
            payload = json.loads(output)
        except (ValueError, UnicodeError):
            continue
        if isinstance(payload, dict):
            if proc.returncode == 0 and payload.get('ok') and isinstance(payload.get('data'), dict):
                return payload['data']
            if isinstance(payload.get('error'), dict):
                raise CLIError(payload['error'])
    raise job_errors.OutputParseError('Dreamina CLI 没有返回可读取的结果。')


def account(identifier):
    if not invoke(identifier, 'auth', 'status').get('loggedIn'):
        raise ValueError('请先授权这个 Dreamina 账号。')
    data = invoke(identifier, 'auth', 'account')
    uid = data.get('userId')
    if not isinstance(uid, (str, int)) or not uid:
        raise job_errors.OutputParseError('Dreamina 没有返回账号身份。')
    return hashlib.sha256(str(uid).encode()).hexdigest(), data.get('isVip')


def verify(connection):
    identity, membership = account(connection['id'])
    if identity != connection['dreaminaIdentity']:
        raise ValueError('此连接的登录账号已变化。请重新授权原账号，或把新账号添加为另一条连接。')
    return membership


def models(identifier, *, timeout=35):
    rows = invoke(identifier, 'model', 'list', '--type', 'video', timeout=timeout).get('items')
    if not isinstance(rows, list):
        raise job_errors.OutputParseError('Dreamina 视频模型列表格式异常。')
    return rows


@lru_cache(maxsize=128)
def _split_catalog_limits(identifier, model, _cache_window):
    """Cache successful catalog lookups per account and model."""
    rows = models(identifier, timeout=3)
    entry = next((row for row in rows if isinstance(row, dict) and row.get('model') == model), {})
    modes = entry.get('modes', [])
    if not isinstance(modes, list):
        return ()
    limits = []
    for spec in modes:
        if not isinstance(spec, dict):
            continue
        flags = spec.get('flags', [])
        if not isinstance(flags, list):
            continue
        limit = next((flag for flag in flags
                      if isinstance(flag, dict) and flag.get('flag') == '--duration'), {})
        least, most = limit.get('min', 1), limit.get('max', 120)
        values = limit.get('values')
        if values is None:
            values = []
        if not isinstance(values, list):
            continue
        allowed = None
        if type(least) is int and type(most) is int and (values or 'max' in limit):
            allowed = frozenset(n for n in range(max(1, least), min(120, most) + 1)
                                if not values or n in values)
        limits.append((spec.get('name'), allowed))
    return tuple(limits)


def split_allowed_seconds(identifier, model, mode=None):
    """Whole-second tiers for splitting, with the mainline's reference mode as default."""
    if not isinstance(model, str) or not model:
        return None
    try:
        limits = _split_catalog_limits(identifier, model, int(monotonic() // SPLIT_CATALOG_CACHE_SECONDS))
    except (OSError, ValueError):
        limits = ()
    preferred_mode = mode or 'm2v'
    selected = [allowed for name, allowed in limits if name == preferred_mode]
    if not selected:
        selected = [allowed for _, allowed in limits]
    bounded = [allowed for allowed in selected if allowed is not None]
    if bounded:
        return tuple(sorted(frozenset.intersection(*bounded))) or None
    if re.fullmatch(r'seedance_2\.\d+(?:_[a-z0-9]+)*', model, re.I):
        return tuple(range(1, 31))
    return None


def split_max_seconds(identifier, model, mode=None):
    allowed = split_allowed_seconds(identifier, model, mode)
    return max(allowed) if allowed else None


def account_info(connection):
    membership = verify(connection)
    rows = models(connection['id'])
    options = model_options(connection['id'], rows)
    resolutions = {}
    for row in rows:
        if not isinstance(row, dict) or row.get('model') not in options:
            continue
        values = set()
        modes = row.get('modes', [])
        for mode in modes:
            if membership is False and mode.get('vipRequired'):
                continue
            limit = next((f for f in mode.get('flags', []) if f.get('flag') == '--resolution'), {})
            if not limit.get('values'):
                break  # An unconstrained mode leaves resolution validation to the CLI.
            vip = {str(v).lower() for v in mode.get('vipResolutions', [])}
            values.update(str(v).lower() for v in limit['values']
                          if membership is not False or str(v).lower() not in vip)
        else:
            if modes:
                resolutions[row['model']] = sorted(values)
    return dict(ok=True, isVip=membership, models=list(options), modelLabels=options,
                modelResolutions=resolutions,
                message='账号已授权。生成前会显示所选模型的点数报价。')


def model_options(identifier, rows=None):
    return {name: MODEL_LABELS.get(name, name) for row in (models(identifier) if rows is None else rows)
            if isinstance(row, dict) and isinstance(name := row.get('model'), str) and MODEL_ID.fullmatch(name)}


def prepare(job):
    req = job['request']
    if job['kind'] != 'video' or req.get('workflow'):
        raise ValueError('Dreamina CLI 用于分镜视频生成，请选择 Dreamina 账号。')
    p = req['parameters']
    item = req['compiled']
    model = p.get('model') or req['provider']['videoModel']
    if not isinstance(model, str) or not MODEL_ID.fullmatch(model):
        raise ValueError('Dreamina 模型名称格式不正确。')
    p.update(model=model, ratio=p.get('ratio') or item.get('ratio') or '16:9',
             duration=provider_inputs.integer(p.get('duration', item.get('duration', 5)), 'Dreamina 视频时长', 1, 120),
             resolution=str(p.get('resolution') or p.get('videoQuality') or '720p').lower())


def references(item):
    result = [dict(ref) for ref in item.get('references', [])]
    known = {ref['mediaId'] for ref in result}
    for voice in item.get('voices', []):
        if voice['mediaId'] not in known:
            result.append({**voice, 'type': 'audio'})
            known.add(voice['mediaId'])
    return result


def choose_mode(rows, job, refs, membership):
    params = job['request']['parameters']
    model = next((row for row in rows if row.get('model') == params['model']), None)
    if not model:
        raise ValueError('当前 Dreamina 账号的模型列表中没有 ' + params['model'] + '。')
    roles = {ref.get('role') for ref in refs}
    mode = 't2v' if not refs else 'first_last_frame' if roles & {'first_frame', 'last_frame'} else 'm2v'
    options = model.get('modes', [])
    if len(refs) == 1 and refs[0]['type'] == 'image' and not any(m['name'] == 'm2v' for m in options):
        mode = 'first_last_frame'
    if mode == 'first_last_frame' and any(ref['type'] != 'image' for ref in refs):
        raise ValueError('Dreamina 首尾帧模式只接收首帧和尾帧图片。')
    counts = {kind: sum(ref['type'] == kind for ref in refs) for kind in ('image', 'audio', 'video')}
    for spec in options:
        limits = spec.get('references') or {}
        if spec['name'] != mode or not limits.get('min', 0) <= len(refs) <= limits.get('max', 0):
            continue
        types = {entry['mediaType']: entry for entry in limits.get('types', [])}
        if not all(types.get(kind, {}).get('min', 0) <= n <= types.get(kind, {}).get('max', 0)
                   for kind, n in counts.items()):
            continue
        flags = {f['flag']: f for f in spec['flags']}
        for field, flag in (('resolution', '--resolution'), ('ratio', '--ratio'), ('duration', '--duration')):
            value = params[field]
            limit = flags.get(flag, {})
            if field == 'resolution' and limit.get('values'):
                value = next((v for v in limit['values'] if v.casefold() == value.casefold()), value)
                params[field] = value
            if limit.get('values') and value not in limit['values']:
                raise ValueError(f'Dreamina 当前模型支持的{dict(resolution="分辨率", ratio="画幅", duration="时长")[field]}：' + '、'.join(map(str, limit['values'])))
            if field == 'duration' and not limit.get('min', 1) <= value <= limit.get('max', 120):
                raise ValueError(f"当前 Dreamina 模型的时长范围为 {limit.get('min', 1)}–{limit.get('max', 120)} 秒。")
        vip_resolutions = {value.casefold() for value in spec.get('vipResolutions', [])}
        if membership is False and (spec.get('vipRequired') or params['resolution'].casefold() in vip_resolutions):
            raise ValueError('所选 Dreamina 模型或分辨率需要会员，请切换账号或调整视频参数。')
        return mode
    raise ValueError('所选 Dreamina 模型不支持本镜参考素材的类型或数量。')


def identifiers(connection, job):
    canvas = uuid5(NAMESPACE, f"{connection['id']}:{connection['dreaminaIdentity']}:{job['projectId']}")
    submission = uuid5(NAMESPACE, 'run:' + job['id'])
    update = uuid5(NAMESPACE, 'draft:' + job['id'])
    alphabet = '0123456789abcdefghjkmnpqrstvwxyz'
    number = submission.int
    node = 'node_' + ''.join(alphabet[(number >> shift) & 31] for shift in range(45, -1, -5))
    return str(canvas), node, str(update), str(submission)


def open_canvas(identifier, canvas, name):
    cursor = None
    while True:
        page = invoke(identifier, 'canvas', 'ls', '--limit', '100', *(['--cursor', cursor] if cursor else []))
        if any(item.get('projectId') == canvas for item in page.get('items', [])):
            return
        next_cursor = page.get('nextCursor')
        if not page.get('hasMore') or not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
    created = invoke(identifier, 'canvas', 'create', name, '--project-id', canvas)
    if (created.get('project') or {}).get('projectId') != canvas:
        raise job_errors.OutputParseError('Dreamina 返回的画布编号与本镜不匹配。')


def quote(connection, job, check):
    membership = verify(connection)
    item = job['request']['compiled']
    params = job['request']['parameters']
    refs = references(item)
    mode = choose_mode(models(connection['id']), job, refs, membership)
    if mode == 'first_last_frame':
        if any(ref.get('role') == 'last_frame' for ref in refs) and not any(ref.get('role') == 'first_frame' for ref in refs):
            raise ValueError('请先给 Dreamina 选择首帧。')
        refs.sort(key=lambda ref: ref.get('role') == 'last_frame')
    canvas, node, update, submission = identifiers(connection, job)
    identifier = connection['id']
    check()
    open_canvas(identifier, canvas, '龙龙AI · ' + connection['name'])
    scope = ['--project-id', canvas, '--node-id', node]
    prompt = item['prompt'].replace('{{', r'\{{')
    arguments = []
    for index, ref in enumerate(refs):
        check()
        media = workspace_media.media_record(ref['mediaId'])
        resource = str(uuid5(NAMESPACE, f"{job['id']}:reference:{index}"))
        upload = invoke(identifier, 'resource', 'upload', '--project-id', canvas,
                        '--resource-id', resource, '--type', ref['type'], '--file',
                        str(workspace_runtime.store.DATA / 'media' / media['file']), timeout=120)
        if upload.get('resourceId') != resource or upload.get('mediaType') != ref['type']:
            raise job_errors.OutputParseError('Dreamina 返回的参考素材与本镜不匹配。')
        arguments.extend(['--ref', 'res:' + resource])
        if mode == 'm2v':
            label = {'image': '图片', 'video': '视频', 'audio': '音频'}[ref['type']]
            placeholder = f"{label}{ref.get('slot', 1)}"
            bound = '{{res:' + resource + '}}'
            pattern = re.escape(placeholder) + r'(?!\d)'
            prompt, count = re.subn(pattern, lambda _: bound, prompt)
            if count == 0:
                prompt += '\n' + bound
    check()
    invoke(identifier, 'node', 'create', 'video', *scope, '--update-id', update,
           '--mode', mode, '--model', params['model'], '--ratio', params['ratio'],
           '--resolution', params['resolution'], '--duration', str(params['duration']),
           '--prompt=' + prompt, *arguments)
    result = invoke(identifier, 'node', 'quote', *scope)
    quotes = result.get('items') or []
    if len(quotes) != 1 or quotes[0].get('nodeId') != node:
        raise job_errors.OutputParseError('Dreamina 没有返回本镜的点数报价。')
    if quotes[0].get('error'):
        raise CLIError(quotes[0]['error'])
    points = quotes[0].get('maxCredits')
    if type(points) is not int or points < 0 or result.get('totalMaxCredits') != points or result.get('confirmable') is False:
        raise ValueError('Dreamina 暂时没有给出可提交的点数报价，请检查此账号与模型。')
    return dict(canvasId=canvas, nodeId=node, submitId=submission, points=points)


def submit(connection, job, mark_submission, check):
    verify(connection)
    plan = job['dreaminaPlan']
    identifier = connection['id']
    scope = ['--project-id', plan['canvasId'], '--node-id', plan['nodeId']]
    check()
    approval = invoke(identifier, 'node', 'confirm', *scope, '--credit-ceiling', str(plan['points']))
    token = approval.get('creditConfirmationToken')
    if not isinstance(token, str) or not token or approval.get('creditCeiling') != plan['points']:
        raise ValueError('Dreamina 未接受当前点数上限，请重新获取报价。')
    check()
    # Persist the client-generated submit ID before invoking the only command
    # that can charge. An interrupted process always has a queryable identity.
    mark_submission(plan['submitId'])
    try:
        receipt = invoke(identifier, 'node', 'run', *scope, '--submit-id', plan['submitId'], '--credit-token', token)
    except CLIError as error:
        if error.insufficient or error.kind in {'invalid_input', 'permission_denied', 'policy', 'authentication'} or error.action in ('confirm', 'login', 'reauthorize'):
            mark_submission(None)
            raise
        raise job_errors.RemotePending('Dreamina 提交结果待核对，请用原账号继续查询。') from None
    except (job_errors.OutputParseError, TimeoutError, OSError):
        raise job_errors.RemotePending('Dreamina 提交结果待核对，请用原账号继续查询。') from None
    rows = receipt.get('items') or []
    if len(rows) != 1 or rows[0].get('submitId') != plan['submitId']:
        raise job_errors.RemotePending('Dreamina 尚未返回本镜接单回执，请用原账号继续查询。')
    row = rows[0]
    if str(row.get('state')).lower() in ('rejected', 'denied') and row.get('error'):
        mark_submission(None)
        raise CLIError(row['error'])
    return dict(done=False, remoteId=plan['submitId'])


def poll(connection, job):
    verify(connection)
    plan = job['dreaminaPlan']
    data = invoke(connection['id'], 'operation', 'status', job['remoteId'], '--project-id', plan['canvasId'])
    status = str(data.get('state', '')).lower()
    submission = str((data.get('submission') or {}).get('state', '')).lower()
    if submission in ('rejected', 'denied') or status in ('failed', 'rejected', 'cancelled', 'canceled'):
        error = data.get('submissionError')
        raise job_errors.RemoteFailure(str(CLIError(error)) if error else 'Dreamina 任务未生成成功，请查看原账号。')
    if submission == 'absent':
        raise job_errors.RemotePending('Dreamina 暂无原任务记录，请先到原账号的画布核对。')
    if status in ('succeeded', 'success', 'completed', 'done', 'ready'):
        resource = next((r for r in data.get('resources', []) if str(r.get('state', '')).lower() in
                         ('succeeded', 'success', 'completed', 'done', 'ready')), None)
        if not resource:
            raise job_errors.OutputParseError('Dreamina 未返回可下载的视频。')
        return dict(done=True, remoteId=job['remoteId'], dreaminaResource=str(UUID(resource['resourceId'])))
    return dict(done=False, remoteStatus=status or 'queued')


def download(connection, job, check):
    result = dict(job.get('result') or {})
    if result.get('media'):
        try:
            workspace_media.media_record(result['media'][0]['id'])
        except ValueError:
            result.pop('media')
        else:
            return result
    verify(connection)
    resource = str(UUID(result['dreaminaResource']))
    check()
    store = workspace_runtime.store
    with media_publication.stage(store) as directory:
        path = directory / 'dreamina.mp4'
        received = invoke(connection['id'], 'resource', 'download', resource, '--project-id',
                          job['dreaminaPlan']['canvasId'], '--output', str(path), timeout=180)
        check()
        info = path.lstat() if path.exists() else None
        if (received.get('resourceId') != resource or info is None or not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1 or info.st_size > store.MAX_MEDIA):
            raise ValueError('Dreamina 视频文件缺失或超过龙龙AI的 256MB 上限。')
        digest = media_publication.file_digest(path)
        if digest != received.get('sha256'):
            raise ValueError('Dreamina 视频下载校验失败，请继续下载。')
        result['media'] = [workspace_media.register_generated_file(
            store, path, f"{job['id']}_dreamina.mp4", info.st_size, digest)]
    return result
