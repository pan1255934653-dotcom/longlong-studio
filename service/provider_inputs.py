"""Validate provider request integers and group the frozen media references by kind."""
from copy import deepcopy
import math


def references(item):
    result = {k: [] for k in ('image', 'audio', 'video')}
    for ref in item.get('references', []):
        if ref['type'] not in result:
            raise ValueError('不支持此参考媒体类型。')
        # Preserve slots/order, including intentionally duplicated image references.
        result[ref['type']].append(ref['mediaId'])
    for voice in item.get('voices', []):
        if voice['mediaId'] not in result['audio']:
            result['audio'].append(voice['mediaId'])
    return result


def integer(value, label, lower=1, upper=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or int(value) != value or value < lower or (upper is not None and value > upper):
        raise ValueError(label + '超出支持范围或不是整数。')
    return int(value)


def minimax_references(item,params):
    """Resolve frame roles without changing explicit bindings or upload order."""
    refs=deepcopy(item.get('references',[]))
    frames={'first_frame','last_frame'}
    explicit=any(r.get('role') in frames for r in refs)
    mode=params.get('mode') or ('first_last' if any(r.get('role')=='last_frame' for r in refs) else 'first_frame' if explicit else 'reference')
    if mode in {'first_frame','first_last'}:
        if item.get('voices') or any(r['type']!='image' for r in refs):
            raise ValueError('首尾帧路线与多参考路线不能混用，请调整本次参考或模式。')
        expected=1 if mode=='first_frame' else 2
        if len(refs)!=expected:
            raise ValueError('首帧模式需要一张图片；首尾帧模式需要首帧和尾帧各一张图片。')
        if explicit:
            if any(r.get('role') not in frames for r in refs):
                raise ValueError('首尾帧路线不能混入普通参考图，请明确本次每张图片的用途。')
        else:
            for index,r in enumerate(refs):r['role']='first_frame' if index==0 else 'last_frame'
        first=sum(r.get('role')=='first_frame' for r in refs)
        last=sum(r.get('role')=='last_frame' for r in refs)
        if first!=1 or last!=(mode=='first_last'):
            raise ValueError('请绑定一个实际首帧；首尾帧模式还需绑定一个实际尾帧，不能重复或缺失。')
    elif explicit:
        raise ValueError('当前模式与已绑定的首尾帧用途不一致，请调整本次模式或参考。')
    for r in refs:
        role=r.get('role') or 'reference_'+r['type']
        if role in frames:
            if r['type']!='image':raise ValueError('首帧和尾帧必须是实际图片。')
        elif role!='reference_'+r['type']:
            raise ValueError('参考用途与实际媒体类型不一致。')
        r['role']=role
    return mode,refs


def prepare_minimax(c,job):
    """Validate the existing native route before registration and again on dispatch."""
    item=job['request']['compiled'];params=job['request']['parameters']
    model=params.get('model') or c.get('imageModel' if job['kind']=='image' else 'videoModel') or ('image-01' if job['kind']=='image' else 'MiniMax-H3')
    if not isinstance(model,str) or not model.strip():raise ValueError('模型名称不能为空。')
    if job['kind']=='image':
        if item['voices'] or any(r['type']!='image' for r in item['references']):raise ValueError('当前MiniMax图片路线只支持图片参考，音频或视频请改用有对应输入的工作流。')
        if len(item['prompt'])>1500:raise ValueError('当前image-01提示词上限1500字符，请先编辑图片提示词。')
        integer(params.get('count',1),'图片数量')
    else:
        minimax_references(item,params)
        if params.get('mode','reference') not in {'reference','first_frame','first_last'}:raise ValueError('当前MiniMax路线不支持所选参考模式。')
        refs=references(item)
        if len(refs['image'])>9 or len(refs['audio'])>3 or len(refs['video'])>3:raise ValueError('当前H3接口最多9张参考图、3段声音和3段视频，请调整本次输入。')
        integer(params.get('duration',item['duration']),'H3时长',lower=5 if model=='MiniMax-H3-Max' else 4,upper=15)
    if params.get('seed') is not None:integer(params['seed'],'种子',lower=-1)
