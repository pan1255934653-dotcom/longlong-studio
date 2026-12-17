"""Request-local projection of authored storyboard requirements.

The stored storyboard and historical jobs remain untouched. Explicit dialogue
fields win; an empty field may inherit a clearly labelled voice-direction row.
"""
import prompt_speakers
import script_dialogue
from copy import deepcopy
import math
import re


INSTRUCTION = ('promptContent是本次冻结的分镜内容投影：空dialogue字段不取消明确配音备注，dialogue及dialogueSources给出应保留原句、说话人、表演和所属画面；不要沿用旧稿的无对白结论。'
    'internalTimeline与cutPoints按已定分镜保留精确小数秒，优先于模板的整数切点建议，总生成时长不变。requiredDetails中的尺寸、相对大小和字幕要求保留到正文对应位置，允许等价中英文表达或单位换算，不要只放issues或参数。'
    '角色设定图若含多视图或细节，它们都属于同一身份，不继承拼版布局。subject_definitions一次建立身份映射，后续复用Subject标签或完整冻结名称，不另造未核实简称或反复介绍为新主体；冻结名称不自行翻译，身份也可直接用对应Picture标签定义。'
    '各画面可见人物依实际景别安排；近景中的画外角色仍是既有身份，不强制每个画面全员同框。正文长度遵守scope.promptMaxLength，优先压缩重复描述，保留动作、对白、切点及明确尺寸/字幕要求。')


SILENT = re.compile(r'^(?:无(?:对白|台词|配音)|不(?:说话|发声)|no\s+(?:dialogue|speech)|none)[。.!！]?$', re.I)
VOICE_ROW = re.compile(r'^\s*配音指令\s*[:：]\s*([^|｜\n]+?)(?:[|｜]([^\n]*))?\s*$', re.M)
QUOTED_TEXT = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"', re.S)
NUMBER = r'(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+)'
UNIT = r'(?:毫米|厘米|公分|米|millimet(?:er|re)s?\b|centimet(?:er|re)s?\b|met(?:er|re)s?\b|mm\b|cm\b|m\b|inches\b|inch\b|in\b)'
SIZE = re.compile(r'(?:约|大约|about|approximately)?\s*('+NUMBER+r')\s*('+UNIT+r')?(?:\s*(?:至|到|to\b|[–—~～-])\s*('+NUMBER+r'))?\s*('+UNIT+r')(?:高|长|宽|厚)?', re.I)
PALM_SIZE = re.compile(r'巴掌大(?:小)?|手掌大小|掌心大小|palm[- ]sized|(?:the\s+)?size\s+of\s+(?:a\s+)?(?:hand|palm)', re.I)
# A negative list may coordinate banned items, but may not cross a new action
# such as "No subtitles, but add SRT".
NEGATIVE_LIST = r'(?:no|without|(?:do\s+not|don[\x27’]t|never)\s+(?:add|show|display|include|use|generate))\s+(?:any\s+)?'
CAPTION_ITEM = r'(?:dialogue\s+)?(?:subtitles?|captions?)\b'
LIST_JOIN = r'(?:\s+(?:or|and|nor)\s+|\s*,\s*(?:(?:or|and|nor)\s+)?)'
BANNED_ITEM = r'(?:'+CAPTION_ITEM+r'|SRT\b)'
NO_CAPTION = re.compile(r'无(?:普通)?(?:对白)?字幕|不(?:显示|添加|加)字幕|禁止字幕|'+NEGATIVE_LIST+r'(?:'+BANNED_ITEM+LIST_JOIN+r')*'+CAPTION_ITEM, re.I)
NO_SRT = re.compile(r'(?:无|不(?:添加|加|使用|生成))\s*SRT(?=\b|字幕|文件)|'+NEGATIVE_LIST+r'(?:'+BANNED_ITEM+LIST_JOIN+r')*SRT\b', re.I)


def numeric(value):
    try:return float(value)
    except ValueError:pass
    digits={'零':0,'〇':0,'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
    units={'十':10,'百':100,'千':1000,'万':10000}
    if all(char in digits for char in value):return float(''.join(str(digits[char]) for char in value))
    total=0;section=0;current=0
    for char in value:
        if char in digits:current=digits[char]
        elif char in units:
            unit=units[char]
            if unit==10000:total+=(section+current)*unit;section=0
            else:section+=(current or 1)*unit
            current=0
        else:return None
    return total+section+current



def unit_factor(value):
    value=value.casefold()
    if value in {'毫米','mm'} or value.startswith('millimet'):return 1
    if value in {'厘米','公分','cm'} or value.startswith('centimet'):return 10
    if value in {'米','m'} or value.startswith('met'):return 1000
    return 25.4


def dimensions(text):
    result=[]
    for match in SIZE.finditer(text):
        first,first_unit,last,last_unit=match.groups()
        lo=numeric(first);hi=numeric(last) if last else lo
        if lo is None or hi is None:continue
        result.append(dict(text=match[0].strip(),kind='dimension',minimum=lo*unit_factor(first_unit or last_unit),maximum=hi*unit_factor(last_unit)))
    return result



def silent(value):
    return bool(isinstance(value, str) and SILENT.fullmatch(value.strip()))


def note_turns(value, source, view=None):
    result=[]
    for match in VOICE_ROW.finditer(value or ''):
        speaker=match[1].strip();details=match[2] or ''
        if silent(speaker) or speaker in {'无','none'}:continue
        # Only the authored voice row's explicit dialogue field is executable
        # speech. An example elsewhere in notes is still just context.
        speech=re.search(r'(?:^|[|｜])\s*对白\s*[:：]\s*(.+?)(?=\s*[|｜]\s*(?:状态|语气特点|VoiceID|语言)\s*[:：]|$)',details)
        if not speech or not speech[1].strip() or silent(speech[1]):continue
        result.append(dict(speaker=speaker,text=speech[1].strip(),line=speaker+'：'+speech[1].strip(),source=source,view=view,direction=details.strip()))
    return result


def field_turns(value, source, view=None):

    result=[]
    for line in script_dialogue.dialogue_lines(value):
        if silent(line):continue
        speaker,sep,text=re.sub(r'^\s*','',line).partition('：')
        if not sep:speaker,sep,text=line.partition(':')
        result.append(dict(line=line,speaker=speaker.strip() if sep else '',text=text.strip() if sep else line,source=source,view=view))
    return result


def uses_view_dialogue(shot):
    rows=shot.get('internalShots') or []
    aggregate='\n'.join(row.get('dialogue','') for row in rows if row.get('dialogue'))
    return bool(rows) and (shot.get('dialogue') or '').strip()==aggregate.strip()


def dialogue(shot):
    raw=shot.get('dialogue') or ''
    if raw.strip() and not uses_view_dialogue(shot):
        return field_turns(raw,'currentShot.dialogue')
    if shot.get('dialogueExplicitlySilent'):return []
    # A deliberately authored whole-shot silence takes precedence over legacy
    # per-view notes, but an ordinary empty database field is not that choice.
    if any(silent(line) for line in (shot.get('proseNotes') or '').splitlines()):return []
    rows=shot.get('internalShots') or []
    if rows:
        turns=[];notes=[]
        for i,row in enumerate(rows):
            value=row.get('dialogue') or '';source=f'currentShot.internalShots[{i}]'
            if value.strip():turns.extend(field_turns(value,source+'.dialogue',i+1))
            # A footer stored here can contain dialogue owned by earlier views.
            # Locate each turn before consulting its actual owner's override.
            notes.extend(note_turns(row.get('proseNotes',''),source+'.proseNotes',i+1))
        notes.extend(note_turns(shot.get('proseNotes',''),'currentShot.proseNotes'))
        for turn in notes:
            # A group footer is stored with the last camera by the prose parser.
            # Its verbatim spoken quote, when unique in the authored actions,
            # locates the actual camera without guessing from character names.
            words=dialogue_text(turn['text'])
            matches=[i+1 for i,row in enumerate(rows) if words and any(
                dialogue_text(quote[0])==words for quote in QUOTED_TEXT.finditer(row.get('action') or ''))]
            if len(matches)==1:
                turn['view']=matches[0]
            if turn.get('view'):
                owner=rows[turn['view']-1]
                if (owner.get('dialogue') or '').strip() or owner.get('dialogueExplicitlySilent') or any(
                        silent(line) for line in (owner.get('proseNotes') or '').splitlines()):continue
            turns.append(turn)
        return sorted(turns,key=lambda turn:turn.get('view') or len(rows)+1)
    return note_turns(shot.get('proseNotes',''),'currentShot.proseNotes')


def prepare(shot):
    turns=dialogue(shot)
    cuts=[];timeline=[];cursor=0
    for i,row in enumerate(shot.get('internalShots') or []):
        duration=row.get('duration')
        if isinstance(duration,bool) or not isinstance(duration,(int,float)) or not math.isfinite(duration) or duration<=0:
            timeline=[];break
        end=round(cursor+duration,6)
        timeline.append(dict(view=i+1,start=cursor,end=end));cursor=end
    if timeline and abs(cursor-shot.get('duration',0))<=1e-6:
        cuts=[row['start'] for row in timeline[1:]]
    else:timeline=[]
    details=[];seen=set()
    for source,row in [('currentShot',shot),*((f'currentShot.internalShots[{i}]',r) for i,r in enumerate(shot.get('internalShots') or []))]:
        props=row.get('propsText') or ''
        items=[dict(item,source=source+'.propsText') for item in dimensions(props)]
        items += [dict(text=m[0].strip(),kind='palm_size',source=source+'.propsText') for m in PALM_SIZE.finditer(props)]
        for field in ('proseNotes','visualStyle'):
            for kind,pattern in [('no_subtitles',NO_CAPTION),('no_srt',NO_SRT)]:
                items += [dict(text=m[0].strip(),kind=kind,source=source+'.'+field) for m in pattern.finditer(row.get(field) or '')]
        for item in items:
            key=(item['kind'],item.get('minimum'),item.get('maximum'))
            if key not in seen:details.append(item);seen.add(key)

    raw=shot.get('dialogue') or ''
    resolved=raw if raw.strip() and not silent(raw) and not uses_view_dialogue(shot) else '\n'.join(t['line'] for t in turns)
    if (not raw.strip() or uses_view_dialogue(shot)) and not shot.get('dialogueExplicitlySilent'):
        captions=[caption for row in shot.get('internalShots') or [] for caption in script_dialogue.on_screen_text(row.get('dialogue',''))]
        if captions:resolved='\n'.join(filter(None,[resolved,*('字幕：'+text for text in captions)]))
    return dict(version=1,dialogue=resolved,dialogueSources=turns,
                internalTimeline=timeline,cutPoints=cuts,requiredDetails=details)



def projected_shot(shot, requirements):
    result=deepcopy(shot or {})
    if requirements and requirements.get('version')==1:result['dialogue']=requirements['dialogue']
    return result


def dialogue_text(value):
    """Remove a language marker and one paired wrapper, preserving inner quotes."""
    text=re.sub(r'^\s*\[[^\]]+\]\s*','',value).strip()
    pairs={'“':'”','「':'」','『':'』','"':'"'}
    return text[1:-1].strip() if len(text)>=2 and pairs.get(text[0])==text[-1] else text


def spoken_text(value):
    return re.sub(r'^\s*\[[^\]]+\]\s*','',value).strip().strip('“”「」『』"').strip()


def video_dialogue(shot):
    """Recover note-owned voices only when the new manuscript actually speaks them.

    Legacy silent prompts do not acquire voices merely because a dormant note
    exists. The explicit structured dialogue remains authoritative as before.
    """
    raw=shot.get('dialogue') or ''
    if raw.strip() and not uses_view_dialogue(shot):return raw
    turns=dialogue(shot)
    spoken=[spoken_text(x) for x in re.findall(r'<d>(.*?)</d>',shot.get('prompt',''),re.S)]
    return '\n'.join(t['line'] for t in turns) if turns and spoken==[spoken_text(t['text']) for t in turns] else raw


def h3_cut_points(body):
    """Return transitions, excluding only an explicit Shot 1 origin at zero."""
    times=list(re.finditer(r'\bAt\s+(\d+):(\d+(?:\.\d+)?)',body))
    values=[int(m[1])*60+float(m[2]) for m in times]
    first=re.search(r'\[Shot 1\]',body)
    if values and values[0]==0 and first and not body[first.end():times[0].start()].strip() and times[0].start()>=first.end():
        values=values[1:]
    return values


def validate(body, requirements, h3=False, references=None):
    if not requirements or requirements.get('version')!=1:return
    # Normalize a few explicit, measurable facts; retain source quotes for
    # diagnosis without requiring the writer to copy Chinese into English prose.
    nonspoken=re.sub(r'<d>.*?</d>','',body,flags=re.S)
    measured=dimensions(nonspoken);missing=[]
    for item in requirements.get('requiredDetails',[]):
        kind=item['kind']
        if kind=='dimension':
            found=any(abs(item['minimum']-row['minimum'])<1e-6 and abs(item['maximum']-row['maximum'])<1e-6 for row in measured)
        elif kind=='palm_size':found=bool(PALM_SIZE.search(nonspoken))
        elif kind=='no_subtitles':found=bool(NO_CAPTION.search(nonspoken))
        elif kind=='no_srt':found=bool(NO_SRT.search(nonspoken))
        else:continue
        if not found:missing.append(item['text'])
    if missing:raise ValueError('正文遗漏分镜明确尺寸或字幕要求：'+'、'.join(missing)+'；原文已保留。')
    if not h3:return
    marker=re.search(r'(?m)^\s*(?:detailed_description|integrated_multimodal_description)\s*:',body)
    detailed=body[marker.end():] if marker else body
    detailed=re.split(r'(?m)^\s*overall_soundscape\s*:',detailed)[0]
    prompt_speakers.validate_dialogue_speakers(detailed,requirements.get('dialogue',''),references or [])
    if not requirements.get('internalTimeline'):return
    shots=list(re.finditer(r'\[Shot (\d+)\]',detailed))
    cuts=h3_cut_points(detailed)
    if len(shots)!=len(requirements['internalTimeline']) or cuts!=requirements['cutPoints']:
        raise ValueError('正文画面数或切点与冻结分镜不一致；保留小数秒，不把内部切点取整。')
    for row in requirements.get('dialogueSources',[]):
        view=row.get('view')
        if not view:continue
        part=detailed[shots[view-1].end():shots[view].start() if view<len(shots) else len(detailed)]
        spoken=[spoken_text(x) for x in re.findall(r'<d>(.*?)</d>',part,re.S)]
        if spoken_text(row['text']) not in spoken:raise ValueError(f'画面{view}的分镜对白未在对应画面保留：'+row['text'])
