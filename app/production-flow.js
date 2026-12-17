'use strict';
// Creation stays beside its source. The durable jobs API remains the execution layer.
const productionExpanded=new Set(),productionPreviews=new Map(),productionErrors=new Map(),productionBusy=new Set();
let productionFetchError='',productionApplying=false,productionRecentId='';
let productionRestoredPage=false;
const productionAssetPreviews=new Map();
const productionPromptSources=new Map();
const productionAssetVersion=j=>[j.result?.text??null,j.partial||''];
const productionSameVersion=(a,b)=>a?.[0]===b?.[0]&&a?.[1]===b?.[1];
function productionCachePut(cache,id,value){
 cache.delete(id);cache.set(id,value);
 while(cache.size>8){const oldest=cache.keys().next().value;cache.delete(oldest);productionExpanded.delete(oldest);}
}
function pruneProductionCaches(){
 const ids=new Set(jobs.filter(j=>j.projectId===project()?.id).map(j=>j.id));
 for(const cache of [productionPreviews,productionAssetPreviews,productionPromptSources,productionErrors,productionExpanded])for(const id of cache.keys())if(!ids.has(id))cache.delete(id);
}
function productionPromptSourceReview(j){
 const cached=productionPromptSources.get(j.id);
 return cached&&cached.revision===revision&&cached.sourceHash===(jobFidelityComparison(j)?.sourceHash||'')?cached.data:null;
}
function productionAssetReview(j){
 const cached=productionAssetPreviews.get(j.id);
 if(cached&&!productionSameVersion(cached.version,productionAssetVersion(j))){productionAssetPreviews.delete(j.id);productionExpanded.delete(j.id);return null;}
 return cached?.data;
}
const productionPages=['script','assets','board','canvas','export'];
// Pages that no longer exist; old links and remembered pages land on 分镜出片.
const retiredProjectPages=['review','overview'];
// Admin pages (AI services, system prompts, settings) are not part of a staff member's project.
const productionAdminPages=['settings','plugins','prompts'];
const rememberedWorkspacePages=[...productionPages,'prompts'];
function productionPageKey(p=project()){return 'longlong.project-page.'+(session?.user?.id||'local')+'.'+p?.id;}
function productionRememberPage(){
 if(!state||!project()||!rememberedWorkspacePages.includes(page))return;
 try{localStorage.setItem(productionPageKey(),page);}catch{}
}
function productionSavedPage(p){
 try{const saved=localStorage.getItem(productionPageKey(p));if(retiredProjectPages.includes(saved))return 'board';if(rememberedWorkspacePages.includes(saved))return saved;}catch{}
 return p.shots.length?'board':'script';
}
// Page and project changes are browser history entries, so back and forward stay inside the app.
// Loading and restoring replace the current entry; following back or forward writes nothing until it is done,
// and the render inside navigate leaves the new entry to navigate.
// Each entry carries its position. A back or forward the app does not follow (an open dialog, a failed save)
// is undone with history.go, which keeps every entry; writing over it would lose one.
let productionRouteFromHistory=false,productionRouteQueued=false,productionNavigating=0;
function productionHistoryPosition(){try{const at=window.history?.state?.longlongIndex;return Number.isInteger(at)?at:null;}catch{return null;}}
let productionHistoryIndex=productionHistoryPosition()??0,productionHistoryReturn=null;
function productionRouteHash(){const p=state&&project();return page==='home'||!p?'#home':'#project='+encodeURIComponent(p.id)+'&page='+encodeURIComponent(page);}
function productionWriteRoute(push=false){
 if(productionRouteFromHistory||productionNavigating&&!push)return;
 try{
  const hash=productionRouteHash(),same=window.location.hash===hash;
  if(same&&productionHistoryPosition()===productionHistoryIndex)return;
  if(push&&!same)window.history.pushState({longlongIndex:++productionHistoryIndex},'',hash);
  else window.history.replaceState({longlongIndex:productionHistoryIndex},'',hash);
 }catch{}
}
// Moves back to the entry at position `to`; its popstate is expected and ignored.
function productionHistoryGo(to){
 if(!Number.isInteger(to)||to===productionHistoryIndex)return false;
 try{
  const delta=to-productionHistoryIndex;
  productionHistoryReturn=to;productionHistoryIndex=to;window.history.go(delta);return true;
 }catch{productionHistoryReturn=null;return false;}
}
// After a back or forward that did not happen on screen, show the entry that is on screen again.
function productionReturnToEntry(from){if(!productionHistoryGo(from))productionWriteRoute();}
function productionReadRoute(){
 try{
  const route=new URLSearchParams(window.location.hash.slice(1)),p=state?.projects.find(p=>p.id===route.get('project')),asked=route.get('page'),next=retiredProjectPages.includes(asked)||productionAdminPages.includes(asked)&&typeof isAdmin==='function'&&!isAdmin()?'board':asked;
  return p&&[...rememberedWorkspacePages,'settings','tasks','plugins'].includes(next)?{project:p,page:next}:null;
 }catch{return null;}
}
function productionRestoreRoute(){
 if(!window.location)return;
 const route=productionReadRoute();
 page=route?route.page:'home';if(route)state.activeProjectId=route.project.id;
 productionWriteRoute();
}
// A second back or forward during a project switch is followed once the switch is done. When the page cannot
// change (a save fails, another switch is running), the entry still on screen is shown again and the one
// asked for stays in history, so the same back works once the problem is gone.
async function productionFollowRoute(from){
 if(productionRouteFromHistory){productionRouteQueued=true;return;}
 productionRouteFromHistory=true;
 let reached=false;
 try{
  do{
   productionRouteQueued=false;
   const route=productionReadRoute();
   if(!route){if(page!=='home')await actions.projects();}
   else if(route.project!==project())await projectNavigation(()=>{state.activeProjectId=route.project.id;resetProjectSelection();navigate(route.page);});
   else if(route.page!==page)navigate(route.page);
  }while(productionRouteQueued);
  const route=productionReadRoute();
  reached=route?route.project===project()&&route.page===page:page==='home';
 }finally{
  productionRouteFromHistory=false;
  if(reached)productionWriteRoute();else productionReturnToEntry(from);
 }
}
window.addEventListener('popstate',()=>{
 const at=productionHistoryPosition(),from=productionHistoryIndex;
 if(productionHistoryReturn!==null&&at===productionHistoryReturn){productionHistoryReturn=null;return;}
 productionHistoryReturn=null;if(at!==null)productionHistoryIndex=at;
 if(!state){if(new URLSearchParams(window.location.hash.slice(1)).has('project')&&typeof openHomeRoute==='function')openHomeRoute(from);return;}
 // Back over an open dialog or picture closes it first and keeps the page under it, with the entries on both sides.
 const dialog=[...document.querySelectorAll('dialog[open]')].at(-1),lightbox=document.querySelector('.lightbox:not([data-closing])');
 if(dialog||lightbox){
  if(!productionHistoryGo(from)){
   // An entry without a position (typed into the address bar) cannot be undone; the page is added again instead.
   try{window.history.pushState({longlongIndex:++productionHistoryIndex},'',productionRouteHash());}catch{}
  }
  if(lightbox)(typeof closeLightbox==='function'?closeLightbox(lightbox):lightbox.remove());else if(typeof requestDialogClose==='function')requestDialogClose(dialog);
  return;
 }
 productionFollowRoute(from).catch(e=>toast(e.message,true));
});
function navigate(next){
 const blocked=productionAdminPages.includes(next)&&typeof isAdmin==='function'&&!isAdmin();
 if(blocked&&typeof toast==='function')toast('这项设置由管理员负责，请联系管理员。');
 const target=retiredProjectPages.includes(next)||blocked?'board':next;
 productionNavigating++;
 try{
  const back=wbCapturePageReturn(target);
  page=target;
  render();
  wbRestorePageReturn(target,back);
 }finally{productionNavigating--;}
 productionRememberPage();
 productionWriteRoute(true);
}
function productionOutcome(j){
 if(jobFidelityCandidate(j))return {place:'本镜保真提示词候选',effect:'按本次分镜整理，当前提示词保留；核对后可明确采用',apply:'采用保真候选',next:'board',nextLabel:'查看本镜'};
 if(j.assetId&&j.kind==='audio')return {place:'资产声音版本',effect:'保存音色并绑定到角色；期间更换过声音时保留当前选择',apply:'采用音色',next:'assets',nextLabel:'试听角色声音'};
 if(j.canvasNodeId)return {place:'原画布节点',effect:'完成后直接更新节点，旧结果保留在节点历史',apply:'采用到节点',next:'canvas',nextLabel:'回到画布'};
 if(j.assetId)return j.operation==='asset_prompt'?{place:'资产生图词',effect:'完成后保存新版本；期间有修改则保留当前稿',apply:'采用生图词',next:'assets',nextLabel:'生成这张参考图'}:{place:'资产造型版本',effect:'新增候选版本；已有参考图保持，无参考图时使用首个结果',apply:'加入资产版本',next:'assets',nextLabel:'查看资产版本'};
 return ({asset_relations:{place:'人物与物品关系',effect:'按剧情整理逐镜状态和参考，完成后继续写词',apply:'保存关系',next:'board',nextLabel:'查看本集分镜'},reference_align:{place:'镜头资产引用',effect:'补全名称对应，保留原文字句和已选版本',apply:'保存引用',next:'board',nextLabel:'查看镜头引用'},novel:{place:'新的改编分集',effect:'完成后直接新建分集，原剧本保留',apply:'创建改编分集',next:'script',nextLabel:'打开改编分集'},split:{place:'本集分镜',effect:'生成成功后直接显示新内容',apply:'保存分镜',next:'board',nextLabel:'打开分镜出片'},assets:{place:'项目角色和场景',effect:'加入新资产并合并同名条目，已有参考版本保留',apply:'加入「角色和场景」',next:'assets',nextLabel:'准备人物与场景参考'},memory:{place:'故事记忆',effect:'保存新版本；期间有修改则保留当前稿',apply:'采用故事记忆',next:'script',nextLabel:'返回剧本'},prompt:{place:'本镜视频提示词',effect:'保存新版本；期间有修改则并排选择，旧稿可恢复',apply:'采用提示词',next:'board',nextLabel:'查看提示词并生成'},blocking:{place:'本镜首帧描述',effect:'保存新版本；期间有修改则并排选择',apply:'采用首帧描述',next:'board',nextLabel:'查看首帧描述'}})[j.operation]||(j.kind==='audio'?{place:'本镜配音版本',effect:'完成后使用新配音，旧配音保留；期间有修改则保留当前配音',apply:'采用配音',next:'board',nextLabel:'试听本镜配音'}:{place:'本镜候选区',effect:'新增候选，当前选用画面保持',apply:'加入镜头候选',next:'board',nextLabel:'预览并选用候选'});
}
function productionContract(j){const o=productionOutcome(j),tag=j.applied?'已采用':j.discarded?'已搁置':j.status==='done'?(j.autoAdopt&&!jobFidelityCandidate(j)&&!j.autoAdoptError&&!batchValidationError(j)&&j.applyStatus!=='needs_review'?'正在回填':'未采用'):j.autoAdopt?'完成后回填':'完成后保存';return `<div class="production-contract"><span>${icon(j.kind==='text'?'script':'studio',18)}</span><div><strong>${esc(o.place)}</strong><small>${esc(o.effect)}</small></div><span class="production-version-tag">${tag}</span></div>`;}
function productionResultSource(j){
 if(j.kind!=='text')return '';
 const t=j.request?.template,id=t?.effectivePresetId||t?.presetId;
 const name=({'qingyu-0.3.74':'轻语','longlong-h3-batch-v1':'龙龙 H3（实验）'})[id]||t?.name||id||'模板未记录';
 const date=new Date(j.createdAt||NaN),time=Number.isFinite(date.getTime())?date.toLocaleString('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'时间未记录';
 const edited=t?.modules?.some(m=>m.origin&&m.origin!=='builtin')||t?.common?.origin&&!['builtin','none'].includes(t.common.origin);
 return `<div class="production-result-source"><span>生成模板：${esc(name)}${t?.version?' · '+esc(t.version):''}${edited?' · 自定义正文':''}</span><time>${esc(time)}</time></div>`;
}
function productionScopeJobs(p=project()){
 if(!p)return [];
 return jobs.filter(j=>j.operation!=='prompt_localize'&&j.projectId===p.id&&(j.operation==='memory'||page==='canvas'&&j.canvasNodeId||page==='assets'&&(j.assetId||j.operation==='assets')||j.episodeId===p.activeEpisodeId||j.adoption?.episodeId===p.activeEpisodeId)&&
  (page==='script'&&!j.assetId&&!j.canvasNodeId&&['novel','split','assets','memory'].includes(j.operation)||page==='assets'&&(j.assetId||j.operation==='assets')||page==='canvas'&&j.canvasNodeId||page==='board'&&!j.targetId&&!j.assetId&&!j.canvasNodeId&&(!j.planId||j.planId===episodeOwner(p)?.activePlanId)))
  .sort((a,b)=>String(b.createdAt||'').localeCompare(String(a.createdAt||'')));
}
function productionTitle(j){
 const p=state.projects.find(p=>p.id===j.projectId),a=p?.assets.find(a=>a.id===j.assetId),ep=p?.episodes.find(e=>e.id===j.episodeId),s=(ep?.id===p?.activeEpisodeId?p?.shots:ep?.shots)?.find(s=>s.id===j.targetId);
 const label=j.assetId&&j.kind==='audio'?'生成音色':({asset_relations:'整理人物与物品关系',reference_align:'补全引用',novel:'改编剧本',assets:'找角色和场景',split:'设计分镜',memory:'整理故事记忆',asset_prompt:'写生图词',prompt:'视频提示词',blocking:'首帧描述'})[j.operation]||({image:'生成图片',video:'生成视频',audio:'生成配音',text:'生成文字'})[j.kind]||'生成';
 return `${a?.name||s?.title||ep?.name||p?.name||'原内容'} · ${label}`;
}
function productionProgress(j){
 if(j.discarded)return '已搁置';
 if(j.applyStatus==='needs_review')return '引用有变化 · 待比较';
 if(j.applied&&j.operation==='assets'&&j.assetAdoption){const r=j.assetAdoption,n=new Set([...(r.createdIds||[]),...(r.mergedIds||[])]).size,pending=r.needsReview?.length||0;return `已加入 ${n} 项${pending?' · '+pending+' 项待核对':''}${r.parsing?.status==='partial'?' · 部分内容未识别':''}`;}
 if(j.applied)return '已保存到'+productionOutcome(j).place;
 if(productionAssetFormatError(j))return '格式有误 · 待修复';
 if(batchValidationError(j))return jobStateLabel(j)+' · 未采用';
 if(j.status==='done'&&jobFidelityCandidate(j))return '保真候选 · 未采用';
 if(j.status==='done')return storyboardPendingDraft(j)?'有修改 · 待保存':j.autoAdopt&&!j.autoAdoptError?'正在保存':'新结果 · 待保存';
 return ({submitting:j.kind==='text'?'文字生成':'正在提交',polling:'正在生成',downloading:'正在保存结果',checking:'正在检查结果'})[j.status]||jobStateLabel(j);
}
function productionResultData(j){
 const raw=j.result?.text||j.partial||'';
 if(typeof raw!=='string')return {raw:JSON.stringify(raw),data:null};
 try{return {raw,data:JSON.parse(raw.replace(/^\s*```(?:json)?\s*/,'').replace(/\s*```\s*$/,''))};}catch{return {raw,data:null};}
}
function productionResultText(j){
 const {raw,data}=productionResultData(j);
 if(j.operation==='prompt'){
  if(typeof data?.prompt==='string')return data.prompt;
  const fields=data?.fields;
  if(fields&&typeof fields==='object'&&!Array.isArray(fields)&&Object.keys(fields).length&&Object.values(fields).every(value=>typeof value==='string')){
   const ordered=['subject_definitions','summary','retention_analysis','detailed_description','integrated_multimodal_description','overall_soundscape','non_diegetic_music'];
   return [...ordered.filter(key=>key in fields),...Object.keys(fields).filter(key=>!ordered.includes(key))].map(key=>`${key}: ${fields[key].trim()}`).join('\n');
  }
 }
 const preview=productionPreviews.get(j.id);
 if(preview?.parts)return preview.parts.map(part=>part.script||typeof storyboardPlainText==='function'&&storyboardPlainText([{name:part.name,shots:part.preview||[]}])||part.name).join('\n\n');
 if(j.operation==='assets'){
  const list=productionAssetReview(j)?.assets||(Array.isArray(data)?data:data?.assets);
  if(Array.isArray(list))return list.map(a=>[a.name,a.description,a.appearance,a.outfit,a.voice,a.layout,a.scale].filter(Boolean).join('\n')).join('\n\n');
 }
 return raw;
}
async function productionPreparePreview(j){
 if(j.canvasNodeId)return;
 if(!j.applied&&jobFidelityComparison(j)?.requiresSourceAdoption===true){
  productionPromptSources.delete(j.id);
  const atRevision=revision,sourceHash=jobFidelityComparison(j).sourceHash||'';
  const data=await api('/api/jobs/'+encodeURIComponent(j.id)+'/prompt-source');
  if(atRevision!==revision||sourceHash!==(jobFidelityComparison(jobs.find(row=>row.id===j.id)||j)?.sourceHash||''))throw Error('分镜已变化，请重新打开候选核对。');
  if(typeof data?.matches!=='boolean'||typeof data?.requiresSourceAdoption!=='boolean')throw Error('无法确认候选与当前分镜是否一致，请稍后重试。');
  productionCachePut(productionPromptSources,j.id,{revision:atRevision,sourceHash,data});
 }
 if(j.operation==='assets'&&!productionAssetReview(j)){
  const version=productionAssetVersion(j),data=await api('/api/jobs/'+encodeURIComponent(j.id)+'/assets-preview');
  if(!productionSameVersion(version,productionAssetVersion(jobs.find(x=>x.id===j.id)||j)))throw Error('提取结果已更新，请重新预览。');
  productionCachePut(productionAssetPreviews,j.id,{version,data});
 }
 if(['novel','split'].includes(j.operation)&&!productionPreviews.has(j.id))productionCachePut(productionPreviews,j.id,await api('/api/jobs/'+encodeURIComponent(j.id)+'/adoption'));
}
function productionAssetFormatError(j){
 if(j.operation!=='assets'||jobRunningStatus(j.status)||j.applied||!(j.result?.text||j.partial))return '';
 if(j.request?.assetFormatVersion){
  const parsing=productionAssetReview(j)?.parsing;
  return parsing?.status==='unrecognized'?'结果尚未识别，原文已保留：'+(parsing.warnings||[]).join('；'):'';
 }
 const {data}=productionResultData(j),list=Array.isArray(data)?data:data?.assets;
 return Array.isArray(list)?'':'提取结果格式有误，暂时无法预览或加入「角色和场景」。原始结果已保留。';
}
function productionTextSource(j){
 const p=state.projects.find(p=>p.id===j.projectId);
 if(j.applied)return j.assetId?j.snapshot?.asset?.imagePrompt||'':j.operation==='memory'?j.snapshot?.storyMemory||'':j.snapshot?.shot?.[j.operation==='blocking'?'blockingPrompt':'prompt']||'';
 if(j.assetId)return p?assetView(p,p.assets.find(a=>a.id===j.assetId),j.episodeId)?.imagePrompt||'':'';
 if(j.canvasNodeId)return p?.canvas.nodes.find(n=>n.id===j.canvasNodeId)?.text||'';
 if(j.operation==='memory')return p?.storyMemory||'';
 const ep=p?.episodes.find(e=>e.id===j.episodeId),shots=j.planId&&j.planId!==ep?.activePlanId?ep?.plans?.find(plan=>plan.id===j.planId)?.shots:p?.activeEpisodeId===ep?.id?p.shots:ep?.shots;
 return shots?.find(s=>s.id===j.targetId)?.[j.operation==='blocking'?'blockingPrompt':'prompt']||'';
}
function productionFidelityPreview(j,expanded){
 const comparison=jobFidelityComparison(j);if(!comparison)return '';
 const number=value=>typeof value==='number'&&Number.isFinite(value)?String(value):'未记录';
 const duration=number(comparison.candidateDuration),count=comparison.views.length;
 const status=j.applied?'已采用':'尚未采用';
 if(!expanded)return `<div class="production-result-cover"><div><strong>分镜保真候选 · ${status}</strong><span>${count} 个画面 · ${esc(duration)} 秒 · 展开查看中文逐镜对照</span></div></div>`;
 const fields=[['framing','机位与景别'],['action','动作'],['opening','起始状态'],['ending','结束状态'],['staging','站位'],['performance','表演'],['emotion','情绪'],['sound','声音']];
 const rows=comparison.views.map((view,index)=>{
  const source=fields.filter(([key])=>typeof view[key]==='string'&&view[key].trim()).map(([key,label])=>`${label}：${view[key]}`);
  const turns=Array.isArray(view.dialogue)?view.dialogue:[];
  const dialogue=turns.map(turn=>typeof turn==='string'?turn:[turn?.speaker,turn?.text].filter(v=>typeof v==='string'&&v).join('：')).filter(Boolean).join('\n');
  source.push('对白：'+(dialogue||'无对白'));
  const checks=Array.isArray(view.checks)?view.checks.filter(check=>typeof check==='string'):[];
  return `<article class="production-fidelity-view"><h4>画面 ${esc(number(view.ordinal??index+1))}<small>${esc(number(view.start))}–${esc(number(view.end))} 秒</small></h4><div class="production-comparison"><section><span class="production-version-tag">本次分镜依据</span><pre>${esc(source.join('\n'))}</pre></section><section><span class="production-version-tag new">保真候选对应正文</span><pre>${esc(typeof view.candidateText==='string'&&view.candidateText?view.candidateText:'此画面的候选正文未提供，请核对完整候选。')}</pre>${checks.length?`<ul class="production-fidelity-checks">${checks.map(check=>`<li>${esc(check)}</li>`).join('')}</ul>`:''}</section></div></article>`;
 }).join('');
 const context=comparison.sourceContext&&typeof comparison.sourceContext==='object'&&!Array.isArray(comparison.sourceContext)?comparison.sourceContext:{};
 const contextLines=[];
 if(Array.isArray(context.keyActions))for(const action of context.keyActions)if(typeof action==='string'&&action.trim())contextLines.push('全段关键动作：'+action);
 for(const [key,label] of [['transition','全段转场'],['timeLayer','全段时间层']])if(typeof context[key]==='string'&&context[key].trim())contextLines.push(label+'：'+context[key]);
 const contextText=typeof comparison.contextText==='string'&&comparison.contextText.trim()?comparison.contextText:contextLines.join('\n');
 const contextMarkup=contextText?`<section class="production-fidelity-context"><h4>全段导演约束</h4><p class="hint">这些约束适用于整个镜头。</p><pre class="production-text-result expanded">${esc(contextText)}</pre>${typeof comparison.contextPreserved==='boolean'?`<p class="${comparison.contextPreserved?'hint':'inline-error'}">${comparison.contextPreserved?'全段约束已保留在候选中。':'全段约束与候选不一致，请核对。'}</p>`:''}</section>`:'';
 const notes=Array.isArray(comparison.notes)?comparison.notes.filter(note=>typeof note==='string'):[];
 const changed=comparison.sourceRevised||comparison.requiresSourceAdoption;
 const original=j.snapshot?.shot;
 const sourceViewCount=Array.isArray(original?.internalShots)?original.internalShots.length:comparison.sourceViewCount;
 const sourceDuration=Number.isFinite(original?.duration)?original.duration:comparison.sourceDuration;
 const revision=changed?`<p class="production-fidelity-revision">分镜修订候选：提交时正式分镜 ${esc(number(sourceViewCount))} 个画面 / ${esc(number(sourceDuration))} 秒 → 本次候选 ${count} 个画面 / ${esc(duration)} 秒。${j.applied?'此处展示提交时的差异。':productionPromptSourceReview(j)?.matches===true?'当前正式分镜已与本次候选依据一致。':'现有分镜未被替换。'}</p>`:'';
 const raw=typeof j.result?.rawText==='string'?j.result.rawText:'';
 return `<section class="production-fidelity"><h3>中文逐镜对照</h3><p class="hint">${count} 个画面 · ${esc(duration)} 秒 · ${status}。候选由软件按冻结分镜整理；下方中文源文不是模型英文稿的译文。模型自由改写另存，不并入执行正文。</p>${revision}${notes.length?`<ul class="production-fidelity-notes">${notes.map(note=>`<li>${esc(note)}</li>`).join('')}</ul>`:''}${contextMarkup}${rows}<details class="production-fidelity-full"><summary>查看完整候选与当前提示词</summary><div class="production-comparison"><section><span class="production-version-tag">${j.applied?'提交时原稿':'当前提示词 · 保留'}</span><pre>${esc(productionTextSource(j)||'尚无正文')}</pre></section><section><span class="production-version-tag new">保真候选 · 软件整理</span><pre>${esc(productionResultText(j))}</pre></section></div></details>${raw?`<details class="production-fidelity-raw"><summary>查看 AI 原始返回（未并入保真候选）</summary><pre class="production-text-result expanded">${esc(raw)}</pre></details>`:''}</section>`;
}
function productionResultPreview(j,expanded=false){
 const {raw,data}=productionResultData(j),review=productionAssetReview(j),list=review?.assets||(Array.isArray(data)?data:data?.assets);
 if(productionAssetFormatError(j))return '';
 if(jobFidelityCandidate(j)&&jobFidelityComparison(j))return productionFidelityPreview(j,expanded);
 const parsingNote=review?.parsing?`<p class="hint">${({partial:'部分内容尚未识别，原始结果已保留。',empty:'本次结果返回0项；仍需核对原文与镜头是否缺项。'})[review.parsing.status]||''}${(review.parsing.warnings||[]).map(esc).join('；')}</p>`:'';
 const evidenceNotes=review?`${parsingNote}${review.rejected.length?`<details class="production-extraction-notes"><summary>已排除 ${review.rejected.length} 项非资产或无依据条目</summary>${review.rejected.map(x=>`<p>${esc(x.name)} · ${esc(x.reason)}</p>`).join('')}</details>`:''}${review.uncovered.length?`<p class="hint">原文还明确列出：${review.uncovered.map(x=>esc(x.name)).join('、')}。可补充提取或手动添加。</p>`:''}`:'';
 if(j.operation==='assets'&&Array.isArray(list))return `<div class="production-asset-results ${expanded?'expanded':''}">${list.slice(0,expanded?list.length:5).map(a=>`<article><span class="production-asset-icon">${icon(a.kind==='scene'?'assets':a.kind==='prop'?'grid':'review',22)}</span><strong>${esc(a.name)}</strong><small>${esc(({character:'人物',scene:'场景',prop:'道具',voice:'声音'})[a.kind]||a.kind||'资产')}</small>${expanded?`<p>${esc(a.description||a.appearance||'')}</p>${(a.evidence||[]).slice(0,2).map(e=>`<blockquote>${esc(e.quote)}</blockquote>`).join('')}`:''}</article>`).join('')}${!expanded&&list.length>5?`<span class="hint">另有 ${list.length-5} 项</span>`:''}</div>${evidenceNotes}${review?.needsReview?.length?`<div class="production-extraction-notes"><strong>${review.needsReview.length} 项待核对</strong>${review.needsReview.map(x=>`<p>${esc(x.name)} · ${esc(x.reason)}</p>`).join('')}${j.applied?`<button class="button subtle small" data-action="asset-check-sources" data-project-id="${esc(j.projectId)}" data-episode-id="${esc(j.episodeId)}">核对并补齐</button>`:'<p class="hint">可先保存已核实的资产，再处理这些候选。</p>'}</div>`:''}`;
 if(j.result?.media?.length)return `<div class="production-media-results">${(expanded?j.result.media:j.result.media.slice(0,2)).map(m=>`<figure>${renderMedia(m)}<figcaption>${esc(m.name||'新候选')}</figcaption></figure>`).join('')}</div>`;
 if(expanded&&j.kind==='text'&&(!j.applied||j.assetId||j.snapshot?.shot)&&!['novel','split','assets'].includes(j.operation))return `<div class="production-comparison"><section><span class="production-version-tag">${j.applied?'提交时原稿':'当前稿'}</span><pre>${esc(productionTextSource(j)||'尚无正文')}</pre></section><section><span class="production-version-tag new">本次生成</span><pre>${esc(productionResultText(j))}</pre></section></div>`;
 const preview=productionPreviews.get(j.id);
 if(expanded&&preview)return `<div class="production-comparison"><section><span class="production-version-tag">原稿 · 保留</span><pre>${esc(j.snapshot?.script||'当前分集')}</pre></section><section><span class="production-version-tag new">${j.operation==='novel'?'新改编稿':'新分镜方案'} · ${j.applied?'已采用':'尚未采用'}</span>${preview.parts.map(part=>`<h4>${esc(part.name)} <small>${part.shots} 镜</small></h4>${j.operation==='novel'&&part.script?`<pre>${esc(part.script)}</pre>`:episodePlanShots(part.preview)}`).join('')}</section></div>`;
 if(['novel','split'].includes(j.operation)&&!expanded){const shots=data?.shots||data?.segments;return `<div class="production-result-cover">${icon(j.operation==='novel'?'script':'grid',28)}<div><strong>${j.operation==='novel'?'改编稿已准备好':'新分镜方案已准备好'}</strong><span>${Array.isArray(shots)?shots.length+' 个镜头 · ':''}原稿保留，点击展开对照预览</span></div></div>`;}
 if(raw)return `<pre class="production-text-result ${expanded?'expanded':''}">${esc(expanded?productionResultText(j):raw.slice(0,280))}${!expanded&&raw.length>280?'…':''}</pre>`;
 return '';
}
function productionJobCard(j,options){
 if(j.operation==='assets')productionAssetReview(j);
 if(page==='assets'&&j.operation==='assets'&&!jobRunningStatus(j.status)&&!options?.assetDetails){
  const issue=productionAssetFormatError(j)||jobValidationMessage(j)||productionErrors.get(j.id)||jobPlainError(j);
  return `<details class="production-asset-job" data-view-key="asset-result:${esc(j.id)}" ${productionExpanded.has(j.id)?'open':''}><summary><strong>${esc(productionTitle(j))}</strong><span class="production-job-status ${issue?'has-error':''}">${esc(productionAssetFormatError(j)?'格式有误 · 待修复':issue&&!j.applied?'结果需处理':productionProgress(j))}</span><span class="production-asset-toggle"><span class="when-closed">展开</span><span class="when-open">收起</span>${icon('arrow',14)}</span></summary>${productionJobCard(j,{...options,assetDetails:true})}</details>`;
 }
 const busy=productionBusy.has(j.id)||productionApplying,expanded=productionExpanded.has(j.id),done=j.status==='done',resultReady=done||j.kind==='text'&&!!j.partial&&!jobRunningStatus(j.status),o=productionOutcome(j),review=j.applyStatus==='needs_review'||j.discarded,structural=['novel','split','assets'].includes(j.operation);
 const older=options?.older===true,validation=productionAssetFormatError(j)||jobValidationMessage(j),error=productionErrors.get(j.id)||validation||j.autoAdoptError||jobPlainError(j);
 if(jobFailureNotice(j)&&!options?.history)return `<article class="production-job compact-failure" data-production-job="${esc(j.id)}" data-view-key="production:${esc(j.id)}" data-feedback-until="${jobFailureDeadline(j)}"><strong>${esc(productionTitle(j))}</strong><span class="inline-error" role="alert">${esc(error||jobStateLabel(j))}</span><button class="text-button" data-action="job-detail" data-id="${esc(j.id)}">详情</button></article>`;
 if(jobRunningStatus(j.status))return `<article class="production-job compact-running" data-production-job="${esc(j.id)}" data-view-key="production:${esc(j.id)}"><span class="production-pulse" aria-hidden="true"></span><strong>${esc(productionTitle(j))}</strong>${jobProgressMarkup(j)}<button class="text-button" data-action="job-detail" data-id="${esc(j.id)}">详情</button></article>`;
 const source=state.projects.find(p=>p.id===j.projectId),exists=source&&(!j.episodeId||j.assetId||j.canvasNodeId||j.operation==='memory'||source.episodes.some(e=>e.id===j.episodeId));
 const recycled=j.operation==='split'&&j.applied?source?.recycleBin.find(r=>r.kind==='plan'&&r.payload.id===j.adoption?.planId):null;
 return `<article class="production-job ${jobRunningStatus(j.status)?'running':''}" data-production-job="${esc(j.id)}" data-view-key="production:${esc(j.id)}"><header><div><strong>${esc(productionTitle(j))}</strong><span class="production-job-status" role="status">${esc(older?'较早结果 · 未采用'+(validation?' · 内容需修复':''):productionProgress(j))}</span></div>${jobRunningStatus(j.status)?'<span class="production-pulse" aria-hidden="true"></span>':icon(j.applied?'check':done?'grid':'clock',20)}</header>${productionResultSource(j)}${older?'<p class="production-result-context">这是之前生成的结果，尚未替换当前提示词。</p>':''}${jobRunningStatus(j.status)?`<progress aria-label="${esc(productionTitle(j))}进度"></progress>`:''}${jobProgressMarkup(j)}${resultReady&&(!j.applied||expanded)?productionResultPreview(j,expanded):''}${resultReady||j.applied?productionContract(j):''}${error?`<p class="inline-error" role="alert">${j.kind==='text'?'此结果：':''}${esc(error)}</p>`:''}<div class="production-job-actions">${recycled?`<span class="hint">方案已移入回收站</span><button class="button subtle small" data-action="production-restore-plan" data-id="${esc(recycled.id)}">恢复方案</button>`:j.applied?`<button class="button subtle small" data-action="production-preview" data-id="${esc(j.id)}" aria-expanded="${expanded}">${expanded?'收起结果':j.operation==='split'?'预览方案':'查看本次结果'}</button><button class="button primary small" data-action="production-next" data-id="${esc(j.id)}">${esc(o.nextLabel)} ${icon('arrow',14)}</button>${j.operation==='split'?'<button class="button subtle small" data-action="text-op" data-op="assets">提取全部资产</button>':''}`:review&&!validation?jobResultActions(j):resultReady?`${structural&&!expanded?'':`<button class="button subtle small" data-action="production-preview" data-id="${esc(j.id)}" ${busy?'disabled':''} aria-expanded="${expanded}">${expanded?'收起预览':'预览 / 对比'}</button>`}${jobFidelitySourcePending(j)?`<span class="hint">${fidelitySourcePendingHint}</span>`:validation&&!legacyTimingValidationError(j)?`<button class="button subtle small" data-action="job-action" data-kind="retry" data-id="${esc(j.id)}" ${busy||!exists?'disabled':''}>按原模板重新生成</button>`:`<button class="button primary small" data-action="production-apply" data-id="${esc(j.id)}" ${busy||!exists?'disabled':''}>${busy?'正在保存…':!done?'采用已收到正文':esc(o.apply)}</button>`}`:''}${!exists?'<span class="inline-error">原分集已移入回收站，请先恢复。</span>':''}${j.operation==='split'&&!recycled&&!jobRunningStatus(j.status)&&resultReady&&!j.discarded?`<button class="text-button danger" data-action="production-delete-plan" data-id="${esc(j.id)}" ${busy?'disabled':''}>删除方案</button>`:''}${jobRecoveryActions(j)}</div></article>`;
}
function productionNoticeError(j){return productionErrors.get(j.id)||productionAssetFormatError(j)||jobValidationMessage(j)||j.autoAdoptError||j.applyError||jobPlainError(j);}
// One reading of a job serves its notice line and the summary counts, so the two cannot disagree.
function productionNoticeState(j){
 const running=jobRunningStatus(j.status),error=productionNoticeError(j);
 const saving=j.status==='done'&&j.autoAdopt&&!jobFidelityCandidate(j)&&!error&&!storyboardPendingDraft(j)&&j.applyStatus!=='needs_review';
 const ready=j.status==='done'||j.kind==='text'&&!!j.partial&&!running;
 // Same precedence as the line's label: a result held for review reads as a result even when it carries an explanation.
 const kind=running||saving?'active':j.applyStatus==='needs_review'?'result':error||jobFailureNotice(j)?'error':ready?'result':'other';
 return {running,error,saving,ready,kind};
}
function productionJobNotice(j){
 if(j.applied||j.discarded||j.supersededBy||j.status==='cancelled')return '';
 const {running,error,saving,ready}=productionNoticeState(j);
 const label=j.applyStatus==='needs_review'?'生成结果待处理':error?error:saving?'正在保存到'+productionOutcome(j).place:productionProgress(j);
 const action=ready&&!saving&&!error&&!jobFidelitySourcePending(j)&&j.applyStatus!=='needs_review'?`<button class="text-button" data-action="production-apply" data-id="${esc(j.id)}" ${productionApplying||productionBusy.has(j.id)?'disabled':''}>${esc(productionOutcome(j).apply)}</button>`:'';
 return `<article class="production-job compact-notice${jobFailureNotice(j)?' compact-failure':''}" ${jobFailureNotice(j)?`data-feedback-until="${jobFailureDeadline(j)}"`:''} data-production-job="${esc(j.id)}" data-view-key="production:${esc(j.id)}">${running||saving?'<span class="production-pulse" aria-hidden="true"></span>':''}<strong>${esc(productionTitle(j))}</strong>${running?jobProgressMarkup(j):`<span class="production-job-status ${error?'has-error':''}" role="status">${esc(label)}</span>`}${action}${!running?jobRecoveryActions(j):''}<button class="text-button" data-action="${j.applyStatus==='needs_review'?'job-review':'job-detail'}" data-id="${esc(j.id)}">${error||j.applyStatus==='needs_review'?'处理':'详情'}</button></article>`;
}
function productionLegacyResult(j){
 return j.status==='done'&&!j.autoAdopt&&!j.applied&&!j.discarded&&j.applyStatus!=='needs_review'&&!productionErrors.has(j.id)&&!productionAssetFormatError(j)&&!jobValidationMessage(j)&&!j.autoAdoptError&&!j.applyError&&!j.error;
}
// Two or more notices share one line on every page; the list opens over the page instead of pushing it down.
// Open state and list scroll are view state: renders keep them within a page and reset them on the next page.
// States without a summary name of their own (a paused job, say) are counted under the label their line shows.
const productionNoticeSummary={result:'结果待处理',active:'进行中',error:'出错'};
const productionNoticeRank=key=>({result:1,active:2,error:9})[key]??5;
function productionActivityList(active){
 const shown=active.map(j=>[j,productionJobNotice(j)]).filter(([,notice])=>notice),notices=shown.map(([,notice])=>notice);
 if(notices.length<2)return `<div class="production-activity-list">${notices.join('')}</div>`;
 const tally=new Map();
 for(const [j] of shown){const {kind}=productionNoticeState(j),key=kind==='other'?productionProgress(j):kind;tally.set(key,(tally.get(key)||0)+1);}
 const counts=[...tally].sort(([a],[b])=>productionNoticeRank(a)-productionNoticeRank(b)).map(([key,n])=>`<span${key==='error'?' class="has-error"':''}>${n} 个${esc(productionNoticeSummary[key]||key)}</span>`).join('');
 return `<details class="production-activity-group" data-dismiss-menu><summary>${tally.has('active')?'<span class="production-pulse" aria-hidden="true"></span>':''}<strong>生成动态</strong>${counts}<span class="production-activity-toggle"><span class="when-closed">查看</span><span class="when-open">收起</span></span></summary><div class="production-activity-list" data-view-scroll>${notices.join('')}</div></details>`;
}
function productionActivityMarkup(){
 if(page==='board')return wbEpisodeActivity();
 const active=productionScopeJobs().filter(j=>(page!=='script'||j.operation!=='split')&&!j.applied&&!j.discarded&&!j.supersededBy&&!['cancelled','needs_confirm'].includes(j.status)&&!jobFailureExpired(j)&&!productionLegacyResult(j));
 const adaptation=page==='script'?productionScopeJobs().find(j=>j.operation==='novel'&&j.applied&&j.adoption?.episodeId!==project().activeEpisodeId&&project().episodes.some(e=>e.id===j.adoption?.episodeId)):null;
 const saved=adaptation?`<article class="production-job compact-notice" data-view-key="adaptation:${esc(adaptation.id)}"><span role="status">改编已完成 · ${esc(project().episodes.find(e=>e.id===adaptation.adoption.episodeId).name)}</span><button class="text-button" data-action="production-next" data-id="${esc(adaptation.id)}">查看新改编内容</button></article>`:'';
 if(!active.length&&!productionFetchError&&!saved)return '';
 return `${saved}${productionFetchError?`<p class="inline-error" role="alert">${esc(productionFetchError)} <button class="text-button" data-action="production-refresh">重新连接</button></p>`:''}${productionActivityList(active)}`;
}
function wbEpisodeActivity(){
 const list=productionScopeJobs(),pending=list.filter(j=>j.status!=='needs_confirm'&&!j.applied&&!j.discarded&&!j.supersededBy&&j.status!=='cancelled'&&!productionLegacyResult(j));
 const current=pending.filter(j=>jobRunningStatus(j.status)||j.status==='running'||j.status==='done'&&!productionNoticeError(j));
 return `${productionFetchError?`<p class="inline-error" role="alert">${esc(productionFetchError)} <button class="text-button" data-action="production-refresh">重新连接</button></p>`:''}${current.length?productionActivityList(current):''}`;
}
actions['wb-episode-history']=()=>{taskProjectFilter=project().id;taskEpisodeFilter=project().activeEpisodeId;taskFilter='all';taskSearch='';navigate('tasks');};
// A compact, persistent recovery line belongs to the affected segment. Detailed
// provider diagnostics remain in the original task; no task or error is discarded.
function wbTaskNotice(j){
 const {running,error,saving}=productionNoticeState(j);
 if(running||saving||!error&&!['paused','unknown','poll_failed','download_failed','remote_failed','failed'].includes(j.status))return productionJobNotice(j);
 const budgetBlocked=j.budgetGate==='over_budget'&&j.status==='failed';
 const label=budgetBlocked&&error||j.request?.autoApplyPrompt&&j.errorStage==='apply'&&error||({poll_failed:'视频进度查询中断',download_failed:'视频下载中断',unknown:'提交结果待核对',remote_failed:'本次生成失败',failed:'本次任务失败',paused:'任务已暂停'})[j.status]||(j.applyStatus==='needs_review'?'内容已变动，本次结果待处理':'本次结果未保存');
 return `<article class="production-job wb-task-notice" data-production-job="${esc(j.id)}" data-view-key="production:${esc(j.id)}"><strong>${esc(productionTitle(j))}</strong><span class="production-job-status" role="status">${esc(label)}</span>${budgetBlocked?'':jobRecoveryActions(j)}<button class="text-button" data-action="${j.applyStatus==='needs_review'?'job-review':'job-detail'}" data-id="${esc(j.id)}">查看详情并处理</button></article>`;
}
function refreshProductionActivity(){
 pruneProductionCaches();
 if(typeof refreshStoryboardWorkspace==='function')refreshStoryboardWorkspace();
 if(page==='board'){
  const p=project();
  wbWithJobView(p,()=>{
   wbUpdateProgress(p);
   const byId=new Map(p.shots.map(shot=>[shot.id,shot]));
   document.querySelectorAll('[data-wb-job-shot]').forEach(box=>{const s=byId.get(box.dataset.wbJobShot);if(s)wbRefreshJobList(box,s,{batch:true});});
  });
 }
 refreshJobProgress();
 const host=$('#production-activity');if(!host)return;
 // Do not recreate playing media or steal keyboard focus on a poll with no changes.
 const markup=productionActivityMarkup();
 const key=progressStructure(markup);
 if(host.productionMarkup===key)return;
 const focused=document.activeElement,focusJob=focused?.closest('[data-production-job]')?.dataset.productionJob,focusAction=focused?.dataset.action;
 if(focused?.closest('#production-activity')&&focused.matches('input,textarea,[contenteditable="true"],video,audio'))return;
 updateViewRegion(host,()=>{host.innerHTML=markup;host.hidden=!markup;host.productionMarkup=key;});
 if(focusJob&&focusAction)host.querySelector(`[data-production-job="${CSS.escape(focusJob)}"] [data-action="${CSS.escape(focusAction)}"]`)?.focus({preventScroll:true});
}
// A shot's progress and results stay in its own row, including audio and retries.
wbJobs=function(s){
 const active=wbDisplayedJobs(project(),s);
 return active.length?`<div class="wb-jobs">${active.map(wbTaskNotice).join('')}</div>`:'';
};
actions['production-shot-history']=el=>{
 const p=project();if(!p.shots.some(s=>s.id===el.dataset.shot))return;
 taskProjectFilter=p.id;taskEpisodeFilter=p.activeEpisodeId;taskFilter='all';taskSearch=el.dataset.shot;navigate('tasks');
};
wbRefreshJobList=function(box,s,{batch=false}={}){
 const markup=wbJobs(s);
 // These escaped text nodes are refreshed independently; clocks and incoming
 // counts must not remount a shot's cards or interrupt their focused controls.
 const key=progressStructure(markup);
 if(box.dataset.productionMarkup===key){if(!batch)refreshJobProgress();return;}
 const open=box.querySelector('.wb-job-history')?.open;
 updateViewRegion(box,()=>{
  box.innerHTML=markup;box.dataset.productionMarkup=key;
  if(open!==undefined&&box.querySelector('.wb-job-history'))box.querySelector('.wb-job-history').open=open;
 });
};
function productionStoryAssets(p){return episodeAssets(p).filter(a=>['character','scene','prop'].includes(a.kind));}
function productionSteps(p){
 const selected=p.shots.filter(s=>s.selectedId).length;
 return `<nav class="production-steps" aria-label="制作步骤">${[['script','script','剧本',p.script?'已导入 / 可编辑':'从剧本开始'],['assets','assets','资产',productionStoryAssets(p).length?productionStoryAssets(p).length+' 项 · '+productionStoryAssets(p).filter(a=>a.mediaId).length+' 项有参考':'提取人物与场景'],['board','grid','分镜与生成',p.shots.length?p.shots.length+' 段 · '+selected+' 段已选用':'设计分镜'],['export','export','导出',selected?selected+' 段可交接':'等待选用成片']].map(([target,ic,title,detail],i)=>`<button data-action="nav" data-page="${target}" ${page===target?'aria-current="step"':''}><span class="production-step-icon">${icon(ic,18)}</span><span><strong>${i+1}. ${title}</strong><small>${esc(detail)}</small></span>${icon('arrow',14)}</button>`).join('')}</nav>`;
}
const productionPrimaryPages=[['script','script','剧本'],['assets','assets','角色和场景'],['board','studio','分镜出片'],['export','export','导出']];
// Tools beside the main line; AI services and system prompts live in the admin settings, not in a project.
const productionSecondaryPages=[['canvas','move','自由生成']];
// The browser tab names the page and project, so several open tabs can be told apart.
function productionWriteTitle(){
 const p=state&&page!=='home'&&project(),label=[...productionPrimaryPages,...productionSecondaryPages,['settings','','系统设置'],['tasks','','生成记录']].find(([id])=>id===page)?.[2];
 try{document.title=p?[label,p.name,'龙龙AI'].filter(Boolean).join(' · '):'龙龙AI · 制作工作台';}catch{}
}
function productionNavigation(){
 const button=([id,ic,label],cls='')=>`<button type="button" class="${[cls,page===id?'active':''].filter(Boolean).join(' ')}" data-action="nav" data-page="${id}" ${page===id?'aria-current="page"':''}>${icon(ic,15)} ${label}</button>`;
 return productionPrimaryPages.map(p=>button(p)).join('')+productionSecondaryPages.map(p=>button(p,'nav-tool')).join('');
}
function simplifyProductionNavigation(content){
 const nav=$('.compact-nav',content);if(!nav)return;
 nav.innerHTML=productionNavigation();content.prepend(nav);
 // One project navigation works at every width; the rail keeps global tools.
 $('.sidebar')?.remove();$('.compact-project-button')?.remove();
}
let wbChromeObserver;
// The workbench header stays reachable while shots scroll; one sticky wrapper
// keeps its rows together without gaps or stacked sticky offsets.
function stickWorkbenchChrome(content){
 if(page!=='board'){wbChromeObserver?.disconnect();wbChromeObserver=null;return;}
 const settings=$('.storyboard-generation',content),toolbar=$('.wb-toolbar',content);
 if(!toolbar){wbChromeObserver?.disconnect();wbChromeObserver=null;return;}
 const sync=$('.wb-episode-sync',content);
 let stack=$('.wb-sticky-chrome',content);
 const contextual=!settings||toolbar.contains(settings);
 if(!stack){stack=document.createElement('div');stack.className='wb-sticky-chrome';(contextual?toolbar:settings).before(stack);}
 [contextual?null:settings,toolbar,sync].filter(Boolean).forEach(node=>stack.append(node));
 const nav=$('.compact-nav',content);
 // --wb-chrome-hide is how far the list row sits from the top; short screens slide that part under the navigation.
 const measure=()=>{
  const list=$('.wb-list-toolbar',stack),hide=list?.getBoundingClientRect&&stack.getBoundingClientRect?list.getBoundingClientRect().top-stack.getBoundingClientRect().top:0;
  content.style?.setProperty('--wb-chrome-height',stack.offsetHeight+'px');
  content.style?.setProperty('--wb-chrome-hide',Math.max(0,Math.round(hide))+'px');
  // The shot list sticks just under the pinned toolbar.
  const top=parseFloat(globalThis.getComputedStyle?.(stack).top)||0;
  content.style?.setProperty('--wb-list-top',Math.round(top+stack.offsetHeight+12)+'px');
 };
 content.style?.setProperty('--wb-nav-height',(nav?.offsetHeight||57)+'px');
 measure();
 if(typeof ResizeObserver==='function'){
  wbChromeObserver?.disconnect();
  wbChromeObserver=new ResizeObserver(measure);
  wbChromeObserver.observe(stack);
 }
}
globalThis.addEventListener?.('resize',()=>{
 const content=$('.content'),nav=content&&$('.compact-nav',content);
 if(content&&nav)content.style?.setProperty('--wb-nav-height',nav.offsetHeight+'px');
});
actions['production-storyboard']=()=>openGeneration({operation:'split',storyboardPlan:true});

function positionProductionHeading(content){
 // Workbench and asset workspace own their title and episode controls.
 if(page==='board'||page==='assets')return;
 const heading=$(':scope > .page-heading',content);
 if(!heading||heading.hidden)return;
 heading.classList.add('content-page-heading');
 const controls=[...content.querySelectorAll(':scope > .episode-toolbar, :scope > .asset-scope-toolbar, :scope > .collection-toolbar, :scope > .production-page-actions')];
 if(!controls.length)return;
 const toolbar=document.createElement('header');toolbar.className='page-toolbar';
 const anchor=$(':scope > #production-workspace',content)||$(':scope > .compact-nav',content);
 if(anchor)anchor.insertAdjacentElement('afterend',toolbar);else heading.before(toolbar);
 toolbar.append(heading,...controls);
 const actions=$('.heading-actions',heading);if(actions?.children.length)($('.collection-toolbar',toolbar)||toolbar).append(actions);
}

const renderBeforeProduction=render;
render=function(){renderProductionPage();if(state&&project())dockProjectNavigation();};
function renderProductionPage(){
 if(state&&!productionRestoredPage){productionRestoredPage=true;productionRestoreRoute();}
 const ctx=generationContext;if(ctx?.embedded&&!generationContextLive(ctx))actions['production-close']();
 renderBeforeProduction();
 // Deletion, restore and conflict recovery can replace the active project without navigating.
 if(state){productionRememberPage();productionWriteRoute();}
 productionWriteTitle();
 if(page==='plugins')productionServiceReturn();
 if(!state||!project())return;
 const content=$('.content');if(!content)return;
 simplifyProductionNavigation(content);
 const nav=$('.compact-nav',content);if(nav)content.style?.setProperty('--wb-nav-height',nav.offsetHeight+'px');
 if(!productionPages.includes(page)){positionProductionHeading(content);return;}
 const anchor=$('.compact-nav',content);
 if(page==='canvas'&&typeof freeGeneration!=='undefined'){positionProductionHeading(content);freeGeneration.fit();return;}
 const host=document.createElement('div');host.id='production-workspace';host.innerHTML='<section id="production-activity" class="production-activity" hidden></section>';
 const slot=$('.episode-content')||content;
 if(page==='board'&&$('[data-wb-activity-host]'))$('[data-wb-activity-host]').append(host);else if(page==='script')($('.episode-results-slot')||slot).append(host);else {if(anchor)anchor.insertAdjacentElement('afterend',host);else content.insertAdjacentElement('afterbegin',host);}
 refreshProductionActivity();
 const next=productionJourney(project());if(next)(page==='board'?$('.wb-toolbar',content):host).insertAdjacentHTML('afterend',next);
 positionProductionHeading(content);
 if(page==='export')refreshProductionExport();
 stickWorkbenchChrome(content);
};
// The project steps live in the top bar: one sticky row instead of a bar, a step row and the page toolbar stacked.
// Docking runs after every page has placed its content around the navigation.
function dockProjectNavigation(){
 const content=$('.content'),nav=content&&$(':scope > .compact-nav',content),bar=$('main > .topbar'),crumbs=bar&&$('.breadcrumbs',bar);
 if(!nav||typeof crumbs?.after!=='function')return;
 nav.classList.add('topbar-nav');crumbs.after(nav);content.style?.setProperty('--wb-nav-height','0px');
}
function productionGenerationSource(p,ctx,ids){
 const asset=ctx?.assetId&&p.assets.find(a=>a.id===ctx.assetId);
 if(asset){const a=assetView(p,asset);return `<h4>${esc(a.name)}</h4><p class="hint">${esc(a.description||'')}</p><h4>当前生图提示词</h4><pre>${esc(a.imagePrompt||'尚未填写生图提示词')}</pre>`;}
 return p.episodes.filter(e=>ids.includes(e.id)).map(e=>{const script=e.id===p.activeEpisodeId?p.script:e.script,shots=e.id===p.activeEpisodeId?p.shots:e.shots;return `<h4>${esc(e.name)}</h4><pre>${esc(script||'本集尚无剧本')}</pre>${shots.length?`<details><summary>已确认分镜 · ${shots.length} 段</summary>${shots.map((s,i)=>`<h4>${i+1}. ${esc(s.title)}</h4><pre>${esc([s.action,s.dialogue].filter(Boolean).join('\n'))}</pre>`).join('')}</details>`:''}`;}).join('')||'<p class="hint">请选择分集。</p>';
}
function openProductionGeneration(title,contents,submitLabel,callback){
 $('#dialog').close();
 let box=$('#production-generation');if(!box){box=document.createElement('dialog');box.id='production-generation';box.className='production-composer production-settings-dialog';box.setAttribute('aria-labelledby','production-settings-title');document.body.append(box);box.addEventListener('cancel',event=>{event.preventDefault();actions['production-close']();});}
 box.innerHTML=`<header class="production-settings-heading"><div><span class="eyebrow">${esc(project().episode)} · ${generationContext?.assetId?'资产生成设置':'对照剧本设置'}</span><h3 id="production-settings-title">${esc(title)}</h3></div><button type="button" class="icon-button" data-action="production-close" aria-label="关闭设置">${icon('close',16)}</button></header><div class="production-settings-layout"><details class="production-settings-source" ${window.innerWidth<=760?'':'open'}><summary>${generationContext?.assetId?'当前资产与提示词':'剧本与已确认分镜'}</summary><div data-production-source></div></details><form><div class="production-settings-fields">${contents}<p class="dialog-error inline-error" role="alert" hidden></p></div><footer>${submitLabel?'<button class="button primary" type="submit">开始处理</button>':'<button type="button" class="button primary" data-action="production-connect">配置模型连接</button>'}<button type="button" class="text-button" data-action="production-close">取消</button></footer></form></div>`;
 if(typeof lockAdminControls==='function')lockAdminControls();
 const form=$('form',box),source=$('[data-production-source]',box);
 const updateSource=()=>{const p=project(),scope=form.querySelector('[name=scope]:checked')?.value;const ids=scope==='episodes'?[...form.querySelectorAll('[name=episodeIds]:checked')].map(x=>x.value):[p.activeEpisodeId];source.innerHTML=productionGenerationSource(p,generationContext,ids);};
 form.addEventListener('change',event=>{if(['scope','episodeIds'].includes(event.target.name))updateSource();});updateSource();
 form.onsubmit=async e=>{e.preventDefault();const button=$('[type=submit]',box),error=$('.dialog-error',box);button.disabled=true;error.hidden=true;form.dataset.submitting='true';try{await callback(new FormData(e.target));actions['production-close']();refreshProductionActivity();}catch(err){error.textContent=err.message;error.hidden=false;button.disabled=false;}finally{delete form.dataset.submitting;}};
 box.showModal();
 if(typeof focusDialogStart==='function')focusDialogStart(box);
}
function productionSubmitted(){refreshProductionActivity();if(typeof pollWorkbench==='function')pollWorkbench();}
actions['production-close']=()=>{const box=$('#production-generation');if(box){box.close();box.replaceChildren();}if(generationContext?.embedded)generationContext=null;flushWorkbenchRefresh();};
actions['production-restore-plan']=async el=>{const r=await episodeRequest('restore-plan',{recycleId:el.dataset.id});toast('分镜方案已恢复。');return r;};
actions['production-delete-plan']=el=>{const j=jobs.find(j=>j.id===el.dataset.id);if(!j)return;if(j.applied){const p=state.projects.find(p=>p.id===j.projectId),e=p?.episodes.find(e=>e.id===(j.adoption?.episodeId||j.episodeId));if(!e?.plans.some(x=>x.id===j.adoption?.planId))return toast('该方案已移入回收站。');return actions['episode-delete-plan']({dataset:{id:j.adoption.planId}});}openDialog('删除未采用方案','<p>从待采用结果中移除，可在历史结果中查看并恢复采用。</p>','删除方案',async()=>{const r=await api('/api/jobs/'+encodeURIComponent(j.id)+'/action',jsonOptions({action:'discard'}));Object.assign(j,r.job);productionExpanded.delete(j.id);refreshProductionActivity();toast('方案已移至历史结果。');});};
actions['production-refresh']=()=>pollWorkbench();
actions['production-preview']=async el=>{
 const id=el.dataset.id,j=jobs.find(j=>j.id===id);if(!j)return;
 if(storyboardEpisodeJob(j)&&!j.applied)return openGeneratedStoryboardDraft(id);
 if(j.operation==='assets')productionAssetReview(j);
 if(productionExpanded.has(id)){productionExpanded.delete(id);refreshProductionActivity();return;}
 try{productionBusy.add(id);refreshProductionActivity();await productionPreparePreview(j);productionExpanded.add(id);productionErrors.delete(id);}catch(e){productionErrors.set(id,e.message);}finally{productionBusy.delete(id);refreshProductionActivity();}
 // Explicit preview requests reveal their result after native view restoration.
 // Polls and ordinary rerenders continue to preserve the user's disclosure state.
 if(j.operation==='assets'){const disclosure=[...document.querySelectorAll('.production-asset-job')].find(node=>node.dataset.viewKey==='asset-result:'+id);if(disclosure)disclosure.open=true;}
};
actions['production-apply']=async el=>{
 const id=el.dataset.id,j=jobs.find(j=>j.id===id);if(!j||productionBusy.has(id)||productionApplying)return;
 if(jobFidelitySourcePending(j))return toast(fidelitySourcePendingHint);
 // Validation and grounded asset filtering happen in the apply transaction.
 // Saving a result does not require a separate preview or a second click.
 productionApplying=true;productionBusy.add(id);productionErrors.delete(id);refreshProductionActivity();
 try{await saveNow();const baseline=clone(state);let release;wbMutation=new Promise(resolve=>release=resolve);
  try{const r=await api('/api/jobs/'+encodeURIComponent(id)+'/action',jsonOptions({action:el.dataset.kind==='revalidate'?'revalidate':'apply'}));Object.assign(j,r.job);const wr=await api('/api/state');revision=wr.revision;media=wr.media;
   // Creating an adaptation must not pull the user away from the source they are reading.
   if(j.operation==='novel'){const local=state.projects.find(p=>p.id===j.projectId),remote=wr.state.projects.find(p=>p.id===j.projectId),ep=remote?.episodes.find(e=>e.id===local?.activeEpisodeId);if(ep){Object.assign(remote,{activeEpisodeId:ep.id,episode:ep.name,script:ep.script,scriptRevisions:clone(ep.scriptRevisions||[]),shots:clone(ep.shots||[])});}}
   acceptWorkbenchSave(baseline,wr.state);if(j.operation==='novel')changed();
  }finally{wbMutation=null;release();}
  if(j.applied)productionRecentId=id;else productionErrors.set(id,j.applyError||'结果尚未采用，请核对差异。');
 }catch(e){productionErrors.set(id,e.message);toast(e.message,true);try{const r=await api('/api/jobs');jobs=r.jobs||jobs;}catch{}}
 finally{productionApplying=false;productionBusy.delete(id);render();}
};
const jobActionBeforeProduction=actions['job-action'];
actions['job-action']=async el=>{
 const adopting=['apply','revalidate'].includes(el.dataset.kind),j=jobs.find(j=>j.id===el.dataset.id);
 return adopting?actions['production-apply'](el):jobActionBeforeProduction(el);
};
actions['production-next']=async el=>{
 const j=jobs.find(j=>j.id===el.dataset.id),p=state.projects.find(p=>p.id===j?.projectId);if(!p)return;
 if(el.dataset.review==='true'){$('#dialog')?.close();await saveNow();}
 state.activeProjectId=p.id;const ep=j.adoption?.episodeId||j.episodeId;if(ep&&p.episodes.some(e=>e.id===ep))switchEpisode(ep);
 const planId=j.adoption?.planId||j.planId;
 if(productionOutcome(j).next==='board'&&planId&&episodeOwner(p)?.activePlanId!==planId&&episodeOwner(p)?.plans.some(plan=>plan.id===planId))await episodeRequest('switch-plan',{episodeId:p.activeEpisodeId,planId});
 shotId=j.targetId;const target=p.shots.find(s=>s.id===j.targetId),resultMedia=new Set((j.result?.media||[]).map(m=>m.id));candidateId=target?.candidates.find(c=>resultMedia.has(c.mediaId))?.id;if(j.kind==='audio'&&target)wbExpandedShot=target.id;if(productionOutcome(j).next==='board')filter='all';navigate(productionOutcome(j).next);
 if(target&&page==='board')document.querySelector(`[data-wb-row="${CSS.escape(target.id)}"]`)?.scrollIntoView({block:'center'});
 if(j.assetId){const a=p.assets.find(a=>a.id===j.assetId);if(a){if(j.operation==='asset_prompt'&&el.dataset.review!=='true')actions['asset-generate']({dataset:{id:a.id}});else openAssetDetail(a);}}
};

// Each destination exposes the next useful action without blocking optional stages.
function productionSelected(p){return p.shots.filter(s=>s.candidates.some(c=>c.id===s.selectedId&&getMedia(c.mediaId)));}
function productionJourney(p){
 if(page==='assets')return '';
 const shots=p.shots,selected=productionSelected(p);
 const btn=(label,action,extra='',primary=false)=>`<button class="button ${primary?'primary':'subtle'} small" data-action="${action}" ${extra}>${label} ${icon('arrow',13)}</button>`;
 const nav=(label,target,primary=false)=>btn(label,'nav',`data-page="${target}"`,primary);
 if(page==='board'&&!shots.length){
  if(episodePlans(p).some(plan=>plan.id!==episodeOwner(p)?.activePlanId&&plan.shots?.length))return '<section class="production-continue"><div><strong>当前方案没有分镜</strong><small>已有分镜保存在其他方案中，可从方案列表切换。</small></div></section>';
  const buttons=(p.script?btn('AI 设计本集分镜','text-op','data-op="split"',true):nav('导入剧本','script',true))+btn('导入已有分镜','import-storyboard');
  return `<section class="production-continue"><div><strong>本集还没有分镜</strong><small>${p.script?'剧本已保存，选择一种方式开始。':'先导入剧本，或直接导入已有分镜表。'}</small></div><div class="production-continue-actions">${buttons}</div></section>`;
 }
 let buttons='';
 if(page==='export'&&!selected.length)buttons=nav('去「分镜出片」选用','board',true);
 return buttons?`<div class="production-page-actions">${buttons}</div>`:'';
}

actions['production-write-script']=()=>{const field=document.querySelector('[data-project-field="script"],[data-scope="project"][data-field="script"]');field?.scrollIntoView({block:'center'});field?.focus();};

// 导出页「缺选用的镜头」：点一下回到分镜出片的那一镜去补。
actions['export-fix-shot']=el=>{const original=shotId===el.dataset.id?candidateId:null;shotId=el.dataset.id;candidateId=currentShot()?.candidates.find(c=>c.id===original)?.id||reviewCandidate(currentShot())?.id;filter='all';navigate('board');document.querySelector(`[data-wb-row="${CSS.escape(shotId)}"]`)?.scrollIntoView({block:'center'});};
actions['production-connect']=()=>{actions['production-close']();try{sessionStorage.setItem('longlong.service-return',JSON.stringify({page,projectId:project().id,episodeId:project().activeEpisodeId}));}catch{}$('#dialog')?.close();navigate('plugins');};

const productionExports=new Map();
function productionExportKey(p=project()){return JSON.stringify([session?.user?.id||'local',p.id,p.activeEpisodeId]);}
function productionExportRecord(p=project()){
 const key=productionExportKey(p);if(productionExports.has(key))return productionExports.get(key);
 try{const saved=JSON.parse(sessionStorage.getItem('longlong.export.'+key)||'null');if(saved){if(saved.status==='running'){saved.status='interrupted';saved.message='页面已刷新，请先检查浏览器下载记录；需要时可重新导出。';}productionExports.set(key,saved);return saved;}}catch{}
 return null;
}
function productionStoreExport(key,record){productionExports.set(key,record);try{sessionStorage.setItem('longlong.export.'+key,JSON.stringify(record));}catch{}refreshProductionExport();}
function refreshProductionExport(){
 const box=$('#production-export-status');if(page!=='export'||!box)return;
 const record=productionExportRecord(),busy=record?.status==='running';
 for(const button of document.querySelectorAll('[data-action="production-save-export"],[data-action="production-retry-export"],[data-action="sequence-preview"],[data-action="install-jianying"]'))button.disabled=!!busy||!productionSelected(project()).length;
 if(!record){box.innerHTML='';return;}
 const needsAttention=['error','interrupted'].includes(record.status);
 const hasDetails=record.sourceLabel||record.path||!needsAttention&&record.message||record.status==='done';
 const label=busy?(record.received?'正在保存文件…':'正在准备文件…'):record.status==='saved'?'已保存到本地':record.status==='cancelled'?'已取消保存':record.status==='done'?'下载已开始':record.status==='installed'?'剪映草稿已创建':record.status==='interrupted'?'上次导出状态待确认':'导出未完成';
 updateViewRegion(box,()=>{box.innerHTML=`<section class="production-export-result ${record.status}" role="${record.status==='error'?'alert':'status'}"><strong>${esc(label)}</strong><span class="production-export-filename">${esc(record.name)}</span>${busy?`<progress aria-label="导出进度" ${record.total?`max="${record.total}" value="${record.received||0}"`:''}></progress>`:''}${(needsAttention||record.status==='done'||record.status==='saved')&&record.message?`<p class="production-export-message">${esc(record.message)}</p>`:''}${needsAttention&&record.format?`<button class="button subtle small" data-action="production-retry-export" data-format="${record.format}">重新导出</button>`:''}${record.path?'<button class="text-button" data-action="production-copy-export-path">复制草稿路径</button>':''}${hasDetails?`<details class="production-export-details"><summary>导出详情</summary>${record.sourceLabel?`<small>${esc(record.sourceLabel)} · ${esc(new Date(record.createdAt).toLocaleString('zh-CN'))}</small>`:''}${!needsAttention&&!['done','saved'].includes(record.status)&&record.message?`<p>${esc(record.message)}</p>`:''}${record.path?`<code>${esc(record.path)}</code>`:''}${record.status==='done'?'<small>在浏览器的下载列表查看保存位置。</small>':''}</details>`:''}</section>`;});
}
async function productionDownload(format){
 const p=project(),key=productionExportKey(p);if(productionExportRecord(p)?.status==='running'||!exportFormats[format])return;
 const pid=p.id,eid=p.activeEpisodeId,name=p.name+'_'+p.episode+({zip:'_素材包.zip',jianying:'_剪映草稿.zip',mp4:'_成片.mp4'})[format];
 const record={status:'running',name,format,sourceLabel:p.episode+' · '+(episodeOwner(p)?.plans?.find(x=>x.id===episodeOwner(p)?.activePlanId)?.name||'当前方案')+' · '+productionSelected(p).length+' 段',createdAt:new Date().toISOString(),message:format==='mp4'?'正在把选好的镜头连成一条视频，完成后自动开始下载。':'正在打包本集选好的素材，完成后自动开始下载。'};
 productionStoreExport(key,record);
 try{
  let lastProgress=0;
  const result=await downloadEndpoint('/api/export?project='+encodeURIComponent(pid)+'&episode='+encodeURIComponent(eid)+'&format='+format,name,true,{chooseLocation:true,onProgress:progress=>{
   if(Date.now()-lastProgress<250&&progress.received!==progress.total)return;lastProgress=Date.now();
   productionStoreExport(key,{...record,...progress});
  }});
  productionStoreExport(key,{...record,status:result?.cancelled?'cancelled':result?.saved?'saved':'done',name:result?.name||name,message:result?.saved?'文件已写入你选择的位置。':result?.cancelled?'':'请在下载列表中打开文件夹。内嵌浏览器内要选择保存位置，可用右上角“在浏览器中打开”后再次保存。'});
 }
 catch(e){productionStoreExport(key,{...record,status:'error',message:e.message});}
}
actions['production-save-export']=()=>productionDownload(exportFormat);
actions['production-copy-export-link']=()=>copyText(window.location.href).then(()=>toast('链接已复制，可在 Chrome 或 Edge 中打开并保存。'));
actions['production-retry-export']=el=>productionDownload(el.dataset.format);
actions['production-copy-export-path']=()=>{const path=productionExportRecord()?.path;if(path)return copyText(path).then(()=>toast('草稿路径已复制。'));};
actions['install-jianying']=()=>{
 const p=project(),key=productionExportKey(p);if(productionExportRecord(p)?.status==='running')return;
 const pid=p.id,eid=p.activeEpisodeId,roots=serviceConfig.localDraftRoots||[],name=p.name+' · '+p.episode+' · 剪映草稿';
 openDialog('登记剪映草稿',optionalInput('草稿库路径（留空使用检测结果）','draftRoot',roots.length===1?(typeof roots[0]==='string'?roots[0]:roots[0]?.path||''):'')+'<p class="hint">请先保存并退出剪映。草稿登记到运行龙龙AI的主机上。在其他电脑剪辑，可下载剪映草稿 ZIP。</p>','登记草稿',async d=>{
  if(productionExportRecord(p)?.status==='running')return;
  const record={status:'running',name,createdAt:new Date().toISOString(),message:'正在整理素材并创建剪映草稿。'};productionStoreExport(key,record);
  try{
   await saveNow();
   const result=await api('/api/exports/install',jsonOptions({projectId:pid,episodeId:eid,draftRoot:d.get('draftRoot')||undefined,open:true}));
   if(result.registered!==true)throw Error('草稿未登记到剪映。请选择剪映设置中的草稿目录，或下载草稿 ZIP。');
   productionStoreExport(key,{...record,status:'installed',path:result.path||'',message:result.opened?'请在剪映草稿列表打开本次草稿，检查画面、声音和字幕。':'草稿已登记，请打开剪映并从草稿列表进入。'});
  }
  catch(e){productionStoreExport(key,{...record,status:'error',message:e.message});throw e;}
 });
};

function productionServiceReturn(){
 let source;try{source=JSON.parse(sessionStorage.getItem('longlong.service-return'));}catch{}if(!source||!state?.projects.some(p=>p.id===source.projectId))return;
 $('.page-heading')?.insertAdjacentHTML('afterend','<div class="production-continue"><div><strong>配置完成后继续制作</strong><small>返回刚才的项目，重新打开生成即可使用已保存连接。</small></div><button class="button primary small" data-action="production-service-return">返回制作</button></div>');
}
actions['production-service-return']=()=>{let source;try{source=JSON.parse(sessionStorage.getItem('longlong.service-return'));}catch{}const p=state.projects.find(p=>p.id===source?.projectId);if(!p)return;syncEpisode();state.activeProjectId=p.id;if(p.episodes.some(e=>e.id===source.episodeId))switchEpisode(source.episodeId);changed();navigate(productionPages.includes(source.page)?source.page:'script');};

document.addEventListener('input',e=>{
 if(page!=='script'||e.target.dataset?.scope!=='project'||e.target.dataset?.field!=='script')return;
 const button=$('.episode-workspace [data-action="production-storyboard"]');
 const empty=!e.target.value.trim();
 if(!button||button.disabled===empty)return;
 // Only update controls that depend on an empty script. Keep the editor and its caret.
 button.disabled=empty;
 const hint=$('[data-empty-script-hint]');if(hint)hint.hidden=!empty;
 const p=project(),ep=episodeOwner(p),summary=$('.episode-side [aria-current="true"] [data-episode-summary]');
 if(ep&&summary)summary.textContent=episodeSummary(p,ep);
 const step=$('.production-steps [data-page="script"] small');if(step)step.textContent=empty?'从剧本开始':'已导入 / 可编辑';
});
