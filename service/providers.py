"""Provider dispatch, shared media transfer and local plugins; no credentials in state."""
import comfy_graph
import configuration_catalog
import provider_media
import provider_inputs
import hashlib
import media_publication
import workspace_media
import workspace_runtime
import provider_http
# Readiness scripts from older updater images import both names from providers.
from provider_http import json_request as request, probe_model_directory
import job_errors
import base64
from copy import deepcopy
import http.client
import json
import math
import mimetypes
import os
from pathlib import Path
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, build_opener



def submit_request(c,route,data):
    try:return provider_http.json_request(c,route,data)
    except job_errors.ProviderHTTPError as error:
        if 300<=error.status<400 or error.status==408 or error.status>=500:
            raise job_errors.unknown_submission(f'提交返回 HTTP {error.status}，请先到平台核对任务。',
                                     diagnostics=error.diagnostics) from None
        raise
    except (job_errors.OutputParseError,http.client.IncompleteRead):
        raise job_errors.unknown_submission('提交回执无法读取，请先核对平台任务。',category='parsing') from None


def accepted_task_id(value,service):
    if not isinstance(value,str) or not value.strip() or len(value)>256 or any(ord(ch)<32 for ch in value):
        raise job_errors.unknown_submission(f'{service} 未返回有效任务号，请先核对平台任务。',category='parsing')
    return value


def submit_minimax(c,job):
    provider_inputs.prepare_minimax(c,job)
    item=job['request']['compiled'];params=job['request'].get('parameters',{})
    if job['kind']=='image':
        prompt=item['prompt']
        body=dict(model=params.get('model') or c.get('imageModel') or 'image-01',prompt=prompt,aspect_ratio=item['ratio'],response_format='url',n=int(params.get('count',1)))
        images=[r for r in item['references'] if r['type']=='image']
        if images:body['subject_reference']=[dict(type='character',image_file=provider_media.data_url(r['mediaId'])) for r in images]
        if params.get('seed') is not None:body['seed']=int(params['seed'])
        result=submit_request(c,'/v1/image_generation',body)
        output=result.get('data')
        if not isinstance(output,dict):raise job_errors.unknown_submission('图片提交回执缺少结果，请核对平台任务。',category='parsing')
        urls=output.get('image_urls',[]);encoded=output.get('image_base64',[])
        if not all(isinstance(items,list) and all(isinstance(item,str) and item.strip() for item in items) for items in (urls,encoded)) or not (urls or encoded):
            raise job_errors.unknown_submission('图片提交回执没有可用的结果地址或图片数据，请核对平台任务。',category='parsing')
        return dict(urls=urls,base64=encoded,usage=result.get('metadata',{}))
    content=[dict(type='text',text=item['prompt'])]
    mode,refs=provider_inputs.minimax_references(item,params)
    media=[]
    encoded = {}
    def reference_url(identifier):
        if identifier not in encoded:
            encoded[identifier] = provider_media.data_url(identifier)
        return encoded[identifier]
    for r in refs:
        media.append(dict(type=r['type']+'_url',**{r['type']+'_url':dict(url=reference_url(r['mediaId']))},role=r['role']))
    audio_urls = {entry['audio_url']['url'] for entry in media if 'audio_url' in entry}
    for voice in item['voices']:
        url = reference_url(voice['mediaId'])
        if url not in audio_urls:
            media.append(dict(type='audio_url',audio_url=dict(url=url),role='reference_audio'))
            audio_urls.add(url)
    if mode in {'first_frame','first_last'} and any(x['role'].startswith('reference_') for x in media):
        raise ValueError('首尾帧路线与多参考路线不能混用，请调整本次参考或模式。')
    if sum(x.get('role')=='first_frame' for x in media)>1 or sum(x.get('role')=='last_frame' for x in media)>1:raise ValueError('首帧和尾帧各只能绑定一个实际图像。')
    model=params.get('model') or c.get('videoModel') or 'MiniMax-H3';duration=params.get('duration',item['duration'])
    body=dict(model=model,content=content+media,resolution=params.get('resolution','768P'),duration=int(duration),ratio='adaptive' if mode in {'first_frame','first_last'} and media else item['ratio'])
    encoded_body = json.dumps(body).encode()
    if len(encoded_body)>64*1024**2:raise ValueError('本次多模态请求超过H3接口64MB限制，请减少参考长度或大小。')
    result=submit_request(c,'/v2/video_generation',encoded_body)
    task_id=result.get('task_id')
    if not task_id and isinstance(result.get('task'),dict):task_id=result['task'].get('id')
    if type(task_id) is int and task_id>0:task_id=str(task_id)
    return dict(remoteId=accepted_task_id(task_id,'视频服务'))


def poll_minimax(c,remote_id):
    result=provider_http.json_request(c,'/v2/query/video_generation/'+quote(remote_id))
    task=result.get('task',result)
    status=task.get('status','').lower()
    if status in {'failed','error','cancelled','canceled'}:
        message=provider_http.error_diagnostics(task,c,200).get('message')
        raise job_errors.RemoteFailure('远程生成'+status+'：'+(message or '请用任务号查看供应商的执行历史。'))
    if status in {'succeeded','success','done'}:
        url=task.get('content',{}).get('url') or task.get('url')
        if not url:raise job_errors.RemoteFailure('远程任务完成但没有返回媒体地址。')
        return dict(done=True,urls=[url],usage=task.get('usage',{}))
    return dict(done=False,remoteStatus=status)


def upload_comfy(c,media_id):
    with provider_media.multipart({},[media_id],file_field='image',filename_for=lambda _,m:m['file'],
                                  after_files={'overwrite':'false'}) as (raw,mime,size):
        auth=provider_http.json_headers(c)
        auth.update({'Content-Type':mime,'Content-Length':str(size)})
        with provider_http.open_api(Request(provider_http.endpoint(c,'/upload/image'),raw,auth),timeout=90) as response:
            result=json.load(response)
    return (result.get('subfolder','').strip('/')+'/' if result.get('subfolder') else '')+result['name']


def submit_comfy(c,job):
    import comfy_workflows as CW
    graph=CW.compile_graph(job,lambda mid:upload_comfy(c,mid))
    info=provider_http.json_request(c,'/object_info')
    inspection=comfy_graph.inspect_graph(graph,info)
    if inspection['missingNodes']:raise ValueError('ComfyUI缺少节点：'+', '.join(inspection['missingNodes']))
    if inspection['invalidInputs']:raise ValueError('ComfyUI参数或模型不可用：'+'；'.join(inspection['invalidInputs'])[:1500])
    result=submit_request(c,'/prompt',dict(prompt=graph,client_id=job['id']))
    receipt=dict(remoteId=accepted_task_id(result.get('prompt_id'),'ComfyUI'),compiledWorkflow=graph)
    if result.get('node_errors'):receipt['warning']='ComfyUI 已受理任务，并报告了节点问题。请用任务号查看执行历史。'
    return receipt


def poll_comfy(c,remote_id):
    history=provider_http.json_request(c,'/history/'+quote(remote_id))
    record=history.get(remote_id)
    if not record:return dict(done=False)
    status=record.get('status',{});state=str(status.get('status_str','')).lower()
    if state in {'error','failed','cancelled','canceled'}:raise job_errors.RemoteFailure('ComfyUI 执行未完成，请用任务号查看该任务的执行历史。')
    urls=[]
    for node_id,output in record.get('outputs',{}).items():
        if c.get('outputNodeIds') and str(node_id) not in c['outputNodeIds']:continue
        for key in ('videos','gifs','images','audio'):
            for file in output.get(key,[]):
                if file.get('type','output')=='temp':continue
                url=provider_http.endpoint(c,'/view?'+urlencode({k:file[k] for k in ('filename','subfolder','type') if k in file}))
                if url not in urls:urls.append(url)
    completed=status.get('completed') is True or state in {'success','succeeded','done'}
    if completed and not urls:raise job_errors.RemoteFailure('ComfyUI任务已完成，但没有返回可下载的输出文件。')
    if status.get('completed') is False and not completed:return dict(done=False,remoteStatus=state or 'running')
    return dict(done=bool(urls),urls=urls,remoteStatus=state)


def plugin(c,job,check):
    manifest=deepcopy(job['request'].get('pluginManifest'))
    if manifest is None:manifest=configuration_catalog.get_config('plugins',c.get('pluginId') or c['id'])
    defaults=manifest.get('parameters',{})
    if not isinstance(defaults,dict):
        raise ValueError('插件默认参数需要JSON对象；请修正插件配置后新建任务，旧任务保留原配置。')
    item=job['request']['compiled']
    # Freezing source paths and graph is deliberate; this process is an adapter, not a sandbox.
    with tempfile.TemporaryDirectory(prefix='longlong-plugin-') as temp:
        refs=[dict(r,path=str(workspace_runtime.store.DATA/'media'/workspace_media.media_record(r['mediaId'])['file'])) for r in item['references']]
        images=[r for r in refs if r['type']=='image']
        audio=[r['path'] for r in refs if r['type']=='audio']
        for v in item['voices']:
            path=str(workspace_runtime.store.DATA/'media'/workspace_media.media_record(v['mediaId'])['file'])
            if path not in audio:audio.append(path)
        first=next((r['path'] for r in images if r.get('role')=='first_frame'),None)
        last=next((r['path'] for r in images if r.get('role')=='last_frame'),None)
        mode=job['request'].get('parameters',{}).get('mode')
        if not first and not last:
            if mode=='first_frame' and len(images)==1:first=images[0]['path']
            if mode=='first_last' and len(images)==2:first,last=[r['path'] for r in images]
        prompt=job['request'].get('prompt',item['prompt']) if job['kind']=='text' else item['prompt']
        payload=dict(prompt=prompt,video_prompt=prompt,references=refs,reference_images=[r['path'] for r in images],reference_image_manifest=images,reference_video=[r['path'] for r in refs if r['type']=='video'],reference_audio=audio,first_frame=first,last_frame=last,output_dir=temp,shot_id=job.get('targetId'),project_id=job['projectId'],project_path=str(workspace_runtime.store.DATA),parameters={**defaults,**job['request'].get('parameters',{})},frozenGraph=job['request'].get('frozenGraph'))
        check()
        command=manifest.get('command')
        process_env=None
        if manifest.get('runtime'):
            import plugin_packages as packages
            command=packages.command(manifest,workspace_runtime.store.DATA,temp,payload,c)
            # Pass only selected credentials through stdin; keep unrelated service keys out.
            process_env={k:v for k,v in os.environ.items() if k in {'PATH','SYSTEMROOT','WINDIR','TMP','TEMP','TMPDIR','HOME','LANG','LC_ALL','SSL_CERT_FILE','SSL_CERT_DIR'}}
        proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=temp,env=process_env)
        deadline=time.monotonic()+int(manifest.get('timeout',1800))
        stdin=json.dumps(payload,ensure_ascii=False).encode()
        try:
            while True:
                check()
                remaining=deadline-time.monotonic()
                if remaining<=0:raise job_errors.RemotePending('插件超时；请核对其外部任务，不自动重提。', category='network')
                try:
                    out,err=proc.communicate(stdin,timeout=min(.2,remaining));break
                except subprocess.TimeoutExpired:stdin=None
        except (job_errors.Stopped,job_errors.RemotePending) as exc:
            # A plugin may already have submitted a remote task before local stop.
            exc.submission_unknown=True
            proc.kill()
            try:proc.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                for stream in (proc.stdin,proc.stdout,proc.stderr):
                    if stream:stream.close()
                proc.wait(timeout=2)
            raise
        # Once the process has returned, archive its output even if pause arrived
        # at the same instant. jobs.run persists it before observing cancellation.
        if proc.returncode:
            if manifest.get('runtime'):
                exc=job_errors.RemotePending(f'导入插件进程异常结束（{proc.returncode}）；请核对云端任务，不自动重提。');exc.submission_unknown=True;raise exc
            raise ValueError(f'插件退出码{proc.returncode}，请在插件自身日志检查。')
        try:result=json.loads(out)
        except ValueError:
            if manifest.get('runtime'):
                exc=job_errors.RemotePending('导入插件没有返回有效结果；请核对云端任务，不自动重提。', category='parsing');exc.submission_unknown=True;raise exc from None
            raise job_errors.OutputParseError('插件需在标准输出返回JSON。') from None
        if manifest.get('runtime') and isinstance(result,dict) and result.get('bridgeError'):
            message='插件执行未完成：'+str(result['bridgeError'])
            if result.get('phase')=='generate':
                exc=job_errors.RemotePending(message+'。请核对插件的云端任务，本机不会自动重提。')
                exc.submission_unknown=True
                raise exc
            raise ValueError(message)
        if job['kind']=='text':
            text=result.get('text') if isinstance(result,dict) else None
            if not isinstance(text,str) or not text.strip():raise job_errors.OutputParseError('文字插件需返回非空text正文。')
            return dict(text=text,usage=result.get('usage',{}))
        if not isinstance(result,(dict,list)):raise job_errors.OutputParseError('媒体插件需返回files数组。')
        files=result if isinstance(result,list) else result.get('files',result.get('paths',[]))
        if not isinstance(files,list) or any(not isinstance(name,str) or not name for name in files):raise job_errors.OutputParseError('媒体插件files需要文件路径数组。')
        imported=[]
        for name in files:
            path=Path(name)
            if not path.is_absolute():path=Path(temp)/path
            if manifest.get('runtime') and not path.resolve().is_relative_to(Path(temp).resolve()):raise ValueError('导入插件的结果须保存在任务输出目录中。')
            if not path.is_file():raise job_errors.OutputParseError('插件返回的文件不存在。')
            imported.append(workspace_media.import_media_file(path,path.name))
        if not imported:raise ValueError('插件未返回可用文件。')
        return dict(media=imported,usage=result.get('usage',{}) if isinstance(result,dict) else {})


def write_encoded_media(value, output, check):
    """Decode to the staging file using bounded memory, retaining strict padding validation."""
    if not isinstance(value, (str, bytes, bytearray)):
        raise ValueError('Base64 媒体需要文本或字节。')
    pad = '=' if isinstance(value, str) else b'='
    padding = value.find(pad)
    tail = value[:0]
    end = len(value)
    if padding >= 0:
        if value.count(pad, padding) != end - padding:
            raise ValueError('Base64 填充后仍有数据。')
        # Keep the preceding quartet for the runtime decoder's padding rules.
        end = max(0, (padding // 4 - 1) * 4)
        tail = value[end:padding + 8]
    digest = hashlib.sha256()
    block_size = 1024 * 1024
    for offset in range(0, end, block_size):
        if offset and offset % (8 * block_size) == 0:
            check()
        raw = base64.b64decode(value[offset:min(offset + block_size, end)], validate=True)
        output.write(raw)
        digest.update(raw)
    if tail:
        raw = base64.b64decode(tail, validate=True)
        output.write(raw)
        digest.update(raw)
    return output.tell(), digest.hexdigest()


def audio_file_suffix(path):
    try:
        proc=subprocess.run(['ffprobe','-v','error','-show_format','-show_streams','-of','json',str(path)],capture_output=True,timeout=30)
    except FileNotFoundError:raise ValueError('本机需要ffprobe才能验证配音结果，请安装后重新下载。') from None
    except subprocess.TimeoutExpired:raise ValueError('配音结果验证超时，请重新下载。') from None
    try:info=json.loads(proc.stdout) if not proc.returncode else {}
    except (ValueError,TypeError):info={}
    streams=info.get('streams',[]);fmt=info.get('format',{})
    try:duration=float(fmt.get('duration',0))
    except (ValueError,TypeError):duration=0
    if not any(s.get('codec_type')=='audio' and s.get('codec_name') for s in streams) or any(s.get('codec_type')=='video' for s in streams) or not math.isfinite(duration) or duration<=0:
        raise ValueError('配音结果不是可读取的音频文件，请重新下载或联系服务方。')
    formats=set(fmt.get('format_name','').split(','))
    for format_name,suffix in [('wav','.wav'),('mp3','.mp3'),('ogg','.ogg'),('mov','.m4a'),('mp4','.m4a')]:
        if format_name in formats:return suffix
    raise ValueError('配音结果的音频格式暂不支持。')


def open_legacy_media(c,url):
    req=Request(provider_http.http_url(url),headers={'User-Agent':'LonglongAI/0.2'})
    if c['type']=='comfyui' and provider_http.http_origin(url)==provider_http.http_origin(c['baseUrl']):
        base_path=urlsplit(c['baseUrl']).path.rstrip('/')+'/'
        if urlsplit(url).path.startswith(base_path):
            req=Request(url,headers=provider_http.json_headers(c))
    return build_opener(provider_http.ScopedRedirect()).open(req,timeout=120)


def refreshed_result(previous, fresh):
    # Keep local files tied to the same output, even when a signed query changes.
    urls=fresh.get('urls') or []
    old_urls=previous.get('urls') or []
    media=[]
    for index,item in enumerate(previous.get('media',[])):
        if item.get('sourceKind','url')!='url':continue
        pos=item.get('sourceIndex',index)
        if not isinstance(pos,int) or not 0<=pos<len(old_urls):continue
        old=old_urls[pos]
        if item.get('sourceUrl',old)!=old:continue
        if old in urls:
            pos=urls.index(old)
        else:
            # Some providers encode file identity in the query (e.g. ComfyUI).
            path=old.partition('?')[0]
            if pos>=len(urls) or path!=urls[pos].partition('?')[0]:continue
            if any(sum(u.partition('?')[0]==path for u in links)>1 for links in (old_urls,urls)):continue
        media.append(dict(item,sourceKind='url',sourceIndex=pos,sourceUrl=urls[pos]))
    if previous.get('expiredIndex') is not None:
        index=previous['expiredIndex']
        if index<len(old_urls) and old_urls[index] in urls:
            fresh=dict(fresh,repeatedIndex=urls.index(old_urls[index]))
    return dict(fresh,media=media)


def download(c,job,check,update):
    result=deepcopy(job.get('result') or {});urls=result.get('urls',[]);encoded=result.get('base64',[])
    items=[]
    for index,m in enumerate(result.get('media',[])):
        m=deepcopy(m)
        # Older completed results had no provenance; their media followed source order.
        if 'sourceIndex' not in m:
            if index<len(urls):m.update(sourceKind='url',sourceIndex=index,sourceUrl=urls[index])
            elif index-len(urls)<len(encoded):m.update(sourceKind='base64',sourceIndex=index-len(urls))
        kind=m.get('sourceKind','url');i=m.get('sourceIndex')
        if kind=='url' and (not isinstance(i,int) or not 0<=i<len(urls) or m.get('sourceUrl')!=urls[i]):continue
        if kind=='base64' and (not isinstance(i,int) or not 0<=i<len(encoded)):continue
        try:workspace_media.media_record(m['id'])
        except ValueError:continue
        items.append(m)
    def completed(kind,index):return any(m.get('sourceKind','url')==kind and m.get('sourceIndex')==index for m in items)
    def save(m,kind,index,url=None):
        m.update(sourceKind=kind,sourceIndex=index)
        if url is not None:m['sourceUrl']=url
        items.append(m)
        items.sort(key=lambda x:(x.get('sourceKind')=='base64',x['sourceIndex']))
        result['media']=deepcopy(items)
        update(result=deepcopy(result))
    for i,url in enumerate(urls):
        if completed('url',i):continue
        check()
        # Remote downloads are retried independently of generation submission.
        store = workspace_runtime.store
        with media_publication.stage(store) as stage:
            staged = stage/'file'
            try:
                import reference_providers as R
                response_context=__import__('custom_api').open_download(c,url) if c['type']=='openai' else R.open_download(c,url) if c['type'] in R.TYPES else open_legacy_media(c,url)
                with response_context as response, staged.open('xb') as output:
                    length=response.headers.get('Content-Length','')
                    total=int(length) if str(length).isdigit() else None
                    if total is not None and total > store.MAX_MEDIA:
                        raise ValueError('结果超过当前单文件256MB限制。')
                    digest=hashlib.sha256();received=0;last_report=0
                    update(downloadProgress=None)
                    while True:
                        check()
                        chunk=response.read(min(1024*1024,workspace_runtime.store.MAX_MEDIA+1-received))
                        if not chunk:break
                        received+=len(chunk)
                        if received>workspace_runtime.store.MAX_MEDIA:raise ValueError('结果超过当前单文件256MB限制。')
                        output.write(chunk)
                        digest.update(chunk)
                        current=time.monotonic()
                        if current-last_report>=.5 or received==total:
                            update(downloadProgress=dict(receivedBytes=received,totalBytes=total if total and received<=total else None,sourceIndex=i+1,sourceCount=len(urls)))
                            last_report=current
                    if total and received!=total:raise ValueError('下载内容不完整，可在任务中心继续下载。')
                    mime=response.headers.get_content_type()
            except HTTPError as e:
                e.close()
                # A fresh lookup returning the identical inaccessible URL cannot
                # repair it. Synchronous results have no lookup, so allow one
                # explicit retry first. Never create another paid job here.
                remote=job.get('remoteId')
                if (e.code==410 and not remote) or (e.code in (403,404,410) and result.get('repeatedIndex')==i):
                    raise job_errors.RemoteFailure('原结果链接已无法下载，重新生成可能再次收费。') from None
                if not remote and e.code in (403,404):
                    update(result=dict(result,repeatedIndex=i))
                if e.code in (401,403,404,410) and remote:
                    # Refresh this task's signed links on resume, never submit it again.
                    update(result=dict(result,refreshUrls=True,expiredIndex=i))
                raise ValueError(f'结果下载HTTP {e.code}，已下载媒体已保留，可继续下载剩余文件。') from None
            suffix=('.mp4' if job['kind']=='video' else '.wav' if job['kind']=='audio' else '.png')
            ext=mimetypes.guess_extension(mime)
            if ext in workspace_runtime.store.ALLOWED:suffix=ext
            if job['kind']=='audio' and not mime.startswith('audio/') and mime!='application/octet-stream':raise ValueError('配音服务返回了非音频文件。')
            if job['kind']=='audio':suffix=audio_file_suffix(staged)
            record=workspace_media.register_generated_file(store,staged,f'{job["id"]}_{i}{suffix}',received,digest.hexdigest())
        save(record,'url',i,url)
    for i,value in enumerate(encoded):
        if completed('base64',i):continue
        check()
        store = workspace_runtime.store
        with media_publication.stage(store) as stage:
            staged = stage / 'file'
            with staged.open('xb') as output:
                received, digest = write_encoded_media(value, output, check)
            suffix = audio_file_suffix(staged) if job['kind'] == 'audio' else '.png'
            record = workspace_media.register_generated_file(store, staged, f'{job["id"]}_base64_{i}{suffix}', received, digest)
        save(record, 'base64', i)
    if not items:raise ValueError('远程结果没有可下载媒体。')
    return {**result,'media':items}


def submit(c,job,check=lambda:None):
    if c['type']=='openai':return __import__('custom_api').submit(c,job,check)
    import reference_providers as R
    if c['type'] in R.TYPES:return R.submit(c,job,check)
    return submit_comfy(c,job) if c['type']=='comfyui' else submit_minimax(c,job)


def poll(c,identifier):
    if c['type']=='openai':return __import__('custom_api').poll(c,identifier)
    import reference_providers as R
    if c['type'] in R.TYPES:return R.poll(c,identifier)
    return poll_comfy(c,identifier) if c['type']=='comfyui' else poll_minimax(c,identifier)


def test_connection(c):
    if c['type']=='dreamina-cli':return __import__('dreamina_cli').account_info(c)
    if c['type']=='openai':return __import__('custom_api').test_connection(c)
    import reference_providers as R
    if c['type'] in R.TYPES:return R.test_connection(c)
    if c['type']=='comfyui':
        stats=provider_http.json_request(c,'/system_stats')
        system=stats.get('system')
        devices=stats.get('devices')
        identified=isinstance(system,dict) and any(isinstance(system.get(k),str) and system[k].strip()
                                                  for k in ('os','python_version','comfyui_version'))
        if not identified or not isinstance(devices,list) or any(not isinstance(d,dict) for d in devices):
            raise job_errors.OutputParseError('该地址未返回可识别的 ComfyUI 系统信息。')
        return dict(ok=True,scope='system_stats',details='已读取 ComfyUI 系统信息。工作流、生成权限和可用模型需分别核对。')
    if c['type']=='plugin':
        p=configuration_catalog.get_config('plugins',c.get('pluginId') or c['id'])
        if p.get('runtime'):
            import plugin_packages as packages
            packages.validate_manifest(p); packages.read_package(workspace_runtime.store.DATA,p['packageSha256'])
            return dict(ok=True,details='插件包校验通过；未执行生成。')
        return dict(ok=bool(p.get('command')),details='已读取插件清单；未执行生成。')
    return provider_http.probe_model_directory(c,provider_http.json_request)
