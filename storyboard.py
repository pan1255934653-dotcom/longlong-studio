from copy import deepcopy
from uuid import uuid4
from datetime import datetime, timezone
import math
import segment_content


def utc_timestamp():
    return datetime.now(timezone.utc).isoformat()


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
