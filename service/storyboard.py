"""Structured writing results and shot metadata; suggestions never execute edits."""
import prompt_content
import segment_content
from timestamps import utc_timestamp
import script_dialogue
from copy import deepcopy
import json
import math
import re
from uuid import uuid4


SHOT_FIELDS=('title','source','action','dialogue','opening','ending','framing','duration','generationDuration',
             'keyActions','cutReason','sound','function','shotType','insertFor','insertAt','internalShots','scene','timeLayer','transition',
             'cast','propsText','staging','visualStyle','performance','emotion','storyboardText','storyboardContent','proseNotes','dialogueExplicitlySilent')


def issue(text,source='storyboard',job_id=None):
    out=dict(id=uuid4().hex,text=text,time='整镜',resolved=False,severity='warning',source=source,createdAt=utc_timestamp())
    if job_id:out['jobId']=job_id
    return out


def new_shot(data):
    if not isinstance(data,dict):raise ValueError('输出镜头需要JSON对象；原模型正文仍保留。')
    out=dict(id=uuid4().hex,title='生成镜头',source='',action='',dialogue='',opening='',ending='',framing='',duration=6,
             referenceIds=[],referenceBindings=[],candidates=[],selectedId=None,issues=[],shotType='main')
    out.update({k:deepcopy(v) for k,v in data.items() if k in SHOT_FIELDS})
    if isinstance(out['dialogue'],str) and out['dialogue'].strip()=='无对白':
        rows=out.get('internalShots')
        derived=isinstance(rows,list) and rows and all(isinstance(r,dict) and isinstance(r.get('dialogue',''),str) for r in rows) and out['dialogue'].strip()=='\n'.join(r.get('dialogue','') for r in rows if r.get('dialogue')).strip()
        out['dialogue']=''
        # Aggregating a silent camera is not an authorial whole-segment mute.
        if not derived:out['dialogueExplicitlySilent']=True
    if 'internalShots' in out:
        rows=out['internalShots']
        if not isinstance(rows,list) or not rows or any(not isinstance(r,dict) for r in rows):raise ValueError('生成段需要非空段内画面对象数组。')
        for row in rows:
            row.setdefault('id',uuid4().hex)
            segment_content.number(row.get('duration'),'段内画面时长')
            if any(not isinstance(row.get(k,''),str) for k in segment_content.TEXT_FIELDS):raise ValueError('段内画面内容需要文字。')
            if isinstance(row.get('dialogue'),str) and row['dialogue'].strip()=='无对白':
                row['dialogue']='';row['dialogueExplicitlySilent']=True
        summary=segment_content.aggregate(rows)
        if 'duration' in data:
            declared=data['duration']
            if isinstance(declared,bool) or not isinstance(declared,(int,float)) or not math.isfinite(declared):raise ValueError('生成段原标时长需要有限数值。')
            if abs(declared-summary['duration'])>1e-6:
                out['issues'].append(issue(f'计划时长原标{declared:g}秒，已按段内画面自动汇总为{summary["duration"]:g}秒。段内画面与正文未改，内容和节奏请以预览审阅为准。',source='duration_summary'))
        segment_content.validate({**out, **summary})
        out.update(summary)
    if data.get('id'):out['sourceId']=data['id']
    value=out.get('duration',6)
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not 0<value<=3600:raise ValueError('镜头计划时长需要0到3600秒之间的有限数值。')
    if 'generationDuration' in out:
        value=out['generationDuration']
        if value is None:out.pop('generationDuration')
        elif isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not out['duration']<=value<=3600:raise ValueError('generationDuration需要不短于计划时长的有效生成秒数。')
    if 'keyActions' in out:
        if not isinstance(out['keyActions'],list) or any(not isinstance(x,str) for x in out['keyActions']):raise ValueError('keyActions需要文字数组；原模型正文仍保留。')
        out['actionCount']=len(out['keyActions'])
    if out['shotType'] not in {'main','insert'}:raise ValueError('shotType需要main或insert。')
    if 'insertAt' in out:
        value=out['insertAt']
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0:raise ValueError('insertAt需要有限非负秒数。')
    return out


def shots_from(rows,existing_ids=()):
    if not isinstance(rows,list):raise ValueError('镜头需要数组。')
    shots=[new_shot(row) for row in rows]
    mapping={}
    for row,shot in zip(rows,shots):
        old=row.get('id')
        if old:
            if not isinstance(old,str) or old in mapping:raise ValueError('输出镜头的局部id缺失或重复，无法绑定插入特写。')
            mapping[old]=shot['id']
    valid={s['id'] for s in shots}|set(existing_ids)
    main_ids={s['id'] for s in shots if s['shotType']=='main'}|set(existing_ids)
    for shot in shots:
        if shot.get('insertFor'):
            shot['insertFor']=mapping.get(shot['insertFor'],shot['insertFor'])
            if shot['insertFor'] not in valid:shot['issues'].append(issue('插入特写的主镜尚未匹配，请手动指定insertFor。'))
            elif shot['insertFor']==shot['id'] or shot['insertFor'] not in main_ids:shot['issues'].append(issue('insertFor需要指向主镜，不能指向自身或另一个插入镜。'))
    return shots


def validate_generated_timeline(shots):
    """Generated overlays need explicit timing; legacy imported shots are unchanged."""
    mains={s['id']:s for s in shots if s.get('shotType','main')=='main'}
    intervals={}
    for shot in shots:
        if shot.get('shotType','main')!='insert':continue
        parent=mains.get(shot.get('insertFor'))
        if parent is None or 'insertAt' not in shot:raise ValueError('生成的覆盖式insert需要本方案主镜insertFor与明确insertAt；顺序发生的特写应为main。原文已保留。')
        start=shot['insertAt'];end=start+shot['duration']
        if end>parent['duration']+1e-6:raise ValueError('生成的insert超出主镜时长，原文已保留。')
        for a,b in intervals.setdefault(parent['id'],[]):
            if start<b and end>a:raise ValueError('生成的insert时间范围重叠，原文已保留。')
        intervals[parent['id']].append((start,end))


class SplitDurationLimitError(ValueError):
    pass


def validate_split_duration_limit(shots, target):
    maximum = (target or {}).get('splitMaxSeconds')
    if maximum is None:
        return
    tiers = sorted((target or {}).get('splitDurations') or [])
    # The plan keeps its own duration; the actual generation duration rounds up to the
    # next whole second, and to the next tier the model accepts when it only has tiers.
    for index, shot in enumerate(shots, 1):
        requested = math.ceil(shot.get('generationDuration', shot['duration']) - 1e-9)
        whole = next((n for n in tiers if n >= requested), None) if tiers else requested
        if whole is None or whole > maximum:
            raise SplitDurationLimitError(
                f'第{index}段需要{requested:g}秒，所选视频模型一次最多{maximum:g}秒。请在画面切换处分段。原文已保留。')
        if whole == shot['duration']:
            shot.pop('generationDuration', None)
        else:
            shot['generationDuration'] = whole


def validate_generation_durations(shots,target):
    validate_split_duration_limit(shots,target)
    schema=(target or {}).get('durationSchema')
    if not schema:return
    for shot in shots:
        value=shot.get('generationDuration',shot['duration'])
        if value<shot['duration'] or value<schema.get('min',0) or value>schema.get('max',3600) or (schema.get('enum') and value not in schema['enum']) or (schema.get('type')=='integer' and value!=int(value)):
            raise ValueError('生成时长不符合目标模型schema；请调整拆镜或明确合法generationDuration。原文已保留。')


H3_FIELDS=('subject_definitions','summary','retention_analysis','detailed_description','overall_soundscape','non_diegetic_music')
H3_INTEGRATED_FIELDS=('integrated_multimodal_description','overall_soundscape','non_diegetic_music')
H3_IDENTITY_SOURCE=r'(?:(?:from|in|based\s+on|derived\s+from|corresponds?\s+to|reference(?:\s+image)?)\b|来自|对应)'


def reference_manifest(compiled,target):
    """Use the same effective media roles for prompt instructions and validation."""
    refs=[]
    for item in compiled.get('references',[]):
        ref={k:deepcopy(item.get(k)) for k in ('type','slot','mediaId','assetId','name')}
        ref['role']=item.get('role') if item.get('role') in {'first_frame','last_frame'} else 'reference'
        refs.append(ref)
    images=[r for r in refs if r['type']=='image']
    mode=(target or {}).get('mode')
    if mode in {'first_frame','last_frame','first_last'} and not any(r['role']!='reference' for r in images):
        roles=['first_frame','last_frame'] if mode=='first_last' else [mode]
        if len(images)==len(roles):
            for ref,role in zip(images,roles):ref['role']=role
    for voice in compiled.get('voices',[]):
        if not any(r['mediaId']==voice['mediaId'] for r in refs):
            refs.append(dict(type='audio',slot=voice['slot'],mediaId=voice['mediaId'],assetId=voice['assetId'],name=voice['name'],role='reference'))
    return refs


def reference_identity_names(refs,assets,episode_id=None):
    """Freeze the same whole-library name ambiguity scope used by editor chips."""
    from asset_catalog import name_key
    import asset_identity as I
    all_names={};visual_names={}
    for asset in assets:
        for name in I.matching_names(asset,episode_id):
            key=name_key(name)
            if not key:continue
            all_names.setdefault(key,set()).add(asset['id'])
            if asset.get('kind')!='voice':visual_names.setdefault(key,set()).add(asset['id'])
    for ref in refs:
        asset=next((a for a in assets if a.get('id')==ref.get('assetId')), {})
        names=[ref.get('name'),*ref.get('identityNames',[]),*I.matching_names(asset,episode_id)]
        ref['identityNames']=list(dict.fromkeys(n for n in names if isinstance(n,str) and n.strip()))
        ref['ambiguousIdentityNames']=sorted(set(ref.get('ambiguousIdentityNames',[]))|{name_key(n) for n in ref['identityNames']
            if len(visual_names.get(name_key(n),all_names.get(name_key(n),set())))>1})


def labeled_reference_manifest(compiled,target,assets,*,episode_id=None):
    """Use one identity-to-upload mapping for writing and final compilation."""
    refs=reference_manifest(compiled,target)
    kinds={a.get('id'):a.get('kind') for a in assets};subjects=0
    for n,ref in enumerate([r for r in refs if r['type']=='image'],1):
        ref['picture']=f'<Picture {n}>'
        if ref['role']!='reference' or kinds.get(ref.get('assetId'))=='scene':ref['label']=ref['picture']
        else:subjects+=1;ref['label']=f'<Subject {subjects}>'
    for ref in refs:
        if (target or {}).get('isH3') and ref['type'] in {'audio','video'}:
            ref['label']=f'<{"Audio" if ref["type"]=="audio" else "Video"} {ref["slot"]}>'
    reference_identity_names(refs,assets,episode_id)
    return refs


def h3_reference_route(compiled,target):
    return bool((target or {}).get('isH3') and any(
        r['type']!='image' or r['role']=='reference' for r in reference_manifest(compiled,target)))


def prompt_source_shot(job):
    """Candidate-only storyboard revisions do not replace the adoption baseline."""
    return job.get('request',{}).get('promptSourceShot') or job.get('snapshot',{}).get('shot')


def prompt_validation_options(job):
    """New frozen contracts opt into stricter checks; saved old jobs keep theirs."""
    request=job.get('request',{});contract=request.get('outputContract',{})
    revised=contract.get('validationRevision',0)>=1
    refs=request.get('promptReferences')
    if refs is None:
        # Older batch requests already froze the same manifest in the user turn.
        for message in reversed(request.get('messages') or []):
            if message.get('role')!='user':continue
            try:payload=json.loads(message.get('content',''))
            except (ValueError,TypeError):continue
            if isinstance(payload,dict) and isinstance(payload.get('references'),list):
                refs=payload['references'];break
    if refs is not None:
        refs=deepcopy(refs)
        frozen={r['assetId']:r['assetSnapshot'] for r in job.get('snapshot',{}).get('references',[])
                if r.get('assetId') and isinstance(r.get('assetSnapshot'),dict) and r['assetSnapshot'].get('id')==r['assetId']}
        # A legacy snapshot may contain only bound assets. Preserve its known
        # evidence; final compilation still requires actual projected Pictures.
        reference_identity_names(refs,list(frozen.values()),job.get('episodeId'))
    return dict(require_structured=bool(job.get('textRecovery',{}).get('promptRepairs')) or
                    (revised and contract.get('format')=='json'),
                strict_h3=revised and contract.get('format')=='json' and not request.get('template',{}).get('nativeOutput'),references=refs,
                content_requirements=deepcopy(request.get('promptContent')))


def h3_identity_token(value,references):
    """Read an identity at the start, using the editor's name normalization."""
    from asset_catalog import name_key
    from asset_identity import normalized_text
    opening=re.match(r'\s*(["\'“‘「『])',value)
    if opening:
        closing={'"':'"',"'":"'",'“':'”','‘':'’','「':'」','『':'』'}[opening[1]]
        end=value.find(closing,opening.end())
        if end<0:return set(),0
        inner=value[opening.end():end];pictures,used=h3_identity_token(inner,references)
        return (pictures,end+1) if pictures and not inner[used:].strip() else (set(),0)
    # Structural tags are ASCII protocol, not names: never normalize a tag into
    # validity when the editor and native payload would retain its original bytes.
    picture=re.match(r'\s*(<Picture [1-9]\d*>)',value)
    if picture:return {picture[1]},picture.end()
    normalized,_,ends=normalized_text(value)
    names={}
    ambiguous={name_key(n) for ref in references for n in ref.get('ambiguousIdentityNames',[])}
    for ref in references:
        if ref.get('type')!='image' or not ref.get('picture'):continue
        for name in [ref.get('name'),*ref.get('identityNames',[])]:
            key=name_key(name)
            if key:names.setdefault(key,set()).add(ref['picture'])
    start=1 if normalized.startswith('@') else 0
    for name in sorted(names,key=len,reverse=True):
        end=start+len(name)
        if normalized[start:end]!=name:continue
        if not re.match(r'(?:$|[\s,;。:()\[\]]|[-–—](?:\s|$)|\.(?:\s|$))',normalized[end:]):continue
        tail=normalized[end:].lstrip()
        if normalized[end:].startswith(' ') and not re.match(r'[ \t]*\r?\n',value[ends[end-1]:]):
            if not re.match(r'(?:$|[,;。:()\[\]]|[-–—](?:\s|$)|\.(?:\s|$)|'+H3_IDENTITY_SOURCE+r'|<picture )',tail):continue
        if name in ambiguous:raise ValueError('主体定义名称在冻结资产库中有歧义，请使用明确的Picture标签。')
        return names[name],ends[end-1]
    return set(),0


def h3_defined_picture(clause,references):
    # Only the leading identity item establishes a subject. Names or pictures
    # in later actions ("holding", "watching", etc.) cannot repair an omission.
    identity=re.sub(r'^\s*(?:is\b\s*|[=:：]\s*|(?:是|为)\s*)?', '',clause,count=1,flags=re.I)
    identity=re.sub(r'^(?:(?:the|a|an)\s+)?(?:person|character|subject|object|prop|man|woman|figure)\s+(?='+H3_IDENTITY_SOURCE+r')', '',identity,count=1,flags=re.I)
    identity=re.sub(r'^'+H3_IDENTITY_SOURCE+r'\s*', '',identity,count=1,flags=re.I)
    pictures,end=h3_identity_token(identity,references)
    if len(pictures)>1:raise ValueError('主体定义名称对应多个冻结图片，请使用明确的Picture标签。')
    if not pictures:return None
    picture=next(iter(pictures))
    suffix=identity[end:]
    # A comma does not turn an explicit source annotation into an action.
    suffix=re.sub(r'^\s*[,，;；–—-]\s*(?='+H3_IDENTITY_SOURCE+r')', '',suffix,count=1,flags=re.I)
    suffix=re.split(r'[,，;；。\n]|\.(?=\s|$)',suffix,maxsplit=1)[0]
    annotation=re.sub(r'^\s*(?:[（(\[【]\s*)?(?:'+H3_IDENTITY_SOURCE+r'\s*[:：]?\s*|[=:：]\s*)?', '',suffix,count=1,flags=re.I)
    linked,_=h3_identity_token(annotation,references)
    if linked and linked!={picture}:raise ValueError('主体定义的名称与显式图片绑定不符。')
    return picture


def validate_h3_semantics(sections,shot,references,*,allow_names=True):
    """Check declared identity links and cut times against the frozen input."""
    import unicodedata
    visual={key:re.sub(r'<d>.*?</d>','',value,flags=re.S) for key,value in sections.items()}
    candidates=re.findall(r'[<＜][^<>＜＞]*[>＞]','\n'.join(visual.values()))
    tags={tag for tag in candidates if re.match(r'<\s*(?:Picture|Subject|Audio|Video)',unicodedata.normalize('NFKC',tag),re.I)}
    malformed={tag for tag in tags if not re.fullmatch(r'<(?:Picture|Subject|Audio|Video) [1-9]\d*>',tag)}
    if malformed:raise ValueError('H3引用标签格式不正确，请使用<Subject 1>或<Picture 1>等标准标签：'+','.join(sorted(malformed)))
    allowed={r.get(k) for r in references for k in ('label','picture') if r.get(k)}
    if tags-allowed:raise ValueError('正文引用了本次未绑定素材：'+','.join(sorted(tags-allowed)))
    subjects={r['label']:r.get('picture') for r in references if re.fullmatch(r'<Subject \d+>',r.get('label',''))}
    definitions=visual.get('subject_definitions','')
    markers=list(re.finditer(r'<Subject \d+>',definitions))
    mapped={}
    for i,marker in enumerate(markers):
        clause=definitions[marker.end():markers[i+1].start() if i+1<len(markers) else len(definitions)]
        picture=h3_defined_picture(clause,references if allow_names else [])
        if picture:
            if subjects.get(marker[0])!=picture:
                raise ValueError('主体定义与冻结素材绑定不符：'+marker[0]+' 应对应 '+str(subjects.get(marker[0])))
            mapped[marker[0]]=picture
    missing={tag for tag in tags if tag.startswith('<Subject ')}-set(mapped)
    if missing:raise ValueError('subject_definitions缺少主体与图片的定义：'+','.join(sorted(missing)))
    detailed=visual.get('detailed_description',visual.get('integrated_multimodal_description',''))
    shots=list(re.finditer(r'\[Shot (\d+)\]',detailed))
    if shots and [int(m[1]) for m in shots]!=list(range(1,len(shots)+1)):
        raise ValueError('H3镜头编号须从[Shot 1]开始连续递增')
    for marker in shots[1:]:
        if not re.match(r'\s*At \d{2}:[0-5]\d\.\d{3}(?!\d)',detailed[marker.end():]):
            raise ValueError('H3后续镜头使用[Shot N] At MM:SS.mmm切点')
    times=list(re.finditer(r'\bAt\s+(\d+):(\d+(?:\.\d+)?)',detailed))
    for marker in times:
        if not re.fullmatch(r'At \d{2}:[0-5]\d\.\d{3}',marker[0]):
            raise ValueError('H3切镜时间使用At MM:SS.mmm格式')
    cuts=prompt_content.h3_cut_points(detailed)
    duration=(shot or {}).get('generationDuration') or (shot or {}).get('duration')
    if cuts!=sorted(set(cuts)) or any(t<=0 or (duration and t>=duration) for t in cuts):
        raise ValueError('切镜时间须递增且在生成时长内')


def validate_compiled_h3(body,shot,compiled,references):
    """Validate a new video submission without rewriting its saved manuscript."""
    headings=list(re.finditer(r'(?m)^[ \t]*('+'|'.join((*H3_FIELDS,H3_INTEGRATED_FIELDS[0]))+r')[ \t]*:',body))
    sections={m[1]:body[m.end():headings[i+1].start() if i+1<len(headings) else len(body)].strip() for i,m in enumerate(headings)}
    if not headings:sections={'detailed_description':body}
    validate_h3_semantics(sections,shot,references,allow_names=False)


def validate_prompt_body(structured,shot,target,compiled,*,strict_h3=False,references=None):
    """Validate declared H3 sections, dialogue and timing, not acting quality."""
    if not (target or {}).get('isH3'):return
    body=structured['prompt']
    headings=list(re.finditer(r'(?m)^[ \t]*('+'|'.join((*H3_FIELDS,H3_INTEGRATED_FIELDS[0]))+r')[ \t]*:',body))
    six=h3_reference_route(compiled,target) or any(m[1] in H3_FIELDS[:4] for m in headings)
    if not headings and not six and not strict_h3:return  # Frozen legacy prose remains supported.
    required=H3_FIELDS if six else H3_INTEGRATED_FIELDS
    if [m[1] for m in headings]!=list(required):
        raise ValueError('H3正文需要按顺序各写一次'+('六个参考字段' if six else '三个综合字段')+'；原文已保留。')
    sections={m[1]:body[m.end():headings[i+1].start() if i+1<len(headings) else len(body)].strip() for i,m in enumerate(headings)}
    if any(not text for text in sections.values()):raise ValueError('H3正文字段不能留空；无配乐请写N/A，原文已保留。')
    if strict_h3:validate_h3_semantics(sections,shot,references or [])
    detailed=sections['detailed_description' if six else 'integrated_multimodal_description']
    def clean(value):
        value=re.sub(r'^\s*\[[^\]]+\]\s*','',value)
        return value.strip().strip('“”「」『』"').strip()
    expected=[]
    for line in script_dialogue.dialogue_lines((shot or {}).get('dialogue','')):
        match=re.match(r'^\s*[^：:]+[：:]\s*(.*)$',line,re.S)
        expected.append(clean(match[1] if match else line))
    spoken=[clean(x) for x in re.findall(r'<d>(.*?)</d>',detailed,re.S)]
    if spoken!=expected:raise ValueError('H3正文台词与当前镜头不一致（缺失、增加、改写或顺序变化）；原文已保留。')
    visual=clean(re.sub(r'<d>.*?</d>','',detailed,flags=re.S))
    if any(clean(caption) not in visual for caption in script_dialogue.on_screen_text((shot or {}).get('dialogue',''))):
        raise ValueError('H3正文需在发声标记之外保留画面字幕；字幕不应作为对白朗读或被省略，原文已保留。')
    # Only inspect declared time ranges, never infer timing from unrelated numbers.
    duration=(shot or {}).get('generationDuration') or (shot or {}).get('duration')
    if duration:
        ranges=re.findall(r'(\d+(?:\.\d+)?)\s*(?:s|秒)?\s*[–—~～\-至]\s*(\d+(?:\.\d+)?)\s*(?:s\b|秒)',detailed)
        if any(float(a)>float(b) or float(b)>duration+1e-6 for a,b in ranges):raise ValueError('H3正文时间范围超过当前生成时长；原文已保留。')
        params=structured.get('params')
        if isinstance(params,dict) and 'duration' in params:
            value=params['duration']
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value!=duration:
                raise ValueError('生成参数时长与当前镜头不一致；时长或拆段建议应留在issues/splitPlan。')


def looks_structured(text):
    """Distinguish attempted JSON from supported legacy prose before adoption."""
    clean=text.lstrip('\ufeff \t\r\n')
    # Models may prepend an explanation before a (possibly truncated) envelope.
    # Do not silently adopt that entire response as a legacy prose shot/prompt.
    # A quoted JSON property distinguishes it from ordinary {placeholders}.
    if re.search(r'```json\b|\{\s*"[^"\r\n]+"\s*:',clean,re.I):return True
    clean=re.sub(r'^```\s*','',clean)
    # Legacy H3 prose may start with [reference generation], not a JSON array.
    return clean.startswith('{') or bool(re.match(r'^\[\s*(?:$|[\[\]{"\d-]|true\b|false\b|null\b)',clean))


def prompt_result(text):
    """Accept the JSON envelope, or leave the original prose entirely intact."""
    clean=re.sub(r'^```(?:json)?\s*|\s*```$','',text.strip())
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('重复JSON键')
            result[key]=value
        return result
    # Real model replies can contain literal newlines inside strings. Decode
    # those bytes without changing words, quotes, missing keys or dialogue.
    decoder=json.JSONDecoder(strict=False,object_pairs_hook=unique)
    try:value=decoder.decode(clean)
    except json.JSONDecodeError as error:
        if error.msg!='Extra data':return None
        # Observed GrsAI envelope: fields closes after detailed_description,
        # the two sound fields close the root, then ,params/issues/splitPlan.
        # Accept only that exact misplaced-brace shape, with every key once.
        try:
            value,end=decoder.raw_decode(clean)
            if set(value)!=set(('fields',*H3_FIELDS[-2:])):return None
            suffix=clean[end:].lstrip()
            if not suffix.startswith(','):return None
            metadata=decoder.decode('{'+suffix[1:])
            if not isinstance(metadata,dict) or set(metadata)!={'params','issues','splitPlan'}:return None
            value={**value,**metadata}
        except (ValueError,TypeError):return None
    except (ValueError,TypeError):return None
    if isinstance(value,dict) and set(value)=={'fields','params','issues','splitPlan',*H3_FIELDS[-2:]}:
        fields=value['fields']
        if not isinstance(fields,dict) or set(fields)!=set(H3_FIELDS[:4]):return None
        value={**value,'fields':{**fields,**{k:value[k] for k in H3_FIELDS[-2:]}}}
        for key in H3_FIELDS[-2:]:value.pop(key)
    if isinstance(value,dict) and 'fields' in value:
        fields=value['fields']
        if 'prompt' in value or not isinstance(fields,dict):return None
        required=next((keys for keys in (H3_FIELDS,H3_INTEGRATED_FIELDS) if set(fields)==set(keys)),None)
        if required is None or any(not isinstance(fields[k],str) or not fields[k].strip() for k in required):return None
        value={**value,'prompt':'\n'.join(f'{k}: {fields[k].strip()}' for k in required)}
    if not isinstance(value,dict) or not isinstance(value.get('prompt'),str) or not value['prompt'].strip():return None
    params=value.get('params','');issues=value.get('issues',[]);plan=value.get('splitPlan')
    if not isinstance(params,(str,dict)) or not isinstance(issues,list) or any(not isinstance(x,str) for x in issues):return None
    if isinstance(params,str) and params.lstrip().startswith('{'):
        try:params=decoder.decode(params.strip())
        except (ValueError,TypeError):return None
        if not isinstance(params,dict):return None
    if plan is not None:
        if not isinstance(plan,list):return None
        for part in plan:
            if not isinstance(part,dict):return None
            duration=part.get('duration');actions=part.get('actions')
            if isinstance(duration,bool) or not isinstance(duration,(int,float)) or not math.isfinite(duration) or duration<=0:return None
            if not isinstance(actions,list) or any(not isinstance(x,str) for x in actions):return None
    return dict(prompt=value['prompt'].strip(),params=deepcopy(params),issues=deepcopy(issues),splitPlan=deepcopy(plan))


def validate_prompt_result(text,shot,target,compiled,max_length=None,require_structured=False,*,strict_h3=False,references=None,content_requirements=None):
    """Share the same checks between generation recovery and final adoption."""
    shot=prompt_content.projected_shot(shot,content_requirements)
    structured=prompt_result(text)
    if structured is None and (require_structured or looks_structured(text)):
        raise ValueError('生成结果的JSON或prompt/params/issues/splitPlan结构不正确，原文已保留；请修正后再采用。')
    body=structured['prompt'] if structured else text.strip()
    if not body:raise ValueError('生成提示词正文为空，原稿保持不变。')
    if structured:validate_prompt_body(structured,shot,target,compiled,strict_h3=strict_h3,references=references)
    if structured:prompt_content.validate(body,content_requirements,h3=bool((target or {}).get('isH3')),references=references)
    if max_length is not None and len(body)>max_length:
        raise ValueError('本镜生成提示词超过项目长度设置，正文已保留；请编辑后采用或调整长度设置。')
    if re.search(r'(?m)^\s*@\s*$',body):
        raise ValueError('当前单镜结果混入多段分镜，正文已保留，请整理当前镜的提示词。')
    return structured
