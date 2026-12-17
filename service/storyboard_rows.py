"""Column aliases, table detection and typed row input for storyboard imports."""
import json
import math
import re


FIELDS = {
    'title': ('title', '镜头名称', '名称', '镜头', '镜号', '镜头编号', '镜头号', '序号', 'shot', 'shot number'),
    'action': ('action', '画面', '动作', '内容', '描述', '画面内容', '画面描述', '镜头设计'),
    'dialogue': ('dialogue', '对白', '台词', '口播', '字幕', '对白台词', '旁白'),
    'duration': ('duration', '时长', '正文时间', '时间', '时长（秒）', '时长(秒)', 'duration(s)'),
    'opening': ('opening', '开场', '开始状态'),
    'ending': ('ending', '结束', '结束状态'),
    'framing': ('framing', '景别', '运镜', '机位'),
    'source': ('source', '来源'),
    'keyActions': ('keyactions', '关键动作'),
    'cutReason': ('cutreason', '切镜理由'),
    'sound': ('sound', '声音'),
    'function': ('function', '叙事功能'),
    'shotType': ('shottype', '镜头类型'),
    'insertFor': ('insertfor', '对应主镜'),
    'insertAt': ('insertat', '插入时间'),
    'generationDuration': ('generationduration', '生成时长'),
    'internalShots': ('internalshots', '段内画面'),
    'scene': ('scene', '场景'),
    'timeLayer': ('timelayer', '时间层'),
    'transition': ('transition', '转场'),
    'prompt': ('prompt', '视频提示词', '生成提示词', '视频生成提示词'),
    'notes': ('notes', '备注', '制作提示', '制作备注'),
}
HEADER_ALIASES = {re.sub(r"\s+", "", alias): field for field, names in FIELDS.items() for alias in names}


def header_field(label):
    """Match a whole label or slash-separated label, never arbitrary cell prose."""
    key = re.sub(r'\s+', '', str(label)).casefold()
    if key == 'id':
        return 'id'
    if key in HEADER_ALIASES:
        return HEADER_ALIASES[key]
    for part in re.split(r'[/／、|｜]', key):
        if part in HEADER_ALIASES:
            return HEADER_ALIASES[part]
    return None


def storyboard_table(table):
    candidates = []
    for index, row in enumerate(table[:30]):
        fields = [header_field(cell) for cell in row]
        recognized = set(fields) - {None}
        if recognized & {'title', 'action', 'dialogue', 'opening', 'ending'}:
            candidates.append((len(recognized), -index, fields))
    if not candidates:
        raise ValueError('未找到分镜表头。请提供“画面”“台词”“镜头名称”等列；普通剧本请使用“导入剧本文件”。')
    _, negative_index, fields = max(candidates, key=lambda item: item[:2])
    index = -negative_index
    header = table[index]
    rows = []
    for number, values in enumerate(table[index + 1:], index + 2):
        if not any(cell.strip() for cell in values) or values == header:
            continue
        if len(values) != len(header):
            raise ValueError(f'第{number}行列数与表头不一致，请检查逗号、引号或空列。')
        record = {}
        source = []
        for column, (label, field, value) in enumerate(zip(header, fields, values), 1):
            if not value.strip():
                continue
            source.append(f'{label.strip() or "第"+str(column)+"列"}：{value}')
            if field:
                if field in record:
                    if field in {'duration', 'generationDuration', 'insertAt'}:
                        raise ValueError(f'表头中有多个{field}列，请保留一个明确的时间列。')
                    record[field] += '\n' + value
                else:
                    record[field] = value
        if not record:
            raise ValueError(f'第{number}行没有可识别的分镜内容，请删除备注行或将其移入备注列。')
        # Keep unlabelled client comments and other columns accessible in the shot source.
        record['source'] = '\n'.join(source)
        rows.append(record)
    if not rows:
        raise ValueError('表格只有表头，没有可导入的分镜行。')
    return rows, dict(headerRow=index + 1, count=len(rows), columns=[dict(label=label or f'第{i+1}列', field=field) for i, (label, field) in enumerate(zip(header, fields))])


def storyboard_shot(row, index):
    if isinstance(row, str):
        row = dict(action=row, source=row)
    if not isinstance(row, dict):
        raise ValueError(f'第{index+1}条分镜格式不正确。')
    keys = {str(k).strip().casefold(): v for k, v in row.items()}
    data = {}
    if row.get('id'):data['id']=row['id']
    for target, aliases in FIELDS.items():
        found = next((keys[a] for a in aliases if a in keys), None)
        if found is not None:
            data[target] = found
    data.setdefault('duration', 6)
    for key, label in (('duration', '时长'), ('generationDuration', '生成时长')):
        if key not in data:
            continue
        value = data[key]
        if key == 'generationDuration' and isinstance(value, str) and not value.strip():
            data.pop(key)
            continue
        if isinstance(value, str):
            value = re.sub(r'\s*(?:秒|s|sec(?:onds?)?)\s*$', '', value.strip(), flags=re.I)
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            raise ValueError(f'第{index+1}镜{label}需要明确秒数。') from None
        if isinstance(value, bool) or not math.isfinite(seconds) or not 0 < seconds <= 3600:
            raise ValueError(f'第{index+1}镜{label}应在0到3600秒之间。')
        data[key] = seconds
    if isinstance(data.get('keyActions'),str):
        try:data['keyActions']=json.loads(data['keyActions'])
        except ValueError:data['keyActions']=[x.strip() for x in data['keyActions'].split(';') if x.strip()]
    if 'insertAt' in data:
        value=data['insertAt']
        if isinstance(value,bool):raise ValueError('insertAt需要非负秒数。')
        try:data['insertAt']=float(value)
        except (ValueError,TypeError):raise ValueError('insertAt需要非负秒数。') from None
    for key in FIELDS.keys() - {'duration','generationDuration','keyActions','insertAt','internalShots'}:
        if key in data and not isinstance(data[key], str):
            raise ValueError(f'第{index+1}镜的{key}需要文字。')
    data.setdefault('title', f'镜头 {index+1}')
    return data
