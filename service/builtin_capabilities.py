"""Versioned defaults; the database stores only workspace choices and overrides."""
import comfy_graph
import configuration_catalog
import workflow_templates
from copy import deepcopy
import json
from uuid import uuid4
import xilin_workflows as X
import cloud_workflows as H


def catalog():
    connections=workflow_templates.connections_with_defaults(configuration_catalog.config('connections'));choices=configuration_catalog.settings()
    workflows=configuration_catalog.workflows_with_defaults(configuration_catalog.config('workflows'));result=[]
    for p in workflow_templates.PLUGINS:
        if p.get('hidden'):continue
        entry=deepcopy(p);entry.update(category='plugins',system=True,**choices.get(p['id'],{}))
        entry['connectionIds']=[c['id'] for c in connections if workflow_templates.matches(p,c)]
        result.append(entry)
    for identifier in [*workflow_templates.WORKFLOWS,*workflow_templates.CLOUD_SPECS]:
        w=next((w for w in workflows if w.get('builtinId')==identifier),None) or workflow_templates.template(identifier)
        result.append(dict(id=identifier,name=w['name'],type=w.get('type','comfyui'),category='workflows',kinds=[w['kind']],system=True,
                           description=w['description'],origin=w.get('source',{}).get('product','轻语AI 0.3.70 内置工作流'),group=w.get('builtinGroup'),version=str(w['templateVersion']),
                           configuredId=w['id'] if any(x.get('builtinId')==identifier for x in workflows) else None,
                           connectionId=w.get('connectionId'),disabled=w.get('disabled',False),inputs=comfy_graph.media_slots(w)))
    return result


def detail(identifier):
    w=next((w for w in configuration_catalog.workflows_with_defaults(configuration_catalog.config('workflows')) if w.get('builtinId')==identifier),None) or workflow_templates.template(identifier)
    return workflow_detail(w)


def save(data):
    import features as F
    identifier=data.get('id')
    if identifier=='builtin-autodl':identifier='builtin-xilin'
    if identifier not in {*workflow_templates.WORKFLOWS,*workflow_templates.CLOUD_SPECS}:
        if identifier not in {p['id'] for p in workflow_templates.PLUGINS}:raise ValueError('内置能力不存在。')
        return F.save_config('capabilities',dict(id=identifier,disabled=bool(data.get('disabled')),connectionId=data.get('connectionId','')))
    w=detail(identifier)['workflow']
    for key in ('name','connectionId','parameters','outputNodeIds','disabled','concurrency'):
        if key in data:w[key]=deepcopy(data[key])
    if w.get('connectionId') and configuration_catalog.get_config('connections',w['connectionId'])['type']!=w.get('type','comfyui'):raise ValueError('工作流与所选服务类型不一致。')
    return F.save_config('workflows',w)


def copy_workflow(data):
    import features as F
    w=detail(data['id'])['workflow']
    w.pop('builtinId',None);w.pop('templateVersion',None)
    w.update(id=uuid4().hex,name=data.get('name') or w['name']+' · 自定义',disabled=False)
    return F.save_config('workflows',w)


def workflow_detail(w):
    if w.get('adapter') in {workflow_templates.XILIN_ADAPTER,workflow_templates.HOSTED_ADAPTER}:
        fs=(H if w['adapter']==workflow_templates.HOSTED_ADAPTER else X).fields(w)
        return dict(workflow=w,fields=fs,defaults={f['key']:f['default'] for f in fs},inputs=deepcopy(w['contract']['inputs']),outputNodes=[])
    return dict(workflow=w,fields=comfy_graph.fields(w),defaults=comfy_graph.defaults(w),inputs=comfy_graph.media_slots(w),outputNodes=comfy_graph.outputs(w))


def migrate(store):
    names={
        ('connections','desktop-image'):('台式同配置 · GrsAI图片','GrsAI 图片'),
        ('connections','desktop-text'):('台式同配置 · GrsAI文字','GrsAI 文字'),
        ('connections','desktop-video'):('台式同配置 · AutoDL H3','AutoDL H3'),
        ('workflows','desktop-h3-z0903'):('台式 H3 六图三音频高清 · 15秒','H3 六图三音频 · 15秒'),
    }
    with store.connect() as db:
        for (category,identifier),(old,new) in names.items():
            row=db.execute('SELECT data FROM configuration WHERE category=? AND id=?',(category,identifier)).fetchone()
            if row:
                obj=json.loads(row[0])
                if obj.get('name')==old:
                    obj['name']=new
                    db.execute('UPDATE configuration SET data=? WHERE category=? AND id=?',(json.dumps(obj,ensure_ascii=False),category,identifier))
