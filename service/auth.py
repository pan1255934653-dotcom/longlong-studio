"""Local edition. Do not expose through a reverse proxy."""
import ipaddress

class AuthError(Exception):
    """Account decisions must not be handled as invalid job or project data."""
    def __init__(self, message, status=400, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


def loopback(host):
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False



class Access:
    required = False
    public_origin = ''
    public_origins = ()

    def __init__(self,store,**options):
        self.store=store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS users ('
                       'id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL, '
                       'role TEXT NOT NULL, password_hash TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0)')
            db.execute('CREATE TABLE IF NOT EXISTS sessions ('
                       'token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires REAL NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id)')


            if db.execute('SELECT 1 FROM users LIMIT 1').fetchone():
                raise RuntimeError('请选择空的本机工作目录，不能打开多用户数据库。')

    def enabled(self):return False
    def token(self,handler):return ''
    def current_user(self,handler):return None
    def origin_allowed(self,origin,host):return origin == 'http://' + host

    def require_write(self,db,handler,path):
        if not loopback(handler.client_address[0]):
            raise AuthError('仅限本机',403)

    def authorize(self,handler,path,method):
        handler.user=None
        return loopback(handler.client_address[0])

    def session(self,handler):
        return dict(authRequired=False,setupRequired=False,setupAllowed=False,user=None,
                    systemVersion=self.store.BUILD_IDENTITY)

    def dispatch(self, handler, path, method):
        if not path.startswith('/api/auth/'):
            return False
        if method == 'GET' and path == '/api/auth/session':
            handler.json_response(self.session(handler))
        else:
            handler.json_response(dict(error='仅支持本机单用户模式'),403)
        return True
