'use strict';
let templateEditorIndex;
let promptLibraryMode='builtin';
const templateVersionView=new Map();
const customPurposeNames={assets:'资产提取', 'assets:character':'人物提取', 'assets:scene':'场景提取', 'assets:prop':'道具提取', 'assets:voice':'声音提取', novel:'小说改编', split:'分镜设计', prompt:'视频写词', asset_prompt:'资产生图写词', blocking:'首帧描述', memory:'故事记忆'};
function customTemplateOwner(){return templateScope==='project'?project():state;}
function availableCustomTemplates(p=project()){
  return templateScope==='project'?{...(state.promptLibrary||{}),...(p.promptLibrary||{})}:{...(state.promptLibrary||{})};
}
function customTemplateSelection(purpose,p=project()){
  const keys=purpose.startsWith('assets:')?[purpose,'assets']:[purpose];
  for(const owner of templateScope==='project'?[p,state]:[state])for(const key of keys){
    if(Object.hasOwn(owner.promptAssignments||{},key))return owner.promptAssignments[key];
  }
  return 'builtin';
}
function saveCustomTemplateVersion(owner,values,identifier){
  const name=String(values.name||'').trim(),body=String(values.body||'');
  if(!name||!body.trim())throw new Error('请填写模板名称和正文。');
  if(!Object.hasOwn(customPurposeNames,values.purpose))throw new Error('请选择模板用途。');
  const old=identifier?owner.promptLibrary?.[identifier]:null;
  if(identifier&&!old)throw new Error('请在模板所属范围编辑。');
  if(old&&old.purpose!==values.purpose)throw new Error('已有模板的用途不能改变；可以另建模板。');
  const id=identifier||uid(),version=(old?.versions.length||0)+1;
  (owner.promptLibrary||={})[id]={id,name,purpose:values.purpose,versions:[...(old?.versions||[]),{version,body,createdAt:new Date().toISOString()}]};
  return owner.promptLibrary[id];
}
function chooseCustomTemplate(owner,purpose,selection){
  if(selection==='inherit'){if(owner.promptAssignments)delete owner.promptAssignments[purpose];return;}
  if(selection!=='builtin'){
    const record={...(state.promptLibrary||{}),...(owner.promptLibrary||{})}[selection.templateId];
    if(!record||record.purpose!==purpose||!record.versions.some(v=>v.version===selection.version))throw new Error('模板用途或版本不存在。');
  }
  (owner.promptAssignments||={})[purpose]=selection;
}
function renderCustomTemplateLibrary(p){
  const owner=customTemplateOwner(),records=Object.values(availableCustomTemplates(p)),purposes=templateMeta?.purposes||customPurposeNames;
  const scope=`<label class="field"><span>编辑范围</span><select name="template-scope"><option value="project" ${templateScope==='project'?'selected':''}>当前项目 · ${esc(p.name)}</option><option value="workspace" ${templateScope==='workspace'?'selected':''}>工作区默认</option></select></label>`;
  const assignments=Object.entries(purposes).map(([purpose,label])=>{
    const own=Object.hasOwn(owner.promptAssignments||{},purpose),selection=customTemplateSelection(purpose,p),record=records.find(x=>x.id===selection?.templateId);
    const inherited=!own&&templateScope==='project'?(purpose.startsWith('assets:')&&Object.hasOwn(owner.promptAssignments||{},'assets')?' · 跟随本项目资产提取':' · 跟随工作区'):'';
    return `<div class="custom-template-assignment"><div><strong>${esc(label)}</strong><small>${record?esc(record.name)+' · v'+selection.version:'使用内置模板'}${inherited}</small></div><div>${own&&templateScope==='project'?`<button class="text-button" data-action="custom-template-inherit" data-purpose="${esc(purpose)}">恢复继承</button>`:''}${selection!=='builtin'?`<button class="text-button" data-action="custom-template-builtin" data-purpose="${esc(purpose)}">使用内置</button>`:''}</div></div>`;
  }).join('');
  return `<div class="custom-template-library"><section class="panel"><div class="section-title"><h2>我的模板</h2><button class="button primary small" data-action="new-custom-template">${icon('plus',16)} 添加模板</button></div>${scope}<p class="hint">选择用途并保存正文。保存新版本不会自动启用；可试读已有结果，再启用或切回历史版本。</p><div class="custom-template-list">${records.map(record=>{
    const local=Object.hasOwn(owner.promptLibrary||{},record.id),selection=customTemplateSelection(record.purpose,p),enabled=selection?.templateId===record.id;
    const requested=templateVersionView.get(record.id),number=record.versions.some(v=>v.version===requested)?requested:enabled?selection.version:record.versions.length;
    const version=record.versions.find(v=>v.version===number);
    return `<article class="custom-template-card"><div><h3>${esc(record.name)}</h3><p class="hint">${esc(purposes[record.purpose])} · ${local?'当前范围':'来自工作区'}${enabled?' · 已启用 v'+selection.version:' · 未启用'}</p></div><label class="field"><span>查看版本</span><select data-custom-template-version="${esc(record.id)}" aria-label="${esc(record.name)}的版本">${record.versions.map(v=>`<option value="${v.version}" ${v.version===number?'selected':''}>v${v.version}${enabled&&v.version===selection.version?' · 使用中':''}</option>`).join('')}</select></label><details><summary>查看正文</summary><pre class="prompt-text">${esc(version.body)}</pre></details><div class="inline-actions"><button class="button primary small" data-action="enable-custom-template" data-id="${esc(record.id)}" data-version="${number}" ${enabled&&selection.version===number?'disabled':''}>${enabled&&selection.version===number?'此版本已启用':'启用此版本'}</button>${local?`<button class="button subtle small" data-action="edit-custom-template" data-id="${esc(record.id)}" data-version="${number}">编辑为新版本</button>`:''}<button class="text-button" data-action="read-custom-template" data-id="${esc(record.id)}">试读已有结果</button></div></article>`;
  }).join('')||'<div class="empty"><p>还没有自定义模板。添加后即可用于对应制作步骤。</p></div>'}</div></section><aside class="panel"><h2>各用途当前使用</h2><div class="custom-template-assignments">${assignments}</div><p class="hint">分类提取优先使用对应分类模板。整集提取使用“资产提取”模板。生成任务保留提交时的模板版本。</p></aside></div>`;
}
// Match the backend's project -> workspace -> shipped template precedence.
const hasTpl=(owner,index)=>!!owner&&Object.prototype.hasOwnProperty.call(owner,String(index));
let templateEditorOwner=null;
function templateEditorStorageKey(p){return 'longlong.template-editor.'+(typeof session!=='undefined'?session?.user?.id||'local':'local')+'.'+p.id;}
const internalTemplatePreset='qingyu-0.3.74';
function templatePresetId(p){
  const id=p?.promptPreset??state.promptPreset??templateMeta?.defaultPresetId??internalTemplatePreset;
  return id==='longlong'?internalTemplatePreset:id;
}
function templateBundle(p,scope=templateScope){
  const id=templatePresetId(scope==='project'?p:null);
  return templateMeta?.presets?.find(b=>b.id===id)||{id,name:'龙龙AI内部提示词',blocks:[]};
}
function templateKey(index,preset){return preset+':'+index;}
function effectiveTemplate(p,index,preset=templateBundle(p).id){
  const key=templateKey(index,preset),bundle=templateMeta?.presets?.find(b=>b.id===preset);
  if(hasTpl(p?.templates,key))return {text:p.templates[key],origin:'project'};
  if(hasTpl(state.templates,key))return {text:state.templates[key],origin:'workspace'};
  return {text:(bundle?.blocks||[])[index]??'',origin:'builtin'};
}
function templateView(p,index){
  const bundle=templateBundle(p),key=templateKey(index,bundle.id),effective=effectiveTemplate(p,index,bundle.id),local=templateScope==='project';
  const own=hasTpl(local?p?.templates:state.templates,key);
  const source=local?effective.origin:own?'workspace':'builtin';
  return {text:local?effective.text:own?state.templates[key]:bundle.blocks[index]??'',own,origin:source,effectiveOrigin:effective.origin,missing:source==='builtin'&&typeof bundle.blocks[index]!=='string'};
}
function templateChoice(p,operation){
  const b=templateBundle(p),local=templateScope==='project',owner=local?p:state,indexes=b.choices?.[operation]||[];
  const canonical=value=>operation==='assets'&&value===2&&indexes.includes(12)?12:value;
  const workspace=canonical(state.promptChoices?.[operation]),selected=canonical(owner.promptChoices?.[operation]);
  const fallback=local&&indexes.includes(workspace)?workspace:indexes[0];
  const own=indexes.includes(selected);
  return {index:own?selected:fallback,own,fallback,inheritedFrom:local&&indexes.includes(workspace)?'workspace':'builtin'};
}
function templateDisplayName(b,index){
  if(b.choices?.assets&&index===2)return '人物与造型提取';
  const short=['小说改编 · 完整版','H3 视频 · 完整版','人物提取','场景提取','道具提取','故事记忆','小说改编 · 简版','H3 视频 · 简版','人物站位与首帧','通用视频','声音提取'];
  return (b.id==='qingyu-0.3.74'?short[index]:b.modules?.[index]?.name)||b.modules?.[index]?.name||'模板 '+(index+1);
}
function templateGroups(b){
  if(b.groups)return b.groups;
  if(b.id==='qingyu-0.3.74')return [{name:'剧本与分镜',indexes:[0,6]},{name:'视频写词',indexes:[1,7,9]},{name:'资产提取',indexes:[2,3,4,10]},...(b.choices?.assets?[{name:'资产生图提示词',indexes:[11,12]}]:[]),{name:'站位与连续性',indexes:[8,5]}];
  return [{name:'创作规则',indexes:[0,1,2]},{name:'画面与审片',indexes:[3,4,5]}];
}
function templateResetLabel(p,index){
  return templateScope==='project'&&hasTpl(state.templates,templateKey(index,templateBundle(p).id))?'跟随工作区正文':'恢复内置正文';
}
// A disabled reset says why: there is nothing of this scope's own to undo.
function templateResetReason(p,index){
  return templateResetLabel(p,index)==='跟随工作区正文'?'本项目没有单独修改，已在使用工作区正文':'当前就是内置正文，没有可恢复的修改';
}
function templateEditorInfo(p,index){
  const v=templateView(p,index),local=templateScope==='project';
  const source={project:'当前项目自定义',workspace:'工作区自定义',builtin:'内置正文'};
  const different=!local&&templatePresetId(p)!==templatePresetId(null);
  const note=different?'当前项目选择了另一模板组，此处编辑工作区默认正文。':!local&&v.effectiveOrigin==='project'?'当前项目已自定义这份正文，不受此处修改影响。':local?'修改只保存到当前项目。':'修改影响使用此模板组、且未自定义这份正文的项目。';
  return `<span class="template-source">正文来源：${v.missing?'内置正文未读取':source[v.origin]}</span><span>${v.missing?'重新读取后即可编辑。':note}</span>`;
}
function renderTemplateUsage(p,index){
  const b=templateBundle(p),local=templateScope==='project';
  if(index===10)return '<div class="template-usage"><div><strong>声音提取</strong><small>识别声音归属与音色描述，不生成资产图片。</small></div></div>';
  if(b.choices?.assets&&[2,3,4].includes(index)){
    const choice=templateChoice(p,'assets');
    return `<div class="template-usage"><div><strong>资产提取规则</strong><small>识别资产、身份和属性；提取时附带的生图词另按资产生图模板编写。</small></div><button class="text-button" data-action="template" data-id="${choice.index}">查看生图模板</button></div>`;
  }
  const entry=Object.entries(b.choices||{}).find(([,indexes])=>indexes.includes(index));
  if(!entry)return '';
  const [operation]=entry,choice=templateChoice(p,operation),active=choice.index===index;
  const purpose=operation==='assets'?'资产生图写词与 AI 重写':operation==='novel'?'小说改编与拆镜':'H3 视频写词';
  const inherited=choice.inheritedFrom==='workspace'?'跟随工作区':'使用内置默认';
  const status=active?`${local?'此版本用于':'工作区默认用于'}${purpose} · ${choice.own?(local?'本项目指定':'工作区指定'):inherited}`:`${local?'':'工作区的'}${purpose}当前使用：${templateDisplayName(b,choice.index)}`;
  return `<div class="template-usage ${active?'is-used':''}"><div><strong>${esc(status)}</strong>${index===9?'<small>其他视频写词固定使用此模板。</small>':!active?'<small>当前仅查看此版本；使用后才会切换后续生成。</small>':''}</div><div class="template-usage-actions">${!active?`<button class="button primary small" data-action="use-template-version" data-operation="${operation}" data-id="${index}" ${templateView(p,index).missing?'disabled':''}>使用这个版本</button>`:!choice.own&&local?`<button class="text-button" data-action="use-template-version" data-operation="${operation}" data-id="${index}" title="本项目保持此版本，不跟随工作区的版本切换" ${templateView(p,index).missing?'disabled':''}>固定此版本</button>`:''}${choice.own?`<button class="text-button" data-action="inherit-template-version" data-operation="${operation}" title="${esc(inherited+'：'+templateDisplayName(b,choice.fallback))}">${local?'版本跟随工作区':'恢复默认版本'}</button>`:''}</div></div>`;
}
function renderTemplateEditor(p,index){
  const v=templateView(p,index),local=templateScope==='project',key=templateKey(index,templateBundle(p).id);
  return `<div class="template-editor-meta"><div id="template-editor-info" class="template-editor-info">${templateEditorInfo(p,index)}</div><div class="template-editor-toolbar"><label for="system-template-body">${local?'项目正文':'工作区默认正文'} <span>· 自动保存</span></label><div><button type="button" class="text-button" data-action="copy-template" data-id="${index}" ${v.missing?'disabled':''}>${icon('copy',14)} 复制正文</button><button type="button" class="text-button" data-action="reset-template" data-id="${key}" data-scope="${templateScope}" data-project="${esc(p.id)}" ${v.own?'':`disabled title="${templateResetReason(p,index)}"`}>${templateResetLabel(p,index)}</button></div></div></div><label class="field template-body"><textarea id="system-template-body" class="template-editor" data-template="${key}" data-template-scope="${templateScope}" data-template-project="${esc(p.id)}" rows="18" spellcheck="false" ${v.missing?'readonly':''}>${esc(v.text)}</textarea></label>`;
}
function syncTemplateEditor(){
  const p=project(),index=Number(templateEditorIndex||0),info=$('#template-editor-info');
  if(info)info.innerHTML=templateEditorInfo(p,index);
  const reset=$('[data-action="reset-template"]');if(reset){reset.disabled=!templateView(p,index).own;reset.textContent=templateResetLabel(p,index);if(reset.disabled)reset.title=templateResetReason(p,index);else reset.removeAttribute('title');}
}
function selectTemplatePreset(value){
  const owner=templateScope==='project'?project():state;
  if(value==='inherit'&&templateScope==='project')delete owner.promptPreset;
  else if(templateMeta?.presets?.some(b=>b.id===value))owner.promptPreset=value;
  else return;
  templateEditorIndex=templateChoice(project(),'novel').index??0;changed();render();$('[data-template-preset]')?.focus?.({preventScroll:true});
}
actions['use-template-version']=el=>selectTemplateChoice(el.dataset.operation,el.dataset.id);
actions['inherit-template-version']=el=>selectTemplateChoice(el.dataset.operation,'inherit');
document.addEventListener('change',e=>{
  if(e.target.name==='template-scope'){templateScope=e.target.value;templateEditorIndex=templateChoice(project(),'novel').index??0;render();$('[name="template-scope"]')?.focus?.({preventScroll:true});}
  if(e.target.matches('[data-template-preset]'))selectTemplatePreset(e.target.value);
  if(e.target.matches('[data-template-choice]'))selectTemplateChoice(e.target.dataset.templateChoice,e.target.value);
  if(e.target.matches('[data-template-browse]'))actions.template({dataset:{id:e.target.value}});
});
function renderBuiltinPromptPage(p){
  const storageKey=templateEditorStorageKey(p);
  if(templateEditorOwner!==storageKey){
    templateEditorOwner=storageKey;
    try{const saved=JSON.parse(sessionStorage.getItem(storageKey)||'null');if(saved&&['project','workspace'].includes(saved.scope)&&Number.isInteger(saved.index)){templateScope=saved.scope;templateEditorIndex=saved.index;}}catch{}
  }
  const b=templateBundle(p),local=templateScope==='project',owner=local?p:state;
  const groups=templateGroups(b),indexes=groups.flatMap(g=>g.indexes),requested=Number(templateEditorIndex??templateChoice(p,'novel').index??0),idx=indexes.includes(requested)?requested:indexes[0];
  templateEditorIndex=idx;
  try{sessionStorage.setItem(storageKey,JSON.stringify({scope:templateScope,index:idx}));}catch{}
  const presets=templateMeta?.presets||[{id:internalTemplatePreset,name:'龙龙AI内部提示词'}],selected=local&&!owner.promptPreset?'inherit':templatePresetId(local?p:null);
  const options=presets.map(item=>`<option value="${esc(item.id)}" ${selected===item.id?'selected':''}>${esc(item.name)}</option>`).join('');
  const navigation=groups.map(group=>`<div class="template-nav-group"><h3>${group.name}</h3>${group.indexes.map(i=>{
    const operation=Object.keys(b.choices||{}).find(op=>b.choices[op].includes(i)),used=operation&&templateChoice(p,operation).index===i;
    return `<button data-action="template" data-id="${i}" ${idx===i?'aria-current="true"':''}><span>${esc(templateDisplayName(b,i))}</span>${used?`<small>${local?'使用中':'默认'}</small>`:''}</button>`;
  }).join('')}</div>`).join('');
  const error=templateError?`<div class="template-load-error" role="alert">模板读取失败：${esc(templateError)} <button class="text-button" data-action="reload-templates">重新读取</button></div>`:'';
  const assetChoice=templateChoice(p,'assets');
  const assetVersionControl=b.choices?.assets?`<label class="field"><span>资产生图模板</span><select data-template-choice="assets" ${templateError?'disabled':''}>${local?`<option value="inherit" ${!assetChoice.own?'selected':''}>跟随工作区 · ${assetChoice.fallback===11?'白底设定图版':'原版'}</option>`:''}${b.choices.assets.map(i=>`<option value="${i}" ${assetChoice.own&&assetChoice.index===i||!local&&assetChoice.index===i?'selected':''}>${i===11?'白底设定图／无剧情角色场景版':'原版 · 单视图／空场景'}</option>`).join('')}</select><small>用于提取时附带的生图词及单资产 AI 写／重写。图片生成使用资产卡中保存的生图词。</small></label>`:'';
  const config=`<section class="template-config" aria-label="模板设置"><div class="template-config-fields"><label class="field"><span>编辑范围</span><select name="template-scope"><option value="project" ${local?'selected':''}>当前项目 · ${esc(p.name)}</option><option value="workspace" ${local?'':'selected'}>工作区默认</option></select></label><label class="field"><span>模板组</span><select data-template-preset ${templateError?'disabled':''}>${local?`<option value="inherit" ${selected==='inherit'?'selected':''}>跟随工作区 · ${esc(presets.find(x=>x.id===templatePresetId(null))?.name||'龙龙AI内部提示词')}</option>`:''}${options}</select></label>${assetVersionControl}</div></section>`;
  const about=`<details class="template-about"><summary>模板说明</summary><p>原始名称：${esc(b.modules?.[idx]?.name||templateDisplayName(b,idx))}</p>${b.id==='qingyu-0.3.74'?'<p>完整版保留轻语运行时长模板；简版对应原文中的“自定义”模板。人物、场景、道具提取使用对应原文；资产图片写词使用独立的资产生图模板；声音提取为龙龙AI补充模板，其他视频写词使用通用视频模板。</p>':''}</details>`;
  const projectOptions=local?`<details class="template-options"><summary>更多项目设置</summary><label class="field"><span>生成提示词长度上限 · 字符</span><input type="number" min="1" step="100" data-prompt-limit value="${Number(p.promptMaxLength)||7000}" aria-describedby="template-limit-note"></label><p id="template-limit-note">用于检查生成后采用的单段提示词，不限制上方系统模板的正文长度。</p></details>`:'';
  return `<div class="prompt-module-page">${error}<div class="template-layout">${config}<div class="template-main"><label class="field template-mobile-nav"><span>查看模板</span><select data-template-browse>${groups.map(g=>`<optgroup label="${g.name}">${g.indexes.map(i=>`<option value="${i}" ${idx===i?'selected':''}>${esc(templateDisplayName(b,i))}</option>`).join('')}</optgroup>`).join('')}</select></label><div class="template-workspace"><nav class="template-nav" data-view-scroll aria-label="提示词模板"><div class="template-nav-heading">按用途查看 <span>${indexes.length} 份模板</span></div>${navigation}</nav><section class="template-document" data-view-key="template:${templateScope}:${idx}" aria-labelledby="template-document-title"><header class="template-document-heading"><h2 id="template-document-title">${esc(templateDisplayName(b,idx))}</h2><span>${esc(b.version||'版本未读取')}</span></header>${renderTemplateUsage(p,idx)}${renderTemplateEditor(p,idx)}</section></div></div><aside class="template-reference" data-view-key="template-reference" aria-label="模板说明与项目设置">${about}${projectOptions}</aside></div></div>`;
}
let templatePageRequest=null;
function loadTemplatePage(){
  if(!templatePageRequest){
    templatePageRequest=loadTemplates().finally(()=>{
      templatePageRequest=null;
      if(state&&page==='prompts'&&promptLibraryMode==='builtin')render();
    });
  }
  return templatePageRequest;
}
actions['reload-templates']=loadTemplatePage;
function renderPrompts(p){
  const nav=`<div class="template-library-tabs" role="group" aria-label="模板来源"><button class="button ${promptLibraryMode==='builtin'?'primary':'subtle'} small" data-action="prompt-library-mode" data-mode="builtin">内置模板</button><button class="button ${promptLibraryMode==='custom'?'primary':'subtle'} small" data-action="prompt-library-mode" data-mode="custom">我的模板</button></div>`;
  if(promptLibraryMode==='builtin'&&!templateMeta&&!templateError){
    void loadTemplatePage();
    return nav+'<p role="status">正在读取内置模板…</p>';
  }
  const used=Object.entries(customPurposeNames).filter(([key])=>customTemplateSelection(key,p)!=='builtin').map(([,name])=>name);
  const notice=used.length?`<p class="hint">${used.map(esc).join('、')}正在使用自定义模板。<button class="text-button" data-action="prompt-library-mode" data-mode="custom">查看当前使用</button></p>`:'';
  return nav+(promptLibraryMode==='custom'?renderCustomTemplateLibrary(p):notice+renderBuiltinPromptPage(p));
}
function selectTemplateChoice(operation,value){
  const choices=templateBundle(project()).choices?.[operation];
  if(!choices||value!=='inherit'&&!choices.includes(Number(value)))return;
  const purposes=operation==='novel'?['novel','split']:operation==='assets'?['asset_prompt']:[operation];
  for(const purpose of purposes){
    if(value==='inherit')chooseCustomTemplate(customTemplateOwner(),purpose,'inherit');
    else if(customTemplateSelection(purpose)!=='builtin')chooseCustomTemplate(customTemplateOwner(),purpose,'builtin');
  }
  const owner=customTemplateOwner();
  if(value==='inherit'){
    if(owner.promptChoices)delete owner.promptChoices[operation];
  }else{
    (owner.promptChoices||={})[operation]=Number(value);
  }
  templateEditorIndex=templateChoice(project(),operation).index;
  changed();
  render();
}
actions['prompt-library-mode']=el=>{promptLibraryMode=el.dataset.mode==='custom'?'custom':'builtin';render();};
function openCustomTemplateEditor(identifier,version){
  const owner=customTemplateOwner(),record=owner.promptLibrary?.[identifier],body=record?.versions.find(v=>v.version===Number(version))?.body||record?.versions.at(-1)?.body||'';
  if(identifier&&!record)throw new Error('请在模板所属范围编辑。');
  const choices=Object.entries(templateMeta?.purposes||customPurposeNames).map(([key,label])=>`<option value="${key}" ${record?.purpose===key?'selected':''}>${esc(label)}</option>`).join('');
  openDialog(record?'另存模板新版本':'添加提示词模板',input('名称','name',record?.name||'')+`<label class="field"><span>用途</span><select name="purpose" ${record?'disabled':''}>${choices}</select>${record?`<input type="hidden" name="purpose" value="${record.purpose}">`:''}</label><label class="field"><span>提示词正文</span><textarea name="body" rows="14" spellcheck="false" required>${esc(body)}</textarea></label><p class="hint">按你的模板表达内容。资产结果支持JSON、分类列表和Markdown表格；不要求每个模板填写全部字段。保存后，在列表中启用需要的版本。</p>`,'保存版本',async d=>{
    const saved=saveCustomTemplateVersion(owner,Object.fromEntries(d),identifier);templateVersionView.set(saved.id,saved.versions.length);
    changed();await saveNow();render();toast('版本已保存；启用后用于后续生成。');
  });
}
actions['new-custom-template']=()=>openCustomTemplateEditor();
actions['edit-custom-template']=el=>openCustomTemplateEditor(el.dataset.id,el.dataset.version);
actions['enable-custom-template']=async el=>{
  const record=availableCustomTemplates()[el.dataset.id];
  chooseCustomTemplate(customTemplateOwner(),record.purpose,{templateId:record.id,version:Number(el.dataset.version)});
  changed();await saveNow();render();toast('后续任务使用所选版本；已有任务保留原版本。');
};
for(const [action,selection] of [['custom-template-inherit','inherit'],['custom-template-builtin','builtin']])actions[action]=async el=>{
  chooseCustomTemplate(customTemplateOwner(),el.dataset.purpose,selection);changed();await saveNow();render();
};
document.addEventListener('change',e=>{if(e.target.matches('[data-custom-template-version]')){templateVersionView.set(e.target.dataset.customTemplateVersion,Number(e.target.value));render();}});
function templateReadResultMarkup(report){
  if(report.parsing){
    const labels={recognized:'已识别',partial:'部分识别，仍有内容待核对',empty:'本次结果明确返回0项',unrecognized:'结果尚未识别'};
    const pending=[...(report.needsReview||[]),...(report.rejected||[])],missing=report.uncovered||[];
    return `<p><strong>${labels[report.parsing.status]}</strong></p><p>原文核对通过 ${report.assets.length} 项 · 待核对 ${pending.length} 项</p>${report.assets.map(a=>`<p>${esc(kindLabel[a.kind]||a.kind)} · ${esc(a.name)}${a.kind!=='voice'&&!a.imagePrompt?' · 生图词待补':''}</p>`).join('')}${pending.map(x=>`<p class="hint">${esc(x.name)}：${esc(x.reason)}</p>`).join('')}${missing.length?`<p class="hint">当前原文/镜头还有未覆盖项：${missing.map(x=>esc(x.name)).join('、')}</p>`:''}${report.parsing.warnings.map(x=>`<p class="hint">${esc(x)}</p>`).join('')}`;
  }
  if(report.parts)return `<p>识别到 ${report.parts.reduce((n,p)=>n+p.shots.length,0)} 个分镜。</p>`;
  return `<p>${esc(report.note||'正文已识别')}</p><pre class="prompt-text">${esc(report.text||'')}</pre>`;
}
actions['read-custom-template']=el=>{
  const record=availableCustomTemplates()[el.dataset.id],p=project();
  openDialog('试读已有结果',`<input type="hidden" name="purpose" value="${record.purpose}"><p class="hint">粘贴该模板已有的生成结果，结合当前集检查识别情况；不调用模型，也不写入资产。</p><label class="field"><span>已有结果</span><textarea name="sample" rows="12"></textarea></label><button type="button" class="button primary" data-action="preview-template-result" data-project="${esc(p.id)}" data-episode="${esc(p.activeEpisodeId||'')}">试读结果</button><div id="template-read-result" role="status"></div>`,null);
};
actions['preview-template-result']=async el=>{
  const form=el.closest('form'),d=new FormData(form),target=$('#template-read-result',form);
  el.disabled=true;target.textContent='正在识别…';
  try{
    const report=await api('/api/templates/read-result',jsonOptions({projectId:el.dataset.project,episodeId:el.dataset.episode,purpose:d.get('purpose'),text:d.get('sample')}));
    if(target.isConnected)target.innerHTML=templateReadResultMarkup(report);
  }catch(error){if(target.isConnected)target.textContent=error.message;}
  finally{if(el.isConnected)el.disabled=false;}
};
