"""Normalize asset records, names, extraction evidence and reference image prompts."""
import script_dialogue
import asset_extraction
from copy import deepcopy
import re
import unicodedata


from storyboard_rows import header_field
from project_metadata import ALL_LABELS as PROJECT_LABELS

KINDS = {'character', 'scene', 'prop', 'voice'}
GENERIC_ROLES = {'女主','男主','反派','主角','配角'}
VISUAL_KINDS = {'character', 'scene', 'prop'}
DETAILS = ('description', 'appearance', 'outfit', 'voice', 'layout', 'scale', 'shots', 'needsReference', 'imagePrompt', 'evidence', 'sourceName', 'sourceKey', 'nameVariants')
LABELS = {'人物':'character', '角色':'character', '出场人物':'character', '主要人物':'character',
          '场景':'scene', '地点':'scene', '场地':'scene', '道具':'prop'}
META_LABELS = {'节奏','结构','色调','质量关键','核心钩子','通用后缀','质量要求','参考片拆解要点','本剧设定','片名','风格','构图','镜头语言','叙事结构','拍摄要求','视觉要求','景别','机位','运镜','镜头参数','配乐','背景音乐','转场','剪辑节奏','提示词','声音','画面','音乐','音效','时间','时长','备注','说明','统一设定','名称','prompt','description','summary'}
NON_SPEAKERS = META_LABELS | GENERIC_ROLES | set(LABELS) | {'旁白', '画外音', '独白', '字幕', '对白', '对话', '台词', '画面', '动作', '开场', '结束', '声音', '音乐', '音效', '时间', '时长', '景别', '提示词', '备注', '说明', '统一设定', '镜头', '场次', '内景', '外景', '名称', 'summary', 'prompt', 'description'}


def name_key(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split()) if isinstance(value, str) else ''


def names(asset):
    return {name_key(x) for x in [asset.get('name'), *asset.get('aliases', [])] if name_key(x)}


def kind_filter(value, allowed=KINDS):
    if value is not None and (not isinstance(value, str) or value not in allowed):
        raise ValueError('资产kind需要' + '、'.join(sorted(allowed)) + '之一。')
    return value


def is_empty(value):
    return value is None or (isinstance(value, str) and not value.strip()) or value == [] or value == {}


def image_prompt(project, asset):
    """The same editable draft is used for extraction and image submission."""
    prompt = asset.get('imagePrompt')
    if isinstance(prompt, str) and prompt.strip():
        return prompt
    fields = (('风格', project.get('style')), ('画幅', project.get('ratio')), ('名称', asset.get('name')),
              ('外貌', asset.get('appearance')), ('造型', asset.get('outfit')), ('布局', asset.get('layout')),
              ('尺寸与比例', asset.get('scale')), ('描述', asset.get('description')))
    purpose = {'character': '单人身份与造型参考图，完整展示人物，保持稳定外观。',
               'scene': '不含人物的空场景参考图，清楚展示固定布局与空间关系。',
               'prop': '单独物件参考图，清楚展示材质、形状与已有尺寸信息。'}.get(asset.get('kind'), '')
    return '\n'.join([*(f'{label}：{value}' for label, value in fields if value is not None and str(value).strip()), purpose]).strip()


def is_metadata_label(value):
    label = unicodedata.normalize('NFKC', value).strip()
    label = re.sub(r'^(?:(?:[#>*_•-]+|(?:[0-9一二三四五六七八九十百]+)[.、)])\s*)+', '', label)
    label = re.sub(r'\([^)]*\)', '', label).strip('*_ ')
    if label.casefold() in PROJECT_LABELS: return True
    label = re.sub(r'\s+', '', label).casefold()
    return bool(re.fullmatch(r'(?:整体|总体|全局|全片|全剧|本片|本剧|统一)*(?:' + '|'.join(re.escape(x) for x in META_LABELS) + r')(?:说明|要求|设定|设计|建议|参考|安排|指导)*',label))


def normalize_record(record, selected_kind):
    if not isinstance(record, dict):
        raise ValueError('提取的资产记录需要对象，模型正文仍保留。')
    raw_kind = record.get('kind')
    # Unknown categories never silently become people.
    if not isinstance(raw_kind, str) or raw_kind not in KINDS or selected_kind and raw_kind != selected_kind:
        return None
    name = record.get('name')
    if name is None or name == '':
        return None
    if not isinstance(name, str):
        raise ValueError('提取的资产名称需要文字。')
    if not name.strip() or is_metadata_label(name.strip()) or re.fullmatch('(?:'+'|'.join(LABELS)+r')(?:清单|列表|表)?\s*\d*', name.strip()):
        return None
    aliases = record.get('aliases', [])
    if not isinstance(aliases, list) or any(not isinstance(x, str) for x in aliases):
        raise ValueError('提取的资产aliases需要文字数组。')
    result = dict(name=name.strip(), kind=raw_kind if isinstance(raw_kind,str) and raw_kind in KINDS else 'character', aliases=[])
    seen = {name_key(name)}
    for alias in aliases:
        key = name_key(alias)
        if key and key not in seen:
            result['aliases'].append(alias.strip()); seen.add(key)
    for field in DETAILS:
        value = record.get(field)
        if is_empty(value):
            continue
        if field == 'evidence':
            valid = isinstance(value, list) and all(isinstance(x, dict) and isinstance(x.get('quote'), str) for x in value)
        elif field == 'nameVariants':
            valid = isinstance(value, list) and all(isinstance(x, dict) and isinstance(x.get('name'), str)
                and x.get('status') in {'candidate', 'verified'} and isinstance(x.get('method'), str)
                and isinstance(x.get('sourceFingerprint'), str)
                and isinstance(x.get('evidence', []), list)
                and all(isinstance(e, dict) and isinstance(e.get('quote'), str) for e in x.get('evidence', [])) for x in value)
        elif field == 'shots':
            valid = isinstance(value, list) and all(isinstance(x, str) for x in value)
        elif field == 'needsReference':
            valid = isinstance(value, bool)
        else:
            valid = isinstance(value, str)
        if not valid:
            raise ValueError('提取的资产' + field + '格式不正确，模型正文仍保留。')
        result[field] = deepcopy(value)
    return result


def clean_name(value):
    if not isinstance(value, str):
        return ''
    value = unicodedata.normalize('NFKC', value).strip().strip('【】[]@“”「」"\' ')
    value = re.sub(r'\([^)]*\)', '', value).strip()
    value = re.sub(r'\s*\b(?:OS|VO|O\.S\.|V\.O\.)\s*$', '', value, flags=re.I).strip()
    return value if 0 < len(value) <= 40 and re.fullmatch(r'[\w\u3400-\u9fff·.\- ]+', value) and not value.isdigit() else ''


def list_names(value):
    for part in re.split(r'[、,，;；/]', value):
        name = clean_name(part)
        if name and name not in {'无', '无人物', '无道具', '无场景', '无对白', 'none'}:
            yield name


def explicit_names(text, speakers=True):
    """Only labelled names are new-entity evidence; prose isn't guessed as NER."""
    text = re.sub(r'\*\*([^*\n]+)\*\*', r'\1', text)
    label = re.match(r'^\s*[#>*\-]*\s*(' + '|'.join(LABELS) + r')(?:清单|列表|表)?\s*\d*\s*[:：]\s*(.+)$', text)
    if label:
        yield from ((name, LABELS[label[1]]) for name in list_names(label[2]))
        return
    # Chinese screenplay slug: 内景/外景 房间 - 夜 (also 内景：房间 / 夜).
    scene = re.match(r'^\s*(?:\d+[.、\-]\s*)?(?:内景|外景|INT\.|EXT\.)\s*[-—:：. ]+\s*(.+?)\s*(?:[-—/]+\s*(?:日|夜|晨|昏|白天|夜晚|DAY|NIGHT))?\s*$', text, re.I)
    if scene:
        name = clean_name(scene[1])
        if name: yield name, 'scene'
        return
    # Prompt/action metadata such as "风格：动画" is not a dialogue signature.
    if not speakers:
        return
    # Import labels in script/settings rows and shot source text are not people.
    for turn in script_dialogue.dialogue_lines(text):
        match = re.match(r'^\s*[->*#]*\s*([^:：\n]{1,60})[:：]\s*\S', turn)
        if not match:
            continue
        name = clean_name(match[1])
        # Normalize list syntax only for metadata checks; keep actual names intact.
        heading = re.sub(r'^\d+\.\s*', '', name)
        section_label = re.sub(r'\s+', '', heading)
        if heading in NON_SPEAKERS or is_metadata_label(heading) or header_field(heading) or re.match(r'^(?:第?[\d一二三四五六七八九十百千零〇两]+[集章节场段幕镜回]|镜头[\d一二三四五六七八九十百千零〇两]+)', section_label):
            continue
        # "角色甲说：" is a speaker, while colon-bearing prose is not a name.
        name = re.sub(r'(?:说道|问道|喊道|答道|说|问|喊|答)$', '', name).strip()
        if name and name not in NON_SPEAKERS:
            yield name, 'character'


def asset_name_index(assets):
    """Index exact names/aliases with the same normalization used for adoption."""
    by_name = {}
    for asset in assets:
        for key in names(asset): by_name.setdefault(key, []).append(asset)
    alternatives = []
    for key in sorted(by_name, key=lambda x: (-len(x), x)):
        # Avoid "Ann" inside "Anna" or "car" inside "scar"; Chinese names
        # can occur without separators, with the longest known phrase first.
        alternatives.append(('(?<![a-z0-9_])' if re.match(r'[a-z0-9_]', key) else '') + re.escape(key) + ('(?![a-z0-9_])' if re.search(r'[a-z0-9_]$', key) else ''))
    return by_name, re.compile('|'.join(alternatives)) if alternatives else None


def role_definitions(passages, expected):
    """Resolve role headings to independently named people, retaining qualifiers."""
    named = {name_key(n): n for n, kind in expected if kind == 'character' and n not in GENERIC_ROLES}
    targets, mentions = {}, set()
    # A relationship prefix is not itself a new name. The following name must
    # already have independent character evidence in the frozen screenplay.
    relationships = r'(?:继母|继父|生母|生父|养母|养父|嫡母|母亲|父亲|嫡姐|嫡妹|庶姐|庶妹|嫡兄|庶兄|兄长|长兄|姐姐|妹妹|弟弟|师父|师兄|师姐|师弟|师妹)'
    for passage in passages:
        for original in passage['quote'].splitlines():
            line = unicodedata.normalize('NFKC', original)
            line = re.sub(r'\*\*([^*\n]+)\*\*', r'\1', line)
            line = re.sub(r'^\s*(?:[#>*•-]+|\d+[.、])\s*', '', line)
            definition = re.match(r'^\s*(女主|男主|反派|主角|配角)\s*(?:\(([^)]+)\))?\s*[:：]\s*(.+)', line)
            if not definition:
                continue
            base, qualifier, body = definition.groups()
            role = base + ('（' + qualifier.strip() + '）' if qualifier else '')
            mentions.add(role)
            people = set()
            for index, item in enumerate(re.split(r'[，,、；;]', body)):
                item = item.strip()
                explicit = re.match(r'^(?:姓名|名字|名叫)\s*[:：为是]?\s*([\u3400-\u9fff·]{2,12})(?=[。\s(]|$)', item)
                if index == 0 and explicit:
                    people.add(explicit[1])
                    continue
                # Stop at descriptive prose, rather than treating later dialogue
                # mentions as more members of a role list.
                label = item.split('(', 1)[0].strip().rstrip('。')
                key = name_key(label)
                if key not in named:
                    key = name_key(re.sub('^' + relationships, '', label))
                if key not in named:
                    break
                people.add(named[key])
            if people:
                targets.setdefault(role, set()).update(people)
                targets.setdefault(base, set()).update(people)
    return targets, mentions


def narrative_spans(line):
    """Separate labelled production metadata from narrative on the same line.

    Keep exact source substrings, including ordinary sentences after a location.
    A style reference is not evidence just because a later field contains a scene.
    """
    markers = [m for m in re.finditer(r'(?:^|(?<=[。；;\s]))\s*([^：:。；;，,\n]{1,24})[：:]', line)
               if is_metadata_label(m[1]) or m[1].strip() in LABELS or m[1].strip() in {'动作','内景','外景'}]
    if not markers:
        label = re.sub(r'^[#*\s]+','',line).split('：')[0].split(':')[0].strip()
        return [line.strip()] if line.strip() and not is_metadata_label(label) else []
    spans=[]
    prefix=line[:markers[0].start()].strip()
    if prefix:spans.append(prefix)
    for index,marker in enumerate(markers):
        if not is_metadata_label(marker[1]):
            end=markers[index+1].start() if index+1<len(markers) else len(line)
            spans.append(line[marker.start():end].strip())
    return spans


def review_extraction(records, source, selected_kind=None, *, evidence_limit=5, split_metadata=False, identity_aliases=False):
    """Ground proposed entities in frozen input; never mutate a project during preview."""
    kind_filter(selected_kind)
    if not isinstance(records, list): raise ValueError('提取结果需要assets数组，模型正文仍保留。')
    def source_spans(line):
        if identity_aliases and re.match(r'^\s*(?:[#*>-]+\s*)?(?:全片|全剧|全局|本片|本剧|统一|整体)[^：:\n]{0,16}(?:设定|约定|要求|说明)\s*[:：]',line):return []
        if split_metadata:return narrative_spans(line)
        label = re.sub(r'^[#*\s]+','',line).split('：')[0].split(':')[0].strip()
        return [line.strip()] if line.strip() and not is_metadata_label(label) else []
    passages = []
    for number, line in enumerate(source.get('script','').splitlines(),1):
        for span in source_spans(line):
            passages.append(dict(source='script',line=number,quote=span,**({'sourceLine':line} if split_metadata else {})))
    for row in source.get('shots',[]):
        for key, value in row.items():
            if key not in asset_extraction.SOURCE_FIELDS: continue
            if isinstance(value,list): value = '、'.join(str(x.get('name','')) if isinstance(x,dict) else str(x) for x in value)
            if isinstance(value,str):
                for line in value.splitlines():
                    for span in source_spans(line):
                        passages.append(dict(source='shot.'+key,shotId=row.get('id'),quote=span,**({'sourceLine':line} if split_metadata else {})))
    # Explicit typed fields and dialogue signatures establish both coverage and kind.
    field_kinds = {'shot.scene':'scene','shot.props':'prop','shot.characters':'character'}
    expected = []
    for passage in passages:
        kind = field_kinds.get(passage['source'])
        if kind:
            expected.extend((n,kind) for n in list_names(passage['quote']))
        elif passage['source'] in {'script','shot.dialogue','shot.source'}:
            text=passage['quote']
            # A labelled description is one declaration, not a comma-separated
            # list of entities: hair, costume and action clauses are attributes.
            voice_labels={'声音人物','声音角色','画外音人物','发声者'}
            label=re.match(r'^\s*(?:[#*>-]+\s*)?('+ '|'.join([*LABELS,*sorted(voice_labels)]) +r')\s*[:：]\s*(.+)',text) if identity_aliases else None
            if label and label[1] in voice_labels:
                name=clean_name(re.split(r'[，,。]',label[2],maxsplit=1)[0])
                if name:expected.append((name,'voice'))
                continue
            if label:
                text=label[1]+'：'+re.split(r'[，,。]',label[2],maxsplit=1)[0]
            expected.extend(explicit_names(text))
    role_targets, role_mentions = role_definitions(passages, expected)
    roles = {name_key(role):next(iter(targets)) for role,targets in role_targets.items() if len(targets)==1}
    multiple_roles = {name_key(role) for role,targets in role_targets.items() if len(targets)>1}
    # Structured fields can also contain a role instead of its declared names.
    expected = [(target,kind) for name,kind in expected
                for target in (sorted(role_targets.get(name, {name})) if kind=='character' else [name])]
    for role in sorted(role_mentions):
        expected.extend((name,'character') for name in sorted(role_targets.get(role,{role})))
    declared = {}
    for name, kind in expected:
        declared.setdefault(name_key(name), set()).add(kind)
    accepted, rejected = [], []
    for record in records:
        # Provider evidence is untrusted and replaced below, even if malformed.
        candidate = normalize_record({k:v for k,v in record.items() if k!='evidence'} if isinstance(record,dict) else record, selected_kind)
        if candidate is None:
            rejected.append(dict(name=record.get('name','') if isinstance(record,dict) else '',reason='非资产条目或类型不正确'))
            continue
        role_key = name_key(candidate['name'])
        if candidate['kind']=='character' and role_key in multiple_roles:
            rejected.append(dict(name=candidate['name'],reason='该角色称谓对应多个人物，请分别使用原文实名'))
            continue
        if candidate['kind']=='character' and role_key in roles:
            role=candidate['name'];candidate['name']=roles[role_key]
            candidate['aliases']=list(dict.fromkeys([role,*candidate['aliases']]))
        # Alias overlap must not merge distinct people or conceal missing names.
        def linked_alias(alias):
            if roles.get(name_key(alias))==candidate['name']: return True
            for first, second in [(candidate['name'],alias),(alias,candidate['name'])]:
                relation = re.escape(name_key(first)) + r'\s*(?:[(,]\s*)?(?:'+('又名|别名|昵称|小名|本名|原名|(?:大家|人们|通常|平时)?(?:称|叫)|人称|被称为|叫作|又叫|亦称|简称|也叫' if identity_aliases else '又名|别名|昵称|小名|本名|原名')+r')\s*[:为是]?\s*' + re.escape(name_key(second)) + r'(?=$|[),。;；\s])'
                if any(re.search(relation,name_key(p['quote'])) for p in passages): return True
            return False
        proposed_aliases = list(candidate['aliases'])
        candidate['aliases'] = [alias for alias in candidate['aliases'] if linked_alias(alias)]
        import asset_identity as I
        variants = I.variants_for(candidate, source, proposed_aliases)
        if variants: candidate['nameVariants'] = variants
        keys = {name_key(candidate['name'])}
        if identity_aliases:keys.update(name_key(alias) for alias in candidate['aliases'])
        if candidate['kind']=='voice': keys |= {name_key(re.sub(r'(?:声音|声线|音色)$','',candidate['name']))}
        known_kinds = declared.get(name_key(candidate['name'])) or set().union(*(declared.get(key,set()) for key in keys))
        compatible = {candidate['kind']} | ({'character'} if candidate['kind']=='voice' else set())
        if known_kinds and not known_kinds & compatible:
            rejected.append(dict(name=candidate['name'],reason='提取类型与原文或已采用分镜明确标注的资产类型不一致'))
            continue
        evidence = []
        for passage in passages:
            if passage['source'] in field_kinds and field_kinds[passage['source']] not in compatible:
                continue
            text = name_key(passage['quote'])
            if any(key and (re.search(r'(?<![a-z0-9_])'+re.escape(key)+r'(?![a-z0-9_])',text) if re.fullmatch(r'[a-z0-9_ .-]+',key) else key in text) for key in keys):
                evidence.append(deepcopy(passage))
        if not evidence:
            rejected.append(dict(name=candidate['name'],reason='在本次剧本与已采用分镜中找不到主名称依据'))
            continue
        candidate['evidence'] = evidence[:evidence_limit]
        accepted.append(candidate)
    found = {(a['kind'],key) for a in accepted for key in names(a)}
    uncovered = [dict(name=n,kind=k) for n,k in dict.fromkeys(expected) if (not selected_kind or k==selected_kind) and (k,name_key(n)) not in found]
    return dict(assets=accepted,rejected=rejected,uncovered=uncovered)
