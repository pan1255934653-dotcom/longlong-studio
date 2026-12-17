"""Shared asset identities, episode membership and independent visual looks."""
import model_result
import project_access
import job_errors
import workspace_state
from copy import deepcopy
from uuid import uuid4
from workspace_transactions import begin_write
import job_status
import re

VISUAL_FIELDS = ('description', 'appearance', 'outfit', 'layout', 'scale', 'imagePrompt',
                 'imagePromptOrigin', 'imagePromptJobId', 'imagePromptStale',
                 'imagePromptVersions', 'mediaId', 'currentVersionId', 'versions')


def identity_media(asset):
    if asset.get('identityMediaId') or asset.get('mediaId'):
        return asset.get('identityMediaId') or asset['mediaId']
    if asset.get('kind') == 'character':
        records = [*asset.get('lookHistory', []), *asset.get('episodeLooks', {}).values()]
        return next((r['mediaId'] for r in records if r.get('mediaId')), None)


def effective(asset, eid):
    look = asset.get('episodeLooks', {}).get(eid)
    identity = identity_media(asset)
    if not look:
        return {**asset, 'identityMediaId': identity} if identity and not asset.get('mediaId') and not asset.get('identityMediaId') else asset
    result = {**asset, **{k: deepcopy(v) for k, v in look.items() if k in VISUAL_FIELDS}}
    result['assetLookId'] = look['id']
    result['assetLookName'] = look.get('name', '本集版本')
    result['identityMediaId'] = identity
    return result


def project_view(project, eid):
    return {**project, 'assets': [effective(a, eid) for a in project.get('assets', [])]}


def members(project, episode):
    """Old projects infer membership from this episode, never the entire novel."""
    eid = workspace_state.episode_id(project, episode)
    owner = next((e for e in project.get('episodes', []) if e['id'] == eid), episode)
    if len(project.get('episodes', [])) == 1 and not episode.get('script') and not episode.get('shots') and 'assetIds' not in owner:
        return {a['id'] for a in project.get('assets', [])}
    selected = set(owner.get('assetIds', []))
    parts = [episode.get('script', '')]
    for shot in episode.get('shots', []):
        for key in ('title', 'source', 'action', 'dialogue', 'opening', 'ending', 'framing', 'scene', 'characters', 'props', 'keyActions'):
            value = shot.get(key, '')
            if isinstance(value, list): value = ' '.join(x for x in value if isinstance(x, str))
            if isinstance(value, str): parts.append(value)
        selected.update(x for x in shot.get('referenceIds') or [] if isinstance(x, str))
        selected.update(b.get('assetId') for b in shot.get('referenceBindings', []) if isinstance(b, dict) and isinstance(b.get('assetId'), str))
    text = '\n'.join(parts).casefold()
    owners = {}
    for asset in project.get('assets', []):
        for name in (asset.get('name', ''), *asset.get('aliases', [])):
            if name: owners.setdefault(name.casefold(), set()).add(asset['id'])
    for asset in project.get('assets', []):
        if eid in asset.get('episodeLooks', {}): selected.add(asset['id'])
        for name in (asset.get('name', ''), *asset.get('aliases', [])):
            if not name or len(owners[name.casefold()]) != 1: continue
            pattern = re.escape(name.casefold())
            if name.isascii(): pattern = r'(?<!\w)' + pattern + r'(?!\w)'
            if re.search(pattern, text): selected.add(asset['id']); break
    import voice_identity as VI
    for asset in project.get('assets', []):
        if asset['id'] in selected: selected.add(VI.owner(project, asset)['id'])
    for shot in episode.get('shots', []):
        try: spoken = VI.turns({**project,'activeEpisodeId':eid}, shot.get('dialogue', ''), shot.get('assetOverrides'))
        except ValueError: spoken = []  # Browsing a scope must not resolve an ambiguous speaker.
        for turn in spoken:
            if turn['speakerId']: selected.add(turn['speakerId'])
    return selected - set(owner.get('excludedAssetIds', []))


def binding(project, eid, value):
    if value.get('role') in {'reference_audio', 'reference_video', 'first_frame', 'last_frame'} or value.get('type') in {'audio', 'video'}: return value
    asset = next((a for a in project.get('assets', []) if a['id'] == value.get('assetId')), None)
    if asset and value.get('mediaId') and value['mediaId'] in [asset.get(k) for k in ('audioId','voiceMediaId','audioMediaId')]: return value
    look = (asset or {}).get('episodeLooks', {}).get(eid)
    if not look or value.get('versionPinned'): return value
    view = effective(asset, eid)
    return {**value, 'mediaId': view.get('mediaId'), 'versionId': view.get('currentVersionId'),
            'assetLookId': look['id'], 'description': view.get('description', '')}


def shot_view(project, eid, shot):
    if not shot: return shot
    result = deepcopy(shot)
    if 'referenceBindings' in result:
        result['referenceBindings'] = [binding(project, eid, b) for b in result['referenceBindings']]
    def walk(value):
        if isinstance(value, dict):
            if isinstance(value.get('assetId'), str):
                value.update(binding(project, eid, value))
            if isinstance(value.get('attrs', {}).get('ref'), dict):
                value['attrs']['ref'] = binding(project, eid, value['attrs']['ref'])
            for child in value.values(): walk(child)
        elif isinstance(value, list):
            for child in value: walk(child)
    walk(result.get('promptDoc'))
    return result


def add_members(project, eid, identifiers):
    owner = next((e for e in project.get('episodes', []) if e['id'] == eid), None)
    if owner is not None:
        owner['assetIds'] = list(dict.fromkeys([*owner.get('assetIds', []), *identifiers]))
        owner['excludedAssetIds'] = [x for x in owner.get('excludedAssetIds', []) if x not in identifiers]


def new_look(asset, name, values):
    look = {k: deepcopy(asset[k]) for k in ('description', 'appearance', 'outfit', 'layout', 'scale') if k in asset}
    look.update({k: deepcopy(v) for k, v in values.items() if k in VISUAL_FIELDS})
    look.update(id=uuid4().hex, name=name, mediaId=None, currentVersionId=None, versions=[])
    look.setdefault('imagePrompt', '')
    look['imagePromptOrigin'] = 'extracted' if look.get('imagePrompt') else 'basic'
    return look


def adopt_extraction(project, eid, records, report, previous, job_id=None):
    """Retain the shared identity; different explicit visual details get a local look."""
    import asset_catalog as A
    project['assetScopeVersion'] = 1
    old = {a['id']: a for a in previous}
    affected = report['createdIds'] + report['mergedIds']
    add_members(project, eid, affected)
    report['lookAssetIds'] = []
    for asset in project['assets']:
        # A character created in this batch can also receive its voice in the
        # same batch. Only pre-existing assets have a previous look to compare.
        if asset['id'] not in report['mergedIds'] or asset['id'] not in old or asset['kind'] == 'voice': continue
        candidates = [r for r in records if r.get('kind') == asset['kind'] and A.names(r) & A.names(asset)]
        if len(candidates) != 1: continue
        candidate = candidates[0]; original = old[asset['id']]; current = effective(original, eid)
        field = {'character': 'outfit', 'scene': 'layout', 'prop': 'scale'}.get(asset['kind'])
        value = candidate.get(field, '').strip(); before = current.get(field, '').strip()
        # Missing specifications are not evidence of a change. A rephrased
        # explicit specification remains editable as a separate local version.
        unspecified = {'待设计', '未说明', '未明确', '未提及', '未知', '无', '同上'}
        if value and before and value not in unspecified and A.name_key(value) != A.name_key(before):
            values = {k: candidate[k] for k in VISUAL_FIELDS if k in candidate and candidate[k] not in ('', None)}
            look = new_look(current, value[:60], values)
            look['imagePrompt'] = A.image_prompt(project, {**asset, **look, 'name': asset['name']})
            if asset['kind'] == 'character':
                look['imagePrompt'] += '\n本集造型设定板要求（优先于上文构图）：沿用参考人物面部身份，按本集服装绘制正面、侧面、背面全身三视图。'
            look['imagePromptJobId'] = job_id
            looks = asset.setdefault('episodeLooks', {})
            if eid in looks: asset.setdefault('lookHistory', []).append(dict(episodeId=eid, **deepcopy(looks[eid])))
            looks[eid] = look; report['lookAssetIds'].append(asset['id'])


def migrate(store):
    """Recover episode membership/looks from already adopted extraction results once."""
    import json
    with store.connect() as db:
        begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        state = json.loads(row['state']); changed = False
        pending = {p['id']: p for p in state.get('projects', []) if not p.get('assetScopeVersion')}
        if not pending:
            return
        histories = {}
        for row_job in db.execute("SELECT data FROM jobs WHERE json_extract(data,'$.operation')='assets' AND json_extract(data,'$.assetAdoption') IS NOT NULL"):
            job = json.loads(row_job[0])
            if job.get('projectId') in pending and job.get('applied') and job.get('assetAdoption'):
                histories.setdefault(job['projectId'], []).append(job)
        for project_id, history in histories.items():
            project = pending[project_id]
            applied = sorted(history, key=lambda j: (j.get('createdAt', ''), j['id']))
            for job in applied:
                if not any(e['id'] == job.get('episodeId') for e in project.get('episodes', [])): continue
                try:
                    result = model_result.parse_json((job.get('result') or {}).get('text', ''))
                    records = result.get('assets', []) if isinstance(result, dict) else result
                    if not isinstance(records, list): continue
                except (ValueError, TypeError): continue
                report = job['assetAdoption']
                ids = set(report.get('createdIds', []) + report.get('mergedIds', []))
                # Only records the user already adopted; rejected candidates stay rejected.
                import asset_catalog as A
                existing = [a for a in project['assets'] if a['id'] in ids]
                accepted = []
                for raw in records:
                    try: record = A.normalize_record(raw, None)
                    except ValueError: continue
                    if record and any(record['kind'] == a['kind'] and A.names(record) & A.names(a) for a in existing):
                        accepted.append(record)
                adopt_extraction(project, job['episodeId'], accepted,
                                 dict(createdIds=report.get('createdIds', []), mergedIds=report.get('mergedIds', [])), deepcopy(project['assets']), job['id'])
            if applied:
                project['assetScopeVersion'] = 1; changed = True
        if changed:
            db.execute('UPDATE workspace SET state=?,revision=? WHERE id=1', (json.dumps(state,ensure_ascii=False),row['revision']+1))


def job_record(project, asset, job):
    look_id = job.get('assetLookId')
    if not look_id: return asset
    eid = job.get('episodeId')
    if not any(e['id'] == eid for e in project.get('episodes', [])):
        raise ValueError('原分集已删除，请恢复分集后采用；生成结果仍保留。')
    look = asset.get('episodeLooks', {}).get(eid)
    if not look or look.get('id') != look_id:
        raise ValueError('本集造型已变化，生成结果仍保留，请重新核对后使用。')
    return look


def retryable_unknown(job):
    return bool(job_errors.unconfirmed_submission(job)
                and job.get('status') not in job_status.ACTIVE
                and not job.get('remoteId') and not any((job.get('result') or {}).get(k) for k in ('media', 'urls')))


def pending(job, retry_ids=()):
    if job.get('applied') or job.get('discarded') or job.get('supersededBy'): return False
    if retryable_unknown(job) and job.get('id') in retry_ids: return False
    return job.get('status') not in {'failed', 'remote_failed', 'cancelled'} or job_errors.unconfirmed_submission(job)


def validate(asset):
    looks = asset.get('episodeLooks', {})
    if not isinstance(looks, dict): raise ValueError('分集资产版本需要对象。')
    for eid, look in looks.items():
        if not isinstance(eid, str) or not isinstance(look, dict) or not isinstance(look.get('id'), str):
            raise ValueError('分集资产版本缺少编号。')
        if asset.get('kind') == 'voice': raise ValueError('声音仍由角色共用，不使用分集图片版本。')
        for key in ('name', 'description', 'appearance', 'outfit', 'layout', 'scale', 'imagePrompt'):
            if key in look and not isinstance(look[key], str): raise ValueError('分集资产资料需要文字。')
        if not isinstance(look.get('versions', []), list): raise ValueError('分集资产图片版本需要数组。')


def reuse_look(store, data):
    """Choose and archive a version against the live episode, under one writer lock."""
    import json
    from uuid import UUID
    from json_fingerprint import request_signature
    from workspace_changes import copy_json_tree

    if not isinstance(data,dict) or not isinstance(data.get('id'),str) or not isinstance(data.get('source'),dict):
        raise ValueError('版本复用请求无效。')
    identifier = str(UUID(data['id']))
    source = data['source']
    kind = source.get('kind')
    signature = request_signature(source)
    if kind not in ('shared', 'episode', 'history') or not isinstance(source.get('visual'), dict):
        raise ValueError('请选择已有版本。')
    with store.connect() as db:
        begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        original = json.loads(row['state'])
        state = workspace_state.normalize(copy_json_tree(original))
        project = project_access.find_project(state, data['projectId'])
        eid = data['episodeId']
        owner = workspace_state.owner(project, eid)
        asset = next((a for a in project.get('assets', []) if a['id'] == data['assetId']), None)
        if not eid or not asset or asset.get('kind') == 'voice':
            raise ValueError('原资产或分集已移除，请关闭窗口重新选择。')
        current = asset.get('episodeLooks', {}).get(eid)
        history = asset.get('lookHistory', [])
        receipt = dict(id=identifier, projectId=project['id'], episodeId=eid, assetId=asset['id'])
        visual = source['visual']
        if current and current.get('id') == identifier:
            if current.get('reuseRequest') != signature or {k:v for k,v in current.items() if k in VISUAL_FIELDS} != visual:
                raise ValueError('本次复用的版本已被修改，请核对当前版本。')
            return dict(receipt, revision=row['revision'])
        if any(v.get('id') == identifier for v in history):
            raise ValueError('本次复用已保存，之后本集又切换了版本，请核对当前版本。')
        if kind == 'shared':
            records = [asset]
            label = '共用版本'
        else:
            origin = source.get('episodeId')
            episode = next((e for e in project['episodes'] if e['id'] == origin), None)
            if kind == 'episode' and (not episode or origin == eid):
                raise ValueError('来源版本所属分集已移除，请重新选择。')
            records = [v for v in history if v.get('episodeId') == origin]
            if kind == 'episode':
                records += [asset.get('episodeLooks', {}).get(origin) or {}]
            label = (episode['name'] if episode else '历史分集') + ' · ' + (source.get('versionName') or '本集版本')
            if kind == 'history':
                label += '（历史）'
        for record in records:
            effective = {**asset, **record}
            selected = {key:effective[key] for key in VISUAL_FIELDS if key in effective}
            if (record.get('id') == source.get('lookId') and
                    (kind == 'shared' or record.get('name') == source.get('versionName')) and selected == visual):
                break
        else:
            raise ValueError('来源版本已变更或移除。请重新打开，选择要复用的版本。')
        if current:
            asset.setdefault('lookHistory', []).append({**deepcopy(current), 'episodeId':eid})
        asset.setdefault('episodeLooks', {})[eid] = dict(deepcopy(selected), id=identifier, name=label, reuseRequest=signature)
        if asset['id'] not in owner.setdefault('assetIds', []):
            owner['assetIds'].append(asset['id'])
        owner['excludedAssetIds'] = [x for x in owner.get('excludedAssetIds', []) if x != asset['id']]
        revision = store.save_locked(db, row['revision'], original, state, reference_edits=False)
        if revision is None:
            raise ValueError('工作区已更新，请重试复用。')
        return dict(receipt, revision=revision)
