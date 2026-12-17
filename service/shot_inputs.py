"""Compile a shot into the target provider prompt and ordered media manifest."""
import reference_evidence
import workspace_media
import asset_identity
import workspace_state
import re
import asset_scope as AS


def h3_target(workflow=None, target=None):
    """Reference syntax follows the target model, including workflow-free APIs."""
    target=target or {}
    model=target.get('model') or target.get('videoModel')
    if not model and (target.get('providerType') or target.get('type')) in {'minimax','compshare-h3'}:
        model='MiniMax-H3'
    return bool(target.get('isH3') or isinstance(model,str) and 'h3' in model.lower() or
                workflow and (workflow.get('tagStyle')=='h3' or any('h3' in n.get('class_type','').lower() for n in workflow.get('prompt',{}).values())))


def compile_item(p, ep, shot, workflow=None, include_voices=True, strict_inputs=True, *, target=None, validate_prompt=True):
    import prompt_documents as PD
    shot=AS.shot_view(p,workspace_state.episode_id(p,ep),shot)
    document=PD.current_document(shot,{**p,'activeEpisodeId':workspace_state.episode_id(p,ep)})
    if document:PD.validate(document)
    refs=[];seen=set();warnings=[]
    bindings=PD.references(document) if document else shot.get('referenceBindings',[])
    assets=[AS.effective(a,workspace_state.episode_id(p,ep)) for a in p.get('assets',[])]
    overrides=dict(shot.get('assetOverrides') or {})
    for b in bindings:
        asset=next((a for a in assets if a['id']==b.get('assetId')),None)
        if asset:
            for name in [asset['name'],*asset.get('aliases',[])]:overrides.setdefault(name,asset['id'])
    def add_reference(binding):
        m=workspace_media.media_record(binding['mediaId'])
        existing=next((r for r in refs if r['mediaId']==m['id']),None)
        if existing:return existing
        kind=m['mime'].split('/')[0]
        r=dict(assetId=binding.get('assetId'),mediaId=m['id'],name=binding.get('name',m['name']),type=kind,slot=sum(r['type']==kind for r in refs)+1,file=m['file'],role=binding.get('role'))
        refs.append(r);seen.add(m['id']);return r
    for binding in bindings:
        if not binding.get('mediaId'):
            warnings.append(f'{binding.get("name") or "已绑定资产"}还没有实际参考文件，保留文字描述。')
        else:add_reference(binding)
    prompt=shot.get('prompt') or '\n'.join([p.get('style',''),shot.get('framing',''),f'开场：{shot.get("opening","")}',f'动作：{shot.get("action","")}',f'结束：{shot.get("ending","")}',f'对白：{shot.get("dialogue","")}'])
    import segments
    if shot.get('internalShots') and not shot.get('prompt'):
        prompt=segments.description(shot, p.get('style',''))
    h3=h3_target(workflow,target)
    labels={'image':'Picture','audio':'Audio','video':'Video'} if h3 else {'image':'参考图','audio':'参考音频','video':'参考视频'}
    def replace(match, visual=True):
        name=match.group(1);a=asset_identity.resolve_asset(name,assets,overrides,preferred_kinds={'character','scene','prop'})
        if not a:return match.group(0)
        if not visual:return a['name']
        frozen=next((b for b in bindings if b.get('assetId')==a['id']),None)
        if not frozen and shot.get('referenceBindingDecisions',{}).get(a['id'])=='exclude':
            warnings.append(f'{a["name"]}已手动取消本镜参考，保留文字描述。');return a['name']
        binding=frozen or dict(assetId=a['id'],name=a['name'],mediaId=a.get('mediaId'))
        if not binding.get('mediaId'):
            warnings.append(f'{name}还没有实际参考文件，保留文字描述。');return a['name']
        r=add_reference(binding)
        return f'<{labels[r["type"]]} {r["slot"]}>' if h3 else f'{labels[r["type"]]}{r["slot"]}'
    if document:
        def mention(node):
            binding=node['attrs']['ref']
            if not binding.get('mediaId'):
                return PD.readable_label(node)
            r=add_reference(binding)
            return f'<{labels[r["type"]]} {r["slot"]}>' if h3 else f'{labels[r["type"]]}{r["slot"]}'
        prompt=PD.text(document,mention,preserve_speech=True)
    else:
        # Resolve legacy mention markup to names in speech, to media tags elsewhere.
        parts=re.split(r'(<d>.*?</d>)',prompt,flags=re.S)
        for i,part in enumerate(parts):
            body=part[3:-4] if i%2 else part
            body=re.sub(r'@([^\s@，。；：、,;:\n]+)',lambda m:replace(m,visual=not i%2),body)
            parts[i]='<d>'+body+'</d>' if i%2 else body
        prompt=''.join(parts)
    import voice_identity as VI
    import asset_voices as AV
    import prompt_content as PC
    speech=VI.turns({**p,'activeEpisodeId':workspace_state.episode_id(p,ep)},PC.video_dialogue(shot) if include_voices else '',overrides)
    voices=[];speaker_order=[];unresolved=[]
    for turn in speech:
        name=turn['speaker']
        a=next((a for a in p['assets'] if a['id']==turn['speakerId']),None)
        sid=turn['speakerId'] or 'unresolved:'+name
        if sid not in speaker_order:speaker_order.append(sid)
        if not a:unresolved.append(name);continue
        audio_id=AV.media_id(p,a)
        turn['voiceMediaId']=audio_id
        if turn['speechMode']=='inner':turn['voiceEffect']=VI.effect(p)
        if audio_id and not any(v['assetId']==a['id'] for v in voices):
            m=workspace_media.media_record(audio_id)
            if not m['mime'].startswith('audio/'):raise ValueError(f'{a["name"]}的声音参考不是音频文件。')
            voices.append(dict(assetId=a['id'],name=a['name'],mediaId=m['id'],speaker=speaker_order.index(sid)+1))
    if strict_inputs and h3 and len({v['mediaId'] for v in voices})>3:raise ValueError('当前H3路线最多3段独立声音参考，请分片或调整声音路线。')
    if voices and unresolved:warnings.append('使用声音参考时仍有未识别的对白归属：'+'、'.join(unresolved))
    if voices:
        audio_slots={r['mediaId']:r['slot'] for r in refs if r['type']=='audio'}
        for v in voices:
            if v['mediaId'] not in audio_slots:audio_slots[v['mediaId']]=len(audio_slots)+1
            v['slot']=audio_slots[v['mediaId']]
        prompt+='\n声音归属：'+'；'.join(f'Speaker {v["speaker"]} {v["name"]}仅参考音频{v["slot"]}的音色，按本镜对白演绎，不复制样本台词' for v in voices)
    delivery=[]
    for turn in speech:
        mode=turn['speechMode']; name=turn['speaker']
        if mode=='inner':
            delivery.append(name+'的内心声沿用本人正常对白音色，'+('叠加全篇统一的轻微回声' if VI.effect(p) else '保持干声')+'，人物嘴部不按内心台词说话')
        elif mode=='offscreen':delivery.append(name+'为画外对白，沿用本人正常音色，不添加内心回声')
        elif mode=='narration':delivery.append('叙述旁白使用全篇统一音色，人物不按旁白台词说话')
    if delivery:prompt+='\n发声方式：'+'；'.join(dict.fromkeys(delivery))
    for tag,number in re.findall(r'<(Picture|Audio|Video)\s+(\d+)>',prompt):
        kind={'Picture':'image','Audio':'audio','Video':'video'}[tag]
        count=len({r['mediaId'] for r in refs if r['type']==kind}|({v['mediaId'] for v in voices} if kind=='audio' else set()))
        if strict_inputs and not 1<=int(number)<=count:raise ValueError(f'{tag} {number}超出实际上传参考范围。')
    if strict_inputs and h3 and validate_prompt:
        import storyboard as SB
        compiled_refs=dict(references=refs,voices=voices)
        SB.validate_compiled_h3(prompt,shot,compiled_refs,SB.labeled_reference_manifest(compiled_refs,{**(target or {}),'isH3':h3},assets,episode_id=workspace_state.episode_id(p,ep)))
    import reference_resolution as RR
    import reference_bindings as RB
    required,_=RR.match_shot(shot,RB.asset_index(assets,workspace_state.episode_id(p,ep)))
    bound_ids={b.get('assetId') for b in bindings}
    for item in required:
        if item['assetId'] not in bound_ids and shot.get('referenceBindingDecisions',{}).get(item['assetId'])!='exclude':warnings.append(item['name']+'尚未关联参考，请补全本镜引用。')
    warnings.extend(reference_evidence.alignment(shot).get('unresolved',[]))
    if not refs:warnings.append('当前没有实际参考文件，按文字路线编译。')
    if workflow and strict_inputs:
        for kind in ('image','audio','video'):
            needed=len({r['mediaId'] for r in refs if r['type']==kind}|({v['mediaId'] for v in voices} if kind=='audio' else set()))
            slots={b.get('index',0) for b in workflow.get('bindings',[]) if b.get('source')==kind}
            if not set(range(needed)).issubset(slots):raise ValueError(f'当前工作流{kind}槽位映射未覆盖实际{needed}份参考，请补齐从0开始的序号或调整参考。')
    return dict(shotId=shot['id'],segmentId=shot['id'],internalTimeline=segments.timeline(shot),prompt=prompt,references=refs,voices=voices,speech=speech,warnings=warnings,duration=shot.get('generationDuration') or shot.get('duration',6),ratio=p.get('ratio','16:9'))
