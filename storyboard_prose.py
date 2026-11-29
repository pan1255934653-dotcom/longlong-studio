"""Readable screenplay documents, parsed locally without rewriting their prose."""
import segment_content
from copy import deepcopy
import re
from uuid import uuid4



GROUP = re.compile(r'(?m)^【([^\n【】]+?)[｜|]\s*(\d+(?:\.\d+)?)\s*秒】[ \t]*$')
# Recover identity from a title whose duration is missing or non-numeric.
GROUP_LABEL = re.compile(r'(?m)^【([^\n【】｜|：:]+?)(?:[｜|][^\n【】]*)?】[ \t]*$')
CAMERA = re.compile(r'(?m)^【([^\n【】]*?)[，,·\s]*约?\s*(\d+(?:\.\d+)?)\s*秒[：:]([\s\S]*?)】[ \t]*(?=\n|$)')
# A missing newline can attach a complete camera block to a metadata row.
# Match its original span; do not rewrite the source to make the regex fit.
CAMERA_CANDIDATE = re.compile(CAMERA.pattern.replace('(?m)^', '(?m)', 1))
INLINE_CAMERA_FIELDS = re.compile(r'^(?:情绪|起始|落点|音效|场景|人物|物品|道具|站位|风格)[：:]')
EXAMPLE_PREFIX = re.compile(r'示例|样例|例如|比如|示范|参考格式|[“”「」『』`\"\']')
VOICE = re.compile(r'【配音指令[：:]([\s\S]*?)】[ \t]*(?=\n|$)')
GLOBAL_NOTES = re.compile(r'(?im)^[（(]no\b[^\n]*[)）][ \t]*$')
GROUP_FIELDS = {'场景': 'scene', '人物': 'cast', '物品': 'propsText',
                '站位': 'staging', '风格': 'visualStyle'}
CONTENT_FIELDS = ('title', 'duration', 'scene', 'cast', 'propsText', 'staging', 'visualStyle',
                  'action', 'dialogue', 'framing', 'opening', 'ending', 'sound', 'performance', 'emotion', 'proseNotes')
EXTRA_FIELDS = ('cast', 'propsText', 'staging', 'visualStyle', 'performance', 'emotion',
                'storyboardText', 'storyboardContent', 'proseNotes')


def content(shot):
    value = {k: deepcopy(shot[k]) for k in CONTENT_FIELDS if k in shot}
    if shot.get('internalShots'):
        value['internalShots'] = [content(row) for row in shot['internalShots']]
    return value


def original_text(shot):
    return shot.get('storyboardText') if shot.get('storyboardContent') == content(shot) else None


def field_pattern(label):
    return r'(?m)^' + re.escape(label) + r'[：:][ \t]*([^\n]*(?:\n(?![^\n：:]{1,16}[：:]|【|[（(]no\b|@|---)[^\n]+)*)'


def field_block(text, label):
    match = re.search(field_pattern(label), text)
    return match[1].strip() if match else ''


def cameras_in(text):
    """Recognize authored camera blocks, including a joined metadata line.

    Inline quoted examples and commentary are prose, not additional shots.
    Returned match spans refer to the unchanged original text.
    """
    cursor = 0
    while match := CAMERA_CANDIDATE.search(text, cursor):
        line_start = text.rfind('\n', 0, match.start()) + 1
        prefix = text[line_start:match.start()].strip()
        if not prefix or (INLINE_CAMERA_FIELDS.match(prefix) and not EXAMPLE_PREFIX.search(prefix)):
            yield match
            cursor = match.end()
        else:
            # A quoted example may end in a quote rather than a newline. Its
            # loose regex match can extend across the next real camera; resume
            # after its opening bracket so that real camera is still examined.
            cursor = match.start() + 1


def without_cameras(text):
    for camera in reversed(list(cameras_in(text))):
        text = text[:camera.start()] + text[camera.end():]
    return text


def free_notes(text, group=False):
    text = VOICE.sub('', without_cameras(GROUP.sub('', text)))
    # Only the first occurrence of each group field is mapped into metadata.
    # Other field-like instructions remain prose, including sound/continuity
    # notes which have no structured destination in the group introduction.
    labels = [*GROUP_FIELDS] if group else [*GROUP_FIELDS, '道具', '情绪', '起始', '落点', '音效']
    if group and not re.search(field_pattern('物品'), text):
        labels[labels.index('物品')] = '道具'
    for label in labels:
        text = re.sub(field_pattern(label), '', text, count=1 if group else 0)
    return text.strip()


def notes_for(shot, group=False):
    if 'proseNotes' in shot:
        return shot['proseNotes']
    text = shot.get('storyboardText', '')
    if group and (camera := next(cameras_in(text), None)):
        return '\n'.join(filter(None, [free_notes(text[:camera.start()], group=True), *GLOBAL_NOTES.findall(text)]))
    return free_notes(text)


def without_common_notes(text, common):
    return '\n'.join(line for line in text.splitlines() if line.strip() not in {s.strip() for s in common.splitlines()}).strip() if common else text


def voice_content(prose):
    dialogue, directions = [], []
    for voice in VOICE.finditer(prose):
        parts = re.split(r'[｜|]', voice[1], maxsplit=1)
        spoken = re.search(r'(?:^|[｜|]\s*)对白[：:]\s*([\s\S]*)', voice[1])
        anonymous = voice[1].lstrip().startswith('对白')
        directions.append('' if anonymous else re.split(r'[｜|]\s*对白[：:]',voice[1],maxsplit=1)[0].strip())
        words = spoken[1].strip() if spoken else ''
        dialogue.append(('' if anonymous else parts[0].strip() + '：') + words if words not in {'', '无', '无对白'} else '')
    return {'performance': '\n'.join(directions), 'dialogue': '\n'.join(dialogue)}


def match_views(cameras, prose_blocks, old_views):
    """Keep metadata only for uniquely recognizable surviving camera content."""
    incoming = [{'action': c[3].strip(), 'framing': c[1].rstrip('，,· '), 'duration': float(c[2]),
                 **voice_content(prose)} for c, prose in zip(cameras, prose_blocks)]
    full_keys = ('action', 'framing', 'duration', 'dialogue', 'performance')
    def signature(row, keys):
        return tuple(row.get(k) or ('画面' if k == 'framing' else '') for k in keys)
    if [signature(r, full_keys) for r in incoming] == [signature(r, full_keys) for r in old_views]:
        return dict(enumerate(old_views))
    matches, used = {}, set()
    for keys in [full_keys, ('action', 'framing', 'duration'), ('action', 'framing'), ('action',)]:
        for i, row in enumerate(incoming):
            if i in matches or not row['action']:
                continue
            candidates = [j for j, old in enumerate(old_views) if j not in used and signature(old, keys) == signature(row, keys)]
            peers = [j for j, other in enumerate(incoming) if j not in matches and signature(other, keys) == signature(row, keys)]
            if len(candidates) == len(peers) == 1:
                matches[i] = old_views[candidates[0]]
                used.add(candidates[0])
    return matches


def parse(text, bases=()):
    """Extract authored plans; inconsistent durations cannot be adopted silently."""
    return _parse(text, bases, strict=True)['shots']


def inspect(text, bases=()):
    """Return a non-mutating recovery candidate and source timing diagnostics.

    The caller must explicitly choose to use a candidate. No stored storyboard,
    selected media or task history is changed by inspecting the original prose.
    """
    return _parse(text, bases, strict=False)


def match_groups(labels, bases):
    """Reserve exact matches across the whole document before ordinal fallback."""
    by_label = {}
    for number, base in enumerate(bases, 1):
        old_labels = {m[1].strip() for value in (base.get('storyboardText', ''), format_shot(base, number))
                      if (m := GROUP.search(value) or GROUP_LABEL.search(value))}
        for label in old_labels:
            by_label.setdefault(label, []).append(base)
    reserved = {s.get('id') for label in labels for s in by_label.get(label, [])}
    result, used = [], set()
    for i, label in enumerate(labels):
        ordinal = re.match(r'(?:分镜|第[^\s-]+集-)\s*(\d+)', label)
        index = int(ordinal[1])-1 if ordinal else i
        matches = by_label.get(label, [])
        fallback = bases[index] if 0 <= index < len(bases) else {}
        if fallback.get('id') in reserved | used:
            fallback = {}
        base = next((s for s in matches if s.get('id') not in used), {} if matches else fallback)
        if base:
            used.add(base.get('id'))
        result.append(base)
    return result


def review(text, bases=()):
    """Keep manually imported prose editable even when its syntax is incomplete."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('请至少保留一个分镜。')
    try:
        report = inspect(text, bases)
    except ValueError:
        clean = text.strip().replace('\r\n', '\n').replace('\r', '\n')
        blocks = []
        # Explicit separators survive damaged titles. Within each section retain
        # support for older documents that separate valid groups by title alone.
        for section in filter(str.strip, re.split(r'(?m)^\s*@\s*$', clean)):
            headings = list(GROUP.finditer(section))
            blocks.extend([section[0 if i == 0 else h.start():headings[i+1].start() if i+1 < len(headings) else len(section)]
                           for i, h in enumerate(headings)] if headings else [section])
        labels = [h[1].strip() if (h := GROUP.search(block) or GROUP_LABEL.search(block)) else '' for block in blocks]
        matched_bases = match_groups(labels, bases)
        report = dict(shots=[], issues=[])
        used = set()
        for i, block in enumerate(filter(str.strip, blocks)):
            raw = re.sub(r'\n\s*(?:@|-+)\s*$', '', block).strip()
            base = matched_bases[i] if labels[i] else {}
            try:
                part = _parse(raw, bases, strict=False, matched_bases=[base])
                shot = part['shots'][0]
                report['issues'].extend(part['issues'])
            except ValueError as error:
                heading = GROUP.search(raw)
                label = labels[i] or f'分镜{i+1:02d}'
                # Retain ownership metadata, but never inherit old camera content
                # or timing when the replacement text could not be parsed.
                shot = {k: deepcopy(v) for k, v in base.items()
                        if k not in {*CONTENT_FIELDS, 'internalShots', 'generationDuration', 'storyboardContent',
                                     'dialogueExplicitlySilent', 'keyActions', 'actionCount',
                                     'shotType', 'insertFor', 'insertAt'}}
                duration = float(heading[2]) if heading else 6
                if not 0 < duration <= 3600:
                    duration = 6
                shot.update(id=shot.get('id') or uuid4().hex, title=label, duration=duration,
                            action=raw, source=raw, dialogue='', opening='', ending='',
                            framing='', sound='', storyboardText=raw)
                shot.update(voice_content(raw))
                if not shot['dialogue']:
                    shot['dialogue'] = field_block(raw, '台词') or field_block(raw, '对白')
                if not shot['dialogue']:
                    # A common pasted script uses speaker + quoted dialogue.
                    # Keep those explicit lines available to voice/prompt tools
                    # even when camera timing syntax is missing.
                    excluded = {*GROUP_FIELDS, '画面', '动作', '音效', '情绪', '起始', '落点'}
                    turns = re.finditer(r'(?m)^([^\n：:【】]{1,40})[：:]\s*[“「『"]([^\n]+?)[”」』"]\s*$', raw)
                    shot['dialogue'] = '\n'.join(m[1].strip() + '：' + m[2] for m in turns if m[1].strip() not in excluded)
                for name, key in GROUP_FIELDS.items():
                    shot[key] = field_block(raw, name)
                message = str(error) + f' 已保留整段正文，暂按{duration:g}秒导入，可在工作台继续编辑。'
                if base.get('shotType') == 'insert':
                    message += ' 原插入关系已移除，按普通镜头保存。'
                report['issues'].append(dict(code='unparsed_prose', message=message))
            if shot['id'] in used:
                shot['id'] = uuid4().hex
            used.add(shot['id'])
            report['shots'].append(shot)
    if not report['shots']:
        raise ValueError('请至少保留一个分镜。')
    # Validate against all surviving mains, even when prose puts an insert first.
    # Keep valid overlays and turn only unusable ones into sequential shots.
    import storyboard as SB
    timeline = [shot for shot in report['shots'] if shot.get('shotType', 'main') == 'main']
    for shot in report['shots']:
        if shot.get('shotType') != 'insert':
            continue
        try:
            SB.new_shot(shot)  # Check numeric offsets before comparing intervals.
            SB.validate_generated_timeline([*timeline, shot])
        except ValueError as error:
            shot['shotType'] = 'main'
            shot.pop('insertFor', None)
            shot.pop('insertAt', None)
            report['issues'].append(dict(code='invalid_insert', message=
                f'「{shot["title"]}」{error} 已改为普通镜头，可在工作台继续编辑。'))
        else:
            timeline.append(shot)
    # Timing diagnostics stay visible; the editor still shows the authored text.
    for shot in report['shots']:
        shot['storyboardContent'] = content(shot)
    return report


def _parse(text, bases, *, strict, matched_bases=None):
    clean = text.strip().replace('\r\n', '\n').replace('\r', '\n')
    clean = re.sub(r'^```(?:text|markdown)?\s*\n|\n```$', '', clean)
    headings = list(GROUP.finditer(clean))
    if not headings:
        raise ValueError('分镜正文需要“【第1集-01｜N秒】”这样的分组标题，N 填写该组秒数。正文已保留。')
    preamble = clean[:headings[0].start()].strip()
    if next(cameras_in(preamble), None) or VOICE.search(preamble):
        raise ValueError('开头的画面或配音缺少分组标题，请补充分组标题后重新核对。正文已保留。')
    if matched_bases is None:
        matched_bases = match_groups([h[1].strip() for h in headings], bases)
    rows, used, groups, issues = [], set(), [], []
    for i, heading in enumerate(headings):
        end = headings[i+1].start() if i+1 < len(headings) else len(clean)
        start = 0 if i == 0 else heading.start()
        raw = re.sub(r'\n\s*(?:@|-+)\s*$', '', clean[start:end]).strip()
        if re.search(r'(?m)^\s*@\s*$', raw):
            raise ValueError('分隔符后的分组标题格式有误，请核对标题和秒数。正文已保留。')
        label, duration = heading[1].strip(), float(heading[2])
        base = matched_bases[i]
        shot = deepcopy(base)
        shot['id'] = shot.get('id') or uuid4().hex
        if shot['id'] in used:
            shot['id'] = uuid4().hex
        used.add(shot['id'])
        title = label.split(' · ', 1)[-1] if ' · ' in label else base.get('title') or label
        shot['title'] = base.get('title') if title == re.sub(r'\s*\n\s*', ' ', base.get('title', '')) else title
        cameras = list(cameras_in(raw))
        if not cameras:
            raise ValueError(f'「{label}」缺少带秒数的画面，例如“【50mm近景，约3秒：推门进入。】”。正文已保留。')
        intro = raw[heading.end()-start:cameras[0].start()]
        # Keep introductory explanations verbatim with the first group, including
        # when later workbench edits require rebuilding its readable document.
        shot['proseNotes'] = '\n'.join(filter(None, [preamble if i == 0 else '', free_notes(intro, group=True), *GLOBAL_NOTES.findall(raw)]))
        for name, key in GROUP_FIELDS.items():
            value = field_block(intro, name) or (field_block(intro, '道具') if name == '物品' else '')
            shot[key] = value
        views, old_views = [], base.get('internalShots') or ([base] if base else [])
        prose_blocks = [raw[c.start():cameras[j+1].start() if j+1 < len(cameras) else len(raw)].strip() for j, c in enumerate(cameras)]
        matched = match_views(cameras, prose_blocks, old_views)
        for j, camera in enumerate(cameras):
            prose = prose_blocks[j]
            old = matched.get(j, {})
            view = {k: deepcopy(v) for k, v in old.items() if k not in {'internalShots', 'candidates', 'selectedId', 'storyboardText', 'storyboardContent'}}
            view.update(id=old.get('id') or uuid4().hex, duration=float(camera[2]),
                        title=old.get('title') or f'画面 {j+1}', framing=camera[1].rstrip('，,· '),
                        action=camera[3].strip(), dialogue='', performance='', emotion='')
            for name, key in GROUP_FIELDS.items():
                inherited = shot[key] if shot[key] or shot[key] != base.get(key, '') else old.get(key, '')
                view[key] = field_block(prose, name) or inherited
            segment_content.number(view['duration'], '画面时长')
            view.update(voice_content(prose))
            view['proseNotes'] = free_notes(GLOBAL_NOTES.sub('', prose))
            view['emotion'] = field_block(prose, '情绪')
            # Optional continuity notes are part of the readable paragraph.
            for name, key in [('起始', 'opening'), ('落点', 'ending'), ('音效', 'sound')]:
                value = field_block(prose, name)
                if key == 'sound' or value or key not in view or view['action'] != old.get('action') or field_block(old.get('storyboardText', ''), name):
                    view[key] = value
            view['storyboardText'] = prose
            view['storyboardContent'] = content(view)
            views.append(view)
        shot['internalShots'] = views
        shot.update(segment_content.aggregate(views))
        if shot.get('generationDuration',shot['duration']) < shot['duration']:
            shot.pop('generationDuration')
        mismatch = abs(shot['duration'] - duration) > 1e-6
        if mismatch:
            message = f'「{label}」标题为{duration:g}秒，画面合计{shot["duration"]:g}秒；请调整正文中的秒数。正文已保留。'
            if strict:
                raise ValueError(message)
            issues.append(dict(code='duration_mismatch', group=i+1, label=label,
                               declaredDuration=duration, actualDuration=shot['duration'], message=message))
        inline = [j+1 for j, c in enumerate(cameras) if raw[raw.rfind('\n', 0, c.start())+1:c.start()].strip()]
        if inline:
            issues.append(dict(code='inline_camera', group=i+1, label=label, views=inline,
                               message=f'「{label}」画面' + '、'.join(map(str, inline)) + '与上一行文字相连，已识别为独立画面；原文保留。'))
        groups.append(dict(label=label, declaredDuration=duration, actualDuration=shot['duration'], viewCount=len(views)))
        shot['storyboardText'] = raw
        if mismatch:
            # A recovery candidate must render its actual timing, not reuse a
            # conflicting title as if it were current. The source remains above.
            shot.pop('storyboardContent', None)
        else:
            shot['storyboardContent'] = content(shot)
        rows.append(shot)
    return dict(sourceText=text, shots=rows, groups=groups, issues=issues)


def append_camera_context(lines, row, shot, saved=''):
    for label, key in GROUP_FIELDS.items():
        value = row.get(key)
        if value and value != shot.get(key) and field_block(saved, label) != value:
            lines.append(label + '：' + value)


def format_shot(shot, number=1):
    """Use the authored document while current; project old plans without inventing acting."""
    saved = original_text(shot)
    if saved:
        return saved
    views = shot.get('internalShots') or [shot]
    duration = sum(v.get('duration', 6) for v in views)
    title = re.sub(r'\s*\n\s*', ' ', shot.get('title', '未命名分镜'))
    lines = [f'【分镜{number:02d} · {title}｜{duration:g}秒】']
    for label, key in [('场景', 'scene'), ('人物', 'cast'), ('物品', 'propsText'), ('站位', 'staging'), ('风格', 'visualStyle')]:
        if shot.get(key):
            lines.append(label + '：' + str(shot[key]))
    common_notes = notes_for(shot, group=True)
    if common_notes:
        lines.append(common_notes)
    for row in views:
        lines.append('')
        saved = original_text(row)
        if saved:
            lines.append(without_common_notes(saved, common_notes))
            append_camera_context(lines, row, shot, saved)
            continue
        lines.append(f'【{row.get("framing") or "画面"}，约{row.get("duration", 6):g}秒：{row.get("action", "")}】')
        directions = row.get('performance', '').splitlines()
        turns = row.get('dialogue', '').splitlines()
        for i in range(max(len(directions), len(turns))):
            turn = turns[i] if i < len(turns) else ''
            speaker, sep, words = turn.partition('：')
            direction = directions[i] if i < len(directions) else (speaker if sep else '')
            # Legacy performance values may still contain the spoken line.
            direction = re.split(r'[｜|]\s*对白[：:]', direction, maxsplit=1)[0]
            if sep and direction and re.split(r'[｜|]', direction, maxsplit=1)[0].strip() != speaker.strip():
                details = re.split(r'[｜|]', direction)[1:]
                direction = '｜'.join([speaker, *(s for s in details if not re.match(r'\s*VoiceID\s*[：:]', s, re.I))])
            lines.append('【配音指令：' + (direction + '｜' if direction else '') + '对白：' + (words if sep else turn) + '】')
        if row.get('emotion'):
            lines.append('情绪：' + row['emotion'])
        # Continuity metadata stays behind the editor instead of becoming another checklist.
        for label, key in [('音效', 'sound')]:
            if row.get(key):
                lines.append(label + '：' + row[key])
        append_camera_context(lines, row, shot)
        notes = without_common_notes(notes_for(row), common_notes)
        if notes:
            lines.append(notes)
    return '\n'.join(lines)


def format_parts(parts):
    return '\n\n@\n\n'.join(format_shot(s, i+1) for i, s in enumerate(s for part in parts for s in part['shots']))
