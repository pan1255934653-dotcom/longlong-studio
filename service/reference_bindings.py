"""Local shot reference matching and durable manual inclusion/exclusion choices."""
import reference_evidence
import project_access
import workspace_state
from copy import deepcopy
from workspace_changes import copy_json_tree

import asset_catalog as A

MATCH_FIELDS = ('dialogue', 'action', 'opening', 'ending', 'framing', 'source', 'title', 'keyActions', 'sourceContext', 'scene')
CHOICES = 'referenceBindingDecisions'


def validate_choices(shot):
    choices = shot.get(CHOICES, {})
    if not isinstance(choices, dict) or any(not isinstance(k, str) or not k or v not in ('include', 'exclude') for k, v in choices.items()):
        raise ValueError('referenceBindingDecisions需要资产ID到include/exclude的对象。')


def binding_map(shot):
    bindings = shot.get('referenceBindings') or []
    return {b['assetId']: b for b in bindings if isinstance(b, dict) and isinstance(b.get('assetId'), str) and b['assetId']}


def preserve_choices(previous, state, manual=True):
    """Run inside save_state's CAS transaction, after active episode sync.

    Old clients don't know this field, so omission must not erase a tombstone.
    Only manual saves turn binding additions/removals into explicit choices.
    """
    old_projects = {p['id']: p for p in previous.get('projects', [])}
    for project in state.get('projects', []):
        old_episodes = {e['id']: e for e in old_projects.get(project['id'], {}).get('episodes', [])}
        for ep in project.get('episodes', []):
            old_shots = {s['id']: s for s in old_episodes.get(ep['id'], {}).get('shots', [])}
            for shot in ep.get('shots', []):
                original = old_shots.get(shot['id'], {})
                # A legacy client receives only a new revision after saving; its
                # echoed metadata can still say "include" after an uncheck.
                # Existing server decisions win until an actual binding edit.
                choices = {**shot.get(CHOICES, {}), **original.get(CHOICES, {})}
                if manual:
                    before, after = binding_map(original), binding_map(shot)
                    old_mapping, mapping = original.get('assetOverrides') or {}, shot.get('assetOverrides') or {}
                    if isinstance(old_mapping, dict) and isinstance(mapping, dict):
                        choices.update({identifier: 'include' for name, identifier in mapping.items()
                                        if isinstance(identifier, str) and identifier and old_mapping.get(name) != identifier})
                    choices.update({identifier: 'exclude' for identifier in before.keys() - after.keys()})
                    choices.update({identifier: 'include' for identifier, value in after.items() if identifier not in before or
                                    {k:v for k,v in before[identifier].items() if k != 'bindingId'} != {k:v for k,v in value.items() if k != 'bindingId'}})
                if choices or CHOICES in shot:
                    shot[CHOICES] = choices
        active = next((e for e in project['episodes'] if e['id'] == project.get('activeEpisodeId')), None)
        project['shots'] = copy_json_tree(active['shots']) if active else []


def asset_index(assets, episode_id=None):
    import reference_resolution as RR
    return RR.asset_index(assets,episode_id)


def match_shot(shot, index):
    import reference_resolution as RR
    return RR.match_shot(shot,index)


def bind_shots(project, shots, episode_id=None):
    """Complete visual uses; retract only proven nonvisual automatic bindings.

    Manual choices and legacy references without automatic provenance stay
    frozen. Merely failing to find a name is not evidence for removing a ref.
    """
    import asset_scope as AS
    episode_id=episode_id or project.get('activeEpisodeId')
    project={**project,'activeEpisodeId':episode_id}
    assets = {a['id']: AS.effective(a,episode_id or project.get('activeEpisodeId')) for a in project['assets'] if a.get('kind') in A.VISUAL_KINDS}
    index = asset_index(assets.values(),episode_id)
    reports = []
    for shot in shots:
        validate_choices(shot)
        bindings = shot.get('referenceBindings') or []
        if not isinstance(bindings, list) or any(not isinstance(b, dict) for b in bindings):
            raise ValueError('本镜referenceBindings需要对象数组。')
        import reference_resolution as RR
        matches, ambiguous, nonvisual = RR.analyze_shot(shot, index)
        removable=nonvisual & set(shot.get('autoReferenceIds',[]))
        removable={i for i in removable if shot.get(CHOICES,{}).get(i)!='include'}
        removed=[dict(assetId=b['assetId'],name=b.get('name',assets.get(b['assetId'],{}).get('name','')))
                 for b in bindings if b.get('assetId') in removable]
        if removed:bindings=[b for b in bindings if b.get('assetId') not in removable]
        selected = binding_map(dict(referenceBindings=bindings))
        retained_nonvisual=[dict(assetId=i,name=b.get('name',''),manual=shot.get(CHOICES,{}).get(i)=='include')
                            for i,b in selected.items() if i in nonvisual]
        added, excluded, existing = [], [], []
        for match in matches:
            identifier = match['assetId']
            if identifier in selected:
                existing.append(match)
            elif shot.get(CHOICES, {}).get(identifier) == 'exclude':
                excluded.append(match)
            else:
                asset = assets[identifier]
                bindings.append(dict(assetId=identifier, name=asset['name'], description=asset.get('description', ''), mediaId=asset.get('mediaId'),versionId=asset.get('currentVersionId'),assetLookId=asset.get('assetLookId')))
                added.append(match)
        if added or removed:
            shot['autoReferenceIds']=list(dict.fromkeys([*[i for i in shot.get('autoReferenceIds',[]) if i not in removable],*[m['assetId'] for m in added]]))
            shot['referenceBindings'] = bindings
            shot['referenceIds'] = list(dict.fromkeys(b['assetId'] for b in bindings if isinstance(b.get('assetId'), str)))
            shot['stale'] = True
            shot['staleReason'] = '本镜参考资产已更新，请重新核对或生成提示词'
        formatted=False
        if shot.get('prompt') and not shot.get('promptDoc'):
            import prompt_documents as PD
            PD.sync(shot,PD.create(shot['prompt'],project,bindings,shot.get(CHOICES)))
            formatted=True
        if shot.get('promptDoc'):
            import prompt_documents as PD
            document=PD.decorate(PD.rebind(shot['promptDoc'],bindings),project,shot.get(CHOICES))
            formatted=formatted or document!=shot['promptDoc']
            if formatted:
                PD.sync(shot,document)
                shot['stale']=True
                shot['staleReason']='本镜提示词资产标签已更新，请重新核对或生成'
        tagged={n['attrs']['ref'].get('assetId') for n in PD.inline(shot['promptDoc']) if n['type']=='assetMention'} if shot.get('promptDoc') else set()
        unmapped=[dict(assetId=m['assetId'],name=m['name']) for m in matches if m['assetId'] not in tagged and shot.get(CHOICES,{}).get(m['assetId'])!='exclude'] if shot.get('prompt') else []
        reports.append(dict(shotId=shot['id'], formatted=formatted, added=added, removed=removed,retainedNonvisual=retained_nonvisual, excluded=excluded, existing=existing, ambiguous=ambiguous,unmapped=unmapped,relations=reference_evidence.shot_states(shot),unresolved=[*reference_evidence.alignment(shot).get('unresolved',[]),*(shot.get('assetRelations') or {}).get('unresolved',[])],
                            withoutMedia=[m['assetId'] for m in added if not assets[m['assetId']].get('mediaId')]))
    return reports


def auto_bind(store, data):
    if not isinstance(data, dict): raise ValueError('自动绑定请求需要对象。')
    preview = data.get('preview', False)
    if not isinstance(preview, bool): raise ValueError('preview需要布尔值。')
    revision = data.get('revision')
    if (not preview or revision is not None) and (isinstance(revision, bool) or not isinstance(revision, int) or revision < 0):
        raise ValueError('应用自动绑定需要当前工作区revision。')
    current = store.load_state()
    def conflict():
        return dict(error='工作区已变化，请刷新后重新匹配。', code='revision_conflict', **store.load_state()), 409
    if revision is not None and revision != current['revision']: return conflict()
    state = deepcopy(current['state'])
    project = project_access.find_project(state, data.get('projectId'))
    ep = workspace_state.working_episode(project, data.get('episodeId'))
    scope = data.get('scope')
    if scope == 'current':
        if data.get('shotIds') is not None: raise ValueError('当前镜范围使用shotId。')
        ids = [data.get('shotId')]
    elif scope == 'selected':
        if data.get('shotId') is not None: raise ValueError('选中镜范围使用shotIds。')
        ids = data.get('shotIds')
    elif scope == 'episode':
        if data.get('shotId') is not None or data.get('shotIds') is not None: raise ValueError('整集范围不要附带镜头编号。')
        ids = [s['id'] for s in ep['shots']]
    else:
        raise ValueError('scope需要current、selected或episode。')
    if not isinstance(ids, list) or any(not isinstance(i, str) or not i for i in ids) or (not ids and scope != 'episode'):
        raise ValueError('请提供有效的镜头编号。')
    if len(set(ids)) != len(ids) or set(ids) - {s['id'] for s in ep['shots']}:
        raise ValueError('镜头编号重复或不属于此分集。')
    shots = [s for s in ep['shots'] if s['id'] in ids]
    import asset_identity as I
    recovered = I.recover_aliases(project,ep)
    report = bind_shots(project, shots, project.get("activeEpisodeId") if ep is project else ep["id"])
    count = sum(len(item['added']) for item in report)
    result = dict(projectId=project['id'], episodeId=project['activeEpisodeId'] if ep is project else ep['id'], scope=scope,
                  preview=preview, revision=current['revision'], addedCount=count, removedCount=sum(len(r['removed']) for r in report),formattedCount=sum(bool(r['formatted']) for r in report), shots=report)
    if preview: return result, 200
    if count or result['removedCount'] or result['formattedCount'] or recovered:
        saved = store.save_state(current['revision'], state, reference_edits=False)
        if saved is None: return conflict()
        result['revision'] = saved
    result['state'] = state
    return result, 200
