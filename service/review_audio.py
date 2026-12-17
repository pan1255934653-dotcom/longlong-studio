"""Audio-only review history: one frozen composition, two explicitly confirmed sounds."""
import workspace_media
from timestamps import utc_timestamp
import project_access
import workspace_state
from copy import deepcopy
import hashlib
import json
import math
import re
from uuid import UUID

import exporter
import media_types
from review_records import PICTURE_FIELDS
from timeline_composition import apply_sound, sound
import review_records
import review_repairs as R
from media_attachment import candidate_target
from preview_cache import PreviewCache
from workspace_changes import copy_json_tree


# Keep both sides independently, so seeking between players does not evict the other.
CACHES = {side: PreviewCache(limit=128 * 1024**2) for side in ('before', 'after')}
SCOPE = ('projectId', 'episodeId', 'planId', 'shotId')
SOUND_FIELDS = ('audioMediaId', 'audioOffset', 'muteOriginal')


def selection_signature(shot):
    # Retain raw fields too: a peer's change to a pending/unbound edit is still an edit.
    edit = shot.get('edit') or {}
    return review_records.review_signature(dict(selectedId=shot.get('selectedId'),
                                   fields={k:shot[k] for k in SOUND_FIELDS if k in shot},
                                   edit={k:edit[k] for k in ('audioSource','audioMediaId','audioOffset') if k in edit}))


def locate(state, data):
    if any(not isinstance(data.get(k), str) or not data[k] for k in SCOPE):
        raise ValueError('缺少原项目、分集、方案或镜头。')
    project = project_access.find_project(state, data['projectId'])
    ep = workspace_state.owner(project, data['episodeId'])
    if ep['id'] != data['episodeId']:
        raise ValueError('原分集已移除。')
    shot = candidate_target(project, ep, data)
    current = ep.get('activePlanId') or ep['id'] + '-plan'
    holder = (project if project.get('activeEpisodeId') == ep['id'] else ep) if current == data['planId'] else next(
        p for p in ep['plans'] if p['id'] == data['planId'])
    return project, holder, shot


def media_snapshot(db, identifier, audio=False):
    row = db.execute('SELECT name,mime,sha256 FROM media WHERE id=?', (identifier,)).fetchone()
    record = media_types.registered_media(row) if row else None
    if not record or (audio and not record['mime'].startswith('audio/')):
        raise ValueError('音轨或画面素材已不可用，请重新核对。')
    return record


def confirmed_sound(db, shot, value):
    if not isinstance(value, dict) or value.get('source') not in ('original','muted','independent'):
        raise ValueError('请明确选择声音来源。')
    offset = value.get('offset', 0)
    if isinstance(offset, bool) or not isinstance(offset, (int,float)) or not math.isfinite(offset):
        raise ValueError('声音偏移需要有限秒数。')
    source = value['source']
    if source != 'independent' and (value.get('mediaId') or offset != 0):
        raise ValueError('只有独立音轨可以设置素材和偏移。')
    result = dict(source=source, mediaId=value.get('mediaId') if source == 'independent' else None,
                  offset=offset, provenance='人工确认')
    if source == 'independent':
        if not isinstance(result['mediaId'], str) or not result['mediaId']:
            raise ValueError('请选择实际音轨。')
        result['media'] = media_snapshot(db, result['mediaId'], audio=True)
        version = next((v for v in shot.get('audioVersions', []) if v.get('mediaId') == result['mediaId']), None)
        if version:
            result.update({k:deepcopy(version[k]) for k in ('jobId','createdAt','voiceSelection') if k in version})
            result['versionId'] = version.get('id')
            job_row = db.execute('SELECT data FROM jobs WHERE id=?',(version.get('jobId'),)).fetchone()
            job = json.loads(job_row['data']) if job_row else {}
            if job.get('kind') == 'audio' and any(m.get('id') == result['mediaId'] for m in (job.get('result') or {}).get('media',[]) if isinstance(m,dict)):
                request = job.get('request') or {}
                original = (job.get('snapshot') or {}).get('shot') or {}
                result['input'] = dict(dialogue=original.get('dialogue',''),prompt=request.get('prompt',''),
                                       voiceSelection=deepcopy(request.get('voiceSelection')),provenance='配音任务的冻结输入摘要')
    return result


def composition(db, project, holder, shot, parent):
    main_id = shot.get('insertFor') if shot.get('shotType') == 'insert' else shot['id']
    main = next((s for s in holder['shots'] if s['id'] == main_id and s.get('shotType') != 'insert'), None)
    if not main:
        raise ValueError('插镜缺少所属主镜，请先在剪辑交接中核对。')
    group = [s for s in holder['shots'] if s is main or s is shot or
             (s.get('shotType') == 'insert' and s.get('insertFor') == main_id and s.get('selectedId'))]
    rows = []
    for s in group:
        c = parent if s is shot else next((c for c in s['candidates'] if c['id'] == s.get('selectedId')), None)
        if not c:
            raise ValueError('请先为所属主镜选用候选，再比较配音。')
        row = {k:deepcopy(s[k]) for k in PICTURE_FIELDS if k in s}
        row.update(selectedId=c['id'], candidates=[dict(review_records.candidate_identity(c), media=media_snapshot(db, c['mediaId']))])
        # The target sound is chosen explicitly; other clips retain their real mix.
        value = dict(source='muted',mediaId=None,offset=0) if s is shot else sound(s)
        if s is not shot and not s.get('audioMediaId') and (s.get('edit') or {}).get('audioSource') == 'independent':
            raise ValueError('组合中有未绑定的独立音轨，请先在剪辑交接中核对。')
        apply_sound(row, value)
        if value['mediaId']:
            row['audioMedia'] = media_snapshot(db, value['mediaId'], audio=True)
        rows.append(row)
    return dict(ratio=project.get('ratio'), targetShotId=shot['id'], shots=rows)


def find_parent(shot, identity):
    parent = next((c for c in shot['candidates'] if review_records.candidate_identity(c) == identity), None)
    if not parent:
        raise ValueError('原画面候选已变化，请重新打开问题记录。')
    return parent


def find_repair(shot, data):
    repair = next((r for r in shot.get('repairs', []) if r['id'] == data.get('repairId') and r.get('kind') == 'audio'), None)
    if not repair:
        raise ValueError('这条配音返修记录已移除。')
    if data.get('repairSignature') and data['repairSignature'] != review_records.review_signature(repair):
        raise ValueError('返修记录已更新，请重新打开对比。')
    return repair


def context(store, data):
    with store.connect() as db:
        state = store.load_state(db)['state']
        project, holder, shot = locate(state, data)
        if data.get('repairId'):
            repair = find_repair(shot, data)
            message = ''
            try:
                parent = find_parent(shot, review_records.candidate_identity(repair['parentCandidate']))
                frame = composition(db, project, holder, shot, parent)
                if repair.get('copiedHistory') or review_records.review_signature(frame) != review_records.review_signature(repair['composition']):
                    raise ValueError('画面、裁切或同组插镜已改变；旧对比仅供查看，请按当前剪辑重新记录。')
                if shot.get('selectedId') != parent['id']:
                    raise ValueError('请先选用记录中的画面候选，再比较和选用声音。')
            except ValueError as error:
                message = str(error)
            return dict(repair=repair, repairSignature=review_records.review_signature(repair), canSelect=not message,
                        selectionMessage=message, selectionSignature=selection_signature(shot), currentAudio=sound(shot))
        parent = next((c for c in shot['candidates'] if c['id'] == data.get('parentCandidateId')), None)
        if not parent:
            raise ValueError('原画面候选已移除。')
        frame = composition(db, project, holder, shot, parent)
        return dict(composition=frame, compositionSignature=review_records.review_signature(frame), currentAudio=sound(shot))


def record(store, data):
    if not isinstance(data, dict):
        raise ValueError('配音返修记录应为对象。')
    identifier = data.get('repairId')
    if not isinstance(identifier, str) or str(UUID(identifier)) != identifier:
        raise ValueError('返修记录编号无效。')
    changes = data.get('changes')
    if not isinstance(changes, str) or not changes.strip() or len(changes) > 10000 or not isinstance(data.get('issue'),dict):
        raise ValueError('请核对原问题并填写不超过 10000 字的修改说明。')
    if data.get('beforeConfirmed') is not True:
        raise ValueError('请人工确认返修前的声音，工作台不会由新配音推断旧声音。')
    signature = review_records.review_signature(data)
    with store.connect() as db:
        store.begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        previous = json.loads(row['state'])
        state = workspace_state.normalize(copy_json_tree(previous))
        project, holder, shot = locate(state, data)
        records = shot.setdefault('repairs', [])
        receipt = dict(**{k:data[k] for k in SCOPE}, repairId=identifier)
        existing = next((r for r in records if r['id'] == identifier), None)
        if existing:
            if existing.get('requestSignature') != signature:
                raise ValueError('同一返修编号对应了不同内容，请先核对已保存记录。')
            return dict(receipt, revision=row['revision'], repair=existing)
        parent = find_parent(shot, data.get('parentCandidate'))
        matches = [i for i in shot['issues'] if review_records.review_signature(review_records.issue_identity(i)) == review_records.review_signature(data['issue'])]
        if len(matches) != 1 or matches[0].get('candidateId') != parent['id']:
            raise ValueError('原问题已修改、移除或重复，请重新核对。')
        frame = composition(db, project, holder, shot, parent)
        if review_records.review_signature(frame) != data.get('compositionSignature'):
            raise ValueError('画面、裁切或同组插镜已改变，请重新打开记录。')
        before = confirmed_sound(db, shot, data.get('beforeAudio'))
        after = confirmed_sound(db, shot, data.get('audio'))
        if (before['source'],before['mediaId'],before['offset']) == (after['source'],after['mediaId'],after['offset']):
            raise ValueError('两版声音相同，请选择实际修改后的音轨或偏移。')
        result = dict(id=identifier, kind='audio', parentCandidate=R.snapshot(db,parent), issue=deepcopy(data['issue']),
                      changes=changes.strip(), composition=frame, beforeAudio=before, audio=after,
                      createdAt=utc_timestamp(), requestSignature=signature)
        def association(record):
            return review_records.review_signature(dict(parent=review_records.candidate_identity(record['parentCandidate']),issue=record['issue'],
                composition=record['composition'],sounds=[{k:record[key].get(k) for k in ('source','mediaId','offset')}
                    for key in ('beforeAudio','audio')]))
        if any(r.get('kind')=='audio' and association(r)==association(result) for r in records):
            raise ValueError('这个问题与两版声音已经关联，请查看已有返修记录。')
        records.append(result)
        revision = store.save_locked(db,row['revision'],previous,state,reference_edits=False)
        if revision is None:
            raise ValueError('工作区已更新，请重试保存。')
        return dict(receipt,revision=revision,repair=result)


def select(store, data):
    if not isinstance(data, dict) or data.get('side') not in ('before','after') or not data.get('repairSignature'):
        raise ValueError('请重新打开声音对比。')
    # Probe outside the workspace writer transaction: media probing maintains its
    # own technical cache. Recheck the frozen identity and file stats under lock.
    with store.connect() as db:
        _,_,pre_shot = locate(store.load_state(db)['state'],data)
        pre_repair = deepcopy(find_repair(pre_shot,data))
    _,pre_plan = plan_for(pre_repair,data['side'])
    with store.connect() as db:
        store.begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        previous = json.loads(row['state'])
        state = workspace_state.normalize(copy_json_tree(previous))
        project, holder, shot = locate(state,data)
        repair = find_repair(shot,data)
        parent = find_parent(shot,review_records.candidate_identity(repair['parentCandidate']))
        frame = composition(db,project,holder,shot,parent)
        if repair.get('copiedHistory') or review_records.review_signature(frame) != review_records.review_signature(repair['composition']):
            raise ValueError('画面、裁切或同组插镜已改变，请按当前剪辑重新比较。')
        if shot.get('selectedId') != parent['id']:
            raise ValueError('本镜选用画面已变化，请先核对候选。')
        value = repair['beforeAudio' if data['side']=='before' else 'audio']
        if review_records.review_signature(repair) != review_records.review_signature(pre_repair):
            raise ValueError('返修记录已更新，请重新打开对比。')
        for item in pre_plan[0]:
            for meta in (item['metadata'],item.get('audioMetadata')):
                if not meta:continue
                media = db.execute('SELECT * FROM media WHERE id=?',(meta['mediaId'],)).fetchone()
                if not media or media['sha256'] != meta['sha256']:
                    raise ValueError('素材在选用前发生变化，请重新比较。')
                stat = (store.DATA/'media'/media['file']).stat()
                if [stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns] != meta['fileFingerprint']:
                    raise ValueError('素材在选用前发生变化，请重新比较。')
        desired = deepcopy(shot);apply_sound(desired,value)
        already = selection_signature(desired) == selection_signature(shot)
        if not already and selection_signature(shot) != data.get('selectionSignature'):
            raise ValueError('其他窗口已更改本镜声音，请刷新后重新比较。')
        revision = row['revision']
        if not already:
            apply_sound(shot,value)
            revision = store.save_locked(db,revision,previous,state,reference_edits=False)
            if revision is None:
                raise ValueError('工作区已更新，请重新核对声音。')
        return dict(**{k:data[k] for k in SCOPE}, repairId=repair['id'],side=data['side'],revision=revision,audio=sound(shot))


def verify_media(identifier, expected):
    record = workspace_media.media_record(identifier)
    if record['sha256'] != expected.get('sha256') or record['mime'] != expected.get('mime'):
        raise ValueError('返修记录中的素材已换版，请重新核对。')
    workspace_media.inspect_media(identifier,record=record)


def plan_for(repair, side):
    frame = deepcopy(repair['composition'])
    value = repair['beforeAudio' if side=='before' else 'audio']
    for shot in frame['shots']:
        c = shot['candidates'][0]
        verify_media(c['mediaId'],c['media'])
        if shot['id'] == frame['targetShotId']:
            apply_sound(shot,value)
            if value['mediaId']:
                verify_media(value['mediaId'],value['media'])
        elif shot.get('audioMediaId'):
            verify_media(shot['audioMediaId'],shot['audioMedia'])
    plan = exporter.timeline(frame)
    return frame,plan


def preview(handler, store, data):
    side = data.get('side')
    if side not in CACHES or not data.get('repairSignature'):
        raise ValueError('请重新打开声音对比。')
    user = (getattr(handler,'user',None) or {}).get('id','')
    if data.get('previewUser') != user:
        return handler.json_response(dict(error='登录账号已切换，请重新打开对比。',code='account_changed'),401)
    with store.connect() as db:
        db.execute('BEGIN')
        state = store.load_state(db)['state']
        instance = db.execute("SELECT instance FROM response_versions WHERE resource='state'").fetchone()[0]
        _,_,shot = locate(state,data)
        repair = deepcopy(find_repair(shot,data))
    frame,plan = plan_for(repair,side)
    signature = exporter.preview_signature(frame,plan)
    owner = hashlib.sha256(store.AUTH.token(handler).encode()).hexdigest()
    key = (str(store.DATA),instance,owner,user,tuple(data[k] for k in SCOPE),data['repairSignature'],signature)
    def render(output):
        exporter.render_mp4(frame,frame,output=output,plan=plan)
        fresh,fresh_plan = plan_for(repair,side)
        if exporter.preview_signature(fresh,fresh_plan) != signature:
            raise ValueError('素材在合成期间变化，请重新打开对比。')
    output = CACHES[side].open(key,render)
    # Recheck authorization, source bytes and the record after costly work, before headers.
    if not handler.host_allowed() or not store.AUTH.authorize(handler,'/api/review/audio-preview','GET'):
        return
    if (getattr(handler,'user',None) or {}).get('id','') != user:
        return handler.json_response(dict(error='登录账号已变化，请重新打开对比。'),401)
    fresh,fresh_plan = plan_for(repair,side)
    if exporter.preview_signature(fresh,fresh_plan) != signature:
        raise ValueError('素材已变化，请重新打开对比。')
    with store.connect() as db:
        db.execute('BEGIN')
        _,_,shot = locate(store.load_state(db)['state'],data)
        find_repair(shot,data)
        if db.execute("SELECT instance FROM response_versions WHERE resource='state'").fetchone()[0] != instance:
            raise ValueError('工作区已恢复，请重新打开对比。')
    # The final source probe may block on disk/ffprobe. Revocation during it must
    # take effect on warm-cache Range requests as well as initial renders.
    if not handler.host_allowed() or not store.AUTH.authorize(handler,'/api/review/audio-preview','GET'):
        return
    if (getattr(handler,'user',None) or {}).get('id','') != user:
        return handler.json_response(dict(error='登录账号已变化，请重新打开对比。'),401)
    send_range(handler,output)


def send_range(handler, output):
    size = output.seek(0,2)
    start,end,status = 0,size-1,200
    value = handler.headers.get('Range')
    if value:
        match = re.fullmatch(r'bytes=(\d*)-(\d*)',value)
        if not match or not any(match.groups()):
            return handler.send_bytes(b'','video/mp4',416,{'Content-Range':f'bytes */{size}','Cache-Control':'private, no-store'})
        first,last = match.groups()
        if first:
            start,end = int(first),min(int(last) if last else size-1,size-1)
        else:
            start = max(0,size-int(last))
        if start>end or start>=size:
            return handler.send_bytes(b'','video/mp4',416,{'Content-Range':f'bytes */{size}','Cache-Control':'private, no-store'})
        status = 206
    handler.send_response(status)
    for k,v in {'Content-Type':'video/mp4','Content-Length':str(end-start+1),'Accept-Ranges':'bytes',
                'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'}.items():
        handler.send_header(k,v)
    if status==206:
        handler.send_header('Content-Range',f'bytes {start}-{end}/{size}')
    handler.end_headers()
    output.seek(start);remaining=end-start+1
    while remaining:
        chunk=output.read(min(1024*1024,remaining))
        if not chunk:break
        handler.wfile.write(chunk);remaining-=len(chunk)
