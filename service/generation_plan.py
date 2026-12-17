"""Resolve generation targets and freeze jobs against a workspace snapshot before insertion or submission."""
import writing_requests
import configuration_catalog
import shot_inputs
import workspace_media
import workspace_runtime
import workflow_templates
from timestamps import utc_timestamp
import asset_extraction
import project_access
import storyboard_result
import workspace_state
from contextvars import ContextVar
from copy import deepcopy
import hashlib
import json
from uuid import uuid4
import contracts as C
import storyboard as SB
import prompt_templates as T
import asset_catalog as A
import asset_scope as AS
import generation_contracts as GC
import text_contracts as TC


def shot_fingerprint(shot,operation=None):
    # The two writing operations share shot/reference inputs, but neither reads
    # the other's output. Keep the destination's own manuscript guarded.
    ignored={'blockingPrompt'} if operation=='prompt' else {'prompt','promptDoc','promptParams','splitPlan'} if operation=='blocking' else set()
    values={k:C.input_value(shot,k,C.INPUT_DEFAULTS.get(k) if operation else None) for k in C.INPUT_FIELDS if k not in ignored}
    return hashlib.sha256(json.dumps(values,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def memory_fingerprint(project,*,input_only=False):
    fields=tuple(k for k in writing_requests.ASSET_FIELDS if k!='imagePrompt') if input_only else writing_requests.ASSET_FIELDS
    data=dict(style=project.get('style'),memory=project.get('storyMemory'),assets=[writing_requests.asset_fields(a,fields) for a in project['assets']],
              scripts=[(e['id'],workspace_state.working_episode(project,e['id']).get('script','')) for e in project.get('episodes',[])])
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


# A request looks the split limit up once, outside the shared job lock, and every episode of the batch reuses it.
NOT_LOOKED_UP=object()
SPLIT_LIMIT=ContextVar('split_limit',default=NOT_LOOKED_UP)


def lookup_split_limit(data):
    """The split limit for this request's target, or NOT_LOOKED_UP when it has none to look up."""
    if data.get('operation')!='split' or not (data.get('targetProviderId') or data.get('targetWorkflowId')):return NOT_LOOKED_UP
    if not isinstance(data.get('targetParameters',{}),dict):return NOT_LOOKED_UP
    try:info=video_target(data,None,for_split=True)[0]
    except ValueError:return NOT_LOOKED_UP
    return {k:info[k] for k in ('splitMaxSeconds','splitDurations') if k in info}


def video_target(data,connection,*,for_split=False):
    params=deepcopy(data.get('targetParameters',{}))
    if not isinstance(params,dict):raise ValueError('targetParameters需要对象。')
    workflow_id=data.get('targetWorkflowId') or data.get('workflowId')
    workflow=configuration_catalog.active_workflow(workflow_id)
    provider_id=data.get('targetProviderId') or (workflow or {}).get('connectionId')
    target=configuration_catalog.get_config('connections',provider_id) if provider_id else connection
    if target is None:raise ValueError('请先配置对应的连接、工作流或插件。')
    import reference_providers as R
    workflow=R.workflow_for(target,workflow)
    if workflow and workflow.get('kind','video')!='video':raise ValueError('视频提示词请选择视频工作流。')
    model=params.get('model') or target.get('videoModel') or (workflow or {}).get('model') or (workflow or {}).get('workflowId')
    if not model and target['type']=='minimax':model='MiniMax-H3'
    h3=shot_inputs.h3_target(workflow,dict(model=model,providerType=target['type']))
    info=dict(providerId=target['id'],providerType=target['type'],model=model,isH3=h3,modelStatus='known' if model else 'unknown',
              resolution=params.get('resolution',target.get('resolution','768P' if h3 else None)),mode=params.get('mode'),workflowId=workflow_id,parameters=params)
    if target['type']=='autodl' and (workflow or {}).get('workflowId') in {R.H3,'minimax_h3_z0901','minimax_h3_z0902','minimax_h3_z0903'}:
        info['durationSchema']=dict(type='integer',min=1,max=15)
    if (workflow or {}).get('adapter')=='xilin-h3-v1':
        info['durationSchema']=dict(type='integer',min=1,max=workflow['contract']['maxDuration'])
    if for_split and target['type']=='dreamina-cli':
        import dreamina_cli
        limit=SPLIT_LIMIT.get()
        if limit is NOT_LOOKED_UP:
            allowed=dreamina_cli.split_allowed_seconds(target['id'],model,params.get('mode'))
            limit={}
            if allowed and max(allowed)>15:
                limit['splitMaxSeconds']=max(allowed)
                # Only a limit that is not simply 1..max needs the exact tiers.
                if allowed!=tuple(range(1,max(allowed)+1)):limit['splitDurations']=list(allowed)
        info.update(limit)
    return info,workflow


def storyboard_prompt_source(shot, recover=False):
    """Project a source revision for this request; never migrate a saved plan."""
    import storyboard_prose as SP
    source=deepcopy(shot)
    text=SP.format_shot(source)
    hidden=len(list(SP.cameras_in(text)))>len(source.get('internalShots') or [source])
    if hidden and not recover:
        raise ValueError('分镜原文还有未进入时间轴的画面。请先核对分镜修订；原稿保持不变。')
    if not recover:return source,None
    report=SP.inspect(text,[source])
    if len(report['shots'])!=1:raise ValueError('本次分镜恢复必须对应一个生成段，原稿保持不变。')
    source=report['shots'][0]
    if source['id']!=shot['id']:raise ValueError('恢复分镜与当前生成段不一致。')
    return source,{k:deepcopy(report[k]) for k in ('sourceText','groups','issues')}


def prompt_source_matches(current, source):
    import storyboard_prose as SP
    if not current or not source or SP.content(current)!=SP.content(source):return False
    for left,right in zip([current,*current.get('internalShots',[])],[source,*source.get('internalShots',[])]):
        if any(left.get(key) != right.get(key) for key in ('keyActions','transition','timeLayer')):return False
    return (current.get('generationDuration') or current.get('duration'))==(source.get('generationDuration') or source.get('duration'))


def prompt_manuscript_fingerprint(shot):
    """Source equality is checked separately, ignoring regenerated view IDs."""
    import storyboard_prose as SP
    source_fields={*SP.CONTENT_FIELDS,'internalShots','storyboardText','generationDuration','blockingPrompt'}
    values={k:C.input_value(shot,k,C.INPUT_DEFAULTS.get(k)) for k in C.INPUT_FIELDS if k not in source_fields}
    return hashlib.sha256(json.dumps(values,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def snapshot_shot(shot):
    if shot is None:return None
    # Candidate provenance remains in the owning job/workspace. Embedding each
    # prior request recursively doubles the next request and eventually stalls saves.
    out={k:deepcopy(v) for k,v in shot.items() if k not in {'candidates','repairs'}}
    if 'candidates' in shot:
        out['candidates']=[{k:deepcopy(v) for k,v in c.items() if k not in {'inputSnapshot','requestSnapshot'}} for c in shot['candidates']]
    return out


def storyboard_fingerprint(project,episode_id=None):
    owner=workspace_state.owner(project,episode_id);working=workspace_state.working_episode(project,owner['id'])
    data=dict(script=working.get('script',''),shots=working.get('shots',[]),
              activePlanId=owner.get('activePlanId') or owner['id']+'-plan',storyboardContext=owner.get('storyboardContext',{}))
    return T.digest(json.dumps(data,ensure_ascii=False,sort_keys=True))


def storyboard_draft_fingerprint(project,episode_id=None):
    draft=workspace_state.owner(project,episode_id).get('storyboardDraft')
    return T.digest(json.dumps(draft,ensure_ascii=False,sort_keys=True))


def build_jobs(data,state):
    if not isinstance(data,dict) or not data.get('projectId'):raise ValueError('请提供projectId。')
    p=project_access.find_project(state,data['projectId'])
    ep=p if data.get('canvasNodeId') or data.get('operation')=='memory' or (data.get('assetId') and not p.get('episodes') and not data.get('episodeId')) else workspace_state.working_episode(p,data.get('episodeId'))
    if data.get('operation')!='memory':
        eid=data.get('episodeId') or p.get('activeEpisodeId');original=p
        p={**(p if data.get('kind')=='audio' else AS.project_view(p,eid)),'activeEpisodeId':eid}
        if ep is original:ep=p
    if not isinstance(data.get('prompt',''),str):raise ValueError('任务prompt需要文字。')
    parameters=deepcopy(data.get('parameters',{}))
    if not isinstance(parameters,dict):raise ValueError('任务参数需要JSON对象。')
    kind=data.get('kind','video');operation=data.get('operation','generate')
    if 'promptMode' in data and operation!='prompt':raise ValueError('promptMode仅用于视频提示词。')
    if data.get('preparePrompts') and operation!='split':raise ValueError('自动准备提示词仅用于AI拆镜。')
    if operation not in {'generate','canvas','split','novel','assets','asset_prompt','prompt','memory','blocking','reference_align','asset_relations'}:raise ValueError('任务操作不正确。')
    if operation not in {'generate','canvas'} and kind!='text':raise ValueError('此写作操作需要kind=text。')
    if operation=='assets':A.kind_filter(parameters.get('kind'))
    canvas=None;canvas_data=None;node=None
    provider_id=data.get('providerId');workflow_id=data.get('workflowId')
    if operation=='canvas':
        canvas=deepcopy(p['canvas']);canvas_data=C.canvas_input(canvas,data.get('canvasNodeId'))
        node=next(n for n in canvas['nodes'] if n['id']==data.get('canvasNodeId'))
        if node.get('chatThread'):
            included=set(canvas_data['nodeIds'])
            canvas=dict(nodes=[n for n in canvas['nodes'] if n['id'] in included],
                        edges=[e for e in canvas['edges'] if e['from'] in included and e['to'] in included])
        if kind!=node['type']:raise ValueError('任务类型与当前画布节点类型不一致。')
        for field,requested in (('providerId',provider_id),('workflowId',workflow_id)):
            if requested and node.get(field) and requested!=node[field]:raise ValueError('画布节点配置已改变，请按当前连接和工作流重新创建任务。')
        provider_id=node.get('providerId') or provider_id;workflow_id=node.get('workflowId') or workflow_id
        requested_ratio=parameters.get('ratio')
        parameters=deepcopy(node.get('parameters',{}))
        if not isinstance(parameters,dict):raise ValueError('画布节点参数需要JSON对象。')
        if kind=='video' and not parameters.get('ratio') and requested_ratio is not None:
            parameters['ratio']=requested_ratio
        parameters.update(mediaIds=canvas_data['mediaIds'],frozenGraph=canvas)
    elif data.get('canvasNodeId'):
        raise ValueError('画布节点任务应使用canvas操作。')
    c=configuration_catalog.get_config('connections',provider_id)
    if c.get('disabled'):raise ValueError('此连接已停用。')
    disabled={s['id'] for s in configuration_catalog.settings().values() if s.get('disabled')}
    if any(p['id'] in disabled and kind in p['kinds'] and workflow_templates.matches(p,c) for p in workflow_templates.PLUGINS):raise ValueError('此系统内置能力已停用。')
    if kind not in {'text','image','video','audio'}:raise ValueError('任务类型不正确。')
    if kind=='audio' and c['type'] not in {'autodl','minimax-voice','doubao-tts','bailian-voice','openai'}:raise ValueError('请选择配音工作流或音色设计服务。')
    if c['type']=='comfyui' and kind=='text':raise ValueError('文字任务请使用MiniMax文字连接或文字插件。')
    workflow=configuration_catalog.active_workflow(workflow_id)
    if kind=='video' and parameters.get('videoQuality') in ('720P','1080P') and workflow and workflow.get('adapter')=='xilin-h3-v1':
        # A standard-quality choice replaces obsolete saved native resolution
        # defaults before route validation. The stored workflow stays unchanged.
        workflow=deepcopy(workflow);workflow.setdefault('parameters',{}).pop('resolution',None)
    import reference_providers as R
    workflow=R.workflow_for(c,workflow)
    if kind=='audio' and c['type']=='autodl' and (workflow or {}).get('kind')!='audio':raise ValueError('请选择配音工作流。')
    if (workflow or {}).get('builtinGroup') in disabled:raise ValueError('此系统内置能力已停用。')
    if c['type']=='comfyui' and not workflow:raise ValueError('请选择ComfyUI工作流并设置节点映射。')
    if c['type']=='comfyui' and (workflow.get('type')=='autodl' or workflow.get('kind',kind)!=kind):raise ValueError('工作流输出类型与生成任务不匹配。')
    plugin=deepcopy(configuration_catalog.get_config('plugins',c.get('pluginId') or c['id'])) if c['type']=='plugin' else None
    if plugin and plugin.get('disabled'):raise ValueError('此插件已停用。')
    if plugin and plugin.get('runtime'):
        import plugin_packages as packages
        packages.validate_manifest(plugin)
        packages.validate_parameters(parameters)
        packages.read_package(workspace_runtime.store.DATA,plugin['packageSha256'])
        if kind not in plugin['kinds']:raise ValueError('导入插件不支持此输出类型。')
        parameters={**deepcopy(plugin.get('parameters',{})),**parameters}
    asset=next((a for a in p['assets'] if a['id']==data.get('assetId')),None)
    if data.get('assetId') and not asset:raise ValueError('目标资产不存在。')
    if asset and kind == 'audio':
        import voice_identity as VI
        asset = VI.owner(p, asset)
        data = {**data, 'assetId': asset['id']}
    if operation=='asset_prompt' and (kind!='text' or asset is None):raise ValueError('asset_prompt需要文字服务（kind=text）并指定单个assetId。')
    if asset and operation not in {'asset_prompt','generate'}:raise ValueError('此操作不能指定assetId。')
    requested=data.get('shotIds') if data.get('shotIds') is not None else []
    if not isinstance(requested,list) or any(not isinstance(x,str) or not x for x in requested):raise ValueError('shotIds需要镜头编号数组。')
    if len(set(requested))!=len(requested):raise ValueError('镜头编号不能重复。')
    missing=set(requested)-{s['id'] for s in ep['shots']}
    if missing:raise ValueError('目标镜头不存在：'+', '.join(sorted(missing)))
    if asset and requested:raise ValueError('资产任务不能同时指定镜头。')
    # A single semantic pass precedes a batch of writers. Ordinary saves never
    # call a provider, and later writes reuse the matching plan/source cache.
    if data.get('prepareRelations') and operation in {'prompt','blocking'} and not asset and data.get('sourcePolicy')!='storyboard-faithful-v1':
        import asset_relations as AR
        if not isinstance(parameters.get('instruction',''),str):raise ValueError('文字任务补充要求需要文字。')
        if len(AR.assets_for(p,ep))>1 and (parameters.get('instruction') or data.get('prompt') or not AR.current(p,ep,requested)):
            relation_instruction='\n\n'.join(dict.fromkeys(x.strip() for x in (parameters.get('instruction',''),data.get('prompt','')) if x and x.strip()))
            relation=build_jobs(dict(projectId=p['id'],episodeId=data.get('episodeId') or p['activeEpisodeId'],
                kind='text',operation='asset_relations',providerId=c['id'],autoAdopt=True,
                shotIds=requested if parameters.get('instruction') or data.get('prompt') else [],
                workflowId=data.get('workflowId'),parameters={**deepcopy(parameters),'instruction':relation_instruction}),state)[0]
            relation['request']['relationFollowup']={**deepcopy(data),'prepareRelations':False}
            return [relation]
    if operation=='canvas' and (asset or requested):raise ValueError('画布任务不能同时指定资产或镜头。')
    targets=[None] if asset or operation in {'split','novel','assets','memory','canvas','reference_align','asset_relations'} else [s for s in ep['shots'] if s['id'] in requested] if requested else ep['shots']
    if not targets:raise ValueError('请先选择至少一个镜头。')
    result=[]
    target_info,target_workflow=video_target(data,c,for_split=operation=='split') if operation=='prompt' or (operation=='split' and (data.get('targetProviderId') or data.get('targetWorkflowId'))) else (None,None)
    source_policy=data.get('sourcePolicy')
    if source_policy is not None and source_policy!='storyboard-faithful-v1':
        raise ValueError('不支持的提示词来源方式。')
    if source_policy and (kind!='text' or operation!='prompt'):
        raise ValueError('分镜保真仅用于视频提示词任务。')
    recover_source=data.get('recoverStoryboard',False)
    if not isinstance(recover_source,bool) or recover_source and not source_policy:
        raise ValueError('分镜恢复需要分镜保真任务及明确的恢复选择。')
    base_parameters = deepcopy(parameters)
    for target in targets:
        parameters = deepcopy(base_parameters)
        target=AS.shot_view(p,data.get('episodeId') or p.get('activeEpisodeId'),target)
        original_target=deepcopy(target)
        source_notes=None
        faithful=bool(source_policy and target and (target_info or {}).get('isH3'))
        if faithful:
            target,source_notes=storyboard_prompt_source(target,recover_source)
        manual=data.get('prompt','')
        default=A.image_prompt(p,asset) if asset and kind=='image' and operation=='generate' and not manual.strip() else manual
        compile_target=deepcopy(target)
        if operation=='prompt' and target:
            import prompt_content as PC
            compile_target=PC.projected_shot(target,PC.prepare(target))
        if target and kind!='text':
            if manual.strip():compile_target['prompt']=manual;compile_target.pop('promptDoc',None)
            elif kind=='image' and target.get('blockingPrompt'):compile_target['prompt']=target['blockingPrompt'];compile_target.pop('promptDoc',None)
            elif kind=='image' and target.get('internalShots'):
                import segments
                compile_target['prompt']=segments.first_frame_description(p,target)
                compile_target.pop('promptDoc',None)
        input_assets=GC.validate_asset_references(p,compile_target)
        input_workflow=target_workflow or workflow
        xilin=(input_workflow or {}).get('adapter') in {'xilin-h3-v1','autodl-native-v1'}
        input_provider=(target_info or {}).get('providerType',c['type'])
        compile_model=target_info if operation=='prompt' else ({**c,'model':parameters.get('model') or c.get('videoModel'),'mode':parameters.get('mode')} if kind=='video' else None)
        compiled=shot_inputs.compile_item(p,ep,compile_target,input_workflow,include_voices=kind!='image' and operation!='blocking' and (not xilin or 'audio' in input_workflow['contract']['inputs']),validate_prompt=kind=='video',strict_inputs=input_provider not in {'comfyui','runninghub'} and not xilin,target=compile_model) if target and kind!='audio' else dict(prompt=default,references=[],voices=[],duration=(target or {}).get('duration',6),ratio=p.get('ratio','16:9'))
        if asset and kind=='image' and operation=='generate' and (asset.get('mediaId') or asset.get('identityMediaId')):
            media=workspace_media.media_record(asset.get('mediaId') or asset['identityMediaId'])
            if media['mime'].startswith('image/'):
                compiled['references'].append(dict(assetId=asset['id'],mediaId=media['id'],name=asset['name'],type='image',slot=1,file=media['file']))
        if kind=='audio':
            if asset:
                if asset.get('kind') not in {'character','voice'}:raise ValueError('只有人物和独立声音资产可以生成音色。')
                if c['type'] not in {'minimax-voice','bailian-voice'}:raise ValueError('生成音色请选择音色设计服务；IndexTTS2需要已有声音样本。')
                import asset_voices as AV
                compiled['prompt']=manual.strip() or AV.description(p,asset)
            else:
                import voice_audio
                compiled['prompt'], compiled['speech'], voice_selection = voice_audio.prepare(p,target,parameters,manual)
                # Clone workflows default to the chosen project voice. Explicit
                # task overrides remain available for a deliberate audition.
                if workflow and workflow.get('kind')=='audio' and voice_selection.get('voiceMediaId'):
                    slots=parameters.setdefault('mediaSlots',{})
                    audio=slots.setdefault('audio',[])
                    if not audio:audio.append(voice_selection['voiceMediaId'])
                    elif not audio[0] or audio[0]=='__auto__':audio[0]=voice_selection['voiceMediaId']
        if manual.strip() and kind=='text':compiled['prompt']=manual
        if operation=='canvas':
            compiled['prompt']=canvas_data['prompt']
            if not compiled['prompt'].strip():raise ValueError('当前节点及上游缺少文字提示。')
            for media_id in canvas_data['mediaIds']:
                m=workspace_media.media_record(media_id);t=m['mime'].split('/')[0]
                compiled['references'].append(dict(mediaId=media_id,name=m['name'],type=t,slot=sum(x['type']==t for x in compiled['references'])+1))
        identifier=uuid4().hex
        prompt=compiled['prompt']
        template_metadata={}
        if kind=='text' and operation in {'split','novel','assets','asset_prompt','prompt','memory','blocking'}:
            if operation in {'asset_prompt','prompt','memory','blocking'}:
                writing_mode=writing_requests.prompt_mode(target,data.get('promptMode','auto')) if operation=='prompt' else None
                prompt=writing_requests.prompt_for(operation,p,ep,target,state,asset,compiled,target_info,template_metadata,writing_mode,writer_provider=c)
                if manual.strip():prompt+='\n本次补充要求：\n'+manual
            elif manual and T.selected_preset(state,p)!=T.BATCH_PRESET:
                prompt=manual
                template_metadata=dict(operation=operation,origin='manual',sha256=T.digest(manual))
            else:prompt=writing_requests.prompt_for(operation,p,ep,target,state,asset,compiled,target_info,template_metadata,writer_provider=c,asset_kind=parameters.get('kind'))
            if parameters.get('instruction'):
                if not isinstance(parameters['instruction'],str):raise ValueError('文字任务补充要求需要文字。')
                prompt+='\n本次补充要求：\n'+parameters['instruction']
        if operation=='assets' and parameters.get('kind'):
            prompt+='\n本次资产类型筛选：只提取kind='+parameters['kind']+'的资产；assets数组中不要返回其他类型。'
        if operation=='reference_align':
            import reference_alignment as RA
            alignment_data=RA.prepare(p,ep,requested)
            prompt=RA.prompt(alignment_data)
        if operation=='asset_relations':
            import asset_relations as AR
            relation_data=AR.prepare(p,ep,requested)
            relation_data['instructions']=parameters.get('instruction','')
            prompt=AR.prompt(relation_data)
        messages=template_metadata.pop('messages',None)
        fidelity=None
        # Keep the selected template and every system byte intact.  The extra
        # projection belongs to the user input and the software output compiler.
        if faithful and messages and template_metadata.get('effectivePresetId')==T.QINGYU_PRESET and not template_metadata.get('nativeOutput'):
            import prompt_fidelity as PF
            fidelity=PF.freeze(target,template_metadata.get('promptReferences',[]),target_info,source_notes,
                               project={**p,'activeEpisodeId':workspace_state.episode_id(p,ep)})
            payload=json.loads(messages[-1]['content'])
            payload['sourcePolicy']=source_policy
            payload['frozenStoryboard']=deepcopy(fidelity)
            if 'currentPrompt' in payload:
                payload['previousDraft']=payload['currentPrompt']
                payload['currentPrompt']=fidelity['sourceText']
                payload.pop('currentPromptReferences',None)
            payload['scope']['authoritativeFields']=['frozenStoryboard','promptContent','currentShot.duration']
            messages[-1]['content']=json.dumps(payload,ensure_ascii=False)
        if recover_source and not fidelity:
            raise ValueError('此模板暂不支持分镜恢复候选，请使用内置H3视频模板。')
        if messages:
            extra=[x for x in (manual,parameters.get('instruction')) if x]
            if operation=='assets' and parameters.get('kind'):extra.append('只提取kind='+parameters['kind'])
            if extra:
                payload=json.loads(messages[-1]['content']);payload['userInstructions']=extra
                messages[-1]['content']=json.dumps(payload,ensure_ascii=False)
            prompt=('\n输入：\n' if template_metadata.get('messageFormat')=='separate-input-v1' else '\n\n').join(m['content'] for m in messages)
        compiled['prompt']=prompt
        if kind == 'video':
            # Freeze the same project/task ratio for every adapter. Connection or
            # workflow defaults must not silently override the script's format.
            import project_metadata
            ratio = project_metadata.normalize_ratio(parameters.get('ratio') or compiled['ratio'])
            parameters = {**parameters, 'ratio': ratio}
            compiled['ratio'] = ratio
        request=dict(promptMaxLength=int(p.get('promptMaxLength',7000)),prompt=prompt,compiled=compiled,parameters=deepcopy(parameters),workflow=deepcopy(workflow),provider=deepcopy(c),frozenGraph=deepcopy(canvas))
        if operation=='assets':request.update(assetResolutionVersion=1,assetFormatVersion=1)
        if kind=='audio' and not asset:request['voiceSelection']=voice_selection
        if messages:request['messages']=messages
        if 'promptReferences' in template_metadata:request['promptReferences']=template_metadata.pop('promptReferences')
        if 'promptContent' in template_metadata:request['promptContent']=template_metadata.pop('promptContent')
        if fidelity:
            request.update(sourcePolicy=source_policy,promptFidelity=fidelity,
                           promptSourceShot=snapshot_shot(target),sourceRecovery=source_notes)
        if template_metadata:
            template_metadata['requestSha256']=T.digest(prompt)
            request['template']=template_metadata
        if target_info:request['target']=deepcopy(target_info)
        if plugin is not None:request['pluginManifest']=deepcopy(plugin)
        snapshot=dict(shot=snapshot_shot(original_target),fingerprint=shot_fingerprint(original_target) if original_target else None,script=ep.get('script',''),episodeName=p.get('episode','') if ep is p else ep.get('name',''))
        if operation=='reference_align':snapshot['referenceAlignment']=alignment_data
        if operation=='asset_relations':snapshot['assetRelations']=relation_data
        if operation=='assets':snapshot['assetSource']=asset_extraction.snapshot(ep)
        if operation=='split':
            original=project_access.find_project(state,data['projectId'])
            snapshot['storyboardFingerprint']=storyboard_fingerprint(original,data.get('episodeId'))
            snapshot['storyboardDraftFingerprint']=storyboard_draft_fingerprint(original,data.get('episodeId'))
        if operation in {'prompt','blocking'}:snapshot['storyboardContext']=deepcopy(workspace_state.storyboard_context(p,ep))
        if asset is not None:
            snapshot['asset']=deepcopy(asset)
            if kind=='audio':snapshot['voiceMediaId']=AV.media_id(p,asset)
        if operation=='memory':
            snapshot['memoryFingerprint']=memory_fingerprint(p)
            snapshot['memoryInputFingerprint']=memory_fingerprint(p,input_only=True)
        if canvas_data:snapshot['canvasFingerprint']=canvas_data['fingerprint']
        if operation=='novel':
            source=data.get('prompt') if storyboard_result.EPISODE_MARKER.search(data.get('prompt','')) else ep.get('script','')
            snapshot.update(storyboard_result.novel_expectation(data.get('expectedEpisodes',parameters.get('expectedEpisodes')),source))
        job=dict(autoExtract=bool(data.get('autoExtract')) and operation=='assets',autoAdopt=bool(data.get('autoAdopt')),id=identifier,kind=kind,operation=operation,providerId=c['id'],projectId=p['id'],episodeId=data.get('episodeId') or p['activeEpisodeId'],targetId=target['id'] if target else data.get('canvasNodeId'),canvasNodeId=data.get('canvasNodeId'),assetId=data.get('assetId'),status='queued',request=request,snapshot=snapshot,partial='',result=None,error=None,remoteId=None,createdAt=utc_timestamp(),updatedAt=utc_timestamp(),usage={},cost=None,applied=False,events=[dict(at=utc_timestamp(),status='queued')])
        job['assetScopeVersion']=1
        if target and not asset and not canvas_data:
            if operation=='prompt' and source_policy and not recover_source and data.get('autoApplyPrompt') is True and job['autoAdopt']:
                request['autoApplyPrompt']=True
            if kind=='video' and operation=='generate' and data.get('submitVideoDirectly') is True:
                request['submitVideoDirectly']=True
        if kind!='text' and data.get('submitDirectly') is True:
            request['submitDirectly']=True
        if fidelity and not request.get('autoApplyPrompt'):job['autoAdopt']=False
        if job['autoAdopt'] and operation in {'asset_relations','prompt'} and not asset and not canvas_data:
            job['serverAutoAdopt']=True
        if asset and kind!='audio':job['assetLookId']=asset.get('assetLookId')
        if operation=='prompt':request['promptMode']=writing_mode
        if operation=='split' and data.get('preparePrompts'):
            if not target_info or not target_info.get('providerId'):raise ValueError('接着生成提示词需要选择目标视频模型或工作流。')
            request['preparePrompts']=dict(providerId=c['id'],workflowId=data.get('workflowId'),parameters=deepcopy(parameters),targetProviderId=target_info['providerId'],targetWorkflowId=target_info.get('workflowId'),targetParameters=deepcopy(data.get('targetParameters',{})),prepareRelations=bool(data.get('prepareRelations')))
        if workspace_state.job_scoped(job):
            owner=workspace_state.owner(p,job['episodeId']);job['planId']=owner.get('activePlanId',owner['id']+'-plan')
        __import__('video_settings').prepare(job)
        R.prepare(job)
        if c['type']=='comfyui':
            import comfy_workflows as CW
            CW.prepare(job)
        GC.preflight(job)
        TC.configure(job)
        if fidelity:
            # Catch a source/compiler incompatibility before spending a model call.
            candidate=PF.assemble(fidelity)
            SB.validate_prompt_result(candidate['text'],SB.prompt_source_shot(job),request.get('target'),
                request['compiled'],request['promptMaxLength'],**SB.prompt_validation_options(job))
        snapshot['references']=GC.reference_snapshot(job,p,input_assets)
        result.append(job)
    return result
