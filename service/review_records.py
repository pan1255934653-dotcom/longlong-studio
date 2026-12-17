"""Validate persisted video and audio repair records, including historical workspace saves."""
from json_fingerprint import request_signature
import math
import re


PICTURE_FIELDS = ('id','shotType','insertFor','insertAt','duration','generationDuration','trimIn','trimOut')


def validate(records):
    if not isinstance(records, list):
        raise ValueError('返修记录需要数组。')
    identifiers = set()
    for record in records:
        if (not isinstance(record, dict) or not isinstance(record.get('id'), str)
                or not record['id'] or record['id'] in identifiers):
            raise ValueError('返修记录编号缺失或重复。')
        identifiers.add(record['id'])
        for key in (('parentCandidate',) if record.get('kind') == 'audio' else ('parentCandidate','candidate')):
            candidate = record.get(key)
            if (not isinstance(candidate, dict) or any(not isinstance(candidate.get(k), str) or not candidate[k] for k in ('id','mediaId'))
                    or not isinstance(candidate.get('input',{}), dict) or not isinstance(candidate.get('media',{}), dict)):
                raise ValueError('返修记录缺少候选或素材编号。')
        if record.get('kind') == 'audio':
            _validate_audio(record)
        elif record.get('kind', 'video') != 'video':
            raise ValueError('不支持的返修记录类型。')
        if not isinstance(record.get('issue'), dict) or not isinstance(record.get('changes'), str) or not record['changes'].strip():
            raise ValueError('返修记录缺少问题或修改说明。')


def _validate_audio(record):
    def identifier(value):
        return isinstance(value,str) and bool(value)
    def media(value):
        return (isinstance(value,dict) and isinstance(value.get('mime'),str)
                and isinstance(value.get('sha256'),str) and re.fullmatch('[0-9a-f]{64}',value['sha256']))
    for key in ('beforeAudio','audio'):
        value = record.get(key)
        if not isinstance(value,dict) or value.get('source') not in ('original','muted','independent'):
            raise ValueError('配音返修缺少声音来源。')
        offset=value.get('offset')
        if isinstance(offset,bool) or not isinstance(offset,(int,float)) or not math.isfinite(offset):
            raise ValueError('配音返修偏移无效。')
        if 'mediaId' not in value:
            raise ValueError('配音返修缺少声音素材字段；原声和静音应明确为空。')
        if value['source']=='independent' and (not identifier(value['mediaId']) or not media(value.get('media'))):
            raise ValueError('配音返修缺少音轨。')
        if value['source']!='independent' and (value.get('mediaId') is not None or offset!=0):
            raise ValueError('配音返修声音设置无效。')
    frame=record.get('composition')
    if not isinstance(frame,dict) or not isinstance(frame.get('shots'),list) or not frame['shots']:
        raise ValueError('配音返修缺少比较画面。')
    if not identifier(frame.get('targetShotId')) or sum(s.get('id')==frame['targetShotId'] for s in frame['shots'] if isinstance(s,dict))!=1:
        raise ValueError('配音返修的比较目标无效。')
    identifiers=set()
    for shot in frame['shots']:
        if not isinstance(shot,dict) or not identifier(shot.get('id')) or shot['id'] in identifiers:
            raise ValueError('配音返修的画面编号无效或重复。')
        identifiers.add(shot['id'])
        if (not isinstance(shot.get('candidates'),list) or len(shot['candidates'])!=1
                or not isinstance(shot['candidates'][0],dict)):
            raise ValueError('配音返修的画面素材无效。')
        c=shot['candidates'][0]
        if (not identifier(c.get('id')) or shot.get('selectedId')!=c['id'] or not identifier(c.get('mediaId'))
                or not media(c.get('media'))):
            raise ValueError('配音返修的候选或素材摘要无效。')
        if shot.get('shotType','main') not in ('main','insert'):
            raise ValueError('配音返修的画面类型无效。')
        for key in ('duration','generationDuration','trimIn','trimOut','insertAt','audioOffset'):
            value=shot.get(key)
            if value is None and key!='duration':continue
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
                raise ValueError('配音返修的时长或偏移无效。')
            if (key=='duration' and value<=0) or (key in ('generationDuration','trimIn','trimOut','insertAt') and value<0):
                raise ValueError('配音返修的时长或裁切无效。')
        if shot.get('audioMediaId') and (not identifier(shot['audioMediaId']) or not media(shot.get('audioMedia'))):
            raise ValueError('配音返修的同组音轨摘要缺失。')
        if not isinstance(shot.get('edit',{}),dict):
            raise ValueError('配音返修的剪辑设置无效。')
    mains={s['id'] for s in frame['shots'] if s.get('shotType')!='insert'}
    if len(mains)!=1 or any(s.get('shotType')=='insert' and s.get('insertFor') not in mains for s in frame['shots']):
        raise ValueError('配音返修需要一个主镜及其所属插镜。')


def issue_identity(issue):
    return {key: value for key, value in issue.items() if key != 'resolved'}


def review_signature(value):
    # Browser JSON has one Number type: a stored 0.0 comes back as 0. Keep
    # booleans and strings distinct while accepting that lossless round-trip.
    def normalize(item):
        if isinstance(item, dict):
            return {key:normalize(child) for key,child in item.items()}
        if isinstance(item, list):
            return [normalize(child) for child in item]
        if isinstance(item, float) and item.is_integer():
            return int(item)
        return item
    return request_signature(normalize(value))


def candidate_identity(candidate):
    return {key: candidate.get(key) for key in ('id', 'mediaId', 'jobId')}
