"""Conservative, local extraction of explicitly stated project settings."""
import csv
from fractions import Fraction
import io
import json
from pathlib import Path
import re
from script_sections import HEADING

LABELS = {
    'name': ('项目名称', '项目名', '剧本名称', '剧本名', '剧本标题', '影片名称', '剧名', '片名', '作品名称', '作品名', 'project name'),
    'ratio': ('画幅', '画面比例', '视频比例', '宽高比', 'aspect ratio', 'aspect_ratio'),
    'style': ('视觉方向', '视觉风格', '画面风格', '美术风格', '整体风格', '风格', 'visual style', 'visual_style'),
}
LIMITS = {'name': 200, 'ratio': 40, 'style': 500}
ALL_LABELS = {label for names in LABELS.values() for label in names}
DESCRIPTION_LABELS = ('项目简介', '故事简介', '剧情简介', '故事梗概', '简介', '梗概')
BODY_METADATA = re.compile(r'^(?:' + '|'.join(re.escape(label) for label in sorted(
    ALL_LABELS | set(DESCRIPTION_LABELS) | {'剧本名', '类型', '题材'}, key=len, reverse=True)) + r')\s*[:：=\t,|｜]', re.I)
DESCRIPTION = re.compile(r'^(?:' + '|'.join(DESCRIPTION_LABELS) + r')\s*[:：=\t]\s*(.+)')
RATIO = re.compile(r'(?<![\d.\-－])(\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)(?![\d.])')
UNKNOWN = re.compile(r'^(?:待定|待确认|待设置|未知|未定|暂无|无|不详|tbd|n/?a|unknown)[。.!！\s]*$', re.I)
RATIO_DETECTION_VERSION = 1


def normalize_ratio(value):
    match = RATIO.fullmatch(value.strip()) if isinstance(value, str) else None
    if not match:
        raise ValueError('画幅请填写明确比例，例如16:9、9:16或1:1。')
    left, right = (Fraction(x) for x in match.groups())
    if not 0 < left <= 10000 or not 0 < right <= 10000:
        raise ValueError('画幅比例两侧都需要大于0且不超过10000。')
    ratio = left / right
    for common in ('16:9', '9:16', '1:1', '4:3', '3:4', '21:9'):
        a, b = common.split(':')
        if ratio == Fraction(int(a), int(b)):
            return common
    return f'{ratio.numerator}:{ratio.denominator}'


def clean_value(value):
    return str(value).strip().strip('"\'').strip().strip('*').strip()


def detect_sources(sources, filename='', *, shared_heading_limit=False):
    """Sources contain plain text or intact table rows (including multiline cells)."""
    candidates = {key: [] for key in LABELS}
    title_candidates = []
    heading_offset = 0

    def add(key, value, source):
        value = clean_value(value)
        if not value or UNKNOWN.fullmatch(value) or len(value) > LIMITS[key]:
            return
        if key == 'ratio':
            try:
                value = normalize_ratio(value)
            except ValueError:
                return
        candidates[key].append((value, source))

    def pair(key, value, source):
        key = clean_value(key).casefold().rstrip('：:')
        field = next((field for field, names in LABELS.items() if key in names), None)
        if not field:
            return
        if clean_value(value).casefold() in ALL_LABELS:
            return  # A horizontal metadata header is not a field value.
        if field == 'ratio':
            if re.search(r'待定|待确认|待设置|未定|未确认|不要|不使用|不采用|暂不|不能|不是|并非|非\s*\d', str(value)):
                return
            for match in RATIO.finditer(str(value)):
                add(field, match.group(), source)
        else:
            add(field, value, source)

    label_pattern = '|'.join(re.escape(label) for names in LABELS.values() for label in names)
    # A following label or table separator ends the value; a semicolon ends it only before
    # another label or at the end of the line, so values such as styles may contain semicolons.
    explicit = re.compile(rf'(?:^|[|｜;；,，\s])(?P<key>{label_pattern})\s*[:：=]\s*(?P<value>.*?)(?=\s+(?:{label_pattern})\s*[:：=]|[|｜]|[,，]\s*(?:{label_pattern})\s*[:：=]|[;；]\s*(?:(?:{label_pattern})\s*[:：=]|$)|$)', re.I)
    for source_name, text in sources:
        grid = text if isinstance(text, list) else None
        lines = ['\t'.join(row) for row in grid] if grid is not None else text.replace('\r\n', '\n').replace('\r', '\n').splitlines()
        # Structured JSON metadata is only read from the root/project object, never shot titles.
        if grid is None and text.lstrip().startswith('{'):
            try:
                obj = json.loads(text)
            except ValueError:
                obj = None
            if isinstance(obj, dict):
                for owner in (obj, obj.get('project'), obj.get('metadata')):
                    if isinstance(owner, dict):
                        for key, value in owner.items():
                            field = {'name': '项目名称', 'ratio': '画幅', 'style': '视觉方向'}.get(key, key)
                            if isinstance(value, str):
                                pair(field, value, source_name + ' · ' + key)
        # Parse whole CSV/TSV records, not physical lines: quoted cells may contain
        # newlines. Office readers supply the original grid so cell boundaries survive.
        tables = [[(i + 1, row) for i, row in enumerate(grid)]] if grid is not None else []
        if grid is None:
            for delimiter in ('\t', '|', ','):
                reader = csv.reader(io.StringIO(text), delimiter=delimiter, strict=True)
                rows, start = [], 1
                try:
                    for cells in reader:
                        if delimiter == '|':
                            if cells and not cells[0].strip(): cells = cells[1:]
                            if cells and not cells[-1].strip(): cells = cells[:-1]
                        rows.append((start, cells))
                        start = reader.line_num + 1
                except csv.Error:
                    continue
                tables.append(rows)
        for rows in tables:
            for index, (line_number, cells) in enumerate(rows):
                source = f'{source_name} · 第{line_number}行'
                for key, value in zip(cells[::2], cells[1::2]):
                    pair(key, value, source)
                # Office grids may be padded to a wider storyboard further down.
                # Only empty cells outside the settings header are padding.
                headers = list(cells)
                while headers and not headers[-1].strip(): headers.pop()
                if len(headers) > 1 and all(clean_value(cell).casefold() in ALL_LABELS for cell in headers):
                    following = index + 1
                    alignment = [cell.strip() for cell in rows[following][1] if cell.strip()] if following < len(rows) else []
                    if alignment and all(re.fullmatch(r':?-{3,}:?', cell) for cell in alignment):
                        following += 1  # Markdown alignment is not a row of settings.
                    if following < len(rows):
                        value_line, values = rows[following]
                        if len(values) >= len(headers) and not any(value.strip() for value in values[len(headers):]):
                            for key, value in zip(headers, values):
                                pair(key, value, f'{source_name} · 第{value_line}行')
        for index, line in enumerate(lines):
            cleaned = re.sub(r'^\s*#{1,6}\s*', '', line.strip()).strip('|').strip().replace('**', '')
            source = f'{source_name} · 第{index + 1}行'
            for match in explicit.finditer(cleaned):
                pair(match['key'], match['value'], source)
            if index + (heading_offset if shared_heading_limit else 0) < 8:
                # Only heading-like lines, not dialogue or titles mentioned inside the story.
                heading = cleaned.rstrip('\t, ').strip()
                if len(heading) <= 180 and not re.search(r'[：:]|第\s*[\d一二三四五六七八九十]+\s*[集章]', heading):
                    title = re.search(r'《([^《》\n]{1,100})》', heading)
                    if title:
                        before = heading[:title.start()]
                        after = heading[title.end():]
                        # Only an empty or explicit heading prefix and an empty or heading-like suffix count;
                        # prose such as 甲说 《雨夜》 or 《雨夜》响起，甲走进房间 does not.
                        before = before.strip()
                        if re.fullmatch(r'(?:[^|｜《》\n]{1,60}[|｜]\s*)?(?:(?:项目|剧本|短片)\s*)?', before) and re.fullmatch(r'(?:\s*[｜|·\-—_]?\s*(?:创意|宣传|广告|品牌)?(?:短片|剧本|分镜表|分镜|脚本|台本|故事板|大纲|企划|策划案?))*\s*', after):
                            title_candidates.append((title[1], source + ' · 标题'))
                # A standalone aspect-ratio heading is explicit; orientation alone is not.
                ratio_line = re.fullmatch(r'\s*(?:横屏|竖屏)?\s*([\d.]+\s*[:：]\s*[\d.]+)\s*(?:横屏|竖屏)?\s*', cleaned)
                if ratio_line:
                    add('ratio', ratio_line[1], source)
                # Script titles often put the delivery format after the episode/version,
                # e.g. 《晨雾》第1集（英文台词版），9:16. Do not scan story prose or clocks.
                title_ratio = re.fullmatch(
                    r'(?:项目|剧本|短片)?\s*《[^《》\n]{1,100}》[^。！？!?：:\n]{0,80}?'
                    r'[,，|｜;；·]\s*(?:横屏|竖屏)?\s*([\d.]+\s*[:：]\s*[\d.]+)\s*(?:横屏|竖屏)?', cleaned)
                if title_ratio:
                    add('ratio', title_ratio[1], source + ' · 标题画幅')
        heading_offset += len(lines)
    if not candidates['name']:
        candidates['name'] = title_candidates
    if not candidates['name'] and filename:
        stem = Path(str(filename).replace('\\', '/')).stem
        stem = re.sub(r'^[（(](?:反馈|修改|终稿|初稿|最终版)[）)]\s*', '', stem).strip()
        generic = re.sub(r'(?<![a-z])(?:ep|episode)\s*\d+|第\s*[\d一二三四五六七八九十百]+\s*[集话章]|v\d+(?:\.\d+)*|(?:最终版|修改版|初稿|终稿|副本)|[\s_\-\d.]+', '', stem, flags=re.I)
        if generic.casefold() not in {'', '剧本', '分镜', '分镜表', '脚本', '文档', '新建文档', '示例剧本', '未命名', 'untitled', 'document', 'script', 'storyboard'} and not re.fullmatch(r'[0-9a-f-]{20,}', stem, re.I):
            # Store the name without trailing version or episode markers such as _v2, -终稿 or _第1集.
            name = re.sub(r'(?:[\s_\-.]*(?:v\d+(?:\.\d+)*|(?<![a-z])(?:ep|episode)\s*\d+|第\s*[\d一二三四五六七八九十百]+\s*[集话章]|最终版|修改版|初稿|终稿|副本|分镜表|分镜脚本|分镜|剧本|脚本|台本|故事板|(?<![a-z])(?:storyboard|script)))+$', '', stem, flags=re.I).strip(' _-.')
            if name:
                add('name', name, '文件名 · ' + Path(str(filename).replace('\\', '/')).name)
    result = {}
    for field, values in candidates.items():
        unique = {}
        for value, source in values:
            unique.setdefault(value, source)
        if len(unique) == 1:
            value, source = next(iter(unique.items()))
            result[field] = dict(value=value, source=source, status='detected')
        else:
            result[field] = dict(value='', source='', status='conflict' if unique else 'missing')
            if unique:
                result[field]['candidates'] = list(unique)[:10]
    return result


def detect(text, filename=''):
    return detect_sources([('正文', text)], filename)


def validate_settings(settings):
    if not isinstance(settings, dict):
        raise ValueError('请核对导入的项目设置。')
    result = {}
    for key, names in LABELS.items():
        value = settings.get(key)
        if not isinstance(value, str) or not value.strip() or UNKNOWN.fullmatch(value.strip()):
            raise ValueError(f'请手动设置{names[0]}，不会沿用旧项目的内容。')
        value = value.strip()
        if len(value) > LIMITS[key]:
            raise ValueError(f'{names[0]}过长，请控制在{LIMITS[key]}字以内。')
        result[key] = normalize_ratio(value) if key == 'ratio' else value
    return result


DEFAULTS = dict(name='未命名故事', ratio='16:9', style='电影写实', description='')


def suggest(text, filename='', metadata=None):
    """Complete local suggestions; inferred/default values are labelled separately."""
    result = {key: dict(value=value, source='默认设置，可随时修改', status='default')
              for key, value in DEFAULTS.items()}
    detected = metadata if metadata is not None else detect(text, filename)
    for key in LABELS:
        if detected.get(key, {}).get('value'):
            result[key] = dict(detected[key])
        elif detected.get(key, {}).get('status') == 'conflict':
            result[key]['source'] = '原文有多个值，暂用默认设置'
    lines = [re.sub(r'^\s*#{1,6}\s*', '', line).strip().strip('|').strip().replace('**', '')
             for line in text.splitlines() if line.strip()]
    body = [line for line in lines if not BODY_METADATA.match(line)
            and not re.fullmatch(r'《[^《》]+》|(?:横屏|竖屏)(?:短片|短剧|视频)?|(?:横屏|竖屏)?\s*[\d.]+\s*[:：]\s*[\d.]+\s*(?:横屏|竖屏)?', line)
            and not HEADING.match(line)]
    if result['name']['status'] == 'default' and body and detected.get('name', {}).get('status') != 'conflict':
        first = body[0].lstrip('*- ').strip()
        heading = first if len(first) <= 30 and not re.search(r'[：:。！？!?，,|\t]', first) else ''
        value = heading or first[:24].rstrip() + ('…' if len(first) > 24 else '')
        if value:
            result['name'] = dict(value=value, source='正文标题' if heading else '正文开头，可重命名', status='inferred')
    if result['ratio']['status'] == 'default' and detected.get('ratio', {}).get('status') != 'conflict':
        orientations = {m.group(1) for line in lines[:12] if (m := re.fullmatch(r'(?:画幅\s*[:：]\s*)?(横屏|竖屏)(?:短片|短剧|视频)?', line))}
        if len(orientations) == 1:
            result['ratio'] = dict(value='9:16' if '竖屏' in orientations else '16:9', source='原文画面方向', status='inferred')
    description = next((m.group(1).strip() for line in lines if (m := DESCRIPTION.match(line))), '')
    explicit_description = bool(description)
    if not description:
        description = ' '.join(body[1:] if body and result['name']['source'] == '正文标题' else body)
    if description:
        result['description'] = dict(value=description[:200] + ('…' if len(description) > 200 else ''),
                                     source='剧本简介' if explicit_description else '正文摘录', status='inferred')
    return result


def source_key(project):
    import hashlib
    text = next((e.get('script', '') for e in project.get('episodes', []) if e.get('script', '').strip()),
                project.get('script', ''))
    filename = project.get('originalFile', '')
    return text, filename, hashlib.sha256((text + '\0' + filename).encode()).hexdigest()


def apply_automatic(project, suggestions):
    automatic = project.get('projectMetadataAuto')
    if not isinstance(automatic, dict):
        return
    evidence = project.setdefault('projectMetadataEvidence', {})
    for key in list(automatic):
        if key not in DEFAULTS or project.get(key, '') != automatic[key]:
            automatic.pop(key, None)  # A manual edit owns this field from now on.
            continue
        if key in suggestions:
            if key == 'description' and suggestions[key].get('source') == '正文摘录' and evidence.get(key, {}).get('source') == '剧本简介':
                continue
            if key == 'name' and suggestions[key].get('status') == 'inferred' and evidence.get(key, {}).get('status') == 'detected':
                continue
            if suggestions[key].get('status') == 'default' and project.get(key) != DEFAULTS[key]:
                continue
            project[key] = automatic[key] = suggestions[key]['value']
            evidence[key] = {k: v for k, v in suggestions[key].items() if k in {'source', 'status'}}
    project['projectMetadataSource'] = source_key(project)[2]
    project['projectRatioDetectionVersion'] = RATIO_DETECTION_VERSION


def reconcile(project):
    automatic = project.get('projectMetadataAuto')
    if not isinstance(automatic, dict):
        return  # Existing projects remain explicitly configured.
    for key in list(automatic):
        if key not in DEFAULTS or project.get(key, '') != automatic[key]:
            automatic.pop(key, None)
    text, filename, digest = source_key(project)
    if not text.strip():
        return
    if project.get('projectMetadataSource') == digest:
        if project.get('projectRatioDetectionVersion') != RATIO_DETECTION_VERSION:
            # Recheck old automatic defaults once after a detector improvement.
            # Missing ownership (a manual choice) still prevents any overwrite.
            apply_automatic(project, {'ratio': suggest(text, filename)['ratio']})
        return
    apply_automatic(project, suggest(text, filename))
