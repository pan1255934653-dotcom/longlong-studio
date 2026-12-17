"""Compose role-separated model instructions from workspace source, templates and frozen shot inputs."""
import workspace_media
import workspace_runtime
import script_dialogue
import asset_extraction
import workspace_state
from copy import deepcopy
import json
import math
import re
import storyboard as SB
import prompt_templates as T
import asset_scope as AS
import text_contracts as TC


def expand_template(template,data):
    """Literal variable substitution only; template contents never execute code."""
    if not isinstance(template,str):raise ValueError('提示词模板需要文字。')
    aliases={'原文':'script','风格':'style','画幅':'ratio','故事记忆':'storyMemory','资产':'assets','当前镜':'currentShot','前两镜':'previousShots'}
    def replace(match):
        name=aliases.get(match[1],match[1]);value=data
        for part in name.split('.'):
            if not isinstance(value,dict) or part not in value:raise ValueError('模板变量不存在：'+match[1])
            value=value[part]
        return value if isinstance(value,str) else '' if value is None else json.dumps(value,ensure_ascii=False)
    return re.sub(r'\{\{\s*([\w.:]+)\s*\}\}',replace,template)


def split_group_seconds(target):
    maximum = (target or {}).get('splitMaxSeconds')
    return min(maximum, 30) if maximum is not None else None


def qingyu_split_template(template, seconds):
    """Adapt only the shipped split module's group-duration rules."""
    if seconds is None or seconds <= 15:
        return template
    template = template.replace('不能是14秒、15.5秒或16秒。', '组标题和画面时长合计必须一致。')
    template = template.replace('例如：\n3 + 2.5 + 4 + 2 + 3.5 = 15秒\n\n', '')
    minimum = math.ceil(seconds / 5)
    template = re.sub(r'4—5(?=个镜头|镜)', f'{minimum}—{minimum + 2}', template)
    return template.replace('15秒', f'{seconds:g}秒')


def template_variables(data, operation):
    previous=data.get('previousShots',[])
    variables={**data, '小说原文':data['script'], '推文文案':data['script'],
        '故事情节':data['storyMemory'], '风格信息':data['style'],
        '角色信息':[a for a in data['assets'] if a.get('kind')=='character'],
        '场景信息':[a for a in data['assets'] if a.get('kind')=='scene'],
        '物品信息':[a for a in data['assets'] if a.get('kind')=='prop'],
        '上一镜结束状态':previous[-1].get('ending','') if previous else '',
        '前面文案':'\n'.join((x.get('action') or '')+'\n'+(x.get('dialogue') or '') for x in previous),
        '前面分镜:2':previous, '输入文案':data.get('currentShot',data['script'])}
    if operation=='memory':variables['推文文案']='\n\n'.join(e['script'] for e in data.get('episodes',[])) or data['script']
    return variables


def builtin_writing_messages(template, output, data, operation):
    """Keep template instructions in system and authored source material in user."""
    variables=template_variables(data,operation)
    paths={'角色信息':'assets（kind=character）','场景信息':'assets（kind=scene）','物品信息':'assets（kind=prop）',
           '输入文案':'currentShot','风格信息':'style','故事情节':'storyMemory','小说原文':'script',
           '前面分镜:2':'previousShots','前面文案':'previousShots 的 action 与 dialogue',
           '上一镜结束状态':'previousShots 最后一项的 ending；没有前镜时为空'}
    def point(match):
        key=match[1]
        if key in paths:return '（读取本次 user 输入的 '+paths[key]+'）'
        # Preserve any other shipped template variable without mixing its value
        # into the instruction role. User-authored templates use their own adapter.
        data.setdefault('templateInputs',{})[key]=variables[key]
        return '（读取本次 user 输入的 templateInputs.'+key+'）'
    instructions=re.sub(r'\{\{\s*([\w.:]+)\s*\}\}',point,template)
    return [dict(role='system',content=instructions+'\n\n'+output),
            dict(role='user',content=json.dumps(data,ensure_ascii=False))]


ASSET_DETAILS=('appearance','outfit','voice','layout','scale','shots','needsReference')


ASSET_FIELDS=('id','name','aliases','kind','description',*ASSET_DETAILS,'imagePrompt')


def asset_fields(asset,fields=ASSET_FIELDS):
    # False is a meaningful needsReference value, not an empty field.
    return {k:deepcopy(asset[k]) for k in fields if k in asset and asset[k] is not None and asset[k] not in ('',[],{})}


def prompt_mode(shot, requested='auto'):
    if not isinstance(requested,str) or requested not in {'auto','generate','refine','regenerate'}:
        raise ValueError('提示词操作需要generate、refine或regenerate。')
    authored=bool((shot or {}).get('prompt','').strip()) and (shot or {}).get('promptOrigin')!='draft'
    if requested=='auto':return 'refine' if authored else 'generate'
    if requested=='refine' and not authored:raise ValueError('还没有现成提示词，请先生成提示词。')
    if requested=='generate' and authored:raise ValueError('本镜已有提示词，请使用AI优化；需要从头编写时选择重新生成。')
    return requested


def prompt_for(operation,p,ep,shot,state,asset=None,compiled=None,target=None,template_metadata=None,writing_mode=None,writer_provider=None,asset_kind=None):
    common,template,metadata=T.resolve(workspace_runtime.store.ROOT,operation,state,p,asset_kind=(asset or {}).get('kind') if operation=='asset_prompt' else asset_kind,target=target)
    if template_metadata is not None:template_metadata.update(metadata)
    assets=[]
    if operation!='assets':
        ids=AS.members(p,ep) if operation!='memory' else {a['id'] for a in p['assets']}
        assets=[asset_fields(a) for a in p['assets'] if a['id'] in ids and not a.get('voiceOwnerId')]
    data=dict(style=p.get('style'),ratio=p.get('ratio'),script=ep.get('script',''),storyMemory=p.get('storyMemory',''),assets=assets)
    if operation in {'assets','split'}:
        data['assetRelationPolicy']='按当前剧情理解人物、服装/配饰、道具及场景的使用关系。分镜画面明确关键穿戴、持有、交接、放下和操作的起态到末态；同一连续事件承接已有状态，闪回/跳时定位对应时间层。后续明确的摘下、归还等动作可支持同一事件此前的状态，不反推至无关时段。区分归属与当前可见，使用已有身份/造型；不从职业或题材凭空补器材，不强制将角色衣着拆成独立资产。'
    if operation in {'assets','split','prompt','memory'}:
        import voice_identity as VI
        data['voiceDirection']=dict(narratorVoiceId=p.get('narratorVoiceId'),innerVoiceEffect=VI.effect(p),
            instruction='同一人物全篇共用一个基础音色，声音资产名称使用人物本名，不另建“某某声音/某某OS”。叙述旁白全篇共用一个旁白音色；角色内心台词归本人，标为“人物（内心）”，沿用本人音色'+('加统一轻微回声' if VI.effect(p) else '保持干声')+'，人物不按内心台词张嘴。普通画外对白标为“人物（画外）”，使用正常声音；不要把不同角色当作彼此的别名。')
        if compiled and compiled.get('speech'):data['speech']=deepcopy(compiled['speech'])
        if operation=='prompt' and compiled and compiled.get('voices'):
            data['voiceDirection']['samples']=[dict(assetId=v['assetId'],name=v['name'],label=f'<Audio {v["slot"]}>',purpose='voice_identity') for v in compiled['voices']]
            data['voiceDirection']['sampleInstruction']='samples是人物基础音色样本，只参考声线；本镜实际发声按promptContent.dialogueSources和scope.dialogueTurns重新演绎。样本不等于含本段原句的对白音轨，不复制样本中的其他话，也不把样本对白标为fully_copy。'
    if operation=='assets':
        data['assetSource']=dict(shots=asset_extraction.snapshot(ep)['shots'])
        import asset_sources
        source=dict(script=data['script'],shots=data['assetSource']['shots'])
        data['assetCoverageHints']=dict(candidates=asset_sources.review([],source,asset_kind)['uncovered'],
            exhaustive=False,visualBeats=[dict(sourceId=s.get('id',''),action=s['action']) for s in source['shots'] if s.get('action')])
    if operation=='memory':
        # Story continuity depends on asset definitions, not a sibling image
        # prompt writer's output. Keep this scope aligned with its new baseline.
        for a in data['assets']:a.pop('imagePrompt',None)
        data['episodes']=[dict(id=e['id'],name=e['name'],script=workspace_state.working_episode(p,e['id']).get('script','')) for e in p.get('episodes',[])]
    if asset is not None:
        data['currentAsset']=asset_fields(asset)
        if asset.get('mediaId'):
            try:selected=workspace_media.media_record(asset['mediaId'])
            except ValueError:selected=None
            if selected and selected['mime'].startswith('image/'):
                data['currentAsset']['hasSelectedImage']=True
    if shot:
        data['currentShot']={k:shot.get(k) for k in ('id',*SB.SHOT_FIELDS)}
        import storyboard_prose as SP
        # Authored performance and the full screenplay accompany downstream writing.
        # Render from current fields after workbench edits, never an obsolete document.
        data['currentShot']['storyboardText']=SP.format_shot(shot)
        data['currentShot'].pop('storyboardContent',None)
        if shot.get('sourceId'):data['currentShot']['sourceId']=shot['sourceId']
        if shot.get('internalShots'):
            import segments
            data['currentShot']['internalTimeline']=segments.timeline(shot)
            data['firstInternalShot']=deepcopy(shot['internalShots'][0])
        pos=next(i for i,s in enumerate(ep['shots']) if s['id']==shot['id'])
        data['previousShots']=[{k:x.get(k) for k in ('id','action','dialogue','ending','prompt')} for x in ep['shots'][max(0,pos-2):pos]]
    if operation in {'prompt','blocking'}:
        import asset_relations as AR
        data['assetRelations']=AR.context(shot)
        data['target']=deepcopy(target)
        data['references']=SB.labeled_reference_manifest(compiled,target or {},p['assets'],episode_id=workspace_state.episode_id(p,ep))
        # Media access follows the text adapter, not the target video provider.
        local_media=(writer_provider or {}).get('type')=='plugin'
        media_instruction=('文字插件上下文通过reference_images、reference_video、first_frame、last_frame提供本次绑定的本地媒体文件路径；可读取文件核实服装、站位或末态，观察结论须来自实际读取的素材，不能只凭文件存在就声称已检查。' if local_media else
            'references仅列出素材绑定，当前文字请求未包含图片、视频像素，不得声称已看图核实服装、站位或实际末态。')
        data['evidenceScope']=dict(previousShots='storyboard_plan',references='local_media_files' if local_media else 'metadata_only',
            instruction='previousShots是分镜计划与提示词，不是已观看成片或实际尾帧。'+media_instruction+'连续性按明确文字事实和已核实素材检查；服装、道具持有者、动作对象有冲突时在issues逐项指出来源，未定稿处不得编造换装或用计划冒充实际结果。')
        if operation=='prompt' and template_metadata is not None:
            template_metadata['promptReferences']=deepcopy(data['references'])
        context=workspace_state.storyboard_context(p,ep)
        if context:data['storyboardContext']=deepcopy(context)
    if operation=='split' and target:data['target']=deepcopy(target)
    if operation=='prompt':
        import prompt_content as PC
        content=PC.prepare(shot)
        data['promptContent']=content
        data['currentShot']['dialogue']=content['dialogue']
        if template_metadata is not None:template_metadata['promptContent']=deepcopy(content)
        mode=writing_mode or prompt_mode(shot)
        data['writingTask']=dict(mode=mode)
        if mode=='refine':
            # The editor's exact text is the primary input, not a regenerated shot description.
            data['currentPrompt']=shot.get('prompt','')
            import prompt_documents as PD
            data['currentPromptReferences']=PD.writer_context(PD.current_document(shot,{**p,'activeEpisodeId':workspace_state.episode_id(p,ep)}))
            data['writingTask']['instruction']='以currentPrompt为待修订原稿。保留用户已有的具体动作、镜头、节奏、风格、声音和素材引用设计；只为本次要求和明确问题做必要调整，不重新从剧本编写。当前稿与镜头资料有实质冲突时在issues说明，不静默用旧字段覆盖用户修改。'
        else:
            data['writingTask']['instruction']='根据已定镜头和实际素材编写首版视频提示词。' if mode=='generate' else '本次明确要求重新生成：按已定镜头和实际素材重新编写，不以旧稿为底稿。'
        data['scope']=dict(authoritativeFields=['currentShot.dialogue','currentShot.action','currentShot.opening','currentShot.ending','currentShot.duration','currentShot.internalShots'],
            contextOnlyFields=['script','currentShot.source','previousShots'],
            dialogueTurns=script_dialogue.dialogue_lines(content['dialogue']),
            generationDuration=shot.get('generationDuration') or shot.get('duration'))
        captions=script_dialogue.on_screen_text(shot.get('dialogue',''))
        if captions:
            data['scope']['onScreenText']=captions
            data['scope']['captionInstruction']='onScreenText是画面字幕，只在画面中显示，不属于人物对白或旁白；保留字幕原文，但不得放入<d>发声标记。旧稿若把字幕连在对白末尾，本次应移到发声标记之外。'
        data['scope']['contentInstruction']=PC.INSTRUCTION
        data['scope']['promptMaxLength']=int(p.get('promptMaxLength',7000))
        if mode=='refine':
            data['scope']['authoritativeFields']=['currentPrompt','promptContent','currentShot.duration']
            data['scope']['consistencyCheckFields']=['currentShot.action','currentShot.opening','currentShot.ending']
    if operation=='prompt':
        data.pop('firstInternalShot',None)
        data.get('currentShot',{}).pop('internalTimeline',None)
    if operation == 'assets' or metadata.get('nativeOutput'):
        if operation == 'assets' and asset_kind:data['assetKind']=asset_kind
        if operation == 'assets' and not asset_kind and not metadata.get('nativeOutput'):
            # Shipped category modules each describe an untyped array. Give the
            # combined builtin call a container without constraining user bodies.
            template += '\n\n本次合并提取多个分类：将各分类模板的数组分别放入同一个JSON对象的characters、scenes、props、voices字段，条目字段沿用对应分类模板。'
        variables=template_variables(data,operation)
        data['taskPurpose']=T.PURPOSES.get(operation,operation)
        messages=[dict(role='system',content=expand_template(common+'\n\n'+template if common else template,variables)),
                  dict(role='user',content=json.dumps(data,ensure_ascii=False))]
        if template_metadata is not None:
            template_metadata.update(messages=messages,adapterVersion=T.ADAPTER_VERSION,outputFormat='auto',nativeOutput=True)
        return '\n\n'.join(m['content'] for m in messages)
    if metadata.get('effectivePresetId') == T.BATCH_PRESET:
        if operation == 'split' and (seconds := split_group_seconds(target)) is not None:
            template = template.replace('不预设总秒数或每段固定秒数。',
                                        f'不预设总秒数。每段按{seconds:g}秒分组，段内按剧情安排画面。')
        if operation=='assets' and asset_kind:data['assetKind']=asset_kind
        if shot:
            data['assetSelections']=deepcopy(shot.get('assetOverrides') or {})
            # Carry authored narrative layers without treating a flashback as the current state.
            for previous, original in zip(data['previousShots'],ep['shots'][max(0,pos-2):pos]):
                previous['timeLayer']=original.get('timeLayer','')
        messages,_ = TC.compose(common,template,operation,data)
        if template_metadata is not None:template_metadata['messages']=messages
        return '\n\n'.join(m['content'] for m in messages)
    ref2va=SB.h3_reference_route(compiled or {},target)
    # Show exactly one envelope per route; mixing both examples made models drop the wrapper.
    prompt_shape=('本次为H3参考路线。根对象只能有fields、params、issues、splitPlan四个键，不得有prompt键，也不得把六个字段放在根对象：{"fields":{"subject_definitions":"","summary":"","retention_analysis":"","detailed_description":"","overall_soundscape":"","non_diegetic_music":""},"params":"B部分操作素材与参数，可用文字或对象","issues":["C部分每条问题或能力差异"],"splitPlan":null}。fields六键照抄原拼写、各填该字段正文，不写字段名前缀，不加其他键，后台按此顺序拼回六行。' if ref2va else '返回JSON对象，根对象只能有prompt、params、issues、splitPlan四个键：{"prompt":"A部分提交正文","params":"B部分操作素材与参数，可用文字或对象","issues":["C部分每条问题或能力差异"],"splitPlan":null}。')
    if (target or {}).get('isH3') and not ref2va:
        prompt_shape='本次为H3纯文字或仅关键帧路线。根对象只能有fields、params、issues、splitPlan四个键，不得有prompt键：{"fields":{"integrated_multimodal_description":"","overall_soundscape":"","non_diegetic_music":""},"params":"B部分操作素材与参数，可用文字或对象","issues":[],"splitPlan":null}。fields三键各填正文，不写字段名前缀，后台按此顺序拼回三行。'
    prompt_shape+='这是当前软件的唯一输出外壳：模板中的A对应fields或prompt，B对应params，C对应issues和splitPlan，不再输出A/B/C标题、Markdown或额外说明。'
    prompt_shape+='声音与参数只按target和references实际提供的写：没有音频参考就不写已绑定声线；target未提供关闭原声的参数时，不在params或issues声称原声已关闭、改由独立配音，正文、params、issues对同一声音路线的说法必须一致。人物左右、座次与朝向只用输入文字明确写出的方位；文字只写既定座次而未给出具体左右时，沿用参考标签与“按既定座次”的说法，并在issues写明具体左右待对照参考图核实，不自行指定。'
    prompt_scope='currentShot的dialogue、action、opening、ending与duration确定本次边界；'
    if operation=='prompt' and mode=='refine':prompt_scope='currentPrompt确定本次修订内容，镜头动作和起末态用于一致性检查；既定台词与生成时长仍须校验，有冲突应报告，不擅自改写用户原稿；'
    output={
        'memory':'整理当前所有分集的故事记忆与连续性底稿，包含事件顺序、人物关系、固定场景与道具状态、未解决悬念。区分原文事实和待设计内容，只输出可供后续拆镜、写词引用的底稿，不改写原台词。',
        'blocking':'按图片模块为currentShot输出单张首帧提示词正文。有firstInternalShot时它决定首帧的机位与开场；后续段内画面只供理解，不拼进首帧。不加JSON、操作说明或审片结论，不生成图片。',
        'split':'返回标准JSON对象：{"shots":[{"id":"S01","title":"生成段名称","duration":6,"scene":"场景","timeLayer":"现实或闪回","internalShots":[{"title":"段内画面","source":"对应原文","duration":3,"action":"可见动作","dialogue":"说话人：原句，一位说话人一行","opening":"开场状态","ending":"结束状态","framing":"景别与机位","sound":"声音安排","scene":"场景","timeLayer":"时间层","transition":"进入此画面的切换"},{"title":"下一画面","source":"对应原文","duration":3,"action":"","dialogue":"","opening":"","ending":"","framing":"","sound":""}]}],"notes":[]}。shots中一项是一条生成段，不是一条摄影镜头；internalShots为非空的顺序画面数组，画面数和段数随当前剧情决定，示例数量不构成要求。段duration须等于内部duration之和；段source/action/dialogue/opening/ending/framing/sound由软件汇总，无需重复输出。每句台词只分配一次。可选keyActions为关键动作数组、cutReason为切段理由、function为叙事功能。需要模型时长取整或离散档位时另填generationDuration，符合target.durationSchema且不短于计划时长。未指定生成范围时保留计划时长，未知能力记入notes。覆盖式insert继续使用shotType、insertFor、insertAt表示相对主段的覆盖范围，顺序画面放在main段的internalShots中。返回完整JSON，不附Markdown或思考过程。',
        'novel':'按原文分集。每集用第N集标题，镜头之间单独一行@。保留剧情、台词及说话人，逐集完成，允许分多次接续。',
        'assets':'返回JSON对象：{"assets":[{"name":"","kind":"character、scene、prop或voice","aliases":[],"description":"一句用途概括","appearance":"脸、发型、体型、年龄段等跨镜稳定特征","outfit":"当前造型版本的服装与配饰","voice":"归属人物与音色特点，无台词留空","layout":"固定布局、门窗、家具朝向、通路和光源","scale":"材质、真实尺寸和与手掌比例","shots":["出现的镜号或段落"],"needsReference":true,"imagePrompt":"该资产的单张参考图生图词"}]}。只填与该类型相关的字段，其余留空；群众、路人合并成一个代表人物或写入场景说明，不逐个建资产。换装、同地不同昼夜或天气另立版本；缺乏原文依据的细节标为待设计，不要声称参考图已存在。',
        'asset_prompt':'只为currentAsset写一张图的生图提示词，带上项目风格与画幅。背景、视图和环境人物范围按所选资产生图模板执行。hasSelectedImage为真时沿用已有身份与造型。只输出可直接复制给图片工具的提示词正文，不生成图片。',
        'prompt':prompt_shape+prompt_scope+'script、source和previousShots只提供上下文，不补入未列在dialogue的后续台词，不延长当前时长。正文完整覆盖本镜起态到末态，人物手别、道具持有者、固定空间方向保持一致且末态唯一。过密时仍交付完整当前镜正文，把可选拆段仅放issues与splitPlan=[{"duration":秒数,"actions":["该段关键动作"]}]，不能用建议的第一段替代当前整镜。H3参考路线中参考标签只照抄references各项label，不新造图号或其他写法；detailed_description中每句台词按dialogueTurns顺序只写一次<d>[语言] 原句</d>，注明对应说话人，其他字段不重复台词。B中实际duration沿用scope.generationDuration，任何延长建议仅放issues。输入冲突写在issues。输出标准JSON，JSON字符串换行须转义，不在prompt正文夹操作说明。'
    }.get(operation,'完成当前任务。')
    if operation=='assets':
        import asset_sources
        output+='\n'+asset_sources.INSTRUCTION
        output+='\n每个人物、场景、道具还必须返回非空imagePrompt：同一次提取直接写好该资产可编辑的单张参考图生图提示词，结合输入style、ratio与已提取的稳定特征；背景、视图和环境人物范围按所选资产生图模板执行。缺失细节不得冒充剧本事实。voice类型不写imagePrompt。不生成图片。'
        output+='\n提取依据只用script剧本正文和assetSource.shots中用户已采用的当前分镜，逐段覆盖人物、实际地点、参与动作或特写的关键道具与明确的角色声音。参考片分析、节奏、结构、色调、质量关键、核心钩子、通用后缀、镜头参数均为创作说明，绝不当作人物或其他实体。用明确姓名作为人物主名，女主/男主/反派等身份称谓放入同一人的aliases，不能与实名重复建档；无法确认同一人则保留原称谓，不编造姓名。只按原文填稳定特征，缺失细节留空或待设计。每项附evidence:[{quote:原文短引,source:script或shot,shotId:可选}]，不得编造引文。地点和关键道具必须逐镜核对，不能只扫对白姓名。只提取实际出场或明确要制作的地点、人物与可见实物；仅被提及的地点、抽象概念、节奏、光效和运镜不另建实体。现代/古代、幼年/成年等身份或造型差异需要在名称与描述中区分，不因都叫女主而合并。输出严格kind，不明类别不强塞人物。'
    if operation=='prompt':
        output+='\n本次写词方式：'+data['writingTask']['instruction']+'\n'+PC.INSTRUCTION
        if (target or {}).get('isH3'):
            fields=SB.H3_FIELDS if ref2va else SB.H3_INTEGRATED_FIELDS
            section='detailed_description' if ref2va else 'integrated_multimodal_description'
            output+='\n本次H3正文按实际素材确定为'+('参考路线' if ref2va else '纯文字或仅关键帧路线')+'，字段按顺序各写一次且非空：'+', '.join(fields)+'。'
            output+=section+'中每句台词按dialogueTurns顺序只写一次<d>[语言] 原句</d>，明确说话人；无对白不写<d>标签，其他字段不重复台词。'
        if mode=='refine':output+=' 当前稿中的人工设计是本次修订依据。未提出改动的内容保持原意；资产标签沿用实际references，不丢失引用。返回完整修订稿，不只返回修改说明。'
    if metadata.get('effectivePresetId') == T.QINGYU_PRESET:
        # Preserve the shipped source. Only long-duration split requests
        # adapt its timing rules before rendering the software output envelope.
        variables=template_variables(data,operation)
        if operation=='split':
            if template_metadata is not None:template_metadata['outputFormat']='screenplay'
            output='本次输出完整分镜正文，沿用所选模板的正式分镜格式：分组标题、场景、人物、物品、站位、风格，以及每个画面的机位、秒数、动作、配音指令、语气和情绪。用【第X集-XX｜实际秒数秒】标明每组，用【机位，约X秒：动作。】标明画面，组间独立一行@。后台自行解析结构，不输出JSON或字段清单。保留完整的对白与表演说明。每组秒数等于画面秒数之和；若输入提供target.durationSchema，优先按该目标的可用时长分组，替代模板固定15秒的要求。顺序发生的特写写在组内。'
            if (seconds := split_group_seconds(target)) is not None and seconds > 15:
                if metadata['module']['blockIndex'] == 0:
                    template = qingyu_split_template(template, seconds)
                output='本次输出完整分镜正文，沿用所选模板的正式分镜格式：分组标题、场景、人物、物品、站位、风格，以及每个画面的机位、秒数、动作、配音指令、语气和情绪。用【第X集-XX｜N秒】标明每组，N填写实际秒数。用【机位，约X秒：动作。】标明画面，组间独立一行@。后台自行解析结构，不输出JSON或字段清单。保留完整的对白与表演说明。每组秒数等于画面秒数之和，并符合所选视频模型的可用时长。顺序发生的特写写在组内。'
        else:
            output='软件格式适配：以上为所选模板正文；最终结果使用下述龙龙AI字段外壳，替代原模板的分隔符、署名和JSON样例外壳。创作内容按所选模板执行。\n'+output
        if operation=='assets':
            output+='\n将所选角色/场景/物品提取结果汇总为同一个assets数组，分别填写kind=character/scene/prop/voice；aliases由原模板的逗号分隔字符串转成字符串数组。'
        if operation=='asset_prompt':
            output+='\n本次使用所选资产生图模板，只为currentAsset生成单张参考图提示词；currentAsset中已保存的身份、外观、造型或布局是当前设计依据。'
        if operation in {'prompt','blocking'}:
            messages=builtin_writing_messages(template,output,data,operation)
            if template_metadata is not None:template_metadata.update(messages=messages,messageFormat='separate-input-v1')
            return messages[0]['content']+'\n输入：\n'+messages[1]['content']
        return expand_template(template,variables)+'\n\n'+output+'\n输入：\n'+json.dumps(data,ensure_ascii=False)
    return expand_template(common,data)+'\n\n'+expand_template(template,data)+'\n\n'+output+'\n输入：\n'+json.dumps(data,ensure_ascii=False)
