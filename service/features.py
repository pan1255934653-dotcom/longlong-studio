"""Read, validate and commit workspace configuration and installed workflows."""
import configuration_catalog
import dreamina_cli
import dreamina_profiles
import provider_http
import workspace_runtime
import workflow_templates
import comfy_graph
from copy import deepcopy
from workspace_transactions import begin_write
import hashlib
import json
import re
from urllib.parse import unquote, urlsplit
from uuid import uuid4
import project_access


def prepare_config(category, obj, *, allow_conversion=True, workflow_connection=None):
    if category not in {'plugins', 'connections', 'workflows', 'capabilities'} or not isinstance(obj, dict) or obj.get('delete'):
        raise ValueError('备份配置类型或内容无效。')
    obj = deepcopy(obj)
    # Catalog observations are recomputed, never persisted as configuration.
    if category == 'connections':
        obj.pop('keyConfigured', None)
        for server in obj.get('servers',[]) if isinstance(obj.get('servers'),list) else []:
            if isinstance(server,dict):server.pop('keyConfigured',None)
    obj.setdefault('id', uuid4().hex)
    if category=='capabilities':
        if obj['id'] not in {p['id'] for p in workflow_templates.PLUGINS}:raise ValueError('内置能力标识无效。')
        return dict(id=obj['id'],disabled=bool(obj.get('disabled')),connectionId=obj.get('connectionId',''))
    if category=='workflows' and obj.get('builtinId'):
        obj=workflow_templates.expand(obj)
    if any(k.lower() in {'apikey', 'api_key', 'token', 'password', 'secret'} for k in obj):
        raise ValueError('连接配置使用环境变量名称引用密钥，不保存明文。')
    if category == 'workflows' and 'concurrency' in obj:
        limit=obj['concurrency']
        if isinstance(limit,bool) or not isinstance(limit,int) or not 1<=limit<=64:raise ValueError('工作流并发数需要1到64的整数。')
    if category == 'connections':
        import budget
        budget.validate_connection(obj)
        import reference_providers as R
        if obj.get('type') in R.TYPES:R.configure(obj)
        if obj.get('type') == 'openai':__import__('custom_api').configure(obj)
        if obj.get('type') == dreamina_cli.TYPE:dreamina_cli.configure(obj)
        if obj.get('type') not in {'minimax', 'comfyui', 'plugin', 'openai', 'dreamina-cli'} | R.TYPES:
            raise ValueError('请选择MiniMax、优云智算H3、GeekNow、GrsAI、AutoDL、ComfyUI或插件连接。')
        if obj['type'] not in {'plugin', 'dreamina-cli'} and not re.match(r'^https?://', obj.get('baseUrl', '')):
            raise ValueError('服务地址应以http://或https://开头。')
        if obj.get('keyEnv') and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', obj['keyEnv']):
            raise ValueError('密钥环境变量名不正确。')
        obj['concurrency'] = max(1, min(64, int(obj.get('concurrency', 2))))
        if obj['type']=='comfyui':
            import comfy_workflows as C
            C.validate_pool(obj)
    if category == 'workflows' and obj.get('type') == 'autodl':
        import reference_providers as R
        obj=R.workflow_for({'type':'autodl'},obj)
        if obj.get('builtinId'):return workflow_templates.compact(obj)
        obj['sha256'] = hashlib.sha256(json.dumps({k:v for k,v in obj.items() if k != 'sha256'}, sort_keys=True).encode()).hexdigest()
    elif category == 'workflows':
        graph = obj.get('prompt', obj.get('workflow', {}))
        if isinstance(graph, str):
            graph = json.loads(graph)
        if isinstance(graph,dict) and isinstance(graph.get('nodes'),list):
            if not allow_conversion:raise ValueError('备份工作流需包含已转换的API图，恢复时不访问外部节点服务。')
            if not obj.get('connectionId'):raise ValueError('界面格式工作流需要选择ComfyUI连接，以读取真实节点定义进行转换。')
            obj['uiWorkflow']=deepcopy(graph)
            connection = workflow_connection if workflow_connection is not None else configuration_catalog.get_config('connections',obj['connectionId'])
            graph = comfy_graph.from_ui(graph, provider_http.json_request(connection, '/object_info'))
        obj['prompt'] = comfy_graph.validate(graph, obj.get('bindings', []))
        comfy_graph.validate_workflow(obj)
        if obj.get('type')=='runninghub':__import__('runninghub').validate(obj)
        obj['sha256'] = hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest()
        if obj.get('builtinId'):return workflow_templates.compact(obj)
    if category == 'plugins':
        if obj.get('runtime'):
            import plugin_packages as packages
            packages.validate_manifest(obj)
        elif not isinstance(obj.get('command'), list) or not obj['command'] or not all(isinstance(x, str) for x in obj['command']):
            raise ValueError('插件command需要程序和参数组成的数组。')
        if not isinstance(obj.get('parameters', {}), dict):
            raise ValueError('插件默认参数需要JSON对象，例如{}。')
    return obj


def validate_config_media(value, db, key=''):
    """Check local media references under the configuration write transaction."""
    if isinstance(value, dict):
        for field, item in value.items():
            validate_config_media(item, db, field)
    elif isinstance(value, list):
        for item in value:
            validate_config_media(item, db, key)
    elif isinstance(value, str):
        # Only local URLs refer to this store; providers may use the same path.
        origins = getattr(getattr(workspace_runtime.store, 'AUTH', None), 'public_origins', ())
        local_hosts = {'localhost', '127.0.0.1', '::1'} | {urlsplit(o).hostname for o in origins}
        identifiers = set()
        pattern = r'(?:(?:https?:)?//[^\s"\'<>]*?)?/media/([0-9a-f]{32})(?=[/?#\s"\'<>]|$)'
        for match in re.finditer(pattern, unquote(value)):
            host = urlsplit(match.group(0)).hostname
            if host is None or host in local_hosts:
                identifiers.add(match.group(1))
        if value and (key in {'mediaIds', 'audioId'} or key.endswith(('mediaId', 'MediaId'))):
            identifiers.add(value)
        for identifier in identifiers:
            if not db.execute('SELECT 1 FROM media WHERE id=?', (identifier,)).fetchone():
                raise ValueError('配置引用的素材已删除或不存在，请重新选择素材后保存。')
            project_access.require_media(db, identifier)


def save_config(category, obj):
    if obj.get('delete'):
        return set_config_disabled(category, obj['delete'], True)
    if set(obj) == {'setDisabled', 'disabled'}:
        if type(obj['disabled']) is not bool:
            raise ValueError('请选择启用或停用。')
        return set_config_disabled(category, obj['setDisabled'], obj['disabled'])
    prepared = prepare_config(category, obj)
    with workspace_runtime.store.connect() as db:
        begin_write(db)
        write_config(db, category, prepared)
    return configuration_catalog.get_config(category, prepared['id'])


def set_config_disabled(category, identifier, disabled):
    # Old ComfyUI rows may need a network read to normalize a UI graph. Do it
    # before locking, then compare the complete source so edits cannot be lost.
    while True:
        observed = configuration_catalog.get_config(category, identifier)
        prepared = prepare_config(category, dict(observed, disabled=disabled))
        with workspace_runtime.store.connect() as db:
            begin_write(db)
            if configuration_catalog.get_config(category, identifier, db) != observed:
                continue
            write_config(db, category, prepared)
            break
    return configuration_catalog.get_config(category, identifier)


def write_config(db, category, obj, *, authorizing=False):
    """Write a prepared configuration while holding the workspace writer lock."""
    if category == 'connections':
        records = configuration_catalog.config('connections', db)
        dreamina_profiles.validate_binding(obj, workflow_templates.connections_with_defaults(records), authorizing=authorizing)
    validate_config_media(obj, db)
    if category == 'workflows':
        records = db.execute("SELECT data FROM configuration WHERE category='workflows'")
        for row in records:
            current = json.loads(row['data'])
            if current['id'] == obj['id'] and current.get('builtinId') != obj.get('builtinId') and (current.get('builtinId') or obj.get('builtinId')):
                raise ValueError('此标识已用于另一份工作流，请复制为自定义版本。')
            if obj.get('builtinId') and current.get('builtinId') == obj['builtinId'] and current['id'] != obj['id']:
                raise ValueError('此内置工作流已配置，请编辑现有配置。')
    db.execute('INSERT OR REPLACE INTO configuration VALUES (?,?,?)',
               (category, obj['id'], json.dumps(obj, ensure_ascii=False)))


def register_dreamina(identifier, name, model, identity):
    """Keep the verified profile binding and any settings saved during authorization."""
    with workspace_runtime.store.connect() as db:
        begin_write(db)
        row = db.execute("SELECT data FROM configuration WHERE category='connections' AND id=?",
                         (identifier,)).fetchone()
        current = json.loads(row['data']) if row else {}
        account = prepare_config('connections', dict(current, type=dreamina_cli.TYPE, id=identifier,
                                 name=name, videoModel=model or dreamina_cli.DEFAULT_MODEL, dreaminaIdentity=identity))
        write_config(db, 'connections', account, authorizing=True)
        return account


def install_workflow(workflow):
    """A second installer observes the committed workflow, including intervening edits."""
    prepared = prepare_config('workflows', workflow)
    with workspace_runtime.store.connect() as db:
        begin_write(db)
        row = db.execute("SELECT data FROM configuration WHERE category='workflows' AND id=?",
                         (prepared['id'],)).fetchone()
        if row:
            return workflow_templates.expand(json.loads(row['data'])), True
        write_config(db, 'workflows', prepared)
    return workflow_templates.expand(prepared), False


def import_workflow(data):
    """Validate the new service and graph before committing either record."""
    connection=prepare_config('connections',data['connection'])
    workflow=data['workflow']
    if not isinstance(workflow,dict) or connection['type']!='comfyui' or workflow.get('type')=='autodl' or workflow.get('connectionId')!=connection['id']:
        raise ValueError('导入的工作流需要关联本次新建的 ComfyUI 服务。')
    workflow=prepare_config('workflows',workflow,workflow_connection=connection)
    with workspace_runtime.store.connect() as db:
        begin_write(db)
        validate_config_media(connection, db)
        validate_config_media(workflow, db)
        existing=db.execute('SELECT data FROM configuration WHERE category=? AND id=?',('connections',connection['id'])).fetchone()
        if existing and json.loads(existing[0])!=connection:
            raise ValueError('同名标识的服务连接已变化，请重新选择连接。')
        db.execute('INSERT OR IGNORE INTO configuration VALUES (?,?,?)',('connections',connection['id'],json.dumps(connection,ensure_ascii=False)))
        db.execute('INSERT OR REPLACE INTO configuration VALUES (?,?,?)',('workflows',workflow['id'],json.dumps(workflow,ensure_ascii=False)))
    return dict(connection=connection,workflow=workflow)


def install_plugin(raw, expected, kind):
    import plugin_packages
    preview, package = plugin_packages.inspect(raw)
    if preview['sourceSha256']!=expected:raise ValueError('插件包已变化，请重新检查。')
    if kind not in {'text','image','video'}:raise ValueError('请选择插件输出能力。')
    identifier = 'qingyu-'+preview['packageSha256'][:24]
    manifest = dict(preview,id=identifier,kinds=[kind],timeout=4200)
    # Registration does not execute the package or automatically submit a job.
    plugin=prepare_config('plugins',manifest)
    connection=prepare_config('connections',dict(id=identifier+'-connection',name=plugin['name'],type='plugin',pluginId=identifier,concurrency=1))
    with workspace_runtime.store.connect() as db:
        begin_write(db)
        plugin_packages.store(workspace_runtime.store.DATA,preview['packageSha256'],package)
        row=db.execute('SELECT data FROM configuration WHERE category=? AND id=?',('plugins',identifier)).fetchone()
        if row:return dict(plugin=json.loads(row['data']),alreadyInstalled=True)
        for category,entry in [('plugins',plugin),('connections',connection)]:
            validate_config_media(entry,db)
            db.execute('INSERT INTO configuration VALUES (?,?,?)',(category,entry['id'],json.dumps(entry,ensure_ascii=False)))
    return dict(plugin=plugin,connection=connection,alreadyInstalled=False)
