"""Read a complete model-authored JSON result with the caller's preamble policy."""
import json
import re


def parse_json(text, *, allow_preamble=False):
    cleaned=re.sub(r'^```(?:json)?\s*|\s*```$','',text.strip())
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        if not allow_preamble:raise
        # Accept a prose introduction followed by one complete JSON document.
        # Never recover a nested fragment from a broken outer document, choose
        # between multiple results, or repair model-authored content.
        start=re.search(r'[\{\[]',cleaned)
        while start:
            try:
                value,end=json.JSONDecoder().raw_decode(cleaned,start.start())
                break
            except json.JSONDecodeError:
                # Only skip a closed, flat prose annotation. JSON-like keys,
                # values or nested structures must not expose an inner fragment.
                annotation=re.match(r'(?:\[[^\[\]{}"]+\]|\{[^\[\]{}":]+\})',cleaned[start.start():])
                if not annotation or re.match(r'\s*(?:-?\d|true\b|false\b|null\b)',annotation[0][1:-1]):raise
                start=re.compile(r'[\{\[]').search(cleaned,start.start()+annotation.end())
        if start is None:raise
        if cleaned[end:].strip():raise ValueError('分镜JSON之后还有其他内容，无法确定唯一完整方案。')
        return value
