"""MiniMax voice design; preview only validates, submit is the sole paid call.

Contract: https://platform.minimax.cn/docs/api-reference/voice-design-design
Verified 2026-10-24. Text describes the voice; preview_text supplies sample words.
"""
import provider_http
import job_errors
import base64

SAMPLE_TEXT = '你好，很高兴认识你。今天的故事，就从这里开始。'


def prepare(job):
    req = job['request']
    if job['kind'] != 'audio' or not job.get('assetId'):
        raise ValueError('音色设计请在人物或独立声音资产中使用。')
    if req.get('workflow'): raise ValueError('音色设计不使用配音工作流。')
    prompt = req['compiled'].get('prompt')
    if not isinstance(prompt, str) or not prompt.strip(): raise ValueError('请填写音色描述。')
    text = req['parameters'].setdefault('previewText', SAMPLE_TEXT)
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 500:
        raise ValueError('试听文字需要 1–500 字。')
    if req['compiled'].get('references') or req['compiled'].get('voices'):
        raise ValueError('音色设计按文字生成，无需上传参考音频。')


def submit(connection, job):
    prepare(job)
    req = job['request']
    result = provider_http.call(connection, '/v1/voice_design',
                    dict(prompt=req['prompt'], preview_text=req['parameters']['previewText']), submission=True)
    status = result.get('base_resp')
    if not isinstance(status, dict) or not isinstance(status.get('status_code'), int):
        raise job_errors.RemotePending('音色提交响应缺少有效状态，请先到平台核对，避免重复生成。', category='parsing')
    if status['status_code']:
        raise job_errors.ProviderResponseError(f'音色服务拒绝请求（{status["status_code"]}），请核对平台权限、配额和参数。')
    encoded = result.get('trial_audio')
    if not isinstance(encoded, str) or not encoded:
        raise job_errors.RemotePending('音色服务未返回试听音频，请先到平台核对，避免重复生成。', category='parsing')
    try: raw = bytes.fromhex(encoded)
    except ValueError: raise job_errors.RemotePending('音色服务返回的试听音频编码无效，请先到平台核对。', category='parsing') from None
    if not raw: raise job_errors.RemotePending('音色服务返回了空试听音频，请先到平台核对。', category='parsing')
    return dict(base64=[base64.b64encode(raw).decode()], voiceId=result.get('voice_id'))
