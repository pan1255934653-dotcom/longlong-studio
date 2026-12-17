"""Execute streamed and structured text requests with their frozen recovery policies."""
from copy import deepcopy
import hashlib
import http.client
import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request

import generation_contracts
import job_errors
import provider_http
import text_contracts
from timestamps import utc_timestamp


class TextReceipt(tuple):
    def __new__(cls, text, finish, usage, diagnostics):
        result=super().__new__(cls,(text,finish,usage));result.diagnostics=diagnostics;return result


def text_request(c,messages,params):
    body=dict(model=params.get('model') or c.get('textModel') or 'MiniMax-M3',messages=messages,stream=True,max_completion_tokens=int(params.get('maxTokens',8192)))
    if c.get('type')=='openai':
        body['stream']=c.get('textStream',True)
        if c.get('textTokenField')=='max_tokens':body['max_tokens']=body.pop('max_completion_tokens')
    if params.get('_textContractVersion')==text_contracts.VERSION and params.get('response_format') is not None:
        body['response_format']=deepcopy(params['response_format'])
    return body


def consume_text(c,messages,emit,params):
    body=text_request(c,messages,params)
    req=Request(provider_http.endpoint(c,c.get('textPath','/v1/chat/completions')),data=json.dumps(body).encode(),headers=provider_http.json_headers(c),method='POST')
    finish=None;usage={};parts=[];event=[];diagnostics={'eventCount':0,'messageFieldChars':{}}
    def read_choices(payload):
        nonlocal usage
        choices=payload.get('choices',[])
        if not isinstance(choices,list) or not all(isinstance(choice,dict) for choice in choices):
            raise job_errors.OutputParseError('文字回执中的候选格式不正确。')
        if payload.get('usage') is not None:
            if not isinstance(payload['usage'],dict):raise job_errors.OutputParseError('文字回执中的用量格式不正确。')
            usage=payload['usage']
        diagnostics['eventCount']+=1
        if isinstance(payload.get('model'),str):diagnostics['model']=payload['model'][:120]
        for choice in choices:
            message=choice.get('delta',choice.get('message',{}))
            if not isinstance(message,dict):raise job_errors.OutputParseError('文字回执中的消息格式不正确。')
            for key,value in message.items():
                if key in {'content','reasoning_content','reasoning','refusal','tool_calls','function_call'}:
                    counts=diagnostics['messageFieldChars'];counts[key]=counts.get(key,0)+(len(value) if isinstance(value,(str,list,dict)) else 0)
            text=message.get('content')
            reason=choice.get('finish_reason')
            if text is not None and not isinstance(text,str):raise job_errors.OutputParseError('文字回执中的正文格式不正确。')
            if reason is not None and not isinstance(reason,str):raise job_errors.OutputParseError('文字回执中的结束原因格式不正确。')
            yield text or '',reason

    def process_event(lines):
        nonlocal finish
        content='\n'.join(x[5:].lstrip() for x in lines if x.startswith('data:'))
        if not content or content=='[DONE]':return
        for text,reason in read_choices(provider_http.response_error(json.loads(content),c)):
            if text:parts.append(text)
            if reason:finish=reason
    try:
        with provider_http.open_api(req,timeout=int(c.get('timeout',120))) as r:
            diagnostics.update(httpStatus=getattr(r,'status',200),contentType=r.headers.get('Content-Type',''))
            request_id=r.headers.get('x-request-id') or r.headers.get('request-id')
            if request_id:diagnostics['requestId']=request_id[:180]
            if 'event-stream' not in r.headers.get('Content-Type',''):
                choices=list(read_choices(provider_http.response_error(json.load(r),c)))
                if not choices:raise job_errors.OutputParseError('文字提交回执缺少候选。')
                text,reason=choices[0]
                if not text.strip() and not reason:raise job_errors.OutputParseError('文字提交回执缺少正文和结束原因。')
                emit(text)
                return TextReceipt(text,reason,usage,diagnostics)
            # read1 returns available bytes without waiting for the buffer to fill.
            # Persist all complete events from each read before asking for more.
            line_buffer=bytearray()
            while True:
                interrupted = None
                try:
                    block = r.read1(64 * 1024)
                except http.client.IncompleteRead as error:
                    block = error.partial
                    interrupted = error
                previous=len(parts)
                try:
                    start=0
                    while (end:=block.find(b'\n',start))!=-1:
                        line_buffer.extend(block[start:end])
                        line=line_buffer.decode('utf-8').rstrip('\r')
                        line_buffer.clear()
                        if line:event.append(line)
                        else:process_event(event);event=[]
                        start=end+1
                    line_buffer.extend(block[start:])
                    if not block and interrupted is None:
                        if line_buffer:event.append(line_buffer.decode('utf-8').rstrip('\r'))
                        if event:process_event(event)
                finally:
                    if len(parts)!=previous:emit(''.join(parts))
                if interrupted is not None:raise interrupted
                if not block:break
    except HTTPError as e:
        with e:failure=provider_http.text_http_error(e,c)
        if 300<=e.code<400 or e.code==408 or e.code>=500:
            raise job_errors.unknown_submission(f'文字提交返回 HTTP {e.code}，请先核对平台任务。',diagnostics=failure.diagnostics) from None
        raise failure from None
    except (ValueError,UnicodeError) as error:
        if isinstance(error,job_errors.ProviderResponseError):raise
        if parts:raise job_errors.RemotePending('文字流格式异常，已收正文保留。',category='parsing') from None
        raise job_errors.unknown_submission('文字提交回执无法解析，请先核对平台任务。',category='parsing') from None
    except (OSError, URLError, http.client.HTTPException):
        # Some gateways close the connection after the terminal SSE event.
        # Only that explicit receipt allows using the already completed output.
        if finish is None:raise
    if finish is None:
        if not parts:raise job_errors.unknown_submission('文字流已结束，但缺少正文和结束原因。请先核对平台任务。',category='parsing')
        raise job_errors.RemotePending('文字流中断，正文已保留。可点击继续，从已收内容接续。', category='network')
    return TextReceipt(''.join(parts),finish,usage,diagnostics)


def overlap_merge(prefix,suffix):
    if prefix and suffix.startswith(prefix):return suffix
    for n in range(min(len(prefix),len(suffix),1500),15,-1):
        if prefix[-n:]==suffix[:n]:return prefix+suffix[n:]
    return prefix+suffix


def text_progress(attempt):
    return dict(attempt=attempt,phase='waiting',receivedChars=0,lastReceivedAt=None)


def receive_text_progress(progress, text):
    # Only actual new reply content advances the clock, not job metadata writes.
    if text and len(text)!=progress['receivedChars']:
        progress.update(phase='receiving',receivedChars=len(text),lastReceivedAt=utc_timestamp())
    return deepcopy(progress)


def text(c,job,update,check,save_progress=None):
    if save_progress is None:
        def save_progress(partial, progress):
            check()
            update(partial=partial,textProgress=progress)
    if text_contracts.active(job):return structured_text(c,job,update,check,save_progress)
    original=deepcopy(job.get('messages') or job['request'].get('messages') or [dict(role='user',content=job['request']['prompt'])])
    recovery=deepcopy(job.get('textRecovery') or dict(emptyRetries=0,promptRepairs=0))
    messages=deepcopy(recovery.get('messages') or original)
    complete=job.get('partial','')
    if complete.strip():
        messages += [dict(role='assistant',content=complete),dict(role='user',content='从已输出正文末尾继续，不重复前文，完成当前任务。')]
    else:complete=''
    usage=deepcopy(job.get('usage') or {})
    responses=deepcopy(job.get('textResponses') or [])
    stalled=0;turn=0
    while turn<int(job['request'].get('parameters',{}).get('maxContinuations',32)):
        check();prefix=complete
        generation_contracts.validate_submission_enabled(job)
        started=time.monotonic()
        body=text_request(c,messages,job['request'].get('parameters',{}))
        response=dict(attempt=len(responses)+1,status='receiving',finishReason=None,usage={},text='',
            requestSha256=hashlib.sha256(json.dumps(body,ensure_ascii=False,sort_keys=True).encode()).hexdigest(),
            model=body['model'],maxCompletionTokens=body.get('max_completion_tokens',body.get('max_tokens')))
        responses.append(response)
        progress=text_progress(response['attempt'])
        update(finishReason=None,textResponses=deepcopy(responses),textProgress=deepcopy(progress))
        def emit(chunk):
            response['text']=chunk
            save_progress(overlap_merge(prefix,chunk),receive_text_progress(progress,chunk))
        try:
            receipt=consume_text(c,messages,emit,job['request'].get('parameters',{}))
            chunk,finish,current_usage=receipt
            if getattr(receipt,'diagnostics',None):response['diagnostics']=receipt.diagnostics
        except Exception as exc:
            response.update(status='rejected' if isinstance(exc,job_errors.ProviderHTTPError) else 'incomplete',elapsedSeconds=round(time.monotonic()-started,3))
            if getattr(exc,'diagnostics',None):response['diagnostics']=exc.diagnostics
            update(textResponses=deepcopy(responses))
            raise
        response.update(status='received',finishReason=finish,usage=deepcopy(current_usage),responseChars=len(chunk),
            text=chunk,elapsedSeconds=round(time.monotonic()-started,3))
        complete=overlap_merge(prefix,chunk) if chunk.strip() else prefix
        stalled=stalled+1 if complete==prefix or not chunk.strip() else 0
        for key,value in current_usage.items():
            if isinstance(value,(int,float)):usage[key]=usage.get(key,0)+value
        update(partial=complete,usage=usage,finishReason=finish,textResponses=deepcopy(responses),textProgress={**progress,'phase':'received'})
        if not chunk.strip() and finish=='stop':
            if recovery.get('emptyRetries',0)<1:
                # A completed blank response is safe to replace. Keep precisely
                # the same request, never add whitespace as an assistant turn.
                recovery['emptyRetries']=1
                response['recovery']='empty_retry'
                update(textRecovery=deepcopy(recovery),textResponses=deepcopy(responses))
                continue
            if prefix:raise job_errors.RemotePending('文字服务连续返回空白，接续未完成；已有正文保留，可稍后继续。')
        if not complete.strip():
            # Reasoning models can spend the whole budget before any visible text.
            if finish in {'length','max_tokens'}:raise job_errors.ProviderResponseError(f'文字服务输出额度用尽仍无正文（finish_reason={finish}，输出{current_usage.get("completion_tokens","未知")}tokens），可能被推理占满；请调高maxTokens后重试，当前输入保留。')
            raise job_errors.OutputParseError(f'文字服务没有返回正文（finish_reason={finish}），当前输入保留。')
        if finish not in {'length','max_tokens'}:
            error=None
            if job.get('operation')=='asset_relations':
                import asset_relations as AR
                try:AR.validate(complete,job['snapshot']['assetRelations'])
                except ValueError as exc:error=str(exc)
                if error and finish=='stop' and recovery.get('relationRepairs',0)<1:
                    messages=deepcopy(original)+[dict(role='assistant',content=complete),
                        dict(role='user',content='上次完整结果未通过关系结果校验：'+error+
                             '\n请依据同一输入重新输出一份完整、合法的JSON. 每个镜头对象只能包含shotId、states和unresolved；'
                             '所有关系状态必须放在该镜头的states数组中，不得在数组闭合后继续追加状态对象，也不得重复unresolved。'
                             '不接续上次片段，不增加说明，不用删除有效关系或改写原文依据规避校验。')]
                    recovery.update(relationRepairs=1,messages=deepcopy(messages))
                    response.update(validationError=error,recovery='relation_repair')
                    complete='';stalled=0
                    update(partial='',textRecovery=deepcopy(recovery),textResponses=deepcopy(responses))
                    continue
            if job.get('operation')=='prompt' and not job['request'].get('promptFidelity'):
                import storyboard as SB
                request=job['request']
                validation_options=SB.prompt_validation_options(job)
                validation_options['require_structured']|=bool(recovery.get('promptRepairs'))
                try:
                    SB.validate_prompt_result(complete,SB.prompt_source_shot(job),request.get('target'),
                        request.get('compiled',{}),int(request.get('promptMaxLength',7000)),
                        **validation_options)
                except ValueError as exc:error=str(exc)
            if error and job.get('operation')=='prompt' and (SB.looks_structured(complete) or validation_options['require_structured']) and finish=='stop' and recovery.get('promptRepairs',0)<1:
                # Ask for one replacement using the frozen shot/manuscript.
                # Adoption still checks the live fingerprint and preserves edits.
                messages=deepcopy(original)+[dict(role='assistant',content=complete),
                    dict(role='user',content='上次输出未通过校验：'+error+
                         '\n请基于原始输入和原稿，只修复上述问题，返回完整的合法JSON结果，不续写、不只写修改说明。'
                         '台词逐句照抄scope.dialogueTurns，顺序、标点和说话人不变。'
                         '时长沿用scope.generationDuration；保持人工设计，不通过删句、改台词或省略字段规避校验。')]
                if (request.get('target') or {}).get('isH3') and not request.get('template',{}).get('nativeOutput'):
                    messages[-1]['content']+='使用本次素材对应的H3字段，台词使用<d>[语言] 原句</d>。'
                recovery.update(promptRepairs=1,messages=deepcopy(messages))
                response.update(validationError=error,recovery='prompt_repair')
                complete='';stalled=0
                update(partial='',textRecovery=deepcopy(recovery),textResponses=deepcopy(responses))
                continue
            if error:
                response['validationError']=error
                update(textResponses=deepcopy(responses))
            result=dict(text=complete,usage=usage,finishReason=finish,textResponses=deepcopy(responses))
            if error:result['validationError']=error
            return result
        if stalled>=2:raise job_errors.RemotePending('文字接续连续未增加正文，已暂停并保留结果，避免空转重复请求。')
        messages += [dict(role='assistant',content=chunk),dict(role='user',content='继续上一次未完成的输出，只补后续正文，不重复已完成内容。')]
        turn+=1;update(continuations=turn)
    raise job_errors.RemotePending('达到当前接续轮数，已有正文已保存，可继续处理。')


def structured_text(c, job, update, check, save_progress):
    """At most one complete replacement, including length/blank/validation recovery."""
    request=job['request'];original=deepcopy(request['messages']);messages=deepcopy(original)
    responses=deepcopy(job.get('textResponses') or []);usage=deepcopy(job.get('usage') or {})
    revised=request['outputContract'].get('semanticRevision',1)>=3
    if any(r.get('status') in {'incomplete','receiving'} for r in responses):raise job_errors.RemotePending('上次结构化请求结果未知，原始正文保留；请核对后显式重试。',category='network')
    for attempt in range(len(responses),2):
        generation_contracts.validate_submission_enabled(job)
        check();body=text_request(c,messages,request['parameters'])
        record=dict(attempt=attempt+1,status='receiving',requestSha256=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest(),text='')
        progress=text_progress(record['attempt'])
        responses.append(record);update(textResponses=deepcopy(responses),textProgress=deepcopy(progress))
        def emit(chunk):
            record['text']=chunk
            save_progress(chunk,receive_text_progress(progress,chunk))
        start=time.monotonic()
        try:
            receipt=consume_text(c,messages,emit,request['parameters']);raw,finish,current=receipt
            if getattr(receipt,'diagnostics',None):record['diagnostics']=receipt.diagnostics
        except Exception as exc:
            record.update(status='rejected' if isinstance(exc,job_errors.ProviderHTTPError) else 'incomplete',elapsedSeconds=round(time.monotonic()-start,3))
            if getattr(exc,'diagnostics',None):record['diagnostics']=exc.diagnostics
            update(textResponses=deepcopy(responses));raise
        record.update(status='received',text=raw,finishReason=finish,usage=current,elapsedSeconds=round(time.monotonic()-start,3))
        for key,value in current.items():
            if type(value) in (int,float):usage[key]=usage.get(key,0)+value
        error=None;compiled=raw
        try:
            if revised and not raw.strip():
                record['failureCategory']='provider_empty'
                raise ValueError('供应商返回空正文（finish_reason='+str(finish)+'，输出'+str(current.get('completion_tokens','未知'))+'tokens），不是JSON内容错误。')
            if finish!='stop':raise ValueError('结构化结果未完整结束：'+str(finish))
            compiled=text_contracts.validate(raw,job,render=True)
        except ValueError as exc:error=str(exc)
        if error:record['validationError']=error
        update(partial=compiled,usage=deepcopy(usage),finishReason=finish,textResponses=deepcopy(responses),textProgress={**progress,'phase':'received'})
        if not error:return dict(text=compiled,rawText=raw,usage=usage,finishReason=finish,textResponses=responses,validationStatus='valid')
        if revised and not raw.strip():
            if attempt==0 and finish=='stop':
                record['recovery']='empty_retry';messages=deepcopy(original)
                update(textResponses=deepcopy(responses));continue
            return dict(text=raw,usage=usage,finishReason=finish,textResponses=responses,validationStatus='invalid',validationError=error,failureCategory='provider_empty')
        if attempt==0 and finish in {'stop','length','max_tokens'}:
            record['recovery']='complete_replacement'
            messages=deepcopy(original)
            if finish=='stop':
                # A valid JSON draft is useful repair context: regenerating only from
                # an error list can silently discard previously grounded entities.
                try:
                    text_contracts.check_schema(text_contracts.parse(raw),request['outputContract']['schema'])
                except ValueError:pass
                else:messages.append(dict(role='assistant',content=raw))
            messages.append(dict(role='user',content='上次完整结果未通过：'+error+'。依据同一输入重新输出完整JSON，不接续片段，不删台词或改变说话人。'+
                ('保留上一份实际出镜且有依据的资产，名称或字段有错应修正，不能靠删掉必要角色或实物规避修复。无原文依据或类别误提的候选则应移除，不虚构依据。再次逐条visualBeats核对施事、受事、交谈对象和回应者，补齐人物、场景、道具和发声者漏项；evidence逐字摘自包含sourceName的真实原文，声音项引用该人的发声行，不复制其他角色的描述。' if job['operation']=='assets' else '')))
            update(textResponses=deepcopy(responses));continue
        return dict(text=raw,usage=usage,finishReason=finish,textResponses=responses,validationStatus='invalid',validationError=error)
    raise ValueError('本次结构化任务已用完一次完整修复，原文保留。')
