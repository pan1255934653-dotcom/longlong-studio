"""Local storyboard preparation: source provenance, safe propagation and references.

No model calls. A semantic rewrite becomes a per-shot review, never a guessed edit.
"""
import segment_content
import reference_evidence
import workspace_state
from copy import deepcopy
from workspace_changes import copy_json_tree
from collections import Counter
from difflib import SequenceMatcher
from uuid import uuid4
import re

import asset_catalog as A
import reference_bindings as R
import prompt_documents as PD

FIELDS = ('source', 'action', 'dialogue', 'opening', 'ending', 'framing', 'title', 'sound', 'prompt', 'blockingPrompt')


def lines(text):
    return [x.strip() for x in text.splitlines() if x.strip()]


def fragments(old, script):
    """Keep identities through edits, insertions and moves of unchanged paragraphs."""
    values = lines(script)
    result = [None] * len(values)
    used = set()
    for i, value in enumerate(values):
        match = next((x for x in old if x['id'] not in used and x['text'] == value), None)
        if match:
            result[i] = deepcopy(match); used.add(match['id'])
    matcher = SequenceMatcher(None, [x['text'] for x in old], values, autojunk=False)
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag == 'replace' and b-a == d-c:
            for oi, ni in zip(range(a,b), range(c,d)):
                if result[ni] is None and old[oi]['id'] not in used:
                    result[ni] = dict(id=old[oi]['id'], text=values[ni]); used.add(old[oi]['id'])
    return [x or dict(id=uuid4().hex, text=values[i]) for i,x in enumerate(result)]


def quotes(value):
    return re.findall(r'[“「"]([^”」"\n]+)[”」"]', value)


def source_links(shot, source):
    found = []
    # A generated segment can quote several complete screenplay paragraphs.
    # Match whole lines, not arbitrary substrings or shared character names.
    source_value,action,dialogue=(shot.get(k) if isinstance(shot.get(k),str) else '' for k in ('source','action','dialogue'))
    paragraphs=lines(source_value)
    texts=[x['text'] for x in source]
    counts=Counter(texts)
    starts=[i for i in range(len(texts)-len(paragraphs)+1) if texts[i:i+len(paragraphs)]==paragraphs] if paragraphs else []
    # Repeated dialogue is safe only when its surrounding quoted block locates
    # one occurrence. Otherwise keep only globally unique whole paragraphs.
    positions=set(range(starts[0],starts[0]+len(paragraphs))) if len(starts)==1 else set()
    unique_paragraphs={text for text in paragraphs if counts[text]==1}
    for index,item in enumerate(source):
        text = item['text']
        if counts[text]>1 and index not in positions:continue
        # Exact screenplay dialogue is much stronger evidence than name overlap.
        exact = index in positions or text in unique_paragraphs or any(len(q) >= 3 and q in dialogue for q in quotes(text))
        for value in (source_value,action):
            if value and (value == text or len(value) >= 8 and value in text): exact = True
        if exact: found.append(item['id'])
    if found: return found
    value = source_value or action
    scored = sorted(((SequenceMatcher(None,value,x['text']).ratio(),x['id']) for x in source), reverse=True)
    if scored and scored[0][0] >= .48 and (len(scored)==1 or scored[0][0]-scored[1][0] >= .12):
        return [scored[0][1]]
    return []


def rewrite(value, before, after):
    """Replace only identifiable text; return None when no reliable edit exists."""
    if not isinstance(value,str) or not value or not before or not after: return None
    if before in value: return value.replace(before,after)
    old_q,new_q=quotes(before),quotes(after)
    if len(old_q)==len(new_q):
        result=value
        for old,new in zip(old_q,new_q):
            if len(old)>=3 and old in result: result=result.replace(old,new)
        if result!=value: return result
    # Context around an edit prevents globally replacing a common single word.
    result=value
    for tag,a,b,c,d in reversed(SequenceMatcher(None,before,after,autojunk=False).get_opcodes()):
        if tag=='equal': continue
        left,right=max(0,a-6),min(len(before),b+6)
        needle=before[left:right]
        replacement=before[left:a]+after[c:d]+before[b:right]
        if len(needle)>=4 and needle in result: result=result.replace(needle,replacement)
    return result if result!=value else None


def settle_sync(shot):
    """Resolve derived text after the user chooses the actual conflicting fields."""
    for key in ('prompt','blockingPrompt'):
        for version in shot.get(key+'Versions',[]):
            same_refs=key!='prompt' or 'referenceBindings' not in version or PD.same_references(shot,version)
            if version.get('needsChoice') and same_refs and shot.get(key,'')==(version.get('prompt') or version.get('text')):
                version['needsChoice']=False
    sync=shot.get('scriptSync')
    if not sync: return
    pending=sync.get('pending',{})
    link=shot.get('scriptLink',{})
    sync.setdefault('unresolved',bool(sync.get('needsReview') and not pending and not sync.get('updated') and not sync.get('removed')))
    for key,choice in list(pending.items()):
        if not choice.get('dependsOn') and shot.get(key,'')==choice['after']:
            link.setdefault('baseline',{})[key]=choice['after']
            link['manual']=[x for x in link.get('manual',[]) if x!=key]
            pending.pop(key,None)
    for key,choice in list(pending.items()):
        dependencies=choice.get('dependsOn')
        if not dependencies: continue
        baseline=choice.get('before',link.get('baseline',{}).get(key,shot.get(key,'')))
        if key in link.get('manual',[]) or shot.get(key,'')!=baseline:
            choice.pop('dependsOn',None)
            continue
        if any(k in pending for k in dependencies): continue
        proposal=choice['after']
        for field,expected in dependencies.items():
            chosen=shot.get(field,'')
            if chosen==expected: continue
            adjusted=rewrite(proposal,expected,chosen)
            if adjusted is None:
                # The remaining difference needs a real text choice, not an acknowledgment.
                choice.pop('dependsOn',None)
                break
            proposal=adjusted
        else:
            shot[key]=proposal
            link.setdefault('baseline',{})[key]=proposal
            link['manual']=[x for x in link.get('manual',[]) if x!=key]
            pending.pop(key,None)
            if key=='prompt':
                PD.sync(shot,PD.create(proposal,{'assets':[]},shot.get('referenceBindings',[])))
    sync['needsReview']=bool(pending) or sync.get('removed',False) or sync.get('unresolved',False)


def sync_shot(shot, old_shot, previous_source, source, script_changed):
    generated=shot.pop('_generatedFields',[])
    restored=shot.pop('_restoredPrompt',None)
    # A history restore keeps imported provenance, but later typing is still manual.
    restored_import=isinstance(restored,dict) and restored.get('promptOrigin')==shot.get('promptOrigin')=='imported' and restored.get('prompt')==shot.get('prompt')
    old_link=old_shot.get('scriptLink') or {}
    link=shot.setdefault('scriptLink',deepcopy(old_link))
    if 'fragmentIds' not in link:
        link['fragmentIds'] = source_links(old_shot or shot,(previous_source or source) if old_shot else source)
    link.setdefault('baseline',{k:deepcopy(shot.get(k,'')) for k in FIELDS})
    link.setdefault('manual',[])
    for key in generated:
        link['baseline'][key]=shot.get(key,'')
        link['manual']=[x for x in link['manual'] if x!=key]
    if restored_import and 'prompt' not in link['manual']:
        link['manual'].append('prompt')
    # Detect all manual saves, including older clients without field ownership UI.
    for key in FIELDS:
        accepted = old_shot.get('scriptSync',{}).get('pending',{}).get(key,{}).get('after') == shot.get(key,'') and link['baseline'].get(key) == shot.get(key,'')
        if old_shot and shot.get(key,'')!=old_shot.get(key,'') and key not in link['manual'] and not accepted and key not in generated:
            link['manual'].append(key)
        if key=='prompt' and old_shot and shot.get(key,'')!=old_shot.get(key,'') and not accepted and key not in generated and not restored_import:
            shot['promptOrigin']='manual'
    before={x['id']:x['text'] for x in previous_source};after={x['id']:x['text'] for x in source}
    affected=[i for i in [*link['fragmentIds'],*link.get('contextFragmentIds',[])] if i in before and before.get(i)!=after.get(i)] if script_changed else []
    if not affected:
        settle_sync(shot)
        return False
    pending=deepcopy(shot.get('scriptSync',{}).get('pending',{}))
    updated=[]
    for key in FIELDS:
        baseline=link['baseline'].get(key,shot.get(key,''))
        proposal=pending.get(key,{}).get('after',baseline)
        for identifier in affected:
            proposal=rewrite(proposal,before.get(identifier,''),after.get(identifier,'')) or proposal
        if proposal==pending.get(key,{}).get('after',baseline): continue
        dependent_conflict=key in ('prompt','blockingPrompt') and any(k not in ('prompt','blockingPrompt') for k in pending)
        if key not in link['manual'] and shot.get(key,'')==baseline and not dependent_conflict:
            shot[key]=proposal;link['baseline'][key]=proposal;updated.append(key);pending.pop(key,None)
        else:
            pending[key]=dict(before=baseline,after=proposal)
            if dependent_conflict and key not in link['manual'] and shot.get(key,'')==baseline:
                pending[key]['dependsOn']={k:v['after'] for k,v in pending.items() if k not in ('prompt','blockingPrompt')}
    removed=any(i not in after for i in affected)
    shot['scriptSync']=dict(updated=updated,pending=pending,sourceBefore='\n'.join(before[i] for i in affected if i in before),
                            sourceAfter='\n'.join(after[i] for i in affected if i in after),
                            needsReview=removed or bool(pending) or not updated, removed=removed,
                            unresolved=not removed and not pending and not updated)
    shot['stale']=True
    shot['staleReason']='剧本原段落已删除，请决定保留或移除本镜' if removed else '剧本修改已同步，请核对画面和已生成候选'
    if 'prompt' in updated:
        PD.sync(shot,PD.create(shot['prompt'],{'assets':[]},shot.get('referenceBindings',[])))
    settle_sync(shot)
    return True


def preparation_changed(shot, original):
    # Resolver upgrades and UI/candidate metadata are not authored input edits.
    # A doc-only edit is already reconciled before this pass.
    fields=(*FIELDS,*reference_evidence.FIELDS,'duration','timeLayer','transition','internalShots','referenceBindings',R.CHOICES,'assetOverrides',
            'assetRelations','referenceAlignment','scriptLink','scriptSync','_generatedFields','_restoredPrompt')
    return not original or any(shot.get(key)!=original.get(key) for key in fields)


def reference_asset_inputs(project, episode_id):
    """Only effective identity/selected media affect automatic shot preparation."""
    import asset_scope as AS
    import asset_identity as I
    fields=('id','kind','name','description','appearance','outfit','mediaId','currentVersionId','assetLookId')
    return [dict(**{key:a.get(key) for key in fields},names=I.matching_names(a,episode_id))
            for base in project.get('assets',[]) if base.get('kind') in A.VISUAL_KINDS
            for a in [AS.effective(base,episode_id)]]


def prepare(previous, state):
    old_projects={p['id']:p for p in previous.get('projects',[])}
    for p in state.get('projects',[]):
        old=old_projects.get(p['id'],{})
        if not (p.get('workbenchAutomation') or old.get('workbenchAutomation')): continue
        p['workbenchAutomation']=1
        old_eps={e['id']:e for e in old.get('episodes',[])}
        # Saving / adopting a plan only binds existing assets. Extraction is explicit.
        for ep in p.get('episodes',[]):
            old_ep=old_eps.get(ep['id'],{})
            old_plans={x['id']:x for x in old_ep.get('plans',[])}
            active=ep.get('activePlanId')
            groups=[(ep,old_plans.get(active,old_ep))]+[(plan,old_plans.get(plan['id'],{})) for plan in ep.get('plans',[]) if plan['id']!=active]
            changed=old_ep.get('script',ep.get('script',''))!=ep.get('script','')
            shared_change=(not old.get('workbenchAutomation') or changed or
                ep.get('assetIds')!=old_ep.get('assetIds') or
                reference_asset_inputs(p,ep['id'])!=reference_asset_inputs(old,ep['id']))
            pending=[]
            for group,old_group in groups:
                old_shots={s['id']:s for s in old_group.get('shots',[])}
                rows=[s for s in group.get('shots',[]) if shared_change or preparation_changed(s,old_shots.get(s['id'],{}))]
                structure=[s['id'] for s in group.get('shots',[])]!=[s['id'] for s in old_group.get('shots',[])]
                if shared_change or rows or structure:pending.append((group,old_group,rows))
            if not pending:continue
            import asset_identity as I
            I.recover_aliases(p,ep)
            workspace_state.ensure_plans(ep)
            previous_source=old_ep.get('scriptFragments') or fragments([],old_ep.get('script',ep.get('script','')))
            source=fragments(previous_source,ep.get('script',''))
            ep['scriptFragments']=source
            attach_scene=scene_lookup(p,source)
            raw_index=R.asset_index(p['assets'],ep['id'])
            affected=[]
            for group,old_group,rows in pending:
                import asset_relations as AR
                context={**group,'id':ep['id'],'script':group.get('script',group.get('sourceScript',ep.get('script','')))}
                old_context={**old_group,'id':ep['id'],'script':old_ep.get('script','') if group is ep else old_group.get('script',old_group.get('sourceScript',old_ep.get('script','')))}
                if not old_group or AR.source_fingerprint(p,context)!=AR.source_fingerprint(old,old_context):
                    AR.refresh(p,context)
                old_shots={s['id']:s for s in old_group.get('shots',[])}
                for shot in rows:
                    original=old_shots.get(shot['id'],{})
                    if shot.get('internalShots'):
                        old_rows={r['id']:r for r in original.get('internalShots',[])}
                        for row in shot['internalShots']:
                            if sync_shot(row,old_rows.get(row['id'],{}),previous_source,source,changed):affected.append(shot['id'])
                    if sync_shot(shot,original,previous_source,source,changed): affected.append(shot['id'])
                    if shot.get('internalShots'):
                        summary=segment_content.aggregate(shot['internalShots']);shot.update(summary)
                        # Camera fields are owned by their rows. Only prompt conflicts
                        # are resolved at segment level; never offer a dead aggregate edit.
                        sync=shot.get('scriptSync',{})
                        sync['pending']={k:v for k,v in sync.get('pending',{}).items() if k not in summary}
                        if sync:
                            sync['needsReview']=bool(sync['pending']) or sync.get('removed',False) or sync.get('unresolved',False)
                        shot['scriptLink']['fragmentIds']=list(dict.fromkeys(i for r in shot['internalShots'] for i in r.get('scriptLink',{}).get('fragmentIds',[])))
                        shot['scriptLink']['baseline'].update(summary)
                    attach_scene(shot)
                    matches,_=R.match_shot(shot,raw_index)
                    matched={x['assetId'] for x in matches}
                    removable=set(original.get('autoReferenceIds',[]))-matched
                    shot['referenceBindings']=[r for r in shot.get('referenceBindings',[]) if r.get('assetId') not in removable or shot.get(R.CHOICES,{}).get(r.get('assetId'))=='include']
                    shot['referenceIds']=[r['assetId'] for r in shot['referenceBindings'] if r.get('assetId')]
                prior_status={s['id']:(s.get('stale',False),s.get('staleReason')) for s in rows}
                reports=R.bind_shots(p,rows,ep['id'])
                for shot,report in zip(rows,reports):
                    original=old_shots.get(shot['id'],{})
                    shot['autoReferenceIds']=list(dict.fromkeys([*original.get('autoReferenceIds',[]),*shot.get('autoReferenceIds',[]),*[m['assetId'] for m in report['added']]]))
                    was_stale,reason=prior_status[shot['id']]
                    if was_stale:
                        shot['stale']=True
                        if reason:shot['staleReason']=reason
                    if not was_stale and not shot.get('candidates') and not shot.get('prompt') and not shot.get('scriptSync'):
                        shot.pop('stale',None);shot.pop('staleReason',None)
                    # Fill a previously empty reference once; real versions remain frozen.
                    for ref in shot.get('referenceBindings',[]):
                        asset=next((a for a in p['assets'] if a['id']==ref.get('assetId')),None)
                        if asset and not ref.get('mediaId') and asset.get('mediaId') and shot.get(R.CHOICES,{}).get(asset['id'])!='exclude':
                            ref.update(mediaId=asset['mediaId'],versionId=asset.get('currentVersionId'))
                    if shot.get('promptDoc'):
                        PD.sync(shot,PD.rebind(shot['promptDoc'],shot.get('referenceBindings',[])))
                    shot['assetMatch']=dict(ambiguous=report['ambiguous'],excluded=report['excluded'],unmapped=report['unmapped'],unresolved=report['unresolved'])
            used={i for s in ep.get('shots',[]) for i in s.get('scriptLink',{}).get('fragmentIds',[])}
            if changed:
                old_ids={x['id'] for x in previous_source}
                ep['scriptSyncSummary']=dict(affectedShotIds=list(dict.fromkeys(affected)),
                    addedFragmentIds=[x['id'] for x in source if x['id'] not in old_ids],
                    addedFragments=[x for x in source if x['id'] not in old_ids and x['id'] not in used],
                    unlinkedShotIds=[s['id'] for s in ep.get('shots',[]) if not s.get('scriptLink',{}).get('fragmentIds')])
            elif ep.get('scriptSyncSummary'):
                # Adopting a storyboard or linking a shot can consume the new
                # paragraphs without changing the screenplay text itself.
                summary=ep['scriptSyncSummary']
                added=set(summary.get('addedFragmentIds',[x['id'] for x in summary.get('addedFragments',[])]))
                summary['addedFragmentIds']=[x['id'] for x in source if x['id'] in added]
                current_ids={s['id'] for s in ep.get('shots',[])}
                summary['addedFragments']=[x for x in source if x['id'] in added and x['id'] not in used]
                summary['affectedShotIds']=[i for i in summary.get('affectedShotIds',[]) if i in current_ids]
                summary['unlinkedShotIds']=[s['id'] for s in ep.get('shots',[]) if not s.get('scriptLink',{}).get('fragmentIds')]
            workspace_state.sync_plan(ep)
        current=next((e for e in p['episodes'] if e['id']==p.get('activeEpisodeId')),None)
        if current:p['shots']=copy_json_tree(current['shots'])


def scene_lookup(project, source):
    """Scan each needed fragment once, even when many shots share a preceding scene."""
    index=A.asset_name_index(a for a in project['assets'] if a.get('kind')=='scene')
    positions={item['id']:i for i,item in enumerate(source)}
    contexts=[]

    def attach(shot):
        link=shot['scriptLink']
        ids=link.get('fragmentIds',[])
        first=min((positions[i] for i in ids if i in positions),default=None)
        if first is None:return
        while len(contexts)<=first:
            item=source[len(contexts)]
            matched=R.match_shot(dict(source=item['text']),index)[0]
            contexts.append(item if matched else (contexts[-1] if contexts else None))
        scene=contexts[first]
        link['contextFragmentIds']=[scene['id']] if scene and scene['id'] not in ids else []
        shot['sourceContext']=scene['text'] if scene else ''

    return attach
