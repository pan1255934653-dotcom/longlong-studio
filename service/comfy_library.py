"""Read saved ComfyUI workflows; keep a checked local snapshot for generation."""
import comfy_graph
import configuration_catalog
import workflow_templates
import provider_http
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from pathlib import PurePosixPath
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request

import comfy_workflows as C

MAX_FILE = 8 * 1024 * 1024


def read(c, route, limit=MAX_FILE):
    """userdata returns arrays too, unlike the provider's normal JSON responses."""
    try:
        with provider_http.open_api(Request(provider_http.endpoint(c, route), headers=provider_http.json_headers(c)), timeout=8) as response:
            raw = response.read(limit + 1)
        if len(raw) > limit:raise ValueError('云端工作流文件过大，请在 ComfyUI 中精简后再试。')
        return json.loads(raw)
    except HTTPError as e:
        e.close()
        if e.code in {401,403}:raise ValueError('云电脑拒绝读取工作流，请检查连接凭证或 ComfyUI 用户权限。') from None
        if e.code == 404:raise ValueError('未找到已保存工作流目录，或这个镜像未开放读取接口。请在 ComfyUI 中打开工作流并保存，再重新读取。') from None
        raise ValueError(f'云端读取失败（HTTP {e.code}），请稍后重试。') from None
    except (URLError, OSError, TimeoutError):
        raise ValueError('暂时连不上云电脑，请确认已开机、ComfyUI 已启动，且地址正确。') from None
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError('这个地址没有返回 ComfyUI 工作流数据，请复制控制面板中的「ComfyUI 地址」。') from None


def safe_path(path):
    # Keep the request inside the workflow folder even on servers that unquote twice.
    if not isinstance(path,str) or not path or len(path)>2048 or any(x in path for x in ('\\','%','\x00')):
        return False
    return not path.startswith('/') and all(p not in {'','.','..'} for p in path.split('/')) and path.lower().endswith('.json')


def listing(c):
    items=read(c,'/userdata?dir=workflows&recurse=true&split=false')
    if not isinstance(items,list) or any(not isinstance(p,str) for p in items):
        raise ValueError('云端未返回标准工作流目录；请确认使用的是 ComfyUI 地址。')
    return sorted(set(p for p in items if safe_path(p)),key=str.casefold)


def connection(data):
    c=configuration_catalog.get_config('connections',data.get('connectionId'))
    if c.get('type')!='comfyui' or c.get('disabled'):raise ValueError('请选择已启用的 ComfyUI 连接。')
    return c


def discover(data):
    c=connection(data)
    def one(s):
        status=dict(id=s['id'],name=s.get('name') or s['id'])
        try:
            paths=listing(C.route(c,s))
            return dict(**status,ok=True,count=len(paths)),[dict(path=p,name=PurePosixPath(p).stem,serverId=s['id'],serverName=status['name']) for p in paths]
        except ValueError as e:return dict(**status,ok=False,message=str(e)),[]
    with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(one,C.servers(c)))
    return dict(servers=[s for s,_ in results],workflows=[w for _,ws in results for w in ws])


def signature(graph):
    return hashlib.sha256(json.dumps(graph,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def load(data):
    c=connection(data);server=next((s for s in C.servers(c) if s['id']==data.get('serverId')),None)
    if not server:raise ValueError('原云电脑已停用或移除，请重新连接并读取。')
    path=data.get('path')
    if not safe_path(path):raise ValueError('工作流路径无效，请从云端列表选择。')
    routed=C.route(c,server)
    if path not in listing(routed):raise ValueError('云端工作流已移动或删除，请重新读取列表。')
    raw=read(routed,'/userdata/'+quote('workflows/'+path,safe=''))
    digest=signature(raw)
    if data.get('contentHash') and digest!=data['contentHash']:raise ValueError('云端工作流已更新，请重新选择并检查后使用。')
    if not isinstance(raw,dict):raise ValueError('所选文件不是 ComfyUI 工作流。')
    graph=raw.get('prompt',raw.get('workflow',raw))
    info=read(routed,'/object_info',32*1024*1024)
    if not isinstance(info,dict):raise ValueError('没有读到 ComfyUI 节点定义。')
    if isinstance(graph,dict) and isinstance(graph.get('nodes'),list):
        try:graph=comfy_graph.from_ui(graph,info)
        except (KeyError,TypeError,IndexError):raise ValueError('这条工作流含暂不支持的节点或画布结构，请在云端 ComfyUI 检查并重新保存。') from None
    graph=comfy_graph.validate(graph,[])
    return c,server,raw,graph,info,digest


def known_mapping(graph):
    """Reuse optional H3 branches only when all non-bound inputs match the template."""
    for identifier in workflow_templates.WORKFLOWS:
        w=workflow_templates.template(identifier);original=w['prompt']
        if set(graph)!=set(original):continue
        bound={(str(b['nodeId']),b['input']) for b in w['bindings']}
        if all(n['class_type']==original[k]['class_type'] and set(n['inputs'])==set(original[k]['inputs']) and
               all((k,f) in bound or value==original[k]['inputs'][f] for f,value in n['inputs'].items()) for k,n in graph.items()):
            return {k:deepcopy(w[k]) for k in ('bindings','kind','tagStyle','outputNodeIds','baseSize','videoFrameCapNodes','outputScaleNodes') if k in w}
    return None


def automatic_mapping(graph,info):
    known=known_mapping(graph)
    if known:return known,[],True
    # Trace conditioning upstream so a negative encoder never becomes the scene prompt.
    roles={}
    def mark(nid,role,seen):
        if nid in seen or nid not in graph:return
        seen.add(nid);roles.setdefault(nid,set()).add(role)
        for value in graph[nid]['inputs'].values():
            if isinstance(value,list) and len(value)==2:mark(str(value[0]),role,seen)
    for node in graph.values():
        for key,value in node['inputs'].items():
            if key in {'positive','negative'} and isinstance(value,list) and len(value)==2:mark(str(value[0]),key,set())
    bindings=[];prompts=[];media=[]
    media_fields={'LoadImage':('image','image'),'LoadImageMask':('image','image'),'LoadAudio':('audio','audio'),
                  'VHS_LoadAudioUpload':('audio','audio'),'VHS_LoadVideo':('video','video'),'LoadVideo':('video','file')}
    text_classes={'CLIPTextEncode','CLIPTextEncodeSDXL','CR Prompt Text','PrimitiveStringMultiline','StringConstantMultiline','String (Multiline)','Text'}
    for nid,node in graph.items():
        kind=node['class_type'];title=node.get('_meta',{}).get('title',kind)
        for field,value in node['inputs'].items():
            if isinstance(value,(list,dict)):continue
            target=dict(nodeId=nid,input=field)
            if kind in media_fields and field==media_fields[kind][1]:
                media.append(dict(**target,source=media_fields[kind][0],required=True,label=title))
            elif isinstance(value,str) and (field in {'prompt','positive_prompt','negative_prompt'} or kind in text_classes and field in {'text','text_g','text_l','prompt','value'}):
                role=roles.get(nid,set());negative=field=='negative_prompt' or role=={'negative'} or bool(re.search(r'负向|负面|negative',title,re.I))
                if not negative:prompts.append(dict(**target,label=f'{title} · {field} (#{nid})'))
            elif field in {'seed','noise_seed'} and isinstance(value,int):bindings.append(dict(**target,source='seed'))
            elif kind.startswith('EmptyLatent') and field in {'width','height'}:bindings.append(dict(**target,source=field))
    # Prefer explicit numbered labels; preserve graph order for unnamed slots and show it to the user.
    for source in ('image','audio','video'):
        slots=[b for b in media if b['source']==source]
        def order(b):
            number=re.search(r'(?:参考|图像|图片|图|音频|视频|image|audio|video)[\s_-]*(\d+)',b['label'],re.I)
            return int(number[1]) if number else 100000
        for index,b in enumerate(sorted(slots,key=order)):
            b={**b,'index':index};b.pop('label');bindings.append(b)
    if len(prompts)==1:bindings.append({k:v for k,v in prompts[0].items() if k!='label'}|dict(source='prompt'))
    output_ids=[nid for nid,n in graph.items() if info.get(n['class_type'],{}).get('output_node')]
    names=' '.join(graph[n]['class_type'] for n in output_ids).lower()
    kind='video' if any(x in names for x in ('video','animated','gif')) else 'image' if any(x in names for x in ('image','webp')) else ''
    mapping=dict(bindings=bindings,kind=kind,outputNodeIds=output_ids)
    if any('MiniMaxH3' in n['class_type'] for n in graph.values()):mapping['tagStyle']='h3'
    return mapping,prompts,False


def inspect(graph,bindings,info):
    checked=deepcopy(graph)
    # Uploaded scene media replace saved sample filenames at generation time.
    for b in bindings:
        if b['source'] in comfy_graph.MEDIA:checked[str(b['nodeId'])]['inputs'][b['input']]=''
    result=comfy_graph.inspect_graph(checked,info)
    for nid,node in checked.items():
        required=info.get(node['class_type'],{}).get('input',{}).get('required',{})
        for field in required:
            if field not in node['inputs']:result['invalidInputs'].append(f'{nid}.{field}: 缺少必填输入')
    result['ok']=not result['missingNodes'] and not result['invalidInputs']
    return result


def draft(data):
    c,s,raw,graph,info,digest=load(data)
    if not known_mapping(graph):
        outputs=[nid for nid,n in graph.items() if info.get(n['class_type'],{}).get('output_node')]
        graph=comfy_graph.prune(graph,outputs)
    mapping,candidates,known=automatic_mapping(graph,info)
    source=dict(connectionId=c['id'],serverId=s['id'],path=data['path'],contentHash=digest)
    identifier='remote-'+signature(source)[:24]
    w=dict(id=identifier,name=PurePosixPath(data['path']).stem,type='comfyui',connectionId=c['id'],prompt=graph,
           parameters=dict(serverId=s['id']),remoteSource=source,**mapping)
    if isinstance(raw.get('nodes'),list):w['uiWorkflow']=raw
    return w,candidates,known,info


def preview(data):
    w,candidates,known,info=draft(data)
    return dict(workflow=w,promptCandidates=candidates,knownMapping=known,check=inspect(w['prompt'],w['bindings'],info),
                inputs=comfy_graph.media_slots(w))


def reuse_workflow(existing, info):
    checked=deepcopy(existing['prompt'])
    for field in comfy_graph.fields(existing):
        value=existing.get('parameters',{}).get(field['key'])
        if value not in (None,''):checked[field['nodeId']]['inputs'][field['input']]=value
    if not inspect(checked,existing['bindings'],info)['ok']:raise ValueError('已保存的工作流参数与云端当前节点或模型不匹配，请在高级管理中调整。')
    # Reselecting the same snapshot must preserve the user's later parameter edits.
    if existing.get('disabled'):raise ValueError('这个工作流已停用，请在高级管理中启用。')
    return dict(workflow=existing,reused=True)


def use(data):
    import features as F
    if not data.get('contentHash'):raise ValueError('请先选择并检查工作流。')
    w,candidates,known,info=draft(data)
    existing=next((x for x in configuration_catalog.config('workflows') if x['id']==w['id']),None)
    if existing:
        return reuse_workflow(existing, info)
    if not known:
        selected=data.get('promptTarget')
        if len(candidates)>1 or selected:
            candidate=next((c for c in candidates if c['nodeId']+'/'+c['input']==selected),None)
            if not candidate:raise ValueError('请选择承接当前镜头提示词的输入。')
            w['bindings']=[b for b in w['bindings'] if b['source']!='prompt']
            w['bindings'].append({k:v for k,v in candidate.items() if k!='label'}|dict(source='prompt'))
        if not candidates and not comfy_graph.media_slots(w):raise ValueError('还未识别到提示词输入，这条特殊工作流暂需在高级导入中配置映射。')
        w['kind']=w['kind'] or data.get('kind')
    if w['kind'] not in {'image','video'}:raise ValueError('请选择工作流生成的是图片还是视频。')
    check=inspect(w['prompt'],w['bindings'],info)
    if not check['ok']:raise ValueError('这条工作流缺少节点或模型，请先在云端补齐后重新检查。')
    workflow, reused = F.install_workflow(w)
    if reused:
        return reuse_workflow(workflow, info)
    return dict(workflow=workflow, reused=False)


def probe(data):
    import builtin_capabilities as B
    c=configuration_catalog.get_config('connections',data['connectionId'])
    if c['type']!='comfyui':raise ValueError('请选择 ComfyUI 服务。')
    status=C.health(c);result=dict(servers=status)
    w=B.detail(data['builtinId'])['workflow'] if data.get('builtinId') else configuration_catalog.get_config('workflows',data['workflowId']) if data.get('workflowId') else None
    if w and 'parameters' in data:
        w=deepcopy(w);w['parameters']=data['parameters'];comfy_graph.validate_workflow(w)
    checks=[]
    for server in C.servers(c):
        if not next(s for s in status if s['id']==server['id'])['online']:continue
        try:
            routed=C.route(c,server);routed['timeout']=6;info=provider_http.json_request(routed,'/object_info')
            if w:
                graph=deepcopy(w['prompt'])
                for f in comfy_graph.fields(w):
                    if f['key'] in w.get('parameters',{}) and w['parameters'][f['key']] not in ('',None):graph[f['nodeId']]['inputs'][f['input']]=w['parameters'][f['key']]
                check=comfy_graph.inspect_graph(graph,info);check.update(serverId=server['id'],serverName=server.get('name') or server['id'],fields=comfy_graph.fields(w,info));checks.append(check)
        except Exception as e:checks.append(dict(serverId=server['id'],serverName=server.get('name') or server['id'],ok=False,message=str(e)[:500]))
    result['checks']=checks
    return result
