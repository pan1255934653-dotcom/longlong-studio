"""Server-side workspace and canvas invariants shared by save and execution."""
import segment_content
import workspace_state
from copy import deepcopy
from workspace_changes import copy_json_tree
import hashlib
import json
import math


def validate_canvas(canvas):
    if not isinstance(canvas, dict) or not isinstance(canvas.get('nodes'), list) or not isinstance(canvas.get('edges'), list):
        raise ValueError('画布需要nodes和edges数组。')
    nodes = {}
    for node in canvas['nodes']:
        if not isinstance(node, dict) or not isinstance(node.get('id'), str) or not node['id'] or node['id'] in nodes:
            raise ValueError('画布节点编号缺失或重复。')
        if node.get('type') not in {'text', 'image', 'video'}:
            raise ValueError('画布包含不支持的节点类型。')
        if not isinstance(node.get('text', ''), str) or not isinstance(node.get('parameters', {}), dict):
            raise ValueError('画布节点文字或参数格式不正确。')
        nodes[node['id']] = node
    adjacency = {key: [] for key in nodes}
    degree = dict.fromkeys(nodes, 0)
    pairs = set()
    for edge in canvas['edges']:
        if not isinstance(edge, dict):
            raise ValueError('画布连线格式不正确。')
        source, target = edge.get('from'), edge.get('to')
        if source not in nodes or target not in nodes:
            raise ValueError('画布连线引用了不存在的节点。')
        if source == target or (source, target) in pairs:
            raise ValueError('画布不能自连或重复连接。')
        if nodes[source]['type'] != 'text' and nodes[target]['type'] == 'text':
            raise ValueError('文本节点只接受文字输入。')
        pairs.add((source, target))
        adjacency[source].append(target)
        degree[target] += 1
    queue = [key for key, value in degree.items() if value == 0]
    count = 0
    while queue:
        source = queue.pop()
        count += 1
        for target in adjacency[source]:
            degree[target] -= 1
            if degree[target] == 0:
                queue.append(target)
    if count != len(nodes):
        raise ValueError('画布连线形成循环。')
    return canvas


def canvas_input(canvas, node_id):
    """Compile ancestors once, in input-edge order, without trusting client hints."""
    validate_canvas(canvas)
    nodes = {node['id']: node for node in canvas['nodes']}
    if node_id not in nodes:
        raise ValueError('画布节点不存在。')
    incoming = {key: [] for key in nodes}
    for edge in canvas['edges']:
        incoming[edge['to']].append(edge['from'])
    ordered, seen = [], set()
    stack = [(node_id, False)]
    while stack:
        key, expanded = stack.pop()
        if key in seen:
            continue
        if expanded:
            seen.add(key)
            ordered.append(nodes[key])
        else:
            stack.append((key, True))
            stack.extend((source, False) for source in reversed(incoming[key]))
    media = list(dict.fromkeys(n['mediaId'] for n in ordered if n.get('mediaId')))
    frozen = [{k: deepcopy(n.get(k)) for k in ('id', 'type', 'text', 'mediaId', 'providerId', 'workflowId', 'parameters')} for n in ordered]
    links = [(e['from'], e['to']) for e in canvas['edges'] if e['from'] in seen and e['to'] in seen]
    fingerprint = hashlib.sha256(json.dumps([frozen, links], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return dict(prompt='\n\n'.join(n['text'] for n in ordered if n.get('text')), mediaIds=media, fingerprint=fingerprint, nodeIds=[n['id'] for n in ordered])


def canvas_fingerprint(canvas, node_id):
    return canvas_input(canvas, node_id)['fingerprint']


INPUT_FIELDS = ('title', 'source', 'action', 'dialogue', 'opening', 'ending', 'framing', 'duration', 'prompt', 'promptDoc', 'referenceBindings', 'referenceIds', 'assetOverrides', 'referenceBindingDecisions',
                'keyActions','cutReason','sound','function','shotType','insertFor','insertAt','generationDuration','sourceId','promptParams','splitPlan','blockingPrompt','internalShots','scene','timeLayer','transition',
                'cast','propsText','staging','visualStyle','performance','emotion','storyboardText','referenceAlignment','assetRelations')
# Opening legacy projects adds this empty collection without changing their input.
INPUT_DEFAULTS = {'referenceBindings': [], 'referenceBindingDecisions': {}}


def input_value(shot, key, default=None):
    value=shot.get(key,default)
    if key=='assetRelations':
        return {field:(value or {}).get(field,[]) for field in ('states','unresolved')}
    return value


def mark_downstream(previous, state):
    """Apply continuity invalidation to API saves as well as frontend edits."""
    old_projects = {p['id']: p for p in previous.get('projects', [])}
    for project in state.get('projects', []):
        old = old_projects.get(project['id'])
        if not old:
            continue
        memory_changed = project.get('storyMemory', '') != old.get('storyMemory', '')
        if project.get('storyMemory') and project.get('storyMemory')==old.get('storyMemory'):
            old_scripts=[(e['id'],e.get('script','')) for e in old.get('episodes',[])]
            new_scripts=[(e['id'],e.get('script','')) for e in project.get('episodes',[])]
            if old_scripts!=new_scripts or project.get('assets')!=old.get('assets'):project['storyMemoryStale']=True
        old_episodes = {e['id']: e for e in old.get('episodes', [])}
        for ep in project.get('episodes', []):
            old_ep = old_episodes.get(ep['id'])
            if not old_ep:
                continue
            old_plans = {plan['id']: plan for plan in old_ep.get('plans', [])}
            script_changed = ep.get('script', '') != old_ep.get('script', '')
            current_id = ep.get('activePlanId')
            previous_current = old_plans.get(current_id, old_ep)
            pairs = [(previous_current, ep)]
            pairs += [(old_plans[plan['id']], plan) for plan in ep.get('plans', [])
                      if plan['id'] != current_id and plan['id'] in old_plans]
            for previous_plan, current_plan in pairs:
                before = previous_plan.get('shots', [])
                old_by_id = {s['id']: s for s in before}
                positions = {s['id']: index for index, s in enumerate(before)}
                prefix_matches, changed = True, current_plan.get('storyboardContext',{})!=previous_plan.get('storyboardContext',{})
                for index, shot in enumerate(current_plan.get('shots', [])):
                    original = old_by_id.get(shot['id'])
                    if original and (changed or not prefix_matches or positions[shot['id']] != index) and not project.get('workbenchAutomation'):
                        shot['stale'] = True
                        shot['staleReason'] = '前序镜头的输入或顺序已修改'
                    if original and script_changed and not project.get('workbenchAutomation'):
                        shot['stale'] = True
                        shot['staleReason'] = '本集剧本已更新，请核对镜头内容'
                    elif original and memory_changed:
                        shot['stale'] = True
                        shot['staleReason'] = '故事记忆已更新，请核对镜头内容'
                    if project.get('workbenchAutomation') and original and not script_changed and (not prefix_matches or positions[shot['id']] != index or changed):
                        shot['stale']=True;shot['staleReason']='前序镜头的内容或顺序已修改'
                    fields = ('action','dialogue','opening','ending','framing','duration','internalShots') if project.get('workbenchAutomation') else INPUT_FIELDS
                    if not original or any(input_value(original,key,INPUT_DEFAULTS.get(key)) !=
                                           input_value(shot,key,INPUT_DEFAULTS.get(key)) for key in fields):
                        changed = True
                    prefix_matches = prefix_matches and index < len(before) and before[index]['id'] == shot['id']
        active = next((e for e in project['episodes'] if e['id'] == project.get('activeEpisodeId')), None)
        project['shots'] = copy_json_tree(active['shots']) if active else []
        for ep in project['episodes']: workspace_state.sync_plan(ep)


def validate_workspace(state):
    if not isinstance(state, dict) or state.get('schemaVersion') != 1 or not isinstance(state.get('projects'), list):
        raise ValueError('工作区数据格式不正确。')
    if not isinstance(state.get('templates',{}),dict) or any(not isinstance(v,str) for v in state.get('templates',{}).values()):
        raise ValueError('工作区templates需要文字模板对象。')
    import prompt_templates
    prompt_templates.validate_selection(state)
    def unique(items, label):
        if not isinstance(items, list):
            raise ValueError(label + '需要数组。')
        ids = set()
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id'] or item['id'] in ids:
                raise ValueError(label + '编号缺失或重复。')
            ids.add(item['id'])
    def shots(items):
        unique(items, '镜头')
        for shot in items:
            segment_content.validate(shot)
            if shot.get('promptDoc') is not None:
                import prompt_documents
                prompt_documents.validate(shot['promptDoc'])
            from reference_bindings import validate_choices
            validate_choices(shot)
            duration = shot.get('duration', 0)
            if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 < duration <= 3600:
                raise ValueError('镜头计划时长应在0到3600秒之间。')
            if shot.get('shotType','main') not in {'main','insert'}:raise ValueError('shotType需要main或insert。')
            value=shot.get('generationDuration')
            if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not duration<=value<=3600):raise ValueError('generationDuration需要不短于计划时长的有效秒数。')
            for key in ('insertAt','trimIn','trimOut','audioOffset'):
                value=shot.get(key)
                if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or (key!='audioOffset' and value<0)):
                    raise ValueError(key+'需要有效秒数。')
            if 'keyActions' in shot:
                if not isinstance(shot['keyActions'],list) or any(not isinstance(x,str) for x in shot['keyActions']):raise ValueError('keyActions需要文字数组。')
                shot['actionCount']=len(shot['keyActions'])
            candidates = shot.get('candidates', [])
            unique(candidates, '候选')
            if any(not isinstance(c.get('mediaId'), str) or not c['mediaId'] for c in candidates):
                raise ValueError('候选缺少实际素材编号。')
            if shot.get('selectedId') and shot['selectedId'] not in {c['id'] for c in candidates}:
                raise ValueError('选用候选不存在。')
            if 'repairs' in shot:
                import review_records
                review_records.validate(shot['repairs'])
    unique(state['projects'], '项目')
    for project in state['projects']:
        if 'access' in project:
            access = project['access']
            if (not isinstance(access, dict) or not isinstance(access.get('ownerId'), str) or not access['ownerId']
                    or not isinstance(access.get('ownerName'), str) or access.get('visibility') not in ('private', 'shared')):
                raise ValueError('项目的账号归属或共享设置无效。')
        prompt_templates.validate_selection(project, state)
        import voice_identity
        voice_identity.validate(project)
        import budget
        budget.validate_project(project)
        if not isinstance(project.get('storyMemory',''),str):raise ValueError('storyMemory需要文字。')
        if not isinstance(project.get('templates',{}),dict) or any(not isinstance(v,str) for v in project.get('templates',{}).values()):raise ValueError('项目templates需要文字模板对象。')
        shots(project.get('shots'))
        unique(project.get('assets'), '资产')
        for asset in project['assets']:
            import asset_scope as AS
            AS.validate(asset)
            if not isinstance(asset.get('name'), str) or not isinstance(asset.get('aliases', []), list) or any(not isinstance(a, str) for a in asset.get('aliases', [])):
                raise ValueError('资产名称或别名格式不正确。')
        if 'episodes' in project:
            unique(project['episodes'], '分集')
            for ep in project['episodes']:
                for key in ('assetIds','excludedAssetIds'):
                    if key in ep and (not isinstance(ep[key],list) or any(not isinstance(x,str) for x in ep[key])):raise ValueError('分集资产编号需要数组。')
                if not isinstance(ep.get('script', ''), str):
                    raise ValueError('分集剧本需要文字。')
                if not isinstance(ep.get('storyboardContext',{}),dict):raise ValueError('storyboardContext需要对象。')
                shots(ep.get('shots', []))
                if 'plans' in ep:
                    unique(ep['plans'], '分镜方案')
                    if ep.get('activePlanId') not in {x['id'] for x in ep['plans']}:
                        raise ValueError('当前分镜方案不存在。')
                    for plan in ep['plans']:
                        shots(plan.get('shots', []))
        if 'canvas' in project:
            validate_canvas(project['canvas'])
