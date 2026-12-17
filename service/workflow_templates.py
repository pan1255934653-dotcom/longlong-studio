"""Shipped workflows, provider defaults and the compact on-disk template representation."""
from copy import deepcopy
import json
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).with_name('builtin_workflows')
XILIN_CATALOG = dict(workflows=[])
XILIN_SPECS={'builtin-xilin-'+s['workflowId'].removeprefix('minimax_h3_'):s for s in XILIN_CATALOG['workflows']}
XILIN_CONNECTION_ID='builtin-xilin-account'
XILIN_ADAPTER='xilin-h3-v1'


def xilin_template(identifier):
    spec=deepcopy(XILIN_SPECS[identifier]);bindings=[]
    if identifier=='builtin-xilin-lightx2v_v5':spec['name']='H3 多图参考生视频（9 图）'
    for kind,count in spec['inputs'].items():
        for i in range(count):
            path=kind if kind in {'first_frame','last_frame'} else f'ref_{kind}_{i}'
            bindings.append(dict(source=kind,index=i,path=[path],optional=not(spec['mode'] in {'audio','frames'} or (kind=='image' and i==0 and spec['requireImage']))))
    return dict(id=identifier,builtinId=identifier,builtinGroup='builtin-xilin',type='autodl',kind='video',adapter=XILIN_ADAPTER,
                name=spec['name'],description=spec['description'],workflowId=spec['workflowId'],contract=spec,
                connectionId=XILIN_CONNECTION_ID,parameters={},payload={},bindings=bindings,tagStyle='h3',templateVersion=1,
                originalName=spec['name'],author='西林漫剧',source=dict(product=XILIN_CATALOG['source'],version=XILIN_CATALOG['version']))


HOSTED_ADAPTER = 'autodl-native-v1'

HOSTED_SPECS = {
    'builtin-autodl-z0903': dict(workflowId='minimax_h3_z0903', name='H3 六图三音频',
        description='1–6 张图、1–3 段音频，生成 1–15 秒视频。', mode='h3', inputs=dict(image=6,audio=3), required=['image','audio']),
    'builtin-autodl-z0902': dict(workflowId='minimax_h3_z0902', name='H3 六图生视频',
        description='1–6 张参考图，生成 1–15 秒视频。', mode='h3', inputs=dict(image=6), required=['image']),
    'builtin-autodl-z0901': dict(workflowId='minimax_h3_z0901', name='H3 文生视频 · Z0901',
        description='直接用文字生成 1–15 秒视频。', mode='h3', inputs={}, required=[]),
    'builtin-autodl-motion': dict(workflowId='wan2.2animate-v4-motion_retargeting', name='Wan2.2 动作迁移',
        description='人物图 + 动作参考视频，将动作迁移到角色。', mode='motion', inputs=dict(image=1,video=1), required=['image','video']),
    'builtin-autodl-tts': dict(workflowId='indextts2-v1', name='IndexTTS2 角色配音',
        description='输入台词和音色样本生成配音；可附加情绪参考音频。', mode='tts', inputs=dict(audio=2), required=['audio']),
}


def hosted_template(identifier):
    spec=deepcopy(HOSTED_SPECS[identifier]);mode=spec['mode'];bindings=[]
    for kind,n in spec['inputs'].items():
        for i in range(n):
            path=(['prompt_simple','emo_ref_audio'][i] if mode=='tts' else
                  'ref_'+kind if mode=='motion' else f'ref_{kind}_{i}')
            bindings.append(dict(source=kind,index=i,path=[path],optional=i>0 or kind not in spec['required']))
    return dict(id=identifier,builtinId=identifier,builtinGroup='builtin-xilin',type='autodl',
        adapter=HOSTED_ADAPTER,kind='audio' if mode=='tts' else 'video',name=spec['name'],
        description=spec['description'],workflowId=spec['workflowId'],contract=spec,
        bindings=bindings,parameters={},payload={},tagStyle='h3' if mode=='h3' else 'generic',
        templateVersion=1,author='AutoDL 工作流开发者',source=dict(product='AutoDL 托管工作流',version='2026-10-21',
        url='https://autodl.art/large-model/comfyui/'+spec['workflowId']))


CLOUD_SPECS = {**XILIN_SPECS, **HOSTED_SPECS}

PLUGINS = [
    dict(id='builtin-runninghub',name='RunningHub',type='runninghub',kinds=['image','video'],version='2026-10-24',description='API Key 填一次；工作流链接添加一次，之后直接选用。',origin='RunningHub 国内站官方工作流 API'),
    dict(id='builtin-bailian-voice', name='百炼声音设计', type='bailian-voice', kinds=['audio'], version='2026-10-24',
         description='按人物描述生成专属音色，试听样本保存到人物卡，支持一键补齐角色声音。', origin='阿里云百炼官方声音设计 API'),
    dict(id='builtin-doubao-tts', name='豆包 TTS', type='doubao-tts', kinds=['audio'], version='2026-10-24',
         description='选择豆包音色朗读角色台词或旁白，生成可试听和用于剪辑的配音。', origin='火山引擎官方 TTS V3 SSE API'),
    dict(id='builtin-voice-design', name='MiniMax 音色设计', type='minimax-voice', kinds=['audio'], version='2026-10-24',
         description='根据声音描述创造角色音色，生成可试听、可复用的声音样本，无需现成录音。', origin='MiniMax 官方 Voice Design API'),
    dict(id='builtin-xilin', name='AutoDL 云端工作流', type='autodl', kinds=['video','audio'], version='2026-10-21',
         description='托管工作流：H3 视频、动作迁移与角色配音。统一使用 AutoDL 账号。', origin='AutoDL · 含原西林 12 条路线'),
    dict(id='builtin-grsai', name='GrsAI 图片', type='grsai', kinds=['image'], version='2.0.5',
         description='用提示词和参考图生成资产图、镜头画面。', origin='轻语AI 0.3.70 随包插件 · 龙龙AI原生适配'),
    dict(id='builtin-comfyui', name='ComfyUI', type='comfyui', kinds=['image','video'], version='0.1.0',
         description='运行内置或导入的工作流，管理参数、输出和多台服务器。', origin='轻语AI 0.3.70 导入器 · 龙龙AI原生适配'),
    dict(id='builtin-text', name='GrsAI 文字', type='minimax', kinds=['text'],
         description='改编剧本、提取资产、拆分分镜和编写提示词。', origin='龙龙AI原生接入 · 兼容文字接口'),
    dict(id='builtin-geeknow', name='GeekNow 视频', type='geeknow', kinds=['video'],
         description='使用云端视频模型生成镜头，支持参考图与首尾帧。', origin='龙龙AI原生接入'),
    dict(id='builtin-compshare-h3', name='优云智算 MiniMax-H3', type='compshare-h3', kinds=['video'], version='2026-10-30',
         description='使用优云智算 H3 原生视频接口生成镜头，支持多图、视频和音频参考。', origin='优云智算 MiniMax-H3 官方 API · 龙龙AI原生适配'),
    dict(id='builtin-autodl', name='AutoDL 云端工作流', type='autodl', kinds=['video','audio'], hidden=True,
         description='使用 AutoDL 云端 H3 工作流，保留各路线的真实输入映射。', origin='龙龙AI原生接入'),
]
WORKFLOWS = {}


def template(identifier):
    if identifier in HOSTED_SPECS:return hosted_template(identifier)
    if identifier in XILIN_SPECS:return xilin_template(identifier)
    if identifier not in WORKFLOWS:raise ValueError('内置工作流不存在。')
    filename,inputs,original,author=WORKFLOWS[identifier]
    w=json.loads((ROOT/filename).read_text())
    w.update(builtinId=identifier,description=inputs+('；图片和音频可选，白模视频必填。' if identifier=='builtin-h3-u17' else '；素材可选，按镜头中的参考顺序绑定。'),originalName=original,author=author)
    w['baseSize']={'builtin-h3-multiref':[1344,768],'builtin-h3-optimized':[960,544],'builtin-h3-two-pass':[832,480],'builtin-h3-u17':[1280,704]}[identifier]
    return w


def expand(record):
    if not record.get('builtinId'):return record
    w=template(record['builtinId'])
    for key in ('id','name','connectionId','disabled','parameters','outputNodeIds','concurrency'):
        if key in record:w[key]=deepcopy(record[key])
    return w


def compact(record):
    w=template(record['builtinId'])
    result={k:deepcopy(record[k]) for k in ('id','builtinId','connectionId','disabled','parameters','concurrency') if k in record}
    result['templateVersion']=w['templateVersion']
    for key in ('name','outputNodeIds'):
        if key in record and record[key]!=w.get(key):result[key]=deepcopy(record[key])
    return result


def matches(item,connection):
    if connection.get('type')!=item['type']:return False
    if item['type']=='autodl':return item['id']=='builtin-xilin'
    if item['type']=='minimax':
        host=urlsplit(connection.get('baseUrl','')).hostname or ''
        return connection.get('builtinId')==item['id'] or connection.get('id')=='desktop-text' or 'grsai' in host.split('.')
    return True



def connections_with_defaults(records):
    records=deepcopy(records)
    for c in records:
        if c.get('type')=='autodl' and c.get('name') in {'西林漫剧 MiniMax H3','AutoDL H3'}:c['name']='AutoDL 云端工作流'
    if any(c['id']==XILIN_CONNECTION_ID or c.get('builtinId')=='builtin-xilin' for c in records):return records
    source=next((c for c in records if c['type']=='autodl' and not c.get('disabled')),{})
    c={k:deepcopy(source[k]) for k in ('baseUrl','keyEnv','concurrency','timeout','pollInterval','pollTimeout') if k in source}
    c.update(id=XILIN_CONNECTION_ID,builtinId='builtin-xilin',name='AutoDL 云端工作流',type='autodl',workflowId=next(iter(XILIN_SPECS.values()))['workflowId'])
    if source:c['aliasOf']=source['id']
    c.setdefault('baseUrl','https://autodl.art');c.setdefault('keyEnv','AUTODL_API_TOKEN');c.setdefault('concurrency',1)
    return [*records,c]
