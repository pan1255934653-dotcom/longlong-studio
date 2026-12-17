"""OpenAI-compatible chat, images, video jobs and speech, with local credentials."""
import provider_media
import workspace_runtime
import provider_http
import provider_inputs
import job_errors
import base64
import json
import math
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener


PATHS = dict(textPath='/v1/chat/completions', imagePath='/v1/images/generations',
             imageEditPath='/v1/images/edits', videoPath='/v1/videos',
             audioPath='/v1/audio/speech', modelsPath='/v1/models')
KINDS = ('text', 'image', 'video', 'audio')


def configure(c):
    base = c.get('baseUrl', '')
    if not isinstance(base, str): raise ValueError('请填写 API 接口地址。')
    base = base.strip().rstrip('/')
    parsed = urlsplit(base)
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or re.search(r'[\s\\]', base):
        raise ValueError('API 地址需要 http:// 或 https://，不能包含密钥、查询参数或账号密码。')
    for suffix in PATHS.values():
        if base.endswith(suffix):
            base = base[:-len(suffix)] + '/v1'
            break
    c['baseUrl'] = base
    for key, default in PATHS.items():
        value = c.get(key) or default
        if not isinstance(value, str) or not re.fullmatch(r'/[A-Za-z0-9_./-]+', value) or value.startswith('//') or '..' in value:
            raise ValueError('接口路径需要以 / 开头的相对路径。')
        c[key] = value.rstrip('/')
    for kind in KINDS:
        value = c.get(kind+'Model', '')
        if not isinstance(value, str) or len(value) > 250 or any(ch in value for ch in '\r\n\x00'):
            raise ValueError('模型名称需要单行文本。')
        c[kind+'Model'] = value.strip()
    if not any(c[k+'Model'] for k in KINDS): raise ValueError('请至少填写一种模型。')
    for key, default, minimum, maximum in [('timeout',120,1,3600),('pollInterval',3,.1,120),('pollTimeout',1800,1,86400)]:
        value = c.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int,float)) or not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError(key+' 超出可用范围。')
        c[key] = value
    c.setdefault('textTokenField', 'max_completion_tokens')
    if c['textTokenField'] not in {'max_tokens','max_completion_tokens'}: raise ValueError('文字长度参数不正确。')
    if not isinstance(c.get('textStream', True), bool): raise ValueError('流式输出设置不正确。')
    for key in ('imageSize','videoSize'):
        value = c.get(key, '')
        if value and (not isinstance(value,str) or not re.fullmatch(r'[1-9][0-9]{1,4}x[1-9][0-9]{1,4}|auto', value)):
            raise ValueError('尺寸请填写宽x高，例如 1024x1024。')
    c.setdefault('videoSeconds', 8)
    provider_inputs.integer(c['videoSeconds'], '默认视频时长', 1, 120)
    c.setdefault('audioVoice', 'alloy')
    if not isinstance(c['audioVoice'], str) or not c['audioVoice'].strip() or len(c['audioVoice']) > 250:
        raise ValueError('请填写音色名称或 ID。')


def prepare(job):
    req = job['request']; c = req['provider']; params = req['parameters']; kind = job['kind']
    if kind not in KINDS or not c.get(kind+'Model'): raise ValueError('这个自定义 API 尚未配置当前类型的模型。')
    model = params.get('model') or c[kind+'Model']
    if not isinstance(model,str) or not model.strip(): raise ValueError('模型名称不能为空。')
    params['model'] = model.strip()
    refs = provider_inputs.references(req['compiled'])
    if kind in {'image','video'} and (refs['audio'] or refs['video']):
        raise ValueError('当前兼容接口仅支持图片参考；请移除音频或视频参考，或选择多模态工作流。')
    if kind == 'video' and len(refs['image']) > 1: raise ValueError('当前视频接口支持一张参考图，请选择一张图片或改用多参考工作流。')
    if kind == 'image': params['count'] = provider_inputs.integer(params.get('count',1), '图片数量', 1, 10)
    if kind in {'image','video'}:
        size = params.get('size') or params.get('resolution') or c.get(kind+'Size')
        if not size and kind == 'video': size = '720x1280' if req['compiled'].get('ratio') == '9:16' else '1280x720'
        if size:
            if not isinstance(size,str) or not re.fullmatch(r'[1-9][0-9]{1,4}x[1-9][0-9]{1,4}|auto', size):
                raise ValueError('此接口的尺寸需要宽x高，例如 1280x720；请按服务商支持的尺寸填写。')
            params['size'] = size
    if kind == 'video': params['duration'] = provider_inputs.integer(params.get('seconds',params.get('duration',c.get('videoSeconds',8))), '视频时长', 1, 120)
    if kind == 'audio':
        params['voice'] = params.get('voice') or c.get('audioVoice','alloy')
        if not isinstance(params['voice'],str) or not params['voice'].strip(): raise ValueError('请填写音色名称或 ID。')
        speed = params.get('speed',1)
        if isinstance(speed,bool) or not isinstance(speed,(int,float)) or not math.isfinite(speed) or not .25 <= speed <= 4: raise ValueError('语速需要在 0.25 到 4 之间。')
        params['speed'] = speed
        fmt = params.get('response_format','mp3')
        if fmt not in {'mp3','wav','opus','aac','flac'}: raise ValueError('音频格式支持 mp3、wav、opus、aac、flac。')
        params['response_format'] = fmt


def speech(c, body):
    req = Request(provider_http.endpoint(c,c.get('audioPath',PATHS['audioPath'])),data=json.dumps(body).encode(),headers=provider_http.json_headers(c))
    try:
        with build_opener(provider_http.NoRedirect()).open(req,timeout=c.get('timeout',120)) as response:
            raw = response.read(workspace_runtime.store.MAX_MEDIA+1)
            if len(raw)>workspace_runtime.store.MAX_MEDIA: raise job_errors.RemotePending('音频结果超过单文件限制，请缩短台词后新建任务。')
            if response.headers.get_content_type() not in {'application/octet-stream','audio/mpeg','audio/mp3','audio/wav','audio/x-wav','audio/ogg','audio/opus','audio/aac','audio/flac','audio/x-flac'}:
                try: payload=json.loads(raw)
                except (ValueError,UnicodeError): payload={}
                info=provider_http.error_diagnostics(payload if isinstance(payload,dict) else {},c,200)
                raise job_errors.ProviderResponseError(info.get('message') or '语音接口没有返回音频文件。',info)
    except HTTPError as error:
        failure=provider_http.text_http_error(error,c);error.close()
        if error.code>=500 or error.code==408 or 300<=error.code<400:
            raise job_errors.RemotePending('语音提交状态未知，请先核对平台，避免重复扣费。',diagnostics=failure.diagnostics) from None
        raise failure from None
    if not raw: raise job_errors.RemotePending('语音接口返回空文件，请先核对平台结果。',category='parsing')
    return dict(done=True,base64=[base64.b64encode(raw).decode()])


def video_result(c, data, identifier=None):
    status = str(data.get('status','')).lower()
    if status in {'failed','cancelled','canceled','error'}:
        info=provider_http.error_diagnostics(data,c,200)
        raise job_errors.RemoteFailure(info.get('message') or '视频任务生成失败，请查看服务商任务记录。')
    identifier = data.get('id') or identifier
    if identifier is not None and (not isinstance(identifier,str) or not identifier or len(identifier)>256): raise job_errors.OutputParseError('视频任务编号无效。')
    urls = provider_http.output_urls({k:data[k] for k in ('url','video_url','output','outputs','result') if k in data})
    if status in {'completed','succeeded','success'} and not urls and identifier:
        urls=[provider_http.endpoint(c,c.get('videoPath',PATHS['videoPath'])+'/'+quote(identifier,safe='')+'/content')]
    if urls and status in {'','completed','succeeded','success'}:
        return dict(done=True,remoteId=identifier,urls=urls,remoteStatus=status,usage=data.get('usage',{}))
    if not identifier: raise job_errors.RemotePending('视频提交响应缺少任务编号，请先核对平台，避免重复扣费。',category='parsing')
    return dict(done=False,remoteId=identifier,remoteStatus=status or 'queued')


def submit(c,job,check=lambda:None):
    prepare(job);check()
    req=job['request']; params=req['parameters']; item=req['compiled']; kind=job['kind']
    body=dict(model=params['model'],prompt=item['prompt'])
    refs=provider_inputs.references(item)['image']
    if kind=='audio':
        body=dict(model=params['model'],input=item['prompt'],voice=params['voice'],speed=params['speed'],response_format=params['response_format'])
        if params.get('instructions'): body['instructions']=params['instructions']
        return speech(c,body)
    if params.get('size'): body['size']=params['size']
    if kind=='image':
        body['n']=params['count']
        for key in ('quality','style','background','output_format','response_format'):
            if params.get(key): body[key]=params[key]
        if refs:
            with provider_media.multipart(body,refs,file_field='image' if len(refs)==1 else 'image[]') as (raw,mime,size):
                data=provider_http.call(c,c.get('imageEditPath',PATHS['imageEditPath']),raw=raw,content_type=mime,content_length=size,submission=True)
        else: data=provider_http.call(c,c.get('imagePath',PATHS['imagePath']),body,submission=True)
        values=data.get('data') or []
        if not isinstance(values,list): raise job_errors.RemotePending('图片结果无法解析，请核对平台结果。',category='parsing')
        urls=[provider_http.http_url(v['url']) for v in values if isinstance(v,dict) and v.get('url')]
        encoded=[v['b64_json'] for v in values if isinstance(v,dict) and isinstance(v.get('b64_json'),str) and v['b64_json']]
        if not urls and not encoded: raise job_errors.RemotePending('图片接口未返回图片，请核对平台结果。',category='parsing')
        return dict(done=True,urls=urls,base64=encoded,usage=data.get('usage',{}))
    if kind=='video':
        body['seconds']=str(params['duration'])
        with provider_media.multipart(body,refs) as (raw,mime,size):
            data=provider_http.call(c,c.get('videoPath',PATHS['videoPath']),raw=raw,content_type=mime,content_length=size,submission=True)
        return video_result(c,data)
    raise ValueError('当前类型不使用媒体生成接口。')


def poll(c,identifier):
    return video_result(c,provider_http.call(c,c.get('videoPath',PATHS['videoPath'])+'/'+quote(str(identifier),safe='')),str(identifier))


def open_download(c,url):
    provider_http.http_url(url)
    headers={'User-Agent':'LonglongAI/0.2'}
    prefix=provider_http.endpoint(c,c.get('videoPath',PATHS['videoPath'])+'/')
    if url.startswith(prefix) and urlsplit(url).path.endswith('/content'):
        headers.update(provider_http.json_headers(c))
    return build_opener(provider_http.ScopedRedirect()).open(Request(url,headers=headers),timeout=120)


def test_connection(c):
    return provider_http.probe_model_directory(c,provider_http.call,c.get('modelsPath',PATHS['modelsPath']))
