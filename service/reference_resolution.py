"""Resolve shot uses independently from display labels and media availability."""
import re
from reference_evidence import FIELDS, alignment, shot_states
import asset_catalog as A
import asset_identity as I

TYPED = {'scene': {'scene'}, 'cast': {'character'}, 'propsText': {'prop'}}
OFFSCREEN = r'画外|内心|旁白|不出镜|不入镜|off[- ]?screen|voice[- ]?over|\b[OV]\.?(?:S|O)\.?\b'
# Names in staging notes can describe continuity before/after this shot. Action
# fields still describe visible entrances/exits and must retain those actors.
CONTEXT_FIELDS = {'staging', 'sourceContext', 'framing'}
SEPARATOR = re.compile(r'[、，,；;。\n]|\b(?:and|while|but)\b', re.I)
FUTURE_CONTEXT = re.compile(r'(?:后续|后面的?镜头|下一(?:个)?(?:镜头|场景|场)|稍后(?:的?镜头)?|之后的?(?:镜头|场景)|未来|\b(?:later|next\s+(?:shot|scene)|in\s+the\s+next\s+(?:shot|scene))\b)', re.I)
ABSENT_STATE = re.compile(r'^\s*(?:[（(]\s*)?(?:(?:已经|早已|现已|已然|已|早就)\s*(?:离开|离场|退场|走远|走出画面)|(?:尚未|还未|并未|没有)(?:到场|入场|出现|出镜)|不在(?:画面|镜头|现场)|(?:(?:has|had)\s+(?:already\s+)?(?:left|departed|exited)\b)|(?:is\s+(?:already\s+)?(?:absent|no\s+longer\s+(?:here|present|visible))))', re.I)
SENTENCE_END = re.compile(r'[；;。！？!?\n]|\.(?=\s|$)')
MENTION_OBJECT = re.compile(r'(?:想起|记起|回忆起|想念|思念|提起|提到|谈起|谈论|\b(?:remembers?|recalled?|mentions?|talk(?:s|ed)?\s+about|think(?:s|ing)?\s+(?:about|of)|thought\s+of)\b)[^，,；;。\n]*$', re.I)
VISIBILITY_PREFIX = r'(?:(?:他|她|其|本人|但|并|且|仍然|依旧|始终|全程|一直|仅|只)|\b(?:he|she|they|it|is|are|was|were|remains?|stays?|remaining|still|only)\b|\s)*'
NONVISUAL = OFFSCREEN + r'|未出镜|只闻其声|仅闻其声|不在(?:画面|镜头)中|\b(?:not\s+(?:visible|shown)|out\s+of\s+frame)\b'
POSSESSIVE = re.compile(r"^(?:['’]s\b|的)(?:\s*\w|[\u3400-\u9fff])", re.I)
BODY_PART = re.compile(
    r"^(?:['’]s\s+(?:(?:left|right|both)\s+)?(?:palms?|hands?|fingers?|arms?|forearms?|elbows?|shoulders?|chest|back|legs?|knees?|feet|foot|toes?|eyes?|face|head|lips?|mouth|neck|cheeks?|ears?|nose)\b(?![-\w])|"
    r'的\s*(?:左|右|双)?(?:手掌|手指|手臂|胳膊|肩膀|胸口|后背|膝盖|脚掌|脚趾|眼睛|脸颊|嘴唇|脖子|耳朵|鼻子|手|脚|腿|眼|脸|头))', re.I)
BODY_BOUNDARY = re.compile(r'^\s*(?:$|[,;.!?:，；。！？：、)）\]】])')
BODY_PREDICATE_EN = re.compile(
    r'^\s+(?:(?:still|only|already|slowly|gently|slightly)\s+)*(?:is|are|was|were|remains?|stays?|rests?|supports?|holds?|touch(?:es)?|moves?|trembles?|shakes?|opens?|closes?|reaches?|extends?|rises?|falls?|turns?|looks?|becomes?|lies?|hangs?|relaxes?|tightens?|lifts?|in|on|under|beside|towards?|against|and|while|but)\b', re.I)
BODY_PREDICATE_ZH = re.compile(
    r'^\s*(?:(?:仍然|依旧|始终|缓缓|慢慢|轻轻|略微|轻微|微微|正在|已经|仍|正|已|还)\s*)*'
    r'(?:托(?:着|住|起|举)|停(?:在|留)|伸(?:出|向|入)|抬(?:起|高)|放(?:在|下)|垂(?:在|下)|握(?:住|着|紧)|持(?:有|着)|触(?:碰|摸)|颤(?:抖|动)|抖动|张开|闭(?:合|上)|睁开|看(?:向|着)|望(?:向|着)|转(?:向|动)|起伏|贴(?:着|在)|靠(?:着|在)|搭(?:在|着)|落(?:在|下)|滑(?:落|向)|松开|收紧|变(?:浅|白|红)|是|在|保持)')


def body_part_end(after):
    """Require an anatomical phrase boundary or action, not a noun prefix."""
    body=BODY_PART.match(after)
    if not body:return 0
    rest=after[body.end():]
    predicate=BODY_PREDICATE_ZH if after.startswith('的') else BODY_PREDICATE_EN
    return body.end() if BODY_BOUNDARY.match(rest) or predicate.match(rest) else 0


def asset_index(assets, episode_id=None):
    return A.asset_name_index([{**a, 'aliases': I.matching_names(a,episode_id)} for a in assets])


def asset_spans(text,index):
    """Name boundaries in original coordinates, including unbound neighbours."""
    from asset_identity import normalized_text
    _,pattern=index
    if pattern is None:return []
    normalized,starts,ends=normalized_text(text)
    return [(starts[m.start()],ends[m.end()-1]) for m in pattern.finditer(normalized)]


def passages(shot):
    for prefix,row in [('shot',shot),*((f'shot.internalShots.{i}',r) for i,r in enumerate(shot.get('internalShots',[])))]:
        for field in (*FIELDS, 'prompt') if prefix=='shot' else FIELDS:
            value=row.get(field,'')
            if isinstance(value,list):value='\n'.join(x for x in value if isinstance(x,str))
            if not isinstance(value,str):continue
            # Keep full fields so a <d> block spanning lines stays protected.
            if field=='dialogue':
                for line,text in enumerate(value.splitlines(),1):
                    yield prefix+'.'+field,field,line,text
            else:yield prefix+'.'+field,field,1,value


def eligible(text, start, end, kind=None, protected=None):
    if protected is None:protected=I.protected_spans(text)
    if any(start<b and end>a for a,b in protected):return False
    # Body-part actions identify their actor, unlike an owned prop or portrait.
    if kind=='character' and POSSESSIVE.match(text[end:]) and not body_part_end(text[end:]):return False
    return True


def nonvisual_context(field, before, after):
    """Read qualifiers attached to this occurrence, not another name's clause."""
    before=SEPARATOR.split(SENTENCE_END.split(before)[-1])[-1]
    sentence_after=SENTENCE_END.split(after,maxsplit=1)[0]
    after=SEPARATOR.split(sentence_after)[0]
    # In the cast field the fragment following a name is a role descriptor, so
    # modifiers such as "电话画外" / "radio voice-over" belong to that name.
    if field=='cast' and re.search(NONVISUAL,after,re.I):return True
    if re.match(r'^\s*[（(]?\s*'+VISIBILITY_PREFIX+r'(?:'+NONVISUAL+r')',after,re.I):return True
    # Commas can continue the same subject's qualifier. Do not cross a sentence
    # or a new named subject (the matching caller bounds the after fragment).
    if re.search(r'[,，]\s*'+VISIBILITY_PREFIX+r'(?:'+NONVISUAL+r')',sentence_after,re.I):return True
    if re.search(r'(?:^|\s)(?:'+NONVISUAL+r')\s*$',before,re.I):return True
    if MENTION_OBJECT.search(before):return True
    if ABSENT_STATE.match(after):return True
    if field in CONTEXT_FIELDS:
        if FUTURE_CONTEXT.search(before) or FUTURE_CONTEXT.match(after.lstrip()):return True
    return False


def visual_occurrence(text,start,end,kind=None,field='prompt',*,next_start=None,protected=None):
    """Allow automatic visual references at Python offsets in a complete field.

    Callers with all name occurrences may bound next_start to the next name.
    Existing explicit editor mentions are intentionally outside this policy.
    """
    after=text[end:next_start]
    if kind=='character':after=after[body_part_end(text[end:]):]
    return eligible(text,start,end,kind,protected) and not nonvisual_context(field,text[:start],after)


def analyze_shot(shot, index):
    """Return visual matches, ambiguities, and positively nonvisual asset IDs."""
    by_name,pattern=index
    unique,ambiguous,nonvisual={}, {}, set()
    if pattern is None:return [],[],set()
    for source,field,line,text in passages(shot):
        speaker_nonvisual=False
        # Dialogue content can mention absent people. Only its speaker is a use.
        if field=='dialogue':
            speaker=re.match(r'^\s*([^：:]+)[：:]',text)
            if not speaker:continue
            text=speaker[1]
            speaker_nonvisual=bool(re.search(OFFSCREEN,text,re.I))
        # Keep source coordinates consistent with Unicode matching.
        from asset_identity import normalized_text
        normalized,starts,ends=normalized_text(text)
        occurrences=list(pattern.finditer(normalized))
        if not occurrences:continue
        protected=I.protected_spans(text)
        for position,m in enumerate(occurrences):
            candidates=by_name[m[0]]
            if field in TYPED:candidates=[a for a in candidates if a.get('kind') in TYPED[field]]
            if not candidates:continue
            left,right=starts[m.start()],ends[m.end()-1]
            kinds={a.get('kind') for a in candidates}
            if not eligible(text,left,right,next(iter(kinds)) if len(kinds)==1 else None,protected):continue
            if speaker_nonvisual:
                if len(candidates)==1:nonvisual.add(candidates[0]['id'])
                continue
            next_start=starts[occurrences[position+1].start()] if position+1<len(occurrences) else len(text)
            if not visual_occurrence(text,left,right,next(iter(kinds)) if len(kinds)==1 else None,field,next_start=next_start,protected=protected):
                if len(candidates)==1:nonvisual.add(candidates[0]['id'])
                continue
            override=next((v for k,v in (shot.get('assetOverrides') or {}).items() if A.name_key(k)==m[0]),None)
            resolved=[a for a in candidates if a['id']==override]
            if resolved:candidates=resolved
            line_start=text.rfind('\n',0,left)+1
            line_end=text.find('\n',right)
            evidence=dict(source=source,line=line+text.count('\n',0,left),text=text[line_start:line_end if line_end>=0 else len(text)][:180])
            if len(candidates)==1:
                a=candidates[0]
                entry=unique.setdefault(a['id'],dict(assetId=a['id'],name=a['name'],kind=a['kind'],evidence=[]))
            else:
                entry=ambiguous.setdefault(m[0],dict(name=m[0],candidates=[dict(assetId=a['id'],name=a['name'],kind=a['kind']) for a in candidates],evidence=[]))
            if evidence not in entry['evidence'] and len(entry['evidence'])<5:entry['evidence'].append(evidence)
    assets={a['id']:a for rows in by_name.values() for a in rows}
    uses=alignment(shot).get('uses',[])
    # A visible occurrence elsewhere wins over a mere mention. A current
    # semantic alignment, however, explicitly classifies the whole shot.
    nonvisual-=unique.keys()
    semantic_nonvisual={u.get('assetId') for u in uses if u.get('role') in {'audio','mention'}}
    nonvisual.update(semantic_nonvisual)
    for identifier in semantic_nonvisual:unique.pop(identifier,None)
    # An explicit semantic role overrides a name-only guess. Keep any remaining
    # ambiguous occurrence unresolved rather than silently choosing its rival.
    for name,entry in list(ambiguous.items()):
        entry['candidates']=[a for a in entry['candidates'] if a['assetId'] not in semantic_nonvisual]
        if not entry['candidates']:ambiguous.pop(name)
    for use in uses:
        a=assets.get(use.get('assetId'))
        if a and use.get('role')=='visual':
            unique.setdefault(a['id'],dict(assetId=a['id'],name=a['name'],kind=a['kind'],evidence=[dict(source='alignment',text=use.get('evidence','')[:180])]))
    states=shot_states(shot)
    visible={i for s in states for i in s['visibleAssetIds']}
    hidden={i for s in states for i in s['assetIds']}-visible
    nonvisual.update(hidden)
    for identifier in hidden:unique.pop(identifier,None)
    for name,entry in list(ambiguous.items()):
        entry['candidates']=[a for a in entry['candidates'] if a['assetId'] not in hidden]
        if not entry['candidates']:ambiguous.pop(name)
    for state in states:
        for identifier in state['visibleAssetIds']:
            a=assets.get(identifier)
            if a:
                entry=unique.setdefault(identifier,dict(assetId=identifier,name=a['name'],kind=a['kind'],evidence=[]))
                entry['evidence'].append(dict(source='assetRelations',text=state['text'],view=state['view']))
    nonvisual-=unique.keys()
    return list(unique.values()),list(ambiguous.values()),nonvisual


def match_shot(shot,index):
    matches,ambiguous,_=analyze_shot(shot,index)
    return matches,ambiguous
