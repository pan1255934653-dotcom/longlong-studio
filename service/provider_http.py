"""Provider HTTP transport with explicit submission, redirect and credential policies."""
from http.client import IncompleteRead
import hashlib
import json
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import job_errors
import voice_credentials


FAILED_TASK_STATES = {'failed', 'failure', 'error', 'cancelled', 'canceled'}

def json_headers(connection):
    result={'Content-Type':'application/json'}
    env=connection.get('keyEnv')
    if env:
        token=voice_credentials.resolve(env)
        if not token:
            raise ValueError(f'服务进程尚未读取到环境变量{env}。配置后重启工作台服务即可。')
        result['Authorization']='Bearer '+token
    return result


def endpoint(c, route):
    base=c['baseUrl'].rstrip('/')
    # Accept either a provider origin or an existing /v1 URL.
    if base.endswith('/v1') and route.startswith('/v1/'):
        return base+route[3:]
    return base+route


def http_url(value):
    if not isinstance(value, str):
        raise ValueError('供应商媒体地址需要HTTP(S) URL。')
    u = urlsplit(value)
    if u.scheme not in {'http', 'https'} or not u.hostname or u.username or u.password:
        raise ValueError('供应商地址需要不含账号密码的HTTP(S) URL。')
    return value


def headers(c):
    result = json_headers(c)
    if 'Authorization' in result:
        token = result['Authorization'][7:].strip()
        if token.lower().startswith('bearer '):
            token = token[7:].strip()
        if not token or '\r' in token or '\n' in token:
            raise ValueError('密钥环境变量为空或包含换行，请检查配置。')
        result['Authorization'] = token if c['type'] == 'autodl' else 'Bearer ' + token
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, hdrs, newurl):
        return None


def http_origin(url):
    parts=urlsplit(http_url(url))
    default_port=443 if parts.scheme=='https' else 80
    return parts.scheme,parts.hostname,parts.port if parts.port is not None else default_port


class SameOriginRedirect(HTTPRedirectHandler):
    """Authenticated API reads may follow redirects only within their origin."""
    def redirect_request(self, req, fp, code, msg, hdrs, newurl):
        if req.get_method() not in {'HEAD', 'GET'} or http_origin(req.full_url)!=http_origin(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, hdrs, newurl)


class ScopedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, hdrs, newurl):
        http_url(newurl)
        next_req = super().redirect_request(req, fp, code, msg, hdrs, newurl)
        if next_req and http_origin(req.full_url)!=http_origin(newurl):
            next_req.remove_header('Authorization')
        return next_req


def error_diagnostics(result, connection, status, response_headers=None):
    """Keep vendor error fields, never echoed request bodies or credentials."""
    secret = voice_credentials.resolve(connection.get('keyEnv', ''))
    def clean(value, limit=1000):
        value = str(value)
        if secret:
            value = value.replace(secret, '[redacted]')
        value = re.sub(r'(?i)Bearer\s+[^\s,;"\'}]+', 'Bearer [redacted]', value)
        value = re.sub(r'(?i)(["\']?(?:authorization|api[_-]?key|token|secret|password)["\']?\s*[=:]\s*)["\']?[^\s,;}"\']+["\']?', r'\1[redacted]', value)
        value = re.sub(r'(data:[^,\s]+;base64,)[A-Za-z0-9+/=_-]+', r'\1[omitted]', value)
        value = re.sub(r'https?://[^\s<>"\']+', '[URL omitted]', value)
        return value[:limit]
    info = dict(httpStatus=status)
    detail = result.get('error') if isinstance(result.get('error'), dict) else {}
    base = result.get('base_resp') if isinstance(result.get('base_resp'), dict) else {}
    downstream = result if connection.get('type') == 'compshare-h3' else {}
    code = detail.get('code') if detail.get('code') is not None else result.get('code') if result.get('code') is not None else base.get('status_code')
    if downstream.get('RetCode') is not None and str(downstream['RetCode']) != '0':
        code = downstream['RetCode']
    for key, value in (
        ('code', code),
        ('message', detail.get('message') or detail.get('msg') or result.get('msg') or result.get('message') or downstream.get('Message') or result.get('error')),
        ('requestId', result.get('request_id') or result.get('requestId') or
         downstream.get('request_uuid') or
         (response_headers or {}).get('x-request-id') or (response_headers or {}).get('request-id')),
    ):
        if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value):
            info[key] = clean(value, 1000 if key == 'message' else 180)
    return info


def rejection_message(info):
    code = f' [{info["code"]}]' if info.get('code') else ''
    return '供应商拒绝请求' + code + '：' + (info.get('message') or '请核对平台日志中的参数、权限和配额。')


def open_api(req, timeout):
    return build_opener(SameOriginRedirect()).open(req,timeout=timeout)


def response_error(data, connection=None):
    if not isinstance(data,dict):
        raise job_errors.OutputParseError('供应商响应不是 JSON 对象。')
    base = data.get('base_resp', {})
    if not isinstance(base,dict):
        raise job_errors.OutputParseError('供应商响应状态格式不正确。')
    if base.get('status_code',0) not in (0,'0') or data.get('error'):
        info=error_diagnostics(data,connection or {},200)
        raise job_errors.ProviderResponseError(rejection_message(info),info)
    return data


def text_http_error(error, connection):
    """Keep useful vendor diagnostics without reflecting request dumps or secrets."""
    raw=error.read(32768)
    info=dict(httpStatus=error.code,bodySha256=hashlib.sha256(raw).hexdigest())
    secret=voice_credentials.resolve(connection.get('keyEnv',''))
    def clean(value):
        value=str(value)
        if secret:value=value.replace(secret,'[redacted]')
        value=re.sub(r'(?i)(?:Bearer\s+|sk-)[A-Za-z0-9._~-]+','[redacted]',value)
        value=re.sub(r'(?i)(authorization|api[_-]?key|token|secret|password)\s*[=:]\s*[^\s,;}]+',r'\1=[redacted]',value)
        return value[:500]
    request_id=error.headers.get('x-request-id') or error.headers.get('request-id')
    if request_id:info['requestId']=clean(request_id)
    try:payload=json.loads(raw)
    except (ValueError,UnicodeError):payload={}
    if isinstance(payload,dict):
        detail=payload.get('error',payload)
        if isinstance(detail,dict):
            for key in ('code','type','param','message'):
                if isinstance(detail.get(key),(str,int,float)):info[key]=clean(detail[key])
        elif isinstance(detail,str):info['message']=clean(detail)
    return job_errors.ProviderHTTPError(error.code,info)


def call(c, route, payload=None, *, raw=None, content_type=None, content_length=None, submission=False, check_code=True,
         extra_headers=None, allowed_codes=None):
    body = raw if raw is not None else json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    h = headers(c)
    if content_type:
        h['Content-Type'] = content_type
    if content_length is not None:
        h['Content-Length'] = str(content_length)
    for key, value in (extra_headers or {}).items():
        if not isinstance(key, str) or not isinstance(value, str) or any(ch in key + value for ch in '\r\n'):
            raise ValueError('供应商附加请求头不正确。')
        if key.lower() in {'authorization', 'host', 'content-length'}:
            raise ValueError('供应商附加请求头不能覆盖鉴权或传输头。')
        h[key] = value
    req = Request(endpoint(c, route), data=body, headers=h)
    try:
        with build_opener(NoRedirect()).open(req, timeout=c.get('timeout', 120)) as response:
            status = getattr(response, 'status', 200)
            response_headers = getattr(response, 'headers', {})
            try:
                result = json.load(response)
                if not isinstance(result, dict):
                    raise ValueError()
            except (ValueError, UnicodeError, IncompleteRead):
                if submission:
                    raise job_errors.RemotePending('提交响应无法解析，状态未知；请核对平台后恢复已有任务编号。', category='parsing') from None
                raise job_errors.OutputParseError('供应商查询响应不是JSON对象。') from None
    except HTTPError as e:
        code = e.code
        try:
            try:
                result = json.loads(e.read(32768))
            except (ValueError, UnicodeError, IncompleteRead, OSError):
                result = {}
            info = error_diagnostics(result if isinstance(result, dict) else {}, c, code, e.headers)
        finally:
            e.close()
        if submission and (code >= 500 or code == 408 or 300 <= code < 400):
            raise job_errors.RemotePending(f'提交HTTP {code}，状态未知；请先到平台核对任务。' + (' '+info['message'] if info.get('message') else ''), diagnostics=info) from None
        raise job_errors.ProviderHTTPError(code, info) from None
    if check_code:
        code = result.get('code')
        base = result.get('base_resp') if isinstance(result.get('base_resp'), dict) else {}
        base_code = base.get('status_code')
        allowed = allowed_codes if allowed_codes is not None else {None, 'success', '200'} if c['type'] == 'autodl' else {None, '0', '200', 'success'} if c['type'] == 'geeknow' else {None, '0'}
        task = result.get('task') if isinstance(result.get('task'), dict) else {}
        state = result.get('status') or result.get('state') or task.get('status') or task.get('state') or ''
        invalid_code = (str(code).lower() if code is not None else None) not in allowed
        invalid_base = (str(base_code).lower() if base_code is not None else None) not in allowed
        ret_code = result.get('RetCode') if c.get('type') == 'compshare-h3' else None
        invalid_ret = ret_code is not None and str(ret_code) != '0'
        if invalid_code or invalid_base or invalid_ret or (result.get('error') and str(state).lower() not in FAILED_TASK_STATES):
            info = error_diagnostics(result, c, status, response_headers)
            raise job_errors.ProviderResponseError(rejection_message(info), info)
    return result


def output_urls(value):
    """Read only output fields; never treat echoed input/reference URLs as results."""
    if isinstance(value, str):
        return [http_url(value)] if value.startswith(('http://', 'https://')) else []
    if isinstance(value, list):
        return list(dict.fromkeys(url for item in value for url in output_urls(item)))
    if isinstance(value, dict):
        return list(dict.fromkeys(url for key in ('url', 'video_url', 'download_url', 'output_url', 'output', 'outputs', 'results', 'result', 'video', 'videos', 'data') for url in output_urls(value.get(key))))
    return []


def json_request(c,route,data=None,method=None):
    raw = json.dumps(data).encode() if data is not None and not isinstance(data, bytes) else data
    req=Request(endpoint(c,route),data=raw,headers=json_headers(c),method=method or ('POST' if data is not None else 'GET'))
    try:
        with open_api(req,timeout=int(c.get('timeout',90))) as r:
            try: payload=json.load(r)
            except ValueError:raise job_errors.OutputParseError('服务未返回有效的 JSON 数据。') from None
            return response_error(payload,c)
    except HTTPError as e:
        # Avoid reflecting a vendor's request dump or credentials into logs.
        e.close()
        raise job_errors.ProviderHTTPError(e.code) from None


def probe_model_directory(c,read,route='/v1/models'):
    try:data=read(c,route)
    except job_errors.ProviderHTTPError as error:
        if error.status not in (404,405):raise
        detail=f'模型目录接口返回 HTTP {error.status}，尚未验证模型名称或生成权限。'
        return dict(ok=False,reachable=True,scope='models_unavailable',authentication='not_verified',message=detail,details=detail)
    rows=data.get('data') if isinstance(data,dict) else None
    if not isinstance(rows,list) or any(not isinstance(row,dict) or not isinstance(row.get('id'),str) or not row['id'].strip() for row in rows):
        raise job_errors.OutputParseError('模型目录格式不正确，未能读到有效的模型标识。')
    models={row['id'] for row in rows}
    configured={c[k] for k in ('textModel','imageModel','videoModel','audioModel') if c.get(k)}
    if not models:
        message='服务返回了空模型目录。请核对连接与账号。生成权限和额度尚未验证。'
    else:
        message=f'模型目录包含 {len(models)} 项。'
        if configured:
            message+=f'连接里填写的 {len(configured)} 个模型有 {len(configured & models)} 个列在目录中。'
        message+='未发起生成，生成权限和额度尚未验证。'
    return dict(ok=bool(models),reachable=True,scope='models',modelCount=len(models),details=message)
