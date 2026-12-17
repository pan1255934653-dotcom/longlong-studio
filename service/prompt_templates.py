"""Load the shipped template once per request and identify effective overrides."""
import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path

QINGYU_PRESET = 'qingyu-0.3.74'
BATCH_PRESET = 'longlong-h3-batch-v1'
DEFAULT_PRESET = QINGYU_PRESET
LEGACY_PRESET = 'longlong'
SOURCE = 'prompts/' + QINGYU_PRESET + '/manifest.json'
CHOICES = dict(novel=[0, 6], prompt=[1, 7, 9], assets=[12, 11])
BATCH_CHOICES = dict(assets=[12, 11])
# Older workspaces used the character extraction index to select original images.
ALL_CHOICES = {**CHOICES, 'assets': [2, 12, 11]}
PURPOSES = {'assets':'资产提取', 'assets:character':'人物提取', 'assets:scene':'场景提取',
            'assets:prop':'道具提取', 'assets:voice':'声音提取', 'novel':'小说改编',
            'split':'分镜设计', 'prompt':'视频写词', 'asset_prompt':'资产生图写词',
            'blocking':'首帧描述', 'memory':'故事记忆'}
ADAPTER_VERSION = 'template-native-v1'


def library(state, project=None):
    return {**state.get('promptLibrary', {}), **(project or {}).get('promptLibrary', {})}


def validate_library(owner, state=None):
    records = owner.get('promptLibrary', {})
    if not isinstance(records, dict):raise ValueError('自定义模板库需要对象。')
    for key, record in records.items():
        if not isinstance(key, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', key):raise ValueError('自定义模板编号无效。')
        if not isinstance(record, dict) or record.get('id') != key:raise ValueError('自定义模板编号不一致。')
        if not isinstance(record.get('name'), str) or not record['name'].strip():raise ValueError('请填写模板名称。')
        if record.get('purpose') not in PURPOSES:raise ValueError('请选择已有的模板用途。')
        versions = record.get('versions')
        if not isinstance(versions, list) or not versions:raise ValueError('模板需要至少一个版本。')
        for number, version in enumerate(versions, 1):
            if not isinstance(version, dict) or type(version.get('version')) is not int or version['version'] != number:raise ValueError('模板版本需要连续编号。')
            if not isinstance(version.get('body'), str) or not version['body'].strip():raise ValueError('模板正文不能为空。')
    assignments = owner.get('promptAssignments', {})
    if not isinstance(assignments, dict):raise ValueError('模板用途选择需要对象。')
    available = library(state or {}, owner)
    for purpose, selection in assignments.items():
        if purpose not in PURPOSES:raise ValueError('模板用途不存在。')
        if selection == 'builtin':continue
        if not isinstance(selection, dict):raise ValueError('模板选择需要版本。')
        record = available.get(selection.get('templateId'))
        if not record or record['purpose'] != purpose:raise ValueError('所选模板不存在或用途不匹配。')
        version = selection.get('version')
        if type(version) is not int or not 1 <= version <= len(record['versions']):raise ValueError('所选模板版本不存在。')


def protect_versions(before, after):
    """Published bodies are append-only; changing selection is a separate operation."""
    old_owners = {'workspace':before, **{p['id']:p for p in before.get('projects', [])}}
    new_owners = {'workspace':after, **{p['id']:p for p in after.get('projects', [])}}
    for key, owner in new_owners.items():
        for identifier, old in old_owners.get(key, {}).get('promptLibrary', {}).items():
            new = owner.get('promptLibrary', {}).get(identifier)
            if new is None:raise ValueError('请保留模板历史；停用时切回内置模板。')
            if new['purpose'] != old['purpose'] or new['versions'][:len(old['versions'])] != old['versions']:
                raise ValueError('已有模板版本不能覆盖，请另存新版本。')


def custom_selection(state, project, operation, asset_kind=None):
    purposes = [operation + ':' + asset_kind, operation] if asset_kind and operation == 'assets' else [operation]
    for origin, owner in [('project', project), ('workspace', state)]:
        for purpose in purposes:
            selection = owner.get('promptAssignments', {}).get(purpose)
            if selection == 'builtin':return None
            if selection is None:continue
            record = library(state, project).get(selection.get('templateId'))
            if not record or record['purpose'] != purpose:raise ValueError('所选模板已不存在或用途不匹配。')
            number = selection.get('version')
            if type(number) is not int or not 1 <= number <= len(record['versions']):raise ValueError('所选模板版本不存在。')
            return record, record['versions'][number-1], origin
    return None


def restored_assignments(state, project):
    # Freeze the source workspace defaults in the restored project. A project
    # generic asset choice must still outrank source workspace category choices.
    own=project.get('promptAssignments',{})
    selected={**{p:'builtin' for p in PURPOSES if not p.startswith('assets:')},
              **state.get('promptAssignments',{}),**own}
    if 'assets' in own:
        for purpose in PURPOSES:
            if purpose.startswith('assets:') and purpose not in own:selected.pop(purpose,None)
    return deepcopy(selected)


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def load(root, include_presets=True):
    bundle = load_qingyu(root)
    if include_presets:
        bundle['presets'] = [bundle.copy(), load_batch(root)]
        bundle['defaultPresetId'] = DEFAULT_PRESET
        bundle['purposes'] = PURPOSES
    return bundle


def load_qingyu(root):
    source = SOURCE
    path = Path(root) / source
    manifest = json.loads(path.read_text(encoding='utf-8'))
    blocks = []
    for index, module in enumerate(manifest['modules']):
        file = path.parent / module['file']
        if module['index'] != index or file.parent != path.parent or file.suffix != '.md':
            raise ValueError('内部提示词目录无效。')
        blocks.append(file.read_text(encoding='utf-8'))
    return dict(id=QINGYU_PRESET,name=manifest['name'],version=manifest['version'],source=source,
                sourceSha256=hashlib.sha256(path.read_bytes()).hexdigest(),modules=manifest['modules'],blocks=blocks,
                blockSha256=[digest(b) for b in blocks],sha256=digest(json.dumps([manifest,blocks],ensure_ascii=False,sort_keys=True)),
                choices=CHOICES,operationBlocks=dict(novel=0,split=0,assets=[2,3,4,10],memory=5,blocking=8,prompt=1,asset_prompt=12))


def load_batch(root):
    source = 'prompts/' + BATCH_PRESET + '/manifest.json'
    path = Path(root) / source
    manifest = json.loads(path.read_text(encoding='utf-8'))
    blocks = []
    for index, module in enumerate(manifest['modules']):
        file = path.parent / module['file']
        if module['index'] != index or file.parent != path.parent or file.suffix != '.md':
            raise ValueError('提示词目录无效。')
        blocks.append(file.read_text(encoding='utf-8'))
    return dict(id=BATCH_PRESET, name=manifest['name'], version=manifest['version'], source=source,
                sourceSha256=hashlib.sha256(path.read_bytes()).hexdigest(), modules=manifest['modules'], blocks=blocks,
                blockSha256=[digest(b) for b in blocks], sha256=digest(json.dumps([manifest,blocks],ensure_ascii=False,sort_keys=True)),
                choices=BATCH_CHOICES, groups=manifest['groups'], operationBlocks=manifest['operationBlocks'])


def validate_selection(owner, state=None):
    validate_library(owner, state)
    preset = owner.get('promptPreset', DEFAULT_PRESET)
    if not isinstance(preset, str) or preset not in {DEFAULT_PRESET, LEGACY_PRESET, BATCH_PRESET}:
        raise ValueError('提示词模板组不存在。')
    choices = owner.get('promptChoices', {})
    if not isinstance(choices, dict) or any(key not in ALL_CHOICES or type(value) is not int or value not in ALL_CHOICES[key] for key, value in choices.items()):
        raise ValueError('提示词模板选择无效。')


def selected_preset(state, project):
    preset = project.get('promptPreset', state.get('promptPreset', DEFAULT_PRESET))
    # Read old workspaces and backups without rewriting saved content or jobs.
    return DEFAULT_PRESET if preset == LEGACY_PRESET else preset


def resolve(root, operation, state, project, *, asset_kind=None, target=None):
    custom = custom_selection(state, project, operation, asset_kind)
    if custom:
        record, version, origin = custom
        info = dict(origin=origin, presetId='custom', blockIndex=None, sha256=digest(version['body']), sourceKind='user-template')
        metadata = dict(operation=operation, presetId='custom', effectivePresetId='custom',
                        templateId=record['id'], name=record['name'], purpose=record['purpose'],
                        version=version['version'], body=version['body'], source='workspace-data',
                        sha256=info['sha256'], module=info, modules=[info],
                        common=dict(origin='none', sha256=digest(''), blockIndex=None),
                        adapterVersion=ADAPTER_VERSION, nativeOutput=True)
        return '', version['body'], metadata
    preset = selected_preset(state, project)
    if preset not in {DEFAULT_PRESET, LEGACY_PRESET, BATCH_PRESET}:
        raise ValueError('提示词模板组不存在。')
    bundle = load_batch(root) if preset == BATCH_PRESET else load_qingyu(root)
    choices = {**state.get('promptChoices', {}), **project.get('promptChoices', {})}
    index = bundle['operationBlocks'].get(operation, 1)
    if preset != BATCH_PRESET and operation in {'novel', 'split'}:index = choices.get('novel', 0)
    if preset != BATCH_PRESET and operation == 'prompt':index = choices.get('prompt', 1) if (target or {}).get('isH3') else 9
    if preset == BATCH_PRESET and operation == 'prompt' and not (target or {}).get('isH3'):index = 9
    if operation == 'assets' and asset_kind:index = {'character':2, 'scene':3, 'prop':4, 'voice':10}[asset_kind]
    image_index = choices.get('assets', 12)
    if image_index == 2:image_index = 12
    if operation == 'asset_prompt':index = image_index
    indexes = list(index) if isinstance(index, list) else [index]
    # Extraction owns entity identification; image writing owns presentation.
    # Extraction also returns imagePrompt, so it composes the two rule sets.
    # Rewriting one asset never imports extraction/list-output instructions.
    customized = any(preset+':'+str(i) in owner.get('templates', {}) for i in indexes for owner in (project,state))
    if operation == 'assets' and asset_kind != 'voice' and not customized:indexes.append(image_index)
    blocks, infos = [], []
    for number in indexes:
        key = preset + ':' + str(number)
        text, origin = bundle['blocks'][number], 'builtin'
        for name, owner in [('project', project), ('workspace', state)]:
            if key in owner.get('templates', {}):text, origin = owner['templates'][key], name;break
        blocks.append(text)
        infos.append(dict(origin=origin,sha256=digest(text),blockIndex=number,presetId=preset,sourceKind=bundle['modules'][number].get('sourceKind','qingyu-original')))
    metadata = {k:bundle[k] for k in ('version','source','sha256')}
    metadata.update(operation=operation,presetId=preset,effectivePresetId=preset,modules=infos,module=infos[0],
                    common=dict(origin='none',sha256=digest(''),blockIndex=None))
    if customized:metadata.update(nativeOutput=True, adapterVersion=ADAPTER_VERSION)
    common = ''
    if preset == BATCH_PRESET:
        key = preset + ':7'
        common = bundle['blocks'][7]; origin = 'builtin'
        for name, owner in [('project', project), ('workspace', state)]:
            if key in owner.get('templates', {}):common, origin = owner['templates'][key], name;break
        metadata['common'] = dict(origin=origin,sha256=digest(common),blockIndex=7)
        if origin!='builtin':metadata.update(nativeOutput=True,adapterVersion=ADAPTER_VERSION)
    return common, '\n\n'.join(blocks), metadata
