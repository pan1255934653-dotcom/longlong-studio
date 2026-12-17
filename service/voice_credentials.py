"""Write-only local credentials for API connections, outside project backups."""
import hashlib
import json
import os
import tempfile
from process_lock import WorkspaceLock

TYPES = {'runninghub', 'minimax', 'grsai', 'geeknow', 'autodl', 'compshare-h3', 'minimax-voice', 'doubao-tts', 'bailian-voice', 'openai'}
PREFIX = 'LONGLONG_VOICE_KEY_'
_workspace_directory = None
LOCK = WorkspaceLock(lambda:path().with_name('.voice-credentials.lock'))


def bind_workspace(directory):
    """Resolve the active workspace on access, including read-only readiness processes."""
    global _workspace_directory
    _workspace_directory = directory


def path():
    if _workspace_directory is None:
        raise RuntimeError('工作区尚未初始化。')
    return _workspace_directory() / 'voice-credentials.json'


def read():
    try:
        values = json.loads(path().read_text()) if path().exists() else {}
        if not isinstance(values, dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in values.items()): raise ValueError()
        return values
    except (OSError, ValueError):
        raise ValueError('本机 API 凭证无法读取，请检查文件权限。') from None


def resolve(name):
    if not name: return ''
    if not name.startswith(PREFIX): return os.environ.get(name, '')
    with LOCK:
        return read().get(name, '')


def write(values):
    target = path()
    fd, temporary = tempfile.mkstemp(prefix='.voice-credentials-', dir=target.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(values, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def save_connection(data, configuration):
    data = dict(data)
    key = data.pop('apiKey', '')
    if not isinstance(key, str) or len(key) > 8192 or any(ch in key for ch in '\r\n\x00'):
        raise ValueError('API Key 格式不正确，请粘贴单行密钥。')
    key = key.strip()
    if not key: return configuration.save_config('connections', data)
    if data.get('type') not in TYPES or data.get('delete'):
        raise ValueError('此入口不支持该服务的 API Key。')
    prepared = configuration.prepare_config('connections', data)
    # A connection owns its credential; adding an account never changes another.
    name = PREFIX + hashlib.sha256(prepared['id'].encode()).hexdigest().upper()
    prepared['keyEnv'] = name
    with LOCK:
        previous = read()
        write({**previous, name: key})
        try:
            return configuration.save_config('connections', prepared)
        except Exception:
            write(previous)
            raise
