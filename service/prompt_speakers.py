"""Freeze, render and verify the speaker of each dialogue line in a video prompt."""
import re

from asset_catalog import name_key
import script_dialogue
import voice_identity


def ledger(shot):
    result=[]; speakers={}
    for i,line in enumerate(script_dialogue.dialogue_lines((shot or {}).get('dialogue','')),1):
        match=re.match(r'^\s*([^：:]+)[：:]\s*(.*)$',line,re.S)
        speaker,text=(match[1].strip(),match[2].strip()) if match else ('未注明说话人',line.strip())
        text=text.strip('“”「」『』"').strip()
        speakers.setdefault(speaker,'S'+str(len(speakers)+1))
        mode=voice_identity.label(speaker)[1]
        result.append(dict(id=f'L{i:03}',speaker=speaker,speakerId=speakers[speaker],text=text,
                           speechMode=mode,offscreen=mode!='dialogue',source='currentShot.dialogue'))
    return result


def spoken_fragment(row, h3):
    if not h3:return row['speaker']+'：'+row['text']
    speaker=row['speaker']+' ('+row['speakerId']+')'
    language='中文' if re.search(r'[\u4e00-\u9fff]',row['text']) else 'English'
    if row['offscreen']:return speaker+' says in an off-screen voiceover: <d>['+language+'] '+row['text']+'</d> while the corresponding on-screen character\'s lips remain closed.'
    return speaker+' says: <d>['+language+'] '+row['text']+'</d>'


def trailing_speaker_label(prefix, rows):
    """Recognize explicit source speaker labels, not names inside action prose."""
    for row in sorted(rows,key=lambda r:len(r['speaker']),reverse=True):
        name=''.join(r'[（(]' if c in '（(' else r'[）)]' if c in '）)' else re.escape(c) for c in row['speaker'])
        match=re.search(r'(?:^|(?<=[\n。！？.!?，,；;:：\]]))\s*(?P<label>'+name+r'(?:\s*[（(]\s*(?P<speakerId>S\d+)\s*[）)])?\s*[:：]\s*)$',prefix)
        if match:return row,match
    return None


# This is the shared explicit speaker surface for source-owned dialogue. It
# accepts the existing batch rendering and the default writer's name/Subject
# declarations; it does not infer the owner of a pronoun from narrative prose.
SPEAKER_PREDICATE = (
    r'(?<![A-Za-z])(?:says?|said|speaks?|spoke|whispers?|whispered|asks?|asked|answers?|answered|replies|shouts?|yells?)\b|'
    r'(?<![A-Za-z])(?:is|remains?|continues?\s+as)\s+(?:the\s+)?(?:(?:only|sole|active|current)\s+)*speaker\b|'
    r'(?:(?:低声|轻声|虚弱地|缓慢地|沙哑地)\s*)?(?:说道|说(?!话|明|服)|问道|问|回答|低语)|'
    r'(?:是|仍是|作为)(?:唯一|当前|正在)?(?:的)?(?:说话人|发声者)')
# Delivery modifiers may qualify an explicit owner, but cannot consume another
# noun subject (e.g. "King quietly the boy says").
SPEAKER_DELIVERY = r'(?:(?:quietly|weakly|softly|slowly|hoarsely|gently|loudly)\s+|(?:以|用)[^的，。！？；：\s<>]{1,16}的(?:声音|语气)\s*)*'
SPEAKER_DECLARATION = re.compile(r'^\s*(?:[（(]\s*S\d+\s*[）)]\s*)?'+SPEAKER_DELIVERY+r'(?P<predicate>[:：]|'+SPEAKER_PREDICATE+r')',re.I)
SPEAKER_PREDICATES = re.compile(SPEAKER_PREDICATE,re.I)
PRONOUN_SUBJECT = re.compile(r'(?<![A-Za-z])(?:he|she|they|他|她|他们|她们)\s*'+SPEAKER_DELIVERY+r'$',re.I)


def validate_dialogue_speakers(body, dialogue, references):
    """Check every <d> against the same frozen source ledger used by batch.

    Identity aliases come only from the request's validated reference manifest.
    All explicit candidate speakers participate, so a later different speaker
    cannot be excused by an earlier mention of the expected one.
    """
    rows=ledger({'dialogue':dialogue})
    spoken=list(re.finditer(r'<d>.*?</d>',body,re.S))
    if len(spoken)!=len(rows):raise ValueError('台词数量与冻结说话人清单不符。')
    owners={};labels={}
    def add(label,owner):
        if not label:return
        key=name_key(label);owners.setdefault(key,set()).add(owner);labels.setdefault(key,label)
    for row in rows:
        owner=voice_identity.key(row['speaker']);add(row['speaker'],owner);add(voice_identity.label(row['speaker'])[0],owner)
    for ref in references:
        # Audio references describe timbre, not a new visible speaking subject.
        if ref.get('type')!='image':continue
        names=[ref.get('name'),*ref.get('identityNames',[])]
        known={voice_identity.key(row['speaker']) for row in rows if any(voice_identity.key(name or '')==voice_identity.key(row['speaker']) for name in names)}
        owner=next(iter(known)) if len(known)==1 else 'asset:'+str(ref.get('assetId') or ref.get('mediaId'))
        for label in [*names,ref.get('label'),ref.get('picture')]:add(label,owner)
    def occurrence_pattern(label):
        left=r'(?<![A-Za-z0-9_])' if re.match(r'[A-Za-z0-9_]',label) else ''
        right=r'(?![A-Za-z0-9_])' if re.search(r'[A-Za-z0-9_]$',label) else ''
        return left+re.escape(label)+right
    pattern=re.compile('|'.join(occurrence_pattern(labels[key]) for key in sorted(labels,key=len,reverse=True)),re.I) if labels else None
    cursor=0
    for turn,marker in zip(rows,spoken):
        prefix=body[cursor:marker.start()]
        # A declaration from the prior camera view cannot own this view's speech.
        shot_markers=list(re.finditer(r'\[Shot \d+\]',prefix))
        if shot_markers:prefix=prefix[shot_markers[-1].end():]
        # Every explicit speech predicate participates, including unbound names.
        # A prior "active speaker" must not excuse a later "the boy says".
        occurrences=list(pattern.finditer(prefix)) if pattern else []
        declarations={}
        for match in occurrences:
            declaration=SPEAKER_DECLARATION.match(prefix[match.end():])
            if declaration:
                declarations[match.end()+declaration.start('predicate')]=owners[name_key(match[0])]
        events={m.start():m for m in SPEAKER_PREDICATES.finditer(prefix)}
        active=None
        for position in sorted(set(events)|set(declarations)):
            predicate=events.get(position)
            if position in declarations:active=declarations[position]
            elif predicate and PRONOUN_SUBJECT.search(prefix[:position]):
                pass  # Explicit identity + "he/she says" is the source template.
            elif predicate and re.search(r'[,，]\s*$',prefix[:position]):
                # A named actor may perform an action, then speak without
                # repeating the subject: "角色甲看向物品，说".
                clause=re.split(r'[.!?。！？;；\n,，]',prefix[:position].rstrip().rstrip(',，'))[-1].strip()
                subject=pattern.match(clause) if pattern else None
                active=owners[name_key(subject[0])] if subject else None
            else:active=None
            if predicate and re.match(r'\s+(?:nothing|no\s+words)\b',prefix[predicate.end():],re.I):active=None
        expected=voice_identity.key(turn['speaker'])
        if active!={expected}:
            raise ValueError('台词发声身份与冻结分镜不符或不明确：'+turn['id']+' 应为 '+turn['speaker'])
        cursor=marker.end()


def render_dialogue(body, row, rows, h3):
    marker='<line:'+row['id']+'>';start=body.index(marker);prefix=body[:start]
    while found:=trailing_speaker_label(prefix,rows):
        owner,match=found
        if owner['speaker']!=row['speaker'] or match['speakerId'] and match['speakerId']!=row['speakerId']:
            raise ValueError('line标记前的署名与冻结台词说话人不符：'+row['id'])
        prefix=prefix[:match.start('label')]
    return prefix+spoken_fragment(row,h3)+body[start+len(marker):]
