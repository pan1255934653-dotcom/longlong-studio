"""Bailian voice design (voice-enrollment/create_voice), verified 2026-10-24.

https://help.aliyun.com/zh/model-studio/voice-design-api-references
Preview/configuration checks are local; submit is the only creation request.
"""
import provider_http
import job_errors
import base64
import binascii
from voice_design import SAMPLE_TEXT

DEFAULT_MODEL = 'qwen-audio-3.0-tts-flash'
MODELS = ('qwen-audio-3.0-tts-flash', 'qwen-audio-3.1-tts-flash',
          'qwen-audio-3.1-tts-plus', 'qwen-audio-3.0-tts-plus',
          'cosyvoice-v3.5-plus', 'cosyvoice-v3.5-flash', 'cosyvoice-v3-plus', 'cosyvoice-v3-flash')
ROUTE = '/api/v1/services/audio/tts/customization'


def model(value):
    if not isinstance(value, str) or value not in MODELS:
        raise ValueError('请选择百炼支持声音设计的目标模型。')
    return value


def prepare(job):
    req = job['request']
    if job['kind'] != 'audio' or not job.get('assetId'):
        raise ValueError('百炼声音设计请在人物卡或独立声音资产中使用。')
    if req.get('workflow'):
        raise ValueError('百炼声音设计无需选择配音工作流。')
    prompt = req['compiled'].get('prompt')
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 500:
        raise ValueError('百炼声音描述需要 1–500 字，请精简人物声音特点。')
    params = req['parameters']
    text = params.setdefault('previewText', SAMPLE_TEXT)
    if not isinstance(text, str) or not 15 <= len(text.strip()) <= 200:
        raise ValueError('百炼试听文字需要 15–200 字。')
    params['targetModel'] = model(params.get('targetModel', req['provider'].get('targetModel', DEFAULT_MODEL)))
    if req['compiled'].get('references') or req['compiled'].get('voices'):
        raise ValueError('百炼声音设计按人物文字描述生成，无需上传参考录音。')


def check_credentials(connection):
    if not provider_http.headers(connection).get('Authorization'):
        raise ValueError('请先配置百炼北京地域的 API Key。')


def submit(connection, job):
    prepare(job)
    check_credentials(connection)
    req = job['request']; params = req['parameters']
    result = provider_http.call(connection, ROUTE, dict(model='voice-enrollment', input=dict(
        action='create_voice', target_model=params['targetModel'],
        voice_prompt=req['compiled']['prompt'].strip(), preview_text=params['previewText'].strip(),
        prefix='longlong'), parameters=dict(sample_rate=24000, response_format='wav')), submission=True)
    output = result.get('output')
    output = output if isinstance(output, dict) else {}
    voice_id = output.get('voice_id')
    preview = output.get('preview_audio')
    encoded = preview.get('data') if isinstance(preview, dict) else None
    if not isinstance(voice_id, str) or not voice_id.strip() or not isinstance(encoded, str) or not encoded:
        raise job_errors.RemotePending('百炼未返回完整的音色与试听音频，请先到平台核对，避免重复创建。', category='parsing')
    if output.get('target_model') not in (None, params['targetModel']):
        raise job_errors.RemotePending('百炼返回的音色模型与请求不一致，请到平台核对。', category='parsing')
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw: raise ValueError()
    except (ValueError, binascii.Error):
        raise job_errors.RemotePending('百炼试听音频编码无效，请先到平台核对，避免重复创建。', category='parsing') from None
    return dict(base64=[encoded], voiceId=voice_id, targetModel=params['targetModel'],
                providerType='bailian-voice', usage=result.get('usage') or {}, providerRequestId=result.get('request_id'))
