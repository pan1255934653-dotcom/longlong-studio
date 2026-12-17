'use strict';
const $ = (s, root = document) => root.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// Private HTTP origins lack randomUUID, but still expose secure random bytes.
const uid = () => {
  const c = globalThis.crypto;
  if (typeof c?.randomUUID === 'function') return c.randomUUID();
  if (typeof c?.getRandomValues !== 'function') throw new Error('浏览器不支持安全随机数，无法新建条目，请更换或更新浏览器。');
  const b = c.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, x => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;
};
const clone = o => JSON.parse(JSON.stringify(o));
const boundRefs = s => s.referenceBindings || [];
const icons = {
  trash:'<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/>',
  edit:'<path d="m16 3 5 5L9 20l-6 1 1-6ZM13 6l5 5"/>',
  plug:'<path d="M9 3v4m6-4v4M6 7h12v4a6 6 0 0 1-6 6v4m-6-14v4a6 6 0 0 0 6 6"/>',
  studio:'<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m10 9 5 3-5 3Z"/>',
  grid:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  script:'<path d="M6 3h9l4 4v14H6Z"/><path d="M14 3v5h5M9 12h7M9 16h7"/>',
  assets:'<path d="M3 7h7l2-3h9v16H3Z"/><path d="m7 15 3-3 3 3 3-4 3 5"/>',
  audio:'<path d="M4 10v4h3l5 4V6L7 10H4Z"/><path d="M16 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12"/>',
  more:'<circle cx="5" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="19" cy="12" r="1.4" fill="currentColor" stroke="none"/>',
  check:'<path d="m5 12 4 4L19 6"/>',
  review:'<path d="M3 4h18v13H9l-5 4v-4H3Z"/><path d="m9 8 5 3-5 3Z"/>',
  export:'<path d="M12 3v12m-4-4 4 4 4-4M4 15v6h16v-6"/>',
  settings:'<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3"/><circle cx="16" cy="17" r="3"/>',
  plus:'<path d="M12 5v14M5 12h14"/>',
  arrow:'<path d="m9 5 7 7-7 7"/>',
  upload:'<path d="M12 16V3m-4 4 4-4 4 4M4 15v6h16v-6"/>',
  copy:'<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 4V2H2v14h2"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v6l4 2"/>',
  move:'<path d="M12 3v18M3 12h18m-12-6 3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3m12-6 3 3-3 3"/>',
  download:'<path d="M12 3v12m-4-4 4 4 4-4M4 17v4h16v-4"/>',
  tasks:'<path d="M9 5h12M9 12h12M9 19h12m-18-14 1 1 2-2m-3 8 1 1 2-2m-3 8 1 1 2-2"/>',
  help:'<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 1 1 5 2c-2 1-2 2-2 3m0 3v.1"/>',
  up:'<path d="m6 15 6-6 6 6"/>', down:'<path d="m6 9 6 6 6-6"/>',
  close:'<path d="m6 6 12 12M6 18 18 6"/>',
};
const icon = (n, size=18) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[n] || icons.grid}</svg>`;
let state, revision, media = [], templates = [], page = 'home', shotId, candidateId, filter = 'all';
let templateMeta = null, templateScope = 'project', templateError = '';
let dirty = false, timer, saving, conflict = false, fileAction, activeTab = 'design';
const workspaceSaveBases=new Map(),patchSaveBases=new WeakMap();
function rememberPatchBase(base,value){
  if(value.patchVersion===1&&value.baseTag)patchSaveBases.set(base,{tag:value.baseTag,projectAppend:value.projectAppend===true});
}
function rememberWorkspaceResponse(value){
  if(!Number.isInteger(value?.revision)||!Array.isArray(value?.state?.projects))return;
  const base=clone(value.state);workspaceSaveBases.set(value.revision,base);
  rememberPatchBase(base,value);
  for(const key of workspaceSaveBases.keys())if(workspaceSaveBases.size>4&&key!==revision)workspaceSaveBases.delete(key);
}
const app = $('#app');
const project = () => state?.projects?.find(p => p.id === state.activeProjectId) || state?.projects?.[0];
const currentShot = () => project()?.shots.find(s => s.id === shotId) || project()?.shots[0];
const mediaIndexes = new WeakMap();
function getMedia(id){
  let index = mediaIndexes.get(media);
  if(!index || index.length > media.length){
    index = {byId:new Map(), length:0};
    mediaIndexes.set(media,index);
  }
  if(index.byId.has(id))return index.byId.get(id);
  while(index.length < media.length){
    const item = media[index.length++], key = item.id;
    if(!index.byId.has(key))index.byId.set(key,item);
    if(key===id)return item;
  }
}
const mediaURL = id => '/media/' + encodeURIComponent(id);
const stats = p => ({shots:p.shots.length, selected:p.shots.filter(s=>s.selectedId).length, candidates:p.shots.reduce((a,s)=>a+s.candidates.length,0), issues:p.shots.reduce((a,s)=>a+s.issues.filter(i=>!i.resolved).length,0), duration:p.shots.filter(s=>s.shotType!=='insert').reduce((a,s)=>a+Number(s.duration),0)});
const field = (label, key, value, options={}) => `<label class="field"><span>${label}</span>${options.textarea ? `<textarea data-field="${key}" rows="${options.rows||3}" ${options.scope?`data-scope="${options.scope}"`:''}>${esc(value)}</textarea>` : `<input data-field="${key}" ${options.scope?`data-scope="${options.scope}"`:''} value="${esc(value)}" type="${options.type||'text'}" ${options.type==='number'?'min="0.1" max="3600" step="0.1"':''}>`}</label>`;
function toast(message, error=false) { const failed=error||/失败|错误|异常|未完成|无法|超时|不支持|未通过|不存在|无效/.test(message); if(failed&&typeof feedbackRecord==='function')feedbackRecord(message); const el=$('#toast'),showing=el.classList.contains('show')&&el.textContent!==message; el.textContent=message; el.classList.toggle('error',failed); el.classList.add('show'); if(showing)globalThis.motionSwap?.(el); clearTimeout(toast.timer); toast.timer=setTimeout(()=>el.classList.remove('show'),5000); }
// A toast with a button stays longer and waits while the pointer or focus is on it.
function toastActions(html){
 const el=$('#toast');if(!el)return;el.insertAdjacentHTML('beforeend',html);clearTimeout(toast.timer);toast.timer=setTimeout(()=>el.classList.remove('show'),8000);
 if(toastActions.held)return;toastActions.held=true;
 const hold=()=>{if(el.querySelector('.toast-action'))clearTimeout(toast.timer);},resume=()=>{if(!el.querySelector('.toast-action')||el.matches(':hover,:focus-within'))return;clearTimeout(toast.timer);toast.timer=setTimeout(()=>el.classList.remove('show'),3000);};
 el.addEventListener('pointerenter',hold);el.addEventListener('focusin',hold);el.addEventListener('pointerleave',resume);el.addEventListener('focusout',()=>setTimeout(resume));
}
async function copyText(text){
  if(navigator.clipboard&&window.isSecureContext){try{await navigator.clipboard.writeText(text);return;}catch{}}
  const active=document.activeElement,area=document.createElement('textarea');
  const host=active?.closest?.('dialog[open]')||[...document.querySelectorAll('dialog[open]')].at(-1)||document.body;
  area.value=text;area.readOnly=true;area.style.cssText='position:fixed;opacity:0';host.append(area);
  try{area.focus({preventScroll:true});area.select();if(document.activeElement!==area||!document.execCommand('copy'))throw new Error('浏览器不允许复制，请手动选中正文复制。');}
  finally{area.remove();active?.focus({preventScroll:true});}
}
async function loadTemplates(){
  try{
    const catalog=await api('/api/templates');
    if(!Array.isArray(catalog.blocks)||!catalog.blocks.length||!Array.isArray(catalog.modules)||catalog.blocks.length!==catalog.modules.length||catalog.blocks.some(t=>typeof t!=='string'))throw new Error('内置模板数据格式不正确。');
    templateMeta=catalog;templates=catalog.blocks;templateError='';
  }catch(e){templateMeta=null;templates=[];templateError=e.message;}
}
function sharedWorkspaceMode() { return typeof session!=='undefined'&&session.authRequired; }
function savedLocationText() { return sharedWorkspaceMode()?'已保存到本机':'已保存到本机'; }
function saveStatus(text, error=false) { const el=$('#save-status'); if(el) { el.classList.remove('feedback-unsaved'); if(el.textContent!==text)globalThis.motionSwap?.(el); el.innerHTML=icon(error?'help':'check',13)+esc(text); el.classList.toggle('error',error); } }
// Paths are relative to one accepted revision. Structural array edits replace the array.
function workspaceChanges(before,after,projectAppend=false){
  const changes=[];
  function visit(a,b,path){
    if(a===b)return;
    if(projectAppend&&path.length===1&&path[0]==='projects'&&Array.isArray(a)&&Array.isArray(b)&&
       a.length<b.length&&a.every((project,i)=>project.id===b[i]?.id)){
      for(let i=0;i<a.length;i++)visit(a[i],b[i],[...path,i]);
      for(let i=a.length;i<b.length;i++)changes.push([[...path,i],b[i]]);
    }else if(Array.isArray(a)&&Array.isArray(b)&&a.length===b.length){
      for(let i=0;i<a.length;i++)visit(a[i],b[i],[...path,i]);
    }else if(a&&b&&typeof a==='object'&&typeof b==='object'&&!Array.isArray(a)&&!Array.isArray(b)){
      for(const key of Object.keys(a))if(!Object.hasOwn(b,key))changes.push([[...path,key]]);
      for(const key of Object.keys(b)){
        if(Object.hasOwn(a,key))visit(a[key],b[key],[...path,key]);
        else changes.push([[...path,key],b[key]]);
      }
    }else changes.push([path,b]);
  }
  visit(before,after,[]);
  return changes;
}
function applyWorkspaceChanges(snapshot,changes){
  for(const [path,...values] of changes){
    let parent=snapshot;
    for(const key of path.slice(0,-1)){
      if(!Object.hasOwn(parent,key))throw new Error('保存回执的工作区路径不存在。');
      parent=parent[key];
    }
    const key=path.at(-1);
    if(values.length)Object.defineProperty(parent,key,{value:values[0],writable:true,enumerable:true,configurable:true});
    else delete parent[key];
  }
  return snapshot;
}
function changed() { dirty=true; saveStatus('正在保存'); clearTimeout(timer); timer=setTimeout(()=>saveNow().catch(()=>{}),450); }
async function saveNow() {
  try {
    if (state) state.projects.forEach(syncEpisode);
    if(typeof wbMutation!=='undefined'&&wbMutation)await wbMutation;
    clearTimeout(timer);
    if (saving) await saving;
    if (conflict) throw new Error('存在版本冲突，请先下载备份再刷新。');
    // Explicit actions must materialize the displayed draft before using its ID.
    if(typeof implicitProjectId!=='undefined'&&state.projects.some(p=>p.id===implicitProjectId))dirty=true;
    if (!dirty) return;
    const originalSnapshot=clone(state);
    const saveOwner=typeof session!=='undefined'&&session.authRequired?session.user?.id:null;
    let snapshot=originalSnapshot,base=workspaceSaveBases.get(revision),saveRevision=revision; dirty=false;
    saving=(async()=>{try {
      let result,submittedTag;
      const sessionAtStart=typeof resourcePollSession==='undefined'?null:resourcePollSession;
      for(let attempt=0;;attempt++){
        try{
          const patch=base&&patchSaveBases.get(base);
          let body=JSON.stringify(patch?{revision:saveRevision,patchVersion:1,baseTag:patch.tag,changes:workspaceChanges(base,snapshot,patch.projectAppend)}:{revision:saveRevision,state:snapshot});
          if(patch&&body.length>1024*1024){
            const full=JSON.stringify({revision:saveRevision,ifBaseTag:patch.tag,state:snapshot});
            if(new Blob([full]).size<new Blob([body]).size)body=full;
          }
          const headers={'Content-Type':'application/json'};
          if(saveOwner)headers['X-Longlong-User']=saveOwner;
          result=await api('/api/state',{method:'POST',headers,body});
          if(result?.revision!==saveRevision+1||(!Array.isArray(result.state?.projects)&&!(patch&&Array.isArray(result.changes)&&result.baseTag)))
            throw new Error('未收到工作台对这次保存的确认，本页改动仍然保留。');
          if(Array.isArray(result.changes)){
            result.state=applyWorkspaceChanges(clone(snapshot),result.changes);
            submittedTag=patch.tag;
          }
          break;
        }
        catch(error){
          if(error.status!==409||attempt>=2||!base||!error.data?.state||typeof mergeWorkspaceSave!=='function')throw error;
          const merged=mergeWorkspaceSave(snapshot,base,error.data.state);
          if(!merged)throw error;
          snapshot=merged;base=clone(error.data.state);saveRevision=error.data.revision;
          rememberPatchBase(base,error.data);
        }
      }
      if(typeof implicitProjectId!=='undefined'&&snapshot.projects.some(p=>p.id===implicitProjectId))implicitProjectId=null;
      revision=result.revision;rememberWorkspaceResponse(result);
      // The retry was committed. Edits typed since the first request still need
      // to agree with the peer changes folded into that retry.
      if(result.state&&typeof acceptWorkbenchSave==='function'&&acceptWorkbenchSave(originalSnapshot,result.state,snapshot)===false){
        const error=new Error('先前的修改已保存。继续输入的内容与共享修改冲突，请先下载本地改动。');
        error.status=409;error.data=result;throw error;
      }
      // Only a patch based on the acknowledged state also covers our current media list.
      if(submittedTag&&result.baseTag&&sessionAtStart===resourcePollSession){
        const currentTag=resourcePollTags.get('/api/state');
        if(currentTag?.replace(/^W\//,'')===submittedTag)
          resourcePollTags.set('/api/state',currentTag.startsWith('W/')?'W/'+result.baseTag:result.baseTag);
      }
      saveStatus(savedLocationText());
    } catch(e) { dirty=true; conflict=e.status===409; saveStatus(conflict?'版本冲突 · 请先备份':'保存失败 · 点击重试',true); toast(e.message,true); throw e; }})();
    try { await saving; } finally { saving=null; }
    if(dirty) await saveNow();
  } catch (error) {
    if (error.status===409 && typeof renderConflict==='function') render();
    throw error;
  }
}
// Asks in the app's own confirmation dialog when it is loaded; resolves true to go ahead.
function confirmAction(options){return typeof askConfirm==='function'?askConfirm(options):Promise.resolve(confirm(options.message));}
// Capture before any renderer detaches editors, restore after every renderer has
// finished. The page scrolls at document level; main is not always a scroller.
let renderedViewportScope=null;
let renderAnchorRoot=null,renderAnchorValue='',renderAnchorFrame=null;
function suspendRenderAnchoring(root){
 if(!root?.style)return;
 if(renderAnchorFrame!==null){cancelAnimationFrame(renderAnchorFrame);renderAnchorFrame=null;}
 if(!renderAnchorRoot){renderAnchorRoot=root;renderAnchorValue=root.style.overflowAnchor;}
 root.style.overflowAnchor='none';
}
function releaseRenderAnchoring(){
 if(!renderAnchorRoot)return;
 if(renderAnchorFrame!==null)cancelAnimationFrame(renderAnchorFrame);
 // Let the final layout paint before restoring native anchoring. Otherwise
 // Chrome can apply a second scroll correction after our own restoration.
 renderAnchorFrame=requestAnimationFrame(()=>{renderAnchorFrame=requestAnimationFrame(()=>{renderAnchorRoot.style.overflowAnchor=renderAnchorValue;renderAnchorRoot=null;renderAnchorFrame=null;});});
}
function renderViewportScope(){const p=state&&project();return JSON.stringify([page,p?.id,p?.activeEpisodeId,page==='board'?p?.episodes?.find(e=>e.id===p.activeEpisodeId)?.activePlanId:null]);}
const viewportRows='[data-wb-row],[data-view-key]';
const viewportControls='button[data-action],input[type=checkbox],input[type=radio],select,summary';
const viewportKey=row=>row?.dataset.wbRow||row?.dataset.viewKey;
const nativeViewNodes='details,textarea,input,pre,[data-view-scroll],video[controls],audio[controls],.production-comparison>section,.production-media-results,.production-text-result,.episode-plan-comparison>section,.episode-directory-list,.canvas-node-body p,.compact-nav';
// Identity follows business records; local paths disambiguate repeated controls.
// Never use document-wide indexes: inserting a result must not steal another form's state.
function viewNodeKey(node,root){
 if(!node||!root?.contains?.(node))return null;
 const parts=[];
 for(let el=node;el&&el!==root;el=el.parentElement){
  if(el.dataset?.viewKey||el.dataset?.viewOwner||el.dataset?.wbRow){parts.unshift(el.dataset.viewOwner||viewportKey(el));break;}
  const attrs=[...el.attributes].filter(a=>a.name==='id'||a.name==='name'||a.name.startsWith('data-')&&!['data-render-key','data-production-markup','data-progress-key'].includes(a.name));
  const signature=el.tagName+JSON.stringify(attrs.map(a=>[a.name,a.value]));
  if(attrs.length){parts.unshift(signature);if(el.id)break;}
  else {const peers=[...(el.parentElement?.children||[])].filter(n=>n.tagName===el.tagName&&n.classList?.[0]===el.classList?.[0]);parts.unshift(el.tagName+'.'+(el.classList?.[0]||'')+':'+peers.indexOf(el));}
 }
 return parts.join('/');
}
function captureNativeView(root){
 const entries=new Map();if(!root?.querySelectorAll)return entries;
 for(const node of root.querySelectorAll(nativeViewNodes)){
  // These disclosures are intentionally controlled by workbench/compare actions.
  if(node.matches('details')&&node.closest('[data-wb-row],#wb-generation,.episode-mobile-directory,[data-service-group]'))continue;
  const key=viewNodeKey(node,root);if(!key)continue;
  entries.set(key,{node,open:node.tagName==='DETAILS'?node.open:undefined,top:node.scrollTop,left:node.scrollLeft,value:node.value,
   media:['VIDEO','AUDIO'].includes(node.tagName)?{src:node.getAttribute('src'),playing:!node.paused}:null,
   start:node.selectionStart,end:node.selectionEnd,direction:node.selectionDirection,focused:document.activeElement===node});
 }
 return entries;
}
function restoreNativeView(root,entries){
 if(!entries?.size||!root?.querySelectorAll)return;
 for(let node of root.querySelectorAll(nativeViewNodes)){
  const saved=entries.get(viewNodeKey(node,root));if(!saved)continue;
  if(saved.open!==undefined)node.open=saved.open;
  if(saved.media){if(saved.media.src!==node.getAttribute('src'))continue;if(saved.node!==node){node.replaceWith(saved.node);node=saved.node;}if(saved.media.playing&&node.paused)node.play()?.catch(()=>{});continue;}
  // Same field and same rendered value: keep selection, undo and the actual input node.
  // A changed template or selected result must still display its new value.
  if(saved.value!==undefined&&saved.value!==node.value)continue;
  if(saved.focused&&saved.node!==node&&['INPUT','TEXTAREA'].includes(node.tagName)&&node.type!=='file'&&node.type!=='password'){
   for(const attr of [...saved.node.attributes])if(!node.hasAttribute(attr.name))saved.node.removeAttribute(attr.name);
   for(const attr of [...node.attributes])saved.node.setAttribute(attr.name,attr.value);
   if(['checkbox','radio'].includes(node.type))saved.node.checked=node.checked;
   node.replaceWith(saved.node);node=saved.node;
  }
  if(saved.focused){node.focus({preventScroll:true});if(saved.start!==null&&saved.start!==undefined)node.setSelectionRange?.(saved.start,saved.end,saved.direction);}
  node.scrollTop=saved.top;node.scrollLeft=saved.left;
 }
}
let pageComposing=null,pageRenderPending=false,pageRendering=false;
function flushPendingPageRender(){if(pageRenderPending&&!pageComposing?.isConnected&&!document.querySelector('.select-menu')?.isConnected){pageRenderPending=false;render();}}
document.addEventListener('compositionstart',event=>{if(event.target.closest?.('main')&&event.target.matches?.('input,textarea'))pageComposing=event.target;});
document.addEventListener('compositionend',()=>{pageComposing=null;queueMicrotask(flushPendingPageRender);});
document.addEventListener('select-menu-close',()=>queueMicrotask(flushPendingPageRender));
function updateViewRegion(host,update){
 if(!host)return;
 if(pageRendering||!document.scrollingElement){update();return;}
 const view=captureRenderViewport();
 try{update();}finally{restoreRenderViewport(view);}
}
function captureRenderViewport(){
 const scope=renderViewportScope();
 const root=document.scrollingElement,main=$('main'),active=document.activeElement;
 const rows=[...document.querySelectorAll(viewportRows)],visible=rows.filter(r=>{const rect=r.getBoundingClientRect();return rect.bottom>60&&rect.top<window.innerHeight;});
 const control=active?.closest?.(viewportControls),owner=control?.closest?.(viewportRows);
 const anchor=visible.includes(owner)?owner:visible[0];
 const focus=control&&main?.contains(control)?{owner:viewportKey(owner),key:control.parentElement?viewNodeKey(control,main):null,attributes:[...control.attributes].filter(a=>a.name.startsWith('data-')||a.name==='name').map(a=>[a.name,a.value]),tag:control.tagName}:null;
 const items=rows.filter(row=>row.dataset.viewKey).map(row=>({id:viewportKey(row),details:[...row.querySelectorAll('details')].map(el=>el.open),scroll:[...row.querySelectorAll('pre')].map(el=>({top:el.scrollTop,left:el.scrollLeft}))}));
 const historyOpen=document.querySelector('#production-activity .production-history')?.open;
 const view={scope,preserve:scope===renderedViewportScope,top:root?.scrollTop||0,left:root?.scrollLeft||0,mainTop:main?.scrollTop||0,mainLeft:main?.scrollLeft||0,anchor:anchor&&{id:viewportKey(anchor),top:anchor.getBoundingClientRect().top},focus,items,historyOpen,native:captureNativeView(main)};
 suspendRenderAnchoring(root);return view;
}
function restoreRenderViewport(view){
 renderedViewportScope=renderViewportScope();
 releaseRenderAnchoring();
 const root=document.scrollingElement,main=$('main');if(!root)return;
 if(view.preserve)restoreNativeView(main,view.native);
 if(view.preserve&&view.historyOpen!==undefined){const history=document.querySelector('#production-activity .production-history');if(history)history.open=view.historyOpen;}
 if(view.preserve)for(const saved of view.items||[]){
  const row=[...document.querySelectorAll('[data-view-key]')].find(row=>viewportKey(row)===saved.id);if(!row)continue;
  row.querySelectorAll('details').forEach((el,i)=>{if(saved.details[i]!==undefined)el.open=saved.details[i];});
  row.querySelectorAll('pre').forEach((el,i)=>{const position=saved.scroll[i];if(position){el.scrollTop=position.top;el.scrollLeft=position.left;}});
 }
 if(main){main.scrollTop=view.preserve?view.mainTop:0;main.scrollLeft=view.preserve?view.mainLeft:0;}
 root.scrollTop=view.preserve?view.top:0;root.scrollLeft=view.preserve?view.left:0;
 if(!view.preserve)return;
 const anchor=view.anchor&&[...document.querySelectorAll(viewportRows)].find(r=>viewportKey(r)===view.anchor.id);
 if(anchor)root.scrollTop+=anchor.getBoundingClientRect().top-view.anchor.top;
 const focus=view.focus;
 if(focus&&(!document.activeElement||document.activeElement===document.body)){
  const candidates=[...document.querySelectorAll(viewportControls)];
  candidates.find(el=>el.tagName===focus.tag&&(!focus.key||viewNodeKey(el,main)===focus.key)&&viewportKey(el.closest(viewportRows))===focus.owner&&focus.attributes.every(([key,value])=>el.getAttribute(key)===value))?.focus({preventScroll:true});
 }
}
// Image slots stay empty until a real image is imported; no placeholder art.
function shotArt() {return '<div class="blank-art" aria-label="尚无画面"></div>';}
function render() {
  const p=project(); if(!p) return;
  if(!p.shots.some(s=>s.id===shotId)) shotId=p.shots[0]?.id;
  const n=stats(p);
  const menus=[['script','script','剧本'],['assets','assets','角色和场景'],['board','studio','分镜出片'],['export','export','导出'],['plugins','plug','AI 服务'],['prompts','script','系统提示词']];
  const admin=typeof isAdmin!=='function'||isAdmin();
  app.innerHTML=`<div class="shell"><nav class="rail" aria-label="全局导航"><a class="mark" href="#" data-action="project-home" aria-label="返回项目首页">龙<span>·</span></a><button class="rail-button ${!['settings','prompts','tasks','plugins'].includes(page)?'active':''}" data-action="nav" data-page="studio" title="制作空间" aria-label="制作空间">${icon('studio',23)}</button><button class="rail-button ${page==='tasks'?'active':''}" data-action="nav" data-page="tasks" title="生成记录" aria-label="生成记录">${icon('tasks',23)}</button><div class="rail-bottom">${admin?`<button class="rail-button ${['settings','plugins','prompts'].includes(page)?'active':''}" data-action="nav" data-page="settings" title="后台管理" aria-label="后台管理">${icon('settings',22)}</button>`:''}<div class="avatar" title="${sharedWorkspaceMode()?esc(session.user?.displayName||session.user?.username||'共享工作空间'):'本机工作空间'}">${sharedWorkspaceMode()?esc(Array.from(session.user?.displayName||session.user?.username||'共')[0]):'本'}</div></div></nav>
  <aside class="sidebar"><div class="brand">龙龙AI <span>STUDIO</span></div><div class="space-label">制作空间 <span>${sharedWorkspaceMode()?'SHARED':'LOCAL'}</span></div><button class="project-picker" data-action="projects"><span class="project-icon">${icon('studio',20)}</span><span><strong>${esc(p.name)}</strong><small>${esc(p.episode)}</small></span>${icon('down',15)}</button><div class="side-nav">${menus.map(([id,ic,label])=>`<button data-action="nav" data-page="${id}" class="${page===id?'active':''}">${icon(ic)}<span>${label}</span>${id==='review'&&n.issues?`<b>${n.issues}</b>`:''}</button>`).join('')}</div><div class="side-bottom"><div class="local-dot">${sharedWorkspaceMode()?'数据保存在本机':'数据保存在这台电脑'}</div><p>从一个好故事，<br>到每一个好镜头。</p><button class="text-button" data-action="backup">${icon('download',14)} 备份工作区</button></div></aside>
  <main><header class="topbar"><div class="breadcrumbs"><button class="text-button" data-action="project-home">${icon('grid',14)} 返回项目</button> ${icon('arrow',12)} <span>${esc(p.name)}</span></div><div class="top-actions"><button id="save-status" class="save-status" data-action="save">${icon('check',13)}${conflict?'版本冲突 · 请先备份':dirty?'正在保存':savedLocationText()}</button></div></header><div class="content"><div class="page-heading" ${page==='plugins'&&serviceConfig.builtinCapabilities?'hidden':''}><div><div class="eyebrow">${page==='board'?'STORYBOARD WORKSPACE':'LONGLONG PRODUCTION'}</div><h1>${menus.find(x=>x[0]===page)?.[2]||({settings:'后台管理',tasks:'生成记录'}[page])}</h1></div><div class="heading-actions">${page==='board'?`<button class="button primary" data-action="new-shot">${icon('plus',16)} 添加镜头</button>`:page==='assets'?`<button class="button primary" data-action="new-asset">${icon('plus',16)} 添加资产</button>`:page==='export'?``:''}</div></div>
  <nav class="compact-nav" aria-label="项目页面">${menus.map(([id,ic,label])=>`<button class="${page===id?'active':''}" data-action="nav" data-page="${id}">${icon(ic,15)} ${label}</button>`).join('')}</nav>
  ${({script:renderScript,assets:renderAssets,board:(p,n)=>renderWorkbench(p,n),export:renderExport,settings:renderSettings,prompts:renderPrompts,tasks:renderTasks,plugins:renderPlugins,canvas:(p,n)=>freeGeneration.panel(p,n)}[page]||((p,n)=>renderWorkbench(p,n)))(p,n)}</div></main></div>`;
  if(dirty||conflict) saveStatus(conflict?'版本冲突 · 请先备份':'正在保存',conflict);
}
function reviewCandidate(s){const list=s.candidates||[];return list.find(c=>c.id===s.selectedId)||list.at(-1);}
function renderMedia(m,{deferVideo=false}={}) {
  if(m.mime.startsWith('video/')) return `<video controls playsinline preload="${deferVideo?'none':'metadata'}" src="${mediaURL(m.id)}"></video>`;
  if(m.mime.startsWith('audio/')) return `<audio controls src="${mediaURL(m.id)}"></audio>`;
  return `<img src="${mediaURL(m.id)}" alt="${esc(m.name)}">`;
}
function compilePrompt(p,s) {
  return PromptModel.compiledText(s,()=>baseCompilePrompt(p,s));
}
function baseCompilePrompt(p,s) {
  if(s.internalShots&&typeof segmentDescription==='function')return segmentDescription(p,s);
  const refs=boundRefs(s).filter(a=>getMedia(a.mediaId));
  return `${p.style||''}。${p.ratio||''}。${s.framing||''}\n\n开场：${s.opening||''}\n动作与表演：${s.action||''}\n结束：${s.ending||''}\n\n${s.dialogue?'原台词（按说话人顺序保留）：\n'+s.dialogue:'本镜无台词。'}\n\n${refs.length?'实际参考（请按本次工具上传顺序绑定）：\n'+refs.map(a=>`${a.name}：${getMedia(a.mediaId).name}；${a.description||''}`).join('\n'):'当前未绑定实际参考，以文字准备版制作。'}\n\n建议自然时长约 ${s.duration??6} 秒。保留当前站坐、空间锚点和道具归属；动作过程清楚。时长与声音路线按当前生成工具能力设置。`;
}
function openDialog(title, contents, submitLabel, callback, {readOnlyWhileSaving=false}={}) {
  $('#dialog').classList.remove('wide-dialog');
  if(typeof releaseSequencePreview==='function')releaseSequencePreview();
  const dialog=$('#dialog'); dialog.classList.remove('episode-manager-dialog','plugin-dialog'); dialog.innerHTML=`<form><div class="dialog-heading"><h2 id="dialog-title">${esc(title)}</h2><button type="button" class="icon-button" data-action="close-dialog" aria-label="关闭">${icon('close',18)}</button></div>${contents}<div class="dialog-actions"><p class="inline-error dialog-error" role="alert" hidden></p><button type="button" class="button subtle" data-action="close-dialog">取消</button>${submitLabel?`<button class="button primary" type="submit">${submitLabel}</button>`:''}</div></form>`;
  $('form',dialog).onsubmit=async e=>{
    e.preventDefault();
    const form=e.target;
    if(form.dataset.submitting==='true')return;
    const button=$('[type="submit"]',dialog),errorBox=$('.dialog-error',dialog);
    const fields=readOnlyWhileSaving?[...form.querySelectorAll('input:not([readonly]):not([type=checkbox]):not([type=radio]),textarea:not([readonly])')]:[];
    const selects=readOnlyWhileSaving?[...form.querySelectorAll('select:not(:disabled),input[type=checkbox]:not(:disabled),input[type=radio]:not(:disabled)')]:[];
    errorBox.hidden=true;errorBox.textContent='';form.dataset.submitting='true';
    if(button)button.disabled=true;
    for(const field of fields)field.readOnly=true;
    try{
      const submitted=new FormData(form);
      for(const select of selects)select.disabled=true;
      await callback(submitted);
      if($('form',dialog)===form)dialog.close();
    }catch(err){
      if($('form',dialog)===form){
        errorBox.textContent=err.message;errorBox.hidden=false;errorBox.scrollIntoView({block:'nearest'});
        if(button)button.disabled=false;
      }else toast(err.message,true);
    }finally{
      for(const field of fields)field.readOnly=false;
      for(const select of selects)select.disabled=false;
      delete form.dataset.submitting;
    }
  };
  if(typeof lockAdminControls==='function')lockAdminControls();
  if(!dialog.open)dialog.showModal();
  if(typeof focusDialogStart==='function')focusDialogStart(dialog);
}
function input(label,name,value='',type='text') {return `<label class="field"><span>${label}</span><input name="${name}" value="${esc(value)}" type="${type}" required></label>`;}
function textInput(label,name,value='') {return `<label class="field"><span>${label}</span><textarea name="${name}" rows="5" required>${esc(value)}</textarea></label>`;}
function pickFile(accept, callback) {const picker=$('#file-picker');picker.value='';picker.accept=accept;fileAction=callback;picker.click();}
async function upload(file) {
  if(file.size>256*1024*1024) throw new Error('单个素材请控制在256MB内。');
  toast('正在导入 '+file.name+'…');
  const m=await api('/api/media?name='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
  media.push(m); return m;
}
function downloadJSON(data,name) { const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),3000); }
const actions={
  nav: el=>navigate(el.dataset.page==='studio'?(typeof productionSavedPage==='function'&&productionPages.includes(productionSavedPage(project()))?productionSavedPage(project()):'board'):el.dataset.page),
  'close-dialog':()=>$('#dialog').close(),
  save:()=>state&&saveNow(),
  'new-shot':()=>openDialog(page==='board'?'添加镜头':'添加一个镜头',input(page==='board'?'镜头名称':'镜头名称','title',page==='board'?'新的镜头':'新的镜头')+input('计划时长 / 秒','duration','6','number')+textInput('画面与动作','action'),page==='board'?'添加':'添加镜头',data=>{const duration=Number(data.get('duration'));if(!Number.isFinite(duration)||duration<=0||duration>3600)throw new Error('时长需要在0到3600秒之间。');const s={id:uid(),title:data.get('title'),duration,action:data.get('action'),dialogue:'',opening:'',ending:'',framing:'稳定机位',source:'',notes:'',referenceIds:[],referenceBindings:[],candidates:[],selectedId:null,issues:[]};project().shots.push(s);shotId=s.id;filter='all';changed();navigate('board');}),
  'move-shot':el=>{const p=project(),i=p.shots.indexOf(currentShot()),j=i+Number(el.dataset.dir);if(j<0||j>=p.shots.length)return;[p.shots[i],p.shots[j]]=[p.shots[j],p.shots[i]];changed();render();},
  candidate:el=>{candidateId=el.dataset.id;render();},
  'upload-candidate':()=>{
    const p=project(),s=currentShot(),episode=p.episodes.find(e=>e.id===p.activeEpisodeId);
    if(!s||!episode)return;
    const target={kind:'candidate',projectId:p.id,episodeId:episode.id,planId:episode.activePlanId||episode.id+'-plan',shotId:s.id,
      snapshot:{title:s.title,action:s.action,dialogue:s.dialogue,opening:s.opening,ending:s.ending,framing:s.framing,duration:s.duration,
       references:clone(boundRefs(s)),provenance:'导入时工作台输入，未核验实际生成请求',prompt:compilePrompt(p,s)}};
    pickFile('image/png,image/jpeg,image/webp,image/gif,video/mp4,video/quicktime,video/webm',file=>importScopedMedia(file,target,(result,refreshed)=>{
      const current=project(),ep=current?.episodes.find(e=>e.id===current.activeEpisodeId);
      if(current?.id===target.projectId&&ep?.id===target.episodeId&&(ep.activePlanId||ep.id+'-plan')===target.planId&&currentShot()?.id===target.shotId)
       candidateId=result.importId;
      render();toast('候选已加入原镜头「'+result.shotName+'」。'+(refreshed?'':'列表将在刷新后显示。'));
    }));
  },
  'use-candidate':el=>{const s=currentShot();s.selectedId=s.selectedId===el.dataset.id?null:el.dataset.id;changed();render();},
  'new-asset':()=>openDialog('添加制作资产',input('名称','name')+`<label class="field"><span>类型</span><select name="kind"><option value="character">角色 · 出镜</option><option value="voice">角色 · 仅声音（广播 / 系统等）</option><option value="scene">场景</option><option value="prop">道具</option></select></label>`+textInput('用途与稳定特征','description'),'添加资产',data=>{const name=String(data.get('name')||'').trim(),kind=data.get('kind');if(!name)throw new Error('请填写资产名称。');if(kind==='voice'&&voiceLabel(name).mode==='narration')throw new Error('旁白统一从「更多 → 全篇声音设置」创建。');const a={id:uid(),name,kind,description:data.get('description'),mediaId:null};project().assets.push(a);includeEpisodeAsset(project(),a.id);changed();render();}),
  'script-revision':()=>{const p=project();if(!p.script.trim())return toast('先写一段剧本。');p.scriptRevisions.unshift({id:uid(),createdAt:new Date().toISOString(),text:p.script});changed();render();toast('已保存独立剧本版本。');},
  template:el=>{templateEditorIndex=Number(el.dataset.id);render();const picker=$('[data-template-browse]'),target=picker?.getClientRects?.().length?picker:$('[data-action="template"][aria-current]');target?.focus?.({preventScroll:true});},
  'copy-template':async el=>{await copyText(templateView(project(),Number(el.dataset.id)).text);toast('已复制当前显示的正文。');},
  'reset-template':el=>{const owner=el.dataset.scope==='project'?state.projects.find(p=>p.id===el.dataset.project):state;if(!hasTpl(owner?.templates,el.dataset.id))return;delete owner.templates[el.dataset.id];changed();render();},
};
document.addEventListener('click',async e=>{const el=e.target.closest('[data-action]');if(!el||el.disabled)return;e.preventDefault();try{if(typeof needsHomeWorkspace==='function'&&needsHomeWorkspace(el)){await openHomeAction(el);return;}await actions[el.dataset.action]?.(el);}catch(err){toast(err.message,true);}});
document.addEventListener('input',e=>{const el=e.target;
  if(el.dataset.field){const target=el.dataset.scope==='project'?project():currentShot();if(!target)return;const key=el.dataset.field;if(key==='duration'){const v=Number(el.value);if(!Number.isFinite(v)||v<=0||v>3600){el.setCustomValidity('请输入0到3600之间的秒数');return;}el.setCustomValidity('');target[key]=v;}else target[key]=el.value;changed();}
  if(el.dataset.candidateField){const c=currentShot().candidates.find(c=>c.id===el.dataset.id);c[el.dataset.candidateField]=el.value;changed();}
  if(el.dataset.template!==undefined){const owner=el.dataset.templateScope==='project'?state.projects.find(p=>p.id===el.dataset.templateProject):state;if(owner){(owner.templates||={})[el.dataset.template]=el.value;changed();syncTemplateEditor();}}
});
document.addEventListener('change',async e=>{const el=e.target;
  if(el.id==='file-picker'&&el.files[0]){
    const file=el.files[0],consume=fileAction;
    el.value='';fileAction=null;
    try{await consume?.(file);}catch(err){toast(err.message,true);}
  }
});
// Images stay small in the layout; click one to view it full size.
const zoomable='.preview>img,.preview>.scene-art';
function closeLightbox(box){
  if(!box||box.dataset.closing)return;box.dataset.closing='1';box.style.pointerEvents='none';
  const shown=box.firstElementChild,source=box.zoomSource,zoom=globalThis.motionZoom?.(source,shown,{back:true});
  if(!zoom){box.remove();return;}
  box.animate?.([{opacity:1},{opacity:0}],{duration:zoom.effect.getTiming().duration,easing:'ease-in',fill:'forwards'});
  zoom.finished.catch(()=>{}).finally(()=>box.remove());
}
document.addEventListener('click',e=>{const m=e.target.closest(zoomable);if(!m)return;const box=document.createElement('div');box.className='lightbox';box.title='点击关闭';box.append(m.cloneNode(true));box.zoomSource=m;box.addEventListener('click',()=>closeLightbox(box));document.body.append(box);globalThis.motionZoom?.(m,box.firstElementChild);});
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeLightbox(document.querySelector('.lightbox:not([data-closing])'));});
window.addEventListener('beforeunload',e=>{if(dirty||saving){e.preventDefault();e.returnValue='';}});
async function loadFullWorkspace({requireServices=false}={}) {
  const generation=typeof resourcePollSession==='undefined'?null:resourcePollSession;
  const [result]=await Promise.all([api('/api/state'),
    typeof loadServices==='function'?loadServices({required:requireServices}):null]);
  if(typeof resourcePollSession!=='undefined'&&generation!==resourcePollSession)throw new Error('登录身份已变化，请重新打开工作区。');
  state=result.state;revision=result.revision;media=result.media;
  if(typeof acceptResourcePoll==='function')acceptResourcePoll('/api/state',result);
  if(typeof normalizeWorkspace==='function')normalizeWorkspace();
  render();
  if(typeof loadWorkflowPopularity==='function')void loadWorkflowPopularity();
}

async function boot() {
  try {
    if(typeof ensureSession==='function'&&!(await ensureSession())) return;
    if(!state&&typeof openProjectHome==='function'&&window.location&&!new URLSearchParams(window.location.hash.slice(1)).has('project')){
      await openProjectHome();
    }else await loadFullWorkspace();
  } catch(e) {app.innerHTML=`<div class="loading">工作区暂时无法打开<span class="inline-error">${esc(e.message)}</span><button class="button primary" onclick="location.reload()">重新打开</button></div>`;}
}
