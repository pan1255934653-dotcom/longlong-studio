"""Native Youyun/Compshare MiniMax-H3 video contract.

The provider uses a dedicated task API rather than OpenAI-compatible
``/v1/videos`` routes. Only submission may create a paid task; polling,
probing and downloads never resubmit.
"""
import provider_media
import workspace_media
import provider_http
import provider_inputs
import job_errors
import hashlib
import json
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener


TYPE = 'compshare-h3'
MODEL = 'MiniMax-H3'
API_ROOT = '/minimax/v2'
RESOLUTIONS = {'480P', '768P', '1080P', '2K', '4K'}
RATIOS = {'adaptive', '21:9', '16:9', '4:3', '1:1', '3:4', '9:16'}
PENDING = {'scheduled', 'moderating', 'queued', 'running'}
FAILED = {'failed', 'cancelled', 'blocked'}
SUCCEEDED = {'succeeded'}


def _bool(value, label):
    if not isinstance(value, bool):
        raise ValueError(label + '需要布尔值。')
    return value


def _choices(value, allowed, label):
    if not isinstance(value, str):
        raise ValueError(label + '需要文字。')
    value = value.strip()
    match = next((choice for choice in allowed if choice.lower() == value.lower()), None)
    if not match:
        raise ValueError(label + '支持' + '、'.join(sorted(allowed)) + '。')
    return match


def configure(c):
    if c.get('type') != TYPE:
        raise ValueError('优云智算 H3 连接类型不正确。')
    base = c.get('baseUrl', 'https://cp.compshare.cn')
    if not isinstance(base, str):
        raise ValueError('优云智算服务地址需要文字。')
    base = base.strip().rstrip('/')
    provider_http.http_url(base)
    parsed = urlsplit(base)
    if parsed.query or parsed.fragment:
        raise ValueError('优云智算服务地址不能包含查询参数或片段。')
    for suffix in ('/minimax/v2', '/minimax'):
        if base.endswith(suffix):
            base = base[:-len(suffix)].rstrip('/')
            break
    c['baseUrl'] = base
    c['videoModel'] = MODEL
    c['resolution'] = _choices(c.get('resolution', '768P'), RESOLUTIONS, 'H3分辨率')
    c['useContextIr'] = _bool(c.get('useContextIr', True), 'H3 useContextIr')
    c['aigcWatermark'] = _bool(c.get('aigcWatermark', False), 'H3 AIGC水印')


def _media_items(item):
    refs = {kind: [] for kind in ('image', 'video', 'audio')}
    for ref in item.get('references', []):
        kind = ref['type']
        if kind not in refs:
            raise ValueError('不支持此参考媒体类型。')
        identifier = ref['mediaId']
        media = workspace_media.media_record(identifier)
        if media['mime'].split('/')[0] != kind:
            raise ValueError('参考媒体类型与实际文件不一致。')
        refs[kind].append(identifier)
    extra_audio = []
    existing_audio = set(refs['audio'])
    for voice in item.get('voices', []):
        identifier = voice['mediaId']
        media = workspace_media.media_record(identifier)
        if media['mime'].split('/')[0] != 'audio':
            raise ValueError('参考声音类型与实际文件不一致。')
        if identifier not in existing_audio:
            existing_audio.add(identifier)
            extra_audio.append(identifier)
    return refs, extra_audio


def prepare(job):
    request = job['request']
    c = request['provider']
    params = request['parameters']
    item = request['compiled']
    if job['kind'] != 'video':
        raise ValueError('优云智算 MiniMax-H3 只用于视频生成。')
    configure(c)
    prompt = item.get('prompt')
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError('请填写视频提示词。')
    if len(prompt) > 7000:
        raise ValueError('MiniMax-H3 全部文字合计最多 7000 字符。')
    model = params.get('model') or c.get('videoModel') or MODEL
    if model != MODEL:
        raise ValueError('优云智算 H3 连接只支持模型 MiniMax-H3。')
    params['model'] = MODEL
    duration = params.get('duration')
    if duration in (None, ''):
        duration = item.get('duration', 5)
    params['duration'] = provider_inputs.integer(duration, 'H3时长', lower=4, upper=30)
    params['resolution'] = _choices(params.get('resolution') or c.get('resolution', '768P'), RESOLUTIONS, 'H3分辨率')
    params['ratio'] = _choices(params.get('ratio') or item.get('ratio') or '16:9', RATIOS, 'H3画幅')
    use_context_ir = _bool(params.get('useContextIr', c.get('useContextIr', True)), 'H3 useContextIr')
    aigc_watermark = _bool(params.get('aigcWatermark', c.get('aigcWatermark', False)), 'H3 AIGC水印')
    if params['duration'] > 15 and not use_context_ir:
        raise ValueError('MiniMax-H3 超过 15 秒时必须开启 useContextIr。')
    params['useContextIr'] = use_context_ir
    params['aigcWatermark'] = aigc_watermark

    refs, extra_audio = _media_items(item)
    _, media = provider_inputs.minimax_references(item, params)
    audio_count = len(refs['audio']) + len(extra_audio)
    if len(refs['image']) > 9:
        raise ValueError('MiniMax-H3 最多支持 9 张参考图。')
    if len(refs['video']) > 3:
        raise ValueError('MiniMax-H3 最多支持 3 段参考视频。')
    if audio_count > 3:
        raise ValueError('MiniMax-H3 最多支持 3 段参考音频。')
    if len(media) + len(extra_audio) > 12:
        raise ValueError('MiniMax-H3 参考素材合计最多 12 个。')
    if audio_count and not refs['image'] and not refs['video']:
        raise ValueError('MiniMax-H3 参考音频不能单独使用，请同时提供参考图或参考视频。')


def _data_url(identifier, cache, check):
    if identifier not in cache:
        check()
        cache[identifier] = provider_media.data_url(identifier)
    return cache[identifier]


def payload(job, check=lambda: None, *, serialized=False):
    request = job['request']
    item = request['compiled']
    params = request['parameters']
    _, media = provider_inputs.minimax_references(item, params)
    cache = {}
    content = [dict(type='text', text=item['prompt'])]
    order = {'image': 0, 'video': 1, 'audio': 2}
    for ref in sorted(enumerate(media), key=lambda pair: (order[pair[1]['type']], pair[0])):
        ref = ref[1]
        key = ref['type'] + '_url'
        content.append(dict(type=key, **{key: dict(url=_data_url(ref['mediaId'], cache, check))}, role=ref['role']))
    explicit_audio = {ref['mediaId'] for ref in item.get('references', []) if ref['type'] == 'audio'}
    added_audio = set(explicit_audio)
    for identifier in item.get('voices', []):
        if identifier['mediaId'] in added_audio:
            continue
        added_audio.add(identifier['mediaId'])
        content.append(dict(type='audio_url', audio_url=dict(url=_data_url(identifier['mediaId'], cache, check)), role='reference_audio'))
    result = dict(
        model=MODEL,
        content=content,
        resolution=params['resolution'],
        duration=params['duration'],
        ratio=params['ratio'],
        use_context_ir=params['useContextIr'],
        aigc_watermark=params['aigcWatermark'],
    )
    raw = json.dumps(result, ensure_ascii=False).encode()
    if len(raw) > 64 * 1024 ** 2:
        raise ValueError('本次多模态请求超过 MiniMax-H3 的 64MB 限制。')
    return raw if serialized else result


def _idempotency_key(job):
    request = job['request']
    item = request['compiled']
    refs = provider_inputs.references(item)
    frozen = dict(
        jobId=job.get('id'),
        prompt=item.get('prompt'),
        parameters=request.get('parameters', {}),
        references=refs,
        voices=[voice.get('mediaId') for voice in item.get('voices', [])],
    )
    digest = hashlib.sha256(json.dumps(frozen, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return 'longlong-h3-' + digest[:40]


def submit(c, job, check=lambda: None):
    prepare(job)
    check()
    raw = payload(job, check, serialized=True)
    check()
    result = provider_http.call(
        c,
        API_ROOT + '/video_generation',
        raw=raw,
        submission=True,
        extra_headers={'Idempotency-Key': _idempotency_key(job)},
        allowed_codes={None, '0', '200', 'success'},
    )
    task = result.get('task') if isinstance(result.get('task'), dict) else {}
    identifier = result.get('task_id') or result.get('taskId') or task.get('id') or result.get('id')
    if identifier is None or isinstance(identifier, bool) or not str(identifier).strip():
        raise job_errors.RemotePending('优云智算没有返回任务号，提交状态未知；请先到平台核对，不能自动重提。', category='parsing')
    return dict(remoteId=str(identifier).strip())


def _failure_details(c, task, status):
    error = task.get('error') or {}
    if isinstance(error, dict):
        info = provider_http.error_diagnostics({'error': error}, c, 200)
    else:
        info = provider_http.error_diagnostics({'error': {'message': str(error)}}, c, 200)
    detail = info.get('message') or task.get('message') or '平台未返回失败原因'
    code = info.get('code')
    return '优云智算 MiniMax-H3 ' + status + (' [' + str(code) + ']' if code else '') + '：' + str(detail)


def poll(c, identifier):
    if not isinstance(identifier, str) or not identifier or len(identifier) > 256 or any(ch in identifier for ch in '\r\n'):
        raise ValueError('优云智算任务编号不正确。')
    result = provider_http.call(
        c,
        API_ROOT + '/query/video_generation/' + quote(identifier, safe=''),
        allowed_codes={None, '0', '200', 'success'},
    )
    task = result.get('task') if isinstance(result.get('task'), dict) else result
    status = str(task.get('status') or '').lower()
    if status in FAILED:
        raise job_errors.RemoteFailure(_failure_details(c, task, status))
    if status in SUCCEEDED:
        content = task.get('content')
        urls = provider_http.output_urls(content)
        if not urls:
            raise job_errors.RemoteFailure('优云智算任务已完成，但没有返回可下载的视频地址。')
        return dict(done=True, urls=urls, remoteStatus=status, usage=task.get('usage', result.get('usage', {})))
    return dict(done=False, remoteStatus=status or 'unknown')


def open_download(c, url):
    provider_http.http_url(url)
    request = Request(url, headers={'User-Agent': 'LonglongAI/0.2'})
    return build_opener(provider_http.ScopedRedirect()).open(request, timeout=120)


def test_connection(c):
    result = provider_http.call(
        c,
        API_ROOT + '/query/point_usage_summary',
        allowed_codes={None, '0', '200', 'success'},
    )
    error = result.get('error')
    base = result.get('base_resp') if isinstance(result.get('base_resp'), dict) else {}
    code = base.get('status_code', result.get('code'))
    if error or code not in {None, 0, '0', 200, '200', 'success'}:
        info = provider_http.error_diagnostics(result, c, 200)
        raise ValueError(provider_http.rejection_message(info))
    data = result.get('data') if isinstance(result.get('data'), dict) else result
    points = data.get('available_points', data.get('availablePoints'))
    if points is None:
        details = '余额接口可访问；未执行生成。'
    else:
        details = '余额接口可访问，可用点数 ' + str(points) + '；未执行生成。'
    return dict(ok=True, scope='balance', authentication='verified', details=details,
                availablePoints=points)
