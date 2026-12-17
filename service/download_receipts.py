"""Session-scoped, bounded receipts for attachments streamed by the browser."""
from collections import OrderedDict
import hashlib
import re
from threading import Lock
from time import monotonic

PATHS = frozenset({'/api/export', '/api/backup', '/api/assets/export'})
_LIMIT = 4096
_LIFETIME = 12 * 3600
_ACTIVE = set()
_FINISHED = OrderedDict()
_LOCK = Lock()


def key(session_token, token):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', token):
        return None
    return hashlib.sha256(session_token.encode()).digest(), token


def reserve(receipt):
    if receipt is None:
        return 'accepted'  # Traditional direct downloads do not need a receipt.
    with _LOCK:
        cutoff = monotonic() - _LIFETIME
        while _FINISHED and next(iter(_FINISHED.values()))[0] <= cutoff:
            _FINISHED.popitem(last=False)
        if receipt in _ACTIVE or receipt in _FINISHED:
            return 'duplicate'
        if len(_ACTIVE) == _LIMIT:
            return 'busy'
        if len(_ACTIVE) + len(_FINISHED) >= _LIMIT:
            _FINISHED.popitem(last=False)
        _ACTIVE.add(receipt)
        return 'accepted'


def finish(receipt, result, message=None):
    if receipt is None:
        return
    with _LOCK:
        if receipt in _ACTIVE:
            _ACTIVE.remove(receipt)
            _FINISHED[receipt] = monotonic(), result, message


def details(receipt):
    with _LOCK:
        if receipt in _ACTIVE:
            return {'status':'preparing'}
        saved = _FINISHED.get(receipt)
        if not saved or monotonic() - saved[0] > _LIFETIME:
            return {'status':'unknown'}
        result = {'status':saved[1]}
        if saved[2]:
            result['message'] = saved[2]
        return result


def status(receipt):
    return details(receipt)['status']
