"""RunningHub saved workflows and official task API."""
import provider_media
import provider_http
import job_errors
import json
import re
from urllib.parse import urlsplit
from pathlib import Path

import comfy_workflows as C
import comfy_graph

ORIGIN = 'https://www.runninghub.cn'
def workflow_id(link):
    value = str(link or '').strip()
    if re.fullmatch(r'\d{10,25}', value):return value
    url = urlsplit(value)
    if url.scheme != 'https' or url.hostname not in {'www.runninghub.cn','runninghub.cn'} or url.username or url.password or url.port:
        raise ValueError('请粘贴 RunningHub 国内站的工作流链接，或工作流 ID。')
    match = re.fullmatch(r'/(?:workflow|workflow-detail|post)/(\d{10,25})/?', url.path)
    if not match:raise ValueError('请复制工作流详情页的链接（/workflow/…）。AI 应用和模型 API 链接暂不支持。')
    return match[1]


def key(c):
    if c.get('baseUrl','').rstrip('/') != ORIGIN:
        raise ValueError('RunningHub 连接请使用国内站官方地址。')
    token = __import__('voice_credentials').resolve(c.get('keyEnv'))
    if not token:raise ValueError('请先填写 RunningHub API Key。')
    return token


def call(c, route, payload=None, **kwargs):
    key(c)
    return provider_http.call(c, route, payload, **kwargs)


def test_connection(c):
    call(c, '/uc/openapi/accountStatus', dict(apikey=key(c)))
    return dict(ok=True, scope='account', details='RunningHub 账号连接成功。')


def validate(w):
    workflow_id(w.get('workflowId'))
    if w.get('kind') not in {'image','video'}:raise ValueError('RunningHub 工作流请选择图片或视频输出。')
    if w.get('instanceType','default') not in {'default','plus','ultra'}:raise ValueError('请选择 RunningHub 支持的运行规格。')
    comfy_graph.validate_workflow(w)


def prepare(job):
    c=job['request']['provider'];w=job['request'].get('workflow')
    if not w or w.get('type')!='runninghub' or w.get('connectionId')!=c['id']:
        raise ValueError('请选择当前 RunningHub 账号已添加的工作流。')
    if job['kind']!=w.get('kind'):raise ValueError('工作流输出类型与生成任务不匹配。')
    validate(w)
    C.prepare(job)
    if any(n['class_type'] in {'MiniMaxH3ReferenceToVideo','RHMiniMaxH3RefGen'} for n in w['prompt'].values()):
        duration=job['request']['parameters'].get('duration',job['request']['compiled'].get('duration',6))
        if not isinstance(duration,(int,float)) or not 0<duration<=15:raise ValueError('这条 H3 工作流时长需要在 0 到 15 秒之间。')


def upload(c, identifier):
    with provider_media.multipart({},[identifier],file_field='file',
            filename_for=lambda mid,m: mid+Path(m['file']).suffix) as (raw,mime,size):
        result=call(c,'/openapi/v2/media/upload/binary',raw=raw,content_type=mime,content_length=size)
    path=(result.get('data') or {}).get('fileName')
    if not isinstance(path,str) or not path:raise ValueError('RunningHub 未返回上传素材的文件名。')
    return path


def submit(c, job, check=lambda:None):
    prepare(job)
    def send_media(mid):
        check();return upload(c,mid)
    graph=C.compile_graph(job,send_media)
    ratio=job['request']['parameters'].get('ratio') or job['request']['compiled'].get('ratio')
    ratios={'16:9':'16:9 (Widescreen)','9:16':'9:16 (Portrait Widescreen)','1:1':'1:1 (Square)','4:3':'4:3 (Standard)','3:4':'3:4 (Portrait Standard)','21:9':'21:9 (Ultrawide)'}
    # Keep the selected pixel budget; change only the shot's aspect ratio.
    for node in graph.values():
        if node['class_type']=='ResolutionSelector' and ratio in ratios:
            node['inputs']['aspect_ratio']=ratios[ratio]
        elif node['class_type']=='RHMiniMaxH3RefGen' and ratio in ratios:
            node['inputs']['aspect_ratio']=ratio
    w=job['request']['workflow'];check()
    result=call(c,'/task/openapi/create',dict(apiKey=key(c),workflowId=w['workflowId'],
                workflow=json.dumps(graph,ensure_ascii=False),nodeInfoList=[],instanceType=w.get('instanceType','default')),submission=True)
    data=result.get('data') or {};identifier=data.get('taskId')
    if not identifier:raise job_errors.RemotePending('RunningHub 未返回任务编号，请先在平台核对任务，避免重复生成。',category='parsing')
    return dict(remoteId=str(identifier),done=False,remoteStatus=str(data.get('taskStatus') or 'QUEUED').lower())


def poll(c, identifier):
    result=call(c,'/openapi/v2/query',dict(taskId=str(identifier)))
    status=str(result.get('status','')).upper()
    if status=='FAILED':raise job_errors.RemoteFailure('RunningHub 任务失败，请在平台查看原因（'+str(result.get('errorCode') or 'FAILED')[:100]+'）。')
    if status=='SUCCESS':
        urls=[provider_http.http_url(x['url']) for x in result.get('results') or [] if isinstance(x,dict) and x.get('url')]
        if not urls:raise job_errors.RemoteFailure('RunningHub 已完成，但没有可下载的图片或视频。')
        return dict(done=True,remoteId=str(identifier),remoteStatus='success',urls=urls)
    if status not in {'QUEUED','RUNNING','PENDING'}:raise job_errors.OutputParseError('RunningHub 返回了未知任务状态，请稍后继续查询。')
    return dict(done=False,remoteId=str(identifier),remoteStatus=status.lower())
