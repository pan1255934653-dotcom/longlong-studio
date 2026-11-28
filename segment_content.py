"""Stored internal-camera fields, duration aggregation and segment invariants."""
import math

TEXT_FIELDS = ('title', 'source', 'action', 'dialogue', 'opening', 'ending', 'framing',
               'sound', 'scene', 'timeLayer', 'transition', 'function', 'performance', 'emotion',
               'cast', 'propsText', 'staging', 'visualStyle', 'proseNotes')


def number(value, label, minimum=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not minimum < value <= 3600:
        raise ValueError(label + '需要0到3600之间的有限秒数。')
    return value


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
