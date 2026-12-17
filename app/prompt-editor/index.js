import {Editor} from '@tiptap/core';
import Document from '@tiptap/extension-document';
import Paragraph from '@tiptap/extension-paragraph';
import Text from '@tiptap/extension-text';
import HardBreak from '@tiptap/extension-hard-break';
import Mention from '@tiptap/extension-mention';
import {UndoRedo,Placeholder} from '@tiptap/extensions';
import {PluginKey,TextSelection} from '@tiptap/pm/state';
import {closeHistory} from '@tiptap/pm/history';
import {exitSuggestion} from '@tiptap/suggestion';
import {computePosition,flip,shift,offset,autoUpdate} from '@floating-ui/dom';

const M=globalThis.PromptModel,sessions=new Map();let active=null,tooltip=null,replaceMenu=null,renderQueued=false,workspaceState=null,shotInputs=new WeakMap();
const sessionLimit=8;
function releaseSession(key,session){
  session.closeSuggestion?.();session.root.remove();session.editor.destroy();sessions.delete(key);
  if(active===session)active=null;
}
function pruneSessions(p,keep){
  for(const [key,session] of sessions){
    // Cached editors must not retain removed projects, episodes or plans.
    const [projectId,episodeId,planId,shotId]=JSON.parse(key),owner=state?.projects.find(x=>x.id===projectId),ep=owner?.episodes.find(x=>x.id===episodeId);
    const shots=owner?.activeEpisodeId===episodeId&&ep?.activePlanId===planId?owner.shots:ep?.activePlanId===planId?ep.shots:ep?.plans?.find(x=>x.id===planId)?.shots;
    if(owner!==p||!shots?.some(x=>x.id===shotId))releaseSession(key,session);
  }
  // Refresh insertion order so recently used editors keep their undo history.
  if(keep&&sessions.has(keep)){const session=sessions.get(keep);sessions.delete(keep);sessions.set(keep,session);}
  while(sessions.size>sessionLimit){const [key,session]=sessions.entries().next().value;releaseSession(key,session);}
}
const kindNames={character:'人物',scene:'场景',prop:'道具',voice:'声音'};
const el=(tag,cls,value)=>{const x=document.createElement(tag);if(cls)x.className=cls;if(value!=null)x.textContent=value;return x;};
const rootDocument=Document.extend({addAttributes(){return {references:{default:[]},referenceOrder:{default:[]},referencePolicy:{default:null}};}});
// ProseMirror toJSON reuses attrs objects; clone before changing reference snapshots.
const payload=editor=>{const doc=M.copy(editor.getJSON());if(doc.attrs&&doc.attrs.referencePolicy==null)delete doc.attrs.referencePolicy;return {version:1,doc};};
const projectView=p=>({...p,assets:episodeAssets(p),_mediaTypes:Object.fromEntries(media.map(m=>[m.id,m.mime.split('/')[0]]))});
const ownerKey=(p,s)=>JSON.stringify([p.id,p.activeEpisodeId,p.episodes.find(e=>e.id===p.activeEpisodeId)?.activePlanId||'',s.id]);
function thumbnail(r,cls='prompt-thumb'){
  const box=el('span',cls),m=getMedia(r.mediaId);
  if(m?.mime.startsWith('image/')){const img=el('img');img.src=mediaURL(m.id);img.alt='';img.loading='lazy';img.draggable=false;img.addEventListener('error',()=>{img.remove();box.textContent='图';});box.append(img);}
  else {box.textContent=m?.mime.startsWith('audio/')?'音':(r.name||'图').slice(0,1);box.classList.add('prompt-thumb-empty');}
  return box;
}
function hideTooltip(){tooltip?.remove();tooltip=null;}
function showTooltip(dom,r){
  hideTooltip();tooltip=el('div','prompt-tooltip');const m=getMedia(r.mediaId);
  if(m?.mime.startsWith('image/')){const img=el('img');img.src=mediaURL(m.id);img.alt=r.name||'参考图';tooltip.append(img);}
  const a=project()?.assets.find(a=>a.id===r.assetId),v=a?.versions?.find(v=>v.id===r.versionId);
  tooltip.append(el('strong','',a?.name||r.name||'资产'),el('small','',v?.name||(!m?'待补参考文件':'本镜冻结参考')));document.body.append(tooltip);
  const tip=tooltip;computePosition(dom,tip,{strategy:'fixed',placement:'top',middleware:[offset(8),flip(),shift({padding:12})]}).then(({x,y})=>{if(tip.isConnected)Object.assign(tip.style,{left:x+'px',top:y+'px'});});
}
function optionsFor(session,query=''){
  const p=session.p,used=M.references(payload(session.editor)),q=M.nameKey(query),list=[];
  for(const a of episodeAssets(p)){
    if(q&&![a.name,...a.aliases||[]].some(n=>M.nameKey(n).includes(q)))continue;
    const frozen=used.filter(r=>r.assetId===a.id);
    for(const r of frozen)list.push({ref:M.copy(r),name:a.name,kind:a.kind,detail:'本镜 · '+(a.versions?.find(v=>v.id===r.versionId)?.name||'已绑定版本')+({first_frame:' · 首帧',last_frame:' · 尾帧'}[r.role]||''),used:true});
    const versions=[...a.versions||[]].sort((a1,b)=>(b.id===a.currentVersionId)-(a1.id===a.currentVersionId));
    if(!versions.length)versions.push({id:a.currentVersionId||null,mediaId:a.mediaId||null,name:a.mediaId?'当前参考':'待补图'});
    for(const v of versions){
      if(frozen.some(r=>r.mediaId===v.mediaId&&((r.versionId||null)===v.id||!r.versionId)))continue;
      const r=M.ref({assetId:a.id,assetLookId:a.assetLookId||null,versionPinned:!!v.id&&v.id!==a.currentVersionId,versionId:v.id||null,name:a.name,description:[a.description,v.description].filter(Boolean).join('；'),mediaId:v.mediaId||null,role:a.kind==='voice'?'reference_audio':'reference_image'});
      list.push({ref:r,name:a.name,kind:a.kind,detail:v.name||'当前版本',used:false});
    }
  }
  return list.sort((a,b)=>Number(b.used)-Number(a.used));
}
function listbox(items,choose){
  const box=el('div','prompt-suggestions');box.setAttribute('role','listbox');box.setAttribute('aria-label','可选资产');box.id='prompt-asset-list';let selected=0;
  const rows=items.map((item,i)=>{const row=el('button','prompt-option');row.type='button';row.setAttribute('role','option');row.id='prompt-option-'+i;row.append(thumbnail(item.ref));const labels=el('span','prompt-option-label');labels.append(el('strong','',item.name),el('small','',`${kindNames[item.kind]||'资产'} · ${item.detail}${!item.ref.mediaId&&item.detail!=='待补图'?' · 待补图':''}`));row.append(labels);if(item.used)row.append(el('span','prompt-option-used','已用'));row.addEventListener('mousedown',e=>e.preventDefault());row.addEventListener('click',()=>choose(item));box.append(row);return row;});
  if(!rows.length)box.append(el('div','prompt-no-results','没有匹配资产'));
  const update=()=>{rows.forEach((r,i)=>{r.classList.toggle('selected',i===selected);r.setAttribute('aria-selected',String(i===selected));});if(active?.editor?.view.dom.isConnected){active.editor.view.dom.setAttribute('aria-activedescendant',rows[selected]?.id||'');}rows[selected]?.scrollIntoView({block:'nearest'});};
  update();return {box,key(event){if(event.key==='ArrowDown'||event.key==='ArrowUp'){selected=(selected+(event.key==='ArrowDown'?1:-1)+rows.length)%rows.length;update();return true;}if(event.key==='Enter'&&items[selected]){choose(items[selected]);return true;}return false;}};
}
function clearMenuAria(session){const dom=session.editor?.view.dom;dom?.setAttribute('aria-expanded','false');dom?.removeAttribute('aria-activedescendant');}
function suggestion(session,char){
  const key=new PluginKey('asset-suggestion-'+(char==='@'?'ascii':'fullwidth'));
  return {char,pluginKey:key,allowedPrefixes:null,allowSpaces:false,
    allow:({state,range})=>{const before=state.doc.textBetween(Math.max(0,range.from-1),range.from);return !/[a-z0-9_.+-]/i.test(before);},
    items:({query})=>optionsFor(session,query),
    command:({editor,range,props})=>{
      editor.view.dispatch(closeHistory(editor.state.tr));
      editor.chain().focus().insertContentAt(range,{type:'assetMention',attrs:{label:props.name,ref:props.ref}}).run();
      editor.view.dispatch(closeHistory(editor.state.tr));
    },
    render:()=>{let ui,unmount;const close=()=>{unmount?.();unmount=null;if(session.suggestionBox===ui?.box)session.suggestionBox=null;ui?.box.remove();ui=null;clearMenuAria(session);};const draw=props=>{close();ui=listbox(props.items,item=>props.command(item));session.suggestionBox=ui.box;unmount=props.mount(ui.box,{container:document.body});session.editor.view.dom.setAttribute('aria-expanded','true');session.closeSuggestion=()=>{exitSuggestion(session.editor.view,key);close();};};
      return {onStart:draw,onUpdate:draw,onExit:close,onKeyDown:({event,view})=>{if(event.isComposing||view.composing||event.keyCode===229)return false;if(event.key==='Escape'){session.closeSuggestion?.();return true;}return ui?.key(event)||false;}};
    }
  };
}
function closeReplacement(){replaceMenu?.cleanup?.();replaceMenu?.root.remove();replaceMenu=null;}
function openReplacement(session,node,getPos,anchor){
  hideTooltip();closeReplacement();session.closeSuggestion?.();const refId=node.attrs.ref.bindingId;
  const root=el('div','prompt-replace');root.append(el('strong','prompt-replace-title','更换本镜引用'));
  const search=el('input','prompt-replace-search');search.placeholder='搜索资产名称或别名';search.setAttribute('aria-label','搜索替换资产');root.append(search);let ui;
  const choose=item=>{
    // New versions keep this slot's role; an existing selection keeps its own.
    const kind=r=>getMedia(r.mediaId)?.mime.split('/')[0]||({reference_audio:'audio',reference_video:'video'}[r.role]||'image');
    const r=node.attrs.ref,selected={...M.copy(item.ref),role:kind(r)===kind(item.ref)?r.role||'reference_'+kind(r):'reference_'+kind(item.ref)};
    const d=M.replaceBinding(payload(session.editor),refId,selected,item.name);
    closeReplacement();replaceDocument(session,d,true);session.editor.commands.focus();
  };
  const draw=()=>{ui?.box.remove();ui=listbox(optionsFor(session,search.value),choose);root.append(ui.box);};draw();document.body.append(root);
  const cleanup=autoUpdate(anchor,root,()=>computePosition(anchor,root,{strategy:'fixed',placement:'bottom-start',middleware:[offset(6),flip(),shift({padding:12})]}).then(({x,y})=>{if(root.isConnected)Object.assign(root.style,{left:x+'px',top:y+'px'});}));
  replaceMenu={root,cleanup};search.addEventListener('input',draw);search.addEventListener('keydown',e=>{if(e.isComposing)return;if(e.key==='Escape'){closeReplacement();session.editor.commands.focus();e.preventDefault();}else if(ui.key(e))e.preventDefault();});search.focus();
}
function mentionExtension(session){return Mention.extend({name:'assetMention',selectable:true,
  addAttributes(){return {label:{default:''},ref:{default:null}};},
  parseHTML(){return [];}, // Only our checked internal clipboard payload may create nodes.
  renderHTML({node}){return ['span',{'data-asset-mention':'true'},node.attrs.label||node.attrs.ref?.name||'资产'];},
  renderText({node}){return node.attrs.label||node.attrs.ref?.name||'资产';},
  addKeyboardShortcuts(){return {Backspace:()=>{const {state,view}=this.editor,{empty,$from}=state.selection,n=$from.nodeBefore;if(empty&&n?.type.name===this.name){view.dispatch(state.tr.delete($from.pos-n.nodeSize,$from.pos));return true;}return false;},Delete:()=>{const {state,view}=this.editor,{empty,$from}=state.selection,n=$from.nodeAfter;if(empty&&n?.type.name===this.name){view.dispatch(state.tr.delete($from.pos,$from.pos+n.nodeSize));return true;}return false;}};},
  addNodeView(){return ({node,getPos})=>{
    let current=node;const dom=el('span','prompt-asset-chip');dom.contentEditable='false';dom.setAttribute('role','button');dom.tabIndex=-1;
    function paint(){const r=current.attrs.ref,a=session.p.assets.find(a=>a.id===r.assetId);dom.replaceChildren(thumbnail(r),el('span','prompt-asset-name',a?.name||r.name||current.attrs.label));dom.classList.toggle('missing',!getMedia(r.mediaId));dom.dataset.bindingId=r.bindingId;dom.setAttribute('aria-label',(a?.name||r.name||'资产')+'，点击更换引用');}
    session.refreshViews.add(paint);paint();dom.addEventListener('mouseenter',()=>showTooltip(dom,current.attrs.ref));dom.addEventListener('mouseleave',hideTooltip);dom.addEventListener('mousedown',e=>{e.preventDefault();});dom.addEventListener('click',e=>{e.preventDefault();e.stopPropagation();openReplacement(session,current,getPos,dom);});
    return {dom,update(next){if(next.type!==current.type)return false;current=next;paint();return true;},destroy:()=>{session.refreshViews.delete(paint);hideTooltip();},ignoreMutation:()=>true};
  };}
}).configure({suggestions:[suggestion(session,'@'),suggestion(session,'＠')]});}
function commit(session){
  const d=payload(session.editor);M.sync(session.shot,d);session.shot.promptOrigin='manual';session.signature=JSON.stringify(d);changed();refreshReferences(session);updateToolbar(session);globalThis.syncWorkbenchOptimizeButtons?.();
}
function refreshReferences(session){
  if(active!==session||page!=='board')return;
  wbRefreshRefStrip(session.p,session.shot);
  document.querySelectorAll('[data-reference]').forEach(box=>{const bindings=boundRefs(session.shot),r=bindings.find(r=>r.assetId===box.dataset.reference);box.checked=!!r;box.disabled=!r&&!getMedia(assetView(session.p,session.p.assets.find(a=>a.id===box.dataset.reference))?.mediaId);const label=box.closest('.reference');if(r&&label){const avatar=label.querySelector('.reference-avatar'),m=getMedia(r.mediaId);if(avatar&&m?.mime.startsWith('image/'))avatar.innerHTML=`<img src="${mediaURL(m.id)}" alt="">`;}});
  const title=document.querySelector('.references')?.previousElementSibling?.previousElementSibling?.querySelector('span');if(title)title.textContent=String(boundRefs(session.shot).length);
}
function replaceDocument(session,d,emit=true){
  const editor=session.editor,next=editor.schema.nodeFromJSON(d.doc),{from,to}=editor.state.selection;
  editor.view.dispatch(closeHistory(editor.state.tr));
  const tr=editor.state.tr.replaceWith(0,editor.state.doc.content.size,next.content);
  tr.setDocAttribute('references',next.attrs.references);tr.setDocAttribute('referenceOrder',next.attrs.referenceOrder);
  tr.setDocAttribute('referencePolicy',next.attrs.referencePolicy);
  tr.setSelection(TextSelection.between(tr.doc.resolve(Math.min(from,tr.doc.content.size)),tr.doc.resolve(Math.min(to,tr.doc.content.size))));
  tr.setMeta('preventUpdate',!emit);editor.view.dispatch(tr);
  editor.view.dispatch(closeHistory(editor.state.tr));
  if(!emit)session.signature=JSON.stringify(payload(editor));
}
function updateToolbar(session){
 for(const [name,available] of [['undo',session.editor.can().undo()],['redo',session.editor.can().redo()]]){
  session.root.querySelector('[data-editor-'+name+']').disabled=!available;
  const button=session.root.closest('.wb-row-prompt')?.querySelector('[data-command="'+name+'"]');if(button)button.disabled=!available;
 }
}
function makeSession(p,s,d,key){
  const session={p,shot:s,key,refreshViews:new Set(),root:el('section','prompt-editor-shell')},mount=el('div','prompt-editor-body');
  const bar=el('div','prompt-editor-toolbar'),hint=el('span','prompt-editor-hint','输入 @ 引用资产');bar.append(hint);
  for(const [name,label,fn] of [['mention','@ 添加资产',()=>session.editor.chain().focus().insertContent('@').run()],['undo','撤销',()=>session.editor.chain().focus().undo().run()],['redo','重做',()=>session.editor.chain().focus().redo().run()]]){const b=el('button','text-button',label);b.type='button';b.dataset['editor'+name[0].toUpperCase()+name.slice(1)]='';b.addEventListener('mousedown',e=>e.preventDefault());b.addEventListener('click',fn);bar.append(b);}
  session.root.append(bar,mount);
  session.editor=new Editor({element:mount,extensions:[rootDocument,Paragraph,Text,HardBreak,UndoRedo,Placeholder.configure({placeholder:'写下画面与动作，输入 @ 选择参考资产…'}),mentionExtension(session)],content:d.doc,
    editorProps:{attributes:{class:'prompt-editable',role:'textbox','aria-label':'本镜视频提示词','aria-multiline':'true','aria-autocomplete':'list','aria-controls':'prompt-asset-list','aria-expanded':'false',spellcheck:'false'},
      clipboardTextSerializer:slice=>{const temp={doc:{content:slice.content.toJSON()||[]}};if(temp.doc.content[0]?.type!=='paragraph')temp.doc.content=[{type:'paragraph',content:temp.doc.content}];return M.text(temp,M.readableLabel);},
      handleDOMEvents:{copy:(view,event)=>copySelection(session,event,false),cut:(view,event)=>copySelection(session,event,true),compositionend:()=>{if(renderQueued){renderQueued=false;setTimeout(()=>render(),0);}return false;}},
      handlePaste:(view,event)=>{
        const raw=event.clipboardData?.getData('application/x-longlong-prompt');
        if(raw){try{const clip=JSON.parse(raw);if(clip.projectId===session.p.id&&Array.isArray(clip.content)){const allowed=M.references(payload(session.editor)),pasted=new Map();const sanitize=n=>{if(n.type==='assetMention'){const r=n.attrs?.ref,a=assetView(session.p,session.p.assets.find(a=>a.id===r?.assetId));const known=allowed.some(b=>b.bindingId===r?.bindingId&&b.mediaId===r.mediaId)||a&&(!r.mediaId||a.mediaId===r.mediaId||a.versions?.some(v=>v.mediaId===r.mediaId));if(!known)return {type:'text',text:n.attrs?.label||r?.name||'资产'};let next=pasted.get(JSON.stringify(r));if(!next){next=M.ref(r);if(allowed.some(b=>b.bindingId===next.bindingId&&JSON.stringify(b)!==JSON.stringify(next)))next={...next,bindingId:next.bindingId+':paste:'+uid()};pasted.set(JSON.stringify(r),next);allowed.push(next);}return {type:'assetMention',attrs:{label:String(n.attrs.label||r.name||'资产'),ref:next}};}if(n.type==='paragraph')return {type:'paragraph',content:(n.content||[]).map(sanitize)};if(n.type==='text')return {type:'text',text:String(n.text||' ')};return {type:'hardBreak'};};session.editor.commands.insertContent(clip.content.map(sanitize));return true;}}catch{}}
        const value=event.clipboardData?.getData('text/plain');if(value!=null){session.editor.commands.insertContent(value.split(/\r?\n/).map(line=>({type:'paragraph',content:line?[{type:'text',text:line}]:[]})));return true;}return false;
      }},
    onUpdate:()=>commit(session),onTransaction:()=>{if(session.editor)updateToolbar(session);}
  });
  session.signature=JSON.stringify(payload(session.editor));updateToolbar(session);return session;
}
function copySelection(session,event,cut){
  if(!event.clipboardData)return false;const {state}=session.editor,selection=state.selection;if(selection.empty)return false;const slice=selection.content(),content=slice.content.toJSON()||[],d={doc:{content:content[0]?.type==='paragraph'?content:[{type:'paragraph',content}]}};
  event.clipboardData.setData('text/plain',M.text(d,M.readableLabel));event.clipboardData.setData('application/x-longlong-prompt',JSON.stringify({projectId:session.p.id,content}));event.preventDefault();if(cut)session.editor.commands.deleteSelection();return true;
}
function desiredDocument(p,s,decorateText=false){
  return M.forShot(projectView(p),decorateText?episodeShotView(p,s):s,s.prompt!==undefined?s.prompt:baseCompilePrompt(p,s),decorateText);
}
const workspaceShots=()=> (state?.projects||[]).flatMap(p=>[...(p.shots||[]),...(p.episodes||[]).flatMap(e=>[...(e.shots||[]),...(e.plans||[]).flatMap(plan=>plan.shots||[])])]);
const shotInput=s=>({prompt:s.prompt,references:JSON.stringify(s.referenceBindings||[])});
function rememberShotInputs(){for(const s of workspaceShots())if(!shotInputs.has(s))shotInputs.set(s,shotInput(s));}
function reconcileEditedShot(s){
  const before=shotInputs.get(s),next=shotInput(s);
  // Loading old documents is not a reference migration. Reconcile only input
  // fields changed since this workspace was loaded (including batch edits).
  if(before&&s.promptDoc){
    if((before.prompt!==next.prompt||before.references!==next.references)&&s.prompt!==M.text(s.promptDoc))delete s.promptDoc;
    else if(before.references!==next.references)M.sync(s,M.rebind(s.promptDoc,s.referenceBindings||[]));
  }
  shotInputs.set(s,shotInput(s));
}
const originalRender=render;
function resetSessions(){
  hideTooltip();closeReplacement();
  for(const [key,session] of sessions)releaseSession(key,session);
  sessions.clear();active=null;renderQueued=false;workspaceState=state;shotInputs=new WeakMap();rememberShotInputs();
}
render=function(){
  // Server refresh/adoption/restore installs a new root, even with identical IDs.
  // Local sidebar edits and shot navigation keep the same root and their history.
  if(workspaceState!==state)resetSessions();
  rememberShotInputs();
  if(active?.editor.view.composing){renderQueued=true;return;}
  hideTooltip();closeReplacement();const previous=active,focused=previous?.editor.isFocused;previous?.closeSuggestion?.();previous?.root.remove();active=null;
  originalRender();
  pruneSessions(page==='home'?null:state&&project());
  if(!state||page!=='board'||activeTab!=='prompt'||!currentShot())return;
  const p=project(),s=currentShot(),slot=document.querySelector('[data-field="prompt"]');if(!slot)return;
  const key=ownerKey(p,s),d=desiredDocument(p,s);let session=sessions.get(key);
  if(!session){session=makeSession(p,s,d,key);sessions.set(key,session);}else{session.p=p;session.shot=s;if(!session.editor.state.doc.eq(session.editor.schema.nodeFromJSON(d.doc)))replaceDocument(session,d,false);}
  pruneSessions(p,key);
  session.refreshViews.forEach(fn=>fn());
  active=session;const field=slot.closest('label');if(field){const wrapper=el('div',field.className);wrapper.append(field.firstElementChild,session.root);field.replaceWith(wrapper);}else slot.replaceWith(session.root);
  updateToolbar(session);
  if(previous===session&&focused)session.editor.commands.focus(undefined,{scrollIntoView:false});
};
// References changed by existing sidebar actions must enter the same undo history
// immediately, before another editor keystroke or a save can project stale refs.
const originalChanged=changed;
changed=function(){
  if(active)reconcileEditedShot(active.shot);
  if(active){const d=desiredDocument(active.p,active.shot,false);if(!active.editor.state.doc.eq(active.editor.schema.nodeFromJSON(d.doc))){replaceDocument(active,d,false);refreshReferences(active);}}
  originalChanged();
};
const originalSave=saveNow;
saveNow=async function(){
  for(const s of workspaceShots())reconcileEditedShot(s);
  return originalSave();
};
actions['copy-prompt']=async()=>{const d=desiredDocument(project(),currentShot());await copyText(M.text(d,M.readableLabel));toast('已复制本镜提示词。');};
function dismissPromptMenus(e){
 if(replaceMenu&&!replaceMenu.root.contains(e.target)&&!e.target.closest('.prompt-asset-chip'))closeReplacement();
 if(active?.suggestionBox&&!active.suggestionBox.contains(e.target)&&!active.root.contains(e.target))active.closeSuggestion?.();
}
document.addEventListener('pointerdown',dismissPromptMenus,true);
document.addEventListener('focusin',dismissPromptMenus);
document.addEventListener('keydown',e=>{if(e.key==='Escape'){hideTooltip();closeReplacement();}});
globalThis.PromptEditors={get active(){return active;},get retainedCount(){return sessions.size;},reset:resetSessions,can(p,s,name){return ['undo','redo'].includes(name)&&!!sessions.get(ownerKey(p,s))?.editor.can()[name]();},command(name){if(!active)return;if(name==='mention')return active.editor.chain().focus().insertContent('@').run();if(['undo','redo'].includes(name))return active.editor.chain().focus()[name]().run();},decorate(p,s){M.sync(s,M.forShot(projectView(p),s,s.prompt??baseCompilePrompt(p,s),true));}};
