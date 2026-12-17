"""Frozen screenplay evidence used for asset extraction and identity recovery."""
from copy import deepcopy
import hashlib
import json

SOURCE_FIELDS = ('scene', 'characters', 'props', 'source', 'action', 'dialogue', 'opening', 'ending', 'keyActions', 'cast', 'propsText', 'staging')


def snapshot(ep):
    """Freeze only the current screenplay and adopted plan, including internal shots."""
    rows = []
    for shot in ep.get('shots', []):
        for row in [shot, *shot.get('internalShots', [])]:
            rows.append({key:deepcopy(row[key]) for key in ('id', *SOURCE_FIELDS) if key in row})
    return dict(script=ep.get('script',''), shots=rows)


def fingerprint(source):
    return hashlib.sha256(json.dumps(source, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
