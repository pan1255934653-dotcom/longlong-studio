"""Doubao TTS V3 SSE. No reconnection or automatic resubmission after dispatch.

Contract: https://www.volcengine.com/docs/6561/1598757 (2026-10-24).
"""
import workspace_runtime
import provider_http
import job_errors
import base64
import json
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

DEFAULT_SPEAKER = 'zh_female_shuangkuaisisi_uranus_bigtts'
RESOURCES = {'seed-tts-2.0', 'seed-tts-1.0', 'seed-tts-1.0-concurr',
             'seed-icl-2.0', 'seed-icl-1.0', 'seed-icl-1.0-concurr'}


def parameters(values):
    from provider_inputs import integer
    resource = values.get('resourceId', 'seed-tts-2.0')
    speaker = values.get('speaker', DEFAULT_SPEAKER)
    if not isinstance(resource, str) or resource not in RESOURCES: raise ValueError('请选择豆包支持的模型资源。')
    if not isinstance(speaker, str) or not speaker.strip() or len(speaker) > 200:
        raise ValueError('请填写豆包音色 ID。')
    return dict(resourceId=resource, speaker=speaker.strip(),
                speechRate=integer(values.get('speechRate', 0), '语速', -50, 100),
                loudness=integer(values.get('loudness', 0), '音量', -50, 100))


def prepare(job):
    req = job['request']
    if job['kind'] != 'audio' or job.get('assetId') or req.get('workflow'):
        raise ValueError('豆包 TTS 请在分镜配音中使用，无需配音工作流。')
    text = req['compiled'].get('prompt', '')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('请填写配音台词。')
    req['parameters'].update(parameters({**req['provider'], **req['parameters']}))
    if req['parameters'].get('mediaSlots') or req['compiled'].get('references') or req['compiled'].get('voices'):
        raise ValueError('豆包 TTS 使用音色 ID，不接收本次上传的参考音频。')


def headers(c, identifier):
    from voice_credentials import resolve
    key = resolve(c.get('keyEnv', ''))
    if not key or any(ch in key for ch in '\r\n'):
        raise ValueError('请先在豆包 TTS 插件中配置 API Key。')
    return {'Content-Type': 'application/json', 'Accept': 'text/event-stream',
            'X-Api-Key': key, 'X-Api-Resource-Id': c.get('resourceId', 'seed-tts-2.0'),
            'X-Api-Request-Id': identifier, 'X-Control-Require-Usage-Tokens-Return': 'text_words'}


def submit(c, job, check=lambda: None):
    from provider_http import NoRedirect
    prepare(job)
    req = job['request']; params = req['parameters']
    body = dict(user=dict(uid='longlong-local'), req_params=dict(text=req['compiled']['prompt'],
                speaker=params['speaker'], audio_params=dict(format='mp3', sample_rate=24000,
                speech_rate=params['speechRate'], loudness_rate=params['loudness'])))
    request = Request(provider_http.endpoint(c, '/api/v3/tts/unidirectional/sse'),
                      data=json.dumps(body, ensure_ascii=False).encode(),
                      headers=headers({**c, 'resourceId': params['resourceId']}, job['id']))
    audio = bytearray(); size = 0; usage = {}; event = []; complete = False

    def consume():
        nonlocal complete, usage
        if not event: return
        data = json.loads('\n'.join(event)); event.clear()
        if not isinstance(data, dict) or type(data.get('code')) is not int: raise ValueError()
        code = data['code']
        if code not in {0, 20000000}:
            if code >= 50000000 or audio: raise job_errors.RemotePending('豆包返回异常，提交结果未知，请到平台核对后再操作。')
            # Recognize a known authentication failure without reflecting raw
            # provider messages, which may contain credentials or request text.
            if str(data.get('message', '')).strip().casefold() == 'invalid x-api-key':
                raise job_errors.ProviderResponseError(f'豆包语音 API Key 无效（{code}），请在 AI 服务的豆包 TTS 设置中更新为豆包语音新版控制台的 API Key。')
            raise job_errors.ProviderResponseError(f'豆包拒绝请求（{code}），请核对音色权限、额度和参数。')
        encoded = data.get('data')
        if encoded is not None and not isinstance(encoded, str): raise ValueError()
        if encoded:
            audio.extend(base64.b64decode(encoded, validate=True))
            if len(audio) > workspace_runtime.store.MAX_MEDIA: raise ValueError()
        if code == 20000000:
            complete = True
            returned = data.get('usage', {})
            if isinstance(returned, dict) and type(returned.get('text_words')) is int and returned['text_words'] >= 0:
                usage = dict(text_words=returned['text_words'])

    check()
    try:
        with build_opener(NoRedirect()).open(request, timeout=c.get('timeout', 120)) as response:
            while True:
                check()
                line = response.readline(2 * 1024 * 1024)
                if not line: break
                size += len(line)
                if size > workspace_runtime.store.MAX_MEDIA * 2 or len(line) >= 2 * 1024 * 1024: raise ValueError()
                line = line.decode('utf-8').rstrip('\r\n')
                if not line:
                    consume()
                    if complete: break
                elif line.startswith('data:'): event.append(line[5:].lstrip(' '))
            if event and not complete: consume()
    except job_errors.Stopped as error:
        error.submission_unknown = True
        raise
    except HTTPError as error:
        code = error.code; error.close()
        if code >= 500 or code == 408 or 300 <= code < 400:
            raise job_errors.RemotePending(f'豆包提交 HTTP {code}，结果未知，请先到平台核对。') from None
        raise job_errors.ProviderHTTPError(code) from None
    except (ValueError, OSError, URLError, HTTPException) as error:
        if isinstance(error, job_errors.ProviderResponseError): raise
        raise job_errors.RemotePending('豆包响应中断或无法解析，结果未知，请先到平台核对，避免重复生成。', category='parsing') from None
    if not complete or not audio:
        raise job_errors.RemotePending('豆包未返回完整音频，结果未知，请先到平台核对。', category='parsing')
    return dict(base64=[base64.b64encode(audio).decode()], usage=usage)
