"""Review/recover saved extraction candidates without rerunning a provider."""
import model_result
from timestamps import utc_timestamp
import asset_extraction
import project_access
import workspace_state
from copy import deepcopy
from workspace_transactions import begin_write
import json
import asset_adoption
import asset_catalog as A
import asset_sources as G
import asset_scope as AS


def preview(project, episode, history):
    eid=workspace_state.episode_id(project,episode)
    owner=workspace_state.owner(project,eid)
    source=asset_extraction.snapshot(episode)
    decisions=owner.get('assetResolutions',{})
    result=[];seen=set()
    extracted=[j for j in history if j.get('projectId')==project['id'] and j.get('episodeId')==eid and j.get('operation')=='assets']
    for job in sorted(extracted,key=lambda j:(j.get('createdAt',''),j['id']),reverse=True):
        if not job.get('applied') or not job.get('result'):continue
        try:
            native=bool(job.get('request',{}).get('assetFormatVersion'))
            if native:
                import asset_output
                parsed=asset_output.parse(job['result'].get('text',''),job['request'].get('parameters',{}).get('kind'))
                if parsed['status']=='unrecognized':continue
                records=list(zip(parsed['indices'],parsed['assets']))
            else:
                parsed=model_result.parse_json(job['result'].get('text',''))
                raw_records=parsed.get('assets',[]) if isinstance(parsed,dict) else parsed
                if not isinstance(raw_records,list):continue
                records=list(enumerate(raw_records))
            frozen=job.get('snapshot',{}).get('assetSource',dict(script=job.get('snapshot',{}).get('script','')))
            report=job.get('assetAdoption',{})
            omitted=report.get('rejected',[])+report.get('needsReview',[])
            indices={x['index'] for x in omitted if 'index' in x}
            names={x.get('name') for x in omitted if 'index' not in x}
        except (ValueError,TypeError):continue
        if native:
            for item in parsed['pending']:
                index=item['index'];identifier=job['id']+':'+str(index)
                if identifier in decisions or index not in indices and item['name'] not in names:continue
                result.append(dict(id=identifier,jobId=job['id'],index=index,name=item['name'],kind=item['kind'],
                    candidate=deepcopy(item['candidate']),raw=deepcopy(item['raw']),nativeOutput=True,formatIssue=True,
                    status='needsReview',reason='条目格式需要核对：'+item['reason'],existingIds=[]))
        for index,raw in records:
            if not isinstance(raw,dict) or index not in indices and raw.get('name') not in names:continue
            identifier=job['id']+':'+str(index)
            try:
                old=G.review([raw],frozen);current=G.review([raw],source)
                candidate=(current['assets'] or [A.normalize_record({k:v for k,v in raw.items() if k not in {'evidence','sourceKey','sourceName'}},None)])[0]
            except (ValueError,TypeError,KeyError):continue
            if not candidate:continue
            key=(candidate['kind'],candidate.get('sourceKey') or A.name_key(candidate['name']))
            if key in seen:continue
            seen.add(key)
            if identifier in decisions:continue
            matches=G.match_assets(project.get('assets',[]),candidate)
            excluded=set(owner.get('excludedAssetIds',[]))
            recycled=[r['payload'] for r in project.get('recycleBin',[]) if r.get('kind')=='asset']
            deleted=G.match_assets(recycled,candidate)
            # Older scene names may predate source keys. Re-ground only to check
            # a deletion; never restore or edit the recycled payload here.
            for a in recycled:
                if a.get('kind')!='scene':continue
                reviewed=G.review([a],source)['assets']
                if reviewed and reviewed[0].get('sourceKey')==candidate.get('sourceKey'):deleted.append(a)
            if deleted or any(a['id'] in excluded for a in matches):continue
            if len(matches)==1 and matches[0]['id'] in AS.members(project,episode):continue
            ready=bool(old['assets'] and current['assets'] and len(matches)<=1)
            reason='' if ready else '当前原文未能唯一对应，请核对名称或选择已有资产'
            if ready and candidate['kind']=='scene':
                # Current layout owns recovered reference prompts. A saved result
                # from an obsolete plan must not reinstate its camera directions.
                candidate['layout']=candidate['evidence'][0]['quote']
                candidate['description']=candidate['layout']
                candidate.pop('imagePrompt',None)
                if not native:candidate['imagePrompt']=A.image_prompt(project,candidate)
            result.append(dict(id=identifier,jobId=job['id'],index=index,name=candidate['name'],kind=candidate['kind'],
                               candidate=candidate,nativeOutput=native,status='ready' if ready else 'needsReview',reason=reason,
                               existingIds=[a['id'] for a in matches]))
    usage=G.scene_usage(project,episode)
    scene_jobs=[j for j in extracted if j.get('request',{}).get('parameters',{}).get('kind') in {None,'scene'}]
    return dict(candidates=result,sceneUsage=usage,sourceFingerprint=asset_extraction.fingerprint(source),
                extractionState='running' if any(j.get('status') in {'queued','submitting','polling'} for j in scene_jobs) else
                'extracted' if any(j.get('applied') for j in scene_jobs) else 'notExtracted',
                # Whether this episode ever had a whole-episode extraction (any state); a scene-only supplement is not one.
                # Same rule as the automatic-extraction check in jobs.create_jobs.
                wholeExtraction=any(not j.get('assetId') and not ((j.get('request') or {}).get('parameters') or {}).get('kind') for j in extracted),
                readyCount=sum(x['status']=='ready' for x in result),reviewCount=sum(x['status']=='needsReview' for x in result))


def resolve(project,episode,history,decisions):
    """Mutate an isolated transaction copy; callers persist only after validation."""
    choices={x['id']:x for x in preview(project,episode,history)['candidates']}
    owner=workspace_state.owner(project,workspace_state.episode_id(project,episode))
    log=owner.setdefault('assetResolutions',{})
    result=dict(createdIds=[],linkedIds=[],ignoredIds=[])
    for decision in decisions:
        identifier=decision.get('id')
        if identifier in log:continue  # retries are harmless even after UI reload
        row=choices.get(identifier)
        if not row:raise ValueError('候选已变化，请刷新后重新核对。')
        action=decision.get('action')
        if action not in {'recover','create','link','ignore'}:raise ValueError('请选择补齐、创建、关联或忽略。')
        asset_id=None;created=False
        if action=='recover' and row['status']!='ready':raise ValueError('此条目需要核对，不能自动补齐。')
        if action=='link':
            asset=next((a for a in project['assets'] if a['id']==decision.get('assetId') and (row.get('formatIssue') or a['kind']==row['kind'])),None)
            if not asset:raise ValueError('请选择同类已有资产。')
            asset_id=asset['id']
        elif action in {'recover','create'}:
            candidate=deepcopy(row['candidate'])
            if action=='create':
                candidate['name']=str(decision.get('name') or candidate['name']).strip()
                if not candidate['name']:raise ValueError('请填写资产名称。')
                if row.get('formatIssue'):
                    if decision.get('kind') not in A.KINDS:raise ValueError('请选择资产类别。')
                    candidate=dict(name=candidate['name'],kind=decision['kind'])
                if row['status']!='ready':
                    for k in ('sourceName','sourceKey','evidence'):candidate.pop(k,None)
                    candidate['aliases']=[]
                if A.normalize_record(candidate,None) is None:raise ValueError('请填写具体的资产名称和类别。')
            matches=G.match_assets(project['assets'],candidate)
            if len(matches)>1:raise ValueError('有多个同名资产，请选择要关联的一项。')
            if matches:asset_id=matches[0]['id']
            else:
                before=project['assets']
                project['assets'],adopted=asset_adoption.merge_extracted(before,[candidate],row['jobId'])
                asset_adoption.fill_extracted_prompts(project,project['assets'],adopted,before,row['jobId'],fallback=not row.get('nativeOutput'))
                created=bool(adopted['createdIds']);asset_id=(adopted['createdIds'] or adopted['mergedIds'])[0]
        if asset_id:
            AS.add_members(project,owner['id'],[asset_id])
            if row['kind']=='scene' and row['candidate'].get('sourceKey'):
                owner.setdefault('sceneAssetLinks',{})[row['candidate']['sourceKey']]=asset_id
            result['createdIds' if created else 'linkedIds'].append(asset_id)
        else:result['ignoredIds'].append(identifier)
        log[identifier]=dict(action=action,assetId=asset_id,created=created,jobId=row['jobId'],
            sourceFingerprint=asset_extraction.fingerprint(asset_extraction.snapshot(episode)),at=utc_timestamp())
    return result


def request(store,data,apply=False):
    import jobs
    with jobs.LOCK, store.connect() as db:
        if apply:begin_write(db)
        row=db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        state=workspace_state.normalize(json.loads(row['state']));project=project_access.find_project(state,data.get('projectId'))
        workspace_state.sync(project)
        episode=workspace_state.working_episode(project,data.get('episodeId'))
        history = [json.loads(r['data']) for r in db.execute(
            "SELECT data FROM jobs WHERE json_extract(data,'$.projectId')=? AND json_extract(data,'$.episodeId')=? AND json_extract(data,'$.operation')='assets'",
            (project['id'], workspace_state.episode_id(project,episode)))]
        if not apply:return dict(revision=row['revision'],**preview(project,episode,history))
        if data.get('revision')!=row['revision']:raise ValueError('工作区已变化，请刷新后重新核对。')
        decisions=data.get('decisions')
        if not isinstance(decisions,list) or not decisions or any(not isinstance(x,dict) for x in decisions):raise ValueError('请提供要处理的候选。')
        before=deepcopy(state)
        result=resolve(project,episode,history,decisions)
        import contracts
        contracts.mark_downstream(before,state)
        store.validate_state(state)
        revision=row['revision']+(state!=before)
        if state!=before:db.execute('UPDATE workspace SET revision=?,state=? WHERE id=1',(revision,json.dumps(state,ensure_ascii=False)))
        return dict(revision=revision,**result)
