"""GeekNow, GrsAI and AutoDL contracts recovered from Qingyu 0.3.67.

Only task submission may generate media. Poll/download/probe never resubmit.
Configuration holds environment-variable names, never credentials or file bytes.
"""
import configuration_catalog
import provider_media
import workspace_media
import workspace_runtime
import workflow_templates
import provider_http
import provider_inputs
import job_errors
from copy import deepcopy
import math
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener


H3 = 'minimax_h3_image_audio_to_video_v2_15s'
PRESETS = [
    dict(type='runninghub',name='RunningHub',baseUrl='https://www.runninghub.cn',keyEnv='RUNNINGHUB_API_KEY'),
    dict(type='bailian-voice', name='百炼声音设计', baseUrl='https://dashscope.aliyuncs.com', keyEnv='DASHSCOPE_API_KEY', targetModel='qwen-audio-3.0-tts-flash'),
    dict(type='doubao-tts', name='豆包 TTS', baseUrl='https://openspeech.bytedance.com', keyEnv='DOUBAO_TTS_API_KEY', resourceId='seed-tts-2.0', speaker='zh_female_shuangkuaisisi_uranus_bigtts', speechRate=0, loudness=0),
    dict(type='minimax-voice', name='MiniMax音色设计', baseUrl='https://api.minimax.cn', keyEnv='MINIMAX_API_KEY'),
    dict(type='geeknow', name='GeekNow视频', baseUrl='https://api.geeknow.ai', videoModel='grok-imagine-video', adapter='grok-json', resolution='720P', keyEnv='GEEKNOW_API_KEY'),
    dict(type='grsai', name='GrsAI图片', baseUrl='https://grsai.dakka.com.cn', imageModel='gpt-image-2', keyEnv='GRSAI_API_KEY'),
    dict(type='autodl', name='AutoDL工作流', baseUrl='https://autodl.art', workflowId=H3, keyEnv='AUTODL_API_TOKEN'),
    dict(type='compshare-h3', name='优云智算 MiniMax-H3', baseUrl='https://cp.compshare.cn', videoModel='MiniMax-H3', resolution='768P', useContextIr=True, aigcWatermark=False, keyEnv='COMPSHARE_API_KEY'),
]
TYPES = {x['type'] for x in PRESETS}
GPT_SIZES = dict(zip(('1:1','16:9','9:16','4:3','3:4','3:2','2:3','5:4','4:5','21:9','9:21','1:2','2:1'),
    ('1024x1024','1280x720','720x1280','1440x1088','1088x1440','1536x1024','1024x1536','1408x1120','1120x1408','1920x832','832x1920','896x1792','1792x896')))
VIP_SIZES = {
    '1:1': ('1024x1024','2048x2048','2880x2880'), '16:9': ('1280x720','2048x1152','3840x2160'),
    '9:16': ('720x1280','1152x2048','2160x3840'), '4:3': ('1152x864','2304x1728','3264x2448'),
    '3:4': ('864x1152','1728x2304','2448x3264'), '3:2': ('1536x1024','2048x1360','3504x2336'),
    '2:3': ('1024x1536','1360x2048','2336x3504'), '5:4': ('1120x896','2240x1792','3200x2560'),
    '4:5': ('896x1120','1792x2240','2560x3200'), '21:9': ('1456x624','2912x1248','3840x1648'),
    '9:21': ('624x1456','1248x2912','1648x3840'), '2:1': ('1536x768','3072x1536','3840x1920'),
    '1:2': ('768x1536','1536x3072','1920x3840'),
}

SUCCESS = {'completed', 'succeeded', 'success', 'done', 'finish', 'finished'}


def configure(c):
    if c['type']=='runninghub' and c.get('baseUrl','https://www.runninghub.cn').rstrip('/')!='https://www.runninghub.cn':raise ValueError('RunningHub 请使用国内站官方地址。')
    preset = next(x for x in PRESETS if x['type'] == c['type'])
    for key, value in preset.items():
        if key not in {'name', 'keyEnv'}:
            c.setdefault(key, value)
    provider_http.http_url(c['baseUrl'])
    if c['type']=='bailian-voice':c['targetModel']=__import__('bailian_voice').model(c['targetModel'])
    if c['type']=='doubao-tts':c.update(__import__('doubao_tts').parameters(c))
    for key, default in (('timeout', 120), ('pollInterval', 3), ('pollTimeout', 1800)):
        value = c.setdefault(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(key + '需要有限正数。')
    if c['type'] == 'geeknow' and c['adapter'] not in {'grok-json', 'geek-multipart', 'seedance-2'}:
        raise ValueError('GeekNow adapter支持grok-json、geek-multipart或seedance-2。')
    if c.get('assetBaseUrl'):
        provider_http.http_url(c['assetBaseUrl'])
    if c['type'] == 'compshare-h3':
        __import__('compshare_h3').configure(c)


def validate_workflow(workflow):
    if workflow.get('adapter') in {'xilin-h3-v1','autodl-native-v1'}:
        __import__('cloud_workflows' if workflow['adapter']=='autodl-native-v1' else 'xilin_workflows').validate(workflow);return workflow
    identifier = workflow.get('workflowId')
    if not isinstance(identifier, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', identifier):
        raise ValueError('AutoDL workflowId需要平台工作流编号。')
    payload = workflow.get('payload', {})
    if not isinstance(payload, dict):
        raise ValueError('AutoDL payload需要JSON对象。')
    bindings = workflow.get('bindings', [])
    if not isinstance(bindings, list):
        raise ValueError('AutoDL bindings需要数组。')
    seen = set()
    for b in bindings:
        if not isinstance(b, dict) or b.get('source') not in {'prompt', 'duration', 'resolution', 'ratio', 'width', 'height', 'seed', 'image', 'audio', 'video'}:
            raise ValueError('AutoDL绑定source不正确。')
        path = b.get('path')
        if not isinstance(path, list) or not path or any(isinstance(x, bool) or not isinstance(x, (str, int)) or (isinstance(x, int) and x < 0) or x == '' for x in path):
            raise ValueError('AutoDL绑定path需要非空字段路径数组。')
        if tuple(path) in seen:
            raise ValueError('AutoDL不能重复绑定同一字段。')
        seen.add(tuple(path))
        index = b.get('index', 0)
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise ValueError('AutoDL素材index需要从0开始的整数。')
        if b.get('encoding', 'data_url') not in {'data_url', 'base64'}:
            raise ValueError('AutoDL素材encoding支持data_url或base64。')
    if identifier != H3 and not payload and not bindings:
        raise ValueError('自定义AutoDL工作流需要payload或bindings。')
    return workflow


def workflow_for(c, workflow):
    if c['type']=='runninghub':
        if not workflow or workflow.get('type')!='runninghub' or workflow.get('connectionId')!=c['id']:raise ValueError('请选择当前 RunningHub 账号已添加的工作流。')
        return workflow
    if workflow and workflow.get('type')=='runninghub':raise ValueError('RunningHub 工作流只能使用原 RunningHub 连接。')
    if c['type'] != 'autodl':
        if workflow and workflow.get('type') == 'autodl':
            raise ValueError('AutoDL工作流只能用于AutoDL连接。')
        return workflow
    if workflow:
        if workflow.get('type') != 'autodl':
            raise ValueError('请选择AutoDL工作流，不能提交ComfyUI节点图。')
        workflow = validate_workflow(deepcopy(workflow))
        if workflow.get('adapter') in {'xilin-h3-v1','autodl-native-v1'}:return workflow
        if workflow['workflowId'] == H3:
            workflow.update(tagStyle='h3', bindings=workflow_for(dict(c, workflowId=H3), None)['bindings'])
        return workflow
    identifier = c.get('workflowId', H3)
    native=next((i for i,s in workflow_templates.HOSTED_SPECS.items() if s['workflowId']==identifier),None)
    if native:return configuration_catalog.active_workflow(native)
    if c.get('builtinId') in {'builtin-xilin','builtin-autodl'}:
        match=next((i for i,s in workflow_templates.XILIN_SPECS.items() if s['workflowId']==identifier),None)
        if not match:raise ValueError('请选择西林 H3 工作流。')
        return configuration_catalog.active_workflow(match)
    if identifier != H3:
        raise ValueError('自定义AutoDL工作流需要配置payload与字段映射。')
    return dict(type='autodl', workflowId=H3, tagStyle='h3', bindings=[
        *[dict(path=[f'ref_image_{i}'], source='image', index=i) for i in range(9)],
        *[dict(path=[f'ref_audio_{i}'], source='audio', index=i) for i in range(3)],
    ])


def prepare(job):
    """Resolve effective parameters before budget preview/insertion; no network."""
    request = job['request']; c = request['provider']; kind = job['kind']
    if c['type']=='runninghub':
        __import__('runninghub').prepare(job);return
    if c['type']=='compshare-h3':
        __import__('compshare_h3').prepare(job);return
    if c['type'] not in TYPES:
        return
    if c['type'] == 'bailian-voice':
        __import__('bailian_voice').prepare(job);return
    if c['type'] == 'minimax-voice':
        __import__('voice_design').prepare(job);return
    if c['type'] == 'doubao-tts':
        __import__('doubao_tts').prepare(job);return
    if kind not in ({'video'} if c['type'] == 'geeknow' else {'image'} if c['type'] == 'grsai' else {'image', 'video', 'audio'}):
        raise ValueError('此供应商连接不支持当前任务类型。')
    if (request.get('workflow') or {}).get('adapter')=='autodl-native-v1':
        __import__('cloud_workflows').prepare(job);return
    if (request.get('workflow') or {}).get('adapter')=='xilin-h3-v1':
        __import__('xilin_workflows').prepare(job);return
    item = request['compiled']; params = request['parameters']; refs = provider_inputs.references(item)
    if not isinstance(item.get('prompt'), str) or not item['prompt'].strip():
        raise ValueError('请填写生成提示词。')
    for media_kind, ids in refs.items():
        for identifier in ids:
            if not workspace_media.media_record(identifier)['mime'].startswith(media_kind + '/'):
                raise ValueError('参考媒体类型与实际文件不一致。')
    params.setdefault('ratio', c.get('ratio', item.get('ratio', '16:9')))
    if not isinstance(params['ratio'], str) or not params['ratio']:
        raise ValueError('ratio需要画幅文字。')
    if c['type'] in {'grsai', 'geeknow'} and (refs['audio'] or refs['video']):
        raise ValueError('此接口仅支持图片参考；声音或视频参考请使用AutoDL映射工作流。')
    if kind == 'image':
        params['count'] = provider_inputs.integer(params.get('count', 1), '图片数量', upper=1)
    if c['type'] == 'geeknow':
        adapter = c.get('adapter', 'grok-json')
        params.setdefault('model', c.get('videoModel', 'grok-imagine-video'))
        params['duration'] = provider_inputs.integer(params.get('duration', item.get('duration', 6)), '视频时长', upper=15 if adapter in {'grok-json', 'seedance-2'} else None)
        params.setdefault('resolution', c.get('resolution', '720P'))
        params['resolution'] = str(params['resolution']).upper() if adapter == 'grok-json' else str(params['resolution']).lower() if adapter == 'seedance-2' else str(params['resolution'])
        if adapter == 'grok-json' and (len(item['prompt']) > 4096 or params['resolution'] not in {'480P', '720P'}):
            raise ValueError('Grok提示词最多4096字，分辨率支持480P或720P。')
        if adapter == 'seedance-2' and len(refs['image']) > 9:
            raise ValueError('Seedance最多支持9张参考图片。')
        if 'generateAudio' in params and not isinstance(params['generateAudio'], bool):
            raise ValueError('generateAudio需要布尔值。')
    elif c['type'] == 'grsai':
        params.setdefault('model', c.get('imageModel', 'gpt-image-2'))
        if not str(params['model']).startswith(('gpt-image', 'nano-banana')):
            raise ValueError('GrsAI图片连接支持gpt-image和nano-banana系列。')
        if str(params['model']).startswith('gpt-image'):
            size = str(params.get('resolution', c.get('resolution', '1K'))).upper()
            ratio = params['ratio']
            if ratio in VIP_SIZES and params['model'] == 'gpt-image-2-vip' and size in {'1K', '2K', '4K'}:
                ratio = VIP_SIZES[ratio][('1K','2K','4K').index(size)]
            else:
                if size in {'2K','4K'}: raise ValueError('此GPT图片模型请通过ratio指定像素尺寸。')
                ratio = GPT_SIZES.get(ratio, ratio)
            if ratio != 'auto' and not re.fullmatch(r'[1-9][0-9]*x[1-9][0-9]*', ratio):
                raise ValueError('GPT图片ratio需要auto、常用画幅或像素尺寸，如1280x720。')
            params['ratio'] = params['resolution'] = ratio
        elif params['model'] not in {'nano-banana', 'nano-banana-fast'}:
            model_size = '4K' if '-4k-' in params['model'] else '2K' if '-2k-' in params['model'] else '1K'
            params.setdefault('resolution', c.get('resolution', model_size))
            params['resolution'] = str(params['resolution']).upper()
            sizes = {model_size} if '-4k-' in params['model'] or '-2k-' in params['model'] else {'1K'} if params['model'].endswith('-cl') else {'1K','2K'} if params['model'] == 'nano-banana-pro-vip' else {'1K','2K','4K'}
            if params['resolution'] not in sizes:
                raise ValueError('当前GrsAI模型不支持所选imageSize。')
        elif params.get('resolution'):
            raise ValueError('此GrsAI模型不支持imageSize，请使用ratio设置尺寸。')
    else:
        workflow = request['workflow'] = workflow_for(c, request.get('workflow'))
        params.setdefault('model', workflow['workflowId'])
        if params['model'] != workflow['workflowId']:
            raise ValueError('AutoDL模型由workflowId决定，model请留空或填写同一工作流编号。')
        params.setdefault('duration', item.get('duration', 6))
        if workflow['workflowId'] == H3:
            if kind != 'video':
                raise ValueError('H3多图多音频工作流用于视频生成。')
            params['duration'] = provider_inputs.integer(params['duration'], 'H3时长', upper=15)
            params.setdefault('resolution', c.get('resolution', '768p横' if params['ratio'] == '16:9' else '768p竖'))
            resolution = str(params['resolution']).lower()
            # The API uses 768p names for this workflow, including its 720p/1080p aliases.
            resolution = re.sub(r'^(720|1080)p', '768p', resolution)
            if resolution in {'480p', '768p'}:
                resolution += '横' if params['ratio'] == '16:9' else '竖'
            if resolution not in {'480p横', '480p竖', '768p横', '768p竖'}:
                raise ValueError('H3支持480p横/竖或768p横/竖。')
            params['resolution'] = resolution
            if len(refs['image']) > 9 or len(refs['audio']) > 3 or refs['video']:
                raise ValueError('H3支持最多9张图片和3段音频参考。')
        else:
            if c.get('resolution'):params.setdefault('resolution',c['resolution'])
            for media_kind, ids in refs.items():
                slots = {b.get('index', 0) for b in workflow.get('bindings', []) if b['source'] == media_kind}
                if not set(range(len(ids))).issubset(slots):
                    raise ValueError('AutoDL字段映射未覆盖所有' + media_kind + '参考。')
            payload = autodl_payload(job, encode=False)
            for key in ('duration','resolution'):
                if key in payload: params[key] = payload[key]
            if workflow['workflowId']=='minimax_h3_z0903':
                # Official input_rules: integer 1–15, six images / three audio.
                if kind!='video':raise ValueError('H3工作流用于视频生成。')
                params['duration']=provider_inputs.integer(params['duration'],'H3时长',upper=15)
                if not refs['image'] or len(refs['image'])>6 or len(refs['audio'])>3 or refs['video']:raise ValueError('此H3工作流需要1至6张图片，最多3段音频。')
                allowed={'480p竖(480*864)','480p横(864*480)','768p竖(768*1376)','768p横(1376*768)','1088p竖(1088*1920)','1088p横(1920*1088)','1440p竖(1440*2560)','1440p横(2560*1440)'}
                if params.get('resolution') not in allowed:raise ValueError('此H3工作流需要官方resolution枚举值。')
                if len(payload.get('prompt',''))>20000:raise ValueError('此H3工作流提示词最多20000字符。')
    if not isinstance(params.get('model'), str) or not params['model'].strip():
        raise ValueError('模型名称不能为空。')


def task_result(c, result, *, submitting=False, remote_id=None):
    data = result.get('data') if isinstance(result.get('data'), dict) else result
    status = str(data.get('status') or data.get('state') or '').lower()
    if status in provider_http.FAILED_TASK_STATES:
        raise job_errors.RemoteFailure('供应商任务生成失败（' + status + '），请在平台查看原因。')
    identifier = data.get('task_id') or data.get('id') or remote_id
    urls = provider_http.output_urls(data.get('results')) if c['type'] == 'autodl' else provider_http.output_urls(data)
    # GeekNow may return a completed task without a public URL; content is authenticated.
    if c['type'] == 'geeknow' and status in SUCCESS and not urls and identifier:
        urls = [provider_http.endpoint(c, '/v1/videos/' + quote(str(identifier), safe='') + '/content')]
    if urls and (submitting or status in SUCCESS or not status):
        return dict(done=True, urls=urls, remoteId=str(identifier) if identifier else None, remoteStatus=status, usage=data.get('usage', result.get('usage', {})))
    if status in SUCCESS:
        raise job_errors.RemoteFailure('供应商任务已完成，但没有可下载的结果。')
    if submitting and not identifier:
        raise job_errors.RemotePending('提交响应没有任务编号或媒体地址；请核对平台，避免重复扣费。', category='parsing')
    return dict(done=False, remoteId=str(identifier) if identifier else None, remoteStatus=status or 'queued')


def upload_geek(c, identifier):
    media = workspace_media.media_record(identifier)
    data = provider_http.call(c, '/api/upload/presign', dict(file_name=media['name'], content_type=media['mime']))['data']
    public = provider_http.http_url(data['public_url'])
    path = workspace_runtime.store.DATA/'media'/media['file']
    try:
        with provider_media.upload_body([path]) as (raw,size):
            req = Request(provider_http.http_url(data['upload_url']), data=raw,
                          headers={'Content-Type':media['mime'], 'Content-Length':str(size)}, method='PUT')
            with build_opener(provider_http.NoRedirect()).open(req, timeout=c.get('timeout', 120)) as response:
                response.read()
    except HTTPError as e:
        code = e.code; e.close()
        raise ValueError(f'参考素材上传HTTP {code}。') from None
    if c.get('assetBaseUrl'):
        registered = provider_http.call(dict(c, baseUrl=c['assetBaseUrl']), '/api/asset/createMedia', dict(url=public, name=media['name'], assetType='image'))
        registered = registered.get('Result', registered.get('result', registered))
        public = provider_http.http_url(registered.get('URL') or registered.get('url') or public)
    return public


def set_path(body, path, value):
    current = body
    for i, key in enumerate(path):
        last = i == len(path) - 1
        if isinstance(current, dict) and isinstance(key, str):
            if last: current[key] = value; return
            if key not in current: current[key] = [] if isinstance(path[i+1], int) else {}
            current = current[key]
        elif isinstance(current, list) and isinstance(key, int) and key < len(current):
            if last: current[key] = value; return
            current = current[key]
        else:
            raise ValueError('AutoDL字段路径与payload结构不一致；数组下标必须已存在。')


def autodl_payload(job, encode=True):
    request = job['request']; item = request['compiled']; params = request['parameters']; workflow = request['workflow']
    if workflow.get('adapter')=='autodl-native-v1':return __import__('cloud_workflows').payload(job,encode)
    if workflow.get('adapter')=='xilin-h3-v1':return __import__('xilin_workflows').payload(job,encode)
    refs = provider_inputs.references(item)
    values = dict(params, prompt=item['prompt'], ratio=params['ratio'])
    if workflow['workflowId'] == H3:
        body = {k: values[k] for k in ('prompt', 'duration', 'resolution')}
        for kind in ('image', 'audio'):
            for i, identifier in enumerate(refs[kind]):
                body[f'ref_{kind}_{i}'] = provider_media.data_url(identifier) if encode else '<media>'
        return body
    body = deepcopy(workflow.get('payload', {}))
    for binding in workflow.get('bindings', []):
        source = binding['source']
        if source in refs:
            index = binding.get('index', 0)
            if index >= len(refs[source]):
                if binding.get('optional'): continue
                raise ValueError('AutoDL字段映射引用了不存在的素材槽位。')
            value = provider_media.data_url(refs[source][index]) if encode else '<media>'
            if encode and binding.get('encoding') == 'base64': value = value.split(',', 1)[1]
        else:
            if source not in values: raise ValueError('AutoDL字段映射缺少参数：' + source)
            value = values[source]
        set_path(body, binding['path'], value)
    return body


def submit(c, job, check=lambda: None):
    if c['type']=='runninghub':return __import__('runninghub').submit(c,job,check)
    if c['type']=='compshare-h3':return __import__('compshare_h3').submit(c,job,check)
    prepare(job)
    check()
    if c['type'] == 'bailian-voice':return __import__('bailian_voice').submit(c,job)
    if c['type'] == 'minimax-voice':return __import__('voice_design').submit(c,job)
    if c['type'] == 'doubao-tts':return __import__('doubao_tts').submit(c,job,check)
    item = job['request']['compiled']; params = job['request']['parameters']; refs = provider_inputs.references(item)
    if c['type'] == 'autodl':
        route = '/api/v1/comfyui/comfyui_workflow/' + quote(job['request']['workflow']['workflowId'], safe='')
        result = provider_http.call(c, route, autodl_payload(job), submission=True)
    elif c['type'] == 'grsai':
        body = dict(model=params['model'], prompt=item['prompt'], urls=[provider_media.data_url(x) for x in refs['image']], aspectRatio=params['ratio'], webHook='-1', shutProgress=True)
        if params.get('resolution') and params['model'].startswith('nano-banana'): body['imageSize'] = params['resolution']
        route = '/v1/draw/completions' if params['model'].startswith('gpt-image') else '/v1/draw/nano-banana'
        result = provider_http.call(c, route, body, submission=True)
    else:
        adapter = c.get('adapter', 'grok-json')
        body = dict(model=params['model'], prompt=item['prompt'])
        if adapter == 'seedance-2':
            body.update(duration=params['duration'], ratio=params['ratio'], resolution=params['resolution'], generate_audio=params.get('generateAudio', c.get('generateAudio', False)), watermark=False)
            if refs['image']:
                body['reference_image_urls'] = []
                for identifier in refs['image']:
                    check()
                    body['reference_image_urls'].append(upload_geek(c, identifier))
        else:
            body.update(seconds=str(params['duration']), aspect_ratio=params['ratio'])
            body['size' if adapter == 'geek-multipart' else 'resolution'] = params['resolution']
            if adapter == 'grok-json' and refs['image']:
                images = [provider_media.data_url(x) for x in refs['image']]
                body['image' if len(images) == 1 else 'images'] = images[0] if len(images) == 1 else images
        check()
        if adapter == 'geek-multipart':
            with provider_media.multipart(body, refs['image']) as (raw,mime,size):
                result = provider_http.call(c, '/v1/videos', raw=raw, content_type=mime, content_length=size, submission=True)
        else:
            result = provider_http.call(c, '/v1/videos', body, submission=True)
    return task_result(c, result, submitting=True)


def poll(c, identifier):
    if c['type']=='runninghub':return __import__('runninghub').poll(c,identifier)
    if c['type']=='compshare-h3':return __import__('compshare_h3').poll(c,identifier)
    raw_identifier = str(identifier)
    identifier = quote(raw_identifier, safe='')
    if c['type'] == 'grsai': result = provider_http.call(c, '/v1/draw/result', {'id': raw_identifier})
    elif c['type'] == 'autodl': result = provider_http.call(c, '/api/v1/comfyui/comfyui_workflow/result/' + identifier)
    else: result = provider_http.call(c, '/v1/videos/' + identifier)
    return task_result(c, result, remote_id=raw_identifier)


def open_download(c, url):
    if c['type'] == 'compshare-h3':
        return __import__('compshare_h3').open_download(c, url)
    provider_http.http_url(url)
    h = {'User-Agent': 'LonglongAI/0.2'}
    prefix = provider_http.endpoint(c, '/v1/videos/')
    if c['type'] == 'geeknow' and url.startswith(prefix) and urlsplit(url).path.endswith('/content'):
        h.update(provider_http.headers(c))
    return build_opener(provider_http.ScopedRedirect()).open(Request(url, headers=h), timeout=120)


def test_connection(c):
    if c['type']=='runninghub':return __import__('runninghub').test_connection(c)
    if c['type']=='compshare-h3':return __import__('compshare_h3').test_connection(c)
    if c['type'] == 'bailian-voice':
        __import__('bailian_voice').check_credentials(c)
        __import__('bailian_voice').model(c.get('targetModel'))
        return dict(ok=True,scope='configuration',authentication='not_verified',details='本机凭证与模型已配置；未创建音色，平台权限和额度尚未验证。')
    if c['type'] == 'doubao-tts':
        __import__('doubao_tts').headers(c, 'local-config-check')
        return dict(ok=True,scope='configuration',authentication='not_verified',details='本机凭证与参数已配置；未请求合成，平台权限和额度尚未验证。')
    if c['type'] == 'minimax-voice':
        result=provider_http.call(c,'/v1/get_voice',dict(voice_type='voice_generation'))
        status=result.get('base_resp',{})
        if status.get('status_code')!=0:raise ValueError('MiniMax 音色查询未通过，请检查账号权限和凭证。')
        return dict(ok=True,scope='voices',details='音色列表查询成功；未执行音色生成。')
    provider_http.headers(c)  # Validate the configured environment variable before any probe.
    if c['type'] == 'geeknow':
        return provider_http.probe_model_directory(c,provider_http.call)
    # A known account task provides a stronger check than a nonexistent ID.
    if c['type'] == 'autodl' and c.get('probeTaskId'):
        identifier = c['probeTaskId']
        if not isinstance(identifier, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', identifier):
            raise ValueError('probeTaskId需要实际任务编号。')
        result = provider_http.call(c, '/api/v1/comfyui/comfyui_workflow/result/' + identifier, check_code=False)
        if str(result.get('code', '')).lower() not in {'success', '200'}:
            raise ValueError('已有任务查询未通过，请核对任务编号及当前令牌权限。')
        return dict(ok=True, scope='existing_task', taskStatus=(result.get('data') or {}).get('status'),
                    details='已成功查询指定的真实任务；未执行新的生成，余额与新工作流权限仍需单独核对。')
    # Query a deliberately nonexistent task; never use a generation endpoint as a probe.
    if c['type'] == 'grsai': result = provider_http.call(c, '/v1/draw/result', {'id': 'longlong-auth-check'}, check_code=False)
    else: result = provider_http.call(c, '/api/v1/comfyui/comfyui_workflow/result/aiqingyu-auth-check', check_code=False)
    code = str(result.get('code', '')).lower()
    if c['type'] == 'grsai' and code == '-22':
        return dict(ok=True, scope='query', authentication='not_verified', details='结果查询接口可达；测试编号不存在，未执行生成。')
    if c['type'] == 'autodl' and code in {'notfound', 'not_found', '404'}:
        return dict(ok=True, scope='query', authentication='not_verified', details='结果查询接口可达；测试编号不存在，未执行生成。')
    if code not in ({'0'} if c['type'] == 'grsai' else {'success', '200'}):
        raise ValueError('查询探测未通过，请核对密钥、权限及平台日志。')
    return dict(ok=True, scope='query', details='查询请求成功；未执行生成。')
