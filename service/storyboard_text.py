"""Plain-text editing of generated drafts, retaining source metadata locally."""
import segment_content
from copy import deepcopy
import re
from storyboard_rows import header_field, storyboard_shot
from uuid import uuid4

import segments


# Only a line containing dashes is a boundary; blank lines belong to the shot.
HEADING = re.compile(r'(?m)^镜头[ \t]*(\d+)[ \t]*[：:][ \t]*([^\n]*(?:\n  [^\n]*)*)')
VIEW = re.compile(r'^画面\s*(\d+)\s*$')
EDITABLE = {'title', 'duration', 'generationDuration', 'scene', 'timeLayer', 'action',
            'dialogue', 'framing', 'opening', 'ending', 'sound', 'transition',
            'keyActions', 'cutReason', 'function', 'source', 'shotType', 'insertFor', 'insertAt'}


def read_row(lines, base, title=None, has_views=False):
    row = {k: deepcopy(v) for k, v in base.items() if k not in EDITABLE | {'internalShots'}}
    values, current, prose = {}, None, []
    for line in lines:
        if line.startswith('  '):
            # Serialized continuations are indented so dialogue containing field
            # labels, shot headings or a dash cannot become editing syntax.
            (values[current] if current else prose).append(line[2:])
            continue
        label = re.match(r'^([^:：]{1,24})[:：]\s?(.*)$', line)
        field = header_field(label[1]) if label else None
        if field in EDITABLE:
            current = field
            values.setdefault(field, []).append(label[2])
        elif line.strip():
            (values[current] if current else prose).append(line)
        elif current:
            values[current].append('')
    fields = {k: '\n'.join(v).rstrip() for k, v in values.items()}
    if prose:
        fields['action'] = '\n'.join(prose).strip() + ('\n' + fields['action'] if fields.get('action') else '')
    if has_views and fields.keys() & {'duration', 'action', 'dialogue', 'source', 'opening', 'ending', 'framing', 'sound'}:
        raise ValueError('含段内画面时，请把画面、台词、时长等内容写在“画面 1”等编号下，再重新核对。')
    if title is not None:
        fields.setdefault('title', title)
    if 'keyActions' in fields:
        fields['keyActions'] = [s for s in fields['keyActions'].splitlines() if s.strip()]
    row.update(storyboard_shot(fields, 0))
    row.setdefault('id', uuid4().hex)
    return row


def parse_review_text(text, parts):
    """Parse the exact saved text for both preview and atomic confirmation."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('请至少保留一个分镜。')
    import storyboard_prose as SP
    if SP.GROUP.search(text) or (not HEADING.search(text) and SP.GROUP_LABEL.search(text)):
        base = [s for part in parts for s in part['shots']]
        owners = {s['id']: i for i, part in enumerate(parts) for s in part['shots']}
        result, previous = [], 0
        for shot in SP.parse(text, base):
            owner = owners.get(shot['id'], previous)
            if not result or owner != previous:
                result.append({**deepcopy(parts[owner]), 'shots': []})
            result[-1]['shots'].append(shot)
            previous = owner
        return result
    base = [(pi, s) for pi, part in enumerate(parts) for s in part['shots']]
    result = []
    numbers, identifiers, ambiguous = {}, {}, set()
    used, previous_part, ordinal = set(), 0, 0
    # Indented dashes inside a field are content, never a separator.
    blocks = re.split(r'(?m)^-+[ \t]*\r?$', text.replace('\r\n', '\n').replace('\r', '\n'))
    for block in filter(str.strip, blocks):
        headings = list(HEADING.finditer(block))
        sections = []
        if headings and block[:headings[0].start()].strip():
            sections.append((None, None, block[:headings[0].start()]))
        for i, match in enumerate(headings):
            sections.append((int(match[1]), match[2].replace('\n  ', '\n'), block[match.end():headings[i+1].start() if i+1 < len(headings) else len(block)]))
        if not headings:
            sections.append((None, None, block))
        rows, destination = [], previous_part
        for number, title, body in sections:
            pi, original = base[number-1] if number and 0 < number <= len(base) else (previous_part, {})
            if not rows:
                destination = pi
            top, groups, current = [], [], None
            for line in body.splitlines():
                match = VIEW.fullmatch(line)
                if match:
                    current = []
                    groups.append((int(match[1]), current))
                else:
                    (current if current is not None else top).append(line)
            ordinal += 1
            row = read_row(top, original, title if title is not None else f'镜头 {ordinal}', has_views=bool(groups))
            if row['id'] in used:
                row['id'] = uuid4().hex
            used.add(row['id'])
            if groups:
                originals = original.get('internalShots', [])
                views, view_ids = [], set()
                for index, lines in groups:
                    old = originals[index-1] if 0 < index <= len(originals) else {}
                    view = read_row(lines, old)
                    if view['id'] in view_ids:
                        view['id'] = uuid4().hex
                    view_ids.add(view['id'])
                    views.append(view)
                row['internalShots'] = views
                row.update(segment_content.aggregate(views))
            rows.append(row)
        offset, targets = 0, []
        for row in rows:
            targets.append((row['id'], offset))
            offset += row['duration']
        merged = rows[0]
        if len(rows) > 1:
            if any(r.get('shotType') == 'insert' for r in rows):
                raise ValueError('插入特写请保留单独的分隔线，再核对对应主镜。')
            views = []
            for row in rows:
                views.extend(segments.views(row))
            ids = set()
            for view in views:
                if view['id'] in ids:
                    view['id'] = uuid4().hex
                ids.add(view['id'])
            merged['internalShots'] = views
            merged.update(segment_content.aggregate(views))
            if any('keyActions' in row for row in rows):
                merged['keyActions'] = [action for row in rows for action in row.get('keyActions', [])]
            if any('cutReason' in row for row in rows):
                merged['cutReason'] = '\n'.join(row['cutReason'] for row in rows if row.get('cutReason'))
        for (number, _, _), (identifier, offset) in zip(sections, targets):
            target = (merged['id'], offset)
            identifiers[identifier] = target
            if number is not None:
                if number in numbers and numbers[number] != target:
                    ambiguous.add(number)
                numbers[number] = target
        # Keep the user's textual order, including moves across source sections.
        # Contiguous runs retain their original section context without grouping
        # distant shots back into the source order at confirmation time.
        if not result or destination != previous_part:
            result.append({**deepcopy(parts[destination]), 'shots': []})
        result[-1]['shots'].append(merged)
        previous_part = destination
    for part in result:
        for shot in part['shots']:
            target = shot.get('insertFor', '').strip()
            resolved = identifiers.get(target)
            if target.isdecimal():
                number = int(target)
                if number not in numbers or number in ambiguous:
                    raise ValueError('对应主镜的镜号不存在或重复，请为主镜保留唯一的“镜头 N：”标题。')
                resolved = numbers[number]
            if resolved:
                shot['insertFor'], offset = resolved
                if 'insertAt' in shot:
                    shot['insertAt'] += offset
    return result
