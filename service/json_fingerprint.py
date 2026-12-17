"""Hash persisted request identities using their original compact UTF-8 JSON encoding."""
import hashlib
import json


def request_signature(data):
    encoded = json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()
