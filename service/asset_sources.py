"""Source-backed asset identities and scene usage, shared by every text preset.

Display names are editable labels. Only verified source names/locations participate
in identity matching; a provider alias is never enough to merge unrelated assets.
"""
import workspace_state
import asset_extraction
from copy import deepcopy
import re

VERSION = 1
INSTRUCTION = ('资产name是便于识别的展示名称；sourceName逐字摘取原文实体称呼，二者分别填写。'
               '名称长度要求只作用于展示名称，不改写sourceName。evidence引用实际出现该实体的原文，'
               '注明script或shot及可用的shotId；地点保留所属建筑/空间，布局、昼夜和天气写入layout，'
               '不把机位、窗帘、灯光当成独立场景。同一实体复用，不能仅凭通用别名合并不同人物或地点。')


def _number(text):
    digits = dict(zip('零〇一二两三四五六七八九', [0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9]))
    if not any(c in '十百千' for c in text):return ''.join(str(digits[c]) for c in text)
    total = part = 0
    for c in text:
        if c in digits: part = digits[c]
        elif c in '十百千': total += (part or 1) * {'十':10, '百':100, '千':1000}[c]; part = 0
    return str(total + part)


def location_key(name):
    import asset_catalog as A
    text = A.name_key(name)
    text = re.sub(r'[零〇一二两三四五六七八九十百千]+(?=层|楼|号|室)', lambda m: _number(m[0]), text)
    text = re.sub(r'^(?:清晨|早晨|早上|白天|夜晚|深夜|傍晚|黄昏|雨夜|日间|夜间)', '', text)
    text = re.sub(r'(?:空场景|场景|参考图|内部|内景|外景)$', '', text)
    return re.sub(r'[\s，,。；;：:的]', '', text)


def scene_names(value):
    """A location header is one entity; the rest of its sentence is description."""
    import asset_catalog as A
    for row in value.splitlines():
        row = re.sub(r'^\s*(?:日|夜|晨|昏|白天|夜晚)\s*[/／]\s*(?:内|外)(?=[\s，,：:]|$)\s*[，,：:]?\s*', '', row)
        row = re.sub(r'^\s*(?:内景|外景|INT\.|EXT\.)\s*[-—:：. ]*', '', row, flags=re.I)
        row = re.sub(r'^\s*(?:清晨|早晨|早上|白天|夜晚|深夜|傍晚|黄昏|雨夜|日间|夜间|日|夜|晨|昏)\s*[，,：:]\s*', '', row)
        head = re.split(r'[，,。；;：:]', row.strip(), maxsplit=1)[0]
        head = re.sub(r'\s*[-—/]\s*(?:日|夜|晨|昏|白天|夜晚|DAY|NIGHT)\s*$', '', head, flags=re.I)
        for name in re.split(r'、|→|->|⇒',head):
            name = name.strip()
            if name and location_key(name) and len(name) <= 80 and name not in {'无','无场景','none'} and not A.is_metadata_label(name):
                yield name


def scene_units(source):
    import asset_catalog as A
    units = []
    def add(text, origin, **position):
        for name in scene_names(text):
            units.append(dict(name=name, key=location_key(name), evidence=dict(source=origin, quote=text, **position)))
    for row in source.get('shots', []):
        value = row.get('scene', '')
        if isinstance(value, str):
            start=len(units);add(value, 'shot.scene', shotId=row.get('id'))
            for unit in units[start:]:
                unit['context']=[dict(source='shot.'+k,shotId=row.get('id'),quote=row[k]) for k in ('action','opening','ending') if isinstance(row.get(k),str)]
    for line, text in enumerate(source.get('script', '').splitlines(), 1):
        for span in A.narrative_spans(text):
            match = re.match(r'^\s*(?:[#*>-]+\s*)?(?:场景|地点|场地)\s*[:：]\s*(.+)', span)
            if match: add(match[1], 'script', line=line)
            elif re.match(r'^\s*(?:内景|外景|INT\.|EXT\.)', span, re.I): add(span, 'script', line=line)
    return units


def _subsequence(needle, text):
    chars = iter(text)
    return bool(needle) and all(any(c == x for x in chars) for c in needle)


def _scene_match(record, units):
    label = location_key(record['name'])
    base = location_key(record.get('sourceName', ''))
    numbers = set(re.findall(r'\d+(?:层|楼|号|室)', label))
    matches = []
    for unit in units:
        key = unit['key']; context = location_key(unit['evidence']['quote'])
        # A different explicit floor/room cannot be rescued by a generic alias.
        if numbers and not numbers <= set(re.findall(r'\d+(?:层|楼|号|室)', context)): continue
        related = _subsequence(label, key) or key in label and (_subsequence(label, context) or
            any(label in location_key(e['quote']) for e in unit.get('context',[])))
        if base and base not in key: continue
        if related: matches.append(unit)
    keys = {u['key'] for u in matches}
    # A short location can have several explicitly qualified uses in one episode.
    if len(keys) > 1:
        exact = [u for u in matches if u['key'] == label]
        if exact: matches = exact; keys = {label}
    return matches if len(keys) == 1 else []


def _locate(evidence, source, base):
    """Offsets are computed from the frozen source, never accepted from the model."""
    rows = {r.get('id'):r for r in source.get('shots', [])}
    result = []
    for e in evidence:
        e = {k:v for k,v in e.items() if k != 'sourceLine'}
        if e['source'] == 'script': text = source.get('script', '')
        else:
            value = rows.get(e.get('shotId'), {}).get(e['source'].removeprefix('shot.'), '')
            text = value if isinstance(value, str) else ''
        quote = e['quote']; start = text.find(quote)
        if e['source']=='script' and isinstance(e.get('line'),int):
            lines=text.splitlines(keepends=True); line=e['line']-1
            if 0<=line<len(lines) and quote in lines[line]:start=sum(map(len,lines[:line]))+lines[line].find(quote)
        if start >= 0: e.update(start=start, end=start+len(quote))
        e['sourceName'] = base
        if e not in result: result.append(e)
    return result[:5]


def review(records, source, selected_kind=None):
    import asset_catalog as A
    A.kind_filter(selected_kind)
    if not isinstance(records, list): raise ValueError('提取结果需要assets数组，模型正文仍保留。')
    units = scene_units(source)
    accepted, rejected, pending = [], [], []
    for index, raw in enumerate(records):
        # The old validator remains the baseline for names, types, role mappings
        # and independently evidenced aliases. Provider provenance is replaced.
        record = A.normalize_record({k:v for k,v in raw.items() if k not in {'evidence','sourceKey'}} if isinstance(raw,dict) else raw, selected_kind)
        if record is None:
            rejected.append(dict(index=index, name=raw.get('name','') if isinstance(raw,dict) else '', reason='非资产条目或类型不正确'))
            continue
        base = record.get('sourceName') or record['name']
        import asset_identity
        bare=asset_identity.unquantified_name(base)
        roots={base,bare}-{''}
        variant = record['kind'] in {'character','prop'} and any(re.fullmatch(re.escape(root)+r'[（(][^()（）]+[)）]',record['name']) for root in roots)
        # A foreign primary identity must not become valid by supplying another
        # person's name as sourceName (or as an alias).
        if record['kind'] in {'character','voice'} and not any(root in record['name'] for root in roots):
            pending.append(dict(index=index, name=record['name'], kind=record['kind'], reason='展示名称与原文身份不同，请核对对应人物', candidate=record))
            continue
        checked = A.review_extraction([{**record, 'name':base}], source, selected_kind, evidence_limit=None, split_metadata=True, identity_aliases=True)
        verified = checked['assets'][0] if checked['assets'] else None
        matched = _scene_match(record, [u for u in units if u['evidence']['source']=='shot.scene']) if record['kind'] == 'scene' else []
        if record['kind'] == 'scene' and matched:
            base = matched[0]['name']
            evidence = [u['evidence'] for u in matched]
            evidence += [e for u in matched for e in u.get('context',[]) if location_key(record['name']) in location_key(e['quote'])]
            record['sourceKey'] = matched[0]['key']
            record['aliases'] = []
        elif verified:
            if record['kind']=='scene' and record['name'] not in roots and any(u['evidence']['source']=='shot.scene' for u in units):
                # A verified generic noun cannot rescue a contradicted company,
                # floor or room in the display label. Keep it for human review.
                pending.append(dict(index=index,name=record['name'],kind=record['kind'],reason='地点名称与当前分镜未唯一对应，请核对所属空间',candidate=record)); continue
            # A generic scene name matching several spaces is not a unique asset.
            if record['kind']=='scene' and len({u['key'] for u in units if location_key(base) in u['key']}) > 1:
                pending.append(dict(index=index,name=record['name'],kind=record['kind'],reason='原文有多个同名空间，请选择对应地点',candidate=record)); continue
            if record['name'] not in roots and not variant and record['kind'] not in {'scene','prop','voice'}:
                pending.append(dict(index=index,name=record['name'],kind=record['kind'],reason='请核对人物展示名称与原文称呼',candidate=record)); continue
            if record['kind'] in {'scene','prop'} and record['name'] not in roots and location_key(base) not in location_key(record['name']):
                pending.append(dict(index=index,name=record['name'],kind=record['kind'],reason='展示名称缺少原文实体，请核对',candidate=record)); continue
            evidence = verified['evidence']
            record['aliases'] = [] if variant else verified['aliases']
            if record['kind']=='voice':record['aliases']=list(dict.fromkeys([base,*record['aliases']]))
            if variant:
                citations = [e.get('quote','') for e in raw.get('evidence',[]) if isinstance(e,dict)]
                evidence = [e for e in evidence if any(q and q in e.get('sourceLine',e['quote']) and base in q for q in citations)]
                if not evidence:
                    pending.append(dict(index=index,name=record['name'],kind=record['kind'],reason='此版本缺少对应原文，请核对',candidate=record)); continue
            base = verified['name']
            record['sourceKey'] = location_key(base) if record['kind']=='scene' else A.name_key(record['name'] if variant else base)
        else:
            reason = checked['rejected'][0]['reason'] if checked['rejected'] else '尚未找到对应原文'
            if '类型' in reason or '对应多个人物' in reason or A.is_metadata_label(record['name']):
                rejected.append(dict(index=index,name=record['name'],kind=record['kind'],reason=reason))
            else: pending.append(dict(index=index,name=record['name'],kind=record['kind'],reason='名称未能对应原文，请核对或忽略',candidate=record))
            continue
        record['sourceName'] = base
        import asset_identity as I
        variants = I.variants_for(record, source, raw.get('aliases', []))
        if variants: record['nameVariants'] = variants
        record['evidence'] = _locate(evidence, source, base)
        # Canonical roles can replace generic labels; ordinary display names stay.
        if verified and not variant and verified['name'] != (raw.get('sourceName') or raw['name']): record['name'] = verified['name']
        accepted.append(record)
    coverage = A.review_extraction([], source, selected_kind, split_metadata=True, identity_aliases=True)['uncovered']
    coverage = [x for x in coverage if x['kind'] != 'scene' and not re.fullmatch(r'第[零〇一二三四五六七八九十百\d]+条',x['name'])]
    coverage += [dict(name=u['name'],kind='scene') for u in units if not selected_kind or selected_kind=='scene']
    found = {(a['kind'], k) for a in accepted for k in [A.name_key(a['name']), A.name_key(a['sourceName']), *A.names(a)]}
    scene_keys = {a['sourceKey'] for a in accepted if a['kind']=='scene'}
    uncovered = []
    for x in coverage:
        if (x['kind'],A.name_key(x['name'])) in found or x['kind']=='scene' and location_key(x['name']) in scene_keys: continue
        if x not in uncovered: uncovered.append(x)
    return dict(assets=accepted,rejected=rejected,needsReview=pending,uncovered=uncovered,
                sourceFingerprint=asset_extraction.fingerprint(source),resolutionVersion=VERSION)


def match_assets(assets, candidate):
    """Scene keys keep generic aliases from collapsing distinct locations."""
    import asset_catalog as A
    same = [a for a in assets if a.get('kind') == candidate['kind']]
    key = candidate.get('sourceKey')
    if key:
        def legacy_scene_identity(a):
            # Old extraction evidence can establish the identity even when its
            # display label was edited. Do not reinterpret an existing key.
            units=[]
            for e in a.get('evidence',[]):
                if e.get('source')=='shot.scene':
                    units.extend(dict(name=n,key=location_key(n),evidence=e) for n in scene_names(e.get('quote','')))
            matched=_scene_match(a,units)
            return matched[0]['key'] if matched else None
        legacy={id(a):legacy_scene_identity(a) for a in same if candidate['kind']=='scene' and not a.get('sourceKey')}
        matches = [a for a in same if (a.get('sourceKey') or legacy.get(id(a)) or (location_key(a['name']) if a['kind']=='scene' else A.name_key(a['name']))) == key]
        if matches: return matches
        if candidate['kind']=='scene':
            # Retain exact-name legacy assets (and their images) unless their
            # original evidence establishes a different location. Generic
            # provider aliases still never participate in scene merging.
            return [a for a in same if not a.get('sourceKey') and not legacy.get(id(a)) and A.name_key(a['name'])==A.name_key(candidate['name'])]
    exact = [a for a in same if A.name_key(a['name']) == A.name_key(candidate['name'])]
    return exact or [a for a in same if (A.names(a)-A.GENERIC_ROLES) & (A.names(candidate)-A.GENERIC_ROLES)]


def review_library(report, assets, indices=None):
    result=deepcopy(report);accepted=[]
    for position,candidate in enumerate(result['assets']):
        if len(match_assets(assets,candidate))>1:
            item=dict(name=candidate['name'],kind=candidate['kind'],
                reason='已有多个同类资产与此名称对应，请选择要关联的一项',candidate=candidate)
            if indices is not None:item['index']=indices[position]
            result.setdefault('needsReview',[]).append(item)
        else:accepted.append(candidate)
    result['assets']=accepted
    return result


def scene_usage(project, episode):
    """Current plan usage is derived, so editing/switching plans cannot leave stale links."""
    eid=workspace_state.episode_id(project,episode)
    owner=next((e for e in project.get('episodes',[]) if e['id']==eid),episode)
    source = asset_extraction.snapshot(episode)
    units = scene_units(source)
    units_by_shot={}
    for unit in units:units_by_shot.setdefault(unit['evidence'].get('shotId'),[]).append(unit)
    scenes=[a for a in project.get('assets',[]) if a.get('kind')=='scene' and a['id'] not in owner.get('excludedAssetIds',[])]
    by_key={}
    for a in scenes:
        keys={a.get('sourceKey') or location_key(a['name'])}
        if not a.get('sourceKey'):keys.update(u['key'] for u in _scene_match(dict(name=a['name']),units))
        for key in keys:by_key.setdefault(key,[]).append(a)
    usage = []
    for shot in episode.get('shots', []):
        ids = {r.get('id') for r in [shot,*shot.get('internalShots',[])]}
        local = [u for identifier in ids for u in units_by_shot.get(identifier,[])]
        keys = set()
        for unit in local:
            if unit['key'] in keys: continue
            keys.add(unit['key'])
            matching = by_key.get(unit['key'],[])
            linked=owner.get('sceneAssetLinks',{}).get(unit['key'])
            chosen=next((a for a in scenes if a['id']==linked),None)
            if chosen:matching=[chosen]
            # Existing image/asset selections are the user's explicit choice.
            bound=set(shot.get('referenceIds') or [])|{b.get('assetId') for b in shot.get('referenceBindings',[]) if isinstance(b,dict)}
            selected=[a for a in scenes if a['id'] in bound]
            eligible=[a for a in selected if a in matching or len({u['key'] for u in local})==1]
            if len(eligible)==1:matching=eligible
            usage.append(dict(shotId=shot.get('id'),shotTitle=shot.get('title',''),name=unit['name'],kind='scene',
                              assetIds=[a['id'] for a in matching],status='linked' if len(matching)==1 else 'ambiguous' if matching else 'missing'))
    return usage
