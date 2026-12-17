"""Provider failure types, public diagnostics and legacy submission recovery."""
import http.client
import json
import re
from urllib.error import URLError


class RemotePending(Exception):
    def __init__(self, message, category='provider', diagnostics=None):
        super().__init__(message)
        self.error_category = category
        self.diagnostics = diagnostics or {}


class RemoteFailure(Exception):
    """The remote task reached a terminal state without a usable result."""
    pass


class ProviderHTTPError(ValueError):
    def __init__(self, status, diagnostics=None):
        self.status = status
        self.diagnostics = diagnostics or {'httpStatus':status}
        detail=self.diagnostics.get('message') or self.diagnostics.get('code')
        super().__init__(f'供应商HTTP {status}'+('：'+str(detail) if detail else '，请查看连接、配额或请求参数。'))


class ProviderResponseError(ValueError):
    def __init__(self, message, diagnostics=None):
        super().__init__(message)
        self.diagnostics = diagnostics or {}


class OutputParseError(ValueError):
    pass


class Stopped(Exception):
    pass


def unknown_submission(message,category='provider',diagnostics=None):
    error=RemotePending(message,category=category,diagnostics=diagnostics)
    error.submission_unknown=True
    return error


NEXT_STEPS = {
    'contract': '请修正参数或素材引用后新建任务。',
    'provider': '请查看供应商任务与配额；已有任务号可继续查询。',
    'network': '请检查连接；有任务号时继续查询，无任务号时先核对供应商结果。',
    'parsing': '原始结果已保留，请检查输出格式后再采用。',
    'cancelled': '本机等待已停止；已提交的远端任务可能仍在运行。',
}


def error_details(error, stage, category=None):
    if category is None:
        if getattr(error, 'error_category', None): category = error.error_category
        elif isinstance(error, Stopped): category = 'cancelled'
        elif isinstance(error, FileNotFoundError): category = 'contract'
        elif isinstance(error, (RemoteFailure, ProviderHTTPError, ProviderResponseError)): category = 'provider'
        elif isinstance(error, (TimeoutError, URLError, OSError, http.client.HTTPException, RemotePending)): category = 'network'
        elif isinstance(error, (json.JSONDecodeError, OutputParseError)) or stage == 'apply': category = 'parsing'
        else: category = 'contract' if isinstance(error, ValueError) or stage == 'preflight' else 'provider'
    result = dict(errorCategory=category, errorSummary=str(error)[:1500], errorStage=stage,
                  errorNextStep=NEXT_STEPS[category])
    if getattr(error, 'diagnostics', None):
        result['providerError'] = dict(error.diagnostics)
    return result


def unconfirmed_submission(job):
    if job.get('submissionUnknown') or job.get('status')=='unknown':return True
    if job.get('status') not in {'failed','paused','cancelled'}:return False
    provider=(job.get('request',{}).get('provider') or {}).get('type')
    if provider not in {'minimax','openai','comfyui'}:return False
    # Older records kept the submit error in the event but did not set submissionUnknown.
    # A later pause can overwrite top-level diagnostics. Only inspect a failed submit.
    failures=[event for event in (job.get('events') or []) if event.get('status')=='failed']
    if not failures and job.get('status')=='failed':failures=[job]
    attempts=job.get('textResponses') or []
    latest=attempts[-1] if attempts and isinstance(attempts[-1],dict) else {}
    for event in failures:
        if event.get('errorStage')!='submit':continue
        status=(event.get('providerError') or {}).get('httpStatus')
        if isinstance(status,int) and not isinstance(status,bool) and status>=300:
            if 300<=status<400 or status==408 or status>=500:return True
            continue  # Keep explicit authorization or rate-limit refusals retryable.
        partial=job.get('partial')
        if job.get('kind')=='text' and ((isinstance(partial,str) and partial.strip()) or job.get('finishReason')):continue
        if event.get('errorCategory')=='parsing':return True
        summary=event.get('errorSummary') or ''
        if provider=='comfyui' and event.get('errorCategory')=='contract' and summary.startswith('工作流节点校验失败：'):
            # Older versions discarded the accepted prompt_id whenever node_errors was present.
            return True
        if (job.get('kind')=='text' and latest.get('status')=='incomplete' and not latest.get('finishReason')
                and event.get('errorCategory')=='provider'):
            # The old stream recorder persisted incomplete attempts even for explicit vendor refusals.
            if not summary.startswith(('供应商返回','供应商拒绝请求')):return True
        if event.get('errorCategory')=='provider' and (summary=='list index out of range'
                or re.fullmatch(r"'(?:NoneType|list|str|bool|int)' object has no attribute '(?:get|items)'",summary)):
            return True
    return False
