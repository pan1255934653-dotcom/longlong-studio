"""Public AutoDL call counts, isolated from credentials and generation requests."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import threading
import time
from urllib.request import Request, urlopen

SOURCE = 'https://autodl.art/large-model/comfyui'
ENDPOINT = 'https://autodl.art/api/v1/comfyui/workflows'
TTL = 6 * 60 * 60
RETRY_INTERVAL = 60
MAX_BYTES = 2 * 1024 * 1024
_lock = threading.Lock()
_states = {}


def fetch_counts():
    request = Request(ENDPOINT, data=json.dumps(dict(page_size=100, page_index=1)).encode(),
                      headers={'Content-Type': 'application/json'}, method='POST')
    with urlopen(request, timeout=5) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('Public statistics response is too large')
    payload = json.loads(raw)
    if (not isinstance(payload, dict) or payload.get('code') != 'Success'
            or not isinstance(payload.get('data'), dict) or not isinstance(payload['data'].get('list'), list)):
        raise ValueError('Public statistics are unavailable')
    counts = {}
    for row in payload['data']['list']:
        if not isinstance(row, dict):
            continue
        identifier, count = row.get('uuid'), row.get('usage_count_7d')
        if isinstance(identifier, str) and identifier and type(count) is int and count >= 0:
            counts[identifier] = count
    if not counts:
        raise ValueError('Public statistics contain no call counts')
    return counts


def _read_cache(path):
    try:
        value = json.loads(path.read_text())
        timestamp = value['fetchedAt']
        counts = value['counts']
        if (type(timestamp) not in (int, float) or not math.isfinite(timestamp) or timestamp <= 0 or timestamp > time.time() + 60
                or not isinstance(counts, dict) or not counts
                or any(not isinstance(k, str) or type(v) is not int or v < 0 for k, v in counts.items())):
            return None
        return dict(fetchedAt=timestamp, counts=counts)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def get(data_dir, force=False):
    path = Path(data_dir) / 'workflow-popularity.json'
    with _lock:
        state = _states.setdefault(str(path), dict(cache=_read_cache(path), attemptedAt=None, failed=False))
        now = time.time()
        cache = state['cache']
        expired = not cache or now - cache['fetchedAt'] >= TTL
        retry_due = state['attemptedAt'] is None or now - state['attemptedAt'] >= RETRY_INTERVAL
        if (force or expired) and retry_due:
            state['attemptedAt'] = now
            try:
                cache = dict(fetchedAt=time.time(), counts=fetch_counts())
                # Timestamp the completed fetch, not the start of a slow request.
                cache['fetchedAt'] = time.time()
                state.update(cache=cache, failed=False)
                try:
                    temp = path.with_suffix('.tmp')
                    temp.write_text(json.dumps(cache))
                    temp.replace(path)
                except OSError:
                    pass  # Read-only data folders can still show the in-memory result.
            except (OSError, ValueError, TypeError, KeyError):
                state['failed'] = True
        cache = state['cache']
        status = ('stale' if state['failed'] or time.time() - cache['fetchedAt'] >= TTL else 'fresh') if cache else 'unavailable'
        return dict(source=SOURCE, windowDays=7, metric='calls', status=status,
                    updatedAt=datetime.fromtimestamp(cache['fetchedAt'], timezone.utc).isoformat() if cache else None,
                    counts=dict(cache['counts']) if cache else {})
