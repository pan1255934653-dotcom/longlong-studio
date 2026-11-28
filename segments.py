"""Local generation-segment planning. No provider calls or system instructions.

The historical shots collection continues to own jobs, candidates and edits.
internalShots are sequential camera plans, never additional generation targets.
Legacy shots are projected as one camera plan without rewriting stored records.
"""
import script_dialogue
from copy import deepcopy
import math
import re
from uuid import uuid4

TEXT_FIELDS = ('title', 'source', 'action', 'dialogue', 'opening', 'ending', 'framing',
               'sound', 'scene', 'timeLayer', 'transition', 'function', 'performance', 'emotion',
               'cast', 'propsText', 'staging', 'visualStyle', 'proseNotes')
CONTEXT_FIELDS = ('scene', 'cast', 'propsText', 'staging', 'visualStyle', 'proseNotes')


def number(value, label, minimum=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not minimum < value <= 3600:
        raise ValueError(label + '需要0到3600之间的有限秒数。')
    return value


def views(shot):
    if 'internalShots' in shot:
        rows = deepcopy(shot['internalShots'])
        import storyboard_prose as SP
        for row in rows:
            for key in CONTEXT_FIELDS:
                if key != 'proseNotes' and key not in row and shot.get(key):
                    row[key] = shot[key]
            notes = [SP.notes_for(shot, group=True), SP.notes_for(row)]
            if any(notes):
                row['proseNotes'] = '\n'.join(dict.fromkeys(line for note in notes for line in note.splitlines() if line.strip()))
        return rows
    row = {k: deepcopy(shot.get(k, '')) for k in TEXT_FIELDS}
    row.update(id='view-' + shot['id'], duration=shot['duration'], sourceShotId=shot['id'])
    for key in ('scriptLink', 'audioMediaId', 'audioOffset', 'speechDuration'):
        if key in shot: row[key] = deepcopy(shot[key])
    return [row]


def aggregate(rows):
    return dict(duration=round(sum(x['duration'] for x in rows), 6),
                **{key: '\n'.join(x.get(key, '') for x in rows if x.get(key, '')) for key in ('source', 'action', 'dialogue', 'sound')},
                opening=rows[0].get('opening', ''), ending=rows[-1].get('ending', ''),
                framing=' / '.join(dict.fromkeys(x.get('framing', '') for x in rows if x.get('framing'))))


def validate(shot):
    if 'internalShots' not in shot: return
    rows = shot['internalShots']
    if not isinstance(rows, list) or not rows: raise ValueError('生成段需要至少一个段内画面。')
    ids = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id'] or row['id'] in ids:
            raise ValueError('段内画面编号缺失或重复。')
        ids.add(row['id'])
        number(row.get('duration'), '段内画面时长')
        if any(not isinstance(row.get(k, ''), str) for k in TEXT_FIELDS): raise ValueError('段内画面内容需要文字。')
        if any(k in row for k in ('candidates', 'selectedId', 'internalShots')):
            raise ValueError('候选属于生成段；段内画面不能嵌套生成任务或候选。')
        if 'speechDuration' in row: number(row['speechDuration'], '实测发声时长')
    summary = aggregate(rows)
    if abs(summary['duration'] - shot['duration']) > 1e-6: raise ValueError('段内画面总时长必须等于生成段计划时长。')
    for key in ('source', 'action', 'dialogue', 'opening', 'ending', 'framing', 'sound'):
        if shot.get(key, '') != summary[key]: raise ValueError('生成段的' + key + '须与段内画面一致，请在段内编辑。')


def timeline(shot):
    cursor = 0
    rows = []
    for row in views(shot):
        end = round(cursor + row['duration'], 6)
        rows.append({**row, 'start': cursor, 'end': end})
        cursor = end
    return rows


def description(shot, style=''):
    """Compile user-authored camera data as ordinary request content."""
    if shot.get('storyboardText'):
        import storyboard_prose
        text = [style, storyboard_prose.format_shot(shot)] if style else [storyboard_prose.format_shot(shot)]
        for row in timeline(shot):
            notes = [f'{label}：{row[key]}' for key, label in
                     (('timeLayer', '时间层'), ('transition', '转场'), ('opening', '起态'), ('ending', '末态')) if row.get(key)]
            if notes:
                text.append(f'[{row["start"]:g}–{row["end"]:g}秒] ' + '；'.join(notes))
        return '\n'.join(text)
    text = [style, f'生成段：{shot["title"]}；计划时长 {shot["duration"]:g} 秒']
    for row in timeline(shot):
        text.append(f'[{row["start"]:g}–{row["end"]:g}秒] {row.get("framing", "")}')
        text.extend(f'{label}：{row[key]}' for key, label in (
            ('scene', '场景'), ('cast', '人物'), ('propsText', '物品'), ('staging', '站位'), ('visualStyle', '风格'),
            ('timeLayer', '时间层'), ('transition', '转场'), ('opening', '起态'),
            ('action', '画面与动作'), ('dialogue', '台词'), ('performance', '配音表演'), ('emotion', '情绪'),
            ('sound', '声音'), ('ending', '末态'), ('proseNotes', '补充要求')) if row.get(key))
    return '\n'.join(text)


def first_frame_description(project, shot):
    row = views(shot)[0]
    return f'{project.get("style", "")}，{project.get("ratio", "16:9")}。{row.get("framing", "")}\n{row.get("opening", "")}'


def speech_seconds(row):
    if row.get('speechDuration') is not None:
        return number(row['speechDuration'], '实测发声时长'), 'measured'

    # A density estimate only: speaker names and screen captions are not speech.
    text = ''.join(re.sub(r'^\s*[^：:]+[：:]\s*', '', x) for x in script_dialogue.dialogue_lines(row.get('dialogue', '')))
    units = len(re.findall(r'[\u4e00-\u9fff]|[A-Za-z0-9]+', text))
    pauses = len(re.findall(r'[，。！？；…,.!?;]', text))
    return round(units / 4 + pauses * .12, 2), 'estimated'


def diagnostics(shots, schema=None):
    warnings = []
    for i, shot in enumerate(shots):
        for j, row in enumerate(views(shot)):
            seconds, origin = speech_seconds(row)
            if seconds > row['duration'] + .05:
                warnings.append(f'第{i+1}段画面{j+1}：声音{seconds:g}秒（' + ('实测' if origin == 'measured' else '估算') + f'）超过画面{row["duration"]:g}秒，可延长或在段内安排跨画面发声。')
        if schema:
            try: generation_duration(shot['duration'], schema)
            except ValueError as error: warnings.append(f'第{i+1}段：{error}')
        rows = views(shot)
        for a, b in zip(rows, rows[1:]):
            if a.get('ending') and b.get('opening') and a['ending'] != b['opening']:
                warnings.append(f'第{i+1}段「{a.get("title", "")}」到「{b.get("title", "")}」的计划末态/起态不同，请核对衔接或转场。')
    return list(dict.fromkeys(warnings))


def generation_duration(duration, schema):
    if not schema: return duration
    choices = schema.get('enum')
    if choices:
        allowed = sorted(number(x, '模型时长') for x in choices)
        value = next((x for x in allowed if x >= duration), None)
    else:
        value = max(duration, schema.get('min', duration))
        if schema.get('type') == 'integer': value = math.ceil(value - 1e-9)
        if value > schema.get('max', 3600): value = None
    if value is None: raise ValueError('计划内容超过所选路线时长范围，请在画面边界拆段。')
    return value


def compose(sources, rows=None):
    import storyboard as SB
    rows = deepcopy(rows if rows is not None else [r for s in sources for r in views(s)])
    # Same inputs can carry repeated view IDs after a user duplicates a segment.
    seen = set()
    for row in rows:
        if row['id'] in seen: row['id'] = uuid4().hex
        seen.add(row['id'])
    common = {k: rows[0][k] for k in CONTEXT_FIELDS if rows[0].get(k) and all(r.get(k) == rows[0][k] for r in rows)}
    result = SB.new_shot(dict(title=' / '.join(dict.fromkeys(r.get('title') or '画面' for r in rows)), **aggregate(rows), **common, internalShots=rows))
    if any(s.get('storyboardText') for s in sources):
        import storyboard_prose as SP
        result['storyboardText'] = SP.format_shot(result)
        result['storyboardContent'] = SP.content(result)
    result['derivedFrom'] = [s['id'] for s in sources]
    result['referenceBindings'] = []
    for source in sources:
        for ref in source.get('referenceBindings', []):
            if ref not in result['referenceBindings']: result['referenceBindings'].append(deepcopy(ref))
    result['referenceIds'] = list(dict.fromkeys([r['assetId'] for r in result['referenceBindings'] if r.get('assetId')] + [a for s in sources for a in s.get('referenceIds', [])]))
    included={k for s in sources for k,v in s.get('referenceBindingDecisions',{}).items() if v=='include'}
    excluded={k for s in sources for k,v in s.get('referenceBindingDecisions',{}).items() if v=='exclude'} - included - set(result['referenceIds'])
    if included or excluded:result['referenceBindingDecisions']={**{k:'exclude' for k in excluded},**{k:'include' for k in included}}
    result['stale'] = True
    result['staleReason'] = '生成段已重新编排，请核对段内时间与描述；来源素材保留在原方案。'
    return result


def plan(shots, options, schema=None):
    """Preserve camera order and text; boundaries follow explicit scene/layer and capacity.

    This is local arrangement of an existing camera plan, not semantic AI planning.
    Unlabelled context stays together. It never splits a line or invents actions.
    """
    mode = options.get('mode', 'group')
    selected = options.get('shotIds') or [s['id'] for s in shots]
    if not isinstance(selected,list) or any(not isinstance(x,str) for x in selected):raise ValueError('shotIds需要生成段编号数组。')
    ids = set(selected)
    chosen = [s for s in shots if s['id'] in ids]
    if not chosen or len(chosen) != len(ids): raise ValueError('请选择当前方案中存在的生成段。')
    if any(s.get('shotType') == 'insert' or s.get('insertFor') in ids for s in shots if s['id'] in ids or s.get('insertFor') in ids):
        raise ValueError('选中内容包含覆盖式插镜，请保留原方案并先明确它的段内时间，不能当作顺序画面合并。')
    positions = [shots.index(s) for s in chosen]
    if positions != list(range(positions[0], positions[-1] + 1)): raise ValueError('只能编排相邻生成段。')
    groups = []
    warnings = []
    if mode == 'split':
        if len(chosen) != 1: raise ValueError('拆段需要选择一个生成段。')
        rows = views(chosen[0]); at = options.get('splitAt')
        if isinstance(at, bool) or not isinstance(at, int) or not 0 < at < len(rows): raise ValueError('请选择两个段内画面之间的拆分点。')
        groups = [(chosen, rows[:at]), (chosen, rows[at:])]
    elif mode == 'merge':
        if len(chosen) < 2: raise ValueError('合段需要至少两个相邻生成段。')
        groups = [(chosen, [r for s in chosen for r in views(s)])]
    elif mode == 'group':
        capacity = options.get('capacity') or (max(schema['enum']) if schema and schema.get('enum') else (schema or {}).get('max'))
        number(capacity, '本次段容量')
        if schema: generation_duration(capacity, schema)
        group_rows = []; sources = []; duration = 0; previous = None
        for s in chosen:
            for row in views(s):
                row['sourceDuration'] = row.get('sourceDuration', row['duration'])
                if options.get('adjustTiming'):
                    seconds, origin = speech_seconds(row)
                    row['duration'] = max(row['duration'], seconds)
                    row['timingBasis'] = origin if seconds > row['sourceDuration'] else 'source'
                boundary = previous and any(row.get(k) and previous.get(k) and row[k] != previous[k] for k in ('scene', 'timeLayer'))
                if group_rows and (duration + row['duration'] > capacity + 1e-6 or boundary):
                    groups.append((sources, group_rows)); group_rows = []; sources = []; duration = 0
                if row['duration'] > capacity + 1e-6: raise ValueError(f'「{row.get("title", "画面")}」需要{row["duration"]:g}秒，超过本次容量{capacity:g}秒；请先调整这个画面的动作或发声边界。')
                group_rows.append(row); duration += row['duration']; previous = row
                if s not in sources: sources.append(s)
        if group_rows: groups.append((sources, group_rows))
    else: raise ValueError('不支持的生成段操作。')
    output = []
    for sources, rows in groups:
        comparable = [{k:v for k,v in r.items() if k not in ('sourceDuration','timingBasis')} for r in rows]
        original = [{k:v for k,v in r.items() if k not in ('sourceDuration','timingBasis')} for r in views(sources[0])]
        if len(sources) == 1 and comparable == original:
            segment = deepcopy(sources[0])
        else:
            segment = compose(sources, rows)
            if any(s.get('candidates') for s in sources): warnings.append('重新编排的段需要整段候选；原候选与选用保留在原方案。')
            if any(s.get('audioMediaId') for s in sources): warnings.append('来源独立音轨保留在段内记录与原方案；新段的配音需按新时间重新安排。')
        value = generation_duration(segment['duration'], schema)
        if value != segment['duration']: segment['generationDuration'] = value
        elif schema or segment['id'] not in ids: segment.pop('generationDuration', None)
        output.append(segment)
    result = deepcopy(shots[:positions[0]]) + output + deepcopy(shots[positions[-1]+1:])
    before = sum(s['duration'] for s in shots if s.get('shotType') != 'insert')
    after = sum(s['duration'] for s in result if s.get('shotType') != 'insert')
    return dict(shots=result, segmentCount=len(result), internalShotCount=sum(len(views(s)) for s in result),
                previousDuration=round(before, 6), plannedDuration=round(after, 6),
                generationDuration=round(sum(s.get('generationDuration') or s['duration'] for s in result), 6),
                durationDelta=round(after-before, 6), warnings=list(dict.fromkeys(warnings + diagnostics(result, schema))),
                timing='estimated' if options.get('adjustTiming') else 'source', durationSchema=schema)
