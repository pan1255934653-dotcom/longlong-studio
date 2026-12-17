"""Project-wide voice ownership; delivery modes never create a new speaker."""
import script_dialogue
from copy import deepcopy
import re
import unicodedata
from uuid import uuid5, NAMESPACE_URL

NARRATORS = {'旁白', '旁白声音', '全篇旁白', '叙述旁白', 'narrator', 'narration'}
MODES = {'dialogue', 'inner', 'offscreen', 'narration'}
EFFECTS = {'light': dict(delayMs=85, decay=.16), 'soft': dict(delayMs=65, decay=.10), 'none': None}


def label(value):
    """Only strip delivery markers, retaining actual character/version names."""
    name = unicodedata.normalize('NFKC', value or '').strip()
    if name.casefold() in NARRATORS: return '旁白', 'narration'
    mode = 'dialogue'
    if re.search(r'内心|心声|心里|独白|\(旁白\)', name): mode = 'inner'
    elif re.search(r'画外|出画|镜外|(?:\s|(?<=[\u3400-\u9fff])|\()VO(?:\)|\s|$)', name, re.I): mode = 'offscreen'
    elif re.search(r'(?:\s|(?<=[\u3400-\u9fff])|\()OS(?:\)|\s|$)', name, re.I): mode = 'inner'
    name = re.sub(r'\((?:OS|VO|内心[^)]*|心声|画外[^)]*|独白|旁白)\)', '', name, flags=re.I).strip()
    name = re.sub(r'\((?!(?:童年|少年|青年|成年|老年|幼年|幼童)\))[^)]*\)', '', name).strip()
    for _ in range(3):
        previous = name
        name = re.sub(r'(?:声音|音色|配音)$', '', name).strip()
        if name.casefold() in NARRATORS: return '旁白', 'narration'
        marker = re.search(r'(?:\s|(?<=[\u3400-\u9fff]))(OS|VO)$', name, re.I)
        if marker:
            if mode == 'dialogue': mode = 'inner' if marker[1].upper() == 'OS' else 'offscreen'
            name = name[:marker.start()].strip()
        for suffix in ('内心独白', '内心旁白', '内心声', '心声', '画外音', '画外对白', '旁白'):
            if name.endswith(suffix) and name != suffix:
                if mode == 'dialogue': mode = 'offscreen' if suffix.startswith('画外') else 'inner'
                name = name[:-len(suffix)].strip(); break
        if name == previous: break
    if name.casefold() in NARRATORS: return '旁白', 'narration'
    return name, mode


def key(value): return label(value)[0].casefold()


def identity_key(value): return unicodedata.normalize('NFKC', value or '').strip().casefold()


def owner(project, asset):
    assets = {a['id']: a for a in project.get('assets', [])}
    seen = set()
    while asset and asset.get('voiceOwnerId') in assets and asset['id'] not in seen:
        seen.add(asset['id']); asset = assets[asset['voiceOwnerId']]
    return asset


def normalize(project):
    """Keep legacy records/IDs for frozen references; one active owner per voice."""
    assets = project.get('assets', [])
    characters = [a for a in assets if a.get('kind') == 'character']
    voices = [a for a in assets if a.get('kind') == 'voice']
    by_id = {a['id']: a for a in assets}
    groups = {}
    for voice in voices: groups.setdefault(key(voice['name']), []).append(voice)
    for name, records in groups.items():
        record_ids = {r['id'] for r in records}
        bound = {r['id']: owner(project, r) for r in records if r.get('voiceOwnerId') in by_id and owner(project, r)['id'] != r['id']}
        bound_owners = {a['id']: a for a in bound.values()}
        for voice in records:
            mode = label(voice['name'])[1]
            if mode in {'inner', 'offscreen'}: voice['legacySpeechMode'] = mode
        if name != '旁白' and len(bound_owners) > 1 and len(bound) == len(records): continue
        exact = [a for a in characters if identity_key(a['name']) == name]
        matches = exact or [a for a in characters if any(identity_key(x) == name for x in a.get('aliases', []))]
        explicit = [a for a in characters if a.get('voiceAssetId') in {r['id'] for r in records}]
        if name == '旁白':
            selected = by_id.get(project.get('narratorVoiceId'))
            primary = selected if selected and selected.get('kind') in {'character', 'voice'} else None
        else: primary = next(iter(bound_owners.values())) if len(bound_owners) == 1 else None
        if primary is None and len(explicit or matches) == 1: primary = (explicit or matches)[0]
        if primary is None:
            normal = [a for a in records if a['id'] not in bound and label(a['name'])[1] not in {'inner', 'offscreen'}]
            if normal:
                primary = next((a for a in normal if a.get('mediaId')), normal[0])
            else:
                # An old OS sample is historical evidence, not the normal voice.
                aid = uuid5(NAMESPACE_URL, 'longlong:voice:'+project['id']+':'+name).hex
                primary = by_id.get(aid)
                if primary is None:
                    primary = dict(id=aid, kind='voice', name=label(records[0]['name'])[0], aliases=[], versions=[], mediaId=None,
                                   voice=records[0].get('voice', ''), description='全篇共用的基础音色')
                    assets.append(primary); by_id[aid] = primary
        for voice in records:
            # Once established, ownership survives a display-name edit. Only
            # narrator aliases follow the project's explicit narrator choice.
            if name != '旁白' and voice['id'] in bound: continue
            if voice['id'] != primary['id']: voice['voiceOwnerId'] = primary['id']
            else: voice.pop('voiceOwnerId', None)
        if primary.get('kind') == 'voice' and primary['id'] in record_ids:
            display = '全篇旁白' if name == '旁白' else label(primary['name'])[0]
            if primary['name'] != display:
                primary['aliases'] = list(dict.fromkeys([*primary.get('aliases', []), primary['name']]))
                primary['name'] = display
        if name == '旁白': project['narratorVoiceId'] = primary['id']
    project.setdefault('innerVoiceEffectPreset', 'light')
    project['voiceIdentityVersion'] = 1
    # Membership is a reference to the owner, not a reason to clone its sound.
    for episode in project.get('episodes', []):
        ids = episode.get('assetIds', [])
        if 'assetIds' in episode:
            episode['assetIds'] = list(dict.fromkeys([*ids, *(owner(project, by_id[i])['id'] for i in ids if i in by_id)]))
    return project


def resolve(project, name, overrides=None):
    base, mode = label(name)
    assets = project.get('assets', [])
    override = (overrides or {}).get(name, (overrides or {}).get(base))
    if override:
        found = next((a for a in assets if a['id'] == override), None)
        if not found: raise ValueError('声音归属已移除，请重新选择。')
        return owner(project, found), mode
    if mode == 'narration' and project.get('narratorVoiceId'):
        found = next((a for a in assets if a['id'] == project['narratorVoiceId']), None)
        if found: return owner(project, found), mode
    exact = [a for a in assets if a.get('kind') == 'character' and identity_key(a['name']) == base.casefold()]
    import asset_identity as I
    character_aliases = [a for a in assets if a.get('kind') == 'character' and any(key(x) == base.casefold() for x in I.matching_names(a,project.get('activeEpisodeId')))]
    candidates = exact or character_aliases or [a for a in assets if a.get('kind') in {'character','voice'} and
                           (key(a['name']) == base.casefold() or any(key(x) == base.casefold() for x in a.get('aliases', [])))]
    owners = {owner(project, a)['id']: owner(project, a) for a in candidates}
    if len(owners) > 1: raise ValueError('声音“'+base+'”对应多个人物，请核对归属。')
    return next(iter(owners.values()), None), mode


def turns(project, text, overrides=None):

    result = []
    for index, line in enumerate(script_dialogue.dialogue_lines(text), 1):
        match = re.match(r'^\s*([^：:]+)[：:]\s*(.*)$', line, re.S)
        who, words = (match[1].strip(), match[2].strip()) if match else ('', line.strip())
        asset, mode = resolve(project, who, overrides) if who else (None, 'dialogue')
        result.append(dict(id='L'+str(index).zfill(3), label=who, text=words,
                           speakerId=asset['id'] if asset else None, speaker=asset['name'] if asset else label(who)[0],
                           speechMode=mode))
    return result


def effect(project):
    preset = project.get('innerVoiceEffectPreset', 'light')
    return dict(preset=preset, **deepcopy(EFFECTS[preset])) if EFFECTS.get(preset) else None


def validate(project):
    if project.get('innerVoiceEffectPreset', 'light') not in EFFECTS: raise ValueError('请选择有效的全篇内心声效果。')
    assets = {a['id']: a for a in project.get('assets', [])}
    narrator = project.get('narratorVoiceId')
    if narrator and (narrator not in assets or assets[narrator].get('kind') not in {'character','voice'}):
        raise ValueError('全篇旁白的声音归属不存在。')
    for asset in assets.values():
        seen = set(); current = asset
        while current.get('voiceOwnerId'):
            target = current['voiceOwnerId']
            if target not in assets or assets[target].get('kind') not in {'character','voice'}: raise ValueError('声音归属不存在。')
            if target in seen or target == asset['id']: raise ValueError('声音归属不能循环引用。')
            seen.add(target); current = assets[target]


def restore_character_merges(project, source_ids):
    """Explicit repair only: recover selected characters from merge receipts.

    Startup never invokes this. Callers choose the exact source IDs after
    checking the script; ordinary user-authored merges remain untouched.
    """
    restored = []
    for source_id in source_ids:
        if any(a['id'] == source_id for a in project.get('assets', [])): continue
        entry = next((r for r in project.get('recycleBin', []) if r.get('kind') == 'asset' and
                      r.get('payload', {}).get('id') == source_id and r.get('mergedInto')), None)
        if not entry or entry['payload'].get('kind') != 'character': raise ValueError('缺少所选人物的合并前资料。')
        source = deepcopy(entry['payload'])
        target = next((a for a in project['assets'] if a['id'] == entry['mergedInto']), None)
        if not target: raise ValueError('原合并目标不存在。')
        names = {source['name'], *source.get('aliases', [])}
        receipts = [r for r in target.get('mergeHistory', []) if r.get('from') == source_id]
        if not receipts: raise ValueError('缺少所选人物的合并记录。')
        old_voice = target.get('audioId')
        source_audio = {source.get(k) for k in ('audioId','voiceMediaId','audioMediaId')} - {None}
        source_audio.update(v['mediaId'] for v in source.get('voiceVersions', []) if v.get('mediaId'))
        for receipt in reversed(receipts):
            replaced = receipt.get('replacedVoice') or {}
            if target.get('audioId') in source_audio and replaced.get('key') in {'audioId','voiceMediaId','audioMediaId'}:
                target['audioId'] = replaced['value']
        target['aliases'] = [n for n in target.get('aliases', []) if n not in names]
        target['voiceVersions'] = [v for v in target.get('voiceVersions', []) if v.get('mediaId') not in source_audio]
        own_version = next((v for v in target['voiceVersions'] if v.get('mediaId') == target.get('audioId')), None)
        if own_version and own_version.get('voiceDescription'): target['voice'] = own_version['voiceDescription']
        image_ids = {v['id'] for v in source.get('versions', [])}
        target['versions'] = [v for v in target.get('versions', []) if v['id'] not in image_ids or v.get('mediaId') == target.get('mediaId')]
        project['assets'].append(source)
        # This explicit undo also repairs links inferred while the source name
        # was still an alias of the merged target. Normal startup stays stable.
        source_names = {identity_key(n) for n in names}
        for voice in project['assets']:
            if voice.get('kind') == 'voice' and key(voice['name']) in source_names and owner(project, voice)['id'] == target['id']:
                voice['voiceOwnerId'] = source_id
        entry['restoredAsSeparateCharacter'] = True
        project.setdefault('voiceRepairHistory', []).append(dict(sourceId=source_id,targetId=target['id'],previousVoice=old_voice,
                                                                restoredVoice=target.get('audioId'),removedAliases=sorted(names)))
        restored.append(source_id)
    normalize(project)
    return restored
