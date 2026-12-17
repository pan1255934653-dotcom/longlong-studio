"""Native request contracts for the twelve routes in Xilin H3 1.5.3.

Only declarative route metadata is bundled. Third-party plugin code is not run.
"""
import comfy_graph
import provider_media
import workspace_media
import workflow_templates
from copy import deepcopy
import re

def fields(w):
    spec=w['contract']
    return [dict(key='duration',label=('音频驱动时长' if spec['mode']=='audio' else '时长')+f'（1–{spec["maxDuration"]} 秒；留空跟随镜头）',type='number',default='',min=1,max=spec['maxDuration'],step=1,advanced=False),
            dict(key='resolution',label='分辨率（自动跟随横竖画幅）',type='string',default='',options=['',*spec['resolutions']],advanced=False)]


def validate(w):
    spec=w.get('contract',{});params=w.get('parameters',{})
    if not isinstance(params,dict):raise ValueError('工作流参数需要对象。')
    if spec.get('workflowId')!=w.get('workflowId') or spec.get('workflowId') not in {s['workflowId'] for s in workflow_templates.XILIN_SPECS.values()}:raise ValueError('西林工作流契约与平台编号不匹配。')
    from provider_inputs import integer
    if params.get('duration') not in (None,''):integer(params['duration'],'工作流时长',upper=spec['maxDuration'])
    if params.get('resolution') not in (None,'') and params['resolution'] not in spec['resolutions']:raise ValueError('此工作流不支持该分辨率，请从列表选择。')


def prepare(job):
    from provider_inputs import integer
    req=job['request'];w=req['workflow'];spec=w['contract'];item=req['compiled']
    if job['kind']!='video':raise ValueError('西林 H3 工作流用于视频生成。')
    params={k:v for k,v in {**w.get('parameters',{}),**req['parameters']}.items() if v not in (None,'')}
    if spec['mode']!='audio' and (not isinstance(item.get('prompt'),str) or not item['prompt'].strip()):raise ValueError('请填写生成提示词。')
    params.setdefault('duration',item.get('duration',6));params.setdefault('ratio',item.get('ratio','16:9'))
    params['duration']=integer(params['duration'],'工作流时长',upper=spec['maxDuration'])
    if params.get('model') and params['model']!=w['workflowId']:raise ValueError('模型由所选工作流决定，请清空模型覆盖。')
    params['model']=w['workflowId']
    if params['ratio'] not in {'16:9','9:16'} and not params.get('resolution'):raise ValueError('此工作流支持横屏或竖屏，请选择16:9、9:16，或指定分辨率。')
    default=('736p' if spec['resolutions'][0].startswith('736') else '768p')+('竖' if params['ratio']=='9:16' else '横')
    params.setdefault('resolution',default);validate({**w,'parameters':params})
    req['parameters']=params
    refs=comfy_graph.reference_slots(job);overrides=params.get('mediaSlots',{})
    if set(overrides)-set(spec['inputs']):raise ValueError('所选工作流不支持该素材槽位。')
    if spec['mode']=='frames':
        remaining=list(refs['image'])
        for role in ('first_frame','last_frame'):
            if role not in overrides and not refs[role] and remaining:refs[role]=[remaining.pop(0)]
        if any(remaining):raise ValueError('首尾帧路线还有未使用的参考图，请移除多余图片或明确调整首尾帧。')
    effective={}
    for kind,count in spec['inputs'].items():
        ids=refs.get(kind,[])
        if len(ids)>count and any(ids[count:]):raise ValueError(f'此工作流最多支持 {count} 个 {kind} 素材。')
        for mid in ids:
            if mid and workspace_media.media_record(mid)['mime'].split('/')[0]!=('image' if kind in {'first_frame','last_frame'} else kind):raise ValueError('素材类型与槽位不匹配。')
        effective[kind]=ids
    for b in w['bindings']:
        if not b.get('optional') and not (len(effective[b['source']])>b['index'] and effective[b['source']][b['index']]):raise ValueError('此工作流缺少必填素材：'+b['source']+' '+str(b['index']+1))
    ignored=[k for k in ('image','audio','video') if k not in spec['inputs'] and refs.get(k) and not (spec['mode']=='frames' and k=='image')]
    if ignored:
        note='此工作流不发送'+ '、'.join(ignored)+'参考；只使用支持的槽位。'
        if note not in item.setdefault('warnings',[]):item['warnings'].append(note)
    # Text-only routes retain the asset name, never a tag pointing at unsent media.
    names={(r['type'],r.get('slot',i+1)):r.get('name','素材') for i,r in enumerate(item.get('references',[]))}
    def tag(m):
        kind={'Picture':'image','Audio':'audio','Video':'video'}[m[1]];n=int(m[2]);ids=effective.get(kind,[])
        if spec['mode']=='frames' and kind=='image':
            ids=[*(effective.get('first_frame') or [None]),*(effective.get('last_frame') or [None])]
        elif kind not in spec['inputs']:
            return names.get((kind,n),'参考素材')
        if n<1 or n>len(ids) or not ids[n-1]:raise ValueError(f'{m[1]} {n}没有对应素材。')
        return m[0]
    if spec['mode']!='audio':item['prompt']=re.sub(r'<(Picture|Audio|Video)\s+(\d+)>',tag,item['prompt'])
    req['prompt']=item['prompt'];req['effectiveMediaSlots']=deepcopy(effective)


def payload(job,encode=True):
    req=job['request'];spec=req['workflow']['contract'];params=req['parameters']
    body=dict(resolution=params['resolution'])
    if spec['mode']=='audio':body['audio_duration']=params['duration']
    else:body.update(prompt=req['compiled']['prompt'],duration=params['duration'])
    for b in req['workflow']['bindings']:
        refs=req['effectiveMediaSlots'].get(b['source'],[]);i=b.get('index',0)
        if i<len(refs) and refs[i]:body[b['path'][0]]=provider_media.data_url(refs[i]) if encode else '<media>'
    return body
