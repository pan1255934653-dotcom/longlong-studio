"""Interactive authorization and registration of Dreamina accounts in the workspace."""
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

import dreamina_cli
import features
import job_errors


CHALLENGES = {}
AUTH_LOCK = threading.Lock()


def save_account(identifier, name, model):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
        raise ValueError('请输入 1 到 60 字的账号名称。')
    identity, _ = dreamina_cli.account(identifier)
    return features.register_dreamina(identifier, name.strip(), model, identity)


def authorization(data):
    action = data.get('action')
    identifier = data.get('id')
    if action == 'start' and not identifier:
        identifier = uuid4().hex
    dreamina_cli.profile(identifier)
    if action == 'start':
        with AUTH_LOCK:
            now = time.monotonic()
            expired = [key for key, pending in CHALLENGES.items() if pending[0] <= now]
            for key in expired:
                CHALLENGES.pop(key, None)
            if identifier in CHALLENGES:
                return CHALLENGES[identifier][2]
            result = dreamina_cli.invoke(identifier, 'auth', 'login')
            if result.get('state', {}).get('loggedIn'):
                return authorized_models(identifier)
            challenge = result.get('challenge') or {}
            url = challenge.get('verificationUriComplete') or challenge.get('verificationUri') or ''
            parsed = urlsplit(url)
            device = challenge.get('deviceCode')
            if parsed.scheme != 'https' or parsed.hostname != 'dreamina.capcut.com' or not device:
                raise job_errors.OutputParseError('Dreamina 没有返回有效的官方授权页。')
            public = dict(id=identifier, authorizationUrl=url, userCode=challenge.get('userCode'))
            CHALLENGES[identifier] = (now + 480, device, public)
            return public
    if action == 'wait':
        if not dreamina_cli.invoke(identifier, 'auth', 'status').get('loggedIn'):
            with AUTH_LOCK:
                pending = CHALLENGES.get(identifier)
            if not pending or pending[0] <= time.monotonic():
                raise ValueError('授权链接已过期，请重新开始授权。')
            try:
                result = dreamina_cli.invoke(identifier, 'auth', 'wait', '--device-code', pending[1], '--timeout', '6s', timeout=12)
            except (dreamina_cli.CLIError, TimeoutError) as error:
                # CLI 1.3 uses numeric 40011 for an unfinished bounded wait;
                # keep the same challenge while the user completes authorization.
                if isinstance(error, TimeoutError) or error.code == '40011' or error.retryable or error.action in ('wait', 'retry') or error.kind == 'resumable':
                    return dict(id=identifier, authorized=False)
                with AUTH_LOCK:
                    CHALLENGES.pop(identifier, None)
                raise
            if not result.get('state', {}).get('loggedIn'):
                return dict(id=identifier, authorized=False)
        with AUTH_LOCK:
            CHALLENGES.pop(identifier, None)
        return authorized_models(identifier)
    if action == 'save':
        connection = save_account(identifier, data.get('name'), data.get('videoModel'))
        return dict(id=connection['id'], authorized=True)
    raise ValueError('Dreamina 账号操作不正确。')


def authorized_models(identifier):
    options = dreamina_cli.model_options(identifier)
    return dict(id=identifier, authorized=True, models=list(options), modelLabels=options)
