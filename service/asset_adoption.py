"""Apply reviewed extraction records to the project library while preserving user edits."""
from copy import deepcopy
from uuid import uuid4

import asset_identity
import asset_sources
import voice_identity
from asset_catalog import DETAILS, VISUAL_KINDS, image_prompt, is_empty, kind_filter, name_key, names, normalize_record


def merge_extracted(assets, records, job_id, selected_kind=None):
    """Return a new library; validate everything before callers commit any change."""
    kind_filter(selected_kind)
    if not isinstance(records, list):
        raise ValueError('提取结果需要assets数组，模型正文仍保留。')
    incoming = [normalize_record(record, selected_kind) for record in records]
    library = deepcopy(assets)
    report = dict(createdIds=[], mergedIds=[], skipped=0)
    for candidate in incoming:
        if candidate is None:
            report['skipped'] += 1
            continue
        if candidate['kind'] == 'voice':
            original_name = candidate['name']
            candidate['name'], mode = voice_identity.label(original_name)
            # Voice descriptions belong to the speaker; they must never replace
            # the character's appearance/description or introduce OS aliases.
            speaker, _ = voice_identity.resolve(dict(assets=library), candidate['name'])
            if speaker:
                if not speaker.get('voice'):
                    speaker['voice'] = candidate.get('voice') or candidate.get('description', '')
                speaker.setdefault('voiceDefinition', deepcopy(candidate))
                report['mergedIds'].append(speaker['id'])
                continue
            candidate['aliases'] = list(dict.fromkeys([*candidate['aliases'], original_name]))
        same_kind = [a for a in library if a.get('kind') == candidate['kind']]
        exact = [a for a in same_kind if name_key(a['name']) == name_key(candidate['name'])]
        matches = asset_sources.match_assets(library, candidate)
        if len(matches) > 1 and not exact:
            raise ValueError('资产“' + candidate['name'] + '”的别名对应多个同类资产，请消除歧义后采用；模型正文仍保留。')
        if not matches:
            created = dict(candidate, id=uuid4().hex, mediaId=None, versions=[], generatedFrom=job_id)
            created.setdefault('description', '')
            library.append(created); report['createdIds'].append(created['id'])
            continue
        # Legacy duplicates remain separate: don't rewrite references or user records.
        existing = matches[0]
        seen = names(existing)
        for alias in [candidate['name'], *candidate['aliases']]:
            if name_key(alias) not in seen:
                existing.setdefault('aliases', []).append(alias)
                seen.add(name_key(alias))
        if candidate.get('nameVariants'):
            existing['nameVariants'] = asset_identity.merge_variants(existing.get('nameVariants'), candidate['nameVariants'])
        for field in DETAILS:
            if is_empty(existing.get(field)) and field in candidate:
                existing[field] = deepcopy(candidate[field])
        if existing['id'] not in report['mergedIds']:
            report['mergedIds'].append(existing['id'])
    return library, report


def fill_extracted_prompts(project, assets, report, previous, job_id, *, fallback=True):
    affected = set(report['createdIds'] + report['mergedIds'])
    old = {a['id']: a for a in previous}
    for asset in assets:
        if asset['id'] not in affected or asset.get('kind') not in VISUAL_KINDS:
            continue
        if not is_empty(old.get(asset['id'], {}).get('imagePrompt')):
            continue
        generated = not is_empty(asset.get('imagePrompt'))
        if not generated and not fallback:continue
        asset['imagePrompt'] = image_prompt(project, asset)
        asset['imagePromptOrigin'] = 'extracted' if generated else 'basic'
        if generated:
            asset['imagePromptJobId'] = job_id
