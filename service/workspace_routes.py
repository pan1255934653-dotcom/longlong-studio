"""HTTP request and response contracts for production workspace operations."""
import generation_plan
import configuration_catalog
import workspace_media
import workflow_templates
import project_access
import workspace_archive
import workspace_state
from copy import deepcopy
from uuid import uuid4
from timestamps import utc_timestamp
import json
import os
import re
import tempfile
from urllib.parse import parse_qs, urlsplit

import features
import shot_inputs


def segment_plan(store, data, *, apply):
    import segments
    current = store.load_state()
    if data.get('revision') != current['revision']:
        return dict(error='工作区已有新版本，请刷新后重新预览。'), 409
    state = current['state']; p = project_access.find_project(state, data['projectId'])
    ep = workspace_state.owner(p, data.get('episodeId')); workspace_state.ensure_plans(ep)
    schema = None
    if data.get('targetProviderId') or data.get('targetWorkflowId'):
        target, _ = generation_plan.video_target(data, {})
        schema = target.get('durationSchema')
    result = segments.plan(ep['shots'], data, schema)
    if not apply: return result, 200
    identifier = uuid4().hex
    ep['plans'].append(dict(id=identifier, name=data.get('name') or '生成段编排', shots=deepcopy(result['shots']),
                           storyboardContext=deepcopy(ep.get('storyboardContext', {})), sourceScript=ep['script'],
                           createdAt=utc_timestamp(), segmentPlanning={k:v for k,v in result.items() if k != 'shots'}))
    ep['activePlanId'] = identifier; ep['shots'] = result['shots']
    if p['activeEpisodeId'] == ep['id']: workspace_state.activate(p, ep['id'])
    revision = store.save_state(current['revision'], state, reference_edits=False)
    if revision is None: return dict(error='工作区已有新版本，请重新预览。'), 409
    return dict(revision=revision, planId=identifier, **result), 200


def compile_request(store, data):
    state=store.load_state()['state']; p=project_access.find_project(state,data['projectId']); ep=workspace_state.working_episode(p,data.get('episodeId'))
    ids=data.get('shotIds') or [s['id'] for s in ep['shots']]
    workflow=configuration_catalog.active_workflow(data.get('workflowId'))
    target=None
    if data.get('kind')!='image' and (data.get('providerId') or data.get('targetProviderId')):
        connection=configuration_catalog.get_config('connections',data.get('targetProviderId') or data['providerId'])
        target,workflow=generation_plan.video_target({**data,'targetParameters':data.get('parameters',{})} if data.get('kind','video')=='video' else data,connection)
    if not isinstance(ids,list) or any(not isinstance(i,str) for i in ids) or set(ids)-{s['id'] for s in ep['shots']}:raise ValueError('shotIds包含无效镜头。')
    if not isinstance(data.get('prompt',''),str):raise ValueError('提示词需要文字。')
    items=[]
    for shot in ep['shots']:
        if shot['id'] not in ids:continue
        shot=deepcopy(shot)
        if data.get('prompt','').strip():shot['prompt']=data['prompt'];shot.pop('promptDoc',None)
        elif data.get('kind')=='image' and shot.get('blockingPrompt'):shot['prompt']=shot['blockingPrompt'];shot.pop('promptDoc',None)
        items.append(shot_inputs.compile_item(p,ep,shot,workflow,include_voices=data.get('kind')!='image',target=target,validate_prompt=data.get('kind') not in {'text','image'}))
    return dict(items=items)


def dispatch_get(h,path,store):
    query=parse_qs(urlsplit(h.path).query)
    if path=='/api/workflow-popularity':
        import workflow_popularity
        h.json_response(workflow_popularity.get(store.DATA, force=query.get('refresh')==['1']))
        return True
    if path=='/api/catalog':
        import builtin_capabilities
        import dreamina_cli
        import exporter
        import faces
        import reference_providers
        import runninghub_library
        import voice_credentials
        connections=workflow_templates.connections_with_defaults(configuration_catalog.config('connections'))
        plugins=configuration_catalog.config('plugins')
        presets=deepcopy(reference_providers.PRESETS)
        credentials={}
        for c in presets+connections:
            if c.get('keyEnv'):
                credentials[c['keyEnv']]=dict(env=c['keyEnv'],label=c.get('name') or c['keyEnv'],configured=bool(voice_credentials.resolve(c['keyEnv'])),providerType=c['type'])
        for p in plugins:
            for env in p.get('secretEnv',{}).values():
                if env and env not in credentials:
                    credentials[env]=dict(env=env,label=p.get('name') or env,configured=bool(os.environ.get(env)))
        for c in connections:
            c['keyConfigured']=bool(voice_credentials.resolve(c.get('keyEnv',''))) or not c.get('keyEnv')
            for server in c.get('servers',[]):
                env=server.get('keyEnv') or c.get('keyEnv','')
                server['keyConfigured']=not env or bool(os.environ.get(env))
                if env:credentials.setdefault(env,dict(env=env,label=server.get('name') or env,configured=bool(os.environ.get(env))))
        h.json_response(dict(runninghubPresets=runninghub_library.PRESETS,builtinCapabilities=builtin_capabilities.catalog(),providerPresets=presets,connections=connections,workflows=configuration_catalog.workflows_with_defaults(configuration_catalog.config('workflows')),plugins=plugins,credentialOptions=list(credentials.values()),localDraftRoots=exporter.draft_roots(),faceDetection=faces.capability(),dreaminaAvailable=bool(dreamina_cli.executable())))
    elif path=='/api/builtins/detail':
        import builtin_capabilities
        h.json_response(builtin_capabilities.detail(query.get('id',[''])[0]))
    elif path=='/api/video/settings':
        import reference_providers
        import video_settings
        c=configuration_catalog.get_config('connections',query.get('providerId',[''])[0])
        if c.get('disabled'):raise ValueError('当前服务已停用。')
        w=configuration_catalog.active_workflow(query.get('workflowId',[''])[0])
        if not w and c['type']=='autodl':w=reference_providers.workflow_for(c,None)
        h.json_response(dict(video_settings.detail(c,w),selectionId=query.get('workflowId',[''])[0]))
    elif path=='/api/workflows/fields':
        import builtin_capabilities
        w=configuration_catalog.get_config('workflows',query.get('id',[''])[0])
        h.json_response(builtin_capabilities.workflow_detail(w))
    elif path=='/api/assets/prompt-draft':
        import asset_scope
        import asset_catalog as A
        p=project_access.find_project(store.load_state()['state'],query.get('projectId',[''])[0])
        a=next((a for a in p['assets'] if a['id']==query.get('assetId',[''])[0]),None)
        if a:a=asset_scope.effective(a,query.get('episodeId',[p.get('activeEpisodeId')])[0])
        if not a or a.get('kind') not in A.VISUAL_KINDS:raise ValueError('请选择人物、场景或道具。')
        text=lambda value:value if isinstance(value,str) else ''
        prompt=text(a.get('imagePrompt'));origin=a.get('imagePromptOrigin','manual')
        if not prompt.strip():
            version=next((v for v in a.get('versions',[]) if v.get('mediaId') and v['mediaId']==a.get('mediaId')), {})
            prompt=text(version.get('imagePrompt'))
            if not prompt and version.get('jobId'):
                import jobs
                try:job=jobs.get_job(version['jobId'])
                except ValueError:job={}
                if job.get('projectId')==p['id'] and job.get('assetId')==a['id'] and job.get('kind')=='image' and any(m['id']==a.get('mediaId') for m in (job.get('result') or {}).get('media',[])):
                    prompt=text(job['request'].get('prompt'))
            origin='recovered' if prompt.strip() else 'basic'
            prompt=prompt if prompt.strip() else A.image_prompt(p,a)
        h.json_response(dict(prompt=prompt,origin=origin))
    elif path=='/api/assets/reconcile':
        import asset_recovery
        h.json_response(asset_recovery.request(store,{k:v[0] for k,v in query.items()}))
    elif path=='/api/assets/export':
        import asset_export
        snapshot=store.load_state()
        p=project_access.find_project(snapshot['state'],query.get('projectId',[''])[0])
        with tempfile.TemporaryFile() as output:
            asset_export.build_archive(
                p,workspace_media.media_record,store.DATA,output,revision=snapshot['revision'],
            )
            h.send_file(
                output,'application/zip',
                extra={'Content-Disposition':'attachment; filename="longlong-assets.zip"'},
            )
    elif path=='/api/assets/missing':
        import asset_inventory
        project_id=query.get('projectId',[''])[0]
        if not project_id:raise ValueError('请提供projectId。')
        snapshot=store.load_state();p=project_access.find_project(snapshot['state'],project_id)
        episode_id=query.get('episodeId',[None])[0];ep=workspace_state.working_episode(p,episode_id)
        owner=next(e for e in p['episodes'] if e['id']==p['activeEpisodeId']) if ep is p else ep
        result=asset_inventory.episode_inventory(p,ep,workspace_media.media_record,query.get('kind',[None])[0])
        h.json_response(dict(projectId=p['id'],episodeId=owner['id'],episodeName=p.get('episode',owner['name']) if ep is p else owner['name'],revision=snapshot['revision'],**result))
    elif path=='/api/jobs':
        import jobs
        import job_history
        preference = h.headers.get('X-Longlong-Job-History')
        encoding = h.network_encoding() if preference in ('gzip-v1', 'strings-v1') else None
        compact = bool(encoding) and preference == 'strings-v1'
        cache = None
        scope = None
        media_metadata = h.headers.get('X-Longlong-Job-Media') == 'metadata-v1'
        if (encoding or media_metadata) and 'project' not in query:
            cache = getattr(h.server, 'full_job_history_cache', None)
            if cache is None:
                cache = vars(h.server).setdefault('full_job_history_cache', job_history.HistoryCache())
            user = getattr(h, 'user', None) or {}
            scope = (user.get('id'), user.get('role'))
        tag, payload = jobs.poll_response(h.resource_validator(), raw_history=True,
            compact=compact, cache=cache, scope=scope, encoding=encoding,
            media_metadata=media_metadata,
            delta=h.headers.get('X-Longlong-Job-Delta') == '1', project_id=query.get('project',[None])[0])
        if payload is None:
            h.send_bytes(b'', 'application/json', 304, {'ETag': tag})
        elif isinstance(payload, job_history.NetworkSnapshot):
            headers = {'ETag': 'W/' + tag}
            if payload.compressed:
                headers['Content-Encoding'] = encoding
            h.send_bytes(payload.body, 'application/json; charset=utf-8', extra=headers)
        elif isinstance(payload, bytes):
            h.send_bytes(payload, 'application/json; charset=utf-8', extra={'ETag': tag})
        else:
            h.json_response(payload, extra={'ETag': tag})
    elif path=='/api/jobs/ledger':
        import jobs
        h.send_bytes(json.dumps(jobs.execution_ledger(query.get('project',[None])[0]),ensure_ascii=False).encode(),'application/json; charset=utf-8',
                     extra={'Content-Disposition':'attachment; filename="generation-ledger.json"'})
    elif re.fullmatch(r'/api/jobs/[^/]+/references',path):
        import jobs
        h.json_response(jobs.reference_review(path.split('/')[3]))
    elif path=='/api/jobs/errors':
        import jobs
        ledger=jobs.failure_ledger(query.get('project',[None])[0],query.get('limit',['100'])[0])
        h.send_bytes(json.dumps(ledger,ensure_ascii=False).encode(),'application/json; charset=utf-8',
                     extra={'Content-Disposition':'attachment; filename="generation-errors.json"'})
    elif path=='/api/episodes/migrations':
        import episodes, jobs
        p=project_access.find_project(store.load_state()['state'],query.get('projectId',[''])[0])
        h.json_response(dict(candidates=episodes.migration_candidates(p,jobs.list_jobs(p['id']))))
    elif re.fullmatch(r'/api/jobs/[^/]+/assets-preview',path):
        import jobs
        h.json_response(jobs.asset_preview(path.split('/')[3]))
    elif re.fullmatch(r'/api/jobs/[^/]+/prompt-source',path):
        import jobs
        h.json_response(jobs.prompt_source_preview(path.split('/')[3]))
    elif re.fullmatch(r'/api/jobs/[^/]+/adoption',path):
        import jobs
        h.json_response(jobs.adoption_preview(path.split('/')[3]))
    elif path=='/api/backup':
        with tempfile.TemporaryFile() as output:
            workspace_archive.backup(store, output=output)
            h.send_file(output,'application/zip',extra={'Content-Disposition':'attachment; filename="longlong-backup.zip"'})
    elif path in {'/api/review/audio-context','/api/review/audio-preview'}:
        import review_audio
        data = {k:v[0] for k,v in query.items()}
        # parse_qs drops the intentionally blank anonymous preview owner.
        data.setdefault('previewUser','')
        if path.endswith('audio-context'):
            h.json_response(review_audio.context(store,data))
        else:
            review_audio.preview(h,store,data)
    elif path=='/api/export/inspect':
        import exporter
        p=project_access.find_project(store.load_state()['state'],query.get('project',[''])[0])
        h.json_response(exporter.inspect_export(workspace_state.working_episode(p,query.get('episode',[None])[0]),p))
    elif path=='/api/export' and query.get('format',['zip'])[0] in {'jianying','mp4'}:
        import exporter
        with store.connect() as db:
            db.execute('BEGIN')
            state = store.load_state(db)['state']
            instance = db.execute("SELECT instance FROM response_versions WHERE resource='state'").fetchone()[0]
        p=project_access.find_project(state,query.get('project',[''])[0]);ep=workspace_state.working_episode(p,query.get('episode',[None])[0])
        if query['format'][0] == 'mp4':
            output = exporter.cached_mp4(p, ep, instance)
            h.send_file(output, 'video/mp4', extra={'Content-Disposition':'attachment; filename="longlong-mp4.mp4"'})
        else:
            with tempfile.TemporaryFile() as output:
                exporter.export(p,ep,'jianying',output=output)
                h.send_file(output,'application/zip',extra={'Content-Disposition':'attachment; filename="longlong-jianying.zip"'})
    else:return False
    return True


def dispatch_post(h,path,store):
    routes={'/api/connections':'connections','/api/workflows':'workflows','/api/plugins':'plugins'}
    if path in {'/api/builtins','/api/builtins/copy'}:
        import builtin_capabilities as B
        data=json.loads(h.read_body(store.MAX_JSON));h.json_response(B.copy_workflow(data) if path.endswith('/copy') else B.save(data))
    elif path=='/api/runninghub/workflows':
        import runninghub_library
        h.json_response(runninghub_library.add_workflow(json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/comfyui/probe':
        import comfy_library
        h.json_response(comfy_library.probe(json.loads(h.read_body(store.MAX_JSON))))
    elif path in {'/api/comfyui/library','/api/comfyui/library/preview','/api/comfyui/library/use'}:
        import comfy_library
        operation={'/api/comfyui/library':comfy_library.discover,'/api/comfyui/library/preview':comfy_library.preview,'/api/comfyui/library/use':comfy_library.use}
        h.json_response(operation[path](json.loads(h.read_body(store.MAX_JSON))))
    elif path in {'/api/plugins/inspect','/api/plugins/install'}:
        import plugin_packages as packages
        raw=h.read_body(packages.MAX_UPLOAD)
        if path.endswith('/inspect'):h.json_response(packages.inspect(raw)[0])
        else:h.json_response(features.install_plugin(raw,h.headers.get('X-Plugin-SHA256',''),h.headers.get('X-Plugin-Kind','video')))
    elif path=='/api/import/file':
        import script_documents
        query=parse_qs(urlsplit(h.path).query)
        if int(h.headers.get('Content-Length','0')) > script_documents.MAX_UPLOAD:
            raise ValueError('剧本文件请控制在 16MB 内。')
        h.json_response(script_documents.extract(h.read_body(script_documents.MAX_UPLOAD),query.get('name',[''])[0]))
    elif path in {'/api/segments/preview','/api/segments/apply'}:
        result,status=segment_plan(store,json.loads(h.read_body(store.MAX_JSON)),apply=path.endswith('/apply'))
        h.json_response(result,status)
    elif path=='/api/import/preview':
        import imports
        h.json_response(imports.preview(json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/import':
        import imports
        result,status=imports.import_content(json.loads(h.read_body(store.MAX_JSON)))
        h.json_response(result,status)
    elif path=='/api/projects/share':
        import projects
        result, status = projects.share(store, json.loads(h.read_body(store.MAX_JSON)))
        h.json_response(result, status)
    elif path=='/api/projects/delete':
        import projects
        result,status=projects.delete(store, json.loads(h.read_body(store.MAX_JSON)),
                                      media_metadata=h.headers.get('X-Longlong-Job-Media') == 'metadata-v1')
        h.json_response(result,status)
    elif path=='/api/episodes':
        import episodes
        result,status=episodes.operation(json.loads(h.read_body(store.MAX_JSON)))
        h.json_response(result,status)
    elif path=='/api/restore':
        with tempfile.TemporaryFile(dir=store.DATA) as archive:
            h.copy_body(archive, workspace_archive.MAX_BACKUP_UPLOAD)
            archive.seek(0)
            h.json_response(workspace_archive.restore(store, archive))
    elif path=='/api/workflows/import':
        h.json_response(features.import_workflow(json.loads(h.read_body(store.MAX_JSON))))
    elif path in routes:
        import voice_credentials
        data=json.loads(h.read_body(store.MAX_JSON))
        h.json_response(voice_credentials.save_connection(data, features) if path=='/api/connections' else features.save_config(routes[path],data))
    elif path=='/api/compile':
        h.json_response(compile_request(store,json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/assets/auto-bind':
        import reference_bindings
        result,status=reference_bindings.auto_bind(store,json.loads(h.read_body(store.MAX_JSON)))
        h.json_response(result,status)
    elif path=='/api/media-meta':
        h.json_response(workspace_media.inspect_media(json.loads(h.read_body(store.MAX_JSON))['mediaId']))
    elif path=='/api/media-tools':
        h.json_response(workspace_media.media_tool(json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/media-faces':
        import faces
        h.json_response(faces.inspect_candidate(json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/exports/install':
        import exporter
        h.json_response(exporter.install(json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/jobs':
        import jobs
        records = jobs.create_jobs(json.loads(h.read_body(store.MAX_JSON)), actor=getattr(h,'user',None))
        if h.headers.get('X-Longlong-Job-Media') == 'metadata-v1':
            import job_history
            records = [job_history.media_summary(job) for job in records]
        h.json_response(dict(jobs=records))
    elif path in {'/api/review/audio-repairs','/api/review/audio-select'}:
        import review_audio
        action = review_audio.record if path.endswith('audio-repairs') else review_audio.select
        h.json_response(action(store,json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/review/repairs':
        import review_repairs
        h.json_response(review_repairs.record(store,json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/review/repairs/select':
        import review_repairs
        h.json_response(review_repairs.select(store,json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/assets/reuse-look':
        import asset_scope
        h.json_response(asset_scope.reuse_look(store,json.loads(h.read_body(store.MAX_JSON))))
    elif path=='/api/assets/reconcile':
        import asset_recovery
        h.json_response(asset_recovery.request(store,json.loads(h.read_body(store.MAX_JSON)),apply=True))
    elif path=='/api/jobs/preview':
        import jobs
        h.json_response(dict(jobs=jobs.preview_jobs(json.loads(h.read_body(store.MAX_JSON)))))
    elif re.fullmatch(r'/api/jobs/[^/]+/action',path):
        import jobs
        data = json.loads(h.read_body(store.MAX_JSON))
        receipt = jobs.action(path.split('/')[3],data['action'],actor=getattr(h,'user',None),review_token=data.get('reviewToken'),submit_directly=data.get('submitDirectly') is True)
        if h.headers.get('X-Longlong-Job-Media') == 'metadata-v1':
            import job_history
            receipt = {**receipt, 'job': job_history.media_summary(receipt['job'])}
        h.json_response(receipt)
    elif path=='/api/connections/test':
        import providers
        data=json.loads(h.read_body(store.MAX_JSON));h.json_response(providers.test_connection(configuration_catalog.get_config('connections',data['id'])))
    elif path=='/api/dreamina/accounts':
        import dreamina_accounts
        h.json_response(dreamina_accounts.authorization(json.loads(h.read_body(store.MAX_JSON))))
    else:return False
    return True
