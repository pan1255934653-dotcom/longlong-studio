"""Freeze review notes against the selected candidates and this export's editable timeline."""
import re
from copy import deepcopy

import review_records
from review_records import PICTURE_FIELDS
from timeline_composition import dimensions, sound


def source_milliseconds(value):
    if not isinstance(value, str):
        return None
    # The review UI accepts free text. Only clock positions have an unambiguous mapping.
    match = re.fullmatch(r'(?:(\d{1,3}):)?(\d{1,3}):([0-5]\d)(?:\.(\d{1,3}))?', value.strip(), re.ASCII)
    if not match:
        return None
    hours, minutes, seconds, fraction = match.groups()
    if hours and (len(minutes) != 2 or int(minutes) >= 60):
        return None
    return ((int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int((fraction or '').ljust(3, '0'))


def review_rows(ep, items):
    exported = {item['shot']['id']: item for item in items}
    rows = []
    for order, shot in enumerate(ep['shots'], 1):
        item = exported.get(shot['id'])
        selected = shot.get('selectedId')
        numbers = {c['id']: n for n, c in enumerate(shot.get('candidates', []), 1)}
        for original in shot.get('issues') or []:
            if not isinstance(original, (dict,str)):
                continue
            issue = original if isinstance(original, dict) else {'text':original}
            candidate = issue.get('candidateId')
            scope = ('unspecified' if not candidate else 'selected' if candidate == selected
                     else 'other' if candidate in numbers else 'unavailable')
            raw_time = source_milliseconds(issue.get('time'))
            row = dict(order=order, shotId=shot['id'], title=shot.get('title',''), selectedCandidateId=selected,
                       included=item is not None, candidateScope=scope, candidateNumber=numbers.get(candidate),
                       sourceSeconds=raw_time / 1000 if raw_time is not None else None,
                       timelineSeconds=None, outsideTrim=False, issue=issue)
            if item is not None and scope == 'selected' and raw_time is not None:
                offset = raw_time * 1000 - round(item['start'] * 1_000_000)
                if 0 <= offset < round(item['duration'] * 1_000_000):
                    row['timelineSeconds'] = (round(item['targetStart'] * 1_000_000) + offset) / 1_000_000
                else:
                    row['outsideTrim'] = True
            rows.append(row)
    return rows


def clock_text(seconds):
    ms = round(seconds * 1000)
    return f'{ms // 60000:02}:{ms // 1000 % 60:02}.{ms % 1000:03}'


def exported_comparison_matches(project, shot, repair, items):
    """Match the actual export picture/mix, including original-sound identity."""
    if project is None or repair.get('copiedHistory'):
        return False
    frame = repair['composition']
    if dimensions(project) != dimensions(frame):
        return False
    main_id = shot.get('insertFor') if shot.get('shotType') == 'insert' else shot['id']
    group = [item for item in items if item['shot']['id'] == main_id or
             (item['shot'].get('shotType') == 'insert' and item['shot'].get('insertFor') == main_id)]
    if [i['shot']['id'] for i in group] != [s['id'] for s in frame['shots']]:
        return False
    for item, frozen in zip(group,frame['shots']):
        live = item['shot'];c = frozen['candidates'][0]
        if review_records.review_signature({k:live[k] for k in PICTURE_FIELDS if k in live}) != review_records.review_signature({k:frozen[k] for k in PICTURE_FIELDS if k in frozen}):
            return False
        if review_records.candidate_identity(item['candidate']) != review_records.candidate_identity(c) or item['media']['sha256'] != c['media']['sha256']:
            return False
        expected = repair['audio'] if live['id'] == frame['targetShotId'] else sound(frozen)
        if any(sound(live)[k] != expected[k] for k in ('source','mediaId','offset')):
            return False
        if expected['mediaId']:
            sha = (repair['audio']['media'] if live['id'] == frame['targetShotId'] else frozen['audioMedia'])['sha256']
            if (item.get('audioMetadata') or {}).get('sha256') != sha:
                return False
    return True


def repair_rows(ep, items, project=None):
    included = {item['shot']['id'] for item in items}
    exported = {item['shot']['id']:item for item in items}
    rows = []
    for order, shot in enumerate(ep['shots'], 1):
        for repair in shot.get('repairs', []):
            extra = {}
            if repair.get('kind') == 'audio':
                current = sound(shot)
                item = exported.get(shot['id'])
                sha = (item.get('audioMetadata') or {}).get('sha256') if item else None
                match = exported_comparison_matches(project,shot,repair,items)
                extra = dict(currentAudio=current,currentAudioSha256=sha,matchesRepairAudio=match)
            rows.append(dict(order=order, shotId=shot['id'], title=shot.get('title',''),
                             included=shot['id'] in included, selectedCandidateId=shot.get('selectedId'),
                             repair=deepcopy(repair), **extra))
    return rows


def review_text(rows, repairs=()):
    if not rows and not repairs:
        return '\n审片记录\n本集没有已记录的问题。\n'
    lines = ['','审片交接']
    for prompt_notes, heading in ((False,'审片记录'), (True,'提示词记录')):
        group = [r for r in rows if (r['issue'].get('source') == 'prompt') == prompt_notes]
        if not group:
            continue
        lines.extend(['',f'{heading}（{len(group)} 条）'])
        for row in group:
            issue = row['issue']
            scope = {'selected':'本次选用', 'other':'未选候选', 'unavailable':'原候选已不可用',
                     'unspecified':'未指定候选'}[row['candidateScope']]
            candidate = f"候选 {row['candidateNumber']} · " if row['candidateNumber'] else ''
            parts = [f"{row['order']:02} {row['title']}", candidate + scope, '已解决' if issue.get('resolved') else '待处理']
            if not row['included']:
                parts.append('本镜未导出')
            parts.append(str(issue.get('time') or '整镜'))
            if row['timelineSeconds'] is not None:
                parts.append('成片 '+clock_text(row['timelineSeconds']))
            elif row['outsideTrim']:
                parts.append('位置在本次裁切范围外')
            lines.append(' · '.join(parts))
            lines.append(str(issue.get('text') or ''))
    if repairs:
        lines.extend(['','返修记录（人工关联）'])
        for row in repairs:
            repair = row['repair']
            if repair.get('kind') == 'audio':
                lines.append(f"{row['order']:02} {row['title']} · 配音返修 · 画面候选 {repair['parentCandidate']['id']}")
                for key,label in (('beforeAudio','人工确认旧声音'),('audio','返修后声音')):
                    value=repair[key]
                    name=(value.get('media') or {}).get('name') or {'original':'候选原声','muted':'静音','independent':'独立音轨'}[value['source']]
                    lines.append(f"{label}：{name} · 偏移 {value['offset']} 秒")
                lines.append('本次画面与声音'+('与返修后比较相符' if row['matchesRepairAudio'] else '与返修后比较不同或尚未导出'))
                lines.append('比较画面保留记录时的裁切与插镜；本次交接以实际选用清单为准。旧音轨只在完整备份中保留文件。')
            else:
                lines.append(f"{row['order']:02} {row['title']} · 原候选 {repair['parentCandidate']['id']} → 返修候选 {repair['candidate']['id']}")
            lines.append('原问题：'+str(repair['issue'].get('text') or ''))
            lines.append('实际修改：'+repair['changes'])
            lines.append('当前选用：'+str(row['selectedCandidateId'] or '未选用')+('' if row['included'] else ' · 本镜未导出'))
    return '\n'.join(lines)+'\n'
