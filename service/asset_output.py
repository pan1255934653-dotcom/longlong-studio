"""Deterministic adaptation of asset outputs, independent of template identity.

Keep raw results in jobs and unknown fields in this report. Recognition never
asserts source truth; asset_sources owns that separate decision.
"""
from copy import deepcopy
import json
import re

VERSION = 'asset-output-v1'
KINDS = {'character':'character', 'characters':'character', '人物':'character', '角色':'character',
         'scene':'scene', 'scenes':'scene', 'location':'scene', 'locations':'scene', '场景':'scene', '地点':'scene',
         'prop':'prop', 'props':'prop', '道具':'prop', '物品':'prop',
         'voice':'voice', 'voices':'voice', '声音':'voice', '音色':'voice'}
FIELDS = {
    'name':['名称','名字','资产名称','场景名称','场景名','角色名称','人物名称','角色名','人物名','道具名称','道具名','scene_name','character_name','prop_name'],
    'kind':['type','类别','类型','资产类型'], 'sourceName':['原文名称','原名'],
    'aliases':['别名'], 'description':['描述','说明','简介'], 'appearance':['外貌','外观'],
    'outfit':['服装','造型'], 'voice':['声音描述','音色描述'], 'layout':['布局','空间布局'],
    'scale':['尺寸','材质尺寸'], 'imagePrompt':['生图词','生图提示词','图片提示词','image_prompt'],
    'shots':['镜头','出场镜头'], 'evidence':['出处','原文依据'], 'needsReference':['需要参考图']}
KEYS = {alias:field for field,aliases in FIELDS.items() for alias in [field,*aliases]}


def kind(value):
    return KINDS.get(value.strip().casefold()) if isinstance(value,str) else None


def unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('结果含重复字段：'+key)
        result[key]=value
    return result


def json_value(text):
    def invalid(value):raise ValueError('不支持的JSON数值：'+value)
    decoder=json.JSONDecoder(object_pairs_hook=unique,parse_constant=invalid)
    try:return decoder.decode(text)
    except json.JSONDecodeError:pass
    fences=list(re.finditer(r'^\s*```(?:json)?\s*\n([\s\S]*?)^\s*```\s*$',text,re.M|re.I))
    if fences:
        if len(fences)!=1:raise ValueError('返回了多个JSON候选，请保留需要采用的一份。')
        fence=fences[0]
        outside=text[:fence.start()]+text[fence.end():]
        if re.search(r'[\[{]',outside):raise ValueError('JSON代码块外还有其他结构内容，请核对完整结果。')
        return decoder.decode(fence.group(1).strip())
    # Allow a prose preface, but never select one of multiple JSON candidates.
    start=re.search(r'[\[{]',text)
    if start:
        value,end=decoder.raw_decode(text,start.start())
        if text[end:].strip():raise ValueError('JSON之后仍有未识别内容，请核对完整结果。')
        return value
    raise ValueError('不是JSON结果。')


def rows_from_json(value, selected):
    if isinstance(value,list):return [(row,selected) for row in value],[]
    if not isinstance(value,dict):raise ValueError('需要资产列表或分类对象。')
    if any(KEYS.get(key)=='name' and isinstance(item,str) for key,item in value.items()):return [(value,selected)],[]
    rows=[];unknown=[];found=False
    for key,items in value.items():
        label=key.strip().casefold()
        group=kind(label)
        if label in {'assets','资产','资产列表'} or group:
            found=True
            if not isinstance(items,list):raise ValueError('资产分类“'+key+'”需要列表。')
            rows.extend((row,group or selected) for row in items)
        elif label not in {'notes','说明','备注'}:
            unknown.append(dict(field=key,value=deepcopy(items)))
    if not found:
        if any(KEYS.get(key)== 'name' for key in value):return [(value,selected)],[]
        raise ValueError('尚未识别到资产列表；不能将未知字段当作0条资产。')
    return rows,unknown


def table_rows(text, selected):
    rows=[];unread=[];headers=None;group=selected;saw_table=False
    def cells(line):
        return [re.sub(r'\\\|','|',c).strip() for c in re.split(r'(?<!\\)\|',line.strip().strip('|'))]
    for line in text.splitlines():
        clean=line.strip()
        if not clean:continue
        heading=re.sub(r'^#+\s*|[*：:]+$','',clean).strip()
        heading_kind=kind(re.sub(r'(清单|列表|表)$','',heading))
        if heading_kind:
            group=heading_kind;headers=None;continue
        if '|' not in clean:
            if clean not in {'```','```markdown','```md'}:unread.append(clean)
            continue
        values=cells(clean)
        if all(re.fullmatch(r':?-{3,}:?',v.replace(' ','')) for v in values):continue
        normalized=[v.strip('*_` ') for v in values]
        mapped=[KEYS.get(v) for v in normalized]
        if 'name' in mapped:
            if len(set(normalized))!=len(normalized):raise ValueError('表格含重复表头，请核对对应列。')
            headers=normalized;saw_table=True;continue
        if not headers:unread.append(clean);continue
        if len(values)!=len(headers):
            unread.append(clean);continue
        rows.append((dict(zip(headers,values)),group))
    if not saw_table:raise ValueError('尚未识别结果格式。支持JSON资产列表、分类JSON及带名称列的Markdown表格。')
    return rows,[dict(text=line) for line in unread]


def normalize(row, selected):
    if isinstance(row,str):row={'name':row}
    if not isinstance(row,dict):raise ValueError('条目不是资产对象。')
    result={};extras={}
    for key,value in row.items():
        field=KEYS.get(key.strip())
        if not field:extras[key]=deepcopy(value);continue
        if field in result and result[field]!=value:raise ValueError('同一字段出现不同值：'+field)
        result[field]=deepcopy(value)
    name=result.get('name')
    if not isinstance(name,str) or not name.strip():raise ValueError('缺少可识别的资产名称。')
    result['name']=name.strip()
    explicit=kind(result.get('kind'))
    if 'kind' in result and not explicit:raise ValueError('资产类别尚未识别。')
    if explicit and selected and explicit!=selected:raise ValueError('条目类别与所在分类或提取用途冲突。')
    result['kind']=explicit or selected
    if not result['kind']:raise ValueError('缺少资产类别；请选择对应提取用途或在结果中标明类别。')
    for field in ('aliases','shots'):
        value=result.get(field,[])
        if isinstance(value,str):value=[v.strip() for v in re.split(r'[,，、;；\n]',value) if v.strip()]
        if not isinstance(value,list) or any(not isinstance(v,str) for v in value):raise ValueError(field+'需要文字列表。')
        result[field]=value
    evidence=result.get('evidence')
    if isinstance(evidence,str):result['evidence']=[dict(quote=evidence,source='template')]
    elif isinstance(evidence,dict) and isinstance(evidence.get('quote'),str):result['evidence']=[evidence]
    elif evidence is not None and not (isinstance(evidence,list) and all(isinstance(e,dict) and isinstance(e.get('quote'),str) for e in evidence)):
        extras['evidence']=result.pop('evidence')
    if result.get('needsReference') in ('是','true'):result['needsReference']=True
    elif result.get('needsReference') in ('否','false'):result['needsReference']=False
    # Check field types here so one malformed row cannot discard all valid rows.
    import asset_catalog as A
    if A.normalize_record(result,None) is None:return None,extras
    return result,extras


def pending_identity(row, selected):
    """Only prefill unambiguous identity fields for explicit human correction."""
    if isinstance(row,str):return dict(name=row.strip(),kind=selected)
    if not isinstance(row,dict):return dict(name='',kind=selected)
    names={value.strip() for key,value in row.items() if KEYS.get(key)=='name' and isinstance(value,str) and value.strip()}
    categories=[kind(value) for key,value in row.items() if KEYS.get(key)=='kind']
    category=selected
    if categories:
        category=categories[0] if all(value==categories[0] for value in categories) else None
        if selected and category!=selected:category=None
    return dict(name=next(iter(names)) if len(names)==1 else '',kind=category)


def parse(text, selected=None):
    report=dict(version=VERSION,status='unrecognized',format=None,assets=[],indices=[],pending=[],excluded=[],extras=[],warnings=[])
    if not isinstance(text,str) or not text.strip():
        report['warnings']=['模型未返回内容，不能视为没有资产。'];return report
    try:
        if text.lstrip().startswith(('{','[','```json')) or not re.search(r'\|\s*:?-{3,}',text):
            value=json_value(text.strip());rows,extra=rows_from_json(value,selected);report['format']='json'
        else:
            rows,extra=table_rows(text,selected);report['format']='markdown'
        report['extras']=extra
        for index,(row,group) in enumerate(rows):
            try:
                record,unknown=normalize(row,group)
                if record is None:
                    report['excluded'].append(dict(index=index,name=row.get('name',row.get('名称','')) if isinstance(row,dict) else str(row),reason='非资产条目'))
                    continue
                if selected and record['kind']!=selected:raise ValueError('条目类别与本次提取用途不符。')
                report['assets'].append(record)
                report['indices'].append(index)
                if unknown:report['extras'].append(dict(index=index,fields=unknown))
            except ValueError as exc:
                candidate=pending_identity(row,group)
                report['pending'].append(dict(index=index,name=candidate['name'] or '未识别条目',kind=candidate['kind'],
                    reason=str(exc),raw=deepcopy(row),candidate=candidate))
        if report['pending'] or extra:report['status']='partial'
        else:report['status']='recognized' if rows else 'empty'
        if extra:report['warnings'].append('附加内容已保留，部分内容尚未映射为资产字段。')
    except (ValueError,TypeError) as exc:report['warnings']=[str(exc)]
    return report


def review(text, source, selected=None, library=None):
    import asset_sources as G
    parsed=parse(text,selected)
    report=G.review(parsed['assets'],source,selected)
    for item in report['rejected']+report['needsReview']:
        item['index']=parsed['indices'][item['index']]
    if library is not None:
        omitted={item['index'] for item in report['rejected']+report['needsReview']}
        report=G.review_library(report,library,[index for index in parsed['indices'] if index not in omitted])
    report['parsing']={k:v for k,v in parsed.items() if k!='assets'}
    report['rejected'].extend(deepcopy(parsed['excluded']))
    report.setdefault('needsReview',[]).extend(deepcopy(parsed['pending']))
    return report
