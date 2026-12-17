'use strict';

// Textarea nodes keep selection/IME state; history survives full card renders.
const assetPromptSaves=new Map(),assetPromptEdits=new Map(),assetPromptHistory=new Map(),assetPromptLoads=new Set();
const assetPromptCacheLimit=24;
let assetComposing=null,assetRenderPending=false,assetRendering=false;
const assetPromptKey=el=>JSON.stringify([el.dataset.project,el.dataset.episode||'',el.dataset.assetPromptInput]);
function trimAssetPromptCaches(){
 if(!state)return;
 const maps=[assetPromptSaves,assetPromptHistory,assetPromptEdits],keys=[...new Set(maps.flatMap(map=>[...map.keys()]))],eligible=[];
 const focused=document.activeElement?.matches?.('[data-asset-prompt-input]')?assetPromptKey(document.activeElement):null;
 for(const key of keys){
  let parts;try{parts=JSON.parse(key);}catch{parts=[];}
  const [pid,eid,aid]=parts,p=state.projects.find(p=>p.id===pid);
  if(!p?.assets.some(a=>a.id===aid)||eid&&!p.episodes?.some(e=>e.id===eid)){maps.forEach(map=>map.delete(key));continue;}
  const status=assetPromptSaves.get(key)?.status;
  if(key===focused||assetPromptLoads.has(key)||status&&status!=='saved')continue;
  eligible.push(key);
 }
 for(const key of eligible.slice(0,Math.max(0,eligible.length-assetPromptCacheLimit)))maps.forEach(map=>map.delete(key));
}
function assetInputOwner(el,editing=false){
 const p=state?.projects.find(p=>p.id===el.dataset.project);
 const a=p?.assets.find(a=>a.id===el.dataset.assetPromptInput);return a?(editing?ensureAssetVisualRecord:assetVisualRecord)(p,a,el.dataset.episode||p.activeEpisodeId):null;
}
function refreshAssetPromptStatus(){
 document.querySelectorAll('[data-asset-prompt-input]').forEach(el=>{
  const box=el.closest('.asset-prompt'),entry=assetPromptSaves.get(assetPromptKey(el));
  const status=entry?.value===el.value?entry.status:el.value.trim()?'saved':'empty';
  box.querySelector('.asset-prompt-save').textContent=({pending:'待保存',saving:'保存中…',saved:'已保存',error:'保存失败'})[status]||'';
  box.querySelector('.asset-prompt-save').classList.toggle('inline-error',status==='error');
  box.querySelector('.asset-save-retry').hidden=status!=='error';
  box.querySelector('.asset-fill-prompt').hidden=!!el.value.trim();
  const a=assetInputOwner(el);
  box.querySelector('.asset-prompt-origin').textContent=a?.imagePromptOrigin==='basic'?'基础草稿':a?.imagePromptOrigin==='recovered'?'已恢复原图生成词':'';
 });
}
function editAssetPrompt(el,recordHistory=true){
 let a=assetInputOwner(el);if(!a||a.imagePrompt===el.value)return;
 a=assetInputOwner(el,true);
 const key=assetPromptKey(el);
 if(recordHistory){
  let history=assetPromptHistory.get(key);
  if(!history||history.current!==(a.imagePrompt||''))history={past:[],future:[],current:a.imagePrompt||'',lastAt:0};
  if(Date.now()-history.lastAt>800){history.past.push(history.current);if(history.past.length>100)history.past.shift();}
  history.current=el.value;history.future=[];history.lastAt=Date.now();assetPromptHistory.set(key,history);
 }
 a.imagePrompt=el.value;a.imagePromptOrigin='manual';a.imagePromptStale=false;delete a.imagePromptJobId;
 assetPromptEdits.set(key,(assetPromptEdits.get(key)||0)+1);
 assetPromptSaves.delete(key);assetPromptSaves.set(key,{value:el.value,status:'pending'});
 trimAssetPromptCaches();
 changed();clearTimeout(timer);timer=setTimeout(()=>saveNow().catch(()=>{}),600);
 refreshAssetPromptStatus();
}
const saveBeforeAssetLibrary=saveNow;
saveNow=async function(){
 const pending=[...assetPromptSaves].filter(([,entry])=>entry.status!=='saved');
 pending.forEach(([key,entry])=>assetPromptSaves.set(key,{...entry,status:'saving'}));refreshAssetPromptStatus();
 try{
  await saveBeforeAssetLibrary();
  pending.forEach(([key,entry])=>{if(assetPromptSaves.get(key)?.value===entry.value)assetPromptSaves.set(key,{...entry,status:'saved'});});
 }catch(error){
  pending.forEach(([key,entry])=>{if(assetPromptSaves.get(key)?.value===entry.value)assetPromptSaves.set(key,{...entry,status:'error'});});
  throw error;
 }finally{trimAssetPromptCaches();refreshAssetPromptStatus();}
};
document.addEventListener('input',e=>{if(e.target.matches('[data-asset-prompt-input]'))editAssetPrompt(e.target);});
document.addEventListener('compositionstart',e=>{if(e.target.matches('[data-asset-prompt-input]'))assetComposing=e.target;});
document.addEventListener('compositionend',e=>{
 if(e.target!==assetComposing)return;
 editAssetPrompt(e.target);assetComposing=null;
 if(assetRenderPending){assetRenderPending=false;queueMicrotask(()=>render());}
});
document.addEventListener('focusout',e=>{
 if(!assetRendering&&e.target.matches('[data-asset-prompt-input]')){editAssetPrompt(e.target);const history=assetPromptHistory.get(assetPromptKey(e.target));if(history)history.lastAt=0;void saveNow().catch(()=>{});}
});
document.addEventListener('keydown',e=>{
 if(e.isComposing||!e.target.matches('[data-asset-prompt-input]')||!(e.metaKey||e.ctrlKey)||e.altKey)return;
 const key=e.key.toLowerCase(),redo=key==='y'||key==='z'&&e.shiftKey;
 if(key!=='z'&&key!=='y')return;
 const el=e.target,history=assetPromptHistory.get(assetPromptKey(el));
 if(!history||history.current!==el.value)return;
 e.preventDefault();const source=redo?history.future:history.past,target=redo?history.past:history.future;
 if(!source.length)return;
 target.push(el.value);el.value=source.pop();history.current=el.value;history.lastAt=0;
 editAssetPrompt(el,false);el.setSelectionRange(el.value.length,el.value.length);
});
actions['asset-save-retry']=()=>saveNow();
actions['asset-fill-prompt']=async el=>{
 const workspace=state,p=project(),eid=p.activeEpisodeId,base=p.assets.find(a=>a.id===el.dataset.id),a=base&&assetVisualRecord(p,base,eid);if(!a||a.imagePrompt?.trim())return;
 const key=JSON.stringify([p.id,eid,base.id]),edit=assetPromptEdits.get(key),before=a.imagePrompt;
 el.disabled=true;assetPromptLoads.add(key);
 try{
  await saveNow();
  const result=await api('/api/assets/prompt-draft?'+new URLSearchParams({projectId:p.id,assetId:base.id,episodeId:eid}));
  const live=state===workspace?state.projects.find(x=>x.id===p.id):null,raw=live?.assets.find(x=>x.id===base.id),current=raw?assetVisualRecord(live,raw,eid):null;
  if(!current||current.imagePrompt!==before||assetPromptEdits.get(key)!==edit)return;
  current.imagePrompt=result.prompt;current.imagePromptOrigin=result.origin;current.imagePromptStale=false;delete current.imagePromptJobId;
  assetPromptSaves.set(key,{value:result.prompt,status:'pending'});changed();render();await saveNow();
 }finally{el.disabled=false;assetPromptLoads.delete(key);trimAssetPromptCaches();}
};
for(const action of ['asset-generate','asset-prompt']){
 const original=actions[action];
 actions[action]=async el=>{await saveNow();return original(el);};
}

// A single floating image for hover; a native modal for a deliberate full preview.
let assetHoverKeyboard=null,assetHover=null,assetHoverAnchor=null,assetHoverTimer,assetHoverCloseTimer,assetImageDialog=null;
function closeAssetHover(){
 assetHoverKeyboard=null;clearTimeout(assetHoverTimer);clearTimeout(assetHoverCloseTimer);
 assetHover?.remove();assetHover=null;assetHoverAnchor=null;
}
function positionAssetHover(){
 if(!assetHover||!assetHoverAnchor?.isConnected)return closeAssetHover();
 const r=assetHoverAnchor.getBoundingClientRect(),w=assetHover.offsetWidth,h=assetHover.offsetHeight;
 const right=innerWidth-r.right-12,left=r.left-12;
 const x=right>=w?r.right+10:left>=w?r.left-w-10:Math.max(12,Math.min(innerWidth-w-12,r.left));
 const y=right>=w||left>=w?Math.max(12,Math.min(innerHeight-h-12,r.top)):Math.max(12,r.top-h-10);
 Object.assign(assetHover.style,{left:x+'px',top:y+'px'});
}
function showAssetHover(anchor){
 const img=anchor.querySelector('img');if(!img?.complete||!img.naturalWidth||!anchor.isConnected||$('#dialog').open)return;
 const keyboard=assetHoverKeyboard===anchor;closeAssetHover();assetHoverAnchor=anchor;if(keyboard)assetHoverKeyboard=anchor;
 assetHover=document.createElement('div');assetHover.className='asset-hover-preview';assetHover.setAttribute('role','tooltip');
 const picture=img.cloneNode();picture.removeAttribute('data-asset-image');assetHover.append(picture);
 assetHover.addEventListener('mouseenter',()=>clearTimeout(assetHoverCloseTimer));
 assetHover.addEventListener('mouseleave',()=>{assetHoverCloseTimer=setTimeout(closeAssetHover,140);});
 document.body.append(assetHover);picture.addEventListener('load',positionAssetHover);positionAssetHover();
}
document.addEventListener('mouseover',e=>{
 const anchor=e.target.closest('[data-action="asset-preview"]');
 if(!anchor||anchor.contains(e.relatedTarget)||!matchMedia('(hover: hover) and (pointer: fine)').matches)return;
 clearTimeout(assetHoverCloseTimer);
 if(anchor===assetHoverAnchor)return;
 closeAssetHover();assetHoverTimer=setTimeout(()=>showAssetHover(anchor),250);
});
document.addEventListener('mouseout',e=>{
 const anchor=e.target.closest('[data-action="asset-preview"]');
 if(!anchor||anchor.contains(e.relatedTarget))return;
 clearTimeout(assetHoverTimer);assetHoverCloseTimer=setTimeout(closeAssetHover,140);
});
// Keyboard focus shows the same preview as hovering. Focus scrolls the card into view, so that scroll
// moves the preview along instead of closing it; leaving the card closes only its own preview.
document.addEventListener('focusin',e=>{
 const anchor=e.target.closest?.('[data-action="asset-preview"]');
 if(!anchor||!anchor.matches(':focus-visible')||anchor===assetHoverAnchor)return;
 closeAssetHover();assetHoverKeyboard=anchor;assetHoverTimer=setTimeout(()=>showAssetHover(anchor),250);
});
document.addEventListener('focusout',e=>{if(assetHoverKeyboard&&e.target.closest?.('[data-action="asset-preview"]')===assetHoverKeyboard)closeAssetHover();});
window.addEventListener('scroll',()=>{if(assetHoverKeyboard&&document.activeElement?.closest?.('[data-action="asset-preview"]')===assetHoverKeyboard){if(assetHover)positionAssetHover();return;}closeAssetHover();},true);window.addEventListener('resize',closeAssetHover);
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeAssetHover();});
document.addEventListener('error',e=>{
 if(!e.target.matches?.('[data-asset-image]'))return;
 const wrap=e.target.closest('.asset-image-wrap');if(!wrap)return;
 wrap.classList.add('has-image-error');wrap.querySelector('.asset-image-error').hidden=false;closeAssetHover();
},true);
document.addEventListener('load',e=>{
 if(!e.target.matches?.('[data-asset-image]'))return;
 const wrap=e.target.closest('.asset-image-wrap');if(!wrap)return;
 wrap.classList.remove('has-image-error');wrap.querySelector('.asset-image-error').hidden=true;
},true);
actions['asset-image-retry']=el=>{
 const wrap=el.closest('.asset-image-wrap'),img=wrap.querySelector('img');
 const source=img.getAttribute('src').split('?')[0];img.src=source+'?retry='+Date.now();
};
actions['asset-preview']=el=>{
 const a=assetView(project(),project().assets.find(a=>a.id===el.dataset.id));if(!a)return;
 const version=assetPreviewVersion(project(),a),m=getMedia(version.mediaId);if(!m?.mime.startsWith('image/'))return;
 closeAssetHover();assetImageDialog?.close();
 const dialog=document.createElement('dialog');assetImageDialog=dialog;dialog.className='asset-image-dialog';dialog.setAttribute('aria-label',a.name+'的参考图预览');
 const job=jobs.find(j=>j.id===version?.jobId&&j.projectId===project().id&&j.assetId===a.id);
 const original=version?.imagePrompt||job?.request?.prompt;
 dialog.innerHTML=`<header><strong>${esc(a.name)} <small>${esc(m.id===a.mediaId?'当前参考图':'新生成预览')}</small></strong><button type="button" class="icon-button" aria-label="关闭图片预览">${icon('close')}</button></header><img src="${mediaURL(m.id)}" alt="${esc(a.name)}的参考图">${original?`<details><summary>生成此版本时的提示词</summary><p>${esc(original)}</p></details>`:''}`;
 const close=()=>dialog.close();dialog.querySelector('button').addEventListener('click',close);
 dialog.addEventListener('click',e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)close();}});
 dialog.addEventListener('close',()=>{dialog.remove();if(assetImageDialog===dialog)assetImageDialog=null;el.isConnected&&el.focus({preventScroll:true});});
 document.body.append(dialog);dialog.showModal();
};
const useAssetVersionBeforePreview=actions['use-asset-version'];
actions['use-asset-version']=async el=>{
 const p=project(),a=p.assets.find(a=>a.id===el.dataset.id);
 if(a){ensureAssetVisualRecord(p,a);assetPreviewVersion(p,assetView(p,a),el.dataset.version);}
 return useAssetVersionBeforePreview(el);
};

const renderBeforeAssetLibrary=render;
render=function(){
 trimAssetPromptCaches();
 if(voicePreviewRun&&!voicePreviewLive(voicePreviewRun))stopVoicePreview();
 if(renderViewportScope()===renderedViewportScope&&(pageComposing?.isConnected||document.querySelector('.select-menu')?.isConnected)){pageRenderPending=true;return;}
 pageRenderPending=false;
 if(assetComposing?.isConnected&&page==='assets'&&assetComposing.dataset.project===project()?.id){assetRenderPending=true;return;}
 if(collectionSearchComposing?.isConnected&&['assets','tasks'].includes(page))return;
 // This is the outermost page renderer. Preserve the view around the complete
 // editor/production/asset render, not around an intermediate, shorter layout.
 const viewport=captureRenderViewport(),scope=typeof wbViewScope==='function'?wbViewScope():null,workbenchView=scope&&scope===wbRenderedScope?wbCaptureView():null;
 const fields=[...document.querySelectorAll('[data-asset-prompt-input]')],active=document.activeElement;
 const search=document.querySelectorAll('[data-asset-search],[data-task-search]')[0];
 const keep=new Map(fields.map(el=>[assetPromptKey(el),el]));
 closeAssetHover();assetRendering=true;pageRendering=true;
 try{
  // The reused page shell must be cleared before another renderer reads its layout.
  if(page!=='assets')clearAssetWorkspaceLayout();
  renderBeforeAssetLibrary();
  if(page==='assets')layoutAssetWorkspace();
  $('.content')?.classList.toggle('preserve-view',viewport.preserve);
  if(viewport.preserve&&search){
   const next=document.querySelector(search.hasAttribute('data-asset-search')?'[data-asset-search]':'[data-task-search]');
   if(next){if(search.value!==next.value)search.value=next.value;next.replaceWith(search);if(active===search)search.focus({preventScroll:true});}
  }
  document.querySelectorAll('[data-asset-prompt-input]').forEach(next=>{
   const old=keep.get(assetPromptKey(next));if(!old)return;
   if(old.value!==next.value)old.value=next.value;
   next.replaceWith(old);if(old===active)old.focus({preventScroll:true});
  });
  refreshAssetPromptStatus();refreshVoicePreviewLabel();
  if(workbenchView)wbRestoreView(workbenchView);if(typeof wbRenderedScope!=='undefined')wbRenderedScope=wbViewScope();
  // Expired notices must be collapsed before measuring the final layout.
  if(typeof refreshFeedback==='function')refreshFeedback();
  restoreRenderViewport(viewport);
  if(typeof wbObserveVisibleMedia==='function')wbObserveVisibleMedia();
 }finally{assetRendering=false;pageRendering=false;if(renderAnchorRoot&&renderAnchorFrame===null)releaseRenderAnchoring();}
};

function projectNarratorVoiceMarkup(p,a){
 if(!a)return '<section class="project-narrator-voice project-narrator-empty" data-project-narrator-voice aria-live="polite"><div class="project-narrator-voice-head"><strong>全篇旁白音色</strong><span>尚未创建</span></div><p class="hint" role="status">请先保存全篇设置创建旁白；保存后再回来导入或生成声音。</p></section>';
 const mid=resolvedVoiceMedia(p,a),m=getMedia(mid),ready=m?.mime.startsWith('audio/');
 const title=voiceLabel(a.name).mode==='narration'?a.name:`${a.name} · 全篇旁白`;
 return `<section class="project-narrator-voice" data-project-narrator-voice data-narrator-id="${esc(a.id)}" aria-live="polite"><div class="project-narrator-voice-head"><strong>${esc(title)}</strong><span class="${ready?'status good':''}">${ready?'已设置':'尚未设置'}</span></div>${ready?`<audio controls preload="none" src="${mediaURL(m.id)}" aria-label="试听${esc(a.name)}的声音"></audio>`:''}<div class="project-narrator-voice-actions"><button type="button" class="button subtle small" data-action="project-narrator-import" data-id="${esc(a.id)}">${ready?'更换声音':'导入声音'}</button><button type="button" class="text-button" data-action="project-narrator-generate" data-id="${esc(a.id)}">生成音色</button></div></section>`;
}
function projectNarratorVoiceSelectionMarkup(p,id){
 const narrator=id==='__new__'?null:p.assets.find(a=>a.id===id&&['character','voice'].includes(a.kind)&&voiceOwner(p,a).id===a.id);
 return projectNarratorVoiceMarkup(p,narrator);
}
function refreshProjectNarratorVoice(select){
 const panel=select?.closest?.('form')?.querySelector?.('[data-project-narrator-voice]');
 if(!panel)return '';
 const markup=projectNarratorVoiceSelectionMarkup(project(),select.value);
 panel.outerHTML=markup;
 return markup;
}
function commitProjectNarratorAction(el,id){
 const p=project(),narrator=p.assets.find(a=>a.id===id&&['character','voice'].includes(a.kind)&&voiceOwner(p,a).id===a.id);
 if(!narrator)throw new Error('全篇旁白角色不存在，请重新选择。');
 const effect=el.closest?.('form')?.querySelector?.('[name="effect"]')?.value;
 p.narratorVoiceId=narrator.id;
 if(effect)p.innerVoiceEffectPreset=effect;
 changed();
}
document.addEventListener('change',e=>{
 const select=e.target;
 if(select?.name==='narrator'&&select.closest?.('#dialog'))refreshProjectNarratorVoice(select);
});
// Voice records remain recoverable; character cards and project voice settings are their user-facing surfaces.
actions['project-voice-settings']=()=>{
 const p=project(),choices=p.assets.filter(a=>['character','voice'].includes(a.kind)&&voiceOwner(p,a).id===a.id);
 const narrator=p.assets.find(a=>a.id===p.narratorVoiceId)||p.assets.find(a=>a.kind==='voice'&&voiceLabel(a.name).mode==='narration'&&!a.voiceOwnerId);
 openDialog('全篇声音设置',`<label class="field"><span>全篇旁白</span><select name="narrator">${optionList([{id:'__new__',name:'新建全篇旁白音色'},...choices.map(a=>({id:a.id,name:a.name}))],narrator?.id||p.narratorVoiceId||'__new__')}</select></label>${projectNarratorVoiceMarkup(p,narrator)}<label class="field"><span>角色内心声效果</span><select name="effect">${optionList([{id:'light',name:'轻微回声'},{id:'soft',name:'更轻的回声'},{id:'none',name:'不加回声'}],p.innerVoiceEffectPreset||'light')}</select></label><p class="hint">所有分集共用。内心声沿用角色本人音色，普通画外对白保持正常声音。更改用于后续生成，已有成片保留。</p>`,'保存全篇设置',async d=>{
  let narrator=d.get('narrator');
  if(narrator==='__new__'){
   let a=p.assets.find(a=>a.kind==='voice'&&voiceLabel(a.name).mode==='narration'&&!a.voiceOwnerId);
   if(!a){a={id:uid(),name:'全篇旁白',kind:'voice',aliases:['旁白'],description:'全篇共用的叙述旁白',voice:'',mediaId:null,versions:[]};p.assets.push(a);}
   narrator=a.id;
  }
  p.narratorVoiceId=narrator;p.innerVoiceEffectPreset=d.get('effect');changed();await saveNow();render();
 });
};
Object.assign(actions,{
 'project-narrator-import':el=>{
  commitProjectNarratorAction(el,el.dataset.id);$('#dialog').close();
  const result=actions['asset-voice-card-import']({dataset:{id:el.dataset.id}});
  saveNow().catch(()=>{});return result;
 },
 'project-narrator-generate':el=>{
  commitProjectNarratorAction(el,el.dataset.id);$('#dialog').close();
  const result=actions['asset-voice-generate']({dataset:{id:el.dataset.id}});
  saveNow().catch(()=>{});return result;
 },
});
let voicePreviewRun=null;
function voicePreviewLive(run){
 const p=state?.projects.find(p=>p.id===run.projectId),a=p?.assets.find(a=>a.id===run.assetId);
 return voicePreviewRun===run&&page==='assets'&&project()?.id===run.projectId&&!!a&&resolvedVoiceMedia(p,a)===run.mediaId;
}
function refreshVoicePreviewLabel(){
 document.querySelectorAll('[data-action="voice-inner-preview"]').forEach(el=>{
  const run=voicePreviewRun,active=run&&run.assetId===el.dataset.id&&voicePreviewLive(run);
  el.textContent=active?(run.source?'停止试听':'正在准备试听…'):'试听内心声';
 });
}
function stopVoicePreview(run=voicePreviewRun){
 if(!run||run.stopped)return;
 run.stopped=true;
 if(voicePreviewRun===run)voicePreviewRun=null;
 run.controller.abort();clearTimeout(run.endTimer);
 if(run.source){run.source.onended=null;try{run.source.stop();}catch{}run.source.buffer=null;}
 for(const node of run.nodes)try{node.disconnect();}catch{}
 run.nodes=[];run.source=null;run.el.textContent='试听内心声';
 if(run.context.state!=='closed')void run.context.close().catch(()=>{});
 refreshVoicePreviewLabel();
}
actions['voice-inner-preview']=async el=>{
 const p=project(),a=p.assets.find(a=>a.id===el.dataset.id),mid=a&&resolvedVoiceMedia(p,a),previous=voicePreviewRun;
 if(previous){const same=previous.projectId===p.id&&previous.assetId===el.dataset.id;stopVoicePreview(previous);if(same)return;}
 if(!mid)return;
 const AudioContext=window.AudioContext||window.webkitAudioContext;if(!AudioContext)throw Error('当前浏览器不支持内心声试听。');
 const context=new AudioContext(),run={context,controller:new AbortController(),projectId:p.id,assetId:a.id,mediaId:mid,el,nodes:[],source:null};
 voicePreviewRun=run;el.textContent='正在准备试听…';
 try{
  await context.resume();if(!voicePreviewLive(run)){stopVoicePreview(run);return;}
  const response=await workspaceFetch(mediaURL(mid),{signal:run.controller.signal});if(!voicePreviewLive(run)){stopVoicePreview(run);return;}if(!response.ok)throw Error('声音文件读取失败。');
  const bytes=await response.arrayBuffer();if(!voicePreviewLive(run)){stopVoicePreview(run);return;}
  const buffer=await context.decodeAudioData(bytes);if(!voicePreviewLive(run)){stopVoicePreview(run);return;}
  const source=context.createBufferSource();source.buffer=buffer;run.source=source;run.nodes.push(source);
  const preset=p.innerVoiceEffectPreset||'light',spec=({light:[.085,.16],soft:[.065,.10]})[preset];
  const dry=context.createGain();run.nodes.push(dry);dry.gain.value=spec?.length ? .86 : 1;source.connect(dry).connect(context.destination);
  if(spec){const delay=context.createDelay(1),wet=context.createGain();run.nodes.push(delay,wet);delay.delayTime.value=spec[0];wet.gain.value=.86*spec[1];source.connect(delay).connect(wet).connect(context.destination);}
  source.onended=()=>{run.endTimer=setTimeout(()=>stopVoicePreview(run),150);};
  source.start();el.textContent='停止试听';refreshVoicePreviewLabel();
 }catch(error){const cancelled=run.controller.signal.aborted||!voicePreviewLive(run);stopVoicePreview(run);if(!cancelled&&error.name!=='AbortError')throw error;}
};
actions['asset-voice-settings']=el=>{
 const p=project(),a=p.assets.find(a=>a.id===el.dataset.id);if(!a)return;
 const current=resolvedVoiceMedia(p,a),versions=assetVoiceVersions(p,a);
 openDialog(a.name+' · 角色声音',`<label class="field"><span>声音描述</span><textarea name="voice" rows="4">${esc(assetVoiceDescription(p,a))}</textarea></label><p class="hint">描述音色与说话特点；生成的样本用于后续视频声音参考。</p>${versions.map(v=>{const m=getMedia(v.mediaId);return `<div class="asset-voice-version"><div><strong>${esc(v.name||'声音版本')}</strong>${v.mediaId===current?'<span class="status good">当前声音</span>':`<button type="button" class="text-button" data-action="asset-voice-use" data-id="${esc(a.id)}" data-media="${esc(v.mediaId)}">使用这个声音</button>`}</div>${m?.mime.startsWith('audio/')?`<audio controls preload="none" src="${mediaURL(m.id)}"></audio>`:'<p class="hint">声音文件不可用</p>'}</div>`;}).join('')||'<p class="hint">生成或导入后，可在这里试听和切换声音版本。</p>'}`,'保存描述',async d=>{a.voice=String(d.get('voice')||'').trim();changed();await saveNow();render();});
};
actions['asset-voice-use']=async el=>{
 const p=project(),a=p.assets.find(a=>a.id===el.dataset.id),m=getMedia(el.dataset.media);
 if(!a||!m?.mime.startsWith('audio/'))throw Error('声音文件不可用，请重新导入。');
 const description=$('#dialog [name=voice]')?.value;if(description!==undefined)a.voice=description.trim();
 if(a.kind==='character')setCharacterVoice(p,a,m.id);else{a.mediaId=m.id;a.currentVersionId=(a.versions||[]).find(v=>v.mediaId===m.id)?.id;}
 changed();await saveNow();$('#dialog').close();render();toast('已切换角色声音。');
};
const assetVoiceSampleText='你好，很高兴认识你。今天的故事，就从这里开始。';
function assetUnknownRetry(j){return (j.submissionUnknown||j.status==='unknown')&&!jobRunningStatus(j.status)&&!j.remoteId&&!j.result?.media?.length&&!j.result?.urls?.length;}
function assetMatchingJobs(p,a,kind){const v=assetView(p,a);return jobs.filter(j=>j.projectId===p.id&&j.assetId===a.id&&j.kind===kind&&(kind!=='image'||(j.assetLookId||null)===(v.assetLookId||null))&&!j.applied&&!j.discarded&&!j.supersededBy);}
function assetGenerationPending(p,a,kind,retryIds=[]){return assetMatchingJobs(p,a,kind).some(j=>!(assetUnknownRetry(j)&&retryIds.includes(j.id))&&(!['failed','remote_failed','cancelled'].includes(j.status)||j.submissionUnknown));}
function assetBatchTargets(p,retryIds=[]){
 return episodeAssets(p).flatMap(a=>{
  if(a.kind==='voice'&&!standaloneVoiceAsset(p,a))return [];
  const list=[];
  if(a.kind!=='voice'&&!a.mediaId&&!assetGenerationPending(p,a,'image',retryIds))list.push({assetId:a.id,kind:'image'});
  if(['character','voice'].includes(a.kind)&&!resolvedVoiceMedia(p,a)&&!assetGenerationPending(p,a,'audio',retryIds))list.push({assetId:a.id,kind:'audio'});
  return list;
 });
}
function assetGenerationConnections(kind){
 return serviceConfig.connections.filter(c=>!c.aliasOf&&!c.disabled&&builtinConnectionEnabled(c,kind)&&
  (kind==='audio'?voiceDesignTypes.includes(c.type):pluginKinds('connections',c).includes('image')));
}
// Ready for this kind of output: a ComfyUI connection with only video workflows cannot make reference images.
function assetConnectionReady(c,kind){return connectionRouteReady(c,kind);}
function assetDefaultConnection(connections,kind){return connections.find(c=>c.type==='bailian-voice'&&assetConnectionReady(c,kind))||connections.find(c=>assetConnectionReady(c,kind))||(typeof isAdmin!=='function'||isAdmin()?connections[0]:null);}
function assetConnectionField(kind,connections,selected){
 const label=kind==='audio'?'音色设计服务':'参考图服务',name=kind==='audio'?'voiceProviderId':'imageProviderId';
 const admin=typeof isAdmin!=='function'||isAdmin(),missing=kind==='audio'?'按人物描述生成音色，请先配置百炼或 MiniMax 声音设计。已有样本也可以直接导入人物卡。':'请先配置图片生成服务。';
 return `<label class="field" data-admin-only><span>${label}</span><select name="${name}" required><option value="">${connections.length?'请选择服务':'尚未配置'}</option>${optionList(connections,selected?.id||'')}</select></label>${(admin?!connections.length:!selected)?`<p class="hint">${admin?missing:(kind==='audio'?'音色':'参考图')+'生成还没设置好，请联系管理员。'}</p>`:''}${kind==='audio'?'<button type="button" class="text-button" data-action="asset-voice-connect" data-admin-only>配置音色设计服务</button>':''}`;
}
actions['asset-voice-connect']=()=>actions['plugin-preset']({dataset:{preset:'bailian-voice'}});
async function submitAssetGeneration(body){
 await saveNow();
 const result=await api('/api/jobs',jsonOptions({...body,submitDirectly:true})),list=result.jobs||[],known=new Set(jobs.map(j=>j.id));
 jobs.unshift(...list.filter(j=>!known.has(j.id)));$('#dialog').close();render();
 toast(`已创建 ${list.length} 个任务，结果会回填到资产卡。`);
}
actions['asset-voice-generate']=el=>{
 const p=project(),a=p.assets.find(a=>a.id===el.dataset.id);if(!a||!['character','voice'].includes(a.kind))return;
 if(assetGenerationPending(p,a,'audio'))return toast('这个角色已有音色任务，可在「生成记录」查看进度。');
 const connections=assetGenerationConnections('audio'),selected=assetDefaultConnection(connections,'audio');
 openDialog(a.name+' · 生成音色',assetConnectionField('audio',connections,selected)+`<label class="field"><span>想要的声音</span><textarea name="voice" rows="4" required>${esc(assetVoiceDescription(p,a))}</textarea></label><label class="field"><span>试听文字</span><textarea name="previewText" rows="3" maxlength="500" required>${assetVoiceSampleText}</textarea></label><p class="hint">按描述生成新音色。试听文字不必是本集台词，声音样本可在后续各集复用。百炼声音描述最多 500 字，试听文字 15–200 字。</p>`,connections.length?'生成音色':null,async d=>{
  const providerId=d.get('voiceProviderId'),voice=String(d.get('voice')||'').trim(),previewText=String(d.get('previewText')||'').trim();
  if(!providerId)throw Error(typeof isAdmin!=='function'||isAdmin()?'请选择音色服务。':'音色生成还没设置好，请联系管理员。');
  if(!voice||!previewText)throw Error('请填写想要的声音和试听文字。');
  const live=state.projects.find(x=>x.id===p.id),asset=live?.assets.find(x=>x.id===a.id);if(!asset)throw Error('人物已移除，请返回「角色和场景」。');
  if(assetGenerationPending(live,asset,'audio'))throw Error('这个角色已有音色任务，可在「生成记录」查看进度。');
  asset.voice=voice;changed();
  await submitAssetGeneration({kind:'audio',operation:'generate',projectId:p.id,episodeId:live.activeEpisodeId,assetId:a.id,shotIds:[],providerId,prompt:voice,parameters:{previewText},autoAdopt:true});
 });
};
actions['asset-generate-all']=()=>{
 const p=project(),eid=p.activeEpisodeId,retryIds=jobs.filter(assetUnknownRetry).map(j=>j.id),targets=assetBatchTargets(p,retryIds),images=targets.filter(t=>t.kind==='image'),voices=targets.filter(t=>t.kind==='audio');
 if(!targets.length){const missing=episodeAssets(p).flatMap(a=>a.kind==='voice'&&!standaloneVoiceAsset(p,a)?[]:[...(a.kind!=='voice'&&!a.mediaId?[{a,kind:'image'}]:[]),...(['character','voice'].includes(a.kind)&&!resolvedVoiceMedia(p,a)?[{a,kind:'audio'}]:[])]);return toast(missing.length?`本集还有 ${missing.length} 项素材未回填，已有任务或结果待处理，可在「生成记录」查看进度。`:'本集所需参考图和音色已齐全。');}
 const retryTargets=targets.filter(t=>assetMatchingJobs(p,p.assets.find(a=>a.id===t.assetId),t.kind).some(j=>assetUnknownRetry(j)));
 const imageConnections=assetGenerationConnections('image'),voiceConnections=assetGenerationConnections('audio');
 // The project's chosen image route is used whole (connection and workflow); colleagues only get it while it can run.
 const staff=typeof isAdmin==='function'&&!isAdmin(),imageRoute=typeof serviceSelectedRoute==='function'?serviceSelectedRoute('image',p):{};
 const routed=imageConnections.find(c=>c.id===imageRoute.providerId&&(!staff||assetConnectionReady(c,'image')));
 const imageDefault=routed||assetDefaultConnection(imageConnections,'image'),voiceDefault=assetDefaultConnection(voiceConnections,'audio');
 const imageWorkflowDefault=routed&&imageRoute.workflowId||'';
 const imageWorkflows=serviceConfig.workflows.filter(w=>!w.disabled&&w.kind==='image');
 openDialog('补齐本集素材',`<p class="hint">补齐「${esc(p.episode)}」缺少的参考图和音色，已有素材保留。正在生成的任务不会重复创建。</p>${retryTargets.length?`<p class="hint">${retryTargets.map(t=>esc(p.assets.find(a=>a.id===t.assetId)?.name)).join('、')}上次提交状态未确认且未取得素材。本次提交会重新生成，可能新增费用；原记录保留。</p>`:''}<div class="asset-batch-summary"><span>${images.length} 张参考图</span><span>${voices.length} 段音色</span></div>${images.length?assetConnectionField('image',imageConnections,imageDefault)+`<label class="field" data-admin-only><span>图片工作流（接口默认可留空）</span><select name="imageWorkflowId"><option value="">接口默认</option>${optionList(imageWorkflows,imageWorkflowDefault)}</select></label>`:''}${voices.length?assetConnectionField('audio',voiceConnections,voiceDefault):''}<details><summary>查看本次资产</summary>${targets.map(t=>`<p class="hint">${esc(p.assets.find(a=>a.id===t.assetId)?.name)} · ${t.kind==='image'?'参考图':'音色'}</p>`).join('')}</details><p class="hint">各角色沿用自己的声音描述；生成结果可在卡片里试听和更换。</p>`,(!images.length||imageConnections.length)&&(!voices.length||voiceConnections.length)?'生成缺少的素材':null,async d=>{
  const live=state.projects.find(x=>x.id===p.id);if(!live)throw Error('项目已移除。');
  if(live.activeEpisodeId!==eid)throw Error('分集已切换，请重新打开补齐窗口。');
  const eligible=new Set(targets.map(t=>t.assetId+':'+t.kind));
  const current=assetBatchTargets(live,retryIds).filter(t=>eligible.has(t.assetId+':'+t.kind)),assetRequests=current.map(t=>{
   const providerId=d.get(t.kind==='image'?'imageProviderId':'voiceProviderId');if(!providerId)throw Error(typeof isAdmin==='function'&&!isAdmin()?(t.kind==='image'?'参考图':'音色')+'生成还没设置好，请联系管理员。':t.kind==='image'?'请选择参考图服务。':'请选择音色设计服务。');
   // Colleagues never see the workflow picker, so a workflow-based connection gets one of its ready image workflows.
   const connection=serviceConfig.connections.find(c=>c.id===providerId);
   const workflowId=t.kind==='image'?d.get('imageWorkflowId')||readyConnectionWorkflows(connection,'image')[0]?.id||null:null;
   // A workflow-based connection without an image workflow would be rejected for the whole batch: say so before sending.
   if(t.kind==='image'&&!workflowId&&connection&&workflowConnectionTypes.includes(connection.type))throw Error(staff?'参考图生成还没设置好，请联系管理员。':'请选择一个图片工作流。');
   return {...t,providerId,...(t.kind==='image'?{workflowId}:{parameters:{previewText:assetVoiceSampleText}})};
  });
  if(!assetRequests.length)throw Error('本次缺少的素材已补齐，或已有任务正在生成。');
  await submitAssetGeneration({projectId:p.id,episodeId:live.activeEpisodeId,assetRequests,missingOnly:true,retryUnknownJobIds:retryIds});
 });
};

function assetExportFilename(p){
 const date=new Date(),stamp=[date.getFullYear(),String(date.getMonth()+1).padStart(2,'0'),String(date.getDate()).padStart(2,'0')].join('-');
 const project=String(p.name||'项目').replace(/[\\/:*?"<>|\u0000-\u001f]/g,'_').replace(/\s+/g,' ').trim().slice(0,80)||'项目';
 return `${project}_全部资产_${stamp}.zip`;
}
actions['asset-export-all']=async el=>{
 const p=project();
 if(!p.assets.length)return toast('当前项目还没有可导出的资产。');
 const original=el?.textContent;
 if(el){el.disabled=true;el.textContent='正在打包…';el.setAttribute('aria-busy','true');}
 try{
  toast('正在整理全部资产，完成后会自动下载。');
  await downloadEndpoint('/api/assets/export?projectId='+encodeURIComponent(p.id),assetExportFilename(p));
  toast('已交给浏览器下载；资产已按人物、场景、道具和声音分类，人物音频在各自目录内。');
 }finally{
  if(el?.isConnected){el.disabled=false;el.textContent=original;el.removeAttribute('aria-busy');}
 }
};
