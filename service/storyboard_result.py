"""Interpret and review frozen storyboard and novel results before adoption."""
from copy import deepcopy
from datetime import datetime
import hashlib
import re

import model_result
import storyboard as SB
import text_contracts as TC


EPISODE_MARKER=re.compile(r'(?m)^\s*(?:#{1,4}\s*)?第\s*([0-9零〇一二三四五六七八九十百千两]+)\s*[集章][^\n]*')


def episode_number(value):
    """Read numeric identities without requiring a particular title spelling."""
    if isinstance(value,bool):return None
    if isinstance(value,int):return value if value>0 else None
    if not isinstance(value,str):return None
    match=re.search(r'第\s*([0-9零〇一二三四五六七八九十百千两]+)\s*[集章]',value)
    raw=match.group(1) if match else value.strip()
    if raw.isdecimal():return int(raw) if int(raw)>0 else None
    digits={c:i for i,c in enumerate('零一二三四五六七八九')};digits.update(〇=0,两=2)
    if not raw or any(c not in digits and c not in '十百千' for c in raw):return None
    if not any(c in raw for c in '十百千'):
        number=int(''.join(str(digits[c]) for c in raw))
    else:
        number=0;current=0
        for char in raw:
            if char in digits:current=digits[char]
            else:number+=(current or 1)*{'十':10,'百':100,'千':1000}[char];current=0
        number+=current
    return number if number>0 else None


def novel_expectation(expected,script):
    source=list(dict.fromkeys(episode_number(m.group()) for m in EPISODE_MARKER.finditer(script)))
    if expected is None:
        return dict(expectedEpisodeNumbers=source) if source else {}
    if isinstance(expected,int) and not isinstance(expected,bool) and expected>0:
        return dict(expectedEpisodeCount=expected,**(dict(expectedEpisodeNumbers=source) if source else {}))
    if isinstance(expected,list) and expected:
        numbers=[episode_number(x) for x in expected]
        if all(n is not None for n in numbers) and len(set(numbers))==len(numbers):return dict(expectedEpisodeNumbers=numbers)
    raise ValueError('expectedEpisodes应为正整数集数或不重复的分集编号数组。')


def validate_novel(generated,snapshot):
    numbers=[episode_number(part['name']) for part in generated]
    if not numbers or any(n is None for n in numbers):raise ValueError('小说输出缺少有效分集标题。已有正文保留，可继续生成或整理后导入分镜。')
    if len(set(numbers))!=len(numbers):raise ValueError('小说输出有重复集号，已有正文保留，请整理分集后采用。')
    expected=snapshot.get('expectedEpisodeNumbers')
    count=snapshot.get('expectedEpisodeCount')
    if expected and numbers!=expected:
        missing=[n for n in expected if n not in numbers];unexpected=[n for n in numbers if n not in expected]
        details=('缺少第'+','.join(map(str,missing))+'集；' if missing else '')+('混入第'+','.join(map(str,unexpected))+'集；' if unexpected else '')
        raise ValueError('小说分集与当前输入不符：'+(details or '输出集号顺序不同；')+'已有正文保留，可继续生成或整理后采用。')
    if count is not None and len(numbers)!=count:raise ValueError(f'小说应输出{count}集，实际{len(numbers)}集；已有正文保留，可继续生成或整理后采用。')
    if any(not part['shots'] for part in generated):raise ValueError('小说输出包含只有标题的空分集，已有正文保留。')


def generated_parts(job):
    result=job.get('result') or dict(text=job.get('partial',''))
    text=result['text'];generated=[]
    if TC.active(job):TC.validate(text,job)
    try:
        parsed=model_result.parse_json(text,allow_preamble=True)
    except (ValueError,TypeError):
        if SB.looks_structured(text):raise ValueError('生成结果的JSON不完整或格式错误，原文已保留；请修正后再采用。') from None
        parsed=None
    if parsed is not None:
        if isinstance(parsed,dict) and not any(key in parsed for key in ('shots','episodes')):
            raise ValueError('尚未识别分镜列表，原始结果已保留；不能将未知字段当成空分镜。')
        context={k:deepcopy(v) for k,v in parsed.items() if k not in {'shots','episodes'}} if isinstance(parsed,dict) else {}
        if isinstance(parsed,dict) and isinstance(parsed.get('episodes'),list):
            for part in parsed['episodes']:
                if not isinstance(part,dict) or not isinstance(part.get('shots',[]),list):raise ValueError('输出分集需要对象及shots数组；原模型正文仍保留。')
                local_context={k:deepcopy(v) for k,v in part.items() if k not in {'shots','name','title','number'}}
                generated.append(dict(name=part.get('name') or part.get('title') or str(part.get('number','生成分集')),shots=SB.shots_from(part.get('shots',[])),storyboardContext={**context,**local_context},script=part.get('script','')))
        else:
            shots=parsed.get('shots',[]) if isinstance(parsed,dict) else parsed
            if not isinstance(shots,list):raise ValueError('输出分镜需要shots数组；原模型正文仍保留。')
            generated=[dict(name='生成方案 '+datetime.now().strftime('%H:%M'),shots=SB.shots_from(shots),storyboardContext=context)]
    else:
        import storyboard_prose as SP
        if job['operation']=='split' and SP.GROUP.search(text):
            generated=[dict(name='生成方案',shots=SB.shots_from(SP.parse(text)))]
            schema=(job['request'].get('target') or {}).get('durationSchema')
            if schema:
                import segments
                for shot in generated[0]['shots']:
                    duration=segments.generation_duration(shot['duration'],schema)
                    if duration!=shot['duration']:shot['generationDuration']=duration
            SB.validate_generated_timeline(generated[0]['shots'])
            SB.validate_generation_durations(generated[0]['shots'],job['request'].get('target'))
            return generated
        if job['operation']=='split' and job['request'].get('template',{}).get('outputFormat')=='screenplay':
            raise ValueError('分镜正文缺少带秒数的分组标题，完整正文已保留，可在原位修正。')
        markers=list(EPISODE_MARKER.finditer(text))
        if job['operation']=='novel' and not markers:raise ValueError('小说输出缺少分集标题。已有正文保留，可继续生成或整理后导入分镜。')
        sections=[(m.group().strip(),text[m.end():markers[i+1].start() if i+1<len(markers) else len(text)]) for i,m in enumerate(markers)] if markers else [('生成方案',text)]
        for title,body in sections:
            pieces=[x.strip() for x in re.split(r'(?m)^\s*@\s*$',body) if x.strip()]
            generated.append(dict(name=title,script=body.strip(),shots=[SB.new_shot(dict(title=f'镜头{i+1}',action=x,source=x)) for i,x in enumerate(pieces)]))
    if job['operation']=='novel':validate_novel(generated,job['snapshot'])
    if job['operation']=='split':
        for part in generated:
            SB.validate_generated_timeline(part['shots'])
            SB.validate_generation_durations(part['shots'],job['request'].get('target'))
    if not generated or not any(e['shots'] for e in generated):raise ValueError('输出里没有可导入分镜，原文和模型正文已保留。')
    return generated


def result_hash(job):
    return hashlib.sha256(((job.get('result') or {}).get('text') or job.get('partial') or '').encode()).hexdigest()


def warning_shots(text, bases=(), warnings=None, existing_ids=()):
    import storyboard_prose as SP
    report = SP.review(text, bases)
    messages = list(dict.fromkeys([*(warnings or []), *(i['message'] for i in report['issues'])]))
    messages = [message for message in messages if not any(other != message and other.startswith(message) for other in messages)]
    if warnings is not None:
        warnings[:] = messages
    shots = SB.shots_from(report['shots'], existing_ids)
    for shot in shots:
        shot['issues'].extend(SB.issue(message, source='import_format') for message in messages)
    return shots


def reviewed_parts(draft, job, *, allow_warnings=False, warnings=None):
    if not allow_warnings:
        return strict_reviewed_parts(draft, job)
    # Identity and saved-state checks remain errors; only content diagnostics
    # become warnings on the explicit editor-to-workbench path.
    if draft.get('sourceResultSha256') != result_hash(job):
        raise ValueError('生成结果已变化，请重新打开这版分镜。')
    text = draft.get('sourceText', draft.get('reviewText'))
    if isinstance(text, str) and not re.sub(r'(?m)^\s*@\s*$', '', text).strip():
        raise ValueError('请至少保留一个分镜。')
    warnings = warnings if warnings is not None else []
    try:
        if 'sourceText' in draft:
            text = draft['sourceText']
            if not isinstance(text, str) or not text.strip():
                raise ValueError('请至少保留一个分镜。')
            return generated_parts({**job, 'result': {'text': text}})
        return strict_reviewed_parts(draft, job)
    except SB.SplitDurationLimitError:
        raise
    except ValueError as error:
        import storyboard_prose as SP
        parts = draft.get('parts') or []
        text = draft.get('sourceText', draft.get('reviewText', SP.format_parts(parts)))
        warnings.append(str(error))
        shots = warning_shots(text, [s for part in parts for s in part['shots']], warnings)
        SB.validate_split_duration_limit(shots, job['request'].get('target'))
        owners = {s['id']: i for i, part in enumerate(parts) for s in part['shots']}
        result, previous = [], 0
        for shot in shots:
            owner = owners.get(shot.get('sourceId'), previous)
            if not result or owner != previous:
                result.append({**deepcopy(parts[owner] if parts else {'name': '分镜方案'}), 'shots': []})
            result[-1]['shots'].append(shot)
            previous = owner
        return result


def strict_reviewed_parts(draft, job):
    """Validate user edits without rewriting the frozen model response."""
    if draft.get('sourceResultSha256') != result_hash(job):
        raise ValueError('生成结果已变化，请重新打开这版分镜。')
    if 'sourceText' in draft:
        raise ValueError('请先修正收到的正文并重新核对，解析成分镜后再确认。')
    if isinstance(draft.get('recoveredText'), str):
        if TC.active(job):
            TC.validate(draft['recoveredText'], job)
    parts = draft.get('parts')
    if not isinstance(parts, list) or not parts:
        raise ValueError('请至少保留一个分镜。')
    if 'reviewText' in draft:
        from storyboard_text import parse_review_text
        parts = parse_review_text(draft['reviewText'], parts)
        import storyboard_prose as SP
        schema=(job['request'].get('target') or {}).get('durationSchema')
        if schema and SP.GROUP.search(draft['reviewText']):
            import segments
            for part in parts:
                for row in part['shots']:
                    if 'generationDuration' not in row:
                        duration=segments.generation_duration(row['duration'],schema)
                        if duration!=row['duration']:row['generationDuration']=duration
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get('shots'), list):
            raise ValueError('分镜内容格式不正确。')
        for row in part['shots']:
            if not isinstance(row, dict) or any(not isinstance(row.get(k, ''), str) for k in
                    ('title', 'source', 'action', 'dialogue', 'opening', 'ending', 'framing', 'sound', 'scene', 'timeLayer', 'transition', 'cutReason', 'function')):
                raise ValueError('分镜画面、台词和机位等内容需要文字。')
    # Text may move a main shot and its insert into different section runs.
    # Resolve IDs and validate the complete plan before restoring its contexts.
    shots = SB.shots_from([row for part in parts for row in part['shots']])
    if not shots:
        raise ValueError('请至少保留一个分镜。')
    SB.validate_generated_timeline(shots)
    SB.validate_generation_durations(shots, job['request'].get('target'))
    result, offset = [], 0
    for part in parts:
        count = len(part['shots'])
        result.append({**deepcopy(part), 'shots': shots[offset:offset+count]})
        offset += count
    return result
