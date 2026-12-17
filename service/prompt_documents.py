"""Versioned editor documents and deterministic frozen-reference projection.

Only current shot documents are reconciled. Historical job/candidate snapshots
are never walked or rewritten. No DOM or provider-specific markup is persisted.
"""
import workspace_media
from copy import deepcopy
import json
import re
from asset_identity import normalized_text
from asset_catalog import name_key


def ref(value):
    r = deepcopy(value)
    r.setdefault('bindingId', 'ref:' + json.dumps([r.get(k) or '' for k in ('assetId','versionId','mediaId','role')],ensure_ascii=False,separators=(',',':')))
    return r


def same_references(left, right):
    # Older plain-text shots acquire deterministic binding IDs when first opened
    # in the editor. That normalization is not a user's reference change.
    return ([ref(r) for r in left.get('referenceBindings',[])] ==
            [ref(r) for r in right.get('referenceBindings',[])] and
            left.get('referenceBindingDecisions',{}) == right.get('referenceBindingDecisions',{}))


def inline(document):
    return [n for p in document['doc'].get('content', []) for n in p.get('content', [])]


def references(document):
    by_id = {}
    for item in [*document['doc'].get('attrs', {}).get('references', []),
                 *(n['attrs']['ref'] for n in inline(document) if n['type']=='assetMention')]:
        item = ref(item)
        by_id.setdefault(item['bindingId'], item)
    order = dict.fromkeys([*document['doc'].get('attrs', {}).get('referenceOrder', []), *by_id])
    return [deepcopy(by_id[i]) for i in order if i in by_id]


def current_document(shot, project):
    """Read a legacy mismatch from the current body without repairing history."""
    document=shot.get('promptDoc')
    if document and text(document)!=shot.get('prompt',''):
        return create(shot.get('prompt',''),project,shot.get('referenceBindings',[]),shot.get('referenceBindingDecisions'))
    return document


def writer_context(document):
    """Compact model input; the full editor document stays in the local snapshot."""
    if not document:return None
    validate(document)
    result=dict(references=references(document),mentions=[])
    offset=0
    for i,paragraph in enumerate(document['doc']['content']):
        if i:offset+=1
        for node in paragraph.get('content',[]):
            value=node['text'] if node['type']=='text' else '\n' if node['type']=='hardBreak' else node['attrs'].get('label') or node['attrs']['ref'].get('name') or '资产'
            if node['type']=='assetMention':
                result['mentions'].append(dict(start=offset,end=offset+len(value),bindingId=node['attrs']['ref']['bindingId'],label=value))
            offset+=len(value)
    return result


def readable_label(node):
    a=node['attrs'];name=a['ref'].get('name') or '资产'
    return name if re.fullmatch(r'<Picture\s+\d+>',a.get('label','')) else a.get('label') or name


def text(document, mention=None, preserve_speech=False):
    def label(n):return n['attrs'].get('label') or n['attrs']['ref'].get('name') or '资产'
    parts=[]
    for i,p in enumerate(document['doc'].get('content', [])):
        if i:parts.append((None,'\n'))
        for n in p.get('content', []):
            parts.append((n,n['text'] if n['type']=='text' else '\n' if n['type']=='hardBreak' else label(n)))
    # Measure against the unprojected document, including paragraph/hard breaks.
    # Tags may span editor nodes; replacing mentions first loses spoken names.
    whole=''.join(v for _,v in parts)
    spans=iter(sorted([*(m.span() for m in re.finditer(r'<d>.*?</d>',whole,re.S)),
                       *screen_text_spans(whole,document['doc'].get('attrs',{}).get('referencePolicy'))])) if preserve_speech else iter(())
    speech=next(spans,None);offset=0;out=[]
    for n,value in parts:
        end=offset+len(value)
        while speech and speech[1]<=offset:speech=next(spans,None)
        protected=speech and offset<speech[1] and end>speech[0]
        out.append(mention(n) if mention and n and n['type']=='assetMention' and not protected else value)
        offset=end
    return ''.join(out)


def validate(document):
    if not isinstance(document, dict) or document.get('version') != 1:
        raise ValueError('提示词文档版本无效。')
    doc = document.get('doc')
    if not isinstance(doc, dict) or doc.get('type')!='doc' or not isinstance(doc.get('content'), list) or not doc['content']:
        raise ValueError('提示词文档结构无效。')
    attrs=doc.get('attrs', {})
    if not isinstance(attrs,dict) or not isinstance(attrs.get('references',[]),list) or not isinstance(attrs.get('referenceOrder',[]),list):
        raise ValueError('提示词参考列表无效。')
    if any(not isinstance(i,str) for i in attrs.get('referenceOrder',[])):
        raise ValueError('提示词参考顺序无效。')
    seen={}
    def binding(r):
        if not isinstance(r,dict) or not isinstance(r.get('bindingId'),str) or not r['bindingId']:
            raise ValueError('提示词资产缺少引用身份。')
        for k in ('assetId','mediaId','versionId','name','description','role'):
            if r.get(k) is not None and not isinstance(r[k],str):raise ValueError('提示词资产字段无效。')
        if not r.get('assetId') and not r.get('mediaId'):raise ValueError('提示词资产引用无效。')
        if r['bindingId'] in seen and seen[r['bindingId']]!=r:raise ValueError('同一提示词引用存在冲突版本。')
        seen[r['bindingId']]=r
    for r in attrs.get('references',[]):binding(r)
    count=0
    for p in doc['content']:
        if not isinstance(p,dict) or p.get('type')!='paragraph' or not isinstance(p.get('content',[]),list):raise ValueError('提示词段落无效。')
        for n in p.get('content',[]):
            count+=1
            if count>50000:raise ValueError('提示词文档节点过多。')
            if not isinstance(n,dict):raise ValueError('提示词内容无效。')
            if n.get('type')=='text':
                if not isinstance(n.get('text'),str) or not n['text']:raise ValueError('提示词文本无效。')
            elif n.get('type')=='assetMention':
                a=n.get('attrs',{})
                if not isinstance(a,dict) or not isinstance(a.get('label'),str):raise ValueError('提示词资产名称无效。')
                binding(a.get('ref'))
            elif n.get('type')!='hardBreak':raise ValueError('不支持的提示词节点。')


def sync(shot, document):
    validate(document)
    shot['promptDoc']=deepcopy(document)
    shot['prompt']=text(document)
    shot['referenceBindings']=references(document)
    shot['referenceIds']=list(dict.fromkeys(r['assetId'] for r in shot['referenceBindings'] if r.get('assetId')))


def rebind(document, bindings):
    document=deepcopy(document);before=references(document)
    incoming=[]
    for value in bindings:
        value=deepcopy(value)
        if not value.get('bindingId'):
            exact=next((r for r in before if all((r.get(k) or '')==(value.get(k) or '') for k in ('assetId','versionId','mediaId','role'))),None)
            same=[r for r in before if r.get('assetId') and r['assetId']==value.get('assetId')]
            if exact or len(same)==1:value['bindingId']=(exact or same[0])['bindingId']
        incoming.append(ref(value))
    by_id={r['bindingId']:r for r in incoming}
    explicit={r['bindingId'] for r in document['doc'].get('attrs',{}).get('references',[])}
    explicit.update(r['bindingId'] for r in incoming if not any(b['bindingId']==r['bindingId'] for b in before))
    document['doc']['attrs']={**document['doc'].get('attrs',{}), 'references':[r for r in incoming if r['bindingId'] in explicit], 'referenceOrder':[r['bindingId'] for r in incoming]}
    for p in document['doc']['content']:
        for index,n in enumerate(p.get('content',[])):
            if n['type']!='assetMention':continue
            r=by_id.get(n['attrs']['ref']['bindingId'])
            if r:n['attrs']['ref']=deepcopy(r)
            else:p['content'][index]={'type':'text','text':readable_label(n)}
    return document


def tokenize(value, project, bindings, choices=None, protected=None, *, context=None, offset=0, boundaries=None, literal_spans=(), context_protected=None):
    import asset_identity as I
    import reference_resolution as RR
    context=value if context is None else context
    if boundaries is None:boundaries=RR.asset_spans(context,RR.asset_index(project.get('assets',[]),project.get('activeEpisodeId')))
    protected=I.protected_spans(value) if protected is None else protected
    if context_protected is None:context_protected=I.protected_spans(context)
    choices=choices or {};index={};all_names={};visual_names={}
    def add(table,name,identifier):
        key=name_key(name)
        if key:table.setdefault(key,set()).add(identifier)
    for a in project.get('assets',[]):
        for name in I.matching_names(a,project.get('activeEpisodeId')):
            add(all_names,name,a['id'])
            if a.get('kind')!='voice':add(visual_names,name,a['id'])
    for r in bindings:
        if choices.get(r.get('assetId'))=='exclude':continue
        a=next((a for a in project.get('assets',[]) if a['id']==r.get('assetId')), {})
        audio=a.get('kind')=='voice' or r.get('role')=='reference_audio'
        for name in [r.get('name'),*I.matching_names(a,project.get('activeEpisodeId'))]:
            key=name_key(name)
            # Same-name voice cards must not hide an unambiguous visual reference.
            if audio and key in visual_names:continue
            if name and len(visual_names.get(key,all_names.get(key,[])))<=1:add(index,name,r['bindingId'])
    names=sorted((n for n,ids in index.items() if len(ids)==1),key=len,reverse=True)
    by_id={r['bindingId']:r for r in bindings};candidates=[]
    normalized,starts,ends=normalized_text(value)
    if names:
        for m in re.finditer(r'@?('+'|'.join(re.escape(n) for n in names)+')',normalized):
            name=m[1]
            if re.match(r'[a-z0-9_]',name) and m.start() and re.match(r'[a-z0-9_]',normalized[m.start()-1]):continue
            if re.search(r'[a-z0-9_]$',name) and m.end()<len(normalized) and re.match(r'[a-z0-9_]',normalized[m.end()]):continue
            if (m.start() and starts[m.start()]==starts[m.start()-1]) or (m.end()<len(normalized) and ends[m.end()-1]==ends[m.end()]):continue
            left,right=starts[m.start()],ends[m.end()-1]
            asset=next((a for a in project.get('assets',[]) if a['id']==by_id[next(iter(index[name]))].get('assetId')), {})
            absolute_left,absolute_right=offset+left,offset+right
            next_start=next((a for a,b in boundaries if a>=absolute_right),len(context))
            if any(left<b and right>a for a,b in protected) or not RR.visual_occurrence(context,absolute_left,absolute_right,asset.get('kind'),next_start=next_start,protected=context_protected):continue
            label=value[left:right]
            candidates.append((left,right,label[1:] if len(m[0])>len(name) else label,by_id[next(iter(index[name]))]))
    # Keep the same unique-media order as compile_item's upload manifest.
    pictures=[];seen_media=set()
    markers=list(re.finditer(r'<Picture\s+(\d+)>',value))
    if markers:
        for r in bindings:
            if r.get('mediaId') and r['mediaId'] not in seen_media:
                try:
                    if workspace_media.media_record(r['mediaId'])['mime'].startswith('image/'):
                        pictures.append(r);seen_media.add(r['mediaId'])
                except ValueError:pass
    for m in markers:
        if any(m.start()<b and m.end()>a for a,b in literal_spans):continue
        n=int(m[1])-1
        if 0<=n<len(pictures):candidates.append((m.start(),m.end(),m[0],pictures[n]))
    out=[];start=0
    for left,right,label,r in sorted(candidates,key=lambda c:(c[0],-c[1])):
        if left<start:continue
        if left>start:out.append(dict(type='text',text=value[start:left]))
        out.append(dict(type='assetMention',attrs=dict(label=label,ref=deepcopy(r))));start=right
    if start<len(value):out.append(dict(type='text',text=value[start:]))
    return out


def create(value, project, bindings, choices=None, reference_policy=None):
    refs=[ref(r) for r in bindings]
    document=dict(version=1,doc=dict(type='doc',attrs=dict(references=refs,referenceOrder=[r['bindingId'] for r in refs]),
        content=[dict(type='paragraph',content=[dict(type='text',text=line)] if line else []) for line in value.split('\n')]))
    if reference_policy is not None:
        document['doc']['attrs']['referencePolicy']=deepcopy(reference_policy)
    return decorate(document,project,choices)


def reference_label_spans(value, project, bindings, policy):
    """Keep a proven name beside its existing media tag as readable text.

    The policy belongs to a newly frozen candidate, not to legacy documents.
    Incorrect tag/name pairs remain eligible for ordinary identity validation.
    """
    import asset_identity as I
    if not isinstance(policy,dict) or policy.get('version')!=1 or policy.get('episodeId')!=project.get('activeEpisodeId'):
        return []
    if not isinstance(policy.get('references'),list):return []
    media={};seen=set()
    for binding in bindings:
        identifier=binding.get('mediaId')
        if not identifier or identifier in seen:continue
        try:
            kind=workspace_media.media_record(identifier)['mime'].split('/')[0]
        except ValueError:continue
        seen.add(identifier);media.setdefault(kind,[]).append(binding)
    # H3 also uploads a speaker's voice without adding it to the visual editor
    # bindings. Prove that implicit sound against the same bound character and
    # its current voice file; this never adds a reference to the document.
    for entry in sorted((r for r in policy['references'] if isinstance(r,dict) and
                         r.get('type')=='audio' and isinstance(r.get('slot'),int)),key=lambda r:r['slot']):
        if entry.get('mediaId') in seen or entry['slot']!=len(media.get('audio',[]))+1:continue
        image=next((r for r in policy['references'] if isinstance(r,dict) and r.get('type')=='image' and
                    r.get('assetId')==entry.get('assetId') and isinstance(r.get('slot'),int) and
                    1<=r['slot']<=len(media.get('image',[])) and
                    media['image'][r['slot']-1].get('assetId')==r.get('assetId') and
                    media['image'][r['slot']-1].get('mediaId')==r.get('mediaId')),None)
        asset=next((a for a in project.get('assets',[]) if a.get('id')==entry.get('assetId')),None)
        if image is None or asset is None:continue
        try:
            # Unlike the legacy voice fallback, metadata ownership needs an
            # explicit link rather than another card with a similar name.
            visited=set()
            while asset and asset.get('voiceOwnerId'):
                if asset['id'] in visited:asset=None;break
                visited.add(asset['id'])
                asset=next((a for a in project.get('assets',[]) if a.get('id')==asset['voiceOwnerId']),None)
            if not asset:continue
            if asset.get('kind')=='voice':
                audio=None if asset.get('legacySpeechMode') else asset.get('mediaId')
            else:
                audio=next((asset.get(key) for key in ('audioId','voiceMediaId','audioMediaId') if asset.get(key)),None)
                voices=[a for a in project.get('assets',[]) if a.get('kind')=='voice' and not a.get('legacySpeechMode')]
                linked=next((a for a in voices if a['id']==asset.get('voiceAssetId')),None)
                owned=[a for a in voices if a.get('voiceOwnerId')==asset['id']]
                linked=linked or next((a for a in owned if a.get('mediaId')),None) or (owned[0] if owned else {})
                audio=audio or linked.get('mediaId')
            if audio!=entry.get('mediaId') or not workspace_media.media_record(entry['mediaId'])['mime'].startswith('audio/'):continue
        except ValueError:continue
        media.setdefault('audio',[]).append(entry);seen.add(entry['mediaId'])
    labels={};declared=set();duplicates=set()
    for entry in policy['references']:
        if not isinstance(entry,dict):continue
        kind,slot=entry.get('type'),entry.get('slot')
        if kind not in {'image','audio','video'} or not isinstance(slot,int) or isinstance(slot,bool) or slot<1:continue
        key=(kind,slot)
        if key in declared:duplicates.add(key)
        declared.add(key)
        rows=media.get(kind,[])
        if slot>len(rows):continue
        binding=rows[slot-1]
        if any(binding.get(key)!=entry.get(key) for key in ('assetId','mediaId')):continue
        name=entry.get('name')
        if not isinstance(name,str) or not name_key(name) or name_key(name)!=name_key(binding.get('name')):continue
        asset=next((a for a in project.get('assets',[]) if a.get('id')==entry.get('assetId')),{})
        if name_key(name) not in {name_key(n) for n in I.matching_names(asset,project.get('activeEpisodeId'))}:continue
        tag={'image':'Picture','audio':'Audio','video':'Video'}[kind]
        labels[f'<{tag} {slot}>']=name
    for kind,slot in duplicates:
        labels.pop(f'<'+{'image':'Picture','audio':'Audio','video':'Video'}[kind]+f' {slot}>',None)
    fields=list(re.finditer(r'(?m)^([a-z_]+):',value))
    def metadata(position):
        return next((m[1] for m in reversed(fields) if m.start()<=position),None) in {
            'subject_definitions','retention_analysis','integrated_multimodal_description'}
    spans=[]
    for tag,name in labels.items():
        # Match the complete verified name; parentheses and punctuation can be
        # part of a legitimate look/version name, not just our delimiters.
        tag_pattern,name_pattern=re.escape(tag),'(?i:'+re.escape(name)+')'
        pattern=tag_pattern+r'[ \t]*(?:\([ \t]*('+name_pattern+r')[ \t]*\)|（[ \t]*('+name_pattern+r')[ \t]*）)'
        for match in re.finditer(pattern,value):
            group=1 if match[1] is not None else 2
            if metadata(match.start()) and name_key(match[group])==name_key(name):spans.append(match.span(group))
        if tag.startswith('<Picture '):
            pattern=r'(?m)^(?:(?:subject_definitions|integrated_multimodal_description):[ \t]*)?[ \t]*'+tag_pattern+r'[ \t]*[:：][ \t]*('+name_pattern+r')(?=[ \t]*(?:[,，;；。!?！？\n]|$))'
            for match in re.finditer(pattern,value):
                if metadata(match.start()) and name_key(match[1])==name_key(name):spans.append(match.span(1))
        elif tag.startswith('<Audio '):
            pattern=r'(?m)^(?:overall_soundscape:[ \t]*)?[ \t]*'+tag_pattern+r'[ \t]*[:：][ \t]*('+name_pattern+r')的音色参考'
            for match in re.finditer(pattern,value):
                field=next((m[1] for m in reversed(fields) if m.start()<=match.start()),None)
                if field=='overall_soundscape' and name_key(match[1])==name_key(name):spans.append(match.span(1))
    return spans


def screen_text_spans(value, policy):
    if not isinstance(policy,dict) or policy.get('version')!=1:return []
    return [m.span() for m in re.finditer(r'(?m)^[ \t]*(?:detailed_description:[ \t]*)?(?:全段)?画面字幕[：:][^\n]*',value)]


def decorate(document, project, choices=None):
    import asset_identity as I
    import reference_resolution as RR
    document=deepcopy(document);refs=references(document)
    full=text(document);policy=document['doc'].get('attrs',{}).get('referencePolicy')
    literal=screen_text_spans(full,policy)
    protected=I.protected_spans(full)+literal+reference_label_spans(full,project,refs,policy);offset=0
    boundaries=RR.asset_spans(full,RR.asset_index(project.get('assets',[]),project.get('activeEpisodeId')))
    for p in document['doc']['content']:
        contents=[]
        for n in p.get('content',[]):
            value=n['text'] if n['type']=='text' else '\n' if n['type']=='hardBreak' else n['attrs'].get('label','')
            spans=[(max(0,a-offset),min(len(value),b-offset)) for a,b in protected if a<offset+len(value) and b>offset]
            literals=[(max(0,a-offset),min(len(value),b-offset)) for a,b in literal if a<offset+len(value) and b>offset]
            contents.extend(tokenize(value,project,refs,choices,spans,context=full,offset=offset,boundaries=boundaries,context_protected=protected,literal_spans=literals) if n['type']=='text' else [n])
            offset+=len(value)
        p['content']=contents;offset+=1
    return document


def align(document, mappings, project):
    """Add verified occurrence mappings without touching existing editor nodes."""
    import asset_identity as I
    import reference_resolution as RR
    document=deepcopy(document);refs={};assets={a['id']:a for a in project.get('assets',[])}
    for r in references(document):refs.setdefault(r.get('assetId'),[]).append(r)
    full=text(document);policy=document['doc'].get('attrs',{}).get('referencePolicy')
    protected=I.protected_spans(full)+screen_text_spans(full,policy)+reference_label_spans(full,project,references(document),policy);offset=0
    boundaries=RR.asset_spans(full,RR.asset_index(project.get('assets',[]),project.get('activeEpisodeId')))
    boundaries=sorted(set(boundaries+[(m.start(),m.end()) for mapping in mappings if mapping.get('quote') for m in re.finditer(re.escape(mapping['quote']),full)]))
    for p in document['doc']['content']:
        out=[]
        for n in p.get('content',[]):
            value=n['text'] if n['type']=='text' else '\n' if n['type']=='hardBreak' else n['attrs'].get('label','')
            candidates=[]
            if n['type']=='text':
                for mapping in mappings:
                    choices=refs.get(mapping.get('assetId'),[]);quote=mapping.get('quote','')
                    if len(choices)!=1 or not quote:continue
                    r=choices[0]
                    for m in re.finditer(re.escape(quote),value):
                        if any(offset+m.start()<b and offset+m.end()>a for a,b in protected):continue
                        next_start=next((a for a,b in boundaries if a>=offset+m.end()),len(full))
                        if not RR.visual_occurrence(full,offset+m.start(),offset+m.end(),assets.get(r.get('assetId'),{}).get('kind'),next_start=next_start,protected=protected):continue
                        if re.match(r'[a-zA-Z0-9_]',quote) and m.start() and re.match(r'[a-zA-Z0-9_]',value[m.start()-1]):continue
                        if re.search(r'[a-zA-Z0-9_]$',quote) and m.end()<len(value) and re.match(r'[a-zA-Z0-9_]',value[m.end()]):continue
                        candidates.append((m.start(),m.end(),r))
            start=0
            for left,right,r in sorted(candidates,key=lambda x:(x[0],-x[1])):
                if left<start:continue
                if left>start:out.append(dict(type='text',text=value[start:left]))
                out.append(dict(type='assetMention',attrs=dict(label=value[left:right],ref=deepcopy(r))));start=right
            if candidates:
                if start<len(value):out.append(dict(type='text',text=value[start:]))
            else:out.append(n)
            offset+=len(value)
        p['content']=out;offset+=1
    return document


def shot_records(state):
    for p in state.get('projects',[]):
        for s in p.get('shots',[]):yield (p['id'],'root',s['id']),p,s
        for e in p.get('episodes',[]):
            for s in e.get('shots',[]):yield (p['id'],e['id'],s['id']),p,s
            for plan in e.get('plans',[]):
                for s in plan.get('shots',[]):yield (p['id'],e['id'],plan['id'],s['id']),p,s


def reconcile(previous,state):
    old={key:s for key,p,s in shot_records(previous)}
    for key,p,s in shot_records(state):
        d=s.get('promptDoc')
        if d is None:continue
        prior=old.get(key,{})
        if d==prior.get('promptDoc'):
            if s.get('prompt','')!=prior.get('prompt',''):
                # A legacy text writer has intentionally replaced the prompt.
                s.pop('promptDoc',None);continue
            if s.get('referenceBindings',[])!=prior.get('referenceBindings',[]):
                d=rebind(d,s.get('referenceBindings',[]))
            else:
                # An unrelated workspace save is not a document migration.
                # Preserve the historical text/reference projection verbatim.
                continue
        sync(s,d)
