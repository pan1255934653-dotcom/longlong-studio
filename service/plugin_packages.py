"""Managed Python generation packages. Inspection never imports third-party code."""
import ast
import ctypes as C
import ctypes.util
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tempfile
import zipfile

RUNTIME = 'qingyu-python-v1'
MAX_UPLOAD = 32 * 1024**2
MAX_EXPANDED = 128 * 1024**2
MAX_FILES = 512
MAX_CONSTANT = 64 * 1024
SECRET_KEYS = {'token', 'api_key', 'apikey', 'password', 'secret', 'access_token'}
STATE_FILES = {'config.json', '.token_state.json', '.plugin_debug.json', 'task_log.db', '.env'}


def safe_name(name):
    if not isinstance(name, str) or '\\' in name or '\x00' in name or ':' in name:
        raise ValueError('插件包包含不安全的路径。')
    p = PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts or not p.parts:
        raise ValueError('插件包包含越界路径。')
    return str(p)


def rar_entries(raw):
    """Read through libarchive into bounded memory; never extract archive paths."""
    library = ctypes.util.find_library('archive')
    if not library:
        raise ValueError('此主机暂不支持RAR。请将插件文件夹压缩为ZIP后导入。')
    lib = C.CDLL(library)
    def fn(name, args, result):
        f = getattr(lib, name); f.argtypes = args; f.restype = result; return f
    pointer = C.c_void_p
    new = fn('archive_read_new', [], pointer)
    support = fn('archive_read_support_format_rar', [pointer], C.c_int)
    support5 = fn('archive_read_support_format_rar5', [pointer], C.c_int)
    filters = fn('archive_read_support_filter_all', [pointer], C.c_int)
    open_memory = fn('archive_read_open_memory', [pointer, pointer, C.c_size_t], C.c_int)
    next_header = fn('archive_read_next_header', [pointer, C.POINTER(pointer)], C.c_int)
    pathname = fn('archive_entry_pathname_utf8', [pointer], C.c_char_p)
    size = fn('archive_entry_size', [pointer], C.c_int64)
    filetype = fn('archive_entry_filetype', [pointer], C.c_uint)
    hardlink = fn('archive_entry_hardlink', [pointer], C.c_char_p)
    read = fn('archive_read_data', [pointer, pointer, C.c_size_t], C.c_ssize_t)
    free = fn('archive_read_free', [pointer], C.c_int)
    a = new(); data = C.create_string_buffer(raw); total = 0; count = 0
    try:
        support(a); support5(a); filters(a)
        if open_memory(a, data, len(raw)) != 0:raise ValueError('RAR损坏或需要密码。')
        entry = pointer()
        while True:
            status = next_header(a, C.byref(entry))
            if status == 1:break
            if status != 0:raise ValueError('无法读取RAR条目，请检查文件或转成ZIP。')
            count += 1
            if count > MAX_FILES:raise ValueError('插件包文件过多。')
            path = pathname(entry)
            if not path:raise ValueError('插件包文件名编码无法识别，请转成ZIP。')
            name = safe_name(path.decode('utf-8'))
            kind = filetype(entry)
            if kind == stat.S_IFDIR:continue
            if kind != stat.S_IFREG or hardlink(entry):raise ValueError('插件包不能包含链接或特殊文件。')
            length = size(entry); total += length
            if length < 0 or total > MAX_EXPANDED:raise ValueError('插件解包大小超过128MB。')
            chunks = []; remaining = length
            while remaining:
                block = C.create_string_buffer(min(65536, remaining))
                n = read(a, block, len(block))
                if n <= 0:raise ValueError('RAR文件内容不完整。')
                chunks.append(block.raw[:n]); remaining -= n
            yield name, b''.join(chunks)
    finally:
        free(a)


def archive_files(raw):
    if not raw or len(raw) > MAX_UPLOAD:raise ValueError('插件包需为非空文件，且不超过32MB。')
    files = {}
    def add(name, content):
        name = safe_name(name)
        if name.casefold() in {n.casefold() for n in files}:raise ValueError('插件包文件名重复。')
        files[name] = content
    if raw.startswith(b'PK'):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries = z.infolist()
            if len(entries) > MAX_FILES or sum(i.file_size for i in entries) > MAX_EXPANDED:
                raise ValueError('插件包超过512个文件或128MB解包限制。')
            for i in entries:
                safe_name(i.filename)
                kind = stat.S_IFMT(i.external_attr >> 16)
                if kind not in {0, stat.S_IFDIR, stat.S_IFREG}:raise ValueError('插件包不能包含链接或特殊文件。')
                if i.flag_bits & 1:raise ValueError('请先解密插件包。')
                if not i.is_dir():add(i.filename, z.read(i))
    elif raw.startswith(b'Rar!'):
        try:
            for name, content in rar_entries(raw):add(name, content)
        except (AttributeError, OSError) as e:
            raise ValueError('此主机RAR解包能力不可用，请转成ZIP。') from e
    else:raise ValueError('请选择ZIP或RAR插件包。')
    return files


def literal(node, names, state=None):
    """Evaluate only data constants, never Python code or arbitrary calls."""
    if isinstance(node, ast.Constant):return node.value
    if isinstance(node, ast.Name):return names[node.id]
    if isinstance(node, (ast.List, ast.Tuple)):return [literal(x, names, state) for x in node.elts]
    if isinstance(node, ast.Dict):return {literal(k, names, state):literal(v, names, state) for k,v in zip(node.keys,node.values)}
    if isinstance(node, ast.Subscript):return literal(node.value,names,state)[literal(node.slice,names,state)]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):return -literal(node.operand,names,state)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id=='json' and node.func.attr=='dumps':
        value = literal(node.args[0], names, state)
        dumps = state['dumps'] if state else {}
        cached = dumps.get(id(value))
        if cached and cached[0] is value:
            if cached[1] is None:raise ValueError('Constant too large')
            return cached[1]
        if not bounded(value, memo=state['memo'] if state else None):raise ValueError('Constant too large')
        text = json.dumps(value, ensure_ascii=False)
        dumps[id(value)] = (value, text if len(text) <= MAX_CONSTANT else None)
        if len(text) > MAX_CONSTANT:raise ValueError('Constant too large')
        return text
    raise ValueError('Not a data literal')


def bounded(value, max_depth=32, max_size=None, memo=None):
    """Iteratively reject constants nested, expanded or long beyond what parameters need.

    memo is shared across one inspection and keeps each object alive, so ids are
    never reused and an already-checked container is not walked again.
    """
    max_size = MAX_CONSTANT if max_size is None else max_size
    size = lambda x: len(x) if isinstance(x, str) else 1
    if not isinstance(value, (list, dict)):return size(value) <= max_size
    memo = {} if memo is None else memo
    seen = lambda x: id(x) in memo and memo[id(x)][0] is x
    stack = [(value, False)]
    while stack:
        item, done = stack.pop()
        if not isinstance(item, (list, dict)) or (not done and seen(item)):continue
        values = list(item.values()) if isinstance(item, dict) else item
        children = [c for c in values if isinstance(c, (list, dict))]
        if not done:
            stack.append((item, True)); stack.extend((c, False) for c in children if not seen(c)); continue
        depth = 1 + max((memo[id(c)][1] for c in children), default=0)
        keys = sum(size(k) for k in item) if isinstance(item, dict) else 0
        total = 1 + keys + sum(memo[id(c)][2] if isinstance(c, (list, dict)) else size(c) for c in values)
        if depth > max_depth or total > max_size:
            memo[id(item)] = (item, float('inf'), float('inf'))
            return False
        memo[id(item)] = (item, depth, total)
    _, depth, total = memo[id(value)]
    return depth <= max_depth and total <= max_size


def inspect(raw):
    files = archive_files(raw)
    roots = [str(PurePosixPath(n).parent) for n in files if PurePosixPath(n).name == 'info.json' and str(PurePosixPath(n).parent / 'main.py') in files]
    if len(roots) != 1:raise ValueError('请选择单个Python生成插件包，需包含同目录的info.json和main.py。')
    root = PurePosixPath(roots[0]); selected = {}
    for name, content in files.items():
        p = PurePosixPath(name)
        if not p.is_relative_to(root):continue
        relative = p.relative_to(root)
        if '__pycache__' in relative.parts or p.suffix in {'.pyc','.pyo','.db','.log'} or p.name in STATE_FILES or p.name.startswith('.env'):continue
        selected[str(relative)] = content
    try:
        info = json.loads(selected['info.json'])
        if not isinstance(info, dict):raise ValueError('info.json需要对象。')
        tree = ast.parse(selected['main.py'].decode('utf-8-sig'))
    except (UnicodeError, SyntaxError, json.JSONDecodeError, MemoryError, RecursionError) as e:
        raise ValueError('插件元数据或Python源码无法读取：'+type(e).__name__) from None
    if not any(isinstance(n, ast.FunctionDef) and n.name=='generate' for n in tree.body):
        raise ValueError('此包没有受支持的generate(context)入口。')
    constants = {}; state = {'memo': {}, 'dumps': {}}
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name):
            try:value=literal(n.value,constants,state)
            except (ValueError, KeyError, TypeError, IndexError, RecursionError, MemoryError):continue
            if bounded(value, memo=state['memo']):constants[n.targets[0].id]=value
    defaults = constants.get('DEFAULT_PARAMS', {})
    if not isinstance(defaults, dict):defaults = {}
    secret_fields = [k for k in defaults if isinstance(k,str) and k.lower() in SECRET_KEYS]
    defaults = {k:v for k,v in defaults.items() if k not in secret_fields}
    validate_parameters(defaults)
    options = {}
    for field, name in [('workflow_id','WORKFLOW_OPTIONS'),('resolution','RESOLUTION_OPTIONS'),('duration','DURATION_OPTIONS')]:
        value = constants.get(name)
        if isinstance(value,list):
            options[field] = [dict(value=v['value'],label=str(v.get('label',v['value']))) if isinstance(v,dict) and 'value' in v else dict(value=v,label=str(v)) for v in value if isinstance(v,(str,int,float)) or isinstance(v,dict) and 'value' in v]
    imports = sorted({(n.module if isinstance(n, ast.ImportFrom) else a.name).split('.')[0] for n in ast.walk(tree) if isinstance(n,(ast.Import,ast.ImportFrom)) and not getattr(n,'level',0) for a in (n.names if isinstance(n,ast.Import) else [None]) if not isinstance(n,ast.ImportFrom) or n.module})
    local = {PurePosixPath(n).parts[0].removesuffix('.py') for n in selected}
    extras = sorted(set(imports)-sys.stdlib_module_names-local-{'plugin_utils','requests'})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        for name, content in sorted(selected.items()):
            entry = zipfile.ZipInfo(name); entry.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(entry,content)
    package = buf.getvalue(); digest = hashlib.sha256(package).hexdigest()
    if len(package)>MAX_UPLOAD:raise ValueError('整理后的插件包超过32MB，请移除不需要的大文件。')
    folder = root.name.lower()
    kind = 'image' if folder.startswith('image_') else 'text' if folder.startswith('text_') else 'video'
    preview = dict(runtime=RUNTIME,packageSha256=digest,sourceSha256=hashlib.sha256(raw).hexdigest(),entry='main.py',
        kindDetected=folder.startswith(('image_', 'text_', 'video_')),
        name=str(info.get('display_name') or info.get('name') or root.name or '导入插件'),version=str(info.get('version','')),
        description=str(info.get('description','')),author=str(info.get('author','')),kinds=[kind],parameters=defaults,
        secretEnv={k:'' for k in secret_fields},parameterOptions=options,dependencies=extras,
        fileCount=len(selected),omittedFiles=len(files)-len(selected))
    return preview, package


def validate_parameters(value):
    if isinstance(value, dict):
        for k,v in value.items():
            if not isinstance(k,str):raise ValueError('插件参数名称需要文本。')
            if k.lower() in SECRET_KEYS and v:raise ValueError('插件密钥请使用环境变量绑定，不要写入参数。')
            validate_parameters(v)
    elif isinstance(value,list):
        for v in value:validate_parameters(v)


def validate_manifest(p):
    if p.get('runtime') != RUNTIME or not re.fullmatch('[0-9a-f]{64}',str(p.get('packageSha256',''))) or p.get('entry')!='main.py':
        raise ValueError('导入插件运行清单无效。')
    if not isinstance(p.get('secretEnv',{}),dict):raise ValueError('密钥绑定需为对象。')
    for k,v in p.get('secretEnv',{}).items():
        if k.lower() not in SECRET_KEYS or not isinstance(v,str) or v and not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*',v):
            raise ValueError('插件密钥应填写有效环境变量名称。')
    if not isinstance(p.get('kinds'),list) or not p['kinds'] or any(k not in {'text','image','video'} for k in p['kinds']):raise ValueError('请选择插件输出能力。')
    validate_parameters(p.get('parameters',{}))


def package_path(data, digest):
    if not re.fullmatch('[0-9a-f]{64}',str(digest)):raise ValueError('插件包校验值无效。')
    return Path(data)/'plugins'/(digest+'.zip')


def read_package(data, digest):
    path = package_path(data,digest)
    if not path.is_file():raise ValueError('插件文件缺失，请重新导入原包。')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=digest:raise ValueError('插件文件校验失败，请重新导入原包。')
    return raw


def store(data, digest, raw):
    if hashlib.sha256(raw).hexdigest()!=digest:raise ValueError('插件文件校验失败。')
    path = package_path(data,digest); path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        temp=Path(f.name)
        try:f.write(raw); f.flush(); os.fsync(f.fileno())
        except BaseException:temp.unlink(missing_ok=True); raise
    try:os.replace(temp,path)
    finally:temp.unlink(missing_ok=True)


def command(manifest, data, temp, payload, connection):
    validate_manifest(manifest)
    if manifest.get('dependencies'):raise ValueError('插件另需Python依赖：'+', '.join(manifest['dependencies'])+'；本版本尚未适配。')
    raw = read_package(data,manifest['packageSha256'])
    source = Path(temp)/'package'; source.mkdir()
    for name, content in archive_files(raw).items():
        path=source/name; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(content)
    validate_parameters(payload['parameters'])
    secrets = {}
    for field, env in manifest.get('secretEnv',{}).items():
        env = env or connection.get('keyEnv','')
        value = os.environ.get(env,'')
        if not value:raise ValueError('请为插件配置密钥环境变量，并重启服务载入密钥。')
        secrets[field] = value
    payload.update(pluginSecrets=secrets,pluginEntry=str(source/manifest['entry']))
    return [sys.executable,str(Path(__file__).with_name('qingyu_runner.py'))]


def package_digests(configs, jobs):
    manifests=list(configs.get('plugins',[]))+[j.get('request',{}).get('pluginManifest',{}) for j in jobs]
    return {p['packageSha256'] for p in manifests if p.get('runtime')==RUNTIME}
