"""Record an employee's review lineage against the original shot, under its writer lock."""
from timestamps import utc_timestamp
import project_access
import workspace_state
from copy import deepcopy
import json
from uuid import UUID

from media_attachment import candidate_target
from review_records import issue_identity, review_signature, candidate_identity
from workspace_changes import copy_json_tree


def snapshot(db, candidate):
    media = db.execute('SELECT name,mime,sha256 FROM media WHERE id=?', (candidate['mediaId'],)).fetchone()
    if not media:
        raise ValueError('候选的素材记录已移除，请重新核对。')
    result = {key: deepcopy(candidate[key]) for key in
              ('id', 'mediaId', 'jobId', 'createdAt', 'actualEnding') if key in candidate}
    original = candidate.get('inputSnapshot') or {}
    shot = original.get('shot') or original
    result['input'] = {key: deepcopy(shot[key]) for key in
                       ('title', 'action', 'dialogue', 'opening', 'ending', 'framing', 'duration', 'prompt') if key in shot}
    result['input']['references'] = deepcopy(original.get('references', []))
    request = candidate.get('requestSnapshot') or {}
    result['input']['prompt'] = request.get('prompt') or shot.get('prompt') or ''
    result['input']['provenance'] = original.get('provenance') or ('生成任务的输入摘要' if candidate.get('jobId') else '未记录实际生成请求')
    result['media'] = dict(media)
    return result


def creates_cycle(records, parent, child):
    pending, seen = [child], set()
    while pending:
        current = pending.pop()
        if current == parent:
            return True
        if current not in seen:
            seen.add(current)
            pending.extend(r['candidate']['id'] for r in records if r.get('kind') != 'audio' and r['parentCandidate']['id'] == current)
    return False


def record(store, data):
    if not isinstance(data, dict):
        raise ValueError('返修记录应为对象。')
    identifier = data.get('repairId')
    if not isinstance(identifier, str) or str(UUID(identifier)) != identifier:
        raise ValueError('返修记录编号无效。')
    changes = data.get('changes')
    if not isinstance(changes, str) or not changes.strip() or len(changes) > 10000:
        raise ValueError('请填写实际修改内容，最多 10000 字。')
    if not all(isinstance(data.get(k), dict) for k in ('parentCandidate', 'candidate', 'issue')):
        raise ValueError('缺少原候选、问题或返修候选。')
    signature = review_signature(data)
    with store.connect() as db:
        store.begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        previous = json.loads(row['state'])
        state = workspace_state.normalize(copy_json_tree(previous))
        project = project_access.find_project(state, data.get('projectId'))
        episode = workspace_state.owner(project, data.get('episodeId'))
        if not data.get('episodeId') or episode['id'] != data['episodeId']:
            raise ValueError('原分集已移除，请先恢复分集。')
        shot = candidate_target(project, episode, data)
        records = shot.setdefault('repairs', [])
        receipt = {k: data[k] for k in ('projectId', 'episodeId', 'planId', 'shotId')}
        receipt.update(repairId=identifier)
        # A received acknowledgement remains valid after the user edits/removes
        # the original note. Replays still require a currently authorised writer.
        existing = next((r for r in records if r['id'] == identifier), None)
        if existing:
            if existing.get('requestSignature') != signature:
                raise ValueError('同一返修编号对应了不同内容，请核对已保存记录。')
            return dict(receipt, revision=row['revision'], repair=existing)
        parent = next((c for c in shot['candidates'] if candidate_identity(c) == data['parentCandidate']), None)
        child = next((c for c in shot['candidates'] if candidate_identity(c) == data['candidate']), None)
        if not parent or not child:
            raise ValueError('原候选或返修候选已变化，请重新打开问题记录。')
        # JSON comparison also distinguishes old numeric IDs from string IDs.
        matches = [i for i in shot['issues'] if review_signature(issue_identity(i)) == review_signature(data['issue'])]
        if len(matches) != 1 or matches[0].get('candidateId') != parent['id']:
            raise ValueError('原问题已修改、移除或有无法区分的重复记录，请重新核对。')
        if creates_cycle(records, parent['id'], child['id']):
            raise ValueError('原候选和返修候选不能相同，也不能形成循环返修关系。')
        if any(r.get('kind') != 'audio' and r['parentCandidate']['id'] == parent['id'] and r['candidate']['id'] == child['id']
               and review_signature(r['issue']) == review_signature(data['issue']) for r in records):
            raise ValueError('这个问题与候选已经关联，请查看已有返修记录。')
        result = dict(id=identifier, parentCandidate=snapshot(db, parent), candidate=snapshot(db, child),
                      issue=deepcopy(data['issue']), changes=changes.strip(),
                      createdAt=utc_timestamp(), requestSignature=signature)
        records.append(result)
        revision = store.save_locked(db, row['revision'], previous, state, reference_edits=False)
        if revision is None:
            raise ValueError('工作区已更新，请重试保存。')
        return dict(receipt, revision=revision, repair=result)


def select(store, data):
    if not isinstance(data, dict) or any(not isinstance(data.get(k), str) or not data[k] for k in ('projectId','episodeId','planId','shotId','repairId','candidateId')):
        raise ValueError('选用范围无效，请重新打开返修记录。')
    with store.connect() as db:
        store.begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        previous = json.loads(row['state'])
        state = workspace_state.normalize(copy_json_tree(previous))
        project = project_access.find_project(state, data.get('projectId'))
        episode = workspace_state.owner(project, data.get('episodeId'))
        if not data.get('episodeId') or episode['id'] != data['episodeId']:
            raise ValueError('原分集已移除，请先恢复分集。')
        shot = candidate_target(project, episode, data)
        repair = next((r for r in shot.get('repairs', []) if r['id'] == data.get('repairId')), None)
        candidate = next((c for c in shot['candidates'] if c['id'] == data.get('candidateId')), None)
        if not repair or repair.get('kind') == 'audio' or not candidate or not any(candidate_identity(candidate) == candidate_identity(repair[key]) for key in ('candidate','parentCandidate')):
            raise ValueError('返修记录或候选已变化，请重新打开对比。')
        # Retrying an acknowledged selection is harmless. A different selection
        # by another employee must be reviewed instead of silently overwritten.
        if shot.get('selectedId') not in (data.get('selectedId'), candidate['id']):
            raise ValueError('其他窗口已更改本镜选用，请刷新后重新比较。')
        revision = row['revision']
        if shot.get('selectedId') != candidate['id']:
            shot['selectedId'] = candidate['id']
            revision = store.save_locked(db, revision, previous, state, reference_edits=False)
            if revision is None:
                raise ValueError('工作区已更新，请重新核对选用。')
        return dict(revision=revision, **{k:data[k] for k in ('projectId','episodeId','planId','shotId','repairId','candidateId')})
