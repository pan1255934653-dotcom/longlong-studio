"""ComfyUI forms, graph binding, preflight and frozen server routing."""
import provider_http
import comfy_graph
import workspace_media
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import math
import re
import secrets
import threading
from urllib.parse import urlsplit
from urllib.error import URLError

LOCK=threading.Lock()
CURSORS={}
def validate_pool(c):
    servers=c.get('servers',[])
    if not isinstance(servers,list) or len(servers)>16:raise ValueError('服务器池最多支持16台服务器。')
    if c.get('strategy','least_queue') not in {'least_queue','round_robin'}:raise ValueError('请选择最空闲优先或轮流分配。')
    ids=set()
    for s in servers:
        if not isinstance(s,dict) or not isinstance(s.get('id'),str) or not s['id'] or s['id'] in ids:raise ValueError('服务器需要不重复的标识。')
        ids.add(s['id']);parsed=urlsplit(s.get('baseUrl',''))
        if parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:raise ValueError('服务器地址需要http(s)地址，不含账号、密钥或查询参数。')
        if set(s)-{'id','name','baseUrl','keyEnv','disabled'}:raise ValueError('服务器只保存名称、地址与凭证环境变量引用。')
        if s.get('keyEnv') and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',s['keyEnv']):raise ValueError('服务器凭证需要环境变量名称。')
    if servers and not any(not s.get('disabled') for s in servers):raise ValueError('至少保留一台启用的服务器。')


def servers(c):
    return [s for s in c.get('servers',[]) if not s.get('disabled')] or [dict(id='default',name=c.get('name','ComfyUI'),baseUrl=c['baseUrl'],keyEnv=c.get('keyEnv',''))]


def route(c,s):
    result=deepcopy(c)
    result.update(baseUrl=s['baseUrl'],keyEnv=s.get('keyEnv') or c.get('keyEnv',''),selectedServerId=s['id'],selectedServerName=s.get('name') or s['id'])
    return result


def health(c):
    def probe(s):
        try:
            selected=route(c,s);selected['timeout']=4
            q=provider_http.json_request(selected,'/queue')
            queues=('queue_running','queue_pending')
            if not isinstance(q,dict) or not all(isinstance(q.get(k),list) for k in queues):
                raise ValueError('服务未返回有效的 ComfyUI 队列。')
            return dict(id=s['id'],name=s.get('name') or s['id'],online=True,running=len(q['queue_running']),pending=len(q['queue_pending']))
        except Exception as e:return dict(id=s['id'],name=s.get('name') or s['id'],online=False,message='无法连接，请确认服务已启动以及地址、端口是否正确。' if isinstance(e,(URLError,OSError,TimeoutError)) else str(e)[:250])
    with ThreadPoolExecutor(max_workers=8) as executor:return list(executor.map(probe,servers(c)))


def select_server(c,requested=None):
    if c.get('selectedServerId'):return c
    if not c.get('servers') and not requested:return route(c,servers(c)[0])
    status={s['id']:s for s in health(c)}
    candidates=[s for s in servers(c) if status[s['id']]['online'] and (not requested or s['id']==requested)]
    if not candidates:raise ValueError('指定服务器不可用。' if requested else 'ComfyUI服务器均不可用，请检测连接。')
    with LOCK:
        cursor=CURSORS.get(c.get('id',''),0);CURSORS[c.get('id','')]=cursor+1
        if c.get('strategy','least_queue')=='least_queue':
            minimum=min(status[s['id']]['running']+status[s['id']]['pending'] for s in candidates)
            candidates=[s for s in candidates if status[s['id']]['running']+status[s['id']]['pending']==minimum]
        selected=candidates[cursor%len(candidates)]
    return route(c,selected)


def prepare(job):
    w=job['request']['workflow'];params=job['request']['parameters']
    params={**deepcopy(w.get('parameters',{})),**params}
    params={k:v for k,v in params.items() if v not in (None,'')}
    comfy_graph.validate_workflow({**w,'parameters':params})
    if params.get('seed',-1)==-1:params['seed']=secrets.randbelow(2**32)
    job['request']['parameters']=params
    slots=comfy_graph.media_slots(w);refs=comfy_graph.reference_slots(job)
    for kind,ids in refs.items():
        # Frame references may also be images; only check supported route channels.
        if kind in {'first_frame','last_frame'} and kind not in slots:continue
        if len(ids)>slots.get(kind,0) and any(ids[slots.get(kind,0):]):raise ValueError(f'工作流最多支持 {slots.get(kind,0)} 个 {kind} 输入。')
        mapped={b.get('index',0) for b in w.get('bindings',[]) if b['source']==kind}
        if any(mid and i not in mapped for i,mid in enumerate(ids)):raise ValueError(f'工作流 {kind} 槽位未覆盖本次参考，请补齐映射或调整素材。')
        for mid in ids:
            if mid:
                record=workspace_media.media_record(mid);expected='image' if kind in {'first_frame','last_frame'} else kind
                if record['mime'].split('/')[0]!=expected:raise ValueError('素材类型与工作流槽位不匹配。')
    for b in w.get('bindings',[]):
        if b['source'] in comfy_graph.MEDIA and b.get('required'):
            ids=refs.get(b['source'],[]);i=b.get('index',0)
            if i>=len(ids) or not ids[i]:raise ValueError('缺少工作流必填素材：'+b['source']+' '+str(i+1))
    for tag,number in re.findall(r'<(Picture|Audio|Video)\s+(\d+)>',job['request']['compiled']['prompt']):
        ids=refs[{'Picture':'image','Audio':'audio','Video':'video'}[tag]]
        if tag=='Picture' and 'image' not in slots and {'first_frame','last_frame'} & slots.keys():
            ids=[*(refs['first_frame'] or [None]),*(refs['last_frame'] or [None])]
        if not 1<=int(number)<=len(ids) or not ids[int(number)-1]:raise ValueError(f'{tag} {number}没有对应的实际素材，请调整槽位或提示词。')
    job['request']['effectiveMediaSlots']=deepcopy(refs)
    requested=params.get('serverId')
    if requested and requested not in {s['id'] for s in servers(job['request']['provider'])}:raise ValueError('指定服务器不存在。')


def compile_graph(job,upload):
    w=job['request']['workflow'];graph=deepcopy(w['prompt']);item=job['request']['compiled'];params=job['request'].get('parameters',{})
    size={'16:9':(1280,704),'9:16':(704,1280),'1:1':(1024,1024),'4:3':(1152,864),'3:4':(864,1152)}.get(params.get('ratio') or item.get('ratio'),(1280,704))
    if w.get('baseSize'):
        base=w['baseSize'];ratio=params.get('ratio') or item.get('ratio') or '16:9'
        parts=ratio.split(':')
        if len(parts)==2 and all(p.isdecimal() and int(p)>0 for p in parts):
            aspect=int(parts[0])/int(parts[1]);area=base[0]*base[1]
            size=(max(32,round(math.sqrt(area*aspect)/32)*32),max(32,round(math.sqrt(area/aspect)/32)*32))
    values=dict(prompt=item['prompt'],negative_prompt=params.get('negative_prompt',''),duration=params.get('duration',item.get('duration',6)),width=params.get('width',size[0]),height=params.get('height',size[1]),seed=params.get('seed',0))
    for nid in w.get('videoFrameCapNodes',[]):
        count=max(5,round(values['duration']*24));graph[nid]['inputs']['frame_load_cap']=count+(5-count)%17
    for nid in w.get('outputScaleNodes',[]):
        portrait=values['width']<values['height'];graph[nid]['inputs'].update(width=1080 if portrait else 1920,height=1920 if portrait else 1080)
    refs=job['request'].get('effectiveMediaSlots') or comfy_graph.reference_slots(job);uploads={};remove=set()
    for b in w.get('bindings',[]):
        source=b['source'];nid=str(b['nodeId'])
        if source in comfy_graph.MEDIA:
            ids=refs[source];i=b.get('index',0);mid=ids[i] if i<len(ids) else None
            if not mid:
                if b.get('optional'):remove.update(b.get('omitNodes',[nid]));continue
                # Legacy imports used empty slots; preserve that explicit behavior.
                value=''
            else:
                if mid not in uploads:uploads[mid]=upload(mid)
                value=uploads[mid]
        else:value=values[source]
        graph[nid]['inputs'][b['input']]=value
    for f in comfy_graph.fields(w):
        if f['key'].startswith('node:') and f['key'] in params:graph[f['nodeId']]['inputs'][f['input']]=params[f['key']]
    for nid in remove:graph.pop(nid,None)
    for n in graph.values():
        for name,value in list(n['inputs'].items()):
            if isinstance(value,list) and len(value)==2 and str(value[0]) in remove:del n['inputs'][name]
    graph=comfy_graph.apply_output_size(graph,w,job['request'].get('videoOutput'))
    return comfy_graph.prune(graph,w.get('outputNodeIds',[]))
