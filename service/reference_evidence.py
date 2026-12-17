"""Frozen inputs and freshness checks for reference alignment and shot relations."""
from copy import deepcopy
import hashlib
import json


FIELDS = ('dialogue','action','opening','ending','framing','source','title','keyActions','sourceContext','scene','cast','propsText','staging')
RELATION_FIELDS = tuple(dict.fromkeys((*FIELDS, 'timeLayer', 'transition', 'duration')))


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def shot_source(shot):
    return dict(id=shot.get('id',''), **{k:deepcopy(shot.get(k, '')) for k in RELATION_FIELDS},
                authoredPrompt=shot.get('prompt','') if shot.get('promptOrigin') not in {'generated','draft'} else '',
                internalShots=[{k:deepcopy(r.get(k, '')) for k in ('id', *RELATION_FIELDS)} for r in shot.get('internalShots', [])])


def shot_fingerprint(shot):
    return digest(shot_source(shot))


def shot_states(shot):
    value=shot.get('assetRelations') or {}
    if not value:return []
    return value.get('states', []) if value.get('shotFingerprint')==shot_fingerprint(shot) else []


def input_fingerprint(shot):
    values={k:shot.get(k,'') for k in (*FIELDS,'prompt','internalShots')}
    values.update({k:shot.get(k,{}) for k in ('assetOverrides','referenceBindingDecisions')})
    return digest(values)


def alignment(shot):
    value=shot.get('referenceAlignment') or {}
    return value if value.get('fingerprint')==input_fingerprint(shot) else {}
