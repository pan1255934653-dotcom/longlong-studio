"""Names used to locate an existing asset, separate from asset-merge identity.

This module never creates assets, chooses media or makes provider calls. Weak
provider aliases remain candidates; only supported names participate in matching.
"""
import workspace_state
import asset_extraction
from copy import deepcopy
import re
import unicodedata

FIELDS = ('scene', 'cast', 'propsText', 'staging', 'characters', 'props', 'source',
          'action', 'dialogue', 'opening', 'ending', 'keyActions')
_LATIN = r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'’\-]+"
_FULL_NAME = re.compile(r'^(' + _LATIN + r')(?:\s+' + _LATIN + r'){1,4}$')
_METADATA = re.compile(
    r'(?:\b(?:primary\s+)?(?:cinematic|film|movie|director|style)\s+reference\s*[:：]|'
    r'\bdirector\s*[:：]|(?:参考导演|导演参考|电影参考|影片参考|影视参考|风格参考)\s*[:：])', re.I)
_STYLE_PROSE = re.compile(r'\b(?:inspired\s+by|in\s+the\s+style\s+of|(?:borrows|draws)\s+from)\s+(?:(?:the\s+)?director\s+)?|(?:参考|借鉴|致敬)(?:导演|影片|电影|作品|风格)', re.I)


def normalized_text(value):
    """NFKC/casefold/space folding with original spans, including expansions."""
    text=[];starts=[];ends=[];buffer='';start=0;space=None
    def emit(chunk,left,right):
        nonlocal space
        for char in unicodedata.normalize('NFKC',chunk).casefold():
            if char.isspace():
                if text:space=(space[0],right) if space else (left,right)
                continue
            if space:
                text.append(' ');starts.append(space[0]);ends.append(space[1]);space=None
            text.append(char);starts.append(left);ends.append(right)
    for index,char in enumerate(value):
        if buffer and (unicodedata.category(char).startswith('M') or unicodedata.normalize('NFKC',buffer+char)!=unicodedata.normalize('NFKC',buffer)+unicodedata.normalize('NFKC',char)):
            buffer+=char
        else:
            if buffer:emit(buffer,start,index)
            buffer=char;start=index
    if buffer:emit(buffer,start,len(value))
    return ''.join(text),starts,ends


def key(value):
    return ' '.join(unicodedata.normalize('NFKC', value or '').casefold().split())


def protected_spans(text):
    """Python character offsets of quoted speech and labelled production notes."""
    spans = [m.span() for m in re.finditer(r'<d>.*?</d>', text, re.S | re.I)]
    # Free-text prompts can contain natural quoted dialogue as well as <d>.
    # Protect speech-introduced quotes, leaving quoted object names usable.
    speech = r'(?:说(?:道)?|问(?:道)?|回答|喊(?:道)?|低语|对白|台词|\b(?:says?|said|asks?|asked|repl(?:ies|ied)|shouts?|whispers?|dialogue)\b)\s*[:：,，]?\s*'
    for opening,closing in [('“','”'),('"','"'),('「','」'),('『','』')]:
        for m in re.finditer(speech+r'('+re.escape(opening)+r'.*?'+re.escape(closing)+r')',text,re.S|re.I):
            spans.append(m.span(1))
    for marker in [*_METADATA.finditer(text), *_STYLE_PROSE.finditer(text)]:
        end = re.search(r'[;；\n。]|\.(?=\s|$)', text[marker.end():])
        spans.append((marker.start(), marker.end() + end.end() if end else len(text)))
    result = []
    for start, end in sorted(spans):
        if result and start <= result[-1][1]: result[-1] = (result[-1][0], max(end, result[-1][1]))
        else: result.append((start, end))
    return result


def _episode_ids(variant):
    values = variant.get('episodeIds', [])
    return [v for v in values if isinstance(v, str) and v] if isinstance(values, list) else []


def matching_names(asset, episode_id=None):
    """Return display/source names, explicit aliases and verified match variants.

    Automatic variants need evidence for the requested episode. Unscoped legacy
    variants remain available only to legacy callers without episode context;
    recover_aliases establishes their scope before current-episode matching.
    Callers still resolve duplicate owners and each occurrence's context. This
    list is deliberately NOT used by asset-merge functions.
    """
    values = [asset.get('name'), asset.get('sourceName'), *asset.get('aliases', [])]
    values += [v.get('name') for v in asset.get('nameVariants', [])
               if isinstance(v, dict) and v.get('status') == 'verified'
               and ((episode_id is None and 'episodeIds' not in v)
                    or (episode_id is not None and episode_id in _episode_ids(v)))]
    result = []; seen = set()
    for name in values:
        if isinstance(name, str) and key(name) and key(name) not in seen:
            result.append(name.strip()); seen.add(key(name))
    return result


def short_names(asset):
    """Candidate given names only; this does not establish an alias by itself."""
    if asset.get('kind') not in {'character', 'voice'}: return []
    result = []
    for name in [asset.get('sourceName'), asset.get('name')]:
        if not isinstance(name, str): continue
        name = unicodedata.normalize('NFKC', name).strip()
        match = _FULL_NAME.fullmatch(name)
        if match and match[1] not in result: result.append(match[1])
    return result


def passages(source):
    for line, text in enumerate(source.get('script', '').splitlines(), 1):
        yield dict(source='script', line=line, quote=text)
    for shot in source.get('shots', []):
        for field in FIELDS:
            text = shot.get(field, '')
            if isinstance(text, list):
                text = '、'.join(x.get('name', '') if isinstance(x, dict) else x for x in text if isinstance(x, (str, dict)))
            if isinstance(text, str):
                for line in text.splitlines():
                    yield dict(source='shot.' + field, shotId=shot.get('id'), quote=line)


def _short_evidence(name, source):
    """Require the short name in a narrative occurrence, not merely its full name."""
    pattern = re.compile(r'(?<![A-Za-zÀ-ÖØ-öø-ÿ0-9_])' + re.escape(name) + r'(?![A-Za-zÀ-ÖØ-öø-ÿ0-9_])', re.I)
    found = []
    for passage in passages(source):
        text = unicodedata.normalize('NFKC', passage['quote'])
        protected = protected_spans(text)
        for match in pattern.finditer(text):
            if any(match.start() < end and match.end() > start for start, end in protected): continue
            # "James Martinez" / "James Mangold" does not prove standalone James.
            if re.match(r'\s+[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ\-]+\b', text[match.end():]): continue
            # A Latin given name glued to Chinese action text is still standalone.
            found.append(deepcopy(passage)); break
        if len(found) == 3: break
    return found


def variants_for(asset, source, candidates=None, *, source_fingerprint=None,
                 episode_id=None, identity_supported=True):
    """Revalidate suggestions against this source; incoming status is not trusted."""
    raw = list(candidates or [])
    raw += [v.get('name') for v in asset.get('nameVariants', []) if isinstance(v, dict)]
    raw += short_names(asset)
    explicit = {key(x) for x in asset.get('aliases', [])}
    primary = {key(asset.get('name')), key(asset.get('sourceName'))} - {''}
    shorts = {key(x) for x in short_names(asset)}
    digest = source_fingerprint or asset_extraction.fingerprint(source)
    result = []; seen = set()
    for name in raw:
        if not isinstance(name, str) or not key(name) or key(name) in primary | seen: continue
        seen.add(key(name)); evidence = _short_evidence(name, source) if key(name) in shorts else []
        verified = key(name) in explicit or (identity_supported and bool(evidence))
        item = dict(name=name.strip(), status='verified' if verified else 'candidate',
                    method='explicit-alias' if key(name) in explicit else 'latin-given-name' if verified else 'unconfirmed',
                    sourceFingerprint=digest)
        if episode_id is not None: item['episodeIds'] = [episode_id] if verified else []
        if evidence:
            item['evidence'] = [dict(e, episodeId=episode_id, sourceFingerprint=digest) for e in evidence] if episode_id else evidence
        result.append(item)
    return result


def _episode_evidence(rows):
    grouped, fingerprints = {}, {}
    for item in rows:
        eid = item.get('episodeId')
        eid = eid if isinstance(eid, str) else None
        fingerprint = item.get('sourceFingerprint')
        if eid not in grouped or fingerprints[eid] != fingerprint:
            grouped[eid] = []; fingerprints[eid] = fingerprint
        if len(grouped[eid]) < 3 and item not in grouped[eid]: grouped[eid].append(deepcopy(item))
    return grouped


def merge_variants(existing, incoming):
    """Keep established evidence; later unconfirmed occurrences cannot demote it."""
    result = deepcopy(existing or [])
    for variant in incoming or []:
        pos = next((i for i, old in enumerate(result) if key(old['name']) == key(variant['name'])), None)
        if pos is None: result.append(deepcopy(variant))
        elif result[pos].get('status') != 'verified' or variant.get('status') == 'verified':
            old = result[pos]
            result[pos] = deepcopy(variant)
            # New extraction without episode metadata cannot broaden a variant
            # already confirmed only in specific episodes into a global alias.
            if old.get('status') == variant.get('status') == 'verified' and ('episodeIds' in old or 'episodeIds' in variant):
                result[pos]['episodeIds'] = list(dict.fromkeys([*_episode_ids(old), *_episode_ids(variant)]))
                # Each edit replaces this episode's evidence, while other
                # episodes keep their latest source and at most three quotes.
                grouped = _episode_evidence(old.get('evidence', []))
                grouped.update(_episode_evidence(variant.get('evidence', [])))
                evidence = [item for rows in grouped.values() for item in rows]
                if evidence: result[pos]['evidence'] = evidence
    return result


def _full_identity_in_source(asset, source):
    """A short-name occurrence alone never establishes episode membership."""
    names = [name for name in (asset.get('name'), asset.get('sourceName'))
             if isinstance(name, str) and _FULL_NAME.fullmatch(unicodedata.normalize('NFKC', name).strip())]
    if not names:return False
    for passage in passages(source):
        text = unicodedata.normalize('NFKC', passage['quote'])
        protected = protected_spans(text)
        for name in names:
            pattern = r'(?<![A-Za-zÀ-ÖØ-öø-ÿ0-9_])' + re.escape(unicodedata.normalize('NFKC', name).strip()) + r'(?![A-Za-zÀ-ÖØ-öø-ÿ0-9_])'
            for match in re.finditer(pattern, text, re.I):
                if not any(match.start() < end and match.end() > start for start, end in protected): return True
    return False


def _episode_identity_scope(project, episode, source):
    eid = workspace_state.episode_id(project, episode)
    if not eid: return None, {a['id'] for a in project.get('assets', [])}
    owner = next((e for e in project.get('episodes', []) if e.get('id') == eid), episode)
    members = set(owner.get('assetIds', []))
    for shot in episode.get('shots', []):
        for row in [shot, *shot.get('internalShots', [])]:
            members.update(x for x in row.get('referenceIds') or [] if isinstance(x, str))
            members.update(b['assetId'] for b in row.get('referenceBindings') or []
                           if isinstance(b, dict) and isinstance(b.get('assetId'), str))
    for asset in project.get('assets', []):
        if asset['id'] in members:continue
        if eid in asset.get('episodeLooks', {}) or _full_identity_in_source(asset, source): members.add(asset['id'])
    return eid, members - set(owner.get('excludedAssetIds', []))


def recover_aliases(project, episode, records=None):
    """Recover match names in memory. No identity, image, alias or shot is replaced.

    records may contain parsed old extraction rows. They attach by exact identity
    only; candidate aliases never decide which existing asset receives a row.
    """
    source = asset_extraction.snapshot(episode)
    eid, members = _episode_identity_scope(project, episode, source)
    digest = asset_extraction.fingerprint(source)
    changed = []
    for asset in project.get('assets', []):
        suggestions = []
        for record in records or []:
            if not isinstance(record, dict) or record.get('kind') != asset.get('kind'): continue
            same = record.get('id') == asset.get('id') if record.get('id') else (
                key(record.get('name')) == key(asset.get('name')) or
                bool(record.get('sourceKey')) and record.get('sourceKey') == asset.get('sourceKey'))
            if same: suggestions += record.get('aliases', [])
        before = asset.get('nameVariants', [])
        established = deepcopy(before)
        if eid and asset['id'] not in members:
            for variant in established:
                if eid not in _episode_ids(variant): continue
                variant['episodeIds'] = [scope for scope in _episode_ids(variant) if scope != eid]
                if not variant['episodeIds']:
                    variant.update(status='candidate', method='unconfirmed')
        after = merge_variants(established, variants_for(asset, source, suggestions, source_fingerprint=digest,
                               episode_id=eid, identity_supported=asset['id'] in members))
        if after != before:
            asset['nameVariants'] = after; changed.append(asset['id'])
    return changed


def pronunciation(text):
    try:
        from pypinyin import lazy_pinyin
        return ''.join(lazy_pinyin(text)).lower()
    except ImportError:
        return text.casefold()


def resolve_asset(name, assets, overrides=None, preferred_kinds=None):
    if overrides and name in overrides:
        chosen = next((a for a in assets if a['id']==overrides[name]),None)
        if chosen:
            return chosen
        raise ValueError(f'素材名称“{name}”的手动映射已失效，请重新绑定。')
    key = name.casefold().strip()
    exact = [a for a in assets if key in [a['name'].casefold(),*[x.casefold() for x in a.get('aliases',[])]]]
    matches = exact or [a for a in assets if pronunciation(name) in [pronunciation(a['name']),*[pronunciation(x) for x in a.get('aliases',[])]]]
    if preferred_kinds:
        preferred=[a for a in matches if a.get('kind') in preferred_kinds]
        if preferred:matches=preferred
    if len(matches)>1:
        raise ValueError(f'素材名称“{name}”对应多个条目，请在本镜手动绑定。')
    return matches[0] if matches else None


def unquantified_name(name):
    """Remove a leading count/classifier, retaining all descriptive qualifiers."""
    return re.sub(r'^(?:[一二两三四五六七八九十百千\d]+|这|那)(?:个|位|名|只|张|台|盏|块|条|把|座|扇|间|件|本|支|枚|辆|艘|套|幅|份|根|双|对|匹|头|颗|瓶|杯|碗|盒|袋|册|栋|幢|面|具)\s*','',name)
