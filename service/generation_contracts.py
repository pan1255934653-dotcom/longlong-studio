"""Local generation contracts shared by planning, execution and adoption."""
import configuration_catalog
import workspace_media
import workspace_runtime
import workflow_templates
import asset_identity
import provider_inputs
import workspace_state
import hashlib
import json
import re


class ReferenceChanged(ValueError):
    pass


def validate_asset_references(project, shot):
    """Explicit IDs are contracts; ordinary prose and missing images stay usable."""
    import prompt_documents as PD
    if not shot: return []
    ids = {a['id'] for a in project['assets']}
    document=PD.current_document(shot,project)
    bindings = PD.references(document) if document else shot.get('referenceBindings', [])
    requested = {b['assetId'] for b in bindings if b.get('assetId')}
    textual_ids = {b['assetId'] for b in bindings if b.get('assetId') and not b.get('mediaId')}
    requested.update((shot.get('assetOverrides') or {}).values())
    missing = requested - ids
    if missing: raise ValueError('素材引用指向不存在的资产：' + '、'.join(sorted(missing)) + '，请重新选择。')
    prompt = PD.text(document, preserve_speech=True) if document else shot.get('prompt', '')
    visual = re.sub(r'<d>.*?</d>', '', prompt, flags=re.S)
    for name in re.findall(r'@([^\s@，。；：、,;:\n]+)', visual):
        asset = asset_identity.resolve_asset(name, project['assets'], shot.get('assetOverrides'))
        if not asset: raise ValueError('素材引用指向不存在的资产：@' + name + '，请重新选择。')
        if not any(b.get('assetId') == asset['id'] for b in bindings) and not asset.get('mediaId'):
            textual_ids.add(asset['id'])
    return [a for a in project['assets'] if a['id'] in textual_ids]


def validate_submission_enabled(job):
    """Check live switches before a new request; receipts still use frozen inputs."""
    identifier=job.get('providerId')
    if not identifier:return
    connection=configuration_catalog.get_config('connections',identifier)
    if connection.get('disabled'):raise ValueError('此连接已停用，请启用后继续或选择其他连接新建任务。')
    request=job.get('request',{})
    provider=request.get('provider') or connection
    disabled={s['id'] for s in configuration_catalog.settings().values() if s.get('disabled')}
    if any(p['id'] in disabled and job['kind'] in p['kinds'] and workflow_templates.matches(p,provider) for p in workflow_templates.PLUGINS):
        raise ValueError('此系统内置能力已停用。')
    workflow=request.get('workflow') or {}
    current=configuration_catalog.active_workflow(workflow.get('id'))
    if (workflow.get('builtinGroup') or (current or {}).get('builtinGroup')) in disabled:raise ValueError('此系统内置能力已停用。')
    if provider.get('type')=='plugin':
        plugin=configuration_catalog.get_config('plugins',(request.get('pluginManifest') or {}).get('id') or provider.get('pluginId') or provider.get('id') or identifier)
        if plugin.get('disabled'):raise ValueError('此插件已停用。')


def preflight(job):
    """No adapter execution, upload, network, budget reservation or insertion."""
    request = job['request']; params = request['parameters']; kind = job['kind']
    plugin = request.get('pluginManifest')
    if plugin and isinstance(plugin.get('parameters', {}), dict): params = {**plugin.get('parameters', {}), **params}
    text_optional = (request.get('workflow') or {}).get('contract', {}).get('mode') in {'motion', 'audio'}
    for prompt in (() if text_optional else (request.get('prompt'), request['compiled'].get('prompt'))):
        if not isinstance(prompt, str) or not prompt.strip(): raise ValueError('请填写生成提示词。')
    expected = 'json' if job['operation'] in {'split', 'assets', 'prompt', 'reference_align', 'asset_relations'} else kind
    if job['operation']=='split' and request.get('template',{}).get('outputFormat')=='screenplay':expected='text'
    native = kind=='text' and request.get('template',{}).get('nativeOutput')
    if native:expected='auto'
    declared = params.get('outputFormat', expected)
    if declared not in ({'auto','json','text'} if native else {expected}):
        raise ValueError(f'当前{job["operation"]}操作需要{expected}输出格式，不能使用{declared}。')
    if request.get('outputContract',{}).get('version') == 'h3-batch-v1':
        if request['outputContract'].get('format')!=expected or request['outputContract'].get('operation')!=job['operation']:
            raise ValueError('冻结的结构化契约与任务操作不符。')
    elif not request.get('outputContract'):
        request['outputContract'] = dict(format=declared if native else expected, operation=job['operation'])
        if job['operation']=='prompt' and request['outputContract']['format']=='json':
            request['outputContract']['validationRevision']=1
    elif request['outputContract'].get('operation')!=job['operation'] or request['outputContract'].get('format') not in ({'auto','json','text'} if native else {expected}):
        raise ValueError('冻结的输出契约与任务操作不符。')
    workflow = request.get('workflow') or {}
    if workflow.get('kind') and (kind != 'text' or job['operation'] in {'generate', 'canvas'}) and workflow['kind'] != kind:
        raise ValueError('工作流输出类型与生成任务不匹配。')
    plugin = request.get('pluginManifest')
    if plugin:
        if plugin.get('kinds') and kind not in plugin['kinds']: raise ValueError('此插件不支持当前输出类型。')
        if not isinstance(plugin.get('parameters', {}), dict): raise ValueError('插件默认参数需要JSON对象。')
    if kind == 'text':
        for key, default in (('maxTokens', 8192), ('maxContinuations', 32)):
            provider_inputs.integer(params.get(key, default), key)
        model = params.get('model') or request['provider'].get('textModel') or 'MiniMax-M3'
        if not isinstance(model, str) or not model.strip(): raise ValueError('模型名称不能为空。')
    if request['provider']['type'] == 'minimax' and kind != 'text': provider_inputs.prepare_minimax(request['provider'], job)
    if request['provider']['type'] == 'openai': __import__('custom_api').prepare(job)
    if request['provider']['type'] == 'dreamina-cli': __import__('dreamina_cli').prepare(job)


ASSET_FIELDS = ('id', 'name', 'aliases', 'kind', 'description', 'appearance', 'outfit', 'voice',
                'layout', 'scale', 'shots', 'needsReference', 'imagePrompt', 'mediaId',
                'audioId', 'voiceMediaId', 'audioMediaId', 'voiceAssetId')


def asset_hash(asset, fields=ASSET_FIELDS):
    return hashlib.sha256(json.dumps({k: asset.get(k) for k in fields},
                                    ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def asset_reference_fields(job, asset):
    # Image and voice outputs on one character can complete independently.
    # Keep input definition edits guarded, while excluding unrelated outputs.
    if job.get('assetId') and job.get('operation') == 'generate':
        if job['kind'] == 'audio':
            return ('id', 'name', 'kind', 'voice', 'description') if asset['kind'] == 'voice' or not asset.get('voice') else ('id', 'name', 'kind', 'voice')
        if job['kind'] == 'image' and asset['id'] == job['assetId']:
            return tuple(k for k in ASSET_FIELDS if k not in ('voice', 'audioId', 'voiceMediaId', 'audioMediaId', 'voiceAssetId'))
    return ASSET_FIELDS


def media_hash(record):
    with (workspace_runtime.store.DATA / 'media' / record['file']).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def reference_project(job, project):
    import asset_scope as AS
    if job.get('assetScopeVersion') and job.get('operation') != 'memory' and (job.get('assetLookId') or not job.get('assetId')) and job.get('kind') != 'audio':
        return AS.project_view(project, job.get('episodeId'))
    return project


def frozen_asset(job, ref):
    """Use saved values; older text jobs can recover them from their frozen input."""
    if isinstance(ref.get('assetSnapshot'), dict):return ref['assetSnapshot']
    aid=ref.get('assetId');snapshot=job.get('snapshot',{}).get('asset')
    if isinstance(snapshot,dict) and snapshot.get('id')==aid:return snapshot
    if ref.get('type')!='text' or ref.get('mediaId'):return None
    request=job.get('request',{});payload=None
    try:
        messages=request.get('messages')
        if messages:payload=json.loads(messages[-1]['content'])
        elif '\n输入：\n' in request.get('prompt',''):
            payload=json.JSONDecoder().raw_decode(request['prompt'].rsplit('\n输入：\n',1)[1])[0]
    except (ValueError,KeyError,TypeError):pass
    if isinstance(payload,dict):
        return next((a for a in [payload.get('currentAsset'),*payload.get('assets',[])] if isinstance(a,dict) and a.get('id')==aid),None)
    return None


def reference_fields(job, ref):
    fields=ref.get('assetFields') or ASSET_FIELDS
    if job.get('kind')=='text' and ref.get('type')=='text' and not ref.get('mediaId'):
        # Context is text, not another job's output files. A target's current
        # prompt remains guarded because saving this job would replace it.
        fields=[k for k in fields if k not in ('mediaId','audioId','voiceMediaId','audioMediaId','voiceAssetId') and (k!='imagePrompt' or ref.get('assetId')==job.get('assetId'))]
    return fields


def relevant_reference(job, ref):
    return not (job.get('operation')=='asset_prompt' and ref.get('type')=='text' and not ref.get('mediaId') and ref.get('assetId')!=job.get('assetId'))


def asset_values(asset, fields):
    # Missing/empty optional values have the same meaning in prompt input.
    return {k:(None if (asset or {}).get(k) in ('',[],{}) else (asset or {}).get(k)) for k in fields}


def asset_review_token(job, project):
    project=reference_project(job,project)
    asset=next((a for a in project['assets'] if a['id']==job.get('assetId')),None)
    fields=reference_fields(job,dict(assetId=job.get('assetId'),type='text'))
    return hashlib.sha256(json.dumps(dict(jobId=job['id'],asset=asset_values(asset,fields),lookId=(asset or {}).get('assetLookId')),ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def reference_snapshot(job, project, input_assets=()):
    """Capture the actual slots after workflow overrides, including voice inputs."""
    import storyboard as SB
    request = job['request']; assets = {a['id']: a for a in project['assets']}
    refs = SB.reference_manifest(request['compiled'], request.get('target'))
    if 'effectiveMediaSlots' in request:
        by_media = {r['mediaId']: r for r in refs}
        refs = []
        mapped = {b['source'] for b in (request.get('workflow') or {}).get('bindings', [])}
        for role, ids in request['effectiveMediaSlots'].items():
            if role not in mapped: continue
            for slot, mid in enumerate(ids, 1):
                if mid:
                    refs.append(dict(by_media.get(mid, {}), mediaId=mid, slot=slot, role=role,
                                     type='image' if role in {'first_frame', 'last_frame'} else role))
    frozen = []
    for order, ref in enumerate(refs, 1):
        record = workspace_media.media_record(ref['mediaId'])
        if record['mime'].split('/')[0] != ref['type']: raise ValueError('参考媒体类型与实际文件不一致。')
        aid = ref.get('assetId')
        if not aid:
            owners = [a for a in assets.values() if record['id'] in [a.get(k) for k in ('mediaId', 'audioId', 'voiceMediaId', 'audioMediaId')]]
            if len(owners) == 1: aid = owners[0]['id']
        asset = assets.get(aid)
        if aid and asset is None: raise ValueError('素材引用指向不存在的资产：' + aid)
        frozen.append(dict(order=order, assetId=aid, name=ref.get('name') or (asset or {}).get('name') or record['name'],
                           mediaId=record['id'], type=ref['type'], slot=ref['slot'], role=ref.get('role'),
                           sha256=media_hash(record), assetFields=list(asset_reference_fields(job, asset)) if asset else None,
                           assetSha256=asset_hash(asset, asset_reference_fields(job, asset)) if asset else None))
    # Templates receive these textual asset definitions, even without images.
    textual = list(input_assets)
    if job['kind'] == 'text' and request.get('template') and request['template'].get('origin') != 'manual':
        import asset_scope as AS
        ids=AS.members(project,workspace_state.working_episode(project,job.get('episodeId')) if project.get('episodes') else project) if job.get('operation')!='memory' else {a['id'] for a in project['assets']}
        textual = [a for a in project['assets'] if a['id'] in ids]
    # A speaker can reference a separate voice asset; its selection is an input too.
    for ref in refs:
        if ref['type'] == 'audio':
            voice_id = assets.get(ref.get('assetId'), {}).get('voiceAssetId')
            if voice_id and voice_id in assets: textual = [*textual, assets[voice_id]]
    if job.get('assetId'):
        target_asset = assets[job['assetId']]
        textual = [*textual, target_asset]
        if job['kind'] == 'audio' and target_asset['kind'] == 'character' and not target_asset.get('voice'):
            import asset_voices as AV
            source = AV.linked_voice(project, target_asset)
            if source: textual.append(source)
    captured = {r['assetId'] for r in frozen}
    for asset in textual:
        if asset['id'] not in captured:
            frozen.append(dict(order=len(frozen)+1, assetId=asset['id'], name=asset['name'],
                               mediaId=None, type='text', slot=None, role='context',
                               assetFields=list(asset_reference_fields(job, asset)),
                               sha256=asset_hash(asset, asset_reference_fields(job, asset)),
                               assetSha256=asset_hash(asset, asset_reference_fields(job, asset))))
            captured.add(asset['id'])
    for ref in frozen:
        if ref.get('assetId') in assets:
            ref['assetSnapshot']={k:assets[ref['assetId']].get(k) for k in ref.get('assetFields') or ASSET_FIELDS}
    return frozen


def changed_references(job, project, target=None):
    """Legacy jobs lack this field and retain their existing adoption semantics."""
    import asset_scope as AS
    project=reference_project(job,project)
    if job.get('assetScopeVersion'):target=AS.shot_view(project,job.get('episodeId'),target)
    assets = {a['id']: a for a in project['assets']}; changes = []
    if 'references' in job.get('snapshot', {}):
        import prompt_documents as PD
        original = job['snapshot'].get('shot')
        if target is not None and original is not None and (
                not PD.same_references(original, target) or
                original.get('assetOverrides', {}) != target.get('assetOverrides', {})):
            changes.append(dict(order=0, assetId=None, mediaId=None, name='镜头引用版本或顺序'))
        if job.get('canvasNodeId'):
            import contracts as C
            identifier = job['canvasNodeId']; frozen = job['request']['frozenGraph']
            try:
                old = next(n for n in frozen['nodes'] if n['id'] == identifier)
                current = next(n for n in project['canvas']['nodes'] if n['id'] == identifier)
                changed = (C.canvas_input(frozen, identifier)['mediaIds'] != C.canvas_input(project['canvas'], identifier)['mediaIds'] or
                           old.get('parameters', {}).get('mediaSlots') != current.get('parameters', {}).get('mediaSlots'))
            except (ValueError, StopIteration): changed = True
            if changed: changes.append(dict(order=0, assetId=None, mediaId=None, name='画布引用版本或顺序'))
    for ref in job.get('snapshot', {}).get('references', []):
        if not relevant_reference(job,ref):continue
        aid = ref.get('assetId'); asset = assets.get(aid);before=frozen_asset(job,ref)
        fields=reference_fields(job,ref)
        changed = bool(aid and (asset is None or (asset_values(asset,fields)!=asset_values(before,fields) if before is not None else asset_hash(asset,ref.get('assetFields') or ASSET_FIELDS)!=ref['assetSha256'])))
        if ref.get('mediaId'):
            try: changed = changed or media_hash(workspace_media.media_record(ref['mediaId'])) != ref['sha256']
            except (ValueError, OSError): changed = True
        if changed: changes.append(dict(order=ref['order'], assetId=aid, mediaId=ref.get('mediaId'), name=ref['name']))
    return changes


def validate_frozen_media(job):
    for ref in job.get('snapshot', {}).get('references', []):
        if ref.get('mediaId'):
            try: unchanged = media_hash(workspace_media.media_record(ref['mediaId'])) == ref['sha256']
            except (ValueError, OSError): unchanged = False
            if not unchanged: raise ValueError('提交前发现引用文件变化或缺失：' + ref['name'] + '，请按当前素材新建任务。')


def reference_review(job, project, target=None):
    """Explain saved changedReferences against the frozen input and current records."""
    from copy import deepcopy
    import contracts as C
    frozen=job.get('snapshot',{}).get('references',[])
    project=reference_project(job,project)
    assets={a['id']:a for a in project['assets']}
    current_changes=changed_references(job,project,target)
    def media(ref):
        item=deepcopy(ref)
        if item.get('mediaId'):
            try:
                record=workspace_media.media_record(item['mediaId'])
                item['media']=dict(id=record['id'],name=record['name'],mime=record['mime'])
            except ValueError:item['media']=None
        return item
    rows=[]
    for change in current_changes:
        if change['order']==0:
            before=frozen
            if job.get('canvasNodeId'):
                try:after=[dict(order=i,assetId=None,name='',mediaId=mid) for i,mid in enumerate(C.canvas_input(project['canvas'],job['canvasNodeId'])['mediaIds'],1)]
                except ValueError:after=[]
            else:
                after=[dict(ref,order=i) for i,ref in enumerate((target or {}).get('referenceBindings',[]),1)]
            rows.append(dict(change,before=[media(r) for r in before],after=[media(r) for r in after]))
            continue
        before=next((r for r in frozen if r['order']==change['order']),change)
        after=deepcopy(before);asset=assets.get(before.get('assetId'))
        if before.get('assetId') and not asset:after=None
        else:
            if asset:
                after.update(name=asset['name'],assetSha256=asset_hash(asset))
                if before.get('type')=='image':after['mediaId']=asset.get('mediaId')
                elif before.get('type')=='audio':
                    voice=assets.get(asset.get('voiceAssetId'),asset)
                    after['mediaId']=voice.get('audioId') or voice.get('voiceMediaId') or voice.get('audioMediaId') or voice.get('mediaId')
            if after.get('mediaId'):
                try:after['sha256']=media_hash(workspace_media.media_record(after['mediaId']))
                except (ValueError,OSError):after['sha256']=None
            elif before.get('type')=='text' and asset:after['sha256']=asset_hash(asset)
        original=frozen_asset(job,before);fields=reference_fields(job,before)
        differences=[dict(field=k,before=(original or {}).get(k),after=(asset or {}).get(k)) for k in fields if original is not None and asset_values(original,[k])!=asset_values(asset,[k])]
        rows.append(dict(change,before=[media(before)],after=[media(after)] if after else [],fields=differences,baselineAvailable=original is not None))
    return dict(jobId=job['id'],hasSnapshot='references' in job.get('snapshot',{}),
                changedReferences=rows,currentlyChanged=current_changes,
                currentText=assets.get(job.get('assetId'),{}).get('imagePrompt','') if job.get('operation')=='asset_prompt' else None)
