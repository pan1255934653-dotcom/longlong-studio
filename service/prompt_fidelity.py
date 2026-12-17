"""Compile source-owned storyboard candidates without rewriting model instructions.

The model reply is retained as a separate suggestion.  It never supplies an
executable field of this candidate: even an extra sentence in a summary can
contradict an otherwise faithfully preserved action.
"""
import script_dialogue
from copy import deepcopy
import hashlib
import json
import math
import re

import prompt_content as PC

import storyboard_prose as SP


POLICY = 'storyboard-faithful-v1'
VIEW_FIELDS = ('framing', 'action', 'opening', 'ending', 'staging', 'performance',
               'emotion', 'sound', 'proseNotes', 'scene', 'cast', 'propsText',
               'visualStyle', 'transition', 'timeLayer')
CONTEXT_FIELDS = ('scene', 'cast', 'propsText', 'staging', 'visualStyle', 'proseNotes')
SEGMENT_FIELDS = ('transition', 'timeLayer')
LABELS = dict(scene='场景', cast='人物设定', propsText='物品', staging='站位',
              visualStyle='风格', framing='机位与景别', action='动作', opening='起始',
              ending='落点', performance='表演', emotion='情绪', sound='音效',
              proseNotes='补充', transition='转场', timeLayer='时间层')
REFERENCE_FIELDS = ('type', 'slot', 'assetId', 'mediaId', 'name', 'role', 'picture',
                    'label', 'identityNames', 'ambiguousIdentityNames')
SPEECH_QUOTE_PREFIX = re.compile(
    r'(?:(?<![A-Za-z])(?:says?|said|speaks?|spoke|whispers?|whispered|asks?|asked|answers?|answered|replies|shouts?|yells?)\s*[:：]?|'
    r'(?:说道|说|问道|问|回答|低语|喊道|喊|叫道|叫)\s*[:：])\s*$', re.I)


def digest(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(text.encode()).hexdigest()


def _text(value):
    return value if isinstance(value, str) else ''


def _duration(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError('分镜保真候选需要每个画面的明确正数时长。')
    # The existing H3 cut protocol has millisecond precision; never round a
    # source cut silently to fit it.
    if abs(value * 1000 - round(value * 1000)) > 1e-6:
        raise ValueError('分镜切点精度超过毫秒，需先确认时间安排。')
    return value


def _segment_directives(shot):
    """Parent-only director decisions are not aggregates of internal views."""
    if not shot.get('internalShots'):
        return {}
    values = {key: shot[key] for key in SEGMENT_FIELDS
              if isinstance(shot.get(key), str) and shot[key].strip()}
    actions = [value for value in shot.get('keyActions') or []
               if isinstance(value, str) and value.strip()]
    if actions:
        values['keyActions'] = actions
    return values


def _segment_text(directives):
    lines = ['全段关键动作：' + action for action in directives.get('keyActions', [])]
    lines.extend('全段' + LABELS[key] + '：' + directives[key]
                 for key in SEGMENT_FIELDS if directives.get(key))
    return '\n'.join(lines)


def freeze(shot, references=(), target=None, source_notes=None, *, project=None):
    """Freeze only this request's source, without changing the stored shot.

    ``source_notes`` may carry a parser inspection's ``groups``/``issues`` or
    the selected group's ``declaredDuration`` for an explicit recovery.
    """
    if not isinstance(shot, dict):
        raise ValueError('分镜保真候选缺少分镜内容。')
    source = deepcopy(shot)
    rows = source.get('internalShots') or [source]
    if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError('分镜保真候选需要顺序画面。')
    for row in [source, *rows]:
        for key in (*VIEW_FIELDS, 'title', 'dialogue'):
            if key in row and row[key] is None:
                row[key] = ''
    requirements = PC.prepare(source)
    turns = deepcopy(requirements['dialogueSources'])
    if len(rows) == 1:
        for turn in turns:
            turn['view'] = 1
    elif any(not turn.get('view') for turn in turns):
        raise ValueError('整体对白尚未对应具体画面，请在分镜中确认对白归属后再优化。')
    context = {key: _text(source.get(key)) for key in CONTEXT_FIELDS}
    segment_directives = _segment_directives(source)
    views, cursor = [], 0
    for i, row in enumerate(rows, 1):
        duration = _duration(row.get('duration'))
        end = round(cursor + duration, 6)
        view = dict(id=row.get('id'), ordinal=i, start=cursor, end=end, duration=duration,
                    **{key: _text(row.get(key)) for key in VIEW_FIELDS})
        view['keyActions'] = [item for item in row.get('keyActions') or [] if isinstance(item, str)]
        view['dialogue'] = [deepcopy(turn) for turn in turns if turn.get('view') == i]
        view['onScreenText'] = script_dialogue.on_screen_text(row.get('dialogue', ''))
        view['sourceHash'] = digest(view)
        views.append(view)
        cursor = end
    if abs(cursor - _duration(source.get('duration'))) > 1e-6:
        raise ValueError('分镜标题时长与全部画面合计不一致，请先确认恢复后的时间安排。')
    generation_duration = _duration(source.get('generationDuration') or cursor)
    if generation_duration < cursor:
        raise ValueError('生成时长不能短于保留的分镜时间轴。')
    if not any(view['action'].strip() or view['framing'].strip() for view in views):
        raise ValueError('分镜尚无可保留的动作或镜头内容。')
    refs = [{key: deepcopy(ref[key]) for key in REFERENCE_FIELDS if key in ref}
            for ref in references if isinstance(ref, dict)]
    for ref in refs:
        if ref.get('type') == 'image':
            if not re.fullmatch(r'<Picture [1-9]\d*>', ref.get('picture', '')):
                raise ValueError('冻结图片缺少正确的 Picture 编号。')
            if not re.fullmatch(r'<(?:Picture|Subject) [1-9]\d*>', ref.get('label', '')):
                raise ValueError('冻结图片缺少正确的身份引用编号。')
        elif ref.get('type') in {'audio', 'video'}:
            tag = 'Audio' if ref['type'] == 'audio' else 'Video'
            if not re.fullmatch(r'<' + tag + r' [1-9]\d*>', ref.get('label', '')):
                raise ValueError('冻结媒体缺少正确的引用编号。')
    six = any(ref.get('type') != 'image' or ref.get('role', 'reference') == 'reference' for ref in refs)
    authored_text = _text(source.get('storyboardText')) or SP.format_shot(source)
    # Some old snapshots cached an entire group document on each internal
    # view.  Bypass only those cache-validity markers on a private projection:
    # sourceText must be one parseable group, not nested group headings.
    readable = deepcopy(source)
    for row in [readable, *(readable.get('internalShots') or [])]:
        row.pop('storyboardContent', None)
    if segment_directives:
        readable['proseNotes'] = '\n'.join(filter(None, [readable.get('proseNotes', ''),
                                                        _segment_text(segment_directives)]))
    result = dict(version=1, renderRevision=2, policy=POLICY, sourceText=SP.format_shot(readable),
                  authoredSourceText=authored_text, context=context,
                  views=views, references=refs, target=deepcopy(target or {}),
                  sound=_text(source.get('sound')),
                  onScreenText=[text for text in script_dialogue.on_screen_text(source.get('dialogue', ''))
                                if not any(text in view['onScreenText'] for view in views)],
                  duration=cursor, generationDuration=generation_duration, sixFields=six,
                  contentRequirements=requirements, sourceNotes=deepcopy(source_notes or {}),
                  currentDraftHash=digest(_text(source.get('prompt'))),
                  currentDraftOrigin=source.get('promptOrigin', 'draft'))
    # Omit an empty addition so existing frozen requests and their source hash
    # retain their exact rendering; never infer new facts into old candidates.
    if segment_directives:
        result['segmentDirectives'] = segment_directives
    if project is not None:
        # This policy is frozen only for newly built candidates. Old requests
        # keep their original rendering, including before/after adoption checks.
        result['referencePolicy'] = _reference_policy(result, source, project)
    result['sourceHash'] = digest({key: value for key, value in result.items()
                                 if key not in {'currentDraftHash', 'currentDraftOrigin'}})
    return result


def _mixed_short_name(name):
    """A named Chinese object followed by a complete Latin proper-name token."""
    match = re.fullmatch(r'.*[\u3400-\u9fff]\s*([A-Za-z][A-Za-z0-9\'’\-]{2,})', name or '')
    return match[1] if match else None


def _visual_local_name(text, left, right, names):
    import reference_resolution as RR
    boundaries = []
    for name in names:
        if not name:
            continue
        pattern = (r'(?<![A-Za-z0-9_])' if re.match(r'[A-Za-z0-9_]', name) else '') + re.escape(name)
        pattern += r'(?![A-Za-z0-9_])' if re.search(r'[A-Za-z0-9_]$', name) else ''
        boundaries.extend(m.start() for m in re.finditer(pattern, text, re.I) if m.start() >= right)
    boundaries.extend(m.start() for m in re.finditer(r'<(?:Picture|Subject|Audio|Video) \d+>', text) if m.start() >= right)
    return RR.visual_occurrence(text, left, right, 'prop', 'staging',
                                next_start=min(boundaries, default=len(text)))


def _reference_policy(frozen, source, project):
    import asset_identity as I
    refs = [{key: ref.get(key) for key in ('type', 'slot', 'assetId', 'mediaId', 'name')}
            for ref in frozen['references']]
    policy = dict(version=1, episodeId=project.get('activeEpisodeId'), references=refs, localAliases=[])
    # Keep evidence in this source only. A quoted name or a voice direction
    # cannot establish the identity of a visible object.
    passages = [_without_speech_notes(value) for value in frozen['context'].values()]
    passages += [_without_speech_notes(view[key]) for view in frozen['views']
                 for key in VIEW_FIELDS if key not in {'performance', 'emotion'}]
    passages += list(frozen.get('segmentDirectives', {}).get('keyActions', []))
    assets = project.get('assets', [])
    names = {}
    for asset in assets:
        if asset.get('kind') == 'voice':
            continue
        # Unconfirmed competitors still make a new local nickname ambiguous;
        # they are never promoted to aliases or used to choose a new asset.
        for name in [*I.matching_names(asset, project.get('activeEpisodeId')),
                     *(v.get('name') for v in asset.get('nameVariants', []) if isinstance(v, dict))]:
            if isinstance(name, str):
                names.setdefault(I.key(name), set()).add(asset['id'])
                short = _mixed_short_name(name)
                if short:
                    names.setdefault(I.key(short), set()).add(asset['id'])
    for ref in refs:
        name = ref.get('name') or ''
        short = _mixed_short_name(name)
        asset = next((a for a in assets if a['id'] == ref.get('assetId')), {})
        same_asset = [r for r in source.get('referenceBindings', [])
                      if r.get('assetId') == ref.get('assetId') and r.get('role') != 'reference_audio']
        if (ref['type'] != 'image' or asset.get('kind') != 'prop' or not short or
                source.get('referenceBindingDecisions', {}).get(ref['assetId']) == 'exclude' or
                len({r.get('mediaId') for r in same_asset}) != 1 or
                ref['mediaId'] not in {r.get('mediaId') for r in same_asset} or
                I.key(name) not in {I.key(n) for n in I.matching_names(asset, project.get('activeEpisodeId'))} or
                names.get(I.key(short), set()) != {ref['assetId']}):
            continue
        full_evidence = short_evidence = None
        for passage in passages:
            protected = I.protected_spans(passage)+_screen_text_spans(passage)
            full_spans = [m.span() for m in re.finditer(re.escape(name), passage)]
            for left, right in full_spans:
                if not any(left<b and right>a for a,b in protected) and _visual_local_name(passage, left, right, [*names, short]):
                    full_evidence = passage
                    break
            for match in re.finditer(r'(?<![A-Za-z0-9_])' + re.escape(short) + r'(?![A-Za-z0-9_])', passage):
                left, right = match.span()
                if any(left < b and right > a for a, b in [*protected, *full_spans]):
                    continue
                if _visual_local_name(passage, left, right, [*names, short]):
                    short_evidence = passage
                    break
        if full_evidence and short_evidence:
            policy['localAliases'].append(dict(name=short, fullName=name, assetId=ref['assetId'],
                mediaId=ref['mediaId'], evidence=dict(fullName=full_evidence, shortName=short_evidence)))
    return policy


def _project_local_references(text, frozen):
    """Apply source-proven local names only while assembling a new candidate."""
    import asset_identity as I
    policy = frozen.get('referencePolicy') or {}
    if policy.get('version') != 1:
        return text
    replacements = []
    protected = I.protected_spans(text)+_screen_text_spans(text)
    names = [name for ref in frozen['references']
             for name in [ref.get('name'), *ref.get('identityNames', [])] if name]
    names.extend(alias['name'] for alias in policy.get('localAliases', []))
    for alias in policy.get('localAliases', []):
        ref = next((r for r in policy['references'] if r.get('type') == 'image' and
                    r.get('assetId') == alias['assetId'] and r.get('mediaId') == alias['mediaId'] and
                    r.get('name') == alias['fullName']), None)
        if ref is None:
            continue
        full_spans = [m.span() for m in re.finditer(re.escape(alias['fullName']), text)]
        for match in re.finditer(r'(?<![A-Za-z0-9_])' + re.escape(alias['name']) + r'(?![A-Za-z0-9_])', text):
            left, right = match.span()
            if any(left < b and right > a for a, b in [*protected, *full_spans]):
                continue
            if _visual_local_name(text, left, right, names):
                replacements.append((left, right, f'<Picture {ref["slot"]}>'))
    for left, right, value in sorted(set(replacements), reverse=True):
        text = text[:left] + value + text[right:]
    return text


def _screen_text_spans(text):
    return [m.span() for m in re.finditer(r'(?m)^[ \t]*(?:全段)?(?:画面)?字幕[：:][^\n]*',text)]


def _without_speech_notes(value):
    """Speech is rendered once from the source ledger, never from note copies."""
    value = re.sub(r'【配音指令[：:][\s\S]*?】', '', value)
    return '\n'.join(line for line in value.splitlines()
                     if not re.match(r'^\s*配音指令\s*[:：]', line)).strip()


def _direction(value):
    pieces = re.split(r'[|｜]', value)
    return '｜'.join(piece.strip() for piece in pieces
                    if piece.strip() and not re.match(r'\s*(?:对白|VoiceID)\s*[:：]', piece, re.I))


def _language(turn, view):
    text = turn['text']
    existing = re.match(r'^\s*\[([^\]]+)\]', text)
    if existing:
        return existing[1]
    direction = turn.get('direction', '') + '\n' + view.get('performance', '')
    for label, pattern in [('日语', r'日语|日本語|Japanese'), ('英语', r'英语|English'),
                           ('中文', r'中文|普通话|Mandarin|Chinese'), ('韩语', r'韩语|Korean')]:
        if re.search(pattern, direction, re.I):
            return label
    if re.search(r'[\u3040-\u30ff]', text):
        return '日语'
    if re.search(r'[\uac00-\ud7af]', text):
        return '韩语'
    return '原文'


def _clock(value):
    milliseconds = round(value * 1000)
    minutes, milliseconds = divmod(milliseconds, 60000)
    seconds, milliseconds = divmod(milliseconds, 1000)
    return f'{minutes:02d}:{seconds:02d}.{milliseconds:03d}'


def _lines(values):
    return '\n'.join(dict.fromkeys(value.strip() for value in values if value.strip()))


def _context(frozen):
    return _project_local_references(_lines([*(LABELS[key] + '：' + _without_speech_notes(value)
                    for key, value in frozen['context'].items() if _without_speech_notes(value)),
                   _segment_text(frozen.get('segmentDirectives', {}))]), frozen)


def _view_text(view, frozen):
    lines = [f'[Shot {view["ordinal"]}] At {_clock(view["start"])}']
    for key in VIEW_FIELDS:
        value = view[key]
        if key == 'proseNotes':
            value = _without_speech_notes(value)
        elif key == 'performance':
            value = _direction(value)
        elif key == 'action' and frozen.get('renderRevision',1)>=2:
            words={PC.dialogue_text(turn['text']) for turn in view['dialogue']}
            # Only explicit speech quotes are redundant. A sign or screen may
            # intentionally show the very same words and must keep its text.
            value=PC.QUOTED_TEXT.sub(lambda match:'（对白见下方）' if
                PC.dialogue_text(match[0]) in words and SPEECH_QUOTE_PREFIX.search(value[:match.start()])
                else match[0],value)
        if not value or key in frozen['context'] and value == frozen['context'][key]:
            continue
        lines.append(LABELS[key] + '：' + value)
    lines.extend('关键动作：' + value for value in view['keyActions'] if value)
    lines.extend('画面字幕：' + value for value in view['onScreenText'])
    for turn in view['dialogue']:
        direction = _direction(turn.get('direction', ''))
        if direction and direction != _direction(view.get('performance', '')):
            lines.append('配音表演：' + direction)
        # Preserve source speaker labels (including OS/voice-over qualifiers).
        text = re.sub(r'^\s*\[[^\]]+\]\s*', '', turn['text'])
        if frozen.get('renderRevision',1)>=2:text=PC.dialogue_text(text)
        lines.append(f'{turn["speaker"]} says <d>[{_language(turn, view)}] {text}</d>')
    return _project_local_references('\n'.join(lines), frozen)


def _definitions(frozen):
    lines = []
    for ref in frozen['references']:
        if ref.get('type') != 'image':
            continue
        name, label, picture = ref.get('name', ''), ref['label'], ref['picture']
        if label.startswith('<Subject '):
            lines.append(f'{label} is {picture} ({name})，同一身份的单一实体；素材中的多个视图不代表多个实体。')
        elif ref.get('role') in {'first_frame', 'last_frame'}:
            lines.append(f'{picture}：{name}，' + ('首帧参考。' if ref['role'] == 'first_frame' else '尾帧参考。'))
        else:
            lines.append(f'{picture}：{name}，场景与空间参考；画面内人物以逐镜分镜为准。')
    return _lines(lines) or '无图片身份参考。'


def _retention(frozen):
    lines = []
    for ref in frozen['references']:
        tag = ref.get('picture') if ref.get('type') == 'image' else ref.get('label')
        if ref.get('type') == 'image':
            purpose = ('沿用该身份设定' if ref.get('label', '').startswith('<Subject ') else
                       '沿用所标明的画面参考' if ref.get('role') in {'first_frame', 'last_frame'} else '沿用场景空间参考')
        elif ref.get('type') == 'audio':
            purpose = '仅作为该人物音色参考，实际对白使用各画面原句，不复制样本台词'
        else:
            purpose = '保留已绑定视频参考；镜头、动作与时序按本段分镜'
        lines.append(f'{tag}（{ref.get("name", "")}）：{purpose}。')
    return _lines(lines) or '无外部媒体参考，使用本段分镜描述。'


def _sound(frozen):
    lines = []
    if frozen.get('sound') and not any(view['sound'] == frozen['sound'] for view in frozen['views']):
        lines.append('音效：' + frozen['sound'])
    for view in frozen['views']:
        if view['sound']:
            lines.append(f'画面{view["ordinal"]}音效：{view["sound"]}')
    for ref in frozen['references']:
        if ref.get('type') == 'audio':
            lines.append(f'{ref["label"]}：{ref.get("name", "")}的音色参考，按逐画面的原句重新演绎。')
    return _project_local_references(_lines(lines), frozen) or '沿用分镜已写明的环境与动作声音，未指定额外声音。'


def _music(frozen):
    source = '\n'.join([*frozen['context'].values(), frozen.get('sound', ''),
                        *(view['sound'] + '\n' + view['proseNotes'] for view in frozen['views'])])
    explicit = re.findall(r'(?:无(?:背景)?音乐|无配乐|禁止(?:背景)?音乐|不添加(?:背景)?音乐|no\s+music)', source, re.I)
    if explicit:
        return _lines(explicit)
    music_rows = [line.strip() for line in source.splitlines() if re.match(r'^\s*(?:音乐|配乐|music|BGM)\s*[:：]', line, re.I)]
    return _lines(music_rows) or '未指定配乐。'


def _fields(frozen):
    context = _context(frozen)
    detailed = '\n\n'.join(_view_text(view, frozen) for view in frozen['views'])
    if frozen.get('onScreenText'):
        detailed = '\n'.join('全段画面字幕：' + value for value in frozen['onScreenText']) + '\n\n' + detailed
    if frozen['sixFields']:
        fields = dict(subject_definitions=_definitions(frozen),
                      summary=context or f'按本段{frozen["duration"]:g}秒分镜执行。',
                      retention_analysis=_retention(frozen), detailed_description=detailed)
    else:
        # Keyframe pictures still need a role declaration in the integrated route.
        keyframes = _definitions(frozen) if frozen['references'] else ''
        fields = dict(integrated_multimodal_description=_lines([context, keyframes, detailed]))
    fields.update(overall_soundscape=_sound(frozen), non_diegetic_music=_music(frozen))
    return fields


def compare(frozen, candidate_prompt):
    """Chinese source/candidate comparison, not a translation of model prose."""
    if frozen.get('policy') != POLICY:
        raise ValueError('不支持的分镜保真版本。')
    expected_fields = _fields(frozen)
    expected_prompt = '\n'.join(key + ': ' + value for key, value in expected_fields.items())
    directives = deepcopy(frozen.get('segmentDirectives', {}))
    context_text = _project_local_references(_segment_text(directives), frozen)
    if frozen['sixFields']:
        global_match = re.search(r'(?ms)^summary:[ \t]*(.*?)(?=^retention_analysis:|\Z)', candidate_prompt)
    else:
        global_match = re.search(r'(?ms)^integrated_multimodal_description:[ \t]*(.*?)(?=\[Shot 1\]|\Z)', candidate_prompt)
    global_region = global_match[1] if global_match else ''
    context_preserved = not context_text or context_text in global_region
    markers = list(re.finditer(r'\[Shot (\d+)\]', candidate_prompt))
    detailed_end = candidate_prompt.find('\noverall_soundscape:')
    has_local_references=bool((frozen.get('referencePolicy') or {}).get('localAliases'))
    rows = []
    for i, view in enumerate(frozen['views']):
        actual = ''
        if i < len(markers):
            end = markers[i + 1].start() if i + 1 < len(markers) else detailed_end if detailed_end >= 0 else len(candidate_prompt)
            actual = candidate_prompt[markers[i].start():end].strip()
        expected = _view_text(view, frozen)
        ok = actual == expected
        rows.append(dict(ordinal=view['ordinal'], start=view['start'], end=view['end'],
                         framing=view['framing'], action=view['action'],
                         dialogue=[dict(speaker=t['speaker'], text=t['text']) for t in view['dialogue']],
                         sourceHash=view['sourceHash'], candidateText=actual, preserved=ok,
                         checks=[('镜头、动作、对白和切点已保留，素材简称按本段原文证据关联。' if has_local_references else
                                  '镜头、动作、对白和切点已按原分镜保留。') if ok else '候选与冻结分镜组装内容不同，需重新核对。']))
    notes = frozen.get('sourceNotes') or {}
    declared = notes.get('declaredDuration') if isinstance(notes, dict) else None
    if declared is None and isinstance(notes, dict) and len(notes.get('groups', [])) == 1:
        declared = notes['groups'][0].get('declaredDuration')
    revised = declared is not None and declared != frozen['duration']
    descriptions = ['本候选由软件按冻结分镜整理；模型原始自由改写另存，未自动混入执行正文。',
                    '这里只验证分镜内容与组装结果一致，不代表生成视频一定遵循。']
    if has_local_references:
        descriptions.append('素材简称仅按本段原文证据关联到已绑定图片，资产库别名和对白原字保持不变。')
    if revised:
        descriptions.append(f'已恢复漏解析画面，原题头{declared:g}秒，本次候选按各画面原时长合计{frozen["duration"]:g}秒；原分镜未覆盖。')
    return dict(version=1, origin='storyboard_compiler', sourceHash=frozen['sourceHash'],
                status='preserved' if candidate_prompt == expected_prompt else 'changed',
                sourceText=frozen['sourceText'], candidatePrompt=candidate_prompt,
                **({'referencePolicy':deepcopy(frozen['referencePolicy'])} if 'referencePolicy' in frozen else {}),
                sourceContext=directives, contextText=context_text, contextPreserved=context_preserved,
                sourceDuration=declared if declared is not None else frozen['duration'],
                candidateDuration=frozen['generationDuration'], sourceViewCount=len(frozen['views']),
                candidateViewCount=len(markers), sourceRevised=revised, requiresSourceAdoption=revised,
                notes=descriptions, views=rows)


def assemble(frozen, model_text=''):
    """Return the standard H3 envelope plus explicit software provenance."""
    if frozen.get('policy') != POLICY or frozen.get('version') != 1:
        raise ValueError('不支持的分镜保真版本。')
    fields = _fields(frozen)
    params = dict(duration=frozen['generationDuration'])
    target = frozen.get('target') or {}
    for key in ('ratio', 'resolution'):
        value = target.get('parameters', {}).get(key) or target.get(key)
        if value:
            params[key] = value
    structured = dict(fields=fields, params=params,
                      issues=[] if frozen.get('renderRevision',1)>=2 else
                          ['软件保真候选：原分镜逐画面整理，模型原始建议单独保留，未自动采用。'], splitPlan=None)
    text = json.dumps(structured, ensure_ascii=False)
    prompt = '\n'.join(key + ': ' + value for key, value in fields.items())
    provenance = dict(origin='storyboard_compiler', policy=POLICY, sourceHash=frozen['sourceHash'],
                      modelResponseSha256=digest(model_text), modelTextApplied=False, candidateSha256=digest(prompt))
    return dict(structured=structured, text=text, prompt=prompt, comparison=compare(frozen, prompt),
                provenance=provenance, modelText=model_text, rawText=model_text)
