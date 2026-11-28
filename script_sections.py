"""Recognize script headings and preserve both chapter and episode import formats."""
import re


HEADING = re.compile(
    r'^\s*(?:#{1,6}\s*)?(?P<title>(?P<number>'
    r'第\s*[\d一二三四五六七八九十百千零〇两]+\s*(?P<unit>[集章节回])|'
    r'(?P<english>Episode|EP|Chapter)\s*\d+)[^\n]*)$',
    re.I,
)


def _sections(text):
    """Yield each heading match (None for the preamble) and its trimmed body."""
    heading = None
    lines = []
    for line in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        match = HEADING.match(line)
        if match:
            yield heading, '\n'.join(lines).strip()
            heading, lines = match, []
        else:
            lines.append(line)
    yield heading, '\n'.join(lines).strip()


def parse_chapters(text):
    return [
        dict(name=heading['title'].strip() if heading else '序章', script=body)
        for heading, body in _sections(text) if heading or body
    ]


def episode_structure(text):
    kind = 'single'
    sections = _sections(text)
    _, preamble = next(sections)
    episodes = []
    seen = {}
    for heading, body in sections:
        number = re.sub(r'\s+', '', heading['number']).lower()
        seen[number] = seen.get(number, 0) + 1
        episodes.append(dict(name=heading['title'].strip(), script=body, key=str(len(episodes)),
                             sourceKey=f'{number}:{seen[number]}'))
        if heading['unit'] == '集' or (heading['english'] or '').lower() in ('ep', 'episode'):
            kind = 'episodes'
        elif kind == 'single':
            kind = 'chapters'
    return dict(kind=kind, episodes=episodes, preamble=preamble if episodes else '')
