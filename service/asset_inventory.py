"""Build the episode asset inventory from its scoped library, shots and media records."""
import re

import asset_scope
import asset_sources
import workspace_state
from asset_catalog import VISUAL_KINDS, asset_name_index, clean_name, explicit_names, kind_filter, list_names, name_key


TEXT_FIELDS = ('title', 'source', 'action', 'dialogue', 'opening', 'ending', 'framing', 'sound', 'prompt', 'blockingPrompt', 'notes', 'keyActions')


def episode_inventory(project, episode, media_lookup, selected_kind=None):
    kind_filter(selected_kind, VISUAL_KINDS)
    project=asset_scope.project_view(project,workspace_state.episode_id(project,episode))
    scene_usage=asset_sources.scene_usage(project,episode)
    all_by_id = {a['id']: a for a in project['assets']}
    assets = [a for a in project['assets'] if a.get('kind') in VISUAL_KINDS]
    by_id = {a['id']: a for a in assets}
    by_name, known_pattern = asset_name_index(assets)
    missing = {}; mentioned = {}; ambiguous = {}; unclassified = {}

    def evidence_for(source, text, line=None, shot_id=None):
        return dict(source=source, text=text[:180], **({'line':line} if line else {}), **({'shotId':shot_id} if shot_id else {}))

    def add_evidence(entry, evidence):
        if evidence not in entry['evidence'] and len(entry['evidence']) < 5:
            entry['evidence'].append(evidence)

    def add(name, kind, evidence, identifier=None):
        if kind is not None and (not isinstance(kind,str) or kind not in VISUAL_KINDS): return
        identifier = identifier if isinstance(identifier,str) else None
        if not name and not identifier: return
        if selected_kind and kind and kind != selected_kind: return
        matches = [by_id[identifier]] if identifier in by_id else [a for a in by_name.get(name_key(name), []) if not kind or a['kind'] == kind]
        if not identifier and (kind=='scene' or matches and all(a['kind']=='scene' for a in matches)):
            grounded=asset_sources.match_assets(assets,dict(name=name,kind='scene',sourceKey=asset_sources.location_key(name)))
            used={identifier for u in scene_usage if (not evidence.get('shotId') or u['shotId']==evidence['shotId']) and asset_sources.location_key(u['name'])==asset_sources.location_key(name) for identifier in u['assetIds']}
            if used:grounded=[a for a in assets if a['id'] in used]
            matches=grounded
        if selected_kind: matches = [a for a in matches if a['kind'] == selected_kind]
        if len(matches) == 1:
            asset = matches[0]
            if selected_kind and asset['kind'] != selected_kind: return
            entry = mentioned.setdefault(asset['id'], dict(asset=asset, evidence=[]))
        elif len(matches) > 1:
            key = (name_key(name), kind)
            entry = ambiguous.setdefault(key, dict(name=name, kind=kind, assetIds=[a['id'] for a in matches], evidence=[]))
        elif kind:
            key = (kind, name_key(name))
            entry = missing.setdefault(key, dict(name=name, kind=kind, evidence=[]))
        else:
            key = (name_key(name), identifier)
            entry = unclassified.setdefault(key, dict(name=name or None, assetId=identifier, evidence=[]))
        add_evidence(entry, evidence)

    def scan(text, source, shot_id=None):
        if not isinstance(text, str): return
        for line, original in enumerate(text.splitlines(), 1):
            evidence = evidence_for(source, original.strip(), line, shot_id)
            explicit = list(explicit_names(original, source in {'script', 'shot.source', 'shot.dialogue'}))
            typed_names = {name_key(name) for name, kind in explicit}
            for name, kind in explicit:
                if kind=='scene':
                    for scene in asset_sources.scene_names(name):add(scene,kind,evidence)
                else:add(name,kind,evidence)
            normalized = name_key(original)
            if known_pattern:
                for match in known_pattern.finditer(normalized):
                    if match[0] not in typed_names:
                        add(match[0], None, evidence)
            for match in re.finditer(r'@([^\s@,，。!?！？:：;；]+)', original):
                name = clean_name(match[1])
                if name and name_key(name) not in typed_names: add(name, None, evidence)

    def structured(owner, source, shot_id=None):
        for field, kind in (('characters','character'), ('scenes','scene'), ('scene','scene'), ('props','prop'), ('assets',None)):
            values = owner.get(field, [])
            if isinstance(values, str): values = list(asset_sources.scene_names(values) if kind=='scene' else list_names(values))
            if isinstance(values, dict): values = [values]
            if not isinstance(values, list): continue
            for value in values:
                name = clean_name(value.get('name') if isinstance(value,dict) else value)
                actual_kind = value.get('kind', kind) if isinstance(value,dict) else kind
                if name: add(name, actual_kind, evidence_for(source+'.'+field, name, shot_id=shot_id))

    for identifier in asset_scope.members(project,episode):
        asset=all_by_id.get(identifier)
        if asset:add(asset['name'],asset['kind'],evidence_for('episode.assets',asset['name']),identifier)
    scan(episode.get('script',''), 'script')
    for shot in episode.get('shots', []):
        shot_id = shot['id']
        for field in TEXT_FIELDS:
            value = shot.get(field, '')
            if isinstance(value,list): value = '\n'.join(x for x in value if isinstance(x,str))
            scan(value, 'shot.'+field, shot_id)
        structured(shot, 'shot', shot_id)
        for identifier in shot.get('referenceIds', []) or []:
            if isinstance(identifier,str):
                asset = all_by_id.get(identifier)
                add(asset['name'] if asset else '', asset['kind'] if asset else None,
                    evidence_for('shot.referenceIds', identifier, shot_id=shot_id), identifier)
        for binding in shot.get('referenceBindings', []) or []:
            if not isinstance(binding,dict): continue
            identifier = binding.get('assetId')
            identifier = identifier if isinstance(identifier,str) else None
            asset = all_by_id.get(identifier)
            name = asset['name'] if asset else clean_name(binding.get('name'))
            if name or identifier:
                add(name, asset['kind'] if asset else binding.get('kind'), evidence_for('shot.referenceBindings', name, shot_id=shot_id), identifier)
    # A later typed mention can resolve an earlier bare @name within this episode.
    for key, entry in list(unclassified.items()):
        typed = [m for (kind, name), m in missing.items() if name == name_key(entry['name'])]
        if len(typed) == 1:
            for evidence in entry['evidence']: add_evidence(typed[0], evidence)
            del unclassified[key]
    missing_references = []
    for entry in mentioned.values():
        asset = entry['asset']; media_id = asset.get('mediaId'); reason = None
        if not media_id:
            reason = 'no_reference'
        else:
            try: media = media_lookup(media_id)
            except ValueError: reason = 'missing_media'
            else:
                if not media.get('mime','').startswith('image/'): reason = 'not_image'
        if reason:
            missing_references.append(dict(assetId=asset['id'], name=asset['name'], kind=asset['kind'], mediaId=media_id,
                needsReference=asset.get('needsReference', True), reason=reason, evidence=entry['evidence']))
    result = dict(method='rules-v2', exhaustive=False, sceneUsage=scene_usage, missingAssets=list(missing.values()), missingReferences=missing_references,
                  ambiguousMentions=list(ambiguous.values()), unclassifiedMentions=list(unclassified.values()))
    result['counts'] = {key:len(result[key]) for key in ('missingAssets','missingReferences','ambiguousMentions','unclassifiedMentions')}
    return result
