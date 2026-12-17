"""Opt-in contracts for the independent batch preset; legacy requests are untouched.

Schemas intentionally use only the provider-tested object/array/scalar subset.
The local validator covers exactly that subset and rejects unsupported keywords.
"""
import prompt_speakers
import asset_identity
from copy import deepcopy
import hashlib
import json
import math
import re
from urllib.parse import urlsplit

import storyboard as SB

VERSION = 'h3-batch-v1'
S = {'type':'string'}
N = {'type':'number'}


def obj(properties):
    return dict(type='object',properties=properties,required=list(properties),additionalProperties=False)


def array(items):return dict(type='array',items=items)


def schema_for(operation, target=None, compiled=None):
    if operation == 'assets':
        fields={k:S for k in ('name','sourceName','description','appearance','outfit','voice','layout','scale','imagePrompt')}
        fields.update(kind=dict(type='string',enum=['character','scene','prop','voice']),aliases=array(S),shots=array(S),
                      needsReference={'type':'boolean'},evidence=array(obj(dict(quote=S,source=S))))
        return obj(dict(assets=array(obj(fields))))
    if operation == 'split':
        view=obj({**{k:S for k in ('title','source','action','dialogue','opening','ending','framing','sound','scene','timeLayer','transition')},'duration':N})
        shot=obj(dict(id=S,title=S,duration=N,generationDuration=N,scene=S,timeLayer=S,internalShots=array(view)))
        return obj(dict(shots=array(shot),notes=array(S)))
    if operation == 'prompt':
        fields=SB.H3_FIELDS if SB.h3_reference_route(compiled or {},target) else SB.H3_INTEGRATED_FIELDS
        main=dict(fields=obj({k:S for k in fields})) if (target or {}).get('isH3') else dict(prompt=S)
        return obj(dict(**main,params=obj(dict(duration=N)),issues=array(S),splitPlan=array(obj(dict(duration=N,actions=array(S))))))
    return None


def production_context(script):
    """Keep source-backed project notes, falling back to one source copy if unsegmented."""
    lines=script.splitlines()
    if not any(line.strip() for line in lines):return []
    # Only trim a source with an explicit narrative boundary. Unknown prose is
    # retained, not silently classified as irrelevant by a vocabulary filter.
    body=re.compile(r'^\s*(?:#{1,6}\s*)?(?:[【\[]?(?:剧本正文|剧情正文|正文|分镜正文|剧情|分镜)[】\]]?\s*[:：]?\s*$|第[\d一二三四五六七八九十百]+[场幕镜]|镜头\s*\d+|\d+\s*[–—~～-]\s*\d+\s*秒|INT\.|EXT\.|@\s*$)',re.I)
    boundaries=[i for i,line in enumerate(lines) if body.match(line)]
    def passage(start,end,kind):
        return dict(source='script',startLine=start+1,endLine=end,kind=kind,text='\n'.join(lines[start:end]).strip())
    if not boundaries:return [passage(0,len(lines),'unsegmented_source')]
    result=[];first=boundaries[0]
    if any(line.strip() for line in lines[:first]):result.append(passage(0,first,'preface'))
    import asset_catalog as A
    # Explicit production headings can also appear between scenes. Preserve
    # multiline blocks verbatim; their scope remains for the author to resolve.
    def note(line):
        clean=re.sub(r'^\s*[#*【\[>•-]+\s*','',line).strip()
        label=re.split(r'[:：]',clean,maxsplit=1)[0].strip('】]*_ ')
        return bool(re.match(r'^(?:全片|全剧|全局|本片|本剧|统一|整体)',clean)
                    or re.match(r'^(?:视觉|摄影|声音|音效|音轨|字幕|表演|制作|美术|风格|参考)(?:.*(?:设定|约定|要求|说明|基调)|\s*[:：])',clean)
                    or A.is_metadata_label(label) and label not in {'时间','时长','名称','片名'})
    i=first
    while i<len(lines):
        if not note(lines[i]):i+=1;continue
        start=i;i+=1
        while i<len(lines) and lines[i].strip() and not body.match(lines[i]):
            # An unindented new labelled line is its own source unit.
            if re.match(r'^\S[^：:\n]{0,30}[:：]',lines[i]) or re.match(r'^\s*#{1,6}\s',lines[i]):break
            i+=1
        result.append(passage(start,i,'labelled_note'))
    return result


def shot_reference_key(value):
    """Compare source shot labels without confusing shot 1 with shot 10."""
    import asset_catalog as A
    key=A.name_key(value)
    number=re.fullmatch(r'(?:镜头|shot|sh)\s*(\d+)|第\s*(\d+)\s*镜',key)
    return 'shot:'+str(int(number[1] or number[2])) if number else key


def source_shot_keys(current):
    """Keep asset occurrence links when adoption gives a segment fresh IDs.

    Source headings are provenance, unlike incidental mentions in action prose.
    These links retain candidates; they do not bind media or choose a variant.
    """
    keys=set()
    for row in [current,*(current.get('internalShots') or [])]:
        keys.update(shot_reference_key(row.get(k)) for k in ('id','sourceId','sourceShotId'))
        source=row.get('source') or ''
        labels=re.finditer(r'^\s*(?:#{1,6}\s*|@\s*)?[\[【]?\s*((?:镜头|shot|sh)\s*\d+|第\s*\d+\s*镜)(?=\s|[\]】|｜:：.、—–-]|$)',source,re.I|re.M)
        keys.update(shot_reference_key(m[1]) for m in labels)
    return keys-{''}


def relevant_assets(data):
    """Select candidate assets, never infer a unique costume from an ambiguous name."""
    import asset_catalog as A
    current=data.get('currentShot',{})
    content=A.name_key(json.dumps([current,data.get('currentPrompt','')],ensure_ascii=False))
    ids={r.get('assetId') for r in data.get('references',[])}
    ids.update(i for relation in data.get('assetRelations',{}).get('states',[]) for i in relation.get('assetIds',[]))
    ids.update(data.get('assetSelections',{}).values())
    shot_ids=source_shot_keys(current)
    selected=[]
    for asset in data.get('assets',[]):
        names=[asset.get('name',''),asset.get('sourceName',''),*asset.get('aliases',[])]
        names+=[re.sub(r'\([^)]*\)\s*$','',A.name_key(name)).strip() for name in names]
        # Adoption preserves display names and version identities. Use the same
        # count/classifier handling as source validation only for selection.
        names+=[asset_identity.unquantified_name(A.name_key(name)) for name in names]
        keys={A.name_key(name) for name in names if A.name_key(name)}
        matched=any((re.search(r'(?<![a-z0-9_])'+re.escape(key)+r'(?![a-z0-9_])',content) if re.search(r'[a-z]',key) else key in content) for key in keys)
        if asset.get('id') in ids or matched or shot_ids.intersection(shot_reference_key(x) for x in asset.get('shots',[])):
            selected.append(asset)
    return selected


def compose(common, template, operation, data):
    data=deepcopy(data)
    data['productionPolicy']=dict(generationPreference='镜数与计划时长按内容和表演节奏确定；保留已确认安排；实际生成请求服从本次明确参数及模型范围',
                                  plannedDuration='duration',generationDuration='generationDuration',
                                  review='计划采用时长不是已经审片确认的可用时长')
    if operation in {'prompt','blocking','asset_prompt'}:
        data['productionContext']=production_context(data.get('script',''))
        if operation=='prompt':
            data['storySoundNotes']=[line.strip() for line in data.get('script','').splitlines()
                if re.search(r'(?:全片|全剧|本片|本剧|声音设定|音效设定|音轨设定).*(?:声|音|对白|旁白|台词)',line)]
        data.pop('script',None)
        if operation=='asset_prompt':data['assets']=[]
        else:
            data['assets']=relevant_assets(data)
            data['assetContextInstruction']='assets按实名、别名、版本原名、原稿镜号/来源ID和绑定关系保留候选。资产出场镜号与currentShot及internalShots.source中的原稿镜号关联，不要求动作逐字重复资产全名。保留不等于全部出镜；同一人物多版本依当前时间层、已定造型和assetSelections/实际绑定判断，不把候选合成一个人或恢复不合本段的衣着。'
        # Internal camera rows already carry the source/action plan.
        data.pop('firstInternalShot',None)
        data.get('currentShot',{}).pop('internalTimeline',None)
    if operation=='memory' and data.get('episodes'):data.pop('script',None)
    if operation in {'prompt','blocking'}:
        data.setdefault('evidenceScope',{})['instruction']='previousShots是已采用的分镜计划，references的媒体可见范围以本次标记为准，未读像素不能声称看过成片。按当前已定画面编写连续性；连续时空内未写换装、归还或解除接触就不恢复静态资产默认值。原稿明确跳切或省略时间时直接采用新场景起态，不补过场来解释省略。原文缺少的手别等可作一致的制作设计，不冒充观察事实。'
        data['continuityPolicy']=dict(priority=['本次明确修改要求；refine时保留人工稿','当前已定画面','同一叙事时间线前段状态','静态资产默认描述'],
            conflicts='较高优先级已明确的状态直接写入正文；同等优先级且无法定位时间的冲突才待确认。连续性承接适用于连续时空；跳切、省略和闪回按当前场景、时间层及已定起态处理，不补造中间事件。')
        previous=data.get('previousShots',[])
        if previous:
            last=previous[-1]
            data['continuityPolicy']['previousPlanEnd']=dict(timeLayer=last.get('timeLayer',''),
                text=last.get('ending') or next((line.strip() for line in reversed((last.get('action') or '').splitlines()) if line.strip()),''),
                source='previousShots[-1].ending or last action line',
                use='连续时空内作为下一段起态；它是已定剧情计划，不是实片观察。当前明确改变或原稿跳切、省略时跟随当前起态，不补过场；闪回需重新定位时间层。')
    if operation=='prompt':
        current=data.get('currentShot',{})
        views=current.get('internalShots') or []
        last=views[-1] if views else current
        data['continuityPolicy']['currentPlanEnd']=dict(
            source='currentShot.internalShots[-1]' if views else 'currentShot',
            plan={k:last.get(k,'') for k in ('action','ending','scene','framing','timeLayer')},
            instruction='这是本段最后已定画面的原文锚点。正文须到达指定空间、构图和动作落点；人物出画前交代必要的身体、支撑、持物和接触末态。换机位不代表人物状态改变。refine时仍以人工稿及本次修改要求为先。')
        data['dialogueLedger']=prompt_speakers.ledger(data['currentShot'])
    if operation=='assets':
        import asset_sources
        source=dict(script=data.get('script',''),shots=data.get('assetSource',{}).get('shots',[]))
        data['assetCoverageHints']=dict(candidates=asset_sources.review([],source,data.get('assetKind'))['uncovered'],exhaustive=False,
            instruction='规则只识别部分显式名字和发声者，逐项核对是否出镜；不是完整清单。继续从每段画面检查无台词配角、动作主客体、年龄造型版本、地点和关键实物。声音不能代替实际出镜人物。仅提及不出镜者无需视觉资产。')
        data['assetCoverageHints']['visualBeats']=[dict(sourceId=s.get('id',''),action=s['action']) for s in source['shots'] if s.get('action')]
        data['assetCoverageHints']['review']='逐条visualBeats核对施事、受事、交谈对象、回应者和被抱者；每个实际出镜者都要有角色或群像覆盖。称谓、所属关系相似不等于同一人。地点与版本缺依据不补造；设计建议不能包装成原文事实。'
        template+='\n'+asset_sources.INSTRUCTION
    schema=schema_for(operation,data.get('target'),{'references':data.get('references',[])})
    # Route selection is finalized from the actual compiled media in configure().
    instruction='输出符合以下JSON结构，数组为空时使用[]，字符串用标准JSON转义，不加Markdown。\n'+json.dumps(schema,ensure_ascii=False) if schema else '只输出当前操作要求的正文。'
    messages=[dict(role='system',content=common+'\n'+template+'\n'+instruction),
              dict(role='user',content=json.dumps(data,ensure_ascii=False))]
    return messages,data


def configure(job):
    request=job['request']
    if request.get('assetFormatVersion') or request.get('template',{}).get('nativeOutput'):
        request['parameters'].pop('response_format',None)
        return
    if request.get('template',{}).get('effectivePresetId')!='longlong-h3-batch-v1':return
    schema=schema_for(job['operation'],request.get('target'),request.get('compiled'))
    request['productionPolicy']=dict(version=VERSION,durationPlanning='content-first',preserveConfirmedDuration=True)
    if not schema:return
    params=request['parameters'];provider=request['provider']
    model=params.get('model') or provider.get('textModel')
    known=(urlsplit(provider.get('baseUrl','')).hostname=='grsai.dakka.com.cn' and model=='gpt-5.6-terra')
    mode=params.get('responseMode','json_schema' if known else 'local')
    if mode not in {'json_schema','json_object','local'}:raise ValueError('responseMode需要json_schema、json_object或local。')
    schema_id=VERSION+'-'+job['operation']+('-six' if SB.h3_reference_route(request.get('compiled',{}),request.get('target')) else '')
    request['outputContract']=dict(format='json',operation=job['operation'],version=VERSION,semanticRevision=5 if job['operation']=='assets' else 4,presetId='longlong-h3-batch-v1',
        schemaId=schema_id,schemaHash=hashlib.sha256(json.dumps(schema,sort_keys=True).encode()).hexdigest(),schema=schema,responseMode=mode,
        capabilityEvidence='GrsAI/gpt-5.6-terra subset probe 2026-10-23' if known else 'explicit mode or local validation')
    if job['operation']=='prompt':request['outputContract']['validationRevision']=1
    params['_textContractVersion']=VERSION
    params.pop('response_format',None)
    if mode=='json_schema':params['response_format']=dict(type='json_schema',json_schema=dict(name=schema_id.replace('-','_'),strict=True,schema=deepcopy(schema)))
    elif mode=='json_object':params['response_format']=dict(type='json_object')


def active(job):return job.get('request',{}).get('outputContract',{}).get('version')==VERSION


def check_schema(value, rule, path='$'):
    allowed={'type','properties','required','additionalProperties','items','enum'}
    if set(rule)-allowed:raise ValueError('未实现的本地Schema关键字：'+str(set(rule)-allowed))
    kind=rule['type']; checks={'object':type(value) is dict,'array':type(value) is list,'string':type(value) is str,
        'number':type(value) in (int,float) and math.isfinite(value),'integer':type(value) is int,'boolean':type(value) is bool}
    if not checks.get(kind,False):raise ValueError(path+'类型需要'+kind)
    if 'enum' in rule and value not in rule['enum']:raise ValueError(path+'不在允许值中')
    if kind=='object':
        props=rule['properties'];missing=set(rule['required'])-set(value);extra=set(value)-set(props)
        if missing or extra:raise ValueError(path+'字段不符：缺少'+str(sorted(missing))+'，多出'+str(sorted(extra)))
        for key,item in value.items():check_schema(item,props[key],path+'.'+key)
    elif kind=='array':
        for i,item in enumerate(value):check_schema(item,rule['items'],path+f'[{i}]')


def parse(text):
    def unique(pairs):
        out={}
        for key,value in pairs:
            if key in out:raise ValueError('重复JSON键：'+key)
            out[key]=value
        return out
    def invalid(value):raise ValueError('JSON不接受'+value)
    try:return json.loads(text,object_pairs_hook=unique,parse_constant=invalid)
    except json.JSONDecodeError as error:raise ValueError(f'JSON格式错误：第{error.lineno}行第{error.colno}列') from None


def review_assets(records, job):
    """Versioned labels retain source identity without changing legacy extraction."""
    import asset_catalog as A
    source=job['snapshot'].get('assetSource',dict(script=job['snapshot'].get('script','')))
    selected=job['request']['parameters'].get('kind')
    if job['request'].get('outputContract',{}).get('semanticRevision',1)>=5:
        import asset_sources
        result=asset_sources.review(records,source,selected)
        for candidate in result['assets']:candidate['imagePrompt']=character_image_prompt(candidate)
        return result
    revised=job['request'].get('outputContract',{}).get('semanticRevision',1)>=2
    source_owned=job['request'].get('outputContract',{}).get('semanticRevision',1)>=3
    bases=[];accepted=[];rejected=[]
    for record in records:
        base=record['sourceName'].strip();name=record['name'].strip()
        roots=[base]
        if source_owned:
            # A leading quantity/classifier is not a new asset identity. Keep
            # descriptive qualifiers; do not fuzzy-match arbitrary substrings.
            bare=asset_identity.unquantified_name(base)
            if bare:roots.append(bare)
        variant=any(re.fullmatch(re.escape(root)+r'[（(][^()（）]+[)）]',name) for root in roots)
        if not base or (name not in roots and not variant):
            rejected.append(dict(name=name,reason='name应为原文sourceName或sourceName（版本）'));continue
        reviewed=A.review_extraction([{**record,'name':base,'aliases':record.get('aliases',[]) if source_owned else []}],source,selected,evidence_limit=None,split_metadata=revised,identity_aliases=source_owned)
        if not reviewed['assets']:
            rejected.extend(reviewed['rejected']);continue
        verified=reviewed['assets'][0]
        def supports(p,e):
            quote=e['quote'].strip()
            if not quote:return False
            if not revised:return quote in p['quote']
            original=p.get('sourceLine',p['quote']);start=original.find(quote)
            if start<0:return False
            narrative=original.find(p['quote'])
            # A verbatim citation may span time + location, but the actual entity
            # must occur inside both the citation and the narrative span.
            overlap=original[max(start,narrative):min(start+len(quote),narrative+len(p['quote']))]
            identities=[base,*verified['aliases']] if source_owned else [base]
            return any(identity in overlap for identity in identities)
        cited=[p for p in verified['evidence'] if any(supports(p,e) for e in record['evidence'])]
        if not cited and source_owned and (not variant or record['kind']=='voice'):
            # Entity provenance comes from the frozen screenplay, not the model's
            # optional citation. Rebuild a real quote instead of rejecting a real
            # entity for a shortened or misplaced model citation. Visual variants
            # still need a matching local citation to distinguish their states.
            cited=verified['evidence']
        if not cited:
            rejected.append(dict(name=name,reason='evidence须含真实剧情中的实体原文短引'));continue
        candidate=A.normalize_record(record,selected)
        if candidate is None:
            rejected.append(dict(name=name,reason='资产类型或主名不合法'));continue
        # Shared base aliases would collapse adult/child/modern variants on merge.
        candidate['aliases']=list(dict.fromkeys([base,*verified['aliases']])) if source_owned and candidate['kind']=='voice' else verified['aliases'] if name==base or source_owned and not variant else []
        candidate['evidence']=[{k:v for k,v in p.items() if k!='sourceLine'} for p in cited[:5]]
        if revised:candidate['imagePrompt']=character_image_prompt(candidate)
        accepted.append(candidate);bases.append({**record,'name':base,'aliases':verified['aliases'] if source_owned else []})
    coverage=A.review_extraction(bases,source,selected,split_metadata=revised,identity_aliases=source_owned)
    return dict(assets=accepted,rejected=rejected,uncovered=coverage['uncovered'])


def character_image_prompt(asset):
    """Compile structured visual fields into the actual image prompt, once."""
    prompt=asset.get('imagePrompt','').strip()
    if asset.get('kind')!='character':return prompt
    lines=[label+'：'+asset.get(key,'').strip() for key,label in [('appearance','外观'),('outfit','服装与配饰')] if asset.get(key,'').strip()]
    if not lines:return prompt
    suffix='角色设定约束（与上文冲突时以此为准）：\n'+'\n'.join(lines)
    return prompt if prompt.endswith(suffix) else prompt+'\n\n'+suffix


def validate(text, job, *, render=False):
    """Render source-owned dialogue markers once; revalidate compiled output at adoption."""
    request=job['request'];value=parse(text)
    check_schema(value,request['outputContract']['schema'])
    operation=job['operation']
    if operation=='prompt':
        import prompt_content as PC
        shot=PC.projected_shot(SB.prompt_source_shot(job),request.get('promptContent'));h3=(request.get('target') or {}).get('isH3')
        labels_owned=request['outputContract'].get('semanticRevision',1)>=4
        rows=prompt_speakers.ledger(shot)
        body=value['fields']['detailed_description' if SB.h3_reference_route(request.get('compiled',{}),request.get('target')) else 'integrated_multimodal_description'] if h3 else value['prompt']
        if render:
            ids=re.findall(r'<line:([^>]+)>',body)
            if ids!=[r['id'] for r in rows]:raise ValueError('台词标记缺失、重复或顺序错误，应为'+str([r['id'] for r in rows]))
            if re.search(r'\b(?:says?|said|asks?|asked|answers?|answered|whispers?|replies|reply|speaks?|shouts?|yells?)\s*[:：,，]?\s*<line:',body,re.I):
                raise ValueError('line标记自带说话人和发声动词；标记前不要另写says/asks/answers等发声归属，以免出现双重或错误说话人。动作句结束后单独放标记。')
            rest=json.dumps({k:v for k,v in value.items() if k not in {'fields','prompt'}},ensure_ascii=False)
            if h3:rest+=json.dumps({k:v for k,v in value['fields'].items() if k not in {'detailed_description','integrated_multimodal_description'}},ensure_ascii=False)
            if '<line:' in rest or '<d>' in json.dumps(value,ensure_ascii=False):raise ValueError('台词只允许在主描述中使用line标记，不自行输出d标签')
            for row in rows:
                body=prompt_speakers.render_dialogue(body,row,rows,h3) if labels_owned else body.replace('<line:'+row['id']+'>',prompt_speakers.spoken_fragment(row,h3))
            if h3:value['fields']['detailed_description' if 'detailed_description' in value['fields'] else 'integrated_multimodal_description']=body
            else:value['prompt']=body
        if '<line:' in json.dumps(value,ensure_ascii=False):raise ValueError('存在未编译的台词标记')
        cursor=0
        for row in rows:
            fragment=prompt_speakers.spoken_fragment(row,h3);pos=body.find(fragment,cursor)
            if pos<0:raise ValueError('台词说话人、原句或顺序与冻结输入不符：'+row['id'])
            if labels_owned and prompt_speakers.trailing_speaker_label(body[:pos],rows):
                raise ValueError('已编译台词前存在重复或错误署名：'+row['id'])
            cursor=pos+len(fragment)
        duration=shot.get('generationDuration') or shot.get('duration')
        if value['params']['duration']!=duration:raise ValueError('params.duration与冻结生成时长不符')
        for part in value['splitPlan']:
            if part['duration']<=0:raise ValueError('拆段建议时长须大于0')
        if h3:
            shots=list(re.finditer(r'\[Shot (\d+)\]',body))
            if not shots or [int(m[1]) for m in shots]!=list(range(1,len(shots)+1)):
                raise ValueError('H3主描述需要从[Shot 1]开始的连续镜头编号')
            for shot_marker in shots[1:]:
                if not re.match(r'\s*At \d{2}:\d{2}\.\d{3}',body[shot_marker.end():]):
                    raise ValueError('H3后续镜头使用[Shot N] At MM:SS.mmm切点')
            if not SB.prompt_validation_options(job)['strict_h3']:
                references=json.loads(request['messages'][-1]['content']).get('references',[]) if request.get('messages') and request['messages'][-1]['content'].startswith('{') else []
                allowed={ref.get(k) for ref in references for k in ('label','picture') if ref.get(k)}
                tags=set(re.findall(r'<(?:Picture|Subject|Audio|Video) \d+>',json.dumps(value['fields'],ensure_ascii=False)))
                if tags-allowed:raise ValueError('正文引用了本次未绑定素材：'+','.join(sorted(tags-allowed)))
        cuts=PC.h3_cut_points(body)
        if cuts!=sorted(set(cuts)) or any(t<=0 or t>=duration for t in cuts):raise ValueError('切镜时间须递增且在生成时长内')
        text=json.dumps(value,ensure_ascii=False)
        SB.validate_prompt_result(text,shot,request.get('target'),request.get('compiled',{}),request.get('promptMaxLength'),
            **{**SB.prompt_validation_options(job),'require_structured':True})
    elif operation=='split':
        if not value['shots']:raise ValueError('分镜结果不能是空数组')
        ids=[r['id'] for r in value['shots']]
        if any(not x.strip() for x in ids) or len(set(ids))!=len(ids):raise ValueError('生成段编号缺失或重复')
        for segment in value['shots']:
            views=segment['internalShots']
            if not views or any(v['duration']<=0 for v in views):
                raise ValueError('生成段需要非空、正数时长的段内画面')
            # new_shot derives the plan duration from the views and records a
            # warning. Keep the returned model text intact for provenance.
            for view in segment['internalShots']:
                for line in view['dialogue'].splitlines():
                    if re.search(r'[；;]\s*[^：:；;\n]{1,30}[：:]',line):
                        raise ValueError('每句台词须另起一行并写说话人，不能用分号把多人的话接在同一行')
                    if re.search(r'字幕\s*[：:]',line):
                        raise ValueError('画面字幕写入action，不放进dialogue发声字段')
        shots=SB.shots_from(value['shots'])
        SB.validate_generated_timeline(shots);SB.validate_generation_durations(shots,request.get('target'))
    elif operation=='assets':
        review=review_assets(value['assets'],job)
        if review['rejected'] and request['outputContract'].get('semanticRevision',1)<5:raise ValueError('资产内容未通过核对：'+json.dumps(review['rejected'],ensure_ascii=False)[:1800])
        for asset in value['assets']:
            if asset['kind']!='voice' and not asset['imagePrompt'].strip():raise ValueError('人物/场景/道具须有imagePrompt')
            if request['outputContract'].get('semanticRevision',1)>=2:
                compiled=character_image_prompt(asset)
                if render:asset['imagePrompt']=compiled
                elif compiled!=asset['imagePrompt']:raise ValueError('人物生图词缺少同一资产的外观/服装约束，请重新生成或补齐。')
    return json.dumps(value,ensure_ascii=False)
