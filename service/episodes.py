"""Episode ownership, recoverable operations and source-aware script imports."""
import workspace_runtime
from timestamps import utc_timestamp
import project_access
import workspace_state
from copy import deepcopy
import hashlib
import json
from script_sections import episode_structure
from uuid import uuid4




def recycle_records(project, identifiers, kind):
    """A restore command must identify exactly one stored record per requested ID."""
    if any(not isinstance(key, (str, int)) for key in identifiers) or len(set(identifiers)) != len(identifiers):
        raise ValueError('回收站记录不存在或已恢复。')
    selected = dict.fromkeys(identifiers)
    for record in project['recycleBin']:
        key = record.get('id') if isinstance(record, dict) else None
        if isinstance(key, (str, int)) and key in selected:
            if selected[key] is not None:
                raise ValueError('回收站记录编号重复，无法确定要恢复的内容，记录已保留。')
            selected[key] = record
    if any(row is None or row['kind'] != kind for row in selected.values()):
        raise ValueError('回收站记录不存在或已恢复。')
    return list(selected.values())


def restore_index(episodes, record):
    """Locate a surviving original neighbour even when recovery is out of order."""
    order = record.get('originalOrder', [])
    identifier = record['payload']['id']
    positions = {ep['id']: index for index, ep in enumerate(episodes)}
    if identifier in order:
        original = order.index(identifier)
        for neighbour in order[original + 1:]:
            if neighbour in positions:
                return positions[neighbour]
        for neighbour in reversed(order[:original]):
            if neighbour in positions:
                return positions[neighbour] + 1
    return min(record['originalIndex'], len(episodes))


def operation(data):
    import jobs
    import contracts as C
    with jobs.LOCK, workspace_runtime.store.connect() as db:
        workspace_runtime.store.begin_write(db)
        row = db.execute('SELECT * FROM workspace WHERE id=1').fetchone()
        if data.get('revision') != row['revision']:
            return dict(error='工作区已更新，请重新加载后再操作。'), 409
        state = workspace_state.normalize(json.loads(row['state']))
        previous = deepcopy(state)
        p = project_access.find_project(state, data['projectId'])
        workspace_state.sync(p)
        action = data.get('action')
        result = {}
        if action == 'create':
            name = str(data.get('name', '')).strip()
            if not name or len(name) > 200:
                raise ValueError('分集名称需为1到200个字符。')
            ep = dict(id=uuid4().hex, name=name, script='', scriptRevisions=[], shots=[], source=dict(kind='manual'))
            p['episodes'].append(ep)
            workspace_state.activate(p, ep['id'])
        elif action == 'rename':
            ep = workspace_state.owner(p, data.get('episodeId'))
            name = str(data.get('name', '')).strip()
            if not name or len(name) > 200:
                raise ValueError('分集名称需为1到200个字符。')
            ep['name'] = name
            if ep['id'] == p.get('activeEpisodeId'):
                p['episode'] = name
        elif action == 'move':
            ep = workspace_state.owner(p, data.get('episodeId'))
            direction = data.get('direction')
            if direction not in (-1, 1):
                raise ValueError('请选择上移或下移。')
            index = p['episodes'].index(ep)
            target = index + direction
            if 0 <= target < len(p['episodes']):
                p['episodes'][index], p['episodes'][target] = p['episodes'][target], ep
        elif action == 'delete':
            ids = data.get('episodeIds')
            if not isinstance(ids, list) or not ids or any(not isinstance(x, str) for x in ids):
                raise ValueError('请选择要删除的分集。')
            selected = {workspace_state.owner(p, x)['id'] for x in ids}
            old = p['episodes']
            active_index = next((i for i, e in enumerate(old) if e['id'] == p.get('activeEpisodeId')), 0)
            group = uuid4().hex
            recycled = []
            for i, ep in enumerate(old):
                if ep['id'] in selected:
                    record = dict(id=uuid4().hex, kind='episode', payload=deepcopy(ep), originalIndex=i,
                                  originalOrder=[e['id'] for e in old], deletedAt=utc_timestamp(), groupId=group)
                    p['recycleBin'].append(record)
                    recycled.append(record['id'])
            p['episodes'] = [e for e in old if e['id'] not in selected]
            if p.get('activeEpisodeId') in selected:
                following = [e for e in old[active_index + 1:] if e['id'] not in selected]
                workspace_state.activate(p, (following[0] if following else p['episodes'][-1])['id'] if p['episodes'] else None)
            p['episodesInitialized'] = True
            stopped = 0
            for job_row in db.execute("SELECT data FROM jobs WHERE json_extract(data,'$.projectId')=? AND json_extract(data,'$.status') IN ('queued','paused','needs_confirm')",(p['id'],)).fetchall():
                job = json.loads(job_row['data'])
                if job.get('projectId') != p['id'] or job.get('episodeId') not in selected or not workspace_state.job_scoped(job):
                    continue
                if job['status'] in {'queued', 'paused', 'needs_confirm'} and not any(job.get(k) for k in ('remoteId', 'result', 'partial', 'submissionUnknown')):
                    job.update(status='cancelled', error='分集已移入回收站，未发送的任务已停止。', updatedAt=utc_timestamp())
                    job.setdefault('events', []).append(dict(at=utc_timestamp(), status='cancelled', reason='episode_deleted'))
                    db.execute('UPDATE jobs SET data=? WHERE id=?', (json.dumps(job, ensure_ascii=False), job['id']))
                    stopped += 1
            result.update(recycleIds=recycled, stoppedJobs=stopped)
        elif action == 'restore':
            ids = data.get('recycleIds', [data.get('recycleId')])
            if not isinstance(ids, list) or not ids:
                raise ValueError('请选择需要恢复的分集。')
            records = recycle_records(p, ids, 'episode')
            for record in sorted(records, key=lambda r: r['originalIndex']):
                ep = deepcopy(record['payload'])
                if any(e['id'] == ep['id'] for e in p['episodes']):
                    raise ValueError('相同编号的分集已存在。')
                p['episodes'].insert(restore_index(p['episodes'], record), ep)
            p['recycleBin'] = [r for r in p['recycleBin'] if r['id'] not in ids]
            if not p.get('activeEpisodeId'):
                workspace_state.activate(p, records[0]['payload']['id'])
        elif action == 'migrate-plans':
            ids = data.get('episodeIds', [])
            original_order = [e['id'] for e in p['episodes']]
            candidates = {x['episodeId']: x for x in migration_candidates(p, [json.loads(r['data']) for r in db.execute("SELECT data FROM jobs WHERE json_extract(data,'$.projectId')=? AND json_extract(data,'$.operation')='split'",(p['id'],))])}
            if not isinstance(ids, list) or not ids or any(x not in candidates for x in ids) or len(set(ids)) != len(ids):
                raise ValueError('所选历史方案无法确认来源，请重新检查。')
            # Resolve the entire selected chain before removing any episode.
            # Each source becomes a separate plan on a surviving destination,
            # so both selection orders retain descendants and their late jobs.
            destinations = {}
            for identifier in ids:
                target_id, seen = candidates[identifier]['targetEpisodeId'], {identifier}
                while target_id in ids:
                    if target_id in seen:
                        raise ValueError('历史方案的来源形成循环，请分别核对来源后再整理。')
                    seen.add(target_id)
                    target_id = candidates[target_id]['targetEpisodeId']
                destinations[identifier] = target_id
            for identifier in ids:
                old = workspace_state.owner(p, identifier)
                target = workspace_state.owner(p, destinations[identifier])
                plans = workspace_state.ensure_plans(target)
                plan = dict(id=uuid4().hex, name=old['name'], shots=deepcopy(old['shots']),
                            storyboardContext=deepcopy(old.get('storyboardContext', {})), sourceScript=old.get('script', ''),
                            createdAt=utc_timestamp(), jobId=old['generatedFrom'], legacyEpisodeId=old['id'])
                plans.append(plan)
                p['recycleBin'].append(dict(id=uuid4().hex, kind='episode', payload=deepcopy(old), originalIndex=p['episodes'].index(old),
                                           originalOrder=original_order, deletedAt=utc_timestamp(), reason='已归入 '+target['name']+' 的分镜方案；恢复会重新建立独立分集'))
                p['episodes'].remove(old)
                for row_job in db.execute("SELECT data FROM jobs WHERE json_extract(data,'$.projectId')=? AND json_extract(data,'$.episodeId')=?",(p['id'],identifier)).fetchall():
                    job=json.loads(row_job['data'])
                    if job.get('projectId')==p['id'] and job.get('episodeId')==identifier and workspace_state.job_scoped(job):
                        job.update(episodeId=target['id'],planId=plan['id'],legacyEpisodeId=identifier)
                        db.execute('UPDATE jobs SET data=? WHERE id=?',(json.dumps(job,ensure_ascii=False),job['id']))
                if p.get('activeEpisodeId')==identifier:
                    target.update(activePlanId=plan['id'],shots=deepcopy(plan['shots']),storyboardContext=deepcopy(plan['storyboardContext']))
                    workspace_state.activate(p,target['id'])
        elif action == 'delete-plan':
            ep = workspace_state.owner(p, data.get('episodeId'))
            plans = workspace_state.ensure_plans(ep)
            plan = next((x for x in plans if x['id'] == data.get('planId')), None)
            if not plan:
                raise ValueError('分镜方案不存在。')
            record = dict(id=uuid4().hex, kind='plan', payload=deepcopy(plan), episodeId=ep['id'],
                          originalIndex=plans.index(plan), deletedAt=utc_timestamp())
            p['recycleBin'].append(record)
            ep['plans'] = [x for x in plans if x['id'] != plan['id']]
            if ep['activePlanId'] == plan['id']:
                replacement = ep['plans'][-1] if ep['plans'] else dict(id=uuid4().hex, name='待建分镜', shots=[], storyboardContext={}, sourceScript=ep.get('script',''), createdAt=utc_timestamp())
                if not ep['plans']: ep['plans'].append(replacement)
                ep.update(activePlanId=replacement['id'], shots=deepcopy(replacement['shots']), storyboardContext=deepcopy(replacement.get('storyboardContext',{})))
                if ep['id'] == p.get('activeEpisodeId'): workspace_state.activate(p, ep['id'])
            stopped = 0
            deleted_shots = {s['id'] for s in plan['shots']}
            for job_row in db.execute("SELECT data FROM jobs WHERE json_extract(data,'$.projectId')=? AND json_extract(data,'$.episodeId')=? AND json_extract(data,'$.status') IN ('queued','paused','needs_confirm')",(p['id'],ep['id'])).fetchall():
                job = json.loads(job_row['data'])
                if job.get('projectId') != p['id'] or job.get('episodeId') != ep['id'] or not (job.get('targetId') or job.get('operation') in {'reference_align','asset_relations'}) or not workspace_state.job_scoped(job): continue
                belongs = job['planId'] == plan['id'] if job.get('planId') else job['targetId'] in deleted_shots
                if not belongs: continue
                if job['status'] in {'queued','paused','needs_confirm'} and not any(job.get(k) for k in ('remoteId','result','partial','submissionUnknown')):
                    job.update(status='cancelled', error='分镜方案已移入回收站，未发送的任务已停止。', updatedAt=utc_timestamp())
                    job.setdefault('events',[]).append(dict(at=utc_timestamp(),status='cancelled',reason='plan_deleted'))
                    db.execute('UPDATE jobs SET data=? WHERE id=?',(json.dumps(job,ensure_ascii=False),job['id']))
                    stopped += 1
            result.update(recycleId=record['id'], stoppedJobs=stopped)
        elif action == 'restore-plan':
            record, = recycle_records(p, [data.get('recycleId')], 'plan')
            ep = workspace_state.owner(p, record['episodeId'])
            plan = deepcopy(record['payload'])
            if any(x['id'] == plan['id'] for x in ep['plans']): raise ValueError('相同编号的分镜方案已存在。')
            ep['plans'].insert(min(record['originalIndex'],len(ep['plans'])),plan)
            ep.update(activePlanId=plan['id'],shots=deepcopy(plan['shots']),storyboardContext=deepcopy(plan.get('storyboardContext',{})))
            if ep['id'] == p.get('activeEpisodeId'): workspace_state.activate(p,ep['id'])
            p['recycleBin'].remove(record)
        elif action == 'switch-plan':
            ep = workspace_state.owner(p, data.get('episodeId'))
            plan = next((x for x in ep.get('plans', []) if x['id'] == data.get('planId')), None)
            if not plan:
                raise ValueError('分镜方案不存在。')
            workspace_state.sync_plan(ep)
            ep.update(activePlanId=plan['id'], shots=deepcopy(plan['shots']), storyboardContext=deepcopy(plan.get('storyboardContext', {})))
            if ep['id'] == p.get('activeEpisodeId'):
                workspace_state.activate(p, ep['id'])
        else:
            raise ValueError('不支持的分集操作。')
        workspace_state.normalize(state, sync=True)
        C.mark_downstream(previous, state)
        workspace_runtime.store.validate_state(state)
        db.execute('UPDATE workspace SET revision=revision+1,state=? WHERE id=1', (json.dumps(state, ensure_ascii=False),))
        return dict(revision=row['revision'] + 1, projectId=p['id'], episodeId=p.get('activeEpisodeId'), **result), 200


def source_key(data):
    name = str(data.get('filename') or '').strip()
    return data.get('sourceId') or ('file:' + name if name else 'text:' + hashlib.sha256(data['text'].strip().encode()).hexdigest())


def occupied_episode_ids(project):
    if not any(reusable_empty_episode(ep, ()) for ep in project.get('episodes', [])):
        return set()
    with workspace_runtime.store.connect() as db:
        return {row[0] for row in db.execute(
            "SELECT DISTINCT json_extract(data,'$.episodeId') FROM jobs WHERE json_extract(data,'$.projectId')=?",
            (project['id'],))}


def reusable_empty_episode(ep, occupied):
    # Normalization gives even a new blank episode its own empty default plan.
    # An authored plan, source, old script or any job still protects the episode.
    plans = ep.get('plans', [])
    default_plan = not plans or len(plans) == 1 and plans[0].get('id') == ep['id'] + '-plan' and not any(plans[0].get(k) for k in ('shots', 'sourceScript', 'storyboardContext', 'jobId'))
    return not ep.get('source') and not ep.get('script', '').strip() and not ep.get('shots') and not ep.get('scriptRevisions') and default_plan and ep['id'] not in occupied


def import_preview(data, project, occupied=()):
    parsed = episode_structure(data['text'])
    source = source_key(data)
    used = set()
    for part in parsed['episodes']:
        target = next((e for e in project.get('episodes', []) if e.get('source', {}).get('documentId') == source and e.get('source', {}).get('sectionKey') == part.get('sourceKey', part['key'])), None)
        if target is None:
            target = next((e for e in project.get('episodes', []) if e['id'] not in used and reusable_empty_episode(e, occupied)), None)
        if target:
            used.add(target['id'])
        part['targetId'] = target['id'] if target else None
        part['action'] = 'unchanged' if target and target.get('script') == part['script'] else 'update' if target else 'create'
    return dict(**parsed, sourceId=source)


def import_script(project, data, parsed, occupied):
    workspace_state.sync(project)
    text = data['text']
    source = source_key(data)
    materials = project.setdefault('sourceDocuments', [])
    material = next((x for x in materials if x['id'] == source), None)
    if not material:
        material = dict(id=source, name=data.get('filename') or '粘贴的剧本', versions=[])
        materials.append(material)
    # Before the first reimport, freeze legacy episode sources while the document
    # still has an unambiguous original. Older ambiguous histories stay unknown.
    if 'text' in material and not material.get('versions'):
        original_parts = episode_structure(material['text'])['episodes']
        legacy_episodes = project['episodes'] + [r['payload'] for r in project.get('recycleBin',[]) if r.get('kind')=='episode']
        for ep in legacy_episodes:
            origin = ep.get('source',{})
            if origin.get('documentId') != source or 'script' in origin: continue
            if origin.get('sectionKey') == 'whole': origin['script'] = material['text']
            else:
                original = next((part for part in original_parts if origin.get('sectionKey') in {part['key'],part.get('sourceKey')}),None)
                if original is not None: origin['script'] = original['script']
    if material.get('text') != text:
        if 'text' in material:
            material['versions'].append(dict(text=material['text'], createdAt=material.get('updatedAt')))
        material.update(text=text, updatedAt=utc_timestamp())
    project.update(originalText=text, originalFile=str(data.get('filename', '')))
    mode = data.get('episodeMode', 'single')
    if mode not in {'single', 'split'}:
        raise ValueError('请选择整篇作为一集或按标题分集。')
    parts = parsed['episodes'] if mode == 'split' else [dict(name='', script=text, key='whole')]
    if not parts:
        raise ValueError('没有识别到分集标题，请整篇作为一集导入。')
    choices = data.get('episodeChoices')
    if choices is not None:
        if not isinstance(choices, list) or any(not isinstance(x, dict) for x in choices):
            raise ValueError('分集选择格式不正确。')
        keys = [str(x.get('key', '')) for x in choices]
        if len(set(keys)) != len(keys) or any(k not in {p['key'] for p in parts} for k in keys):
            raise ValueError('分集选择已失效，请重新预览。')
        selected = {str(x['key']): x for x in choices}
        parts = [{**part, 'name': str(selected[part['key']].get('name', part['name'])).strip()} for part in parts if part['key'] in selected]
    if not parts:
        raise ValueError('请至少保留一个分集。')
    if mode == 'split' and any(not p['name'] for p in parts):
        raise ValueError('请填写所选分集的名称。')
    destinations, changed, skipped = [], 0, 0
    for part in parts:
        target = None
        # Whole-script imports explicitly update the chosen episode. Source
        # matching is only for split imports, which preview each mapped target.
        if mode == 'single' and project['episodes']:
            target = workspace_state.owner(project, data.get('episodeId'))
        elif mode == 'split':
            target = next((e for e in project['episodes'] if e.get('source', {}).get('documentId') == source and e.get('source', {}).get('sectionKey') == part.get('sourceKey', part['key'])), None)
        if target is None:
            target = next((e for e in project['episodes'] if e['id'] not in destinations and reusable_empty_episode(e, occupied)), None)
        if target is None:
            target = dict(id=uuid4().hex, name=part['name'] or '第 01 集', script='', scriptRevisions=[], shots=[])
            project['episodes'].append(target)
        if target.get('script') == part['script'] and target.get('source', {}).get('documentId') == source:
            skipped += 1
        else:
            if target.get('script'):
                target.setdefault('scriptRevisions', []).insert(0, dict(id=uuid4().hex, text=target['script'], label='导入前剧本', createdAt=utc_timestamp()))
            target['script'] = part['script']
            changed += 1
        if part['name']:
            if len(part['name']) > 200:
                raise ValueError('分集名称不能超过200个字符。')
            target['name'] = part['name']
        target['source'] = dict(kind='import', documentId=source, sectionKey=part.get('sourceKey', part['key']), filename=data.get('filename', ''), label=part['name'], script=part['script'])
        destinations.append(target['id'])
    workspace_state.activate(project, destinations[0])
    return dict(imported=changed, skipped=skipped, episodeId=destinations[0], episodeIds=destinations,
                message=f'已更新 {changed} 集' + (f'，跳过 {skipped} 个相同分集。' if skipped else '，正在显示导入结果。'))


def has_only_default_plan(ep):
    """A save-created mirror is not an authored collection of alternatives."""
    plans = ep.get('plans', [])
    if not plans:
        return True
    if len(plans) != 1:
        return False
    plan = plans[0]
    return (plan.get('id') == ep['id'] + '-plan'
            and ep.get('activePlanId') == plan['id']
            and plan.get('name') in {'原有分镜', '当前分镜'}
            and not set(plan) - {'id', 'name', 'shots', 'storyboardContext', 'sourceScript', 'createdAt'}
            and plan.get('shots', []) == ep.get('shots', [])
            and plan.get('storyboardContext', {}) == ep.get('storyboardContext', {})
            and plan.get('sourceScript', '') == ep.get('script', ''))


def migration_candidates(project, jobs):
    by_id = {j['id']: j for j in jobs}
    result = []
    for ep in project.get('episodes', []):
        job = by_id.get(ep.get('generatedFrom'))
        if not job or job.get('operation') != 'split' or job.get('projectId') != project['id']:
            continue
        target = next((e for e in project['episodes'] if e['id'] == job.get('episodeId') and e['id'] != ep['id']), None)
        # Opening the workbench creates one default mirror on the next save.
        # It remains migratable; authored alternatives must remain intact.
        if not target or not has_only_default_plan(ep) or ep.get('generatedFrom') == target.get('generatedFrom'):
            continue
        result.append(dict(episodeId=ep['id'],name=ep['name'],targetEpisodeId=target['id'],targetName=target['name'],shots=len(ep.get('shots', []))))
    return result
