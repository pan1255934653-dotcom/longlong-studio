"""AutoDL hosted routes added to the legacy twelve H3 contracts.

Source: https://autodl.art/large-model/comfyui/{workflowId}, API and
online-call field definitions checked on 2026-10-21. No external plugin runs.
"""
import comfy_graph
import provider_media
import workspace_media
import workflow_templates
import script_dialogue
from copy import deepcopy
import math
import re

EMOTIONS = dict(happy='开心',angry='愤怒',sad='悲伤',afraid='害怕',disgusted='厌恶',melancholic='低落',surprised='惊讶',calm='平静')
RESOLUTIONS = [
    '480p竖(480*864)', '480p横(864*480)',
    '768p竖(768*1376)', '768p横(1376*768)',
    '1088p竖(1088*1920)', '1088p横(1920*1088)',
    '1440p竖(1440*2560)', '1440p横(2560*1440)',
]
def fields(w):
    mode=w['contract']['mode']
    if mode=='tts':
        return [dict(key='emo_control_method',label='情绪控制',type='string',default='与音色参考音频相同',
                     options=['与音色参考音频相同','使用情感参考音频','使用情感向量控制']),
                dict(key='emo_random',label='情绪随机采样',type='boolean',default=False,advanced=True),
                *[dict(key='emo_'+key,label=label+'（向量控制）',type='number',default=0,min=0,max=1.4,step=.1,advanced=True) for key,label in EMOTIONS.items()]]
    choices=RESOLUTIONS if mode=='h3' else ['464*832px(竖版)','832*464px(横版)']
    fs=[dict(key='resolution',label='分辨率',type='string',default='',options=['',*choices])]
    if mode=='h3':fs.insert(0,dict(key='duration',label='时长（1–15 秒；留空跟随镜头）',type='number',default='',min=1,max=15,step=1))
    fs.append(dict(key='seed',label='随机种子（留空随机）',type='number',default='',step=1,advanced=True))
    return fs


def validate(w):
    spec=w.get('contract',{});canonical=next((s for s in workflow_templates.HOSTED_SPECS.values() if s['workflowId']==w.get('workflowId')),None)
    if canonical!=spec:raise ValueError('AutoDL 工作流契约与平台编号不匹配。')
    params=w.get('parameters',{})
    if not isinstance(params,dict):raise ValueError('工作流参数需要对象。')
    from provider_inputs import integer
    if spec['mode']=='h3' and params.get('duration') not in (None,''):
        integer(params['duration'],'工作流时长',upper=15)
    for f in fields(w):
        v=params.get(f['key'])
        if v in (None,''):continue
        if f.get('options') and v not in f['options']:raise ValueError('此工作流不支持该分辨率。')
        if f['key']=='emo_random' and not isinstance(v,bool):raise ValueError('情绪随机采样需要布尔值。')
        if f['key'] in {'emo_'+key for key in EMOTIONS} and (isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=1.4):raise ValueError('情绪强度需要 0–1.4 的数字。')
        if f['key']=='seed' and (isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or int(v)!=v):
            raise ValueError('随机种子需要整数。')


def spoken_text(text, speaker=''):
    """Keep a single speaker's words; never read storyboard speaker labels."""
    if not isinstance(text,str) or not isinstance(speaker,str):raise ValueError('配音台词和角色需要文字。')
    def name(value):return __import__('voice_identity').label(value)[0]
    turns=[]
    for line in script_dialogue.dialogue_lines(text):
        match=re.match(r'^([^：:]{1,60})[：:]\s*(.*)$',line,re.S)
        turns.append((name(match[1]),match[2].strip()) if match else ('',line.strip()))
    names={who for who,say in turns if who}
    speaker=name(speaker)
    if names:
        if any(not who for who,say in turns):raise ValueError('台词含未标明角色的段落，请补齐说话人或手动填写纯配音台词。')
        if not speaker:
            if len(names)>1:raise ValueError('此镜有多个角色，请选择本次配音角色，或手动填写单个角色的台词。')
            speaker=next(iter(names))
        if speaker not in names:raise ValueError('所选角色在本次台词中没有对白，请核对角色或填写配音台词。')
        turns=[turn for turn in turns if turn[0]==speaker]
    words=[]
    for who,say in turns:
        if len(say)>1 and {'“':'”','「':'」','『':'』','"':'"'}.get(say[0])==say[-1]:say=say[1:-1].strip()
        if say:words.append(say)
    return '\n'.join(words)


def prepare(job):
    req=job['request'];w=req['workflow'];spec=w['contract'];mode=spec['mode'];item=req['compiled']
    if job['kind']!=w['kind']:raise ValueError('工作流输出类型与任务不匹配。')
    params={k:v for k,v in {**w.get('parameters',{}),**req['parameters']}.items() if v not in (None,'')}
    if params.get('model') and params['model']!=w['workflowId']:raise ValueError('模型由所选工作流决定。')
    params['model']=w['workflowId'];params.setdefault('ratio',item.get('ratio','16:9'))
    if mode!='tts':
        if params['ratio'] not in {'16:9','9:16'} and not params.get('resolution'):raise ValueError('请选择横屏、竖屏或指定分辨率。')
        params.setdefault('resolution',RESOLUTIONS[3 if params['ratio']=='16:9' else 2] if mode=='h3' else '832*464px(横版)' if params['ratio']=='16:9' else '464*832px(竖版)')
    if mode=='h3':params.setdefault('duration',item.get('duration',5))
    validate({**w,'parameters':params});req['parameters']=params
    if mode!='motion' and (not isinstance(item.get('prompt'),str) or not 1<=len(item['prompt'].strip())<=(2048 if mode=='tts' else 20000)):
        raise ValueError('配音台词需要 1–2048 字。' if mode=='tts' else '提示词需要 1–20000 字。')
    refs=comfy_graph.reference_slots(job);slots=params.get('mediaSlots',{})
    if set(slots)-set(spec['inputs']):raise ValueError('所选工作流不支持该素材槽位。')
    if mode=='tts':
        audio=slots.get('audio',[])
        if not audio or not audio[0] or audio[0]=='__auto__':raise ValueError('请选择必填音色样本，配音不自动沿用镜头音频。')
        if '__auto__' in audio[1:]:raise ValueError('请选择情绪参考或不使用，配音不自动沿用镜头音频。')
        refs['audio']=audio
    effective={}
    for kind,n in spec['inputs'].items():
        ids=refs.get(kind,[])
        if any(ids[n:]):raise ValueError(f'此工作流最多支持 {n} 个 {kind} 素材。')
        for mid in ids:
            if not mid:continue
            mime=workspace_media.media_record(mid)['mime']
            if not mime.startswith(kind+'/'):raise ValueError('素材类型与槽位不匹配。')
            if mode=='tts' and mime not in {'audio/wav','audio/x-wav','audio/mpeg'}:raise ValueError('配音样本请使用 MP3 或 WAV。')
        if kind in spec['required'] and (not ids or not ids[0]):raise ValueError('缺少必填素材：'+kind+' 1')
        effective[kind]=ids
    if mode=='tts' and params.get('emo_control_method')=='使用情感参考音频' and (len(effective['audio'])<2 or not effective['audio'][1]):
        raise ValueError('使用情感参考音频时，请选择第二个音频槽位。')
    if mode=='h3':
        names={(r['type'],r.get('slot',i+1)):r.get('name','素材') for i,r in enumerate(item.get('references',[]))}
        def tag(m):
            kind={'Picture':'image','Audio':'audio','Video':'video'}[m[1]];n=int(m[2])
            if kind not in spec['inputs']:return names.get((kind,n),'参考素材')
            if not 0<n<=len(effective[kind]) or not effective[kind][n-1]:raise ValueError('参考标签没有对应素材：'+m[0])
            return m[0]
        item['prompt']=re.sub(r'<(Picture|Audio|Video)\s+(\d+)>',tag,item['prompt'])
    ignored=[k for k in ('image','audio','video') if refs.get(k) and k not in spec['inputs']]
    if ignored:
        note='此工作流不发送'+ '、'.join(ignored)+'参考。'
        if note not in item.setdefault('warnings',[]):item['warnings'].append(note)
    req['prompt']=item['prompt'];req['effectiveMediaSlots']=deepcopy(effective)


def payload(job,encode=True):
    req=job['request'];w=req['workflow'];mode=w['contract']['mode'];params=req['parameters']
    body={}
    if mode=='tts':
        body.update(prompt_text=req['compiled']['prompt'])
        body.update({f['key']:params.get(f['key'],f['default']) for f in fields(w)})
    else:
        body['resolution']=params['resolution']
        if params.get('seed') is not None:body['seed']=params['seed']
        if mode=='h3':body.update(prompt=req['compiled']['prompt'],duration=params['duration'])
    for b in w['bindings']:
        ids=req['effectiveMediaSlots'][b['source']];i=b['index']
        if i<len(ids) and ids[i]:body[b['path'][0]]=provider_media.data_url(ids[i]) if encode else '<media>'
    return body
