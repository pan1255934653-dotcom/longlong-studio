"""Inspect RunningHub workflow graphs and register selected inputs without submitting jobs."""
import json
import re

import comfy_graph
import comfy_library
import configuration_catalog
import features
import runninghub


PRESETS = []


def mapping_for(graph,info):
    mapping,candidates,known=comfy_library.automatic_mapping(graph,info)
    generators={nid:n for nid,n in graph.items() if n['class_type'] in {'MiniMaxH3ReferenceToVideo','RHMiniMaxH3RefGen'}}
    if not generators:return mapping,candidates,known
    # H3's numbered reference inputs define slot order, not serialized node order.
    media=[];seen=set()
    for nid,node in generators.items():
        for name,value in node['inputs'].items():
            match=re.fullmatch(r'(?:ref_images\.ref_image_|images\.image_)(\d+)|(?:ref_audios\.ref_audio_|audios\.audio_)(\d+)|(?:ref_videos\.ref_video_|videos\.video_)(\d+)',name)
            if not match or not isinstance(value,list):continue
            source,index=next((kind,int(number)) for kind,number in zip(('image','audio','video'),match.groups()) if number is not None)
            cursor=str(value[0]);chain=[]
            while cursor in graph and cursor not in chain:
                chain.append(cursor);n=graph[cursor];fields={'LoadImage':'image','LoadAudio':'audio','VHS_LoadVideo':'video','LoadVideo':'file'}
                if n['class_type'] in fields:
                    field=fields[n['class_type']]
                    if field not in n['inputs']:break
                    # Only remove a missing branch when all its consumers are
                    # internal to that branch or an optional H3 reference input.
                    consumers=[(other,k) for other,item in graph.items() for k,v in item['inputs'].items() if isinstance(v,list) and len(v)==2 and str(v[0]) in chain]
                    optional=all(other in chain or other in generators and re.match(r'(ref_images\.|ref_audios\.|ref_videos\.|images\.|audios\.|videos\.)',k) for other,k in consumers)
                    b=dict(nodeId=cursor,input=field,source=source,index=index)
                    b.update(optional=True,omitNodes=chain) if optional else b.update(required=True)
                    if (cursor,field) not in seen:media.append(b);seen.add((cursor,field))
                    break
                if n['class_type']=='Video Slice' and isinstance(n['inputs'].get('video'),list):cursor=str(n['inputs']['video'][0])
                else:break
        for field in ('duration_seconds',):
            if isinstance(node['inputs'].get(field),(int,float)):mapping['bindings'].append(dict(nodeId=nid,input=field,source='duration'))
        if all(isinstance(node['inputs'].get(k),(int,float)) for k in ('width','height')):
            mapping['baseSize']=[node['inputs']['width'],node['inputs']['height']]
            mapping['bindings'] += [dict(nodeId=nid,input=k,source=k) for k in ('width','height')]
    mapping['bindings']=[b for b in mapping['bindings'] if b['source'] not in comfy_graph.MEDIA or (str(b['nodeId']),b['input']) not in seen]+media
    for nid,n in graph.items():
        title=n.get('_meta',{}).get('title','')
        if n['class_type'] in {'PrimitiveFloat','PrimitiveInt'} and re.search(r'时长|duration',title,re.I):
            mapping['bindings'].append(dict(nodeId=nid,input='value',source='duration'))
    mapping['tagStyle']='h3'
    return mapping,candidates,known


def add_workflow(data):
    c = configuration_catalog.get_config('connections', data.get('connectionId'))
    if c.get('type') != 'runninghub' or c.get('disabled'):raise ValueError('请先连接 RunningHub。')
    remote = runninghub.workflow_id(data.get('link'))
    identifier = 'runninghub-' + comfy_library.signature([c['id'],remote])[:24]
    existing = next((w for w in configuration_catalog.config('workflows') if w['id']==identifier),None)
    if existing:
        return installed_workflow(existing, True)
    result = runninghub.call(c, '/api/openapi/getJsonApiFormat', dict(apiKey=runninghub.key(c),workflowId=remote))
    raw = result.get('data') or {}
    graph = raw.get('prompt')
    if isinstance(graph,str):
        try:graph=json.loads(graph)
        except ValueError:raise ValueError('RunningHub 返回的工作流内容无法读取。') from None
    graph = comfy_graph.validate(graph,[])
    digest = comfy_library.signature(graph)
    if data.get('contentHash') and data['contentHash']!=digest:raise ValueError('平台工作流已更新，请重新粘贴链接。')
    # API graphs have no UI widgets to convert. Infer conventional output classes;
    # unknown classes stay intact and the user chooses the output type once.
    info = {n['class_type']:dict(output_node=bool(re.search(r'SaveImage|SaveVideo|VideoCombine|SaveAnimated|PreviewImage',n['class_type'],re.I))) for n in graph.values()}
    outputs = [nid for nid,n in graph.items() if info[n['class_type']]['output_node'] and n['inputs'].get('save_output') is not False]
    graph = comfy_graph.prune(graph,outputs)
    mapping,candidates,known = mapping_for(graph,info)
    target = data.get('promptTarget')
    if target:
        candidate = next((p for p in candidates if p['nodeId']+'/'+p['input']==target),None)
        if not candidate:raise ValueError('提示词输入已改变，请重新选择。')
        mapping['bindings']=[b for b in mapping['bindings'] if b['source']!='prompt']
        mapping['bindings'].append({k:v for k,v in candidate.items() if k!='label'}|dict(source='prompt'))
    kind = mapping.get('kind') or data.get('kind')
    preset=next((p for p in PRESETS if p['id']==remote),{})
    name = str(data.get('name') or raw.get('workflowName') or raw.get('name') or preset.get('name') or 'RunningHub · '+remote[-6:]).strip()[:120]
    w = dict(id=identifier,type='runninghub',connectionId=c['id'],workflowId=remote,name=name,
             prompt=graph,parameters={},remoteSource=dict(url=runninghub.ORIGIN+'/workflow/'+remote,contentHash=digest),**mapping)
    w['kind']=kind
    if not known and (len(candidates)>1 and not target or kind not in {'image','video'}):
        return dict(needsSelection=True,name=name,promptCandidates=candidates,kind=kind,contentHash=digest,inputs=comfy_graph.media_slots(w))
    if not any(b['source']=='prompt' or b['source'] in comfy_graph.MEDIA for b in w['bindings']):
        raise ValueError('暂未识别到这条工作流的提示词或素材输入，请换用标准文字、图片、音频或视频加载节点。')
    runninghub.validate(w)
    return installed_workflow(*features.install_workflow(w))


def installed_workflow(workflow, reused):
    if workflow.get('disabled'):
        raise ValueError('这条工作流已停用，请先在管理中启用。')
    return dict(workflow=workflow, reused=reused)
