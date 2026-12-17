"""Categorized ZIP export for the complete project asset library."""
from timestamps import utc_timestamp
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import unicodedata
import zipfile

import asset_voices as AV
import voice_identity as VI


CATEGORY_DIRS = {
    'character': '人物',
    'scene': '场景',
    'prop': '道具',
    'voice': '声音',
}
ROLE_DIRS = {
    'image': '参考图',
    'audio': '音频',
}
WINDOWS_RESERVED = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}


def safe_component(value, fallback='未命名资产', limit=64):
    """Keep extracted paths portable without changing the name in the manifest."""
    text = str(value or '').strip()
    if not text:
        text = str(fallback or '未命名资产').strip() or '未命名资产'
    text = unicodedata.normalize('NFKC', text)
    text = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]+', '_', text)
    text = re.sub(r'\s+', ' ', text).strip(' .')
    if not text:
        text = '未命名资产'
    text = text[:limit].rstrip(' .') or '未命名资产'
    if text.split('.', 1)[0].upper() in WINDOWS_RESERVED:
        text = '_' + text
    return text


def unique_folder_names(assets):
    used = set()
    result = {}
    for asset in assets:
        base = safe_component(asset.get('name'), fallback=asset.get('id') or '未命名资产')
        name = base
        index = 2
        while name.casefold() in used:
            suffix = f'_{index}'
            name = base[:max(1, 64 - len(suffix))].rstrip(' .') + suffix
            index += 1
        used.add(name.casefold())
        result[asset['id']] = name
    return result


def _episode_names(project):
    return {
        episode['id']: episode.get('name') or episode.get('id') or '未命名分集'
        for episode in project.get('episodes', [])
        if isinstance(episode, dict) and isinstance(episode.get('id'), str)
    }


def _append_media(items, seen, media_id, label, *, current=False, scope='',
                  version_id=None, episode_id=None, look_id=None):
    if not isinstance(media_id, str) or not media_id:
        return
    label = str(label or '素材')
    reference = dict(
        label=label,
        current=bool(current),
        scope=str(scope or ''),
        versionId=version_id,
        episodeId=episode_id,
        lookId=look_id,
    )
    if media_id in seen:
        existing = seen[media_id]
        if label not in existing.setdefault('labels', []):
            existing['labels'].append(label)
        if reference not in existing['references']:
            existing['references'].append(reference)
        if current and not existing['current']:
            # The top level is one exact reference, never a cross-reference mix.
            existing['references'].remove(reference)
            existing['references'].insert(0, reference)
            existing.update(
                label=reference['label'],
                current=True,
                scope=reference['scope'],
                versionId=reference['versionId'],
                episodeId=reference['episodeId'],
                lookId=reference['lookId'],
            )
        return
    item = dict(
        mediaId=media_id,
        label=label,
        current=bool(current),
        scope=str(scope or ''),
        versionId=version_id,
        episodeId=episode_id,
        lookId=look_id,
        labels=[label],
        references=[reference],
    )
    seen[media_id] = item
    items.append(item)


def _visual_media(asset, episodes):
    items, seen = [], {}
    _append_media(
        items, seen, asset.get('mediaId'), '当前参考图',
        current=True, version_id=asset.get('currentVersionId'),
    )
    _append_media(items, seen, asset.get('identityMediaId'), '身份参考图')
    for version in asset.get('versions', []):
        if isinstance(version, dict):
            _append_media(
                items, seen, version.get('mediaId'),
                version.get('name') or '参考图版本',
                version_id=version.get('id'),
            )
    for eid, look in (asset.get('episodeLooks') or {}).items():
        if not isinstance(look, dict):
            continue
        episode = episodes.get(eid, eid)
        _append_media(
            items, seen, look.get('mediaId'),
            f'{episode} · {look.get("name") or "本集造型"}',
            scope=episode, version_id=look.get('currentVersionId'),
            episode_id=eid, look_id=look.get('id'),
        )
        for version in look.get('versions', []):
            if isinstance(version, dict):
                _append_media(
                    items, seen, version.get('mediaId'),
                    f'{episode} · {version.get("name") or "本集版本"}',
                    scope=episode, version_id=version.get('id'),
                    episode_id=eid, look_id=look.get('id'),
                )
    for look in asset.get('lookHistory', []):
        if not isinstance(look, dict):
            continue
        eid = look.get('episodeId')
        episode = episodes.get(eid, eid or '历史造型')
        _append_media(
            items, seen, look.get('mediaId'),
            f'{episode} · {look.get("name") or "历史造型"}',
            scope=episode, version_id=look.get('currentVersionId'),
            episode_id=eid, look_id=look.get('id'),
        )
        for version in look.get('versions', []):
            if isinstance(version, dict):
                _append_media(
                    items, seen, version.get('mediaId'),
                    f'{episode} · {version.get("name") or "历史版本"}',
                    scope=episode, version_id=version.get('id'),
                    episode_id=eid, look_id=look.get('id'),
                )
    return items


def _audio_media(project, asset):
    items, seen = [], {}
    current = AV.media_id(project, asset)
    _append_media(items, seen, current, '当前声音', current=True)
    for version in AV.versions(project, asset):
        _append_media(
            items, seen, version.get('mediaId'),
            version.get('name') or '声音版本',
            version_id=version.get('id'),
        )
    return items


def _standalone_voice(project, asset):
    if VI.owner(project, asset).get('id') != asset.get('id'):
        return False
    return not any(
        character.get('kind') == 'character'
        and (AV.linked_voice(project, character) or {}).get('id') == asset.get('id')
        for character in project.get('assets', [])
    )


def _collect(project):
    episodes = _episode_names(project)
    assets = [
        asset for asset in project.get('assets', [])
        if isinstance(asset, dict) and asset.get('kind') in CATEGORY_DIRS
        and (asset.get('kind') != 'voice' or _standalone_voice(project, asset))
    ]
    folders = unique_folder_names(assets)
    records = []
    for asset in assets:
        kind = asset['kind']
        category = CATEGORY_DIRS[kind]
        folder = f'{category}/{folders[asset["id"]]}'
        record = dict(
            id=asset.get('id'),
            name=asset.get('name') or asset.get('id'),
            kind=kind,
            category=category,
            folder=folder,
            aliases=deepcopy(asset.get('aliases', [])),
            description=asset.get('description', ''),
            currentImage=None,
            currentAudio=None,
            files=[],
        )
        roles = {}
        if kind == 'voice':
            roles['audio'] = _audio_media(project, asset)
        else:
            roles['image'] = _visual_media(asset, episodes)
            if kind == 'character':
                roles['audio'] = _audio_media(project, asset)
        for role, items in roles.items():
            for item in items:
                record['files'].append(dict(item, role=role, folder=f'{folder}/{ROLE_DIRS[role]}'))
        records.append(record)
    return records


def _extension(media):
    suffix = Path(media.get('name') or media.get('file') or '').suffix.lower()
    return suffix if re.fullmatch(r'\.[a-z0-9]{1,10}', suffix or '') else '.bin'


def _file_label(item, role):
    if item.get('current'):
        return '当前参考图' if role == 'image' else '当前声音'
    prefix = '参考图' if role == 'image' else '声音'
    return f'{prefix}_{item.get("label") or "版本"}'


def _missing_error(missing):
    names = '、'.join(missing[:8])
    more = f' 等 {len(missing)} 项' if len(missing) > 8 else ''
    return f'以下资产素材缺失或损坏，未开始导出：{names}{more}。请先补齐文件后重试。'


def build_archive(project, media_lookup, data_dir, output, *, revision=None):
    """Write one ZIP and return its manifest.

    Every referenced file is checked before the archive starts. Each copied
    file is hashed again while streaming so a damaged library is never reported
    as a successful export.
    """
    records = _collect(project)
    media_dir = (Path(data_dir) / 'media').resolve()
    resolved = {}
    missing = set()
    for record in records:
        for item in record['files']:
            media_id = item['mediaId']
            if media_id in resolved:
                continue
            try:
                media = media_lookup(media_id)
                path = (media_dir / media['file']).resolve()
            except (KeyError, TypeError, ValueError):
                missing.add(f'{record["name"]}（{media_id}）')
                continue
            if media_dir not in path.parents or not path.is_file():
                missing.add(f'{record["name"]}（{media_id}）')
                continue
            resolved[media_id] = (media, path)
    if missing:
        raise ValueError(_missing_error(sorted(missing)))

    manifest = dict(
        format='longlong-asset-library',
        version=1,
        project=dict(id=project.get('id'), name=project.get('name'), revision=revision),
        scope='all_project_assets',
        exportedAt=utc_timestamp(),
        summary=dict(
            assets=len(records),
            characters=sum(record['kind'] == 'character' for record in records),
            scenes=sum(record['kind'] == 'scene' for record in records),
            props=sum(record['kind'] == 'prop' for record in records),
            voices=sum(record['kind'] == 'voice' for record in records),
            files=sum(len(record['files']) for record in records),
        ),
        categories={
            CATEGORY_DIRS[kind]: [
                record for record in records if record['kind'] == kind
            ]
            for kind in CATEGORY_DIRS
        },
    )

    output.seek(0)
    output.truncate()
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        archive_dirs = set()
        def ensure_dir(path):
            if path not in archive_dirs:
                archive.writestr(path, b'')
                archive_dirs.add(path)
        for category in CATEGORY_DIRS.values():
            ensure_dir(category + '/')
        for record in records:
            ensure_dir(record['folder'] + '/')
            counts = {'image': 0, 'audio': 0}
            used_paths = set()
            for item in record['files']:
                role = item['role']
                counts[role] += 1
                media, path = resolved[item['mediaId']]
                role_dir = f'{record["folder"]}/{ROLE_DIRS[role]}'
                ensure_dir(role_dir + '/')
                label = safe_component(_file_label(item, role), fallback='素材', limit=36)
                filename = f'{counts[role]:02d}_{label}{_extension(media)}'
                archive_path = f'{role_dir}/{filename}'
                duplicate = 2
                while archive_path.casefold() in used_paths:
                    archive_path = f'{role_dir}/{counts[role]:02d}_{label}_{duplicate}{_extension(media)}'
                    duplicate += 1
                used_paths.add(archive_path.casefold())

                digest = hashlib.sha256()
                info = zipfile.ZipInfo(archive_path)
                info.compress_type = zipfile.ZIP_STORED
                info.external_attr = 0o600 << 16
                with path.open('rb') as source, archive.open(info, 'w') as target:
                    while chunk := source.read(1024 * 1024):
                        digest.update(chunk)
                        target.write(chunk)
                actual = digest.hexdigest()
                if actual != media.get('sha256'):
                    raise ValueError(
                        f'资产“{record["name"]}”的素材文件与导入记录不一致，导出已取消。'
                    )

                item_record = dict(
                    path=archive_path,
                    role=role,
                    mediaId=item['mediaId'],
                    mime=media.get('mime'),
                    size=media.get('size'),
                    sha256=actual,
                    label=item.get('label'),
                    labels=item.get('labels', []),
                    scope=item.get('scope', ''),
                    versionId=item.get('versionId'),
                    episodeId=item.get('episodeId'),
                    lookId=item.get('lookId'),
                    primaryReference=item['references'][0],
                    references=item.get('references', []),
                )
                item.update(item_record)
                if item.get('current'):
                    record['currentImage' if role == 'image' else 'currentAudio'] = archive_path
        archive.writestr(
            '资产清单.json',
            json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8'),
        )
    output.seek(0)
    return manifest
