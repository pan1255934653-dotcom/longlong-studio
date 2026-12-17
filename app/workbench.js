'use strict';
/* A shot is the unit of work. Save-time automation is local and versioned. */
let wbRefreshPending=false,wbPolling=false,wbMutation=null,wbExpandedShot=null,wbExpandedPrompt=null,wbRenderedScope=null,wbRenderedFilter=null,wbPointerPending=0,wbPointerSequence=0;
const wbAdoptErrors=new Map(),wbOpenReviews=new Set(),wbOptimizing=new Set(),wbGenerating=new Set(),wbGenerateErrors=new Map();
const wbMatchingReferences=new Set();
const wbNames={source:'剧本原文',action:'画面与动作',dialogue:'台词',opening:'开场',ending:'结束',framing:'机位',title:'镜头名',prompt:'视频描述',blockingPrompt:'首帧描述',sound:'声音'};
// View preferences and unsent parameters belong to this browser, never to a result.
const wbLocalCache=new Map();
let wbSelectionScope=null,wbSelectedView=null,wbNavigationReturn=null,wbBulkMode=false;
let wbPageReturn=null;
function wbLocalKey(kind,scope){return 'longlong.workbench-ui.'+(session?.user?.id||'local')+'.'+kind+'.'+scope;}
function wbLocalRead(key){
 if(wbLocalCache.has(key))return wbLocalCache.get(key);
 let value=null;try{value=JSON.parse(localStorage.getItem(key)||'null');}catch{}
 if(!value||typeof value!=='object'||Array.isArray(value))value={};
 wbLocalCache.set(key,value);return value;
}
function wbLocalWrite(key,value){wbLocalCache.set(key,value);try{localStorage.setItem(key,JSON.stringify(value));}catch{}}
function wbViewPrefs(){return wbLocalRead(wbLocalKey('view',wbViewScope()));}
function wbSetViewPref(key,value){const prefs=wbViewPrefs();prefs[key]=value;wbLocalWrite(wbLocalKey('view',wbViewScope()),prefs);}
// The list, row and next action share this view of work; stored review issues never
// replace the state of a finished video. Episode tasks have one owner, above the list.
// Job status can change in place. Reuse the index only during a synchronous view update.
let wbJobView=null;
function wbWithJobView(p,draw){
 const previous=wbJobView;
 if(previous?.project===p)return draw();
 wbJobView={project:p,index:null};
 try{return draw();}finally{wbJobView=previous;}
}
function wbJobInScope(p,job,plan){
 return job.projectId===p.id&&job.episodeId===p.activeEpisodeId&&(!job.planId||job.planId===plan)&&!job.assetId&&!job.canvasNodeId&&job.operation!=='prompt_localize';
}
function wbJobIndex(p){
 if(wbJobView?.project===p&&wbJobView.index)return wbJobView.index;
 const plan=episodeOwner(p)?.activePlanId,byShot=new Map(),relations=[];
 for(const job of jobs){
  if(!wbJobInScope(p,job,plan))continue;
  if(job.operation==='asset_relations'){relations.push(job);continue;}
  if(!byShot.has(job.targetId))byShot.set(job.targetId,[]);
  byShot.get(job.targetId).push(job);
 }
 const index={byShot,relations};
 if(wbJobView?.project===p)wbJobView.index=index;
 return index;
}
function wbShotJobs(p,s){
 if(wbJobView?.project===p)return wbJobIndex(p).byShot.get(s.id)||[];
 const plan=episodeOwner(p)?.activePlanId;
 return jobs.filter(j=>j.targetId===s.id&&j.operation!=='asset_relations'&&wbJobInScope(p,j,plan));
}
function wbDisplayedJobs(p,s){return wbJobGroups(s,wbShotJobs(p,s)).active.filter(j=>j.status!=='needs_confirm'&&(typeof productionLegacyResult!=='function'||!productionLegacyResult(j)||jobFidelityCandidate(j)));}
function wbShotWork(p,s){
 const tasks=wbDisplayedJobs(p,s),running=tasks.filter(j=>jobRunningStatus(j.status)),issues=(s.issues||[]).filter(i=>!i.resolved),conflict=wbReviewLabel(s);
 const waiting=tasks.filter(j=>!jobRunningStatus(j.status)&&!(j.status==='done'&&j.autoAdopt&&j.applyStatus!=='needs_review'&&!j.autoAdoptError&&!j.applyError&&!j.error));
 const selected=wbHasSelection(s),phase=selected?'ready':s.candidates.length?'review':'empty';
 return {phase,selected,tasks,running,issues,conflict,attention:!!(conflict||waiting.length),label:selected?'已选用':s.candidates.length?'待选用':running.length?'制作中':waiting.length?'待处理':'待生成'};
}
function wbHasSelection(s){return s.candidates.some(c=>c.id===s.selectedId);}
function wbVisibleShots(p=project(),mode=filter){
 switch(mode){
  case 'all':return p.shots.slice();
  case 'selected':return p.shots.filter(s=>selectedShots.has(s.id));
  case 'ready':return p.shots.filter(wbHasSelection);
  case 'review':return p.shots.filter(s=>s.candidates.length&&!wbHasSelection(s));
  case 'active':
  case 'issues':{
   const match=mode==='active'?s=>wbShotWork(p,s).running.length:s=>wbShotWork(p,s).attention;
   return wbJobView?.project===p?p.shots.filter(match):wbWithJobView(p,()=>p.shots.filter(match));
  }
  default:return [];
 }
}
// A shot that leaves the filter because of what the person just did (用这一版) stays listed and open
// until they move on, so the result and its undo stay in front of them.
let wbStickyShot=null;
function wbListedShots(p=project()){
 const shots=wbVisibleShots(p),cur=currentShot(),prev=wbRenderedFilter;
 if(cur&&cur.id===wbStickyShot&&!shots.includes(cur)&&prev&&prev.scope===wbViewScope()&&prev.mode===filter&&prev.ids.includes(cur.id))return p.shots.filter(s=>s===cur||shots.includes(s));
 return shots;
}
function wbCheckFilterRefresh(){
 if(page!=='board'||!state?.projects?.length||!wbRenderedFilter||wbRenderedFilter.scope!==wbViewScope()||wbRenderedFilter.mode!==filter)return;
 const ids=wbListedShots().map(s=>s.id);
 if(!wbEqual(ids,wbRenderedFilter.ids))wbRefreshPending=true;
}
function wbShotStatusMarkup(p,s){
 const work=wbShotWork(p,s);
 return `<span class="wb-phase ${work.phase}">${work.label}</span>${work.running.length&&work.phase!=='empty'?'<span class="wb-working">制作中</span>':''}`;
}
function wbProgressSummary(p){return `已选 ${p.shots.filter(wbHasSelection).length} / ${p.shots.length}`;}
// An empty filter has nothing to show; it appears as soon as a shot enters it. 全部 and the current one always stay.
function wbFilterShown(p,id){return id==='all'||filter===id||wbVisibleShots(p,id).length>0;}
function wbRefreshProgress(){
 if(page!=='board'||!state)return;
 const p=project();
 return wbWithJobView(p,()=>wbUpdateProgress(p));
}
function wbUpdateProgress(p){
 document.querySelectorAll('[data-wb-shot-progress]').forEach(node=>{const s=p.shots.find(s=>s.id===node.dataset.wbShotProgress);if(s){const html=wbShotStatusMarkup(p,s);if(node.innerHTML!==html)node.innerHTML=html;}});
 document.querySelectorAll('[data-action="wb-filter"]').forEach(node=>{
  const mode=node.dataset.id,total=wbVisibleShots(p,mode).length,count=node.querySelector('span');
  if(count)count.textContent=total;
  node.hidden=mode!=='all'&&filter!==mode&&!total;
 });
 document.querySelectorAll('[data-wb-review-badge]').forEach(node=>{
  const s=p.shots.find(s=>s.id===node.dataset.wbReviewBadge);if(!s)return;
  const html=wbReviewBadge(s);if(node.innerHTML!==html)node.innerHTML=html;node.hidden=!html;
 });
 document.querySelectorAll('[data-wb-empty-preview]').forEach(node=>{
  const s=p.shots.find(s=>s.id===node.dataset.wbEmptyPreview);if(!s)return;
  const busy=wbGenerateBusy(p,s),title=node.querySelector('strong'),text=busy?'正在处理第一版…':'还没有画面';
  if(title.textContent!==text)title.textContent=text;
  node.querySelector('p').hidden=busy;
 });
 document.querySelectorAll('[data-wb-progress-summary]').forEach(node=>node.textContent=wbProgressSummary(p));
 document.querySelectorAll('[data-wb-shot-jump] option').forEach(node=>{const s=p.shots.find(s=>s.id===node.value);if(s){const text=wbShotJumpLabel(p,s);if(node.textContent!==text)node.textContent=text;}});
 document.querySelectorAll('.wb-toolbar .filters').forEach(node=>node.hidden=!wbFiltersShown(p));
}
function wbEnsureSelectionScope(){
 const scope=wbViewScope();if(wbSelectionScope&&wbSelectionScope!==scope){selectedShots.clear();wbBulkMode=false;filter='all';wbSelectedView=null;wbNavigationReturn=null;wbExpandedPrompt=null;wbExpandedShot=null;}
 wbSelectionScope=scope;const ids=new Set(project().shots.map(s=>s.id));for(const id of selectedShots)if(!ids.has(id))selectedShots.delete(id);
 if(filter==='selected'&&!selectedShots.size){filter=wbSelectedView?.filter||'all';wbSelectedView=null;}
}
const wbFilterNames={all:'全部',review:'待选用',ready:'已选用',active:'制作中',issues:'待处理',selected:'所选'};
function wbScrollRoot(){return document.scrollingElement||document.documentElement||$('main');}
function wbRememberView(){return {filter,shotId,candidateId,scrollTop:wbScrollRoot()?.scrollTop||0};}
function wbReturnView(view){if(!view)return;filter=view.filter;shotId=view.shotId;candidateId=view.candidateId;wbPreviewObserved.delete(wbPreviewKey(project(),{id:shotId}));render();if(wbScrollRoot())wbScrollRoot().scrollTop=view.scrollTop;}
actions['wb-filter']=el=>{filter=el.dataset.id;wbStickyShot=null;wbSelectedView=null;wbNavigationReturn=null;render();};
actions['wb-view-selected']=()=>{if(filter==='selected'){const back=wbSelectedView;wbSelectedView=null;wbReturnView(back);}else{wbSelectedView=wbRememberView();filter='selected';render();}};
document.addEventListener('click',e=>{const b=e.target.closest?.('.wb-candidates [data-row-action="use-candidate"]');if(b&&e.detail>1){e.preventDefault();e.stopImmediatePropagation();}},true);
document.addEventListener('pointerout',e=>{const b=e.target.closest?.('.button.is-selected');if(b&&!b.contains(e.relatedTarget))b.dataset.armed='';});
actions['wb-clear-selection']=()=>{const back=filter==='selected'?wbSelectedView:null;selectedShots.clear();wbSelectedView=null;if(back)wbReturnView(back);else render();};
actions['wb-toggle-bulk']=()=>{wbBulkMode=!(wbBulkMode||selectedShots.size);if(!wbBulkMode)actions['wb-clear-selection']();else render();};
actions['wb-return-list']=()=>{const back=wbNavigationReturn;wbNavigationReturn=null;wbReturnView(back);};
function wbCapturePageReturn(next){
 if(page==='board'&&next!=='board')wbPageReturn={scope:wbViewScope(),view:wbRememberView()};
 const p=state&&project(),scope=p&&JSON.stringify([p.id,p.activeEpisodeId,episodeOwner(p)?.activePlanId||'']);
 return next==='board'&&wbPageReturn?.scope===scope&&shotId===wbPageReturn.view.shotId&&candidateId===wbPageReturn.view.candidateId&&filter===wbPageReturn.view.filter?wbPageReturn.view:null;
}
function wbRestorePageReturn(next,back){
 if(next==='board')wbResumeVideoRatio();
 if(back&&wbScrollRoot())wbScrollRoot().scrollTop=back.scrollTop;
}
// The list keeps the current shot in view; the page itself does not jump.
actions['wb-step-shot']=el=>{
 const list=wbListedShots(),i=list.findIndex(s=>s.id===currentShot()?.id),next=list[i+Number(el.dataset.dir)];
 if(next&&wbActivateShot(next.id))wbRevealListItem(next.id);
};
function wbRevealListItem(id){const item=document.querySelector?.('[data-wb-list-item="'+id+'"]');item?.scrollIntoView?.({block:'nearest'});}
actions['wb-next-shot']=el=>{
 const p=project(),index=p.shots.findIndex(s=>s.id===el.dataset.shot);if(index<0)return;
 const listed=wbVisibleShots(p),after=listed.find(s=>p.shots.indexOf(s)>index);
 const next=after||p.shots[index+1];if(!next){wbActivateShot(el.dataset.shot,false);return navigate('export');}
 if(!listed.includes(next)){wbNavigationReturn=wbRememberView();filter='all';}
 wbActivateShot(next.id,false);render();
 wbRevealListItem(next.id);$('.prompt-editable')?.focus?.({preventScroll:true});
};
function wbDraftKey(p,targets,options,route){
 return wbLocalKey('parameters',JSON.stringify([p.id,p.activeEpisodeId,episodeOwner(p)?.activePlanId||'',options.kind||'video',options.episodeGenerate?'episode':options.batchGenerate?'batch':'shot',targets.map(s=>s.id).sort(),route.providerId||'',route.workflowId||'']));
}
function wbDraftContextKey(ctx){if(!ctx?.inline||!ctx.quickGenerate)return null;return ctx.wbDraftKey||null;}
// Episode-wide picks (model, resolution) belong to the episode and route, not to one storyboard plan: adopting a new
// split creates a new plan and must keep what the person chose.
function wbEpisodeParametersKey(p,route){return wbLocalKey('episode-parameters',JSON.stringify([p.id,p.activeEpisodeId,route.providerId||'',route.workflowId||'']));}
function wbGenerationDraft(p,targets,options,route){
 const draft=wbLocalRead(wbDraftKey(p,targets,options,route)),fields={...draft.fields};
 if((options.kind||'video')==='video'){
  const shared=wbLocalRead(wbEpisodeParametersKey(p,route));
  for(const [name,field] of Object.entries(shared.fields||{}))if((draft.episodeRevision||0)<(shared.fieldRevisions?.[name]||0))fields[name]=field;
 }
 return {...draft,fields};
}
function wbSaveGenerationDraft(ctx=generationContext){
 const key=wbDraftContextKey(ctx);if(!key||!generationContextLive(ctx)||ctx.workflowLoading||ctx.workflowError)return;
 const fields={};for(const el of ctx.form.elements||[]){if(!el.name||el.disabled||['kind','operation','scope','providerId','workflowId','ratio'].includes(el.name)||['submit','button','file'].includes(el.type))continue;fields[el.name]=el.type==='checkbox'||el.type==='radio'?{checked:el.checked,value:el.value}:{value:el.value};}
 let episodeRevision=0;
 if((ctx.kind||'video')==='video'){
  const route=ctx.wbDraftRoute||{providerId:ctx.form.querySelector('[name=providerId]')?.value,workflowId:ctx.form.querySelector('[name=workflowId]')?.value},sharedKey=wbEpisodeParametersKey(ctx.p,route),shared=wbLocalRead(sharedKey);
  // Opening/restoring the overall form must not overwrite later single-shot edits.
  // Only fields actually changed here supersede older per-shot and selection drafts.
  const edits=ctx.episodeGenerate?Object.fromEntries(Object.entries(fields).filter(([name,field])=>name!=='prompt'&&(ctx.wbDraftFields?JSON.stringify(field)!==JSON.stringify(ctx.wbDraftFields[name]):ctx.wbDraftTouched?.has(name)))):{};
  if(Object.keys(edits).length){
   shared.revision=(shared.revision||0)+1;shared.fields={...shared.fields,...edits};shared.fieldRevisions={...shared.fieldRevisions};
   for(const name of Object.keys(edits))shared.fieldRevisions[name]=shared.revision;
   wbLocalWrite(sharedKey,shared);
  }
  episodeRevision=shared.revision||0;
 }
 ctx.wbDraftFields=fields;wbLocalWrite(key,{fields,episodeRevision});wbRefreshNextSettings();
}
function wbPrepareGenerationRouteChange(ctx){
 if(!wbDraftContextKey(ctx)||!generationContextLive(ctx))return false;
 wbSaveGenerationDraft(ctx);ctx.wbDraftKey=null;ctx.wbDraftFields=null;ctx.wbDraftTouched=new Set();
 // Static overrides belong to the old route too; workflow controls are rebuilt below.
 for(const el of ctx.form.elements||[])if(['model','duration','resolution','prompt','parameters'].includes(el.name))el.value=el.defaultValue??(el.name==='parameters'?'{}':'');
 return true;
}
function wbRestoreGenerationDraft(ctx){
 const route={providerId:ctx.form.querySelector('[name=providerId]')?.value,workflowId:ctx.form.querySelector('[name=workflowId]')?.value},key=wbDraftKey(ctx.p,ctx.targets,ctx,route);
 ctx.wbDraftKey=key;ctx.wbDraftRoute=route;ctx.wbDraftFields=null;ctx.wbDraftTouched=new Set();const touched=ctx.wbDraftTouched,ready=ctx.workflowReady;
 return Promise.resolve(ready).then(()=>{
  if(!generationContextLive(ctx)||ctx.wbDraftKey!==key||ctx.wbDraftTouched!==touched)return;
  const fields=wbGenerationDraft(ctx.p,ctx.targets,ctx,route).fields;
  for(const el of ctx.form.elements||[]){const saved=fields[el.name];if(!saved||el.disabled||touched.has(el.name)||['kind','operation','scope','providerId','workflowId','ratio'].includes(el.name)||typeof saved.value!=='string')continue;
   if(el.tagName==='SELECT'&&![...el.options].some(o=>o.value===saved.value))continue;
   if(el.type==='checkbox'||el.type==='radio')el.checked=!!saved.checked;else el.value=saved.value;
  }
  wbSaveGenerationDraft(ctx);syncWorkbenchGenerationSummary(ctx);wbPositionGeneration(ctx);
 });
}
function wbReadVideoRatio(p){
 const pref=videoRatioPreference(p);
 if(pref.owner&&!pref.pending)resolveVideoRatio(p,undefined,{readOnly:true}).catch(()=>{pref.loadFailed=true;wbRefreshNextSettings();});
}
function wbResumeVideoRatio(){
 if(page!=='board'||document.hidden||!state||!project()?.shots.length)return;
 if(session.user)wbReadVideoRatio(project());else wbRefreshNextSettings();
}
window.addEventListener('focus',wbResumeVideoRatio);
document.addEventListener('visibilitychange',wbResumeVideoRatio);
function wbVideoRatioLabel(p){
 const pref=videoRatioPreference(p);
 if(pref.owner&&pref.value===undefined&&!pref.loadFailed){wbReadVideoRatio(p);return '正在读取画幅';}
 return pref.value||(pref.loadFailed?'画幅读取失败':defaultVideoRatio(p));
}
function wbNextSettings(p,s){
 const route=storyboardSelection(p),fields=wbGenerationDraft(p,[s],{kind:'video'},route).fields,value=name=>fields[name]?.value;
 const duration=value('gen-wf-duration')||value('duration'),quality=videoResolutionSummary(route.c,{videoQuality:value('gen-wf-videoQuality'),resolution:value('gen-wf-resolution')||value('resolution'),size:value('gen-wf-size')}).text;
 return [wbVideoRatioLabel(p),(duration||s.duration)+' 秒',quality||'默认画质',...(value('prompt')?.trim()?['使用另设提示词']:[])].join(' · ');
}
function wbRefreshNextSettings(){
 if(page!=='board'||!state)return;
 const p=project();
 document.querySelectorAll('[data-wb-video-ratio]').forEach(node=>node.textContent=wbVideoRatioLabel(p));
 document.querySelectorAll('[data-wb-next-settings]').forEach(node=>{const s=p.shots.find(s=>s.id===node.dataset.wbNextSettings);if(s)node.textContent=wbNextSettings(p,s);});
}
function wbCandidateMetadata(s,c){
 if(!c)return '';const m=getMedia(c.mediaId),request=c.requestSnapshot||{},params=request.parameters||{},snap=c.inputSnapshot||{};
 const actual=[Number.isFinite(m?.duration)?m.duration+' 秒':null,m?.width&&m?.height?m.width+' × '+m.height:null].filter(Boolean);
 const sent=[params.ratio,params.duration?params.duration+' 秒':null,(params.resolution||params.size||params.videoQuality||request.videoOutput)?videoRequestResolution(request):null].filter(Boolean);
 return `<details class="wb-result-details"><summary>第 ${s.candidates.indexOf(c)+1} 版${c.id===s.selectedId?' · 已选用':''}${actual.length?' · '+esc(actual.join(' · ')):''} · 生成记录</summary>${sent.length?`<p>提交参数：${esc(sent.join(' · '))}</p>`:''}${request.prompt||snap.prompt?`<pre>${esc(request.prompt||snap.prompt)}</pre>`:''}${m?`<button class="text-button" data-action="media-meta" data-id="${esc(m.id)}">查看素材规格</button>`:''}</details>`;
}
function wbPositionGeneration(ctx=generationContext){
 if(!ctx?.quickGenerate||ctx.kind!=='video'||ctx.batchGenerate||!generationContextLive(ctx)||ctx.dialog.hidden)return;
 const anchor=ctx.dialog.closest?.('.wb-generation-anchor');if(!anchor?.getBoundingClientRect)return;
 ctx.dialog.style.removeProperty('max-height');ctx.dialog.style.removeProperty('top');ctx.dialog.style.removeProperty('bottom');
 if(window.innerWidth<=640)return;
 const r=anchor.getBoundingClientRect(),chrome=document.querySelector('.wb-sticky-chrome')?.getBoundingClientRect().bottom||0,above=Math.max(0,r.top-chrome-12),below=window.innerHeight-r.bottom-16;
 ctx.dialog.style.maxHeight=Math.max(120,Math.min(500,Math.max(above,below)))+'px';
 if(below>above){ctx.dialog.style.top='calc(100% + 8px)';ctx.dialog.style.bottom='auto';}
}
for(const type of ['input','change'])document.addEventListener(type,e=>{const ctx=generationContext;if(ctx?.form&&e.target.form===ctx.form&&!['providerId','workflowId','kind'].includes(e.target.name)){ctx.wbDraftTouched?.add(e.target.name);wbSaveGenerationDraft(ctx);syncWorkbenchGenerationSummary(ctx);}});
function wbSelectVisible(checked){for(const s of wbListedShots())checked?selectedShots.add(s.id):selectedShots.delete(s.id);render();}
document.addEventListener('change',e=>{if(e.target.matches('[data-wb-select-visible]'))wbSelectVisible(e.target.checked);});
document.addEventListener('toggle',e=>{if(e.target.matches?.('[data-wb-content]'))wbSetViewPref('content:'+e.target.dataset.wbContent,e.target.open);if(e.target.matches?.('[data-wb-service]'))wbSetViewPref('serviceOpen',e.target.open);},true);
window.addEventListener('resize',()=>wbPositionGeneration());
document.addEventListener('scroll',event=>{if(!generationContext?.dialog?.contains?.(event.target))wbPositionGeneration();},true);
function wbEqual(a,b){
 if(a===b)return true;
 if(!a||!b||typeof a!=='object'||typeof b!=='object'||Array.isArray(a)!==Array.isArray(b))return false;
 if(Array.isArray(a))return a.length===b.length&&a.every((value,i)=>wbEqual(value??null,b[i]??null));
 const keys=Object.keys(a).filter(key=>a[key]!==undefined),other=Object.keys(b).filter(key=>b[key]!==undefined);
 return keys.length===other.length&&keys.every(key=>Object.prototype.hasOwnProperty.call(b,key)&&wbEqual(a[key],b[key]));
}
function rebaseWorkbench(local,base,remote,field){
  if(Array.isArray(local)&&Array.isArray(base)&&Array.isArray(remote)&&[...local,...base,...remote].every(x=>x&&typeof x==='object'&&(x.id||x.id===0))){
    const b=new Map(base.map(x=>[x.id,x])),r=new Map(remote.map(x=>[x.id,x])),l=new Map(local.map(x=>[x.id,x]));
    if(b.size!==base.length||r.size!==remote.length||l.size!==local.length){
      try{return mergeWorkspaceValue(local,base,remote,field);}
      catch{const err=Error('同一条历史记录存在不同修改，请先下载本地改动。');err.status=409;throw err;}
    }
    const order=wbEqual(local.map(x=>x.id),base.map(x=>x.id))?remote.map(x=>x.id):[...local.map(x=>x.id),...remote.filter(x=>!b.has(x.id)&&!l.has(x.id)).map(x=>x.id)];
    // A record removed on either side stays removed; only new local records
    // may survive without a remote counterpart.
    return order.filter(id=>(l.has(id)||!b.has(id))&&(r.has(id)||!b.has(id))).map(id=>!l.has(id)?clone(r.get(id)):!r.has(id)?l.get(id):rebaseWorkbench(l.get(id),b.get(id)||{},r.get(id)));
  }
  if(local&&base&&remote&&typeof local==='object'&&typeof base==='object'&&typeof remote==='object'&&!Array.isArray(local)&&!Array.isArray(base)&&!Array.isArray(remote)){
    for(const key of new Set([...Object.keys(base),...Object.keys(remote)])){
      if(!(key in remote)){if(wbEqual(local[key],base[key]))delete local[key];}
      else if(!(key in local)&&key in base)continue;
      else local[key]=rebaseWorkbench(local[key],base[key],remote[key],key);
    }
    return local;
  }
  return wbEqual(local,base)?(remote===undefined?undefined:clone(remote)):local;
}
// A save may race a background writer. Preserve its version, but do not replace
// a manuscript whose inputs the user has changed locally since that revision.
function protectConcurrentPrompts(local,base,remote,contextChanged=false){
 if(!local||!base||!remote||typeof local!=='object'||typeof base!=='object'||typeof remote!=='object')return;
 if(Array.isArray(local)&&Array.isArray(base)&&Array.isArray(remote)){
  const before=new Map(base.filter(x=>x?.id).map(x=>[x.id,x])),current=new Map(local.filter(x=>x?.id).map(x=>[x.id,x]));
  for(const value of remote)if(value?.id)protectConcurrentPrompts(current.get(value.id),before.get(value.id),value,contextChanged);
  return;
 }
 contextChanged||=['style','ratio','storyMemory','assets'].some(k=>!wbEqual(local[k],base[k]));
 const scriptChanged=!wbEqual(local.script,base.script);
 const inputs=['title','source','action','dialogue','opening','ending','framing','duration','prompt','promptDoc','referenceBindings','referenceIds','assetOverrides','referenceBindingDecisions','keyActions','cutReason','sound','function','shotType','insertFor','insertAt','generationDuration','sourceId','promptParams','splitPlan','internalShots','scene','timeLayer','transition','cast','propsText','staging','visualStyle','performance','emotion','storyboardText','referenceAlignment','assetRelations'];
 if(Array.isArray(remote.promptVersions)&&(contextChanged||scriptChanged||inputs.some(k=>!wbEqual(local[k],base[k])))){
  const prior=new Set((base.promptVersions||[]).map(v=>v.id));
  const added=remote.promptVersions.filter(v=>v.jobId&&!prior.has(v.id)&&!v.needsChoice);
  if(added.some(v=>(v.prompt||v.text)===remote.prompt)&&remote.promptOrigin==='generated'){
   for(const v of added)v.needsChoice=true;
   for(const key of ['prompt','promptDoc','promptOrigin','promptParams','splitPlan','referenceBindings','referenceIds','referenceBindingDecisions','_generatedFields']){
    if(key in base)remote[key]=clone(base[key]);else delete remote[key];
   }
  }
 }
 for(const key of Object.keys(remote))protectConcurrentPrompts(local[key],base[key],remote[key],contextChanged||scriptChanged&&key!=='episodes');
}
// Keep inserted records in their chosen gap while applying a peer's reorder.
function mergeWorkspaceOrder(base,local,remote){
  const shared=[...base.keys()].filter(id=>local.has(id)&&remote.has(id));
  const anchors=new Set(shared);
  const localOrder=[...local.keys()].filter(id=>anchors.has(id));
  const remoteOrder=[...remote.keys()].filter(id=>anchors.has(id));
  const localMoved=!wbEqual(localOrder,shared);
  if(localMoved&&!wbEqual(remoteOrder,shared)&&!wbEqual(localOrder,remoteOrder))throw Error('concurrent order');
  const spine=localMoved?localOrder:remoteOrder;
  const positions=new Map(spine.map((id,i)=>[id,i]));
  const gaps=Array.from({length:spine.length+1},()=>[]);
  const placed=new Map();
  function place(items){
    let previous,run=[];
    function flush(next){
      if(!run.length)return;
      // Leading and trailing insertions stay at the corresponding end.
      const gap=previous===undefined?0:next===undefined?spine.length:positions.get(next);
      if(previous!==undefined&&next!==undefined&&positions.get(previous)+1!==gap)throw Error('concurrent insertion');
      for(const id of run){
        if(placed.has(id)&&placed.get(id)!==gap)throw Error('concurrent insertion');
        placed.set(id,gap);
      }
      const existing=gaps[gap];
      if(!existing.length)gaps[gap]=run;
      else if(!wbEqual(existing,run)){
        if(run.some(id=>existing.includes(id)))throw Error('concurrent insertion');
        gaps[gap]=[...existing,...run];
      }
      run=[];
    }
    for(const id of items.keys()){
      if(anchors.has(id)){flush(id);previous=id;}
      else if(!base.has(id))run.push(id);
    }
    flush();
  }
  place(remote);place(local);
  return spine.flatMap((id,i)=>[...gaps[i],id]).concat(gaps[spine.length]);
}
function mergeWorkspaceValue(l,b,r,field){
  const copy=value=>value===undefined?undefined:clone(value);
  if(wbEqual(l,b))return copy(r);
  if(wbEqual(r,b)||wbEqual(l,r))return copy(l);
  if(Array.isArray(l)&&Array.isArray(b)&&Array.isArray(r)&&[...l,...b,...r].every(x=>x&&typeof x==='object'&&(x.id||x.id===0))){
   const bm=new Map(b.map(x=>[x.id,x])),lm=new Map(l.map(x=>[x.id,x])),rm=new Map(r.map(x=>[x.id,x]));
   if(bm.size!==b.length||lm.size!==l.length||rm.size!==r.length){
    // Some old review lists repeat IDs. Merge resolutions in their original rows
    // and append distinct new notes. Ambiguous changes must keep the local draft.
    const original=({resolved,...note})=>note;
    if(field!=='issues'||![l,r].every(list=>list.length>=b.length&&b.every((row,i)=>wbEqual(original(row),original(list[i])))&&
       list.slice(b.length).every(row=>!bm.has(row.id))))throw Error('ambiguous repeated IDs');
    return b.map((row,i)=>mergeWorkspaceValue(l[i],row,r[i])).concat(mergeWorkspaceValue(l.slice(b.length),[],r.slice(b.length)));
   }
   const records=new Map();
   for(const id of new Set([...bm.keys(),...lm.keys(),...rm.keys()])){
    const value=mergeWorkspaceValue(lm.get(id),bm.get(id),rm.get(id));
    if(value!==undefined)records.set(id,value);
   }
   return mergeWorkspaceOrder(bm,lm,rm).map(id=>records.get(id));
  }
  if(l&&b&&r&&typeof l==='object'&&typeof b==='object'&&typeof r==='object'&&![l,b,r].some(Array.isArray)){
   const result={};for(const key of new Set([...Object.keys(l),...Object.keys(b),...Object.keys(r)])){const value=mergeWorkspaceValue(l[key],b[key],r[key],key);if(value!==undefined)result[key]=value;}return result;
  }
  throw Error('concurrent edit');
 }
function reviewDestinationChanged(local,base,remote){
 for(const project of local.projects||[]){
  const before=base.projects.find(p=>p.id===project.id),after=remote.projects.find(p=>p.id===project.id);
  if(!before)continue;
  const episode=project.activeEpisodeId;
  const scope=p=>p?.episodes?.find(e=>e.id===episode);
  const plan=e=>e?.activePlanId||episode+'-plan';
  const oldShots=new Map((before.shots||[]).map(s=>[s.id,s]));
  const newShots=new Map((after?.shots||[]).map(s=>[s.id,s]));
  for(const shot of project.shots||[]){
   const old=oldShots.get(shot.id),notes=shot.issues||[];
   if(wbEqual(notes,old?.issues||[]))continue;
   if(!after||after.activeEpisodeId!==episode||plan(scope(project))!==plan(scope(after)))return true;
   if(!old)continue;
   const current=newShots.get(shot.id);
   if(!current)return true;
   const liveCandidates=new Set((current.candidates||[]).map(c=>c.id));
   for(const c of old.candidates||[]){
    if(liveCandidates.has(c.id))continue;
    const forCandidate=rows=>rows.filter(i=>i.candidateId===c.id);
    if(!wbEqual(forCandidate(notes),forCandidate(old.issues||[])))return true;
   }
  }
 }
 return false;
}
// Shot IDs survive plan revisions, so a result added from free generation must not follow them into another plan.
function freeResultDestinationChanged(local,base,remote){
 const shots=(p,e)=>(e&&(e.id===p.activeEpisodeId?p.shots:e.shots))||[];
 return (local.projects||[]).some(project=>{
  const before=base.projects.find(p=>p.id===project.id),after=remote.projects.find(p=>p.id===project.id);
  return !!before&&(project.episodes||[]).some(episode=>{
   const same=p=>p?.episodes?.find(e=>e.id===episode.id),plan=e=>e?.activePlanId||episode.id+'-plan';
   if(same(after)&&plan(same(after))===plan(episode))return false;
   const old=new Set(shots(before,same(before)).flatMap(s=>(s.candidates||[]).map(c=>c.id)));
   return shots(project,episode).some(s=>(s.candidates||[]).some(c=>c.inputSnapshot?.provenance==='自由生成'&&!old.has(c.id)));
  });
 });
}
// A shot's sound belongs to the plan it was set in; the same shot ID can exist in another plan.
// Any sound change in any episode stops the merge when that episode's plan changed or went away meanwhile.
function audioBindingDestinationChanged(local,base,remote){
 const shots=(p,e)=>(e&&(e.id===p.activeEpisodeId?p.shots:e.shots))||[];
 const sound=s=>JSON.stringify([s?.edit?.audioSource||'original',s?.edit?.audioMediaId||null,s?.edit?.audioOffset||0,s?.audioMediaId||null,!!s?.muteOriginal]);
 return (local.projects||[]).some(project=>{
  const before=base.projects.find(p=>p.id===project.id),after=remote.projects.find(p=>p.id===project.id);
  return !!before&&(project.episodes||[]).some(episode=>{
   const same=p=>p?.episodes?.find(e=>e.id===episode.id),plan=e=>e?.activePlanId||episode.id+'-plan';
   if(same(after)&&plan(same(after))===plan(episode))return false;
   const old=new Map(shots(before,same(before)).map(s=>[s.id,s]));
   return shots(project,episode).some(s=>old.has(s.id)&&sound(s)!==sound(old.get(s.id)));
  });
 });
}
// A reference image set from free generation belongs to the episode it was picked in. Stop if a colleague removed that episode.
function freeReferenceEpisodeRemoved(local,base,remote){
 return (local.projects||[]).some(project=>{
  const before=base.projects.find(p=>p.id===project.id),after=remote.projects.find(p=>p.id===project.id);
  return !!before&&!!after&&(before.episodes||[]).some(({id})=>!after.episodes?.some(e=>e.id===id)&&(project.assets||[]).some(asset=>{
   const old=before.assets?.find(a=>a.id===asset.id);
   // The episode's own look names its episode; the shared first image was written while that episode was open.
   return [[asset.episodeLooks?.[id],old?.episodeLooks?.[id]],...(project.activeEpisodeId===id?[[asset,old]]:[])].some(([record,was])=>
    !!record&&record.currentVersionId!==was?.currentVersionId&&!!record.versions?.some(v=>v.id===record.currentVersionId&&v.name==='自由生成'));
  }));
 });
}
function mergeWorkspaceSave(local,base,remote){
 const incoming=clone(remote),baseline=clone(base);
 preserveLocalWorkspaceNavigation(local,baseline);preserveLocalWorkspaceNavigation(local,incoming);
 // A newly created story cannot be selected in the peer's snapshot yet.
 if(local?.projects?.some(p=>p.id===local.activeProjectId)&&!baseline.projects.some(p=>p.id===local.activeProjectId)){
  incoming.activeProjectId=local.activeProjectId;
 }
 protectConcurrentPrompts(local,baseline,incoming);
 if(reviewDestinationChanged(local,baseline,incoming)||freeResultDestinationChanged(local,baseline,incoming)||freeReferenceEpisodeRemoved(local,baseline,incoming)||audioBindingDestinationChanged(local,baseline,incoming))return null;
 try{return mergeWorkspaceValue(local,baseline,incoming);}catch{return null;}
}
function wbEditing(){const active=document.activeElement;return !active?.closest?.('[hidden]')&&!!active?.closest('input,textarea,select,.select-menu,[contenteditable="true"],#wb-generation,#production-generation');}
function flushWorkbenchRefresh(){
  if(!wbRefreshPending)return;
  // Blur fires between pointerdown and click. Replacing the button in that gap
  // loses the user's click when a generation has just completed in the background.
  if(wbPointerPending)return;
  if(wbEditing()||$('#dialog')?.open||$('#production-generation')?.open){wbRefreshCandidates();return;}
  wbRefreshPending=false;render();
}
document.addEventListener('pointerdown',e=>{if(page==='board'&&e.target.closest('button,summary,a,input,select'))wbPointerPending=++wbPointerSequence;},true);
document.addEventListener('click',()=>{if(wbPointerPending){wbPointerPending=0;setTimeout(flushWorkbenchRefresh,0);}},true);
for(const event of ['pointerup','pointercancel'])document.addEventListener(event,()=>{const token=wbPointerPending;if(token)setTimeout(()=>{if(wbPointerPending===token){wbPointerPending=0;flushWorkbenchRefresh();}},150);},true);
function preserveLocalWorkspaceNavigation(local,remote){
  if(!local?.projects?.length||!Array.isArray(remote?.projects))return remote;
  if(remote.projects.some(project=>project.id===local.activeProjectId))remote.activeProjectId=local.activeProjectId;
  for(const project of remote.projects){
    const current=local.projects.find(item=>item.id===project.id);
    const episode=project.episodes?.find(item=>item.id===current?.activeEpisodeId);
    if(episode&&project.activeEpisodeId!==episode.id)Object.assign(project,{activeEpisodeId:episode.id,episode:episode.name,script:episode.script||'',scriptRevisions:clone(episode.scriptRevisions||[]),shots:clone(episode.shots||[])});
  }
  return remote;
}
function acceptWorkbenchSave(snapshot,remote,submitted=snapshot){
  const lateEdits=submitted!==snapshot&&!wbEqual(state,snapshot);
  if(lateEdits){
    const merged=mergeWorkspaceSave(state,snapshot,submitted);
    if(!merged)return false; // Preserve the live draft, including records a peer removed.
    // Apply the safe merge in place so the editor keeps its live shot objects.
    rebaseWorkbench(state,state,merged);
    snapshot=submitted;
  }
  if(!wbEqual(snapshot,remote)){
    snapshot=clone(snapshot);preserveLocalWorkspaceNavigation(state,snapshot);
    preserveLocalWorkspaceNavigation(state,remote);
    protectConcurrentPrompts(state,snapshot,remote);
    rebaseWorkbench(state,snapshot,remote);
  }else if(!lateEdits)return;
  wbRefreshPending=true;
  flushWorkbenchRefresh();
}
function wbReviewKey(s){const p=project();return JSON.stringify([p.id,p.activeEpisodeId,episodeOwner(p)?.activePlanId||'',s.id]);}
function wbPendingChoices(s){return Object.entries(s.scriptSync?.pending||{}).filter(([,v])=>!v.dependsOn);}
function wbSourceChoice(s){const sync=s.scriptSync;return !!(sync&&!sync.removed&&(sync.unresolved??(sync.needsReview&&!Object.keys(sync.pending||{}).length&&!sync.updated?.length))||s.stale&&/旧稿/.test(s.staleReason||''));}
function wbVersionReferencesDiffer(s,v){return v.referenceBindings!==undefined&&(!wbEqual((s.referenceBindings||[]).map(PromptModel.ref),v.referenceBindings.map(PromptModel.ref))||!wbEqual(s.referenceBindingDecisions||{},v.referenceBindingDecisions||{}));}
function wbPendingGenerations(s){return ['prompt','blockingPrompt'].flatMap(key=>(s[key+'Versions']||[]).filter(v=>v.needsChoice&&(s[key]!== (v.prompt||v.text)||key==='prompt'&&wbVersionReferencesDiffer(s,v))).map(v=>({key,version:v})));}
function wbReviewLabel(s){
 const sync=s.scriptSync,n=wbPendingChoices(s).length+wbPendingGenerations(s).length+(s.internalShots||[]).filter(r=>r.scriptSync?.needsReview).length,ambiguous=s.assetMatch?.ambiguous?.length||0;
 if(n)return `${n} 项内容冲突`;
 if(sync?.removed)return '原文已删除';
 if(wbSourceChoice(s))return '剧本改写';
 if(ambiguous)return `${ambiguous} 个名称需选择`;
 return '';
}
function wbReviewBadge(s){const label=wbReviewLabel(s);return label?`<button class="wb-review-badge" data-action="wb-toggle-review" data-shot="${s.id}" aria-expanded="${wbOpenReviews.has(wbReviewKey(s))}" aria-controls="wb-review-${s.id}">${esc(label)} <span>${wbOpenReviews.has(wbReviewKey(s))?'收起':'处理'}</span></button>`:'';}
function wbSourceNotice(s){
 if(!wbReviewLabel(s)||!wbOpenReviews.has(wbReviewKey(s)))return '';
 const sync=s.scriptSync,pending=wbPendingChoices(s),action=(name,extra='')=>`data-action="${name}" data-shot="${s.id}" ${extra}`;
 const sourceChoice=sync?.removed||wbSourceChoice(s);
 return `<section class="wb-sync" id="wb-review-${s.id}" aria-label="${esc(s.title)}的冲突处理"><div class="section-title"><strong>${esc(s.title)} · 需要选择</strong><button class="text-button" ${action('wb-toggle-review')}>收起</button></div>${sync&&(pending.length||sourceChoice)?`<p class="wb-review-reason">${sync.removed?'原文已删除，请选择保留本镜或移入回收站。':pending.length?'剧本与手动修改的内容不同。选择后自动保存，无需再次确认。':'剧本已改写，无法直接推断本镜的新设计。'}</p><div class="wb-diff"><div><small>修改前的剧本</small><p>${esc(sync.sourceBefore)}</p></div><div><small>当前剧本</small><p>${esc(sync.sourceAfter||'原段落已删除')}</p></div></div>${pending.map(([key,value])=>`<div class="wb-conflict"><strong>${esc(wbNames[key]||key)} · 请选择保留哪一版</strong><div class="wb-diff"><div><small>你的当前内容</small><p>${esc(s[key])}</p><button class="button subtle small" ${action('wb-keep-field',`data-key="${key}"`)}>保留我的修改</button></div><div><small>根据剧本更新</small><p>${esc(value.after)}</p><button class="button subtle small" ${action('wb-accept-field',`data-key="${key}"`)}>采用剧本内容</button></div></div></div>`).join('')}`:sourceChoice?`<p class="wb-review-reason">${esc(s.staleReason)}</p>`:''}${sourceChoice?`<div class="wb-review-footer"><button class="button subtle small" ${action('wb-keep-design')}>${sync?.removed?'保留为独立镜头':'保留当前镜头设计'}</button>${sync?.removed?`<button class="text-button" ${action('wb-recycle-source')}>移入回收站</button>`:`<button class="text-button" ${action('wb-details')}>编辑镜头内容</button>`}</div>`:''}${wbPendingGenerations(s).map(({key,version:v})=>`<div class="wb-conflict"><strong>${key==='prompt'?'视频提示词':'首帧描述'} · 生成期间内容有修改</strong>${key==='prompt'&&s[key]===(v.prompt||v.text)&&wbVersionReferencesDiffer(s,v)?'<p class="hint">正文相同；AI 结果沿用提交时的素材引用，当前引用已有修改。</p>':''}<div class="wb-diff"><div><small>你的当前内容</small><p>${esc(s[key])}</p><button class="button subtle small" ${action('wb-resolve-generation',`data-key="${key}" data-version="${v.id}" data-choice="keep"`)}>保留我的修改</button></div><div><small>AI 新结果</small><p>${esc(v.prompt||v.text)}</p><button class="button subtle small" ${action('wb-resolve-generation',`data-key="${key}" data-version="${v.id}" data-choice="use"`)}>使用 AI 结果</button></div></div></div>`).join('')}${(s.internalShots||[]).some(r=>r.scriptSync?.needsReview)?`<button class="button subtle small" ${action('wb-details')}>打开段内分镜处理原文修改</button>`:''}${(s.assetMatch?.ambiguous||[]).map(x=>`<label class="field wb-conflict"><span>「${esc(x.name)}」对应哪个角色或场景？</span><select data-wb-match="${esc(x.name)}" data-shot="${s.id}" aria-label="选择${esc(x.name)}对应的角色或场景"><option value="">选择对应的角色或场景</option>${x.candidates.map(a=>`<option value="${a.assetId}">${esc(a.name)}</option>`).join('')}</select></label>`).join('')}</section>`;
}
function wbRelationJobFor(j,s,operation){const follows=j.relationFollowups||[j.request?.relationFollowup];return j.operation==='asset_relations'&&follows.some(f=>(operation?f?.operation===operation:true)&&(!f?.shotIds?.length||f.shotIds.includes(s.id)))&&(!j.snapshot?.assetRelations?.requested?.length||j.snapshot.assetRelations.requested.includes(s.id));}
function wbJobs(s){
 const list=jobs.filter(j=>j.projectId===project().id&&j.episodeId===project().activeEpisodeId&&(!j.planId||j.planId===episodeOwner(project())?.activePlanId)&&(j.targetId===s.id||wbRelationJobFor(j,s))&&!j.canvasNodeId&&!j.assetId&&j.operation!=='prompt_localize');
 const record=j=>`<article><span>${esc(wbWritingJobLabel(j))} · ${esc(j.applied?(wbPendingGenerations(s).some(x=>x.version.jobId===j.id)?'有新结果待选择':'已加入本镜'):jobStateLabel(j))}</span>${jobResultActions(j)}${jobRecoveryActions(j)}<button class="text-button" data-action="job-detail" data-id="${j.id}">详情</button>${j.error?`<small class="inline-error">${esc(jobPlainError(j))}</small>`:''}${j.autoAdoptError?`<small class="inline-error">${esc(j.autoAdoptError)}</small>`:''}</article>`;
 const active=list.filter(j=>!j.applied&&!j.discarded&&!j.supersededBy&&j.status!=='cancelled'),history=list.filter(j=>j.applied||j.discarded||j.supersededBy||j.status==='cancelled');
 return list.length?`<div class="wb-jobs" aria-live="polite">${active.map(record).join('')}${history.length?`<details class="wb-job-history"><summary>任务记录 · ${history.length}</summary>${history.slice(0,5).map(record).join('')}</details>`:''}</div>`:'';
}
function wbRefreshJobList(box,s){
 const open=!!box.querySelector('.wb-job-history')?.open;
 box.innerHTML=wbJobs(s);
 const history=box.querySelector('.wb-job-history');if(history)history.open=open;
}
function wbHasPrompt(s){return !!s?.prompt?.trim()&&s.promptOrigin!=='draft';}
function wbCanRestoreBasePrompt(s){return !!s&&(s.prompt!==undefined||!!s.promptDoc)&&s.promptOrigin!=='draft';}
function wbPromptMode(s){return wbHasPrompt(s)?'refine':'generate';}
function wbPromptLabel(s){return wbHasPrompt(s)?'AI 优化':'生成提示词';}
function wbPromptHelp(s){const n=(s.assetMatch?.unmapped||[]).length,u=(s.assetMatch?.unresolved||[]).length;return u?`核对角色和场景 · ${u}`:n?`自动匹配角色和场景 · ${n}`:'自动匹配角色和场景';}
// Something to check about the referenced characters and places stays in view; otherwise it waits in ···.
function wbPromptNeedsHelp(s){return !!((s.assetMatch?.unmapped||[]).length||(s.assetMatch?.unresolved||[]).length);}
function wbPromptOrigin(s){return !wbHasPrompt(s)?'':s.promptOrigin==='generated'?'AI 编写':s.promptOrigin==='imported'?'已导入':'已编辑';}
function wbWritingJobLabel(j){if(j.operation==='asset_relations')return '整理人物与物品关系';return j.operation==='prompt'?({generate:'生成提示词',refine:'AI 优化',regenerate:'重新生成提示词'}[j.request?.promptMode]||'写视频提示词'):textOperationLabel(j.operation);}
function wbJobGroups(s,list){
 const sorted=list.slice().sort((a,b)=>String(b.createdAt||'').localeCompare(String(a.createdAt||''))),older=new Set();
 for(const j of sorted){
  if(j.kind!=='text'||!['prompt','blocking'].includes(j.operation)||j.status!=='done'||j.applied||j.discarded)continue;
  const versions=s[(j.operation==='prompt'?'prompt':'blockingPrompt')+'Versions']||[],created=Date.parse(j.createdAt);
  if(sorted.some(next=>next.operation===j.operation&&next.kind==='text'&&next.projectId===j.projectId&&next.episodeId===j.episodeId&&next.targetId===j.targetId&&(next.planId||'')===(j.planId||'')&&next.applied&&!next.discarded&&next.applyStatus!=='needs_review'&&Date.parse(next.createdAt)>created&&versions.some(v=>v.jobId===next.id&&!v.needsChoice)))older.add(j.id);
 }
 // Interrupted media keeps its recovery action even after the transient toast expires.
 // Once a later result has been saved, earlier failures remain accessible in history.
 const recoverable=j=>(j.kind!=='text'||j.request?.autoApplyPrompt)&&['failed','remote_failed','poll_failed','download_failed','unknown','paused'].includes(j.status)&&!sorted.some(next=>next.kind===j.kind&&next.operation===j.operation&&next.targetId===j.targetId&&next.applied&&String(next.createdAt||'')>String(j.createdAt||''));
 const active=sorted.filter(j=>!j.applied&&!j.discarded&&!j.supersededBy&&j.status!=='cancelled'&&!older.has(j.id)&&(!jobFailureExpired(j)||recoverable(j)));
 return {active,history:sorted.filter(j=>!active.includes(j)),older};
}
function wbPromptPreview(p,s,text){
 const M=globalThis.PromptModel;if(!M)return esc(text.replace(/\n{3,}/g,'\n\n'));
 const d=M.forShot({...p,_mediaTypes:Object.fromEntries(media.map(m=>[m.id,m.mime.split('/')[0]]))},s,text);
 return d.doc.content.map(para=>`<span class="wb-prompt-paragraph">${(para.content||[]).map(n=>{
  if(n.type==='text')return esc(n.text);if(n.type==='hardBreak')return '<br>';
  const r=n.attrs.ref,m=getMedia(r.mediaId),name=p.assets.find(a=>a.id===r.assetId)?.name||r.name||n.attrs.label;
  const thumb=m?.mime.startsWith('image/')?`<img src="${esc(mediaURL(m.id))}" alt="" loading="lazy" draggable="false">`:esc(m?.mime.startsWith('audio/')?'音':(name||'图').slice(0,1));
  return `<span class="prompt-asset-chip${m?'':' missing'}" data-binding-id="${esc(r.bindingId)}"><span class="prompt-thumb${m?.mime.startsWith('image/')?'':' prompt-thumb-empty'}">${thumb}</span><span class="prompt-asset-name">${esc(name)}</span></span>`;
 }).join('')||'<br>'}</span>`).join('');
}
function wbPrompt(p,s,active){
 const d=globalThis.PromptModel?.matchingDocument(s),text=d?PromptModel.text(d,PromptModel.readableLabel):(s.prompt??compilePrompt(p,s)),expanded=active&&wbExpandedPrompt===s.id;
 const action=(name,extra='')=>`data-action="wb-row-action" data-row-action="${name}" data-shot="${s.id}" ${extra}`;
 const history=(name,label)=>`<button class="wb-prompt-tool wb-prompt-history" ${action('wb-editor-command',`data-command="${name}"`)} ${globalThis.PromptEditors?.can(p,s,name)?'':'disabled'}>${label}</button>`;
 const matching=wbMatchingReferences.has(wbReviewKey(s)),help=`<button class="wb-prompt-tool" ${action('wb-match-references')} ${matching?'disabled':''}><span data-wb-prompt-help="${s.id}">${matching?'正在匹配…':wbPromptHelp(s)}</span></button>`;
 // Only AI 优化 and 放大 stay in view; everything else waits behind ···.
 const toolbar=`<div class="wb-prompt-toolbar"><span class="wb-prompt-label">提示词 <small class="hint" data-wb-prompt-origin="${s.id}">${wbPromptOrigin(s)}</small></span><span class="wb-prompt-tools-spacer"></span>${help&&wbPromptNeedsHelp(s)?help:''}<button class="wb-prompt-tool" ${action('wb-optimize')} ${wbOptimizeBusy(p,s)?'disabled':''}>${wbOptimizeBusy(p,s)?'处理中…':wbPromptLabel(s)}</button><button class="wb-prompt-tool" data-action="wb-expand-prompt" data-shot="${s.id}" aria-expanded="${expanded}">${expanded?'还原':'放大编辑'}</button><details class="wb-prompt-more wb-menu" data-dismiss-menu><summary aria-label="提示词的更多操作">···</summary><div class="wb-menu-panel"><button class="wb-prompt-tool" ${action('wb-editor-command','data-command="mention"')}>@ 插入角色和场景</button>${wbPromptNeedsHelp(s)?'':help}${history('undo','撤销')}${history('redo','重做')}<button class="wb-prompt-tool wb-optimize-options" ${action('wb-optimize-options')} aria-expanded="false">按要求优化</button><button class="wb-prompt-tool" ${action('wb-restore-base-prompt')} title="恢复为分镜整理出的初始提示词，恢复前的提示词保留在历史里" ${wbCanRestoreBasePrompt(s)?'':'disabled'}>恢复初始提示词</button><button class="wb-prompt-tool" ${action('wb-copy-description')}>复制提示词</button></div></details></div>`;
 return `<div class="wb-prompt-panel">${active?toolbar:''}${active?`<textarea data-field="prompt" aria-label="这一镜的视频提示词">${esc(s.prompt??compilePrompt(p,s))}</textarea>`:`<button class="wb-prompt-preview" data-action="wb-focus-shot" data-shot="${s.id}" aria-label="编辑 ${esc(s.title)} 的视频提示词">${wbPromptPreview(p,s,text)}</button>`}</div>`;
}
function wbBlockingPrompt(p,s){const first=s.internalShots?.[0]||s;return s.blockingPrompt||`${p.style}，${p.ratio}。${first.framing||''}\n${first.opening||''}`;}
function wbShotDetails(p,s,selected){
 const dialogue=shotDialogueText(s),listedDialogue=segmentViews(s).map(r=>r.dialogue||'').filter(Boolean).join('\n');
 const speech=s.internalShots&&dialogue&&dialogue!==listedDialogue?`<details class="wb-advanced"><summary>完整台词</summary><pre>${esc(dialogue)}</pre></details>`:'';
 return `<div class="wb-details wb-fields"><div class="section-title"><h3>${esc(s.title)} · 分镜内容与制作设置</h3><button class="text-button" data-action="wb-details" data-shot="${s.id}">收起</button></div>${renderInternalShots(p,s)}${speech}<div class="two-col">${field('镜头名称','title',s.title)}${s.internalShots?'':`${field('计划时长 / 秒','duration',s.duration,{type:'number'})}${field('画面与动作','action',s.action,{textarea:true,rows:3})}${field('台词','dialogue',s.dialogue,{textarea:true,rows:3})}${field('开场状态','opening',s.opening,{textarea:true,rows:2})}${field('结束状态','ending',s.ending,{textarea:true,rows:2})}${field('机位与景别','framing',s.framing)}`}${field('负责人','owner',s.owner||'')}</div>${wbAudioPanel(s)}<details class="wb-advanced" data-wb-first-frame><summary>首帧图片描述</summary>${field('首帧图片描述','blockingPrompt',wbBlockingPrompt(p,s),{textarea:true,rows:4})}<div class="inline-actions"><button class="button subtle small" data-action="wb-blocking-optimize" ${wbOptimizeBusy(p,s,'blocking')?'disabled':''}>${wbOptimizeBusy(p,s,'blocking')?'优化中…':'AI 优化首帧描述'}</button><button class="text-button" data-action="wb-blocking-options" aria-expanded="false">优化选项</button><button class="text-button" data-action="wb-copy-description" data-kind="image">复制首帧描述</button><button class="button subtle small" data-action="wb-image-generate" ${wbGenerateBusy(p,s,'image')?'disabled':''}>${wbGenerateLabel(p,s,'image')}</button><button class="text-button" data-action="wb-image-options" aria-expanded="false">图片参数</button></div></details><details class="wb-advanced"><summary>更多制作设置</summary>${wbShotType(p,s)}${s.internalShots?'':field('声音安排','sound',s.sound||'',{textarea:true,rows:2})}${field('切镜理由','cutReason',s.cutReason||'')}<label class="field"><span>关键动作（每行一个）</span><textarea data-list-field="keyActions">${esc((s.keyActions||[]).join('\n'))}</textarea></label>${renderPromptExtras(s)}<div class="inline-actions"><button class="text-button" data-action="split-shot">拆分镜头</button><button class="text-button" data-action="copy-shots" data-current="true">复制本镜</button></div></details><details class="wb-source wb-advanced"><summary>剧本来源${s.scriptLink?.fragmentIds?.length?' · 已关联':' · 尚未关联'}</summary><p>${esc(s.source||'未填写')}</p>${s.internalShots?'<p class="hint">来源按段内画面分别关联，可在对应画面编辑原文。</p>':`<label class="field"><span>关联原文段落</span><select data-wb-source><option value="">选择本镜对应段落</option>${(episodeOwner(p)?.scriptFragments||[]).map(f=>`<option value="${f.id}" ${s.scriptLink?.fragmentIds?.length===1&&s.scriptLink.fragmentIds[0]===f.id?'selected':''}>${esc(f.text.slice(0,55))}</option>`).join('')}</select></label>`}<button class="text-button" data-action="nav" data-page="script">编辑本集剧本</button></details><details class="wb-advanced"><summary>提示词历史</summary>${['prompt','blockingPrompt'].map(k=>`<details class="wb-advanced"><summary>${k==='prompt'?'视频':'首帧'}描述历史 · ${(s[k+'Versions']||[]).length}</summary>${(s[k+'Versions']||[]).slice().reverse().map((v,index)=>`<article><small>${esc(v.label||'历史版本')}</small><pre>${esc(v.prompt||v.text||'')}</pre><button class="text-button" data-action="wb-use-version" data-key="${k}" data-index="${s[k+'Versions'].length-1-index}">使用这版</button></article>`).join('')}</details>`).join('')}</details></div>`;
}
function wbShotType(p,s){return `<label class="field"><span>镜头类型</span><select data-shot-type><option value="main" ${s.shotType!=='insert'?'selected':''}>主镜</option><option value="insert" ${s.shotType==='insert'?'selected':''}>插入特写</option></select></label>${s.shotType==='insert'?`<label class="field"><span>所属主镜</span><select data-insert-field="insertFor"><option value="">选择主镜</option>${optionList(p.shots.filter(x=>x.id!==s.id&&x.shotType!=='insert'),s.insertFor,'title')}</select></label><label class="field"><span>主镜内起点 / 秒</span><input type="number" min="0" step="0.1" data-insert-field="insertAt" value="${s.insertAt??0}"></label><label class="field"><span>声音</span><select data-insert-field="muteOriginal"><option value="true" ${s.muteOriginal!==false?'selected':''}>保留主镜原声</option><option value="false" ${s.muteOriginal===false?'selected':''}>加入插入声音</option></select></label>`:''}`;}
const wbPreviewObserved=new Map();
function wbPreviewKey(p,s){return JSON.stringify(['shot',p.id,p.activeEpisodeId||'',episodeOwner(p)?.activePlanId||'',s.id]);}
function wbPreviewCandidate(p,s,active=s.id===currentShot()?.id,keepPreviewId=null){
 const key=wbPreviewKey(p,s);
 const explicit=keepPreviewId||(active&&candidateId!==wbPreviewObserved.get(key)?candidateId:null);
 const selected=generationPreview(key,s.candidates,s.selectedId,explicit);
 if(active){candidateId=selected?.id;wbPreviewObserved.set(key,candidateId);}
 return selected;
}
function wbCandidateState(s){return JSON.stringify([s.candidates.map(c=>[c.id,c.mediaId]),s.selectedId||null]);}
function wbCandidateControls(s,selected){
 const rowAction=(action,extra='')=>`data-action="wb-row-action" data-row-action="${action}" data-shot="${s.id}" ${extra}`;
 const used=!!selected&&s.selectedId===selected.id,last=project().shots.at(-1)?.id===s.id;
 return `${s.candidates.length>1?`<span class="wb-candidate-label">版本</span><div class="wb-candidate-picker" aria-label="切换版本">${s.candidates.map((c,j)=>`<button class="candidate ${c.id===selected?.id?'active':''}" aria-label="看第 ${j+1} 版${s.selectedId===c.id?'，已选用':''}" aria-pressed="${c.id===selected?.id}" ${rowAction('candidate',`data-id="${c.id}"`)}>${j+1}${s.selectedId===c.id?' ✓':''}</button>`).join('')}</div>`:''}${selected?`<button class="button ${used?'subtle is-selected':'primary'} small" aria-pressed="${used}" ${rowAction('use-candidate',`data-id="${selected.id}"`)}>${used?'<span class="when-idle">已选用 ✓</span><span class="when-hover">取消选用</span>':'用这一版'}</button>${used?`<button class="text-button wb-next-shot" data-action="wb-next-shot" data-shot="${s.id}">${last?'去导出 →':'下一镜 →'}</button>`:''}`:''}`;
}
let wbMediaObserver;
function wbObserveVisibleMedia(){
  wbMediaObserver?.disconnect();
  if(page!=='board'||typeof IntersectionObserver==='undefined')return;
  wbMediaObserver||=new IntersectionObserver(entries=>{
    for(const {target,isIntersecting} of entries)if(isIntersecting&&target.isConnected){
      target.preload='metadata';wbMediaObserver.unobserve(target);
    }
  },{rootMargin:'320px'});
  for(const video of document.querySelectorAll('.wb-preview video[preload="none"],.wb-list-thumb video[preload="none"]'))wbMediaObserver.observe(video);
}
function wbPreviewContent(m,active,s,busy){return m?renderMedia(m,{deferVideo:!active}):`<div data-wb-empty-preview="${esc(s.id)}">${icon('studio',24)}<strong>${busy?'正在处理第一版…':'还没有画面'}</strong><p ${busy?'hidden':''}>点下方「生成」出第一版</p></div>`;}
function wbResultItems(s,selected){
 const rowAction=(action,extra='')=>`data-action="wb-row-action" data-row-action="${action}" data-shot="${s.id}" ${extra}`;
 return `${selected?`<button class="text-button" ${rowAction('wb-candidate-record',`data-id="${selected.id}"`)}>这一版用的提示词和参数</button>`:''}<button class="text-button" data-action="production-shot-history" data-shot="${s.id}">这一镜的全部生成记录</button><button class="text-button" ${rowAction('upload-candidate')}>导入视频</button>`;
}
actions['wb-candidate-record']=el=>{
 const s=currentShot(),c=s?.candidates.find(c=>c.id===el.dataset.id);if(!c)return;
 openDialog('第 '+(s.candidates.indexOf(c)+1)+' 版 · 生成记录',`<div class="wb-candidate-meta">${wbCandidateMetadata(s,c)}</div>`,null,()=>{});
 const details=$('#dialog .wb-result-details');if(details)details.open=true;
};
function wbPicture(p,s,selected){
 const m=getMedia(selected?.mediaId);
 return `<section class="wb-picture" data-wb-candidate-state="${esc(wbCandidateState(s))}"><div class="wb-preview ${m?'has-media':''}" data-wb-preview-candidate="${esc(selected?.id||'')}">${wbPreviewContent(m,s.id===currentShot()?.id,s,wbGenerateBusy(p,s))}</div>${wbCandidateFooter(p,s,selected)}${wbRefStrip(p,s)}</section>`;
}
function wbRefBindingId(r){return r.bindingId||PromptModel.ref(r).bindingId;}
function wbShotReferences(p,s){
 const doc=PromptModel.matchingDocument(s),bindings=doc?PromptModel.references(doc):boundRefs(s);
 return bindings.map(r=>{
  const asset=p.assets.find(a=>a.id===r.assetId);
  return {id:wbRefBindingId(r),asset,name:asset?.name||r.name||'',file:getMedia(episodeBinding(p,r).mediaId)};
 }).filter(ref=>ref.asset||ref.name);
}
function wbRefItems(p,s){
 return wbShotReferences(p,s).map(({id,name,file})=>{
  const face=file?.mime?.startsWith('image/')?`<img src="${esc(mediaURL(file.id))}" alt="" loading="lazy" draggable="false">`:esc(name.slice(0,1));
  return `<button class="wb-ref-chip" data-action="wb-open-ref" data-binding-id="${esc(id)}" title="${esc(name)}"><span class="wb-ref-face">${face}</span><span class="wb-ref-name">${esc(name)}</span></button>`;
 }).join('');
}
function wbRefStrip(p,s){
 const items=wbRefItems(p,s);
 return `<div class="wb-ref-strip" data-wb-ref-shot="${esc(s.id)}" aria-label="这一镜用到的角色和场景"${items?'':' hidden'}>${items}</div>`;
}
function wbRefreshRefStrip(p,s){
 const strip=$('[data-wb-ref-shot]');
 if(strip?.dataset.wbRefShot!==s.id)return;
 const items=wbRefItems(p,s);
 if(strip.innerHTML!==items)strip.innerHTML=items;
 strip.hidden=!items;
}
actions['wb-open-ref']=el=>{
 const s=currentShot(),ref=s&&wbShotReferences(project(),s).find(r=>r.id===el.dataset.bindingId);
 if(!ref)return;
 const {asset,name,file}=ref;
 openDialog(name,`<div class="wb-ref-preview">${file?renderMedia(file):'<p class="hint">还没有参考图。</p>'}</div>${asset?`<div class="inline-actions"><button type="button" class="text-button" data-action="wb-open-ref-page" data-id="${esc(asset.id)}">去角色和场景修改</button></div>`:''}`,null,()=>{});
};
actions['wb-open-ref-page']=el=>{const a=project().assets.find(a=>a.id===el.dataset.id);$('#dialog')?.close();if(a)openAssetDetail(a);};
function wbGenerationControls(p,s){
 const action=name=>`data-action="wb-row-action" data-row-action="${name}" data-shot="${s.id}"`;
 return `<div class="wb-generation-anchor"><button class="button subtle small" ${action('wb-generate')} ${wbGenerateBusy(p,s)?'disabled':''}>${wbGenerateLabel(p,s)}</button></div>`;
}
function wbCandidateFooter(p,s,selected){
 return `<section class="wb-result-bar" aria-label="版本"><div class="wb-candidates" ${s.candidates.length?'':'hidden'}>${wbCandidateControls(s,selected)}</div>${wbGenerationControls(p,s)}</section><p class="inline-error wb-generate-error" data-wb-generation-error="${s.id}" ${wbGenerateErrors.has(wbGenerateKey(p,s))?'':'hidden'}>${esc(wbGenerateErrors.get(wbGenerateKey(p,s))||'')}</p><div class="wb-row-status" data-wb-job-shot="${s.id}">${wbJobs(s)}</div>`;
}
function wbRefreshCandidates(){
 if(page!=='board'||!state||wbRenderedScope!==wbViewScope())return;
 const p=project();
 for(const row of document.querySelectorAll('[data-wb-row]')){
  const s=p.shots.find(s=>s.id===row.dataset.wbRow),picture=row.querySelector('.wb-picture');
  if(!s||!picture||picture.dataset.wbCandidateState===wbCandidateState(s))continue;
  const preview=picture.querySelector('.wb-preview'),controls=row.querySelector('.wb-candidates'),items=document.querySelector?.('[data-wb-result-items="'+s.id+'"]');
  if(!preview||!controls)continue;
  // Only refresh the result region. Never detach the editor, its selection or IME.
  // Keep an existing preview (including playback); show the first result if empty.
  const shown=s.candidates.find(c=>c.id===preview.dataset.wbPreviewCandidate);
  const selected=wbPreviewCandidate(p,s,s.id===currentShot()?.id,shown?.id);
  updateViewRegion(picture,()=>{
   if(!shown){const m=getMedia(selected?.mediaId);preview.innerHTML=wbPreviewContent(m,s.id===currentShot()?.id,s,wbGenerateBusy(p,s));preview.classList.toggle('has-media',!!m);preview.dataset.wbPreviewCandidate=selected?.id||'';}
   if(items)items.innerHTML=wbResultItems(s,selected);
   controls.innerHTML=wbCandidateControls(s,selected);controls.hidden=!s.candidates.length;
   picture.dataset.wbCandidateState=wbCandidateState(s);
  });
 }
 for(const thumb of document.querySelectorAll('[data-wb-list-thumb]')){
  const s=p.shots.find(s=>s.id===thumb.dataset.wbListThumb),state=s&&wbListThumbState(s);
  if(s&&thumb.dataset.state!==state){thumb.dataset.state=state;thumb.querySelector('.wb-list-media')?.remove();thumb.insertAdjacentHTML('afterbegin',wbListThumb(s));}
 }
 wbObserveVisibleMedia();
}
// The list shows the version in use (or the newest), small and muted; videos load only when scrolled into view.
function wbListMedia(s){const c=s.candidates.find(c=>c.id===s.selectedId)||s.candidates.at(-1);return getMedia(c?.mediaId);}
function wbListThumbState(s){return wbListMedia(s)?.id||'';}
function wbListThumb(s){
 const m=wbListMedia(s);if(!m)return '';
 if(m.mime.startsWith('image/'))return `<img class="wb-list-media" src="${esc(mediaURL(m.id))}" alt="" loading="lazy" draggable="false">`;
 return m.mime.startsWith('video/')?`<video class="wb-list-media" muted playsinline preload="none" src="${esc(mediaURL(m.id))}#t=0.1" tabindex="-1" aria-hidden="true"></video>`:'';
}
function wbShotJumpLabel(p,s){return `${String(p.shots.indexOf(s)+1).padStart(2,'0')} · ${s.title} · ${wbShotWork(p,s).label}`;}
function wbShotList(p,shots){
 const current=currentShot()?.id,bulk=wbBulkMode||selectedShots.size>0,no=s=>String(p.shots.indexOf(s)+1).padStart(2,'0');
 const at=shots.findIndex(s=>s.id===current);
 return `<nav class="wb-shot-list" aria-label="镜头清单"><div class="wb-shot-jump"><button class="button subtle small" data-action="wb-step-shot" data-dir="-1" aria-label="上一镜" ${at>0?'':'disabled'}>‹</button><select data-wb-shot-jump aria-label="切换镜头">${shots.map(s=>`<option value="${esc(s.id)}" ${s.id===current?'selected':''}>${esc(wbShotJumpLabel(p,s))}</option>`).join('')}</select><button class="button subtle small" data-action="wb-step-shot" data-dir="1" aria-label="下一镜" ${at<shots.length-1?'':'disabled'}>›</button></div><ol class="wb-list-items">${shots.map(s=>`<li class="wb-list-item ${s.id===current?'active':''}" data-wb-list-item="${s.id}">${bulk?`<input type="checkbox" data-wb-check="${s.id}" ${selectedShots.has(s.id)?'checked':''} aria-label="选择 ${esc(s.title)}">`:''}<button class="wb-list-open" data-action="wb-focus-shot" data-shot="${s.id}" ${s.id===current?'aria-current="true"':''}><span class="wb-list-thumb" data-wb-list-thumb="${s.id}" data-state="${esc(wbListThumbState(s))}">${wbListThumb(s)}<b>${no(s)}</b></span><span class="wb-list-text"><span class="wb-list-title">${esc(s.title)}</span><span class="wb-list-meta">${s.duration} 秒 <span class="wb-shot-progress" data-wb-shot-progress="${s.id}">${wbShotStatusMarkup(p,s)}</span></span></span></button></li>`).join('')}</ol></nav>`;
}
function wbEditor(p,s){
 const i=p.shots.indexOf(s),active=s.id===currentShot()?.id,selected=wbPreviewCandidate(p,s,active);
 const rowAction=(action,extra='')=>`data-action="wb-row-action" data-row-action="${action}" data-shot="${s.id}" ${extra}`;
 const review=wbSourceNotice(s);
 const more=`<details class="wb-menu wb-row-menu" data-dismiss-menu><summary aria-label="这一镜的更多操作">更多</summary><div class="wb-menu-panel"><div class="wb-menu-group" data-wb-result-items="${s.id}">${wbResultItems(s,selected)}</div><button class="text-button wb-menu-settings" ${rowAction('wb-generate-options')} aria-expanded="false">生成参数<small class="hint" data-wb-next-settings="${s.id}">${esc(wbNextSettings(p,s))}</small></button><button class="text-button" ${rowAction('copy-shots','data-current="true"')}>复制这一镜</button><button class="text-button" ${rowAction('move-shot','data-dir="-1"')} ${i?'':'disabled'}>往前挪一位</button><button class="text-button" ${rowAction('move-shot','data-dir="1"')} ${i<p.shots.length-1?'':'disabled'}>往后挪一位</button><button class="text-button danger" ${rowAction('wb-recycle-shot')}>删除这一镜</button></div></details>`;
 return `<article class="wb-row ${active?'active':''} ${active&&wbExpandedPrompt===s.id?'prompt-expanded':''}" data-wb-row="${s.id}" aria-label="镜头 ${i+1} ${esc(s.title)}"><header class="wb-shot-meta"><span class="wb-shot-no">${String(i+1).padStart(2,'0')}</span><h2 class="wb-shot-title">${esc(s.title)}</h2><span class="wb-shot-status">${s.duration} 秒</span><span class="wb-shot-progress" data-wb-shot-progress="${s.id}">${wbShotStatusMarkup(p,s)}</span><span data-wb-review-badge="${s.id}" ${wbReviewLabel(s)?'':'hidden'}>${wbReviewBadge(s)}</span><div class="wb-row-actions"><button class="text-button" data-action="wb-details" data-shot="${s.id}" aria-expanded="${active&&wbExpandedShot===s.id}">${active&&wbExpandedShot===s.id?'收起详情':'镜头详情'}${segmentViews(s).length>1?` · ${segmentViews(s).length} 个画面`:''}</button>${more}</div>${review?`<div class="wb-row-review">${review}</div>`:''}</header><div class="wb-row-grid">${wbPicture(p,s,selected)}<section class="wb-row-prompt">${wbPrompt(p,s,active)}</section></div>${active?`<div class="wb-row-extra">${wbExpandedShot===s.id?wbShotDetails(p,s,selected):''}</div>`:''}</article>`;
}
function wbPlanControls(p){
 const ep=episodeOwner(p),plans=episodeVisiblePlans(p,ep),active=plans.find(v=>v.id===(ep?.activePlanId||episodePlans(p,ep)[0]?.id));
 return `${plans.length>1||plans.length&&!active?`<label class="wb-plan-label">方案<select data-episode-plan aria-label="本集分镜方案">${active?'':'<option value="" disabled hidden selected></option>'}${plans.map(v=>`<option value="${esc(v.id)}" ${v.id===active?.id?'selected':''}>${esc(v.name)} · ${v.id===active?.id?p.shots.length:v.shots.length} 镜</option>`).join('')}</select></label>`:''}<details class="wb-menu" data-dismiss-menu><summary>更多</summary><div class="wb-menu-panel"><button class="text-button" data-action="new-shot">添加镜头</button><button class="text-button" data-action="segment-plan">重新拆分镜头</button><button class="text-button" data-action="wb-toggle-bulk" aria-pressed="${wbBulkMode||selectedShots.size>0}">${wbBulkMode||selectedShots.size>0?'退出批量':'批量操作'}</button><button class="text-button" data-action="wb-script-comparison">剧本对照</button><button class="text-button" data-action="wb-episode-history">本集生成记录</button>${active?`<button class="text-button" data-action="episode-preview-plan" data-id="${esc(active.id)}">整集分镜总览</button><button class="text-button danger" data-action="episode-delete-plan" data-id="${esc(active.id)}">删除这套分镜</button>`:''}</div></details>${active?.sourceScript!==undefined&&p.shots.length&&active.sourceScript!==p.script?'<span class="hint">剧本改过，请核对镜头</span>':''}`;
}
function wbToolbar(p){
 const selected=selectedShotList(),visible=wbListedShots(p),checked=visible.filter(s=>selectedShots.has(s.id)),route=storyboardSelection(p),prefs=wbViewPrefs(),bulk=wbBulkMode||selected.length>0,status=wbBatchStatus(p,'episode'),admin=wbAdmin();
 const filters=[['all','全部'],['review','待选用'],['ready','已选用'],['active','制作中'],['issues','待处理']];
 const episodeOptions='<button type="button" class="text-button" data-action="wb-episode-generate-options" aria-expanded="false">本集画面设置</button>';
 // Retain an editing entry whenever the current episode can rehydrate saved generation settings.
 const savedEpisodeSettings=!admin&&!route.error&&p.shots.length&&Object.keys(wbGenerationDraft(p,p.shots,wbVideoOptions(route,'episode'),route).fields).length;
 const service=admin?`<details class="wb-service" data-wb-service data-dismiss-menu ${prefs.serviceOpen?'open':''}><summary class="${route.error?'wb-service-error':''}">视频设置${route.error?' · 需配置':p.shots.length?` · <span data-wb-video-ratio>${esc(wbVideoRatioLabel(p))}</span>`:''}</summary><div class="wb-service-panel">${renderStoryboardControls(p,{showCurrent:false})}<button class="text-button" data-action="wb-episode-generate-options" aria-label="本集生成参数" aria-expanded="false">本集统一生成参数</button></div></details>`:route.error?'<span class="hint wb-service-note">视频生成还没设置好，请联系管理员。</span>':savedEpisodeSettings?episodeOptions:'';
 return `<header class="wb-toolbar" aria-label="分镜出片工具栏"><div class="wb-toolbar-main"><div class="wb-toolbar-context"><h1>分镜出片</h1>${p.episodes.length>1?`<label class="wb-episode">分集<select data-episode-select aria-label="切换分集">${optionList(p.episodes,p.activeEpisodeId)}</select></label>`:''}${p.shots.length?`<span class="wb-progress" data-wb-progress-summary>${wbProgressSummary(p)}</span>`:''}${wbPlanControls(p)}</div><div class="wb-list-toolbar"><div class="filters" aria-label="镜头筛选" ${wbFiltersShown(p)?'':'hidden'}>${filters.map(([id,label])=>`<button data-action="wb-filter" data-id="${id}" class="${filter===id?'active':''}" aria-pressed="${filter===id}" ${wbFilterShown(p,id)?'':'hidden'}>${label} <span>${wbVisibleShots(p,id).length}</span></button>`).join('')}</div>${service}</div></div><div class="wb-toolbar-activity"><div data-wb-activity-host></div>${selected.length?'':p.shots.length&&p.shots.every(s=>wbShotWork(p,s).selected)?'<div class="wb-episode-generate-actions"><button class="button primary small" data-action="nav" data-page="export">去导出 →</button></div>':`<div class="wb-episode-generate-actions" ${status.done?'hidden':''}><button class="button primary small" data-action="wb-episode-generate" ${status.disabled?'disabled':''}>${status.label}</button></div>`}</div>${bulk?`<div class="wb-selection-toolbar"><label><input type="checkbox" data-wb-select-visible ${checked.length===visible.length&&visible.length?'checked':''} ${visible.length?'':'disabled'}> 全选当前列表</label><span>勾选要一起处理的镜头</span><button class="text-button" data-action="wb-toggle-bulk">退出批量</button></div>`:''}</header>`;
}
// Filters appear once there is something to tell apart; 全部 alone is not a choice.
function wbFiltersShown(p){
 return filter!=='all'||Object.keys(wbFilterNames).some(id=>{
  if(id==='all'||id==='selected')return false;
  const count=wbVisibleShots(p,id).length;
  return count>0&&count<p.shots.length;
 });
}
function wbBatchToolbar(p){
 const selected=selectedShotList();if(!selected.length)return '';
 const visible=new Set(wbVisibleShots(p)),hidden=selected.filter(s=>!visible.has(s)).length;
 return `<div class="wb-batch-area"><div class="wb-batch"><b>已勾选 ${selected.length} 镜${hidden?' · 含列表外 '+hidden+' 镜':''}</b><button class="text-button" data-action="wb-view-selected">${filter==='selected'?'返回“'+wbFilterNames[wbSelectedView?.filter||'all']+'”':'查看所选'}</button><button class="button primary small" data-action="wb-batch-generate" ${wbBatchStatus(p).disabled?'disabled':''}>${wbBatchStatus(p).label}</button><button class="text-button" data-action="wb-batch-generate-options" aria-expanded="false">参数</button><button class="button subtle small" data-action="wb-batch-write" ${wbBatchOptimizeStatus(p).disabled?'disabled':''}>${wbBatchOptimizeStatus(p).label}</button><span class="hint" data-wb-batch-prompt-summary>${wbBatchOptimizeStatus(p).summary||''}</span><button class="text-button" data-action="wb-batch-optimize-options" aria-label="批量提示词选项" aria-expanded="false">按要求批量优化</button><details class="wb-menu" data-dismiss-menu><summary>批量编辑</summary><div class="wb-menu-panel"><button class="text-button" data-action="copy-shots">复制选中</button><button class="text-button" data-action="merge-shots" ${selected.length>1?'':'disabled'}>合并</button><button class="text-button" data-action="assign-shots">负责人</button><button class="text-button danger" data-action="recycle-shots">移入回收站</button></div></details><button class="text-button wb-clear-selection" data-action="wb-clear-selection">取消勾选</button></div><p class="inline-error wb-generate-error" data-wb-batch-error ${wbGenerateErrors.has(wbBatchKey(p))?'':'hidden'}>${esc(wbGenerateErrors.get(wbBatchKey(p))||'')}</p></div>`;
}
actions['wb-script-comparison']=()=>{
 const summary=episodeOwner(project())?.scriptSyncSummary;
 openDialog('剧本对照',summary?`<p>${(summary.addedFragments||[]).length} 处原文尚未用于当前分镜${(summary.unlinkedShotIds||[]).length?'，'+(summary.unlinkedShotIds||[]).length+' 个镜头未关联原文':''}。可按制作需要补充。</p><div class="wb-source-fragments">${(summary.addedFragments||[]).map(f=>`<p>${esc(f.text)}</p><button class="text-button" data-action="wb-create-from-source" data-id="${f.id}">为这段添加镜头</button>`).join('')}</div><p class="hint">未关联原文的镜头可在「分镜内容 → 剧本来源」中指定。</p>`:'<p>当前剧本与分镜没有待对照的变化。</p>',null,()=>{});
};
function renderWorkbench(p,n){return wbWithJobView(p,()=>wbRenderWorkbench(p,n));}
function wbRenderWorkbench(p,n){
 wbEnsureSelectionScope();const filtered=wbListedShots(p);
 wbRenderedFilter={scope:wbViewScope(),mode:filter,ids:filtered.map(s=>s.id)};
 if(filtered.length&&!filtered.some(sh=>sh.id===currentShot()?.id)){wbSaveGenerationDraft();shotId=filtered[0].id;candidateId=undefined;wbExpandedShot=null;wbExpandedPrompt=null;if(!generationContext?.batchGenerate&&!generationContext?.batchOptimize)generationContext=null;}
 const current=filtered.find(sh=>sh.id===currentShot()?.id);
 const empty=`<div class="empty large">${!p.shots.length?'还没有镜头。可从剧本拆成镜头，或手动添加。':filter==='issues'?'当前没有待处理的镜头。':'当前筛选没有镜头。'}${!p.shots.length?'<button class="text-button" data-action="nav" data-page="script">去剧本</button>':''}</div>`;
 return `${wbToolbar(p)}${wbBatchToolbar(p)}${wbNavigationReturn?'<button class="text-button wb-list-return" data-action="wb-return-list">← 回到之前的筛选</button>':''}<div class="wb-episode-generate-area"><p class="inline-error wb-generate-error" data-wb-episode-error ${wbGenerateErrors.has(wbVideoBatchKey(p,'episode'))?'':'hidden'}>${esc(wbGenerateErrors.get(wbVideoBatchKey(p,'episode'))||'')}</p></div>${current?`<div class="wb-layout">${wbShotList(p,filtered)}<div class="wb-rows">${wbEditor(p,current)}</div></div>`:`<div class="wb-rows">${empty}</div>`}<div id="wb-generation" hidden></div>`;
}
function wbViewScope(){const p=state&&project();return page==='board'&&p?JSON.stringify([p.id,p.activeEpisodeId,episodeOwner(p)?.activePlanId||'']):null;}
function wbGenerationHost(options){
 if(options.episodeGenerate)return $('.wb-episode-generate-area');
 if(options.batchGenerate||options.batchOptimize)return $('.wb-batch-area');
 return document.querySelector('.wb-row.active')?.querySelector((options.operation||options.op)==='blocking'||options.kind==='image'?'[data-wb-first-frame]':options.quickOptimize?'.wb-row-prompt':options.quickGenerate?'.wb-generation-anchor':'.wb-row-extra');
}
function wbCaptureView(){
 return {scrollTop:$('main')?.scrollTop||0,listScroll:document.querySelector('.wb-shot-list')?.scrollTop||0,itemsScroll:document.querySelector('.wb-list-items')?.scrollTop||0,context:typeof generationContextLive==='function'&&generationContextLive(generationContext)?generationContext:null,
  rows:[...document.querySelectorAll('[data-wb-row]')].map(row=>({id:row.dataset.wbRow,
   scroll:['.prompt-editable,.wb-prompt-preview','.wb-shot-info dd'].flatMap(selector=>[...row.querySelectorAll(selector)].map((node,index)=>({selector,index,top:node.scrollTop,left:node.scrollLeft}))),
   media:[...row.querySelectorAll('.wb-preview>video,.wb-preview>audio,.wb-preview>img')].map(node=>({node,src:node.getAttribute('src'),playing:node.paused===false})),
   details:[...row.querySelectorAll('details')].filter(node=>!node.closest('#wb-generation')).map(node=>({label:node.querySelector('summary')?.textContent,open:node.open}))}))};
}
function wbRestoreView(view){
 const rows=[...document.querySelectorAll('[data-wb-row]')];
 for(const saved of view.rows){
  const row=rows.find(row=>row.dataset.wbRow===saved.id);if(!row)continue;
  for(const {node,src,playing} of saved.media){
   const next=[...row.querySelectorAll('.wb-preview>video,.wb-preview>audio,.wb-preview>img')].find(next=>next.tagName===node.tagName&&next.getAttribute('src')===src);
   if(next){next.replaceWith(node);if(playing)node.play()?.catch(()=>{});}
  }
  for(const node of row.querySelectorAll('details')){const savedDetail=saved.details.find(x=>x.label===node.querySelector('summary')?.textContent);if(savedDetail)node.open=savedDetail.open;}
  for(const savedScroll of saved.scroll||[]){const node=row.querySelectorAll(savedScroll.selector)[savedScroll.index];if(node){node.scrollTop=savedScroll.top;node.scrollLeft=savedScroll.left;}}
 }
 const ctx=view.context,batch=ctx&&(ctx.batchGenerate||ctx.batchOptimize),targets=ctx?.episodeGenerate?project().shots:selectedShotList();
 if(ctx===generationContext&&ctx&&(batch?targets.length:ctx.targets[0]?.id===currentShot()?.id)){
  const host=wbGenerationHost(ctx);if(host){
   $('#wb-generation')?.remove();host.append(ctx.dialog);
   if(batch&&!wbEqual(ctx.targets.map(s=>s.id),targets.map(s=>s.id))){
    wbSaveGenerationDraft(ctx);ctx.targets=[...targets];ctx.formRevision++;
    if(ctx.quickGenerate){ctx.wbDraftKey=wbDraftKey(ctx.p,ctx.targets,ctx,{providerId:ctx.form.querySelector('[name=providerId]')?.value,workflowId:ctx.form.querySelector('[name=workflowId]')?.value});wbSaveGenerationDraft(ctx);}
    const summary=ctx.form.querySelector('.wb-generation-summary strong');if(summary)summary.textContent=(ctx.episodeGenerate?'本集参数 · ':'已勾选 ')+ctx.targets.length+' 段';
   }
  }
 }
 if($('main'))$('main').scrollTop=view.scrollTop;
 const list=document.querySelector('.wb-shot-list');if(list)list.scrollTop=view.listScroll||0;const items=document.querySelector('.wb-list-items');if(items)items.scrollTop=view.itemsScroll||0;
 syncWorkbenchOptimizeButtons();syncWorkbenchGenerateButtons();
 const all=document.querySelector('[data-wb-select-visible]'),visible=wbListedShots();if(all)all.indeterminate=visible.some(s=>selectedShots.has(s.id))&&!visible.every(s=>selectedShots.has(s.id));
 wbPositionGeneration();
}
const wbRenderBase=render;
render=function(){
 if(state){const p=project();if(p&&!p.workbenchAutomation){p.workbenchAutomation=1;changed();}}
 if(page==='board')activeTab='prompt';
 document.body.classList.toggle('workbench-page',page==='board');wbRenderBase();
};
function wbActivateShot(id,refresh=true){
 if(!project().shots.some(s=>s.id===id))return false;
 if(shotId!==id){wbSaveGenerationDraft();wbStickyShot=null;shotId=id;candidateId=undefined;wbExpandedShot=null;wbExpandedPrompt=null;if(!generationContext?.batchGenerate&&!generationContext?.batchOptimize)generationContext=null;if(refresh)render();}
 return true;
}
actions['wb-row-action']=el=>{if(el.dataset.shot===shotId&&filter!=='all')wbStickyShot=shotId;if(wbActivateShot(el.dataset.shot,!['candidate','use-candidate'].includes(el.dataset.rowAction)))return actions[el.dataset.rowAction]?.(el);};
// Deleting goes to the recycle bin; the neighbour takes its place so the person keeps working.
actions['wb-recycle-shot']=()=>{
 const p=project(),s=currentShot();if(!s)return;
 const i=p.shots.indexOf(s);recycle('shot',s,{originalIndex:i});p.shots=p.shots.filter(x=>x!==s);selectedShots.delete(s.id);
 shotId=(p.shots[i]||p.shots[i-1])?.id;candidateId=undefined;wbExpandedShot=null;wbExpandedPrompt=null;generationContext=null;
 const record=p.recycleBin[0];wbLastRecycled={id:record?.id,scope:wbViewScope()};
 changed();render();toast('已删除这一镜。');
 toastActions('<button type="button" class="toast-action" data-action="wb-undo-recycle">撤销</button>');
};
let wbLastRecycled=null;
actions['wb-undo-recycle']=()=>{
 const p=project(),last=wbLastRecycled,r=last&&last.scope===wbViewScope()&&p.recycleBin.find(x=>x.id===last.id&&x.kind==='shot');wbLastRecycled=null;$('#toast')?.classList.remove('show');
 if(!r)return toast(last&&!p.recycleBin.some(x=>x.id===last.id)?'这一镜已经恢复了。':'这一镜已在回收站，可从剧本页的回收站恢复。');
 if(!p.shots.some(s=>s.id===r.payload.id))p.shots.splice(Math.min(r.originalIndex??p.shots.length,p.shots.length),0,r.payload);
 p.recycleBin=p.recycleBin.filter(x=>x!==r);shotId=r.payload.id;candidateId=undefined;changed();render();
};
actions['wb-editor-command']=el=>globalThis.PromptEditors?.command(el.dataset.command);
// Keep editor focus until the toolbar action runs; blur can flush a pending refresh.
document.addEventListener('mousedown',e=>{if(e.target.closest('[data-row-action="wb-editor-command"],[data-row-action="wb-restore-base-prompt"]'))e.preventDefault();});
actions['wb-expand-prompt']=el=>{if(!wbActivateShot(el.dataset.shot,false))return;wbExpandedPrompt=wbExpandedPrompt===el.dataset.shot?null:el.dataset.shot;render();$('.prompt-editable')?.focus?.({preventScroll:true});};
actions['wb-focus-shot']=el=>{const id=el.dataset.shot,moved=id!==shotId;if(!wbActivateShot(id))return;wbRevealListItem(id);if(!moved)$('.prompt-editable')?.focus?.({preventScroll:true});};
document.addEventListener('change',e=>{if(e.target.matches?.('[data-wb-shot-jump]')&&wbActivateShot(e.target.value))wbRevealListItem(e.target.value);});
actions['wb-details']=el=>{if(!wbActivateShot(el.dataset.shot,false))return;wbExpandedShot=wbExpandedShot===el.dataset.shot?null:el.dataset.shot;render();};
actions['wb-remove-ref']=el=>{const s=currentShot();s.referenceBindings=boundRefs(s).filter(r=>r.assetId!==el.dataset.id);s.referenceIds=s.referenceBindings.map(r=>r.assetId);(s.referenceBindingDecisions||={})[el.dataset.id]='exclude';changed();render();};
actions['wb-add-ref']=el=>{const s=currentShot(),a=project().assets.find(a=>a.id===el.dataset.id);if(a&&!boundRefs(s).some(r=>r.assetId===a.id)){s.referenceBindings.push(assetBinding(a));s.referenceIds=s.referenceBindings.map(r=>r.assetId);(s.referenceBindingDecisions||={})[a.id]='include';changed();render();}};
actions['wb-update-ref']=el=>{const s=currentShot(),a=project().assets.find(a=>a.id===el.dataset.id);s.referenceBindings=s.referenceBindings.map(r=>r.assetId===a.id?{...assetBinding(a),bindingId:r.bindingId,role:r.role}:r);changed();render();};
function wbReviewShot(el){return project().shots.find(s=>s.id===el?.dataset.shot);}
actions['wb-toggle-review']=el=>{const s=wbReviewShot(el);if(!s||!wbReviewLabel(s))return;const key=wbReviewKey(s);wbOpenReviews.has(key)?wbOpenReviews.delete(key):wbOpenReviews.add(key);render();};
function wbResolveField(el,accept){
 const s=wbReviewShot(el),key=el.dataset.key,pending=s?.scriptSync?.pending;if(!pending||!Object.hasOwn(pending,key))return;
 const value=pending[key],link=s.scriptLink||={baseline:{},manual:[]};link.baseline||={};link.manual||=[];
 // The baseline follows the latest script even when the user keeps their own text.
 link.baseline[key]=value.after;
 if(accept){s[key]=value.after;link.manual=link.manual.filter(k=>k!==key);if(key==='prompt')delete s.promptDoc;}
 else if(!link.manual.includes(key))link.manual.push(key);
 delete pending[key];s.scriptSync.needsReview=!!s.scriptSync.removed||!!s.scriptSync.unresolved||!!Object.keys(pending).length;wbFinishReview(s);changed();render();
}
actions['wb-accept-field']=el=>wbResolveField(el,true);
actions['wb-keep-field']=el=>wbResolveField(el,false);
function wbFinishReview(s){
 if(!Object.keys(s.scriptSync?.pending||{}).length&&!s.scriptSync?.removed&&!wbSourceChoice(s)){delete s.scriptSync;s.stale=false;delete s.staleReason;}
 if(!wbReviewLabel(s))wbOpenReviews.delete(wbReviewKey(s));
}
actions['wb-keep-design']=el=>{
 const s=wbReviewShot(el);if(!s||!(s.scriptSync?.removed||wbSourceChoice(s)))return;
 if(s.scriptSync?.removed){const ids=new Set((episodeOwner(project())?.scriptFragments||[]).map(f=>f.id));if(s.scriptLink){s.scriptLink.fragmentIds=(s.scriptLink.fragmentIds||[]).filter(id=>ids.has(id));s.scriptLink.contextFragmentIds=(s.scriptLink.contextFragmentIds||[]).filter(id=>ids.has(id));}}
 if(s.scriptSync){s.scriptSync.removed=false;s.scriptSync.unresolved=false;s.scriptSync.needsReview=!!Object.keys(s.scriptSync.pending||{}).length;}
 s.stale=false;delete s.staleReason;wbFinishReview(s);changed();render();
};
actions['wb-recycle-source']=el=>{
 const s=wbReviewShot(el),p=project();if(!s?.scriptSync?.removed)return;
 recycle('shot',s,{originalIndex:p.shots.indexOf(s),reason:'剧本原文已删除'});p.shots=p.shots.filter(x=>x!==s);selectedShots.delete(s.id);wbOpenReviews.delete(wbReviewKey(s));changed();render();toast('已移入回收站，可恢复。');
};
actions['wb-match-asset']=async el=>{const s=wbReviewShot(el);if(!s||!el.value)return;(s.assetOverrides||={})[el.dataset.wbMatch]=el.value;changed();await saveNow();if(!wbReviewLabel(s))wbOpenReviews.delete(wbReviewKey(s));render();};
actions['wb-copy-description']=async el=>{const s=currentShot();if(el?.dataset.kind!=='image')return actions['copy-prompt']();await copyText(wbBlockingPrompt(project(),s));toast('首帧描述已复制。');};
actions['wb-image-generate']=()=>wbRunVideo(false,'image');
actions['wb-image-options']=()=>wbOpenVideoOptions(false,'image');
actions['wb-blocking-optimize']=()=>wbRunOptimize(false,'blocking');
actions['wb-blocking-options']=()=>wbOpenOptimizeOptions(false,'blocking');
function wbOptimizeKey(p,s,operation='prompt'){return JSON.stringify([wbGenerateKey(p,s),operation]);}
function wbOptimizeBusy(p,s,operation='prompt'){
 if(wbOptimizing.has(wbOptimizeKey(p,s,operation)))return true;
 const {byShot,relations}=wbJobIndex(p);
 const active=j=>!j.applied&&!['failed','cancelled'].includes(j.status)&&(j.status!=='done'||j.autoAdopt&&!j.discarded&&j.applyStatus!=='needs_review'&&!j.autoAdoptError&&!j.applyError&&!j.error);
 return (byShot.get(s.id)||[]).some(j=>j.operation===operation&&active(j))||relations.some(j=>active(j)&&wbRelationJobFor(j,s,operation));
}
function wbOptimizeOptions(batch=false,operation='prompt'){return {operation,current:!batch,selected:batch,batchOptimize:batch,quickOptimize:true};}
function wbOptimizeForm(p,s,batch=false,operation='prompt'){const ctx=generationContext;return ctx?.quickOptimize&&(ctx.op||'prompt')===operation&&!!ctx.batchOptimize===batch&&generationContextLive(ctx)&&ctx.p===p&&(batch?wbBatchKey(p,ctx.targets)===wbBatchKey(p):ctx.targets[0]?.id===s.id)?ctx:null;}
function wbBatchOptimizeStatus(p){
 const selected=selectedShotList(),ready=selected.filter(s=>!wbOptimizeBusy(p,s)),authored=ready.filter(wbHasPrompt).length;
 return {disabled:!ready.length,label:!ready.length?'处理中…':!authored?'批量生成提示词':authored===ready.length?'批量 AI 优化':'批量生成 / 优化',summary:ready.length?`生成 ${ready.length-authored} 镜 · 优化现稿 ${authored} 镜`:''};
}
function syncWorkbenchOptimizeButtons(){
 if(page!=='board'||!state?.projects?.length)return;
 return wbWithJobView(project(),wbSyncOptimizeButtons);
}
function wbSyncOptimizeButtons(){
 document.querySelectorAll('[data-row-action="wb-restore-base-prompt"]').forEach(button=>{const s=project().shots.find(s=>s.id===button.dataset.shot);button.disabled=!wbCanRestoreBasePrompt(s);});
 document.querySelectorAll('[data-wb-prompt-help]').forEach(label=>{const s=project().shots.find(s=>s.id===label.dataset.wbPromptHelp);if(s)label.textContent=wbPromptHelp(s);});
 document.querySelectorAll('[data-wb-prompt-origin]').forEach(label=>{const s=project().shots.find(s=>s.id===label.dataset.wbPromptOrigin);if(s)label.textContent=wbPromptOrigin(s);});
 const p=project(),batch=wbBatchOptimizeStatus(p),ctx=wbOptimizeForm(p,null,true),shot=currentShot(),blocking=shot&&wbOptimizeForm(p,shot,false,'blocking');
 document.querySelectorAll('[data-action="wb-blocking-optimize"]').forEach(button=>{button.disabled=!!shot&&wbOptimizeBusy(p,shot,'blocking');button.textContent=button.disabled?'优化中…':'AI 优化首帧描述';});
 document.querySelectorAll('[data-action="wb-blocking-options"]').forEach(button=>button.setAttribute('aria-expanded',String(!!blocking&&!blocking.dialog.hidden)));
 document.querySelectorAll('[data-action="wb-batch-write"]').forEach(button=>{button.disabled=batch.disabled;button.textContent=batch.label;});
 document.querySelectorAll('[data-wb-batch-prompt-summary]').forEach(label=>{label.textContent=batch.summary;});
 document.querySelectorAll('[data-action="wb-batch-optimize-options"]').forEach(button=>button.setAttribute('aria-expanded',String(!!ctx&&!ctx.dialog.hidden)));
 document.querySelectorAll('[data-row-action="wb-optimize"]').forEach(button=>{const p=project(),s=p.shots.find(s=>s.id===button.dataset.shot);if(!s)return;button.disabled=wbOptimizeBusy(p,s);button.textContent=button.disabled?'处理中…':wbPromptLabel(s);});
 document.querySelectorAll('[data-row-action="wb-optimize-options"]').forEach(button=>button.setAttribute('aria-expanded',String(!!(generationContext?.quickOptimize&&(generationContext.op||'prompt')==='prompt'&&!generationContext.batchOptimize&&generationContextLive(generationContext)&&!generationContext.dialog.hidden&&generationContext.targets[0]?.id===button.dataset.shot))));
}
function wbOpenOptimizeOptions(batch=false,operation='prompt'){
 const p=project(),s=currentShot();if(batch?!selectedShotList().length:!s)return;
 const ctx=wbOptimizeForm(p,s,batch,operation);if(ctx){ctx.dialog.hidden=!ctx.dialog.hidden;syncWorkbenchOptimizeButtons();return;}
 openGeneration(wbOptimizeOptions(batch,operation));syncWorkbenchOptimizeButtons();
}
actions['wb-optimize-options']=()=>wbOpenOptimizeOptions();
actions['wb-batch-optimize-options']=()=>wbOpenOptimizeOptions(true);
actions['wb-optimize']=()=>wbRunOptimize();
actions['wb-regenerate']=()=>wbRunOptimize(false,'prompt','regenerate');
actions['wb-batch-write']=()=>wbRunOptimize(true);
async function wbRunOptimize(batch=false,operation='prompt',mode='auto'){
 const p=project(),s=currentShot(),targets=(batch?selectedShotList():[s].filter(Boolean)).filter(s=>!wbOptimizeBusy(p,s,operation));if(!targets.length)return;
 const options=workbenchGenerationDefaults(p,wbOptimizeOptions(batch,operation)),formContext=wbOptimizeForm(p,s,batch,operation);
 const providerId=formContext?new FormData(formContext.form).get('providerId'):options.providerId;
 if(!wbRequireConnection(options,formContext,'text',batch?'批量 AI 优化':operation==='blocking'?'AI 优化首帧描述':'AI 优化'))return;
 if(formContext)formContext.form.querySelector('.dialog-error').hidden=true;
 const keys=targets.map(s=>wbOptimizeKey(p,s,operation)),episodeId=p.activeEpisodeId,planId=episodeOwner(p)?.activePlanId;
 const guard=()=>{if(page!=='board'||project()!==p||p.activeEpisodeId!==episodeId||episodeOwner(p)?.activePlanId!==planId)throw new Error('页面、项目或镜头方案已切换，本次尚未提交。');};
 keys.forEach(k=>wbOptimizing.add(k));syncWorkbenchOptimizeButtons();
 try{
  if(formContext){
   const formRevision=formContext.formRevision;await formContext.workflowReady;
   if(!generationContextLive(formContext)||formContext.formRevision!==formRevision)throw new Error('优化选项已变更，本次尚未提交。');
   formContext.beforeSubmit=guard;const data=new FormData(formContext.form);if(operation==='prompt')data.set('promptMode',mode==='auto'?(batch?'auto':wbPromptMode(s)):mode);await formContext.submit(data,{targets});if(generationContextLive(formContext))clearWorkbenchGeneration();
  }
  else{
   const route=storyboardSelection(p),data=new FormData();
   for(const [name,value] of Object.entries({kind:'text',operation,scope:'shots',providerId,workflowId:options.workflowId||'',...(operation==='prompt'?{targetProviderId:route.providerId||'',targetWorkflowId:route.workflowId||''}:{})}))data.set(name,value);
   if(operation==='prompt')data.set('promptMode',mode==='auto'?(batch?'auto':wbPromptMode(s)):mode);
   // Capture selected shots and the route before saving; changing focus must not retarget this request.
   await submitGeneration(data,{p,targets,inline:true,direct:true,quickOptimize:true,defaultScope:'shots',beforeSubmit:guard},options);
  }
 }catch(error){
  if(formContext&&generationContextLive(formContext)){formContext.dialog.hidden=false;const box=formContext.form.querySelector('.dialog-error');box.hidden=false;box.textContent=error.message;}
  else toast(error.message,true);
 }finally{keys.forEach(k=>wbOptimizing.delete(k));syncWorkbenchOptimizeButtons();}
}

function wbRequireConnection(options,ctx,kind,label){
 const data=ctx&&new FormData(ctx.form),providerId=data?data.get('providerId'):options.providerId,workflowId=data?data.get('workflowId'):options.workflowId;
 const c=workbenchConnections(kind).find(c=>c.id===providerId),status=c&&pluginState({category:'connections',item:c,kinds:[kind]});
 const needsWorkflow=!!c&&workflowConnectionTypes.includes(c.type),pickable=needsWorkflow&&readyConnectionWorkflows(c,kind).length>0;
 const ok=c&&(needsWorkflow?workflowRouteReady(c,serviceConfig.workflows.find(w=>w.id===workflowId),kind):status.ready);
 if(ok)return true;
 if(!ctx)openGeneration({...options,chooseConnection:true});else ctx.dialog.hidden=false;
 const error=$('#wb-generation .dialog-error');if(error){error.hidden=false;error.textContent=!wbAdmin()?'这项生成还没设置好，请联系管理员。':pickable||status?.ready?'请选择图片工作流，再点「'+label+'」。':status?.reason||'先选定'+(kind==='image'?'图片':'文字')+'模型，之后点「'+label+'」即可直接执行。';}
 const settings=$('#wb-generation .wb-generation-settings');if(settings)settings.open=true;
 syncWorkbenchOptimizeButtons();syncWorkbenchGenerateButtons();return false;
}

function wbGenerateKey(p,s,kind='video'){return JSON.stringify([p.id,p.activeEpisodeId,episodeOwner(p)?.activePlanId||'',s.id,...(kind==='video'?[]:[kind])]);}
function wbGenerateJobs(p,s,kind='video'){return wbShotJobs(p,s).filter(j=>j.operation==='generate'&&j.kind===kind&&j.status!=='needs_confirm'&&!j.applied&&!j.supersededBy&&!['failed','cancelled'].includes(j.status)&&(j.status!=='done'||j.autoAdopt&&!j.discarded&&j.applyStatus!=='needs_review'&&!j.autoAdoptError));}
function wbGenerateBusy(p,s,kind='video'){return wbGenerating.has(wbGenerateKey(p,s,kind))||wbGenerateJobs(p,s,kind).length>0;}
function wbGenerateLabel(p,s,kind='video'){const pending=wbGenerateJobs(p,s,kind);return pending.some(j=>['paused','poll_failed','download_failed','unknown','remote_failed'].includes(j.status))?'任务待处理':wbGenerateBusy(p,s,kind)?'生成中…':kind==='image'?'生成首帧图':s.candidates.length?'再来一版':'生成';}
function wbVideoOptions(route,batch=false,kind='video'){return {current:!batch,selected:batch===true,batchGenerate:!!batch,episodeGenerate:batch==='episode',kind,providerId:route.providerId,workflowId:route.workflowId,storyboard:kind==='video',quickGenerate:true};}
function wbBatchKey(p,targets=selectedShotList()){return wbGenerateKey(p,{id:'batch:'+targets.map(s=>s.id).sort().join(',')});}
// The episode action fills gaps. Explicit selection remains the way to remake clips.
function wbVideoTargets(p,batch){return batch==='episode'?p.shots.filter(s=>!s.candidates.some(c=>getMedia(c.mediaId)?.mime?.startsWith('video/'))):batch?selectedShotList():[currentShot()].filter(Boolean);}
function wbVideoBatchKey(p,batch,targets=wbVideoTargets(p,batch)){return wbBatchKey(p,targets)+(batch==='episode'?':episode':'');}
function wbBatchStatus(p,batch=true){
 const selected=wbVideoTargets(p,batch),ready=selected.filter(s=>!wbGenerateBusy(p,s)),all=batch==='episode';
 return {disabled:!ready.length,done:!selected.length,label:!selected.length?(all?(p.shots.length?'每一镜都有视频了':'生成没视频的镜头'):'生成所选'):ready.length?(all?`生成没视频的 ${ready.length} 镜`:ready.length===selected.length?`生成所选 ${ready.length} 镜`:`生成所选剩余 ${ready.length} 镜`):selected.some(s=>wbGenerateJobs(p,s).some(j=>['paused','poll_failed','download_failed','unknown'].includes(j.status)))?'任务待处理':all?'本集生成中…':'生成中…'};
}
// Routes, workflows and accounts are the admin's; colleagues only see what the picture will be.
function wbAdmin(){return typeof isAdmin!=='function'||isAdmin();}
function wbVideoRouteProblem(route){
 toast(wbAdmin()?route.error:'视频生成还没设置好，请联系管理员。',true);
}
function wbVideoForm(p,s,batch=false,kind='video'){const ctx=generationContext;return ctx?.quickGenerate&&(ctx.kind||'video')===kind&&!!ctx.batchGenerate===!!batch&&!!ctx.episodeGenerate===(batch==='episode')&&generationContextLive(ctx)&&ctx.p===p&&(batch?wbBatchKey(p,ctx.targets)===wbBatchKey(p,batch==='episode'?p.shots:wbVideoTargets(p,batch)):ctx.targets[0]?.id===s.id)?ctx:null;}
function syncWorkbenchGenerateButtons({refreshProgress=true}={}){
 if(page!=='board'||!state?.projects?.length)return;
 return wbWithJobView(project(),()=>wbSyncGenerateButtons(refreshProgress));
}
function wbSyncGenerateButtons(refreshProgress){
 if(refreshProgress)wbUpdateProgress(project());
 const p=project(),batch=wbBatchStatus(p),ctx=wbVideoForm(p,null,true),episode=wbBatchStatus(p,'episode'),episodeCtx=wbVideoForm(p,null,'episode'),shot=currentShot(),image=shot&&wbVideoForm(p,shot,false,'image');
 document.querySelectorAll('[data-action="wb-episode-generate"]').forEach(button=>{button.disabled=episode.disabled;button.textContent=episode.label;const group=button.closest?.('.wb-episode-generate-actions');if(group)group.hidden=!!episode.done;});
 document.querySelectorAll('[data-action="wb-episode-generate-options"]').forEach(button=>{button.disabled=!p.shots.length;button.setAttribute('aria-expanded',String(!!episodeCtx&&!episodeCtx.dialog.hidden));});
 document.querySelectorAll('[data-wb-episode-error]').forEach(box=>{const error=wbGenerateErrors.get(wbVideoBatchKey(p,'episode'));box.hidden=!error||!!episodeCtx&&!episodeCtx.dialog.hidden;box.textContent=error||'';});
 document.querySelectorAll('[data-action="wb-image-generate"]').forEach(button=>{button.disabled=!!shot&&wbGenerateBusy(p,shot,'image');button.textContent=shot?wbGenerateLabel(p,shot,'image'):'生成首帧图';});
 document.querySelectorAll('[data-action="wb-image-options"]').forEach(button=>button.setAttribute('aria-expanded',String(!!image&&!image.dialog.hidden)));
 document.querySelectorAll('[data-action="wb-batch-generate"]').forEach(button=>{button.disabled=batch.disabled;button.textContent=batch.label;});
 document.querySelectorAll('[data-action="wb-batch-generate-options"]').forEach(button=>button.setAttribute('aria-expanded',String(!!ctx&&!ctx.dialog.hidden)));
 document.querySelectorAll('[data-wb-batch-error]').forEach(box=>{const error=wbGenerateErrors.get(wbBatchKey(p));box.hidden=!error||!!ctx&&!ctx.dialog.hidden;box.textContent=error||'';});
 document.querySelectorAll('[data-row-action="wb-generate"]').forEach(button=>{const p=project(),s=p.shots.find(s=>s.id===button.dataset.shot);if(!s)return;button.disabled=wbGenerateBusy(p,s);button.textContent=wbGenerateLabel(p,s);});
 document.querySelectorAll('[data-row-action="wb-generate-options"]').forEach(button=>button.setAttribute('aria-expanded',String(!!(generationContext?.quickGenerate&&(generationContext.kind||'video')==='video'&&!generationContext.batchGenerate&&generationContextLive(generationContext)&&!generationContext.dialog.hidden&&generationContext.targets[0]?.id===button.dataset.shot))));
 document.querySelectorAll('[data-wb-generation-error]').forEach(box=>{const p=project(),s=p.shots.find(s=>s.id===box.dataset.wbGenerationError),error=s&&wbGenerateErrors.get(wbGenerateKey(p,s));box.hidden=!error;box.textContent=error||'';});
}
function wbOpenVideoOptions(batch=false,kind='video'){
 const p=project(),s=currentShot();if(!(batch==='episode'?p.shots:wbVideoTargets(p,batch)).length)return;
 const ctx=wbVideoForm(p,s,batch,kind);
 if(ctx){
  ctx.dialog.hidden=!ctx.dialog.hidden;
  if(!ctx.dialog.hidden&&kind==='video')refreshFormVideoRatio(ctx);
  syncWorkbenchGenerateButtons();wbPositionGeneration(ctx);return;
 }
 const route=kind==='video'?storyboardSelection(p):workbenchGenerationDefaults(p,{kind});if(route.error)return wbVideoRouteProblem(route);
 openGeneration(wbVideoOptions(route,batch,kind));syncWorkbenchGenerateButtons();
}
actions['wb-generate-options']=()=>wbOpenVideoOptions();
actions['wb-batch-generate-options']=()=>wbOpenVideoOptions(true);
actions['wb-episode-generate-options']=()=>wbOpenVideoOptions('episode');
document.addEventListener('change',e=>{if(e.target.matches('[data-storyboard-route]')){wbGenerateErrors.clear();syncWorkbenchGenerateButtons();}});
actions['wb-generate']=()=>wbRunVideo();
actions['wb-batch-generate']=()=>wbRunVideo(true);
actions['wb-episode-generate']=()=>wbRunVideo('episode');
async function wbRunVideo(batch=false,kind='video'){
 const p=project(),s=currentShot(),selected=[...wbVideoTargets(p,batch)],targets=selected.filter(s=>!wbGenerateBusy(p,s,kind));if(!targets.length)return;
 const route=kind==='video'?storyboardSelection(p):workbenchGenerationDefaults(p,{kind});if(route.error)return wbVideoRouteProblem(route);
 const options=wbVideoOptions(route,batch,kind),key=batch?wbVideoBatchKey(p,batch,selected):wbGenerateKey(p,s,kind),keys=targets.map(s=>wbGenerateKey(p,s,kind)),episodeId=p.activeEpisodeId,planId=episodeOwner(p)?.activePlanId;
 let formContext=wbVideoForm(p,s,batch,kind);
 // Rehydrate the real form so saved workflow fields use the same validation and request compiler.
 if(!formContext&&Object.keys(wbGenerationDraft(p,batch==='episode'?p.shots:selected,options,route).fields).length){openGeneration(options);formContext=wbVideoForm(p,s,batch,kind);}
 if(kind==='image'&&!wbRequireConnection(options,formContext,kind,'生成首帧图'))return;
 const guard=()=>{if(page!=='board'||project()!==p||p.activeEpisodeId!==episodeId||episodeOwner(p)?.activePlanId!==planId)throw new Error('页面、项目或镜头方案已切换，本次尚未提交。');};
 const stillHere=()=>page==='board'&&project()===p&&p.activeEpisodeId===episodeId&&episodeOwner(p)?.activePlanId===planId&&(kind!=='video'||storyboardSelection(p).providerId===route.providerId&&storyboardSelection(p).workflowId===route.workflowId)&&(batch?wbVideoBatchKey(p,batch)===key:currentShot()?.id===s.id);
 wbGenerateErrors.delete(key);keys.forEach(k=>wbGenerating.add(k));syncWorkbenchGenerateButtons();
 if(formContext)formContext.form.querySelector('.dialog-error').hidden=true;
 let submittedBody;
 try{
  if(kind==='image')for(const target of targets)if(!target.blockingPrompt){target.blockingPrompt=wbBlockingPrompt(p,target);target._generatedFields=['blockingPrompt'];changed();}
  if(formContext){
   if(kind==='video'&&formContext.dialog.hidden&&!formContext.ratioLoading)refreshFormVideoRatio(formContext);
   const formRevision=formContext.formRevision;await formContext.workflowReady;
   if(kind==='video'&&formContext.ratioLoading)await loadFormVideoRatio(formContext);
   if(!generationContextLive(formContext)||formContext.formRevision!==formRevision)throw new Error('生成参数已变更，本次尚未提交。');
   if(formContext.form.checkValidity&&!formContext.form.checkValidity()){formContext.dialog.hidden=false;wbPositionGeneration(formContext);formContext.form.reportValidity();return;}
   wbSaveGenerationDraft(formContext);const data=new FormData(formContext.form);submittedBody=generationBody(data,{...formContext,targets});
   formContext.beforeSubmit=guard;await formContext.submit(data,{targets});if(generationContextLive(formContext))clearWorkbenchGeneration();
  }else{
   const data=new FormData();for(const [name,value] of Object.entries({kind,operation:'generate',scope:'shots',providerId:route.providerId,workflowId:route.workflowId||'',ratio:kind==='video'?await resolveVideoRatio(p):p.ratio}))data.set(name,value);
   const ctx={p,targets,inline:true,direct:true,quickGenerate:true,defaultScope:'shots',beforeSubmit:guard};submittedBody=generationBody(data,ctx);
   await submitGeneration(data,ctx,options);
  }
 }catch(error){
  let message=error.message.replace(/\b(first_frame|last_frame)\b/g,k=>mediaSlotNames[k]||k);
  // Batch insertion is atomic. On input errors, identify every affected shot without creating tasks.
  const budgetBlocked=message.startsWith('项目预算不足');
  if(batch&&!budgetBlocked&&error.status===400&&submittedBody){
   const checks=await Promise.allSettled(targets.map(target=>api('/api/jobs/preview',jsonOptions({...submittedBody,shotIds:[target.id]}))));
   const missing=checks.flatMap((r,i)=>r.status==='rejected'&&r.reason.status===400?[targets[i].title+'：'+r.reason.message]:[]);
   message='本批尚未开始。\n'+(missing.length?missing.join('\n'):message);message=message.replace(/\b(first_frame|last_frame)\b/g,k=>mediaSlotNames[k]||k);
  }
  wbGenerateErrors.set(key,message);
  let ctx=formContext&&generationContextLive(formContext)?formContext:null;
  if(!ctx&&!budgetBlocked&&error.status===400&&stillHere()&&(!generationContextLive(generationContext)||generationContext?.quickGenerate)){openGeneration(options);ctx=wbVideoForm(p,s,batch,kind);}
  if(ctx&&!budgetBlocked){ctx.dialog.hidden=false;const box=ctx.form.querySelector('.dialog-error');box.hidden=false;box.textContent=message;const settings=ctx.form.querySelector('.wb-generation-settings');if(settings)settings.open=true;if(/素材|首帧|尾帧/.test(message)){await ctx.workflowReady;if(generationContextLive(ctx)){const refs=ctx.form.querySelector('[name^="slot-"]')?.closest('details');if(refs)refs.open=true;}}}
  else toast(message,true);
 }finally{keys.forEach(k=>wbGenerating.delete(k));syncWorkbenchGenerateButtons();}
}

function wbUseVersion(s,key,v){
 if(key==='prompt'&&s.prompt?.trim()){
  const fields=['promptDoc','referenceBindings','referenceBindingDecisions','promptParams','splitPlan'],history=s.promptVersions||(s.promptVersions=[]);
  if(!history.some(h=>(h.prompt||h.text)===s.prompt&&fields.every(f=>wbEqual(h[f],s[f])))){
   const saved={id:uid(),prompt:s.prompt,text:s.prompt,label:'切换版本前',manuscript:true,promptOrigin:s.promptOrigin||'manual',createdAt:new Date().toISOString()};
   for(const f of fields)if(s[f]!==undefined)saved[f]=clone(s[f]);history.push(saved);
  }
 }
 s[key]=v.prompt||v.text;v.needsChoice=false;
 if(key==='prompt'){
  delete s.promptDoc;s.promptOrigin=v.promptOrigin||'generated';
  delete s._restoredPrompt;
  if(s.promptOrigin==='imported')s._restoredPrompt={prompt:s.prompt,promptOrigin:s.promptOrigin};
  if(v.promptDoc||v.sourceJobId||v.manuscript)for(const field of ['referenceBindingDecisions','promptParams','splitPlan'])delete s[field];
  for(const field of ['promptDoc','referenceBindings','referenceBindingDecisions'])if(v[field]!==undefined)s[field]=clone(v[field]);
  if(v.referenceBindings)s.referenceIds=[...new Set(v.referenceBindings.map(r=>r.assetId).filter(Boolean))];
  if(v.params||v.promptParams)s.promptParams=clone(v.params||v.promptParams);if(v.splitPlan!==undefined)s.splitPlan=clone(v.splitPlan);
 }
 if(key!=='prompt'||!['manual','imported'].includes(s.promptOrigin))s._generatedFields=[key];else delete s._generatedFields;
}
actions['wb-use-version']=el=>{const s=currentShot(),k=el.dataset.key,v=s[k+'Versions']?.[Number(el.dataset.index)];if(!v)return;wbUseVersion(s,k,v);changed();render();};
actions['wb-restore-base-prompt']=()=>{
 const p=project(),s=currentShot();if(!wbCanRestoreBasePrompt(s))return;
 wbUseVersion(s,'prompt',{prompt:baseCompilePrompt(p,s),promptOrigin:'draft',manuscript:true,
  referenceBindings:clone(s.referenceBindings||[]),referenceBindingDecisions:clone(s.referenceBindingDecisions||{})});
 changed();render();toast('已恢复分镜基础稿；恢复前的提示词保留在版本中。');
};
actions['wb-resolve-generation']=el=>{const s=wbReviewShot(el),key=el.dataset.key;if(!s||!['prompt','blockingPrompt'].includes(key))return;const v=s[key+'Versions']?.find(v=>v.id===el.dataset.version);if(!v?.needsChoice)return;if(el.dataset.choice==='use')wbUseVersion(s,key,v);else if(el.dataset.choice==='keep')v.needsChoice=false;else return;if(!wbReviewLabel(s))wbOpenReviews.delete(wbReviewKey(s));changed();render();};

actions['wb-create-from-source']=el=>{const p=project(),ep=episodeOwner(p),f=ep.scriptFragments.find(f=>f.id===el.dataset.id);if(!f)return;$('#dialog')?.close();const s={id:uid(),title:'新增段落',source:f.text,action:f.text,dialogue:'',opening:'',ending:'',framing:'',duration:6,referenceIds:[],referenceBindings:[],candidates:[],issues:[],selectedId:null};s.scriptLink={fragmentIds:[f.id],baseline:{source:f.text,action:f.text},manual:[]};p.shots.push(s);shotId=s.id;ep.scriptSyncSummary.addedFragments=ep.scriptSyncSummary.addedFragments.filter(x=>x.id!==f.id);changed();render();};
document.addEventListener('change',async e=>{const el=e.target,s=state&&currentShot();if(!s)return;
 if(el.dataset.wbCheck){el.checked?selectedShots.add(el.dataset.wbCheck):selectedShots.delete(el.dataset.wbCheck);render();}
 if(el.dataset.wbMatch&&el.value)await actions['wb-match-asset'](el);
 if(el.matches('[data-wb-source]')&&el.value){s.scriptLink={fragmentIds:[el.value],baseline:Object.fromEntries(Object.keys(wbNames).map(k=>[k,s[k]||''])),manual:[]};changed();await saveNow();render();}
});
document.addEventListener('focusout',()=>setTimeout(flushWorkbenchRefresh,0));
document.addEventListener('close',()=>setTimeout(flushWorkbenchRefresh,0),true);

function workbenchConnections(kind){return serviceConfig.connections.filter(c=>!c.aliasOf&&!c.disabled&&!(kind==='audio'&&voiceDesignTypes.includes(c.type))&&(!kind||pluginKinds('connections',c).includes(kind))&&builtinConnectionEnabled(c,kind));}
function wbGenerationKind(options){return options.operation&&options.operation!=='generate'?'text':(options.assetId?'image':options.kind||'video');}
function wbGenerationKey(p,kind){return 'longlong.workbench-generation.'+(session?.user?.id||'local')+'.'+p.id+'.'+kind;}
function workbenchAudioDefault(){
 const connections=workbenchConnections('audio'),ready=connections.filter(c=>c.keyConfigured!==false);
 const preferred=builtinAccount(builtinById('builtin-doubao-tts')||{connectionIds:[]})?.id;
 const c=ready.find(c=>c.type==='doubao-tts'&&c.id===preferred)||ready.find(c=>c.type==='doubao-tts')||ready.find(c=>c.type==='openai');
 if(c)return {providerId:c.id,workflowId:''};
 const w=serviceConfig.workflows.find(w=>w.id==='builtin-autodl-tts'),account=connections.find(c=>c.id===storyboardAccountId(w?.connectionId));
 return w&&account&&generationRouteCompatible(w,account,'audio')?{providerId:account.id,workflowId:w.id}:null;
}
function workbenchGenerationDefaults(p,options){
 const kind=wbGenerationKind(options),connections=workbenchConnections(kind);let saved;
 try{saved=JSON.parse(localStorage.getItem(wbGenerationKey(p,kind)));}catch{}
 if(options.providerId)return options;
 if(kind==='audio'&&!saved){const audio=workbenchAudioDefault();if(audio)return {...options,...audio,chooseConnection:false};}
 const ready=connections.filter(c=>connectionRouteReady(c,kind));
 // Colleagues cannot see or change the model, so the system picks one that works: their last working choice, else the
 // first ready connection that can run on its own (a workflow-based one only when it has a workflow to run).
 const staff=typeof isAdmin==='function'&&!isAdmin();
 const own=c=>readyConnectionWorkflows(c,kind);
 const runnable=c=>!['comfyui','runninghub'].includes(c.type)||own(c).length>0;
 const remembered=saved&&connections.find(c=>c.id===saved.providerId);
 const c=staff?(remembered&&ready.includes(remembered)&&runnable(remembered)?remembered:ready.find(runnable)||null):saved?remembered:ready.length===1?ready[0]:connections.length===1?connections[0]:null;
 const choices=serviceConfig.workflows.filter(w=>generationRouteCompatible(w,c,kind));
 const mine=own(c);
 const workflowId=saved&&c===remembered&&choices.some(w=>w.id===saved.workflowId)?saved.workflowId:['comfyui','runninghub'].includes(c?.type)&&(mine.length===1||staff&&mine.length)?mine[0].id:'';
 return {...options,providerId:c?.id||'',workflowId,chooseConnection:!c||['comfyui','runninghub'].includes(c.type)&&!workflowId};
}
function saveWorkbenchGeneration(p,kind,body){
 localStorage.setItem(wbGenerationKey(p,kind),JSON.stringify({providerId:body.providerId,workflowId:body.workflowId||''}));
}
function rememberWorkbenchGeneration(p,options,body){
 try{saveWorkbenchGeneration(p,body.kind||wbGenerationKind(options),body);}catch{}
}
function wbVideoRatioField(value,custom=false,personal=true){
 const ratios=[...new Set(['16:9','9:16','1:1','4:3','3:4','21:9',value])];
 return `<div class="field wb-video-ratio" data-ratio-personal="${personal}"><label><span>画面比例 <small class="hint" data-generation-ratio-note ${personal?'':'hidden'}>仅自己</small></span>${custom?`<input name="ratio" value="${esc(value)}" placeholder="例如 16:9">`:`<select name="ratio">${ratios.map(r=>`<option value="${esc(r)}" ${r===value?'selected':''}>${esc(r)}</option>`).join('')}</select>`}</label><button type="button" class="text-button" data-action="wb-toggle-ratio-input">${custom?'常用比例':'自定义比例'}</button></div>`;
}
actions['wb-toggle-ratio-input']=el=>{
 const ctx=generationContext;if(!generationContextLive(ctx))return;
 const wrapper=el.closest('.wb-video-ratio'),field=wrapper?.querySelector('[name="ratio"]');if(!field||field.disabled||field.form!==ctx.form)return;
 try{const ratio=generationRatioValue(field.value);wrapper.outerHTML=wbVideoRatioField(ratio,field.tagName==='SELECT',wrapper.dataset?.ratioPersonal!=='false');ctx.form.querySelector('[name="ratio"]')?.focus();}catch(error){field.setCustomValidity?.(error.message);field.reportValidity?.();}
};
function workbenchGenerationContents({p,options,targets,conns,text,op,board}){
 const c=conns.find(c=>c.id===options.providerId),kind=wbGenerationKind(options),route=storyboardSelection(p),single=targets.length===1;
 const scope=targets.length?'shots':'episode',basicVideo=kind==='video'&&options.quickGenerate;
 const scopeLabel=options.episodeGenerate?`本集参数 · ${targets.length} 镜`:single?targets[0].title:targets.length?`已选 ${targets.length} 镜`:`当前集 ${p.shots.length} 镜`;
 const videoRoute=op==='prompt'&&route.c?` · 按 ${route.c.name}${route.w?' / '+route.w.name:''} 编写`:'';
 const target=op==='prompt'?`<details class="advanced" data-admin-only><summary>调整提示词的目标视频路线</summary><div class="two-col"><label class="field"><span>视频模型</span><select name="targetProviderId"><option value="">通用视频描述</option>${optionList(workbenchConnections('video'),route.providerId)}</select></label><label class="field"><span>视频工作流</span><select name="targetWorkflowId"><option value="">模型默认设置</option>${workflowOptions(route.workflowId,'video')}</select></label></div><div class="four-col">${optionalInput('模型','tModel')}${optionalInput('分辨率','tResolution')}${optionalInput('模式','tMode')}${optionalInput('统一时长 / 秒（留空跟随每镜）','tDuration','','number')}</div></details>`:'';
 const preview='<button type="button" class="text-button" data-action="preview-generation" data-admin-only>预览发送内容和费用</button><div id="generation-preview" data-admin-only></div>';
 const routeText=wbAdmin()?(c?.name||'选择模型后即可开始')+(!text&&options.workflowId?' / '+(serviceConfig.workflows.find(w=>w.id===options.workflowId)?.name||''):'')+videoRoute:'';
 const pictureText=!text?(kind==='video'?videoRatioPreference(p).value||'正在读取画幅':p.ratio)+(kind==='video'?' · '+(single?'计划 '+targets[0].duration+' 秒':'时长跟随每镜'):''):'';
 const summary=`<p class="wb-generation-summary"><strong>${esc(scopeLabel)}</strong><span>${esc([routeText,pictureText].filter(Boolean).join(' · '))}</span></p>`;
 return `${basicVideo?'':summary}<input type="hidden" name="kind" value="${kind}"><input type="hidden" name="operation" value="${op}"><input type="hidden" name="scope" value="${scope}">${text?optionalInput('补充要求（可选）','instruction',''):''}${!conns.length?`<p class="hint">${wbAdmin()?'还没有可用的模型连接，请先配置一次。':'这项生成还没设置好，请联系管理员。'}</p>`:''}<details class="wb-generation-settings" ${(options.quickGenerate||options.chooseConnection)&&conns.length?'open':''}><summary>${options.quickGenerate?'本次参数':'模型与参数'}</summary><label class="field" data-admin-only ${board?'hidden':''}><span>${text?'文字模型':kind==='image'?'图片模型':'视频模型'}</span><select name="providerId" required><option value="">选择模型</option>${optionList(conns,options.providerId||'')}</select></label><label class="field" data-admin-only ${text||board?'hidden':''}><span>工作流</span><select name="workflowId"><option value="">模型默认设置</option>${workflowOptions(options.workflowId||'')}</select></label>${basicVideo?`${generationRatioField(p,true)}<div class="two-col">${optionalInput('分辨率（留空沿用路线）','resolution')}${optionalInput(single?'时长 / 秒（留空跟随这一镜）':'统一时长 / 秒（留空跟随每镜）','duration','','number')}</div>`:!text?`<div class="four-col">${generationRatioField(p,kind==='video')}${optionalInput('分辨率（留空沿用路线）','resolution')}${kind==='video'?optionalInput('统一时长 / 秒（留空跟随每镜）','duration','','number'):''}</div>`:''}<div id="workflow-generation-fields"></div>${target}<details class="advanced" data-admin-only><summary>${basicVideo?'更多设置':'完整提示词与附加参数'}</summary>${basicVideo?'<div data-generation-extra></div>':''}${!text?optionalInput('模型（留空沿用连接）','model'):''}${optionalInput(text?'附加上下文（可选）':'完整提示词（留空使用当前正文）','prompt')}<label class="field"><span>附加参数（JSON 格式）</span><textarea name="parameters" rows="3">{}</textarea></label>${basicVideo?preview:''}</details>${basicVideo?'':preview}</details>${basicVideo&&(options.batchGenerate||options.episodeGenerate)?summary:''}${op==='prompt'&&!options.batchOptimize&&wbHasPrompt(targets[0])?'<button type="button" class="text-button" data-action="wb-regenerate">按镜头重新生成（不沿用现稿）</button>':''}${options.quickOptimize||options.quickGenerate?'':`<p class="hint">${text?'完成后自动回填；期间有内容改动时，在本镜选择保留哪一版。':'沿用本镜提示词与参考，完成后自动加入版本。'}</p>`}`;
}
function syncWorkbenchGenerationSummary(ctx){
 if(!ctx?.inline||!generationContextLive(ctx))return;
 syncGenerationOutput(ctx);
 const form=ctx.form,summary=form.querySelector('.wb-generation-summary span');if(!summary)return;
 const value=name=>form.querySelector('[name="'+name+'"]')?.value;
 const c=serviceConfig.connections.find(c=>c.id===value('providerId')),w=serviceConfig.workflows.find(w=>w.id===value('workflowId'));
 const parts=[c?.name||'选择模型后即可开始'];if(w)parts.push(w.name);
 if(c?.type==='dreamina-cli'&&value('kind')==='video'){
  const field=form.querySelector('[name="gen-wf-model"]');
  if(field?.value)parts.push(field.selectedOptions[0]?.textContent||field.value);
 }
 if(value('operation')==='prompt'){const target=serviceConfig.connections.find(c=>c.id===value('targetProviderId')),workflow=serviceConfig.workflows.find(w=>w.id===value('targetWorkflowId'));parts.push(target?'按 '+target.name+(workflow?' / '+workflow.name:'')+' 编写':'通用视频描述');}
 if(value('kind')!=='text')parts.push(ctx.ratioLoading?'正在读取画幅':value('ratio')||ctx.p.ratio);
 if(value('kind')==='video')parts.push(videoResolutionSummary(c,{videoQuality:value('gen-wf-videoQuality'),resolution:value('gen-wf-resolution'),size:value('gen-wf-size')}).text);
 if(value('kind')==='video'){const duration=value('gen-wf-duration')||value('duration');parts.push(duration?duration+' 秒':ctx.targets.length===1?'计划 '+ctx.targets[0].duration+' 秒':'时长跟随每镜');}
 summary.textContent=parts.join(' · ');
 wbRefreshNextSettings();
}
function syncWorkbenchStoryboardRoute(p,route){
 const ctx=generationContext;if(!ctx?.inline||ctx.p!==p||!generationContextLive(ctx))return;
 const video=ctx.quickGenerate&&ctx.kind==='video',prompt=ctx.quickOptimize&&ctx.op==='prompt';
 if(!video&&!prompt)return;
 const prefix=prompt?'target':'',provider=ctx.form.querySelector(`[name="${prefix?prefix+'ProviderId':'providerId'}"]`),workflow=ctx.form.querySelector(`[name="${prefix?prefix+'WorkflowId':'workflowId'}"]`);
 // A deliberately different prompt target remains a per-operation override.
 const follows=video||provider?.value===ctx.storyboardRoute?.providerId&&workflow?.value===ctx.storyboardRoute?.workflowId;
 ctx.storyboardRoute={providerId:route.providerId,workflowId:route.workflowId};
 if(!follows)return;
 if(video)wbPrepareGenerationRouteChange(ctx);
 if(provider)provider.value=route.providerId;if(workflow)workflow.value=route.workflowId;
 const error=ctx.form.querySelector('.dialog-error');if(error){error.hidden=true;error.textContent='';}
 invalidateGenerationPreview(ctx.form);
 if(video){ctx.workflowReady=syncWorkflowGeneration(ctx);ctx.workflowReady=wbRestoreGenerationDraft(ctx);}
 syncWorkbenchGenerationSummary(ctx);
}
function openWorkbenchGeneration(title,contents,submitLabel,callback,options={}){
 const box=$('#wb-generation'),host=wbGenerationHost(options);if(host){host.append(box);if(host.matches('[data-wb-first-frame]'))host.open=true;}box.hidden=false;box.dataset.generationKind=wbGenerationKind(options);box.innerHTML=`<form><div class="section-title"><h3>${esc(title)}</h3><button type="button" class="text-button" data-action="wb-close-generation">收起</button></div>${contents}<p class="dialog-error inline-error" hidden></p>${options.quickGenerate&&wbGenerationKind(options)==='video'&&!options.batchGenerate&&!options.episodeGenerate?'':(options.quickOptimize||options.quickGenerate)&&submitLabel?`<p class="hint">${options.quickGenerate?(options.episodeGenerate?'修改的参数会用到本集每一镜，之后仍可单独调整。沿用每一镜的提示词和参考，点上方生成按钮补齐没有视频的镜头。':options.batchGenerate?'沿用每镜提示词和参考，参数对本批生效。调整后点「生成所选」。':options.kind==='image'?'沿用本镜首帧描述和参考。调整后点上方「生成首帧图」。':'修改后直接用于下一次生成。'):options.batchOptimize?'调整后点上方批量提示词按钮，完成后自动写入各镜。':options.operation==='blocking'?'选项仅用于本次；填写后点上方「AI 优化首帧描述」。':'填写后点上方提示词按钮，完成后自动写入本镜。'}</p>`:`<div class="dialog-actions">${submitLabel?`<button type="submit" class="button primary">${submitLabel}</button>`:'<button type="button" class="button primary" data-action="go-connections">配置模型连接</button>'}</div>`}</form>`;
 $('form',box).onsubmit=async e=>{e.preventDefault();if(options.quickOptimize)return actions[options.batchOptimize?'wb-batch-write':options.operation==='blocking'?'wb-blocking-optimize':'wb-optimize']();if(options.quickGenerate)return actions[options.episodeGenerate?'wb-episode-generate':options.batchGenerate?'wb-batch-generate':options.kind==='image'?'wb-image-generate':'wb-generate']();const button=$('[type="submit"]',box),error=$('.dialog-error',box);error.hidden=true;button.disabled=true;try{await callback(new FormData(e.target));box.hidden=true;box.replaceChildren();render();}catch(err){error.hidden=false;error.textContent=err.message;const settings=box.querySelector('.wb-generation-settings');if(settings)settings.open=true;button.disabled=false;}};
 const pinnedHost=host?.matches('.wb-episode-generate-area,.wb-batch-area');
 if(!options.quickOptimize&&!options.quickGenerate||pinnedHost)box.scrollIntoView({block:'nearest',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
}
function clearWorkbenchGeneration(){wbSaveGenerationDraft();const box=$('#wb-generation');box.hidden=true;box.replaceChildren();generationContext=null;syncWorkbenchOptimizeButtons();syncWorkbenchGenerateButtons();if(wbRefreshPending){wbRefreshPending=false;render();}}
actions['wb-close-generation']=()=>{wbSaveGenerationDraft();if((generationContext?.quickOptimize||generationContext?.quickGenerate)&&generationContextLive(generationContext)){generationContext.dialog.hidden=true;syncWorkbenchOptimizeButtons();syncWorkbenchGenerateButtons();}else clearWorkbenchGeneration();};
function dismissWorkbenchOptions(event){
 const ctx=generationContext;
 if(!(ctx?.quickOptimize||ctx?.quickGenerate)||!generationContextLive(ctx)||ctx.dialog.hidden)return;
 const trigger=event.target.closest?.('[aria-expanded="true"]');
 if(event.type==='click'&&(PopupDismiss.contains(ctx.dialog,event.target)||trigger&&/^(wb-(?:(?:batch|episode)-)?(?:optimize|generate)|wb-image|wb-blocking)-options$/.test(trigger.dataset.rowAction||trigger.dataset.action||'')))return;
 if(event.type==='click'&&ctx.quickGenerate&&ctx.kind==='video'){
  const button=event.target.closest?.('[data-action]'),action=button?.dataset.rowAction||button?.dataset.action;
  const submit=ctx.episodeGenerate?'wb-episode-generate':ctx.batchGenerate?'wb-batch-generate':'wb-generate';
  if(action===submit&&(ctx.batchGenerate||button.dataset.shot===ctx.targets[0]?.id))return;
 }
 if(event.type==='keydown'){
  if(event.key!=='Escape'||event.isComposing||event.defaultPrevented||document.querySelector('.select-menu, .prompt-suggestions, .prompt-replace, dialog[open]'))return;
  event.preventDefault();
 }
 actions['wb-close-generation']();
}
// Capture before select-menu removes its portaled option list on selection.
document.addEventListener('click',dismissWorkbenchOptions,true);
document.addEventListener('keydown',dismissWorkbenchOptions);
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!e.isComposing&&!e.defaultPrevented&&wbExpandedPrompt&&!document.querySelector('.select-menu, .prompt-suggestions, dialog[open]')){e.preventDefault();wbExpandedPrompt=null;render();$('.prompt-editable')?.focus?.({preventScroll:true});}});
function wbAutoSaveVideo(j){return j.kind==='video'&&jobCanSaveCandidate(j);}
async function pollWorkbench(){
 const deleting=()=>typeof projectDeletionPending!=='undefined'&&projectDeletionPending;
 if(wbPolling||wbMutation||typeof productionApplying!=='undefined'&&productionApplying||!state||!state.projects.length||document.hidden||deleting()||page!=='board'&&!(typeof productionScopeJobs==='function'&&['script','assets','canvas','tasks','plugins'].includes(page))&&!jobs.some(j=>j.operation!=='prompt_localize'&&j.request?.sourcePolicy!=='storyboard-faithful-v1'&&!j.request?.autoApplyPrompt&&j.autoAdopt&&!j.discarded&&(j.applyStatus!=='needs_review'||wbAutoSaveVideo(j))&&!j.applied&&!j.autoAdoptError))return;
 const pollState=state,pollRevision=revision,pollSession=resourcePollSession,hadServiceError=!!serviceError;
 let pollChanged=false;
 wbPolling=true;
 try{
  const jr=await api('/api/jobs',{onlyChanges:true});
  if(deleting()||pollSession!==resourcePollSession||state!==pollState||revision!==pollRevision||typeof productionApplying!=='undefined'&&productionApplying)return;
  if(!jr)noteJobListRead();
  if(jr){jobs=mergePolledJobs(jr);acceptResourcePoll('/api/jobs',jr);pollChanged=true;}serviceError='';if(typeof productionFetchError!=='undefined')productionFetchError='';for(const j of jobs){if(j.applied||j.applyStatus==='needs_review'&&wbAutoSaveVideo(j)&&!j.error)wbAdoptErrors.delete(j.id);j.autoAdoptError=wbAdoptErrors.get(j.id);}
  const ready=jobs.filter(j=>j.operation!=='prompt_localize'&&j.request?.sourcePolicy!=='storyboard-faithful-v1'&&!j.request?.autoApplyPrompt&&j.autoAdopt&&!j.discarded&&(j.applyStatus!=='needs_review'||wbAutoSaveVideo(j))&&j.status==='done'&&!j.applied&&!j.error&&!j.autoAdoptError&&!(typeof storyboardPendingDraft==='function'&&storyboardPendingDraft(j))&&state.projects.some(p=>p.id===j.projectId));
  if(ready.length){await saveNow();if(deleting()||state!==pollState||typeof productionApplying!=='undefined'&&productionApplying)return;const baseline=clone(state);let release;wbMutation=new Promise(resolve=>release=resolve);try{for(const j of ready){try{const r=await api('/api/jobs/'+encodeURIComponent(j.id)+'/action',jsonOptions({action:'apply'}));Object.assign(j,r.job);if(j.adoption?.active===false)toast('新分镜已保存为另一方案，当前修改已保留。');}catch(e){j.autoAdoptError=e.message;wbAdoptErrors.set(j.id,e.message);const fresh=await api('/api/jobs');Object.assign(j,(fresh.jobs||[]).find(x=>x.id===j.id)||{});}}const wr=await api('/api/state');revision=wr.revision;media=wr.media;acceptWorkbenchSave(baseline,wr.state);}finally{wbMutation=null;release();}}
  // Another window may already have saved a completed job. Its applied flag
  // is not enough: load the corresponding workspace before claiming it is visible.
  if(!ready.length&&!dirty&&!saving&&!conflict){
   const atRevision=revision;
   const wr=await api('/api/state',{onlyChanges:true});
   if(wr&&!deleting()&&state===pollState&&revision===atRevision&&!dirty&&!saving&&!conflict&&wr.state){
    acceptResourcePoll('/api/state',wr);media=wr.media||[];pollChanged=true;
    if(wr.revision>revision){
    const baseline=clone(state);revision=wr.revision;acceptWorkbenchSave(baseline,wr.state);
    }
   }
  }
  if(typeof refreshProductionActivity!=='function')document.querySelectorAll('[data-wb-job-shot]').forEach(box=>{const s=project().shots.find(s=>s.id===box.dataset.wbJobShot);if(s)wbRefreshJobList(box,s);});
 }catch(e){serviceError=e.message;pollChanged=true;if(typeof productionFetchError!=='undefined')productionFetchError='连接暂时中断，后台任务会保留：'+e.message;const box=$('[data-wb-job-shot="'+currentShot()?.id+'"]');if(box)box.textContent='任务状态暂未刷新：'+e.message;}
 finally{wbPolling=false;wbCheckFilterRefresh();flushWorkbenchRefresh();syncWorkbenchOptimizeButtons();syncWorkbenchGenerateButtons({refreshProgress:typeof refreshProductionActivity!=='function'});if(typeof refreshProductionActivity==='function')refreshProductionActivity();if(page==='assets'&&typeof loadAssetSourceStatus==='function')loadAssetSourceStatus();if(page==='canvas'&&pollChanged&&typeof refreshFreeGeneration==='function')refreshFreeGeneration();if(page==='tasks'&&(pollChanged||hadServiceError)){if(document.querySelector('.select-menu')?.isConnected)pageRenderPending=true;else render();}}
}
setInterval(()=>{
 if(!state&&typeof homeSummary!=='undefined'&&homeSummary&&!document.hidden){
   openProjectHome(true).catch(e=>toast(e.message,true));return;
 }
 pollWorkbench();
},4000);

function wbAudioPanel(s){
 const m=getMedia(s.audioMediaId),versions=s.audioVersions||[];
 return `<section class="wb-audio-panel"><div class="section-title"><h3>本镜配音</h3><button class="button subtle small" data-action="wb-audio-generate" data-shot="${s.id}">生成配音</button></div>${m?renderMedia(m):'<p class="hint">用台词和人物音色生成配音，可在导出时使用。</p>'}${versions.length?`<label class="field"><span>配音版本</span><select data-wb-audio-version="${s.id}"><option value="">选择已有配音</option>${versions.map((v,i)=>`<option value="${esc(v.mediaId)}" ${v.mediaId===s.audioMediaId?'selected':''}>版本 ${i+1} · ${esc(getMedia(v.mediaId)?.name||'音频')}</option>`).join('')}</select></label>`:''}</section>`;
}
actions['wb-audio-generate']=el=>{
 if(!wbActivateShot(el.dataset.shot))return;
 if(!workbenchConnections('audio').length){if(typeof isAdmin==='function'&&!isAdmin())return toast('还没有可用的配音服务，请联系管理员配置。');navigate('plugins');return toast('请先配置配音服务。');}
 openGeneration(workbenchGenerationDefaults(project(),{current:true,kind:'audio'}));
};
document.addEventListener('change',e=>{if(e.target.matches('[data-wb-audio-version]')){
 const s=project().shots.find(s=>s.id===e.target.dataset.wbAudioVersion),id=e.target.value;
 if(!s||!id||!s.audioVersions?.some(v=>v.mediaId===id))return;
 s.audioMediaId=id;s.edit={...s.edit,audioSource:'independent',audioMediaId:id,audioOffset:s.audioOffset||0};changed();render();
}});

function wbSyncReferenceButtons(){
 document.querySelectorAll('[data-row-action="wb-match-references"]').forEach(button=>{
  const s=project().shots.find(s=>s.id===button.dataset.shot),busy=s&&wbMatchingReferences.has(wbReviewKey(s));
  button.disabled=!!busy;button.innerHTML=`<span data-wb-prompt-help="${s?.id||''}">${busy?'正在匹配…':s?wbPromptHelp(s):'自动匹配角色和场景'}</span>`;
 });
}
actions['wb-match-references']=async el=>{
 const p=project(),s=p.shots.find(s=>s.id===el.dataset.shot);if(!s)return;
 const key=wbReviewKey(s);if(wbMatchingReferences.has(key))return;
 const workspace=state,episodeId=p.activeEpisodeId,planId=episodeOwner(p)?.activePlanId,sessionAtStart=resourcePollSession;
 wbMatchingReferences.add(key);wbSyncReferenceButtons();let release;
 try{
  await saveNow();
  if(state!==workspace||resourcePollSession!==sessionAtStart||project()!==p||p.activeEpisodeId!==episodeId||episodeOwner(p)?.activePlanId!==planId||!p.shots.some(shot=>shot.id===s.id))throw Error('分集或方案已切换，请在当前镜头重新补全引用。');
  const baseline=clone(state);wbMutation=new Promise(resolve=>release=resolve);
  const r=await api('/api/assets/auto-bind',jsonOptions({projectId:p.id,episodeId,scope:'current',shotId:s.id,revision,preview:false}));
  if(state!==workspace||resourcePollSession!==sessionAtStart)return;
  revision=r.revision;acceptWorkbenchSave(baseline,r.state);
  const report=r.shots?.[0],pending=(report?.ambiguous?.length||0)+(report?.unmapped?.length||0)+(report?.unresolved?.length||0);
  toast(`${s.title}：${r.addedCount?'已补全 '+r.addedCount+' 个引用':r.formattedCount?'已更新引用':'引用已是最新'}${pending?'；'+pending+' 项名称待匹配，可在提示词的「···」里用「@ 引用角色和场景」选择。':'。'}`);
 }catch(error){toast(error.message,true);}
 finally{if(release){wbMutation=null;release();}wbMatchingReferences.delete(key);if(state)wbSyncReferenceButtons();}
};
