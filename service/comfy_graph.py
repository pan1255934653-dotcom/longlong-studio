"""Convert ComfyUI canvas graphs with supplied node definitions and validate executable bindings."""
from copy import deepcopy
import math

H3_NODES = {'MiniMaxH3ReferenceToVideo', 'RHMiniMaxH3RefGen', 'MiniMaxH3ImageToVideo'}
UPSCALERS = {'MinimaxH3LatentUpscaler3D': 'mode.scale', 'MiniMaxH3LearnedLatentUpscaleT8Advanced': 'scale_by'}


def from_ui(graph, definitions):
    nodes={str(n['id']):n for n in graph['nodes']}
    links={str(x[0]):x for x in graph.get('links',[]) if isinstance(x,list) and len(x)>=6}
    converted={}
    def linked_value(link_id,seen=None):
        seen=set() if seen is None else seen
        if str(link_id) in seen:raise ValueError('工作流存在循环引用。')
        seen.add(str(link_id));link=links.get(str(link_id))
        if link is None:raise ValueError('工作流连线记录缺失。')
        source=nodes.get(str(link[1]))
        if source is None:raise ValueError('工作流连线指向不存在的节点。')
        if source['type']=='PrimitiveNode':
            values=source.get('widgets_values',[])
            if not values:raise ValueError('PrimitiveNode没有可用值。')
            return values[0]
        if source['type']=='Reroute':
            incoming=next((x.get('link') for x in source.get('inputs',[]) if x.get('link') is not None),None)
            return linked_value(incoming,seen)
        return [str(source['id']),int(link[2])]
    for key,node in nodes.items():
        kind=node['type']
        if kind in {'Reroute','PrimitiveNode','Note','MarkdownNote'}:continue
        if node.get('mode',0) in {2,4}:raise ValueError('工作流含静音或旁路节点，请先在ComfyUI导出对应的API执行图。')
        definition=definitions.get(kind)
        if definition is None:raise ValueError('ComfyUI缺少工作流节点：'+kind)
        inputs={};widgets=node.get('widgets_values',[]);cursor=0
        spec={**definition.get('input',{}).get('required',{}),**definition.get('input',{}).get('optional',{})}
        for name,value in spec.items():
            widget_type=value[0];options=value[1] if len(value)>1 and isinstance(value[1],dict) else {}
            is_widget=(isinstance(widget_type,list) or widget_type in {'INT','FLOAT','STRING','BOOLEAN'}) and not options.get('forceInput')
            if isinstance(widgets,dict) and name in widgets:inputs[name]=widgets[name]
            elif is_widget and isinstance(widgets,list) and cursor<len(widgets):
                inputs[name]=widgets[cursor];cursor+=1
                if name in {'seed','noise_seed'} and cursor<len(widgets) and widgets[cursor] in ['fixed','randomize','increment','decrement']:cursor+=1
            elif 'default' in options:inputs[name]=options['default']
        for socket in node.get('inputs',[]):
            if socket.get('link') is not None:inputs[socket['name']]=linked_value(socket['link'])
        converted[key]=dict(class_type=kind,inputs=inputs,_meta=dict(title=node.get('title',kind)))
    validate(converted,[])
    return converted


def validate(graph, bindings):
    if not isinstance(graph, dict) or not graph:
        raise ValueError('工作流需要ComfyUI导出的API格式JSON。')
    if 'nodes' in graph:
        raise ValueError('这是界面工作流，请在ComfyUI启用开发模式后导出API格式；完整节点图继续保留在原文件中。')
    for key, node in graph.items():
        if not isinstance(node, dict) or not node.get('class_type') or not isinstance(node.get('inputs'), dict):
            raise ValueError(f'节点{key}缺少class_type或inputs。')
    if not isinstance(bindings, list):
        raise ValueError('工作流映射需要数组。')
    mapped=set()
    for b in bindings:
        if not isinstance(b, dict):
            raise ValueError('工作流映射格式不正确。')
        node = graph.get(str(b.get('nodeId')))
        if not node or b.get('input') not in node['inputs']:
            raise ValueError('工作流映射指向不存在的节点或输入。')
        if b.get('source') not in {'prompt','negative_prompt','duration','width','height','seed','image','audio','video','first_frame','last_frame'}:
            raise ValueError('工作流输入来源不正确。')
        target=(str(b['nodeId']),b['input'])
        if target in mapped:
            raise ValueError('同一工作流输入不能重复映射。')
        mapped.add(target)
        if b['source'] in {'image','audio','video','first_frame','last_frame'}:
            index=b.get('index',0)
            if isinstance(index,bool) or not isinstance(index,int) or index<0:
                raise ValueError('媒体映射序号需要从0开始的整数。')
    return deepcopy(graph)


def apply_output_size(graph, workflow, target):
    if not target:
        return graph
    width, height = target['width'], target['height']
    upscalers = [n for n in graph.values() if n['class_type'] in UPSCALERS]
    native = [n for n in graph.values() if n['class_type'] in H3_NODES - {'RHMiniMaxH3RefGen'}]
    scale = 2 if native and upscalers and target['quality'] == '1080P' else 1
    base = [math.ceil(v / scale / 32) * 32 for v in (width, height)]
    if native:
        for node in native:
            node['inputs'].update(width=base[0], height=base[1])
        for node in upscalers:
            field = UPSCALERS[node['class_type']]
            node['inputs'][field] = scale
            if node['class_type'] == 'MinimaxH3LatentUpscaler3D':
                node['inputs']['mode'] = 'scale by multiplier'
            else:
                node['inputs']['size_mode'] = 'scale_by'
    elif not any(n['class_type'] == 'RHMiniMaxH3RefGen' for n in graph.values()):
        for binding in workflow.get('bindings', []):
            if binding['source'] in {'width', 'height'}:
                graph[str(binding['nodeId'])]['inputs'][binding['input']] = base[0 if binding['source'] == 'width' else 1]
    for nid in workflow.get('outputScaleNodes', []):
        if nid in graph:
            graph[nid]['inputs'].update(width=width, height=height)
    return graph


MEDIA={'image','audio','video','first_frame','last_frame'}
SCALARS={'prompt','negative_prompt','duration','width','height','seed'}

LABELS={'duration':'固定时长（秒；留空跟随镜头）','width':'基础宽度（留空跟随画幅）','height':'基础高度（留空跟随画幅）','seed':'随机种子（-1 每次随机）','negative_prompt':'负向提示词',
        'steps':'步数','base_steps':'总步数','coarse_steps':'初采步数','refine_steps':'精采步数','cfg':'CFG','sampler_name':'采样器','scheduler':'调度器','denoise':'降噪强度',
        'vae_name':'VAE 模型','clip_name':'文本编码器','unet_name':'主模型','lora_name':'LoRA 模型','model_name':'模型文件','strength_model':'LoRA 强度',
        'scale_by':'放大倍数','multiplier':'放大倍数','value':'数值','extra_steps':'追加步数','step':'切分步数'}
ADVANCED=set(LABELS)-SCALARS


def media_slots(w):
    slots={}
    for b in w.get('bindings',[]):
        if b['source'] in MEDIA:slots[b['source']]=max(slots.get(b['source'],0),b.get('index',0)+1)
    return slots


def outputs(w):
    # Imported graphs may use custom output classes; all nodes remain selectable.
    return [dict(id=k,label=k+' · '+v.get('_meta',{}).get('title',v['class_type'])) for k,v in w['prompt'].items()]


def fields(w,info=None):
    graph=w['prompt'];mapped={(str(b['nodeId']),b['input']) for b in w.get('bindings',[])};result=[];seen=set()
    for b in w.get('bindings',[]):
        key=b['source']
        if key=='prompt' or key not in SCALARS or key in seen:continue
        seen.add(key)
        result.append(dict(key=key,label=LABELS[key],type='string' if key=='negative_prompt' else 'number',default='' if key!='seed' else -1,
                           advanced=key=='negative_prompt',nodeId=str(b['nodeId']),input=b['input']))
    for nid,node in graph.items():
        for name,value in node['inputs'].items():
            if (nid,name) in mapped or isinstance(value,(list,dict)) or name not in ADVANCED:continue
            spec=((info or {}).get(node['class_type'],{}).get('input',{}))
            definition={**spec.get('required',{}),**spec.get('optional',{})}.get(name,[])
            options=definition[0] if definition and isinstance(definition[0],list) else None
            constraints=definition[1] if len(definition)>1 and isinstance(definition[1],dict) else {}
            result.append(dict(key='node:'+nid+':'+name,label=LABELS.get(name,name)+' · '+nid,type='boolean' if isinstance(value,bool) else 'number' if isinstance(value,(int,float)) else 'string',
                               default=value,advanced=True,nodeId=nid,input=name,options=options,**{k:constraints[k] for k in ('min','max','step') if k in constraints}))
    return result


def defaults(w):
    return {f['key']:f['default'] for f in fields(w)}


def validate_workflow(w):
    params=w.get('parameters',{})
    if not isinstance(params,dict):raise ValueError('工作流默认参数需要对象。')
    allowed={f['key']:f for f in fields(w)}
    for key,value in params.items():
        if key.startswith('node:') and key not in allowed:raise ValueError('参数指向不存在或不支持的节点输入：'+key)
        if key in allowed and value not in ('',None):
            f=allowed[key]
            if f['type']=='number' and (isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value)):raise ValueError(f['label']+'需要有效数字。')
            if f['type']=='string' and not isinstance(value,str):raise ValueError(f['label']+'需要文本。')
            if f['type']=='boolean' and not isinstance(value,bool):raise ValueError(f['label']+'需要布尔值。')
    for key in ('duration','width','height'):
        value=params.get(key)
        if value not in (None,'') and (isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or value<=0):raise ValueError(key+'需要正数。')
    for key in ('width','height'):
        if params.get(key) not in (None,'') and (params[key]!=int(params[key]) or params[key]>16384):raise ValueError('宽高需要不超过16384的整数。')
    seed=params.get('seed',-1)
    if seed not in (None,'') and (isinstance(seed,bool) or not isinstance(seed,int) or not -1<=seed<=2**53-1):raise ValueError('种子需要 -1 或有效非负整数。')
    selected=w.get('outputNodeIds',[])
    if not isinstance(selected,list) or any(not isinstance(n,str) or n not in w['prompt'] for n in selected):raise ValueError('输出节点不存在。')
    for b in w.get('bindings',[]):
        if b.get('optional') and b['source'] in MEDIA:
            omit=b.get('omitNodes',[str(b['nodeId'])])
            if not isinstance(omit,list) or str(b['nodeId']) not in omit or any(n not in w['prompt'] for n in omit):raise ValueError('可选媒体的移除节点无效。')


def reference_slots(job):
    item=job['request']['compiled'];params=job['request']['parameters']
    frame_roles=set(media_slots(job['request']['workflow'])) & {'first_frame','last_frame'}
    refs={kind:[r['mediaId'] for r in item.get('references',[]) if r['type']==kind and r.get('role') not in frame_roles] for kind in ('image','audio','video')}
    refs['audio']+= [v['mediaId'] for v in item.get('voices',[]) if v['mediaId'] not in refs['audio']]
    for role in ('first_frame','last_frame'):refs[role]=[r['mediaId'] for r in item.get('references',[]) if r.get('role')==role]
    overrides=params.get('mediaSlots',{})
    if not isinstance(overrides,dict) or set(overrides)-MEDIA:raise ValueError('素材槽位格式不正确。')
    for kind,ids in overrides.items():
        if not isinstance(ids,list) or any(x is not None and not isinstance(x,str) for x in ids):raise ValueError('素材槽位需要素材编号数组。')
        refs[kind]=[refs[kind][i] if mid=='__auto__' and i<len(refs[kind]) else None if mid=='__auto__' else mid for i,mid in enumerate(ids)]
    return refs


def prune(graph,roots):
    if not roots:return graph
    used=set()
    def visit(n):
        if n in used or n not in graph:return
        used.add(n)
        for v in graph[n]['inputs'].values():
            if isinstance(v,list) and len(v)==2 and isinstance(v[0],str):visit(v[0])
    for root in roots:visit(root)
    return {k:v for k,v in graph.items() if k in used}


def inspect_graph(graph,info):
    missing=sorted({n['class_type'] for n in graph.values()}-set(info));invalid=[]
    for nid,n in graph.items():
        spec=info.get(n['class_type'],{}).get('input',{})
        for key,definition in {**spec.get('required',{}),**spec.get('optional',{})}.items():
            value=n['inputs'].get(key)
            if value is None or isinstance(value,list) or not definition or key in {'image','audio','video'} and value=='':continue
            choices=definition[0];limits=definition[1] if len(definition)>1 and isinstance(definition[1],dict) else {}
            if isinstance(choices,list) and value not in choices:invalid.append(f'{nid}.{key}: {value}')
            if isinstance(value,(int,float)) and not isinstance(value,bool) and (('min' in limits and value<limits['min']) or ('max' in limits and value>limits['max'])):invalid.append(f'{nid}.{key}: 超出服务范围')
    return dict(ok=not missing and not invalid,missingNodes=missing,invalidInputs=invalid)
