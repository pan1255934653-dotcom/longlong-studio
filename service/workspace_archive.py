"""Read and restore portable workspace archives, including media, jobs and plugin packages."""
import configuration_catalog
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import io
import json
import lzma
from pathlib import Path
import re
import tempfile
from uuid import uuid4
import zipfile
import zlib

import backup_media
import dreamina_profiles
import workflow_templates
import features
import job_status
import media_types
import project_access
import workspace_state

try:
    from compression.zstd import ZstdError
except ImportError:  # Python versions that do not support Zstandard ZIP members.
    ZIP_DATA_ERRORS = (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError)
else:
    ZIP_DATA_ERRORS = (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, ZstdError)

MAX_BACKUP_CONTENT = 2 * 1024**3
MAX_BACKUP_UPLOAD = MAX_BACKUP_CONTENT + 16 * 1024**2  # ZIP headers and compression overhead
MAX_BACKUP_JSON = 512 * 1024**2  # Legacy standalone JSON input


def backup(store, output=None):
    # Keep snapshotted media rows/files alive until the ZIP has read them all.
    with store.MEDIA_LOCK:
        return _backup(store, output=output)


def _backup(store, output=None):
    buffer=output if output is not None else io.BytesIO()
    import plugin_packages as packages
    from database import ordered_job_rows
    # A provider may publish a media file and finish a job while a backup is
    # running. All manifests must describe the same committed database view.
    import exporter
    large_archive='工作区超过完整 ZIP 的恢复上限，请使用停写整库备份工具 deploy/workspace_backup.py。'
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as z:
        with store.connect() as db:
            db.execute('BEGIN')
            state=store.load_state(db)
            media_files=list(db.execute('SELECT id,file FROM media ORDER BY rowid'))
            configurations={c:configuration_catalog.config(c,db) for c in ('connections','workflows','plugins','capabilities')}
            digests=packages.package_digests(configurations,[])
            z.writestr('format.json',json.dumps(dict(format='longlong-backup',version=1)))
            z.writestr('configuration.json',json.dumps(configurations,ensure_ascii=False))
            with z.open('jobs.json','w',force_zip64=True) as entry:
                entry.write(b'[')
                jobs_bytes = 2  # Opening and closing brackets.
                for index,row in enumerate(ordered_job_rows(db)):
                    if index:entry.write(b',')
                    raw=row[0]
                    # Use the same package selection as restore, one frozen request at a time.
                    if '"pluginManifest"' in raw or '\\u' in raw:
                        digests.update(packages.package_digests({}, [json.loads(raw)]))
                    encoded = raw.encode('utf-8')
                    jobs_bytes += len(encoded) + int(index > 0)
                    if jobs_bytes > MAX_BACKUP_CONTENT:
                        raise ValueError(large_archive)
                    entry.write(encoded)
                entry.write(b']')
        records={m['id']:m for m in state['media']}
        for row in media_files:
            record=records[row['id']]
            if record['size'] is None:record['size']=(store.DATA/'media'/row['file']).stat().st_size
            if type(record['size']) is not int or record['size']<=0:raise ValueError('媒体不能为空或登记大小无效：'+record['name'])
            if Path(record['name']).suffix.lower() not in store.ALLOWED:raise ValueError('备份媒体类型无效：'+record['name'])
        media_bytes=sum(record['size'] for record in records.values())
        if media_bytes>MAX_BACKUP_CONTENT:raise ValueError(large_archive)
        for digest in digests:
            z.writestr('plugins/'+digest+'.zip',packages.read_package(store.DATA,digest))
        if media_bytes+sum(entry.file_size for entry in z.infolist())>MAX_BACKUP_CONTENT:raise ValueError(large_archive)
        for row in media_files:
            path=store.DATA/'media'/row['file'];record=records[row['id']]
            if not path.is_file():raise ValueError('备份素材缺失或不是常规文件：'+record['name'])
            record['sha256']=exporter.write_archive_media(z,path,'media/'+row['file'],record['sha256'],
                                                          backup_record=record)
        write_zip_json(z, 'workspace.json', state)
        if sum(entry.file_size for entry in z.infolist())>MAX_BACKUP_CONTENT:raise ValueError(large_archive)
    if buffer.tell()>MAX_BACKUP_UPLOAD:raise ValueError(large_archive)
    return buffer.getvalue() if output is None else None


def write_zip_json(archive, name, value):
    with archive.open(name, 'w', force_zip64=True) as entry:
        with io.TextIOWrapper(entry, encoding='utf-8') as text:
            json.dump(value, text, ensure_ascii=False)


def restore(store, stream):
    try:
        with tempfile.TemporaryDirectory(prefix='restore-', dir=store.DATA) as staging:
            return _restore(store, stream, Path(staging))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError('备份内容无法读取，请选择完整的龙龙AI备份文件。') from exc


@contextmanager
def restore_archive(stream):
    try:
        with zipfile.ZipFile(stream) as archive:
            if any(entry.flag_bits & 0x41 for entry in archive.infolist()):
                raise ValueError('备份 ZIP 已加密，请使用未加密的龙龙AI完整备份。')
            yield archive
    except NotImplementedError as exc:
        raise ValueError('备份 ZIP 使用了不支持的压缩方式或条目格式。') from exc
    except ZIP_DATA_ERRORS as exc:
        raise ValueError('备份压缩包已损坏，请重新下载或选择其他备份。') from exc


def _restore(store, stream, staging):
    # Validate and stage the whole archive before changing the live workspace.
    configs = {}; saved_jobs = []; entries = []; package_entries = {}
    prefix = stream.read(2)
    stream.seek(0)
    is_zip = prefix == b'PK'
    if is_zip:
        with restore_archive(stream) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_BACKUP_CONTENT:
                raise ValueError('备份展开内容超出完整 ZIP 的恢复上限。大工作区请使用整库备份恢复工具。')
            if 'workspace.json' not in z.namelist():
                raise ValueError('压缩包中没有工作区数据，请选择龙龙AI完整备份。')
            incoming = json.loads(z.read('workspace.json'))
            if not isinstance(incoming, dict):
                raise ValueError('备份内容不是有效的工作区，请重新选择备份。')
            configs = json.loads(z.read('configuration.json')) if 'configuration.json' in z.namelist() else {}
            saved_jobs = json.loads(z.read('jobs.json')) if 'jobs.json' in z.namelist() else []
            import plugin_packages as packages
            for name in z.namelist():
                if not name.startswith('plugins/'):continue
                digest=Path(name).stem
                if name!='plugins/'+digest+'.zip' or not re.fullmatch('[0-9a-f]{64}',digest) or digest in package_entries:
                    raise ValueError('备份插件文件标识无效或重复。')
                if z.getinfo(name).file_size > packages.MAX_UPLOAD:raise ValueError('备份插件包超过32MB。')
                content=z.read(name)
                if hashlib.sha256(content).hexdigest()!=digest:raise ValueError('备份插件校验失败。')
                packages.inspect(content)
                package_entries[digest]=content
            store.validate_state(incoming.get('state', incoming))
            # Each exported filename is <full media id>.<extension>. Match
            # exactly once, even if a historic/imported id itself contains dots.
            media_members = {}
            for entry in z.infolist():
                folder, sep, filename = entry.filename.partition('/')
                if folder != 'media' or not sep or '/' in filename or entry.is_dir():continue
                media_id, dot, _ = filename.rpartition('.')
                if not dot:continue
                if media_id in media_members:raise ValueError('备份媒体标识重复。')
                media_members[media_id] = entry
            seen = set()
            manifest = incoming.get('media', [])
            if not isinstance(manifest, list):
                raise ValueError('备份媒体清单需要数组。')
            for m in manifest:
                if not isinstance(m, dict) or not isinstance(m.get('id'), str) or not m['id'] or m['id'] in seen:
                    raise ValueError('备份媒体标识缺失或重复。')
                if not isinstance(m.get('name'), str) or not m['name']:
                    raise ValueError('备份媒体文件名无效。')
                seen.add(m['id'])
                entry = media_members.get(m['id'])
                if entry is None:raise ValueError('备份媒体缺失：' + m['name'])
                if m.get('size') is not None and (type(m['size']) is not int or m['size']!=entry.file_size):
                    raise ValueError('备份媒体大小不一致：' + m['name'])
                suffix = Path(m['name']).suffix.lower()
                if suffix not in store.ALLOWED or entry.file_size == 0:
                    raise ValueError('备份媒体类型无效或文件为空。')
                identifier = uuid4().hex
                file = identifier + suffix
                digest = hashlib.sha256()
                with z.open(entry) as src, (staging / file).open('xb') as dest:
                    while chunk := src.read(1024 * 1024):
                        dest.write(chunk)
                        digest.update(chunk)
                    if dest.tell()!=entry.file_size:
                        raise ValueError('备份媒体展开大小不一致：' + m['name'])
                checksum = digest.hexdigest()
                if m.get('sha256') and checksum != str(m['sha256']).lower():
                    raise ValueError('备份媒体校验不一致：' + m['name'])
                backup_media.check_movie(staging / file,suffix)
                entries.append((m['id'], dict(id=identifier, name=Path(m['name']).name,
                    mime=media_types.media_mime(m['name'], m.get('mime')),
                    size=entry.file_size, sha256=checksum, file=file)))
    else:
        if stream.seek(0, 2) > MAX_BACKUP_JSON:raise ValueError('JSON 备份超过512MB。')
        stream.seek(0)
        incoming = json.load(stream)
    if not isinstance(incoming, dict):
        raise ValueError('备份内容不是有效的工作区，请重新选择备份。')
    source = incoming.get('state', incoming)
    store.validate_state(source)
    if not isinstance(configs, dict) or set(configs) - {'plugins', 'connections', 'workflows', 'capabilities'}:
        raise ValueError('备份配置分类无效。')
    for category, values in configs.items():
        if not isinstance(values, list):raise ValueError('备份配置需要数组。')
        seen = set()
        for entry in values:
            if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not entry['id'] or entry['id'] in seen:
                raise ValueError('备份配置标识缺失或重复。')
            seen.add(entry['id'])
            features.prepare_config(category, entry, allow_conversion=False)
    if not isinstance(saved_jobs, list):raise ValueError('备份任务需要数组。')
    seen = set()
    for job in saved_jobs:
        if not isinstance(job, dict) or any(not isinstance(job.get(k), str) or not job[k] for k in ('id', 'projectId', 'providerId', 'status')) or job['id'] in seen:
            raise ValueError('备份任务字段缺失或标识重复。')
        seen.add(job['id'])
        request = job.get('request')
        provider = request.get('provider') if isinstance(request, dict) else None
        if job.get('kind') not in {'text', 'image', 'video', 'audio'} or not isinstance(provider, dict) or not isinstance(provider.get('type'), str):
            raise ValueError('备份任务类型或冻结连接无效。')
        limit = provider.get('concurrency', 2)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 64:
            raise ValueError('备份任务冻结连接的并发数无效。')
        workflow_limit=(request.get('workflow') or {}).get('concurrency')
        if workflow_limit is not None and (isinstance(workflow_limit,bool) or not isinstance(workflow_limit,int) or not 1<=workflow_limit<=64):
            raise ValueError('备份任务冻结工作流的并发数无效。')
        if not isinstance(job.get('events', []), list) or not isinstance(job.get('snapshot', {}), dict):
            raise ValueError('备份任务事件或输入快照无效。')

    media_map = {old: m['id'] for old, m in entries}
    import plugin_packages as packages
    digests=packages.package_digests(configs,saved_jobs)
    for digest in digests:
        if digest not in package_entries:packages.read_package(store.DATA,digest)
    # Content-addressed files are inert; a failed restore can leave an unreferenced
    # package, but never overwrites another version or executes a restored plugin.
    project_map = {p['id']: uuid4().hex for p in source['projects']}
    job_map = {j['id']: uuid4().hex for j in saved_jobs}
    config_map = {}; missing = set(); reused = set(); installed = []
    try:
        with store.MEDIA_LOCK, store.connect() as db:
            unavailable = {}
            if not is_zip:
                rows=[dict(r) for r in db.execute('SELECT id,name,mime,file,size,sha256 FROM media ORDER BY rowid')]
                media_map,unavailable=backup_media.json_media_links(incoming.get('media', []), rows, store.DATA/'media', source)
            # Read under the write lock, so a concurrent save is never lost.
            store.begin_write(db)
            for digest in digests & package_entries.keys():
                packages.store(store.DATA, digest, package_entries[digest])
            row = db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone()
            current = json.loads(row['state'])
            live_ids = {r['id'] for r in db.execute('SELECT id FROM media')}
            existing = {(r['category'], r['id']): json.loads(r['data']) for r in db.execute('SELECT * FROM configuration')}

            def local_media(value):
                if value in unavailable:
                    missing.add(value)
                    return unavailable[value]
                if value in media_map:
                    if not is_zip:reused.add(media_map[value])
                    return media_map[value]
                if value and value not in live_ids:missing.add(value)
                return value

            def remap(value, key=''):
                if isinstance(value, list):
                    field = 'jobId' if key.endswith('JobIds') else 'mediaId' if key == 'mediaIds' else key
                    return [remap(v, field) for v in value]
                if isinstance(value, dict):
                    if key in {'mediaSlots','effectiveMediaSlots'}:return {k:[remap(v,'mediaId') for v in values] for k,values in value.items()}
                    out = {k: remap(v, k) for k, v in value.items()}
                    snapshot_category = {'provider': 'connections', 'workflow': 'workflows', 'pluginManifest': 'plugins'}.get(key)
                    if snapshot_category and isinstance(value.get('id'), str):
                        out['id'] = config_map.get((snapshot_category, value['id']), value['id'])
                    # The vendor workflow identifier is not a local config ID.
                    if value.get('type') == 'autodl' and 'workflowId' in value:out['workflowId'] = value['workflowId']
                    if value.get('mime') and (value.get('id') in media_map or value.get('id') in unavailable):
                        out['id'] = local_media(value['id'])
                    return out
                if isinstance(value, str):
                    if key in {'jobId', 'generatedFrom', 'supersededBy'} or key.endswith('JobId'):return job_map.get(value, value)
                    if key == 'projectId':return project_map.get(value, value)
                    category = {'providerId': 'connections', 'connectionId': 'connections', 'pluginId': 'plugins', 'workflowId': 'workflows'}.get(key)
                    if category:return config_map.get((category, value), value)
                    if key.endswith('mediaId') or key.endswith('MediaId') or key == 'audioId':
                        return local_media(value)
                return value

            prepared = []
            held_profiles = 0
            connections = {identifier: entry for (category, identifier), entry in existing.items() if category == 'connections'}
            profile_destinations = {}

            def restore_profile(account, *, frozen_only=False):
                nonlocal held_profiles
                source_key = (account['id'], account['dreaminaIdentity'])
                if source_key in profile_destinations:
                    return profile_destinations[source_key]
                if frozen_only:
                    account = features.prepare_config('connections', account)
                records = workflow_templates.connections_with_defaults(list(connections.values()))
                destination, held = dreamina_profiles.restored(account, records, frozen_only=frozen_only)
                held_profiles += int(held)
                if destination['id'] not in connections:
                    prepared.append(('connections', destination))
                    connections[destination['id']] = destination
                profile_destinations[source_key] = destination['id']
                return destination['id']

            # Dependencies first: a copied connection must also copy its workflow.
            for category in ('plugins', 'connections', 'workflows', 'capabilities'):
                for entry in configs.get(category, []):
                    old = entry['id']; entry = remap(deepcopy(entry))
                    previous = connections.get(old) if category == 'connections' else existing.get((category, old))
                    normalized=features.prepare_config(category,entry,allow_conversion=False)
                    if category == 'connections' and normalized.get('type') == dreamina_profiles.TYPE:
                        config_map[(category, old)] = restore_profile(normalized)
                        continue
                    if category=='capabilities' and previous is not None:continue
                    identifier = uuid4().hex if previous is not None and previous != normalized else old
                    if category=='workflows' and entry.get('builtinId') and (identifier!=old or any(v.get('builtinId')==entry['builtinId'] and k!=('workflows',old) for k,v in existing.items())):
                        entry.pop('builtinId',None);entry.pop('templateVersion',None);entry['name']+=' · 恢复'
                    config_map[(category, old)] = identifier
                    entry['id'] = identifier
                    if category == 'connections':connections[identifier] = entry
                    prepared.append((category, features.prepare_config(category, entry, allow_conversion=False)))
            projects = []
            for p in source['projects']:
                p = remap(deepcopy(p)); p['id'] = project_map[p['id']]; p['name'] += ' · 恢复'
                project_access.personal(p)
                # Restore merges projects into another workspace. Preserve
                # source selections and inherited edits without changing the
                # destination workspace defaults used by existing projects.
                import prompt_templates as templates
                p['promptPreset'] = templates.selected_preset(source, p)
                p['promptChoices'] = {**{k:v[0] for k,v in templates.CHOICES.items()},
                                      **source.get('promptChoices', {}), **p.get('promptChoices', {})}
                if p['promptPreset'] == templates.BATCH_PRESET:p['promptChoices'].setdefault('assets', templates.BATCH_CHOICES['assets'][0])
                p['templates'] = {**deepcopy(source.get('templates', {})), **p.get('templates', {})}
                p['promptLibrary'] = {**deepcopy(source.get('promptLibrary', {})), **p.get('promptLibrary', {})}
                p['promptAssignments'] = templates.restored_assignments(source, p)
                projects.append(p)
            workspace_state.normalize({'projects': projects}, sync=True)
            current['projects'].extend(projects)
            if projects:current['activeProjectId'] = projects[0]['id']
            store.validate_state(current)
            restored_jobs = []
            for job in saved_jobs:
                if job['projectId'] not in project_map:continue
                provider = job['request']['provider']
                job = remap(deepcopy(job)) | {'id': job_map[job['id']]}
                # Old releases allowed replacing an account under the same id.
                # The remote receipt belongs to its frozen identity, even when
                # the archive's current configuration now points to another user.
                profile = provider.get('id')
                identity = provider.get('dreaminaIdentity')
                if (provider['type'] == dreamina_profiles.TYPE
                        and isinstance(profile, str) and dreamina_profiles.PROFILE_ID.fullmatch(profile)
                        and isinstance(identity, str) and dreamina_profiles.IDENTITY.fullmatch(identity)):
                    account = dict(id=profile, type=dreamina_profiles.TYPE,
                                   name=provider.get('name') or 'Dreamina · 恢复', dreaminaIdentity=identity)
                    destination = restore_profile(account, frozen_only=True)
                    job['providerId'] = destination
                    job['request']['provider']['id'] = destination
                # A restored receipt can be reviewed or adopted manually, but
                # must not start new paid follow-up jobs on restart or page open.
                if not job.get('applied') and not job.get('discarded'):
                    for flag in ('autoAdopt', 'serverAutoAdopt'):
                        if job.get(flag):job[flag] = False
                if job['status'] not in job_status.TERMINAL:
                    job['status'] = 'paused' if job.get('remoteId') or job.get('partial') else 'unknown'
                restored_jobs.append(job)
            for _, m in entries:
                target = store.DATA / 'media' / m['file']
                (staging / m['file']).replace(target)
                installed.append(target)
                db.execute('INSERT INTO media VALUES (?,?,?,?,?,?)', tuple(m[k] for k in ('id', 'name', 'mime', 'size', 'sha256', 'file')))
            for category, entry in prepared:
                db.execute('INSERT OR REPLACE INTO configuration VALUES (?,?,?)', (category, entry['id'], json.dumps(entry, ensure_ascii=False)))
            for job in restored_jobs:
                db.execute('INSERT INTO jobs VALUES (?,?)', (job['id'], json.dumps(job, ensure_ascii=False)))
            db.execute('UPDATE workspace SET revision=revision+1,state=? WHERE id=1', (json.dumps(current, ensure_ascii=False),))
            revision = row['revision'] + 1
    except BaseException:
        # Only remove this restore's fresh UUID files, never concurrent uploads.
        for target in installed:target.unlink(missing_ok=True)
        raise
    return dict(projects=len(projects), media=len(entries), reusedMedia=len(reused), missingMedia=len(missing),
                conflictingMedia=len(missing.intersection(unavailable)), heldDreaminaProfiles=held_profiles, revision=revision)
