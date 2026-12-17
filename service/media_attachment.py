"""Register an uploaded file and its original editor target in one workspace transaction."""
from json_fingerprint import request_signature
from timestamps import utc_timestamp
import project_access
import workspace_state
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from uuid import UUID, uuid4

import asset_scope
import media_publication
import media_types
from workspace_changes import copy_json_tree


MAX_TARGET_BYTES = 1024 * 1024


def receive(handler, store):
    # Body = UTF-8 target JSON followed by the unencoded file. The byte count
    # makes a large video streamable without keeping a multipart body in memory.
    total = handler.body_length(store.MAX_MEDIA + MAX_TARGET_BYTES)
    count = int(handler.headers.get('X-Longlong-Target-Bytes', '0'))
    size = total - count
    if not 0 < count <= MAX_TARGET_BYTES or not 0 < size <= store.MAX_MEDIA:
        raise ValueError('文件为空、过大或导入目标无效。')
    encoded = handler.rfile.read(count)
    if len(encoded) != count:
        raise ValueError('上传未完成，请重新导入。')
    try:
        target = json.loads(encoded)
    except RecursionError:
        raise ValueError('导入目标的字段嵌套过深。') from None
    if not isinstance(target, dict):
        raise ValueError('导入目标应为对象。')
    project_access.bind(target, references=True)
    token = target.get('importId')
    if not isinstance(token, str) or str(UUID(token)) != token:
        raise ValueError('导入标识无效。')
    name = target.get('filename')
    if not isinstance(name, str) or not name or len(name) > 512:
        raise ValueError('素材文件名无效。')
    name = Path(name).name
    suffix = Path(name).suffix.lower()
    mime = media_types.media_mime(name)
    if suffix not in store.ALLOWED or target.get('kind') not in ('candidate', 'assetVersion'):
        raise ValueError('不支持的素材或导入目标。')
    with media_publication.stage(store) as stage:
        staged = stage/'file'
        digest = hashlib.sha256()
        with staged.open('xb') as stream:
            handler.copy_body(stream, store.MAX_MEDIA, digest, length=size)
        return register(store, target, name, suffix, mime, size, digest.hexdigest(), staged)


def candidate_target(project, episode, data):
    plan_id = data.get('planId')
    current = episode.get('activePlanId') or episode['id'] + '-plan'
    if not plan_id:
        raise ValueError('缺少原分镜方案。')
    if current == plan_id:
        holder = project if project.get('activeEpisodeId') == episode['id'] else episode
    else:
        holder = next((p for p in episode.get('plans', []) if p['id'] == plan_id), None)
    if holder is None:
        raise ValueError('原分镜方案已移除，本次没有导入候选。')
    shot = next((s for s in holder.get('shots', []) if s['id'] == data.get('shotId')), None)
    if shot is None:
        raise ValueError('原镜头已移除，本次没有导入候选。')
    return shot


def attach_candidate(project, episode, data, token, media_id, mime, repeated):
    if not mime.startswith(('video/', 'image/')) or not isinstance(data.get('snapshot'), dict):
        raise ValueError('镜头候选需要图片或视频及导入时的输入记录。')
    shot = candidate_target(project, episode, data)
    candidates = shot.setdefault('candidates', [])
    existing = next((c for c in candidates if c['id'] == token), None)
    if repeated:
        if not existing or existing.get('mediaId') != media_id or existing.get('importRequest') != request_signature(data):
            raise ValueError('这次导入已登记，但候选或归属已变化，请刷新核对。')
    elif existing:
        raise ValueError('候选标识已被使用，请重新选择文件。')
    else:
        candidates.append(dict(id=token, mediaId=media_id, createdAt=utc_timestamp(), inputSnapshot=data['snapshot'], importRequest=request_signature(data)))
    return dict(shotId=shot['id'], planId=data['planId'], shotName=shot.get('title') or '原镜头')



def attach_version(project, episode, data, token, media_id, mime, repeated):
    asset = next((a for a in project.get('assets', []) if a['id'] == data.get('assetId')), None)
    if not asset or asset.get('kind') != data.get('assetKind'):
        raise ValueError('原资产已移除或类型已变化，本次没有导入参考。')
    if not mime.startswith('audio/' if asset['kind']=='voice' else 'image/'):
        raise ValueError('请选择与资产类型匹配的声音或图片。')
    eid = episode['id']
    look = asset.get('episodeLooks', {}).get(eid) if asset['kind'] != 'voice' else None
    record = look if look is not None else asset
    if repeated:
        if not any(v.get('id')==token and v.get('mediaId')==media_id and v.get('importRequest')==request_signature(data)
                   for v in record.get('versions', [])):
            raise ValueError('这次导入已登记，但原资产版本已变化，请刷新核对。')
        return dict(assetId=asset['id'], lookId=look and look['id'], selected=record.get('currentVersionId')==token)
    look_id = (look.get('id') or None) if look is not None else None
    if look_id != data.get('lookId') or (look is not None and not look_id and look != data.get('legacyLook')) or (look is None and data.get('legacyLook') is not None):
        raise ValueError('本集造型已切换，文件没有加入新造型。请重新选择要导入的版本。')
    if any(v.get('id')==token for v in record.get('versions', [])):
        raise ValueError('版本标识已被使用。')
    # Preserve the existing first-reference behavior: a shared asset with no
    # reference gets its first version globally; an established reference stays local.
    if not look and asset['kind']!='voice' and asset.get('mediaId'):
        look={key:deepcopy(asset[key]) for key in asset_scope.VISUAL_FIELDS if key in asset}
        look.update(id=uuid4().hex,name='本集版本')
        asset.setdefault('episodeLooks',{})[eid]=look
        record=look
    selected=((record.get('currentVersionId') or None)==data.get('selectedId') and
              (record.get('mediaId') or None)==data.get('selectedMediaId'))
    version=dict(id=token,name=data.get('name'),description=data.get('description',''),mediaId=media_id,createdAt=utc_timestamp(),importRequest=request_signature(data))
    if not isinstance(version['name'],str) or not version['name'].strip() or not isinstance(version['description'],str):
        raise ValueError('参考版本需要名称，说明应为文字。')
    record.setdefault('versions',[]).append(version)
    if selected:
        record.update(currentVersionId=token,mediaId=media_id)
    if asset['id'] not in episode.setdefault('assetIds',[]):episode['assetIds'].append(asset['id'])
    episode['excludedAssetIds']=[key for key in episode.get('excludedAssetIds',[]) if key!=asset['id']]
    return dict(assetId=asset['id'],lookId=look and look['id'],selected=selected)


def register(store, data, name, suffix, mime, size, digest, staged):
    token = data['importId']
    media_id = UUID(token).hex
    filename = media_id + suffix  # The portable backup reader also uses this canonical name.
    with store.MEDIA_LOCK, store.connect() as db:
        store.begin_write(db)
        row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
        previous = json.loads(row['state'])
        state = workspace_state.normalize(copy_json_tree(previous))
        project = project_access.find_project(state, data['projectId'])
        episode = workspace_state.owner(project, data['episodeId'])
        if not data['episodeId'] or episode['id'] != data['episodeId']:
            raise ValueError('原分集已移除，请先恢复分集。')
        existing = db.execute('SELECT * FROM media WHERE id=?',(media_id,)).fetchone()
        if existing and (existing['sha256'], existing['size'], existing['name']) != (digest, size, name):
            raise ValueError('同一导入标识对应了不同文件。')
        attach = attach_candidate if data['kind']=='candidate' else attach_version
        scope = attach(project, episode, data, token, media_id, mime, bool(existing))
        revision = row['revision']
        if not existing:
            db.execute('INSERT INTO media VALUES (?,?,?,?,?,?)', (media_id,name,mime,size,digest,filename))
            revision = store.save_locked(db, revision, previous, state, reference_edits=False)
            if revision is None:
                raise ValueError('工作区已更新，请重试导入。')
            media_publication.publish(store, staged, media_id, filename, size, digest)
        else:
            path = store.DATA/'media'/existing['file']
            if path.is_symlink() or not path.is_file() or path.stat().st_size!=size or media_publication.file_digest(path)!=digest:
                raise ValueError('已登记的原文件校验不一致，请核对工作区备份。')
    return dict(importId=token, projectId=project['id'], episodeId=episode['id'], revision=revision,
                media=dict(id=media_id, name=name, mime=mime, size=size, sha256=digest), **scope)
