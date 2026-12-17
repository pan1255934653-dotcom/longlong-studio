"""Read installed configuration and resolve effective built-in choices in a workspace."""
import json

import workflow_templates
import workspace_runtime


def config(category, db=None):
    if db is None:
        with workspace_runtime.store.connect() as connection:
            return config(category, connection)
    rows=[json.loads(r['data']) for r in db.execute('SELECT data FROM configuration WHERE category=?', (category,))]
    if category=='workflows':
        rows=[workflow_templates.expand(r) for r in rows]
    return rows


def get_config(category, identifier, db=None):
    rows = config(category, db)
    result = next((x for x in rows if x['id'] == identifier), None)
    if not result and category in {'connections','workflows'}:
        records=workflow_templates.connections_with_defaults(rows) if category=='connections' else workflows_with_defaults(rows, db)
        result=next((x for x in records if x['id']==identifier),None)
    if not result:
        raise ValueError('请先配置对应的连接、工作流或插件。')
    return result


def active_workflow(identifier):
    workflow = get_config('workflows', identifier) if identifier else None
    if workflow and workflow.get('disabled'):
        raise ValueError('此工作流已停用，请选择可用工作流。')
    return workflow


def settings(db=None):
    result={s['id']:s for s in config('capabilities',db)}
    if 'builtin-xilin' not in result and 'builtin-autodl' in result:
        result['builtin-xilin']={**result['builtin-autodl'],'id':'builtin-xilin'}
    return result


def workflows_with_defaults(records, db=None):
    choices=settings(db).get('builtin-xilin',{})
    accounts=workflow_templates.connections_with_defaults(config('connections',db))
    default=choices.get('connectionId') or next((c['id'] for c in accounts if c['type']=='autodl' and not c.get('disabled') and not c.get('aliasOf')),workflow_templates.XILIN_CONNECTION_ID)
    saved={w['builtinId']:w for w in records if w.get('builtinId') in workflow_templates.CLOUD_SPECS}
    return [*[w for w in records if w.get('builtinId') not in workflow_templates.CLOUD_SPECS],
            *[saved.get(i) or dict(workflow_templates.template(i),connectionId=default) for i in workflow_templates.CLOUD_SPECS]]
