"""Local asset versioning. No remote update service."""
import hashlib
import os


def identity(root, *, commit=None):
    """Identify actual shipped assets, including local uncommitted previews."""
    digest = hashlib.sha256()
    for path in sorted((root / 'app').rglob('*')):
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode() + b'\0')
            digest.update(path.read_bytes())
    commit = os.environ.get('LONGLONG_BUILD_COMMIT', '') if commit is None else commit
    version = os.environ.get('LONGLONG_BUILD_VERSION', '')
    digest.update(commit.encode())
    return dict(buildId=digest.hexdigest(), commit=commit, version=version or '开发版', apiVersion=1)


class Control:
    mailbox = None
    management_url = ''
    def __init__(self,root,*args):
        self.current=identity(root)
    def reserve_task(self,identifier):return True
    def finish_task(self,identifier):pass
    def own(self):pass
    def heartbeat(self,active):pass
    def status(self,*args,**kwargs):
        return dict(current=self.current,connected=False,maintenance='open')

CONTROL=None

def initialize(store):
    global CONTROL
    CONTROL = Control(store.ROOT)

def tracked(method):
    return method

def scheduling_paused():
    return False

def dispatch(handler,path,method,store):
    if path in ('/api/system/version','/api/system/updates') and method=='GET':
        handler.json_response(CONTROL.status())
        return True
    return False
