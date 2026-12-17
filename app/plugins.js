'use strict';
/* User-facing capabilities share the existing connection / workflow / plugin records. */
let pluginFilter='all',pluginSearch='',pluginView='installed',pluginImportState=null;
const pluginChecks=new Map(),pluginBusy=new Set(),pluginConnectionChoices=new Map();
const pluginKindNames={text:'文字',image:'图片',video:'视频',audio:'配音'};
const voiceDesignTypes=['bailian-voice','minimax-voice'];
const voicePluginTypes=[...voiceDesignTypes,'doubao-tts'];
const pluginTypeNames={'dreamina-cli':'Dreamina CLI',openai:'自定义 API',runninghub:'RunningHub','bailian-voice':'百炼声音设计','doubao-tts':'豆包 TTS','minimax-voice':'MiniMax 音色设计',minimax:'文字 / MiniMax','compshare-h3':'优云智算 MiniMax-H3',grsai:'GrsAI',geeknow:'GeekNow',autodl:'AutoDL',comfyui:'ComfyUI',plugin:'导入插件'};
const pluginSections={connections:'服务接入',workflows:'工作流',plugins:'外部插件'};
const pluginUseNames={text:'选择文字任务',image:'生成图片',video:'生成视频',audio:'生成配音'};
const pluginPresets=[
 {id:'bailian-voice',type:'bailian-voice',name:'百炼声音设计',kind:'audio',icon:'review',description:'按人物描述生成专属音色和试听样本，保存到人物卡；支持一键补齐。',needs:'阿里云百炼北京地域 API Key',destination:'角色和场景 · 角色卡与仅声音角色'},
 {id:'doubao-tts',type:'doubao-tts',name:'豆包 TTS',kind:'audio',icon:'review',description:'选择豆包音色，将角色台词或旁白生成配音。无需上传声音样本。',needs:'火山引擎语音 API Key',destination:'分镜出片 · 本镜配音'},
 {id:'voice-design',type:'minimax-voice',name:'音色设计 · MiniMax',kind:'audio',icon:'review',description:'按声音描述生成角色音色与试听样本，无需先上传录音。',needs:'MiniMax 官方账号凭证',destination:'角色和场景 · 角色卡与仅声音角色'},
 {id:'text',type:'minimax',name:'文字模型接入',kind:'text',icon:'script',description:'改编剧本、提取人物与场景、生成分镜和镜头提示词。',needs:'兼容文字接口的服务地址、模型名称和账号凭证',destination:'剧本 · 分镜出片'},
 {id:'grsai',type:'grsai',name:'图片生成 · GrsAI',kind:'image',icon:'assets',description:'根据提示词和参考图片，生成资产图或镜头画面。',needs:'GrsAI 账号凭证，模型与地址已预填',destination:'角色和场景 · 分镜出片'},
 {id:'geeknow',type:'geeknow',name:'视频生成 · GeekNow',kind:'video',icon:'studio',description:'把镜头提示词和参考素材发送给所选视频模型。',needs:'GeekNow 账号凭证，模型与地址已预填',destination:'分镜出片'},
 {id:'autodl',type:'autodl',name:'视频工作流 · AutoDL',kind:'video',icon:'move',description:'接入云端工作流，预填 MiniMax H3 多图与音频视频路线。',needs:'AutoDL 账号凭证及可使用的工作流',destination:'分镜出片'},
 {id:'comfyui',type:'comfyui',name:'自定义生成 · ComfyUI',kind:'image',icon:'move',description:'连接运行中的 ComfyUI，导入自己的图片或视频工作流。',needs:'ComfyUI 服务地址和工作流 JSON 文件',destination:'导入工作流后，在分镜中使用'}
];
function pluginKinds(category,item){
 if(category==='plugins')return (Array.isArray(item.kinds)?item.kinds:[]).filter(k=>k!=='audio'&&Object.hasOwn(pluginKindNames,k));
 if(category==='workflows')return [item.kind||'video'].filter(k=>Object.hasOwn(pluginKindNames,k));
 if(item.type==='plugin')return pluginKinds('plugins',serviceConfig.plugins.find(p=>p.id===(item.pluginId||item.id))||{});
 if(item.type==='dreamina-cli')return ['video'];
 if(item.type==='openai')return ['text','image','video','audio'].filter(k=>item[k+'Model']);
 if(item.type==='minimax'){const configured=['text','image','video'].filter(k=>item[k+'Model']);return configured.length?configured:['text','image','video'];}
 return ({runninghub:['image','video'],'bailian-voice':['audio'],'doubao-tts':['audio'],'minimax-voice':['audio'],'compshare-h3':['video'],grsai:['image'],geeknow:['video'],autodl:['video','audio'],comfyui:['image','video']})[item.type]||[];
}
function pluginEntries(raw=false){
 const entries=Object.keys(pluginSections).flatMap(category=>(serviceConfig[category]||[]).map(item=>({category,item,kinds:pluginKinds(category,item)})));
 return raw?entries:entries.filter(({category,item})=>category!=='connections'||!(item.type==='plugin'&&serviceConfig.plugins.some(p=>p.id===(item.pluginId||item.id))||serviceConfig.workflows.some(w=>w.connectionId===item.id&&(item.type==='comfyui'||item.type==='autodl'&&w.workflowId===item.workflowId))));
}
function pluginMatches({category,item,kinds}){
 const c=pluginConnection({category,item});
 return (pluginFilter==='all'||pluginFilter===category||kinds.includes(pluginFilter))&&[item.name,item.description,item.version,item.type,item.textModel,item.imageModel,item.videoModel,item.audioModel,item.workflowId,c?.name,...pluginConnections({category,item}).map(c=>c.name),pluginSections[category],...kinds.map(k=>pluginKindNames[k])].join(' ').toLowerCase().includes(pluginSearch.trim().toLowerCase());
}
function pluginConnections(entry){return entry.category==='plugins'?serviceConfig.connections.filter(c=>c.type==='plugin'&&(c.pluginId||c.id)===entry.item.id):[];}
function pluginConnection(entry){
 if(entry.category==='connections')return entry.item;
 if(entry.category==='workflows')return serviceConfig.connections.find(c=>c.id===entry.item.connectionId);
 const matches=pluginConnections(entry);
 // An open dialog must retain its chosen account, even if that account is removed.
 if(entry.connectionId)return matches.find(c=>c.id===entry.connectionId);
 return matches.find(c=>c.id===pluginConnectionChoices.get(entry.item.id))||matches.find(c=>pluginState({category:'connections',item:c,kinds:pluginKinds('connections',c)}).ready)||matches.find(c=>!c.disabled)||matches[0];
}
function pluginCredentialReady(env){return !!env&&!!serviceConfig.credentialOptions?.find(c=>c.env===env)?.configured;}
function pluginState(entry){
 const p=entry.item,c=pluginConnection(entry);
 const state=(label,reason,ready=false)=>({label,reason,ready});
 if(p.disabled)return state('已停用','重新启用后可继续使用，已有任务保留。');
 if(!c)return state('待配置','请选择这项能力使用的服务连接。');
 if(c.disabled)return state('已停用','关联的服务连接已停用。');
 if(typeof builtinConnectionEnabled==='function'&&!entry.kinds.some(kind=>builtinConnectionEnabled(c,kind)))return state('已停用','关联的系统内置能力已停用。');
 if(c.type==='plugin'){
  const manifest=serviceConfig.plugins.find(x=>x.id===(c.pluginId||c.id));
  if(!manifest)return state('待配置','关联的插件不存在，请重新选择。');
  if(manifest.disabled)return state('已停用','关联插件已停用。');
  if(manifest.dependencies?.length)return state('待适配','尚需适配依赖：'+manifest.dependencies.join('、'));
  const missing=Object.entries(manifest.secretEnv||{}).filter(([,env])=>!pluginCredentialReady(env||c.keyEnv));
  if(missing.length)return state('待配置','请选择已就绪的账号凭证：'+missing.map(([key])=>key).join('、'));
 }else if(c.type==='dreamina-cli'){
  if(!serviceConfig.dreaminaAvailable)return state('CLI 不可用','请将运行龙龙AI的设备更新到包含 Dreamina CLI 的版本。');
  if(!c.dreaminaIdentity)return state('待授权','请授权 Dreamina 账号。');
 }else{
  if(!c.baseUrl)return state('待配置','请填写服务地址。');
  if((c.type==='comfyui'&&c.servers?.length?!c.servers.some(s=>!s.disabled&&s.keyConfigured!==false):c.keyEnv&&c.keyConfigured===false)||['runninghub','grsai','geeknow','autodl','compshare-h3',...voicePluginTypes].includes(c.type)&&!c.keyEnv)return state('待配置','账号凭证尚未就绪，请在配置中选择或补齐。');
  if(c.type==='comfyui'&&entry.category==='connections')return state('待配置','已添加服务，请再导入一个工作流。');
 }
 if(entry.category==='workflows'&&c.type!==(['autodl','runninghub'].includes(p.type)?p.type:'comfyui'))return state('待配置','工作流与服务类型不匹配，请重新选择连接。');
 if(!entry.kinds.length)return state('待配置','请选择这项能力的输出类型。');
 return state('可发起生成','配置已齐备，实际生成权限与额度以服务返回为准。',true);
}
function pluginAvailability(entry){return pluginState(entry).label;}
function pluginRecord(el){
 const category=el.dataset.category,id=el.dataset.id;
 if(!Object.hasOwn(pluginSections,category))throw new Error('配置类型不正确。');
 const item=serviceConfig[category].find(x=>x.id===id);if(!item)throw new Error('配置已变化，请刷新列表。');
 return {category,item,kinds:pluginKinds(category,item),connectionId:el.dataset.connection};
}
const pluginKey=entry=>entry.category+':'+entry.item.id;
const pluginAttributes=entry=>`data-category="${entry.category}" data-id="${esc(entry.item.id)}"${entry.category==='plugins'&&pluginConnection(entry)?` data-connection="${esc(pluginConnection(entry).id)}"`:''}`;
function pluginConnectionField(entry){
 const connections=pluginConnections(entry),selected=pluginConnection(entry);
 if(connections.length<2)return '';
 return `<label class="field plugin-connection-field"><span>使用连接</span><select aria-label="使用连接" data-plugin-connection data-category="plugins" data-id="${esc(entry.item.id)}">${connections.map(c=>`<option value="${esc(c.id)}" ${c.id===selected?.id?'selected':''}>${esc(c.name||'未命名连接')} · ${pluginState({category:'connections',item:c,kinds:entry.kinds}).label}</option>`).join('')}</select></label>`;
}
actions['plugin-select-connection']=el=>{
 const entry=pluginRecord(el);if(!pluginConnections(entry).some(c=>c.id===el.value))return;
 pluginConnectionChoices.set(entry.item.id,el.value);render();
 Array.from(document.querySelectorAll('[data-plugin-connection]')).find(field=>field.dataset.id===entry.item.id)?.focus();
};
document.addEventListener('change',e=>{if(e.target.matches('[data-plugin-connection]'))actions['plugin-select-connection'](e.target);});
function pluginDescription(entry){
 if(entry.item.description)return entry.item.description;
 const c=pluginConnection(entry);
 if(entry.category==='workflows')return '用这份工作流生成'+(entry.kinds.includes('image')?'镜头图片':'镜头视频')+'，输入会使用当前制作内容。';
 if(entry.category==='plugins')return '接入外部生成程序，生成结果直接保存到对应制作页面。';
 return pluginPresets.find(p=>p.type===c?.type)?.description||'接入模型，供制作页面使用。';
}
function previousPluginCheck(entry){
 const connection=pluginConnection(entry);
 const check=pluginChecks.get(pluginKey(entry));
 return check?.epoch===resourcePollSession && check.fingerprint===JSON.stringify([entry.item,connection])?check:null;
}
function pluginCheckHtml(check){
 if(!check)return '';
 return `<p class="plugin-check ${check.ok?'inline-ok':'inline-error'}" role="status">上次检测 ${esc(check.checkedAt)} · ${esc(check.message)}</p>`;
}
const pluginBusyKey=key=>JSON.stringify([resourcePollSession,key]);

function pluginCard(entry){
 const {category,item,kinds}=entry,key=pluginKey(entry),c=pluginConnection(entry),status=pluginState(entry);
 const visibleCheck=previousPluginCheck(entry),busy=pluginBusy.has(pluginBusyKey(key)),attrs=pluginAttributes(entry);
 return `<article class="plugin-card" data-view-key="plugin:${esc(key)}" data-plugin-key="${esc(key)}"><header><span class="plugin-card-icon">${icon(kinds[0]==='text'?'script':kinds[0]==='image'?'assets':'studio',20)}</span><div><span class="plugin-category">${esc(category==='connections'?pluginTypeNames[item.type]||'模型服务':pluginSections[category])}${item.version?' · v'+esc(item.version):''}</span><h2>${esc(item.name||'未命名能力')}</h2></div><span class="status ${status.ready?'good':'muted'}">${status.label}</span></header><p class="plugin-description">${esc(pluginDescription(entry))}</p><div class="plugin-capabilities">${kinds.map(k=>`<span>${pluginKindNames[k]}</span>`).join('')}</div>${pluginConnectionField(entry)}<p class="plugin-readiness ${status.ready?'hint':'plugin-attention'}">${esc(status.ready?'使用位置：'+(kinds.includes('text')?'剧本 / 分镜出片':'分镜出片 / 图片也可在角色和场景使用'):status.reason)}</p>${pluginCheckHtml(visibleCheck)}<footer><button class="button ${status.ready?'subtle':'primary'} small" data-action="plugin-configure" ${attrs}>${status.ready?'配置':status.label==='待配置'?'继续配置':'查看配置'}</button><button class="text-button plugin-more" data-action="plugin-details" ${attrs} aria-label="${esc(item.name)}的详情">详情</button></footer></article>`;
}
function renderPluginResults(){
 if(serviceConfig.builtinCapabilities)return renderCapabilityResults();
 const entries=pluginEntries(),filtered=entries.filter(pluginMatches);
 if(!entries.length)return '<div class="plugin-empty"><h2>接入第一项生成能力</h2><p>选择系统预设，或导入已有插件和工作流。配置一次，即可在制作页面使用。</p><button class="button primary" data-action="plugin-add">浏览可添加能力</button></div>';
 if(!filtered.length)return '<div class="plugin-empty"><h2>没有匹配的能力</h2><p>换一个名称或分类试试。</p><button class="text-button" data-action="plugin-filter" data-filter="all" data-reset-search="true">显示全部</button></div>';
 return `<div class="plugin-grid">${filtered.map(pluginCard).join('')}</div>`;
}
function pluginPresetConnection(preset){return serviceConfig.connections.find(c=>c.type===preset.type&&(preset.type!=='minimax'||pluginKinds('connections',c).includes('text')));}
function renderPluginDiscover(){
 return `<div class="plugin-import-banner"><span class="plugin-card-icon">${icon('upload',22)}</span><div><h2>已有插件或工作流？直接导入</h2><p>轻语 Python 插件 ZIP / RAR，或 ComfyUI 工作流 JSON。选择文件后自动识别。</p></div><button class="button primary" data-action="plugin-import">${icon('upload',15)} 导入文件</button></div><div class="plugin-section-heading"><div><h2>从系统预设开始</h2><p>预设提供接入方式和默认配置，使用时需要你自己的服务账号或运行环境。</p></div></div><div class="plugin-preset-grid">${pluginPresets.map(p=>{const existing=pluginPresetConnection(p);return `<article class="plugin-preset"><div class="plugin-preset-top"><span class="plugin-card-icon">${icon(p.icon,20)}</span><span class="plugin-kind-label">${existing?'已添加 · ':''}${p.id==='comfyui'?'图片 / 视频':pluginKindNames[p.kind]}</span></div><h3>${p.name}</h3><p class="plugin-description">${p.description}</p><dl><dt>需要准备</dt><dd>${p.needs}</dd><dt>在哪里用</dt><dd>${p.destination}</dd></dl><button class="button subtle full" data-action="plugin-preset" data-preset="${p.id}">${existing?'管理配置':'开始配置'} ${icon('arrow',13)}</button>${existing?`<button class="text-button plugin-preset-another" data-action="plugin-preset" data-preset="${p.id}" data-new="true">再添加一个连接</button>`:''}</article>`;}).join('')}</div><details class="plugin-advanced-entry"><summary>高级接入</summary><p class="hint">已有启动程序、自定义云端工作流或需要直接维护底层连接时使用。</p><div class="inline-actions"><button class="text-button" data-action="edit-plugin">注册本机程序</button><button class="text-button" data-action="edit-autodl-workflow">自定义 AutoDL 工作流</button><button class="text-button" data-action="edit-connection">自定义模型连接</button></div></details>`;
}
function renderPlugins(){
 if(serviceConfig.builtinCapabilities)return renderBuiltinCenter();
 const entries=pluginEntries(),ready=entries.filter(e=>pluginState(e).ready).length;
 return `<section class="plugin-center" aria-label="插件与生成能力"><div class="plugin-toolbar"><div class="plugin-view-tabs" aria-label="插件页面"><button data-action="plugin-view" data-view="installed" aria-pressed="${pluginView==='installed'}" class="${pluginView==='installed'?'active':''}">已添加 <span>${entries.length}</span></button><button data-action="plugin-view" data-view="discover" aria-pressed="${pluginView==='discover'}" class="${pluginView==='discover'?'active':''}">添加能力</button></div><div class="inline-actions"><button class="text-button" data-action="refresh-services">刷新</button>${pluginView==='installed'?'<button class="button subtle small" data-action="plugin-import">导入文件</button>':''}</div></div>${serviceError?`<p class="inline-error" role="alert">配置读取失败：${esc(serviceError)}。下方可能是上次读取的配置，请刷新后操作。</p>`:''}${pluginView==='discover'?renderPluginDiscover():`<div class="plugin-filterbar"><div class="plugin-filters" aria-label="能力分类">${[['all','全部'],['text','文字'],['image','图片'],['video','视频']].map(([id,label])=>`<button data-action="plugin-filter" data-filter="${id}" aria-pressed="${pluginFilter===id}" class="${pluginFilter===id?'active':''}">${label}</button>`).join('')}</div><input type="search" class="search-input" data-plugin-search aria-label="搜索能力或模型" placeholder="搜索能力或模型" value="${esc(pluginSearch)}"></div><p class="plugin-summary">${ready} 项配置齐备 · ${entries.length-ready} 项待配置、适配或已停用</p><div id="plugin-results">${renderPluginResults()}</div><button class="text-button plugin-manage" data-action="plugin-manage">管理底层连接与工作流</button>`}<p class="hint plugin-footnote">工作区共用 · 配置一次，在各项目中使用。生成进度与结果跟随制作页面；<button class="text-button" data-action="nav" data-page="tasks">全部执行记录</button>可追溯历史。</p></section>`;
}
actions['plugin-view']=el=>{pluginView=el.dataset.view==='discover'?'discover':'installed';render();};
actions['plugin-add']=()=>{pluginView='discover';navigate('plugins');};
actions['plugin-filter']=el=>{pluginFilter=el.dataset.filter;if(el.dataset.resetSearch)pluginSearch='';render();};
document.addEventListener('input',e=>{if(!e.target.matches('[data-plugin-search]'))return;pluginSearch=e.target.value;const box=$('#plugin-results');if(box)updateViewRegion(box,()=>{box.innerHTML=renderPluginResults();if(typeof lockAdminControls==='function')lockAdminControls();});});
actions['plugin-configure']=el=>{
 const e=pluginRecord(el),c=pluginConnection(e);
 if(e.category==='connections')return c.type==='plugin'?actions['edit-connection'](el):c.type==='comfyui'?openComfyConnection(c):openPluginConnection(c);
 if(e.item.type==='runninghub')return openRunningHubWorkflow(e.item);
 if(e.item.builtinId)return openBuiltinWorkflow(e.item.builtinId);
 if(e.category==='workflows'){if(e.item.type==='autodl')return actions['edit-workflow'](el);if(typeof openBuiltinWorkflow==='function')return openBuiltinWorkflow(e.item.id,true);pluginImportState={step:2,format:'workflow',preview:{name:e.item.name,graph:e.item.prompt,ui:false},draft:{...e.item},connectionId:e.item.connectionId,editing:true};return renderPluginImport();}
 return c?actions['edit-plugin'](el):actions['plugin-connect'](el);
};
actions['plugin-details']=el=>{
 const e=pluginRecord(el),c=pluginConnection(e),s=pluginState(e),attrs=pluginAttributes(e);
 openDialog(e.item.name||'能力详情',`<p class="plugin-description">${esc(pluginDescription(e))}</p><div class="plugin-status-box"><strong>${s.label}</strong><p>${esc(s.reason)}</p></div><dl class="plugin-detail-list"><dt>输出类型</dt><dd>${e.kinds.map(k=>pluginKindNames[k]).join(' / ')||'尚未声明'}</dd><dt>服务连接</dt><dd>${esc(c?.name||'尚未关联')}</dd>${e.item.version?`<dt>版本</dt><dd>${esc(e.item.version)}</dd>`:''}</dl><div class="inline-actions"><button type="button" class="button subtle" data-action="plugin-configure" ${attrs}>编辑配置</button>${c?`<button type="button" class="text-button" data-action="plugin-probe" ${attrs}>检测连接</button>`:`<button type="button" class="text-button" data-action="plugin-connect" ${attrs}>选择连接</button>`}<button type="button" class="text-button" data-action="plugin-toggle" ${attrs}>${e.item.disabled?'启用':'停用'}</button></div><div id="plugin-detail-check" role="status">${pluginCheckHtml(previousPluginCheck(e))}</div>${c&&e.category!=='connections'?`<details class="advanced"><summary>关联连接设置</summary><p class="hint">此处维护底层连接；已有生成任务仍保留原配置。</p><button type="button" class="text-button" data-action="edit-connection" data-id="${esc(c.id)}">编辑 ${esc(c.name)}</button>${c.disabled?`<button type="button" class="text-button" data-action="plugin-toggle" data-category="connections" data-id="${esc(c.id)}">启用关联连接</button>`:''}</details>`:''}`,null,()=>{});
};
actions['plugin-manage']=()=>{openDialog('底层连接与工作流',`<p class="hint">同一项能力可能关联多个配置。这里保留全部记录，供高级维护使用。</p>${pluginEntries(true).map(e=>`<div class="catalog-row"><div><strong>${esc(e.item.name)}</strong><small>${pluginSections[e.category]} · ${pluginAvailability(e)}</small></div><button type="button" class="text-button" data-action="${e.category==='connections'?'edit-connection':e.category==='workflows'?'edit-workflow':'edit-plugin'}" data-id="${esc(e.item.id)}">编辑</button><button type="button" class="text-button" data-action="plugin-details" ${pluginAttributes(e)}>详情</button></div>`).join('')||'<p class="hint">尚未添加配置。</p>'}`,null,()=>{});$('#dialog').classList.add('plugin-dialog');};
actions['plugin-toggle']=async el=>{
 const entry=pluginRecord(el),key=pluginKey(entry),busy=pluginBusyKey(key),epoch=resourcePollSession;
 if(pluginBusy.has(busy))return;pluginBusy.add(busy);
 try{
  await api('/api/'+entry.category,jsonOptions({setDisabled:entry.item.id,disabled:!entry.item.disabled}));
  if(epoch!==resourcePollSession)return;
  pluginChecks.delete(key);await loadServices();
  if(epoch!==resourcePollSession)return;
  $('#dialog').close();render();toast(entry.item.disabled?'已启用。':'已停用，已有任务保留原配置。');
 }finally{pluginBusy.delete(busy);}
};
actions['plugin-probe']=async el=>{
 const entry=pluginRecord(el),c=pluginConnection(entry),key=pluginKey(entry),busy=pluginBusyKey(key);if(!c||pluginBusy.has(busy))return;
 const fingerprint=JSON.stringify([entry.item,c]),box=$('#plugin-detail-check'),epoch=resourcePollSession;
 pluginBusy.add(busy);if(box)box.textContent='正在检测连接…';
 let result;
 try{result=connectionProbeResult(await api('/api/connections/test',jsonOptions({id:c.id})),c.type);}
 catch(e){result={ok:false,message:e.message};}
 finally{pluginBusy.delete(busy);}
 if(epoch!==resourcePollSession)return;
 const checkedAt=new Date().toLocaleString('zh-CN',{hour12:false});
 pluginChecks.set(key,{...result,fingerprint,epoch,checkedAt});
 if(box && box.isConnected!==false)box.innerHTML=pluginCheckHtml(pluginChecks.get(key));
 if(page==='plugins')render();
};
actions['plugin-connect']=el=>{const {item}=pluginRecord(el);return actions['edit-connection']({dataset:{pluginId:item.id}});};
actions['plugin-use']=el=>{
 const entry=pluginRecord(el);if(!pluginState(entry).ready)return toast('请先补齐这项能力的配置。');
 const kind=entry.kinds.length===1?entry.kinds[0]:el.dataset.kind;
 if(!kind)return openDialog('选择要做的事',`<div class="plugin-use-options">${entry.kinds.map(k=>`<button type="button" class="button subtle full" data-action="plugin-use" ${pluginAttributes(entry)} data-kind="${k}">${pluginUseNames[k]} ${icon('arrow',13)}</button>`).join('')}</div>`,null,()=>{});
 if(!entry.kinds.includes(kind))throw new Error('该能力不支持所选输出类型。');
 if(kind==='text')return openDialog('用文字模型做什么',`<p class="hint">将使用 ${esc(entry.item.name)}。生成结果会直接保存到对应位置。</p><div class="plugin-use-options">${[['novel','小说改编为剧本','处理当前分集的原文'],['assets','提取人物、场景与道具','整理当前剧本中的资产'],['split','剧本拆成分镜','按当前剧本生成镜头列表'],['prompt','写镜头提示词','为现有镜头准备视频提示词']].map(([op,title,desc])=>`<button type="button" class="plugin-choice" data-action="plugin-launch" ${pluginAttributes(entry)} data-kind="text" data-operation="${op}"><strong>${title}</strong><small>${desc}</small>${icon('arrow',14)}</button>`).join('')}</div>`,null,()=>{});
 return actions['plugin-launch']({dataset:{...el.dataset,kind}});
};
actions['plugin-launch']=el=>{
 const entry=pluginRecord(el);if(!pluginState(entry).ready)return toast('配置已变化，请先补齐配置。');
 const c=pluginConnection(entry),kind=el.dataset.kind,operation=el.dataset.operation||'generate';
 if(!entry.kinds.includes(kind))throw new Error('该能力不支持所选输出类型。');
 if((kind!=='text'||operation==='prompt')&&!currentShot())return openDialog('先准备一个镜头',`<p class="hint">${esc(entry.item.name)} 已配置。添加镜头及提示词后，即可在「分镜出片」里选择这项能力。</p><div class="inline-actions"><button type="button" class="button primary" data-action="new-shot">添加镜头</button><button type="button" class="text-button" data-action="nav" data-page="board">前往「分镜出片」</button></div>`,null,()=>{});
 // Enter the creation surface before opening its in-place controls.
 $('#dialog').close();navigate(kind==='text'&&operation!=='prompt'?'script':'board');
 openGeneration({current:kind!=='text'||operation==='prompt',providerId:c.id,workflowId:entry.category==='workflows'?entry.item.id:undefined,kind,operation});
};

// Primitive defaults get ordinary fields. Nested values remain editable without loss.
function pluginParamRow(index,key='',value=''){
  const type=typeof value==='number'?'number':typeof value==='boolean'?'boolean':'string';
  return `<div class="plugin-param-row"><input name="param-key-${index}" aria-label="参数名称 ${index+1}" placeholder="参数名称" value="${esc(key)}"><select name="param-type-${index}" aria-label="参数类型 ${index+1}">${[['string','文本'],['number','数字'],['boolean','是 / 否']].map(([k,n])=>`<option value="${k}" ${type===k?'selected':''}>${n}</option>`).join('')}</select><input name="param-value-${index}" aria-label="参数值 ${index+1}" placeholder="布尔值填 true 或 false" value="${esc(value)}"><label class="check-inline"><input type="checkbox" name="param-remove-${index}"> 移除</label></div>`;
}
function pluginParameters(d){
  let advanced;try{advanced=JSON.parse(String(d.get('parameters')||'').trim()||'{}');}catch{throw new Error('高级参数不是有效 JSON。');}
  if(!advanced||typeof advanced!=='object'||Array.isArray(advanced))throw new Error('高级参数需要 JSON 对象。');
  const values=new Map(Object.entries(advanced)),seen=new Set();
  for(let i=0;i<Number(d.get('param-count')||0);i++){
    if(d.get('param-remove-'+i))continue;
    const key=String(d.get('param-key-'+i)||'').trim(),raw=String(d.get('param-value-'+i)??''),type=d.get('param-type-'+i);
    if(!key){if(raw)throw new Error('请填写参数名称。');continue;}
    if(seen.has(key)||values.has(key))throw new Error('参数名称重复：'+key);seen.add(key);
    let value=raw;
    if(type==='number'){if(!raw.trim()||!Number.isFinite(Number(raw)))throw new Error(key+'需要有效数字。');value=Number(raw);}
    if(type==='boolean'){if(!['true','false'].includes(raw.trim()))throw new Error(key+'请填写 true 或 false。');value=raw.trim()==='true';}
    values.set(key,value);
  }
  return Object.fromEntries(values);
}
actions['plugin-param-add']=()=>{
  const count=$('#dialog [name=param-count]'),index=Number(count.value);
  $('#plugin-param-rows').insertAdjacentHTML('beforeend',pluginParamRow(index));count.value=index+1;
};
actions['edit-plugin']=el=>{
  const p=serviceConfig.plugins.find(p=>p.id===el?.dataset.id)||{id:uid(),name:'新的插件',command:[],parameters:{}};
  if(p.runtime)return editImportedPlugin(p);
  const entries=Object.entries(p.parameters||{}),simple=entries.filter(([,v])=>['string','number','boolean'].includes(typeof v)),nested=Object.fromEntries(entries.filter(([,v])=>!['string','number','boolean'].includes(typeof v)));
  openDialog('本机插件',input('插件名称','name',p.name)+optionalInput('版本（可选）','version',p.version)+optionalInput('用途说明（可选）','description',p.description)+`<fieldset class="plugin-kind-picker"><legend>输出能力（按插件实际支持勾选）</legend>${Object.entries(pluginKindNames).filter(([k])=>k!=='audio').map(([k,n])=>`<label class="check-inline"><input type="checkbox" name="kinds" value="${k}" ${p.kinds?.includes(k)?'checked':''}> ${n}</label>`).join('')}</fieldset><div class="section-title mini"><h3>默认参数</h3><button type="button" class="text-button" data-action="plugin-param-add">${icon('plus',14)} 添加参数</button></div><input type="hidden" name="param-count" value="${simple.length}"><div id="plugin-param-rows">${simple.map(([k,v],i)=>pluginParamRow(i,k,v)).join('')}</div><details class="advanced" ${p.command.length?'':'open'}><summary>运行配置与高级参数</summary><label class="field"><span>启动命令（JSON 数组，保留程序路径和每个参数）</span><textarea name="command" rows="3" required>${esc(JSON.stringify(p.command,null,2))}</textarea></label><label class="field"><span>高级参数（嵌套对象或数组）</span><textarea name="parameters" rows="4">${esc(JSON.stringify(nested,null,2))}</textarea></label><p class="hint">使用龙龙AI的本机 JSON 插件协议。保存配置不会运行程序。</p></details>`,'保存插件',async d=>{
    let command;try{command=JSON.parse(d.get('command'));}catch{throw new Error('启动命令不是有效 JSON 数组。');}
    if(!Array.isArray(command)||!command.length||command.some(x=>typeof x!=='string')||!command[0].trim())throw new Error('启动命令需要包含程序路径的字符串数组。');
    const parameters=pluginParameters(d),kinds=d.getAll('kinds').filter(k=>k!=='audio'&&Object.hasOwn(pluginKindNames,k));
    await api('/api/plugins',jsonOptions({...p,name:d.get('name'),version:d.get('version')||'',description:d.get('description')||'',kinds,command,parameters}));
    await loadServices();render();toast('插件配置已保存。');
  });
  $('#dialog').classList.add('wide-dialog');
};


const importedParamLabels={base_url:'服务地址',workflow_id:'工作流',resolution:'分辨率与画幅',duration:'时长（秒）',timeout:'总等待时间（秒）',poll_interval:'状态查询间隔（秒）',foreground_timeout:'前台等待时间（秒）',download_timeout:'下载等待时间（秒）',max_retries:'查询 / 下载重试次数',token_concurrency:'令牌并发数',body_template:'请求正文模板'};
function importedParamField(p,key,value,i){
  const label=importedParamLabels[key]||key,name='import-param-'+i,options=p.parameterOptions?.[key];
  let control;
  if(options?.length){
    const entries=options.some(o=>String(o.value)===String(value))?options:[{value,label:String(value)},...options];
    control=`<select name="${name}">${entries.map(o=>`<option value="${esc(o.value)}" ${String(o.value)===String(value)?'selected':''}>${esc(o.label)}</option>`).join('')}</select>`;
  }else if(typeof value==='boolean')control=`<select name="${name}"><option value="true" ${value?'selected':''}>是</option><option value="false" ${value?'':'selected'}>否</option></select>`;
  else if(typeof value==='object'||key==='body_template')control=`<textarea name="${name}" rows="3">${esc(typeof value==='object'?JSON.stringify(value,null,2):value)}</textarea>`;
  else control=`<input name="${name}" value="${esc(value)}" type="${typeof value==='number'?'number':'text'}" ${typeof value==='number'?'step="any"':''}>`;
  return `<label class="field"><span>${esc(label)}</span>${control}</label>`;
}

// Keep a multi-step flow in the same dialog, and ignore late responses after leaving it.
const serviceDialogParents=[];
let serviceDialogOpening=false,serviceDialogCloseBound=false;
function returnServiceDialog(){
 const parent=serviceDialogParents.pop();if(!parent)return false;
 if(parent.form.dataset.serviceAccountList){actions['service-connections']();if(serviceDialogParents.length)addServiceDialogReturn();return true;}
 const dialog=$('#dialog');dialog.replaceChildren(parent.form);dialog.className=parent.className;
 if(typeof builtinDialog!=='undefined')builtinDialog=parent.builtinContext;
 if(typeof comfyEditor!=='undefined')comfyEditor=parent.comfyContext;
 const connection=parent.form.querySelector('[name="connectionId"]');
 if(connection){
  const value=connection.value,ids=new Set(Array.from(connection.options).map(o=>o.value));
  const type=serviceConfig.connections.find(c=>ids.has(c.id))?.type||parent.connectionType;
  if(type){const options=serviceConfig.connections.filter(c=>c.type===type&&!c.aliasOf);connection.innerHTML='<option value="">尚未关联</option>'+optionList(options,value);connection.value=value;}
 }
 if(serviceDialogParents.length)addServiceDialogReturn();else delete parent.form.dataset.serviceChild;
 if(!dialog.open)dialog.showModal();
 parent.form.querySelector('input,select,textarea,button')?.focus?.({preventScroll:true});
 return true;
}
function addServiceDialogReturn(){
 const dialog=$('#dialog'),form=$('form',dialog);if(!form)return;
 form.dataset.serviceChild='true';
 if(form.querySelector('[data-service-return]'))return;
 const back=document.createElement('button');back.type='button';back.className='text-button';back.dataset.serviceReturn='true';back.textContent='← 返回上一级';
 back.addEventListener('click',()=>{if(form.dataset.submitting!=='true')returnServiceDialog();});
 form.querySelector('.dialog-actions')?.prepend(back);
}
async function openServiceChild(open){
 const dialog=$('#dialog'),form=$('form',dialog);
 if(serviceDialogOpening||!dialog.open||!form?.isConnected)return open();
 if(!serviceDialogCloseBound){
  serviceDialogCloseBound=true;
  dialog.addEventListener('close',()=>{
   if(dialog.open)return;
   const parent=serviceDialogParents.at(-1);
   if($('form',dialog)?.dataset.serviceChild&&parent?.page===page&&parent?.projectId===project()?.id)returnServiceDialog();
   else serviceDialogParents.length=0;
  });
 }
 const parent={form,className:dialog.className,page,projectId:project()?.id,connectionType:form.querySelector('#builtin-probe-result')?'comfyui':null,builtinContext:typeof builtinDialog!=='undefined'?builtinDialog:null,comfyContext:typeof comfyEditor!=='undefined'?comfyEditor:null};
 serviceDialogParents.push(parent);serviceDialogOpening=true;
 try{
  const result=await open();
  if(!serviceDialogParents.includes(parent))return result;
  if($('form',dialog)===form)serviceDialogParents.pop();else if(dialog.open)addServiceDialogReturn();
  return result;
 }catch(error){if(serviceDialogParents.at(-1)===parent)returnServiceDialog();throw error;}
 finally{serviceDialogOpening=false;}
}
function pluginFlowDialog(title,body,label,submit){
 openDialog(title,body,label,submit);
 const dialog=$('#dialog'),form=$('form',dialog);dialog.classList.add('plugin-dialog');
 form.onsubmit=async event=>{
  event.preventDefault();const error=$('.dialog-error',dialog),button=$('[type=submit]',form);
  error.hidden=true;form.dataset.submitting='true';if(button){button.disabled=true;button.dataset.label=button.textContent;button.textContent='处理中…';}
  const live=()=>dialog.open&&$('form',dialog)===form;
  try{const next=await submit(new FormData(form));if(live()&&typeof next==='function')next();}
  catch(e){if(live()){error.textContent=e.message;error.hidden=false;error.scrollIntoView({block:'nearest'});}}
  finally{delete form.dataset.submitting;if(button){button.disabled=false;button.textContent=button.dataset.label;}}
 };
 if(typeof lockAdminControls==='function')lockAdminControls();
}
function voicePluginCredentialFields(c){
 const ready=!!c.keyConfigured||pluginCredentialReady(c.keyEnv);
 return `<label class="field"><span>API Key</span><input type="password" name="apiKey" autocomplete="new-password" spellcheck="false" placeholder="${ready?'已配置；留空保留，填写可更换':'粘贴 API Key'}"></label><p class="hint">${ready?'已配置。':''}密钥只保存到运行工作台的本机，不会回显或包含在项目备份中。保存后即可使用，无需重启。</p><details class="advanced"><summary>使用已有主机凭证</summary>${pluginCredentialField('keyEnv',c.keyEnv||'','',c.type)}</details>`;
}
const bailianVoiceModels=['qwen-audio-3.0-tts-flash','qwen-audio-3.1-tts-flash','qwen-audio-3.1-tts-plus','qwen-audio-3.0-tts-plus','cosyvoice-v3.5-plus','cosyvoice-v3.5-flash','cosyvoice-v3-plus','cosyvoice-v3-flash'];
function bailianVoiceFields(c={}){
 return `<label class="field"><span>声音模型</span><select name="targetModel">${bailianVoiceModels.map(model=>`<option value="${model}" ${model===(c.targetModel||bailianVoiceModels[0])?'selected':''}>${model}</option>`).join('')}</select></label><p class="hint">使用阿里云百炼北京地域的 API Key。无需先填音色 ID，生成后会自动保存人物声音。服务地址可沿用默认值，也可填写业务空间专属域名。</p>`;
}
const doubaoVoices=[['zh_female_shuangkuaisisi_uranus_bigtts','爽快思思 2.0'],['zh_female_vv_uranus_bigtts','Vivi 2.0'],['zh_male_m191_uranus_bigtts','云舟 2.0']];
function doubaoVoiceFields(c={}){
 return `<div class="two-col"><label class="field"><span>豆包模型资源</span><select name="resourceId">${[['seed-tts-2.0','语音合成 2.0'],['seed-tts-1.0','语音合成 1.0'],['seed-tts-1.0-concurr','语音合成 1.0 并发版'],['seed-icl-2.0','已复刻音色 2.0'],['seed-icl-1.0','已复刻音色 1.0'],['seed-icl-1.0-concurr','已复刻音色 1.0 并发版']].map(([v,label])=>`<option value="${v}" ${v===(c.resourceId||'seed-tts-2.0')?'selected':''}>${label}</option>`).join('')}</select></label><label class="field"><span>音色 ID</span><input name="speaker" list="doubao-speakers" value="${esc(c.speaker||doubaoVoices[0][0])}" required><datalist id="doubao-speakers">${doubaoVoices.map(([id,label])=>`<option value="${id}">${label}</option>`).join('')}</datalist></label></div><p class="hint">可选常用音色，或粘贴火山引擎控制台已授权的音色 ID。音色版本需与模型资源对应；这里不创建或复刻音色。</p><div class="two-col"><label class="field"><span>语速（-50～100，0 为默认）</span><input name="speechRate" type="number" min="-50" max="100" step="1" value="${esc(c.speechRate??0)}"></label><label class="field"><span>音量（-50～100，0 为默认）</span><input name="loudness" type="number" min="-50" max="100" step="1" value="${esc(c.loudness??0)}"></label></div>`;
}
function readDoubaoVoiceFields(d){
 const speaker=String(d.get('speaker')||'').trim();if(!speaker)throw new Error('请选择或填写豆包音色 ID。');
 const result={resourceId:d.get('resourceId')||'seed-tts-2.0',speaker};
 for(const key of ['speechRate','loudness']){const v=Number(d.get(key)||0);if(!Number.isInteger(v)||v< -50||v>100)throw new Error('语速和音量需要 -50 到 100 的整数。');result[key]=v;}
 return result;
}
function pluginCredentialField(name,value='',fallback='',providerType=''){
 const options=(serviceConfig.credentialOptions||[]).filter(o=>o.env===value||(!providerType||o.providerType===providerType)&&o.configured),known=options.some(o=>o.env===value),selected=value&&!known?'custom':value;
 return `<label class="field"><span>${fallback?'账号凭证 · '+esc(fallback):'账号凭证'}</span><select name="${esc(name)}"><option value="">${fallback?'沿用关联连接的凭证 / 稍后配置':'暂不选择 / 服务无需凭证'}</option>${options.map(o=>`<option value="${esc(o.env)}" ${o.env===selected?'selected':''}>${esc(o.label)} · ${o.configured?'已就绪':'未就绪'}</option>`).join('')}<option value="custom" ${selected==='custom'?'selected':''}>使用其他主机凭证（高级）</option></select></label><details class="advanced" ${selected==='custom'?'open':''}><summary>新增凭证与高级设置</summary><p class="hint">新增密钥由运行龙龙AI的主机配置。已有密钥可直接从上方选择；这里仅填写环境变量名称，不填写密钥内容。</p>${optionalInput('环境变量名称（选择“其他主机凭证”时使用）',name+'-custom',selected==='custom'?value:'')}</details>`;
}
function pluginCredentialValue(d,name){
 const selected=String(d.get(name)||'');if(selected!=='custom')return selected;
 const env=String(d.get(name+'-custom')||'').trim();
 if(!/^[A-Za-z_][A-Za-z0-9_]*$/.test(env))throw new Error('请填写有效的凭证环境变量名称。');return env;
}
actions['plugin-preset']=el=>{
 const preset=pluginPresets.find(p=>p.id===el.dataset.preset);if(!preset)return;
 const existing=!el.dataset.new&&pluginPresetConnection(preset);if(existing)return openPluginConnection(existing,preset);
 const saved=serviceConfig.providerPresets?.find(p=>p.type===preset.type)||{};
 openPluginConnection({id:uid(),type:preset.type,name:preset.name,baseUrl:preset.type==='comfyui'?'http://127.0.0.1:8188':'',keyEnv:'',concurrency:1,...saved},preset);
};
function pluginModelFields(c){
 const defaults=c.type==='minimax'?{textModel:'MiniMax-M3',imageModel:'image-01',videoModel:'MiniMax-H3'}:serviceConfig.providerPresets?.find(p=>p.type===c.type)||{};
 const kinds=['minimax','openai','dreamina-cli'].includes(c.type)?pluginKinds('connections',c):c.type==='grsai'?['image']:c.type==='geeknow'||c.type==='compshare-h3'?['video']:[];
 return kinds.map(kind=>({kind,key:kind+'Model',value:(c.type==='minimax'?c[kind+'Model']||defaults[kind+'Model']:c[kind+'Model']??defaults[kind+'Model'])??''}));
}
function openPluginModel(c,kind){
 const field=pluginModelFields(c).find(f=>f.kind===kind);if(!field)return;
 openDialog('修改'+pluginKindNames[kind]+'模型',`<p class="hint">账号：${esc(c.name||c.id)}</p>`+input('模型名称','model',field.value).replace('<input ','<input autofocus ')+'<p class="hint">保存后用于这个账号的后续生成；单次任务指定的模型仍优先。</p>','保存',async d=>{
  const value=String(d.get('model')||'').trim();if(!value)throw new Error('请填写模型名称。');
  const current=serviceConfig.connections.find(x=>x.id===c.id);if(!current)throw new Error('这个账号已移除，请刷新配置。');
  // Legacy MiniMax accounts expose all three kinds until explicit models are saved.
  const defaults=current.type==='minimax'&&!['text','image','video'].some(k=>current[k+'Model'])?Object.fromEntries(pluginModelFields(current).map(f=>[f.key,f.value])):{};
  const saved=await api('/api/connections',jsonOptions({...current,...defaults,[field.key]:value}));
  Object.assign(current,saved);pluginChecks.delete('connections:'+c.id);await loadServices();render();toast('模型已保存。');
 });
}
actions['service-edit-model']=el=>{const c=serviceConfig.connections.find(c=>c.id===el.dataset.id);if(c)return c.type==='dreamina-cli'?openDreaminaAccount(c):openPluginModel(c,el.dataset.kind);};
function openPluginConnection(c,preset=pluginPresets.find(p=>p.type===c.type)){
 if(c.type==='dreamina-cli')return openDreaminaAccount(c);
 if(c.type==='openai')return openCustomApi(c);
 if(c.type==='runninghub')return openRunningHub(c);
 if(c.type==='comfyui'&&typeof openComfyConnection==='function')return openComfyConnection(c);
 const configuredKinds=['text','image','video'].filter(k=>c[k+'Model']);
 const legacyDefaults=c.type==='minimax'&&!configuredKinds.length&&serviceConfig.connections.some(x=>x.id===c.id)?{text:'MiniMax-M3',image:'image-01',video:'MiniMax-H3'}:null;
 const modelKinds=c.type==='minimax'?(configuredKinds.length?configuredKinds:Object.keys(legacyDefaults||{text:''})):c.type==='grsai'?['image']:c.type==='geeknow'||c.type==='compshare-h3'?['video']:[];
 const intro=preset?`<div class="plugin-config-intro"><strong>${esc(preset.name)}</strong><p>${esc(preset.description)}</p><small>使用位置：${esc(preset.destination)}</small></div>`:'';
 const voicePlugin=voicePluginTypes.includes(c.type);
 const directKey=voicePlugin||['minimax','compshare-h3','grsai','geeknow','autodl'].includes(c.type);
 const fields=input('显示名称','name',c.name)+input(c.type==='comfyui'?'ComfyUI 服务地址':'服务地址','baseUrl',c.baseUrl)+modelKinds.map(k=>input(pluginKindNames[k]+'模型名称',k+'Model',c[k+'Model']||legacyDefaults?.[k]||'')).join('')+(c.type==='autodl'?(c.builtinId==='builtin-xilin'?`<details class="advanced"><summary>默认工作流</summary><label class="field"><span>默认工作流</span><select name="workflowId">${serviceConfig.workflows.filter(w=>w.type==='autodl').map(w=>`<option value="${esc(w.workflowId)}" ${w.workflowId===c.workflowId?'selected':''}>${esc(w.name)}</option>`).join('')}</select></label></details>`:input('平台工作流 ID','workflowId',c.workflowId||'')):'')+(directKey?voicePluginCredentialFields(c):pluginCredentialField('keyEnv',c.keyEnv||'','',c.type))+(c.type==='doubao-tts'?doubaoVoiceFields(c):c.type==='bailian-voice'?bailianVoiceFields(c):'');
 const compshareFields=c.type==='compshare-h3'?`<label class="field"><span>默认原生分辨率</span><select name="resolution">${['480P','768P','1080P','2K','4K'].map(v=>`<option value="${v}" ${v===(c.resolution||'768P')?'selected':''}>${v}</option>`).join('')}</select></label><label class="field"><span>Context-IR（16–30 秒必须开启）</span><select name="useContextIr"><option value="true" ${c.useContextIr!==false?'selected':''}>开启</option><option value="false" ${c.useContextIr===false?'selected':''}>关闭</option></select></label><label class="field"><span>AIGC 水印</span><select name="aigcWatermark"><option value="false" ${c.aigcWatermark!==true?'selected':''}>关闭</option><option value="true" ${c.aigcWatermark===true?'selected':''}>开启</option></select></label>`:'';
 pluginFlowDialog('配置生成能力',intro+fields+`<details class="advanced"><summary>连接高级参数</summary>${optionalInput('并发任务数','concurrency',c.concurrency||1,'number')}${c.type==='geeknow'?optionalInput('请求适配器','adapter',c.adapter)+optionalInput('分辨率','resolution',c.resolution)+optionalInput('素材公网地址','assetBaseUrl',c.assetBaseUrl):''}${compshareFields}</details><p class="hint">保存只添加配置。${c.type==='comfyui'?'下一步导入工作流。':'之后可检测连接，再到制作页面生成。'}</p>`,'保存并继续',async d=>{
  const concurrency=Number(d.get('concurrency')||1);if(!Number.isInteger(concurrency)||concurrency<1||concurrency>64)throw new Error('并发任务数需要为 1 到 64 的整数。');
  const body={...c,name:String(d.get('name')||'').trim(),baseUrl:String(d.get('baseUrl')||'').trim(),keyEnv:pluginCredentialValue(d,'keyEnv'),concurrency};
  if(!body.name)throw new Error('请填写显示名称。');
  for(const k of modelKinds)body[k+'Model']=String(d.get(k+'Model')||'').trim();
  if(c.type==='autodl')body.workflowId=String(d.get('workflowId')||'').trim();
  if(c.type==='geeknow')for(const k of ['adapter','resolution','assetBaseUrl'])body[k]=String(d.get(k)||'').trim();
  if(c.type==='compshare-h3'){body.resolution=d.get('resolution')||'768P';body.useContextIr=d.get('useContextIr')!=='false';body.aigcWatermark=d.get('aigcWatermark')==='true';}
  if(directKey&&String(d.get('apiKey')||'').trim())body.apiKey=String(d.get('apiKey')).trim();
  if(c.type==='bailian-voice')body.targetModel=d.get('targetModel');
  if(c.type==='doubao-tts')Object.assign(body,readDoubaoVoiceFields(d));
  await api('/api/connections',jsonOptions(body));delete body.apiKey;await loadServices();render();
  return ()=>{if(!returnServiceDialog())showPluginDone({category:'connections',item:serviceConfig.connections.find(x=>x.id===c.id)||body,kinds:pluginKinds('connections',body)});};
 });
}
const customApiPaths={textPath:['文字接口','/v1/chat/completions'],imagePath:['文生图接口','/v1/images/generations'],imageEditPath:['参考图接口','/v1/images/edits'],videoPath:['视频接口','/v1/videos'],audioPath:['语音接口','/v1/audio/speech'],modelsPath:['模型列表','/v1/models']};
function openCustomApi(c={id:uid(),type:'openai',name:'自定义 API',baseUrl:'',concurrency:1}){
 const fields=input('显示名称','name',c.name)+input('API 地址（Base URL）','baseUrl',c.baseUrl).replace('name="baseUrl"','name="baseUrl" placeholder="https://api.example.com/v1"')+voicePluginCredentialFields(c)+`<p class="hint">填写要使用的模型名称，留空的类型不启用。按服务商提供的名称填写。</p><div class="two-col custom-api-models">${[['text','文字模型'],['image','图片模型'],['video','视频模型'],['audio','音频模型（语音合成）']].map(([kind,label])=>optionalInput(label,kind+'Model',c[kind+'Model']||'')).join('')}</div><details class="advanced"><summary>默认参数与接口兼容设置</summary><div class="two-col">${optionalInput('音色名称 / ID','audioVoice',c.audioVoice||'alloy')}${optionalInput('默认视频时长（秒）','videoSeconds',c.videoSeconds??8,'number')}${optionalInput('图片尺寸（宽x高，可留空）','imageSize',c.imageSize||'')}${optionalInput('视频尺寸（宽x高，可留空）','videoSize',c.videoSize||'')}</div><p class="hint">图片尺寸留空使用平台默认；视频尺寸留空按横竖屏选择 1280x720 或 720x1280。视频支持文字或一张参考图，音频用于台词配音。</p><div class="two-col"><label class="field"><span>文字长度参数</span><select name="textTokenField">${['max_completion_tokens','max_tokens'].map(v=>`<option value="${v}" ${v===(c.textTokenField||'max_completion_tokens')?'selected':''}>${v}</option>`).join('')}</select></label><label class="field"><span>文字返回方式</span><select name="textStream"><option value="true" ${c.textStream!==false?'selected':''}>流式输出</option><option value="false" ${c.textStream===false?'selected':''}>一次性返回</option></select></label></div><div class="two-col">${Object.entries(customApiPaths).map(([key,[label,path]])=>optionalInput(label+'路径',key,c[key]||path)).join('')}${optionalInput('请求超时（秒）','timeout',c.timeout||120,'number')}${optionalInput('并发任务数','concurrency',c.concurrency||1,'number')}</div><p class="hint">默认采用 OpenAI 兼容接口。视频查询与下载路径在视频接口后接任务编号及 /content；只需在服务商要求时修改。</p></details>`;
 const saved=serviceConfig.connections.find(x=>x.id===c.id);
 openDialog('自定义 API · OpenAI 兼容',fields+(saved?`<div class="inline-actions"><button type="button" class="text-button" data-action="plugin-probe" data-category="connections" data-id="${esc(c.id)}">检测已保存连接</button><span class="hint">只查询模型列表，修改后请先保存。</span></div><div id="plugin-detail-check" role="status">${pluginCheckHtml(previousPluginCheck({category:'connections',item:saved}))}</div>`:''),'保存配置',async d=>{
  const current=serviceConfig.connections.find(x=>x.id===c.id)||c;
  const body={...current,type:'openai',name:String(d.get('name')||'').trim(),baseUrl:String(d.get('baseUrl')||'').trim(),keyEnv:pluginCredentialValue(d,'keyEnv')};
  for(const key of ['textModel','imageModel','videoModel','audioModel','imageSize','videoSize','audioVoice',...Object.keys(customApiPaths)])body[key]=String(d.get(key)||'').trim();
  if(!body.name)throw new Error('请填写显示名称。');
  if(!['text','image','video','audio'].some(k=>body[k+'Model']))throw new Error('请至少填写一种模型。');
  body.textTokenField=d.get('textTokenField')||'max_completion_tokens';body.textStream=d.get('textStream')!=='false';
  for(const [key,fallback,max] of [['timeout',120,3600],['concurrency',1,64],['videoSeconds',8,120]]){const v=Number(d.get(key)||fallback);if(!Number.isInteger(v)||v<1||v>max)throw new Error(key==='concurrency'?'并发任务数需要为 1 到 64 的整数。':'请检查超时和视频时长。');body[key]=v;}
  if(!body.audioVoice)body.audioVoice='alloy';
  const secret=String(d.get('apiKey')||'').trim();if(secret)body.apiKey=secret;
  await api('/api/connections',jsonOptions(body));delete body.apiKey;
  pluginChecks.delete('connections:'+c.id);await loadServices();cloudServiceSite='custom';capabilityTab='cloud';pluginFilter='all';pluginSearch='';render();toast('自定义 API 已保存。');
 });
 $('#dialog').classList.add('plugin-dialog');
}
actions['custom-api-add']=()=>openCustomApi();
function showPluginDone(entry,message='配置已保存'){
 const s=pluginState(entry),attrs=pluginAttributes(entry),isComfy=entry.category==='connections'&&entry.item.type==='comfyui';
 pluginView='installed';pluginFilter='all';pluginSearch='';render();
 openDialog(message,`<div class="plugin-complete"><span class="plugin-complete-icon">${icon('check',25)}</span><h3>${esc(entry.item.name)}</h3><p>${s.label} · ${esc(s.reason)}</p></div><div class="plugin-use-options">${isComfy?`<button type="button" class="button primary full" data-action="plugin-import" data-connection="${esc(entry.item.id)}">下一步：导入工作流</button>`:s.ready?'':`<button type="button" class="button primary full" data-action="plugin-configure" ${attrs}>继续配置</button>`}<button type="button" class="button subtle full" data-action="plugin-finish">返回已添加能力</button></div><p class="hint">保存配置不会发起生成。视频请在「分镜出片」里选择模型和工作流，图片与文字请到对应制作页面使用。</p>`,null,()=>{});
 $('#dialog').classList.add('plugin-dialog');$('#dialog .dialog-actions [data-action=close-dialog]').textContent='关闭';
}
actions['plugin-finish']=()=>{$('#dialog').close();pluginView='installed';navigate('plugins');};
function importedPluginFields(p){
 const main=new Set(['base_url','workflow_id','resolution','duration']);
 const fields=Object.entries(p.parameters||{}).map(([k,v],i)=>({key:k,html:importedParamField(p,k,v,i)}));
 return input('显示名称','name',p.name)+fields.filter(f=>main.has(f.key)).map(f=>f.html).join('')+Object.entries(p.secretEnv||{}).map(([k,v])=>pluginCredentialField('plugin-secret-'+k,v,k)).join('')+`<details class="advanced"><summary>生成高级参数</summary>${fields.filter(f=>!main.has(f.key)).map(f=>f.html).join('')||'<p class="hint">此插件没有其他参数。</p>'}</details>`;
}
function readImportedPlugin(p,d){
 const parameters={};Object.entries(p.parameters||{}).forEach(([k,v],i)=>{
  const raw=d.get('import-param-'+i);
  if(typeof v==='number'){if(!String(raw??'').trim()||!Number.isFinite(Number(raw)))throw new Error((importedParamLabels[k]||k)+'需要有效数字。');parameters[k]=Number(raw);}
  else if(typeof v==='boolean')parameters[k]=raw==='true';
  else if(typeof v==='object'){try{parameters[k]=JSON.parse(raw);}catch{throw new Error(k+'需要有效 JSON。');}}
  else parameters[k]=String(raw??'');
 });
 const name=String(d.get('name')||'').trim();if(!name)throw new Error('请填写显示名称。');
 const secretEnv=Object.fromEntries(Object.keys(p.secretEnv||{}).map(k=>[k,pluginCredentialValue(d,'plugin-secret-'+k)]));
 return {...p,name,parameters,secretEnv};
}
function editImportedPlugin(p){
 pluginFlowDialog('配置外部插件',`<p class="hint">${esc(p.author||'外部插件')}${p.version?' · v'+esc(p.version):''}</p>`+importedPluginFields(p)+`<p class="hint">已有任务继续使用创建时的版本和参数。</p>`,'保存配置',async d=>{
  const body=readImportedPlugin(p,d);await api('/api/plugins',jsonOptions(body));await loadServices();render();
  return ()=>{if(!returnServiceDialog())showPluginDone({category:'plugins',item:serviceConfig.plugins.find(x=>x.id===p.id)||body,kinds:pluginKinds('plugins',body)});};
 });
}

// Unified import: file -> identification -> configuration -> completion.
actions['plugin-import']=el=>{
 pluginImportState={step:0,file:null,preview:null,format:null,connectionId:el?.dataset?.connection||'',draft:null,installed:null};renderPluginImport();
};
function pluginImportSteps(step){return `<ol class="plugin-steps" aria-label="导入进度">${['选择文件','识别内容','补齐配置','完成'].map((label,i)=>`<li class="${i===step?'active':i<step?'complete':''}" ${i===step?'aria-current="step"':''}><span>${i<step?'✓':i+1}</span>${label}</li>`).join('')}</ol>`;}
function workflowGraph(data){
 const graph=data?.prompt&&typeof data.prompt==='object'?data.prompt:data;
 if(!graph||typeof graph!=='object'||Array.isArray(graph))throw new Error('这个 JSON 不是 ComfyUI 工作流，请选择导出的工作流文件。');
 const ui=Array.isArray(graph.nodes);
 if(ui?!graph.nodes.length:!Object.keys(graph).length||!Object.values(graph).every(n=>n&&typeof n==='object'&&n.class_type&&n.inputs&&typeof n.inputs==='object'))throw new Error('未识别到 ComfyUI 节点。请导出 API 格式或编辑器格式的工作流 JSON。');
 return {graph,ui};
}
const pluginWorkflowJsonLimit=8*1024*1024; // Matches service/server.py MAX_JSON, including request metadata.
async function inspectPluginFile(file){
 if(!file?.size)throw new Error('请选择非空的插件包或工作流文件。');
 const prefix=await file.slice(0,512).text();
 if(/\.json$/i.test(file.name)||/^\s*[\[{]/.test(prefix)){
  if(file.size>pluginWorkflowJsonLimit)throw new Error('工作流 JSON 不能超过 8 MiB，请精简工作流后重新导出。');
  let data;try{data=JSON.parse(await file.text());}catch{throw new Error('JSON 文件无法解析，请检查是否完整导出。');}
  const {graph,ui}=workflowGraph(data);
  return {format:'workflow',preview:{name:file.name.replace(/\.json$/i,''),graph,ui,count:ui?graph.nodes.length:Object.keys(graph).length}};
 }
 if(file.size>32*1024*1024)throw new Error('插件包不能超过 32 MiB。');
 const preview=await api('/api/plugins/inspect',{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});return {format:'package',preview};
}
function workflowInputCandidates(graph,ui){
 if(ui)return [];
 return Object.entries(graph).flatMap(([id,n])=>Object.entries(n.inputs).filter(([,v])=>!Array.isArray(v)&&v!==null&&typeof v!=='object').map(([input,v])=>({nodeId:id,input,label:`${n._meta?.title||n.class_type} · ${input} (#${id})`,value:v})));
}
function workflowSourceOptions(selected){return [['','保留工作流原值'],['prompt','当前镜头提示词'],['negative_prompt','负向提示词'],['first_frame','首帧'],['last_frame','尾帧'],['image','参考图片'],['audio','参考音频'],['video','参考视频'],['duration','镜头时长'],['width','画面宽度'],['height','画面高度'],['seed','随机种子']].map(([v,n])=>`<option value="${v}" ${v===selected?'selected':''}>${n}</option>`).join('');}
function workflowConfigFields(w){
 const p=w.preview,d=w.draft||{},candidates=workflowInputCandidates(p.graph,p.ui),current=d.connectionId||w.connectionId,connections=serviceConfig.connections.filter(c=>c.type==='comfyui'&&(!c.disabled||c.id===current));
 return input('显示名称','name',d.name||p.name)+`<div class="two-col"><label class="field"><span>输出类型</span><select name="kind"><option value="image" ${d.kind==='image'?'selected':''}>图片</option><option value="video" ${d.kind==='video'?'selected':''}>视频</option></select></label><label class="field"><span>ComfyUI 服务</span><select name="connectionId" ${connections.length?'required':''}><option value="">选择已添加的服务</option>${optionList(connections,d.connectionId||w.connectionId)}</select></label></div>${!connections.length?'<p class="plugin-attention">还没有 ComfyUI 服务。在下方填写地址，可与工作流一起保存。</p>'+input('新服务名称','newConnectionName','ComfyUI')+input('ComfyUI 服务地址','newConnectionUrl','http://127.0.0.1:8188'):''}${p.ui?'<p class="hint">这是编辑器格式。保存时通过所选 ComfyUI 读取节点定义并转换；不会生成。需要自定义输入时，可先导出 API 格式获得可视化映射。</p>':`<div class="plugin-section-heading"><div><h3>制作内容如何传入工作流</h3><p>只映射需要随镜头变化的输入，其余保留原值。参考素材序号从 1 开始。</p></div></div><div class="plugin-mapping-list">${candidates.map((f,i)=>{const b=d.bindings?.find(b=>String(b.nodeId)===f.nodeId&&b.input===f.input);return `<div class="plugin-mapping-row"><label for="map-${i}">${esc(f.label)}<small>原值：${esc(String(f.value).slice(0,80))}</small></label><select id="map-${i}" name="map-source-${i}">${workflowSourceOptions(b?.source||'')}</select><input type="number" name="map-index-${i}" ${['image','audio','video','first_frame','last_frame'].includes(b?.source)?'':'disabled hidden'} aria-label="${esc(f.label)}参考素材序号" min="1" step="1" value="${(b?.index||0)+1}"></div>`;}).join('')}</div>`}<details class="advanced"><summary>原始 JSON 与高级输入映射</summary><label class="field"><span>工作流 JSON（只读）</span><textarea rows="5" readonly>${esc(JSON.stringify(p.graph,null,2))}</textarea></label>${p.ui?`<label class="field"><span>输入映射 JSON（可选）</span><textarea name="uiBindings" rows="3">${esc(d.uiBindings||'[]')}</textarea></label>`:'<p class="hint">需要修改节点结构时，请在 ComfyUI 中编辑后重新导出。</p>'}</details>`;
}
function readWorkflowDraft(w,d){
 const previous=w.draft||{},draft={...previous,id:previous.id||uid(),name:String(d.get('name')||'').trim(),kind:d.get('kind'),connectionId:String(d.get('connectionId')||''),prompt:w.preview.graph,bindings:[]};
 if(!draft.name)throw new Error('请填写显示名称。');
 draft.newConnectionUrl=String(d.get('newConnectionUrl')||'').trim();draft.newConnectionName=String(d.get('newConnectionName')||'').trim();
 if(w.preview.ui){draft.uiBindings=String(d.get('uiBindings')||'[]');try{draft.bindings=JSON.parse(draft.uiBindings);}catch{throw new Error('高级输入映射不是有效 JSON。');}if(!Array.isArray(draft.bindings))throw new Error('输入映射需要 JSON 数组。');}
 else workflowInputCandidates(w.preview.graph,false).forEach((f,i)=>{const source=d.get('map-source-'+i);if(!source)return;const binding={nodeId:f.nodeId,input:f.input,source};if(['image','audio','video','first_frame','last_frame'].includes(source)){const index=Number(d.get('map-index-'+i));if(!Number.isInteger(index)||index<1)throw new Error('参考素材序号需要为不小于 1 的整数。');binding.index=index-1;}draft.bindings.push(binding);});
 if(!w.preview.ui){const shown=new Set(workflowInputCandidates(w.preview.graph,false).map(f=>f.nodeId+'/'+f.input));(previous.bindings||[]).forEach(b=>{if(!shown.has(String(b.nodeId)+'/'+b.input))draft.bindings.push(b);});}
 return draft;
}
function renderPluginImport(){
 const w=pluginImportState;if(!w)return;const p=w.preview,steps=w.editing?'':pluginImportSteps(w.step),existing=w.format==='package'&&p?serviceConfig.plugins.find(x=>x.packageSha256===p.packageSha256):null;let body='',label='';
 if(w.step===0){label='识别文件';body=`<div class="plugin-file-zone"><span class="plugin-card-icon">${icon('upload',26)}</span><h3>${w.workflowOnly?'导入 ComfyUI 工作流测试':'选择插件包或工作流'}</h3><p>${w.workflowOnly?'选择博主分享的 ComfyUI JSON（最大 8 MiB），支持 API 格式和编辑器格式。':'支持轻语 Python 插件 ZIP / RAR（最大 32 MiB）和 ComfyUI JSON（最大 8 MiB）。'}</p><label class="field"><span>${w.file?'已选择：'+esc(w.file.name):'选择文件，也可将文件拖到这里'}</span><input type="file" name="package" accept="${w.workflowOnly?'.json':'.zip,.rar,.json'}"></label></div><p class="hint">先识别内容与兼容情况，确认后再添加。选择文件不会运行插件。</p>`;}
 if(w.step===1){label=existing?'查看已添加能力':'下一步：配置';body=(existing?`<div class="plugin-status-box"><strong>这个插件已添加</strong><p>${esc(existing.name)} · 将保留已有名称、参数和凭证，无需重复配置。</p></div>`:'')+`<div class="plugin-import-summary"><span class="plugin-kind-label">${w.format==='package'?'Python 生成插件':'ComfyUI 工作流'}</span><h3>${esc(p.name)}${p.version?' · v'+esc(p.version):''}</h3><p>${esc(p.description|| (w.format==='workflow'?`${p.count} 个节点 · ${p.ui?'编辑器':'API'}格式`:'外部生成插件'))}</p><small>${esc(w.file.name)}${p.author?' · 作者：'+esc(p.author):''}</small></div>${w.format==='package'?`<label class="field"><span>输出类型${existing?' · 使用已添加配置':p.kindDetected?' · 根据目录名称识别，可调整':' · 未明确声明，请按插件实际用途选择'}</span><select name="kind" ${existing?'disabled':''}>${!p.kindDetected&&!w.kind?'<option value="">请选择输出类型</option>':''}${Object.entries(pluginKindNames).filter(([k])=>k!=='audio').map(([k,n])=>`<option value="${k}" ${(existing?.kinds[0]||w.kind||p.kindDetected&&p.kinds[0])===k?'selected':''}>${n}</option>`).join('')}</select></label>${p.dependencies.length?`<div class="plugin-status-box"><strong>需要适配后才能生成</strong><p>额外依赖：${esc(p.dependencies.join('、'))}。可先添加并保存配置。</p></div>`:`<p class="inline-ok">${existing?'相同内容会复用已添加能力。':'包结构可读取，可继续配置。'}</p>`}<p class="hint">插件生成时以本机程序权限运行，请确认来源可信。插件自带网页不会执行。</p>`:'<p class="hint">下一步选择运行服务，并设置哪些输入使用当前镜头内容。</p>'}`;}
 if(w.step===2){label=w.editing||w.installed?'保存配置并完成':'添加并完成';body=w.format==='package'?importedPluginFields(w.draft||p):workflowConfigFields(w);}
 if(w.step===3){const entry=w.entry,s=pluginState(entry);body=`<div class="plugin-complete"><span class="plugin-complete-icon">${icon('check',26)}</span><h3>${w.alreadyInstalled?'已找到相同插件，原配置已保留':(w.editing?'已保存 ':'已添加 ')+esc(entry.item.name)}</h3><p>${s.label} · ${esc(s.reason)}</p></div><div class="plugin-use-options">${s.ready?'':`<button type="button" class="button primary full" data-action="plugin-configure" ${pluginAttributes(entry)}>继续配置</button>`}<button type="button" class="button subtle full" data-action="plugin-finish">返回已添加能力</button></div><p class="hint">配置已保存。视频请到分镜出片选择模型和工作流。</p>`;}
 pluginFlowDialog(w.editing?'配置工作流':w.workflowOnly?'导入 ComfyUI 工作流':'导入插件与工作流',steps+body+(w.step>0&&w.step<3&&!w.installed&&!w.editing?'<button type="button" class="text-button plugin-back" data-action="plugin-import-back">← 上一步</button>':''),label||null,async d=>{
  if(w.step===0){const chosen=d.get('package');if(chosen?.size)w.file=chosen;const result=await inspectPluginFile(w.file);return ()=>{Object.assign(w,result,{step:1,draft:null,kind:null,forms:{}});renderPluginImport();};}
  if(w.step===1){if(existing){const r=await api('/api/plugins/install',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Plugin-SHA256':p.sourceSha256,'X-Plugin-Kind':pluginKinds('plugins',existing)[0]||'video'},body:w.file});const item=r.plugin||existing;return ()=>{w.alreadyInstalled=true;w.installed=item;w.entry={category:'plugins',item,kinds:pluginKinds('plugins',item)};w.step=3;renderPluginImport();};}if(w.format==='package'){w.kind=d.get('kind');if(!Object.hasOwn(pluginKindNames,w.kind))throw new Error('请选择插件实际输出类型。');}return ()=>{w.step=2;renderPluginImport();};}
  if(w.step===2){
   if(w.format==='package'){
    w.draft=readImportedPlugin(w.draft||p,d);
    if(!w.installed){const r=await api('/api/plugins/install',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Plugin-SHA256':p.sourceSha256,'X-Plugin-Kind':w.kind},body:w.file});w.installed=r.plugin;w.alreadyInstalled=r.alreadyInstalled;}
    if(!w.alreadyInstalled)await api('/api/plugins',jsonOptions({...w.installed,name:w.draft.name,parameters:w.draft.parameters,secretEnv:w.draft.secretEnv}));
    await loadServices();const item=serviceConfig.plugins.find(x=>x.id===w.installed.id)||w.installed;w.entry={category:'plugins',item,kinds:pluginKinds('plugins',item)};
   }else{
    w.draft=readWorkflowDraft(w,d);const draft=w.draft;
    let connection;
    if(!draft.connectionId&&draft.newConnectionUrl){connection={id:w.newConnectionId||uid(),name:draft.newConnectionName||'ComfyUI',type:'comfyui',baseUrl:draft.newConnectionUrl,concurrency:1};w.newConnectionId=connection.id;draft.connectionId=connection.id;}
    if(!draft.connectionId)throw new Error('请选择或填写 ComfyUI 服务。');
    const {newConnectionUrl,newConnectionName,uiBindings,...body}=draft;
    const options=jsonOptions(connection?{connection,workflow:body}:body);
    if(new Blob([options.body]).size>pluginWorkflowJsonLimit)throw new Error('工作流与配置信息合计不能超过 8 MiB。请精简工作流后重新导入。');
    await api(connection?'/api/workflows/import':'/api/workflows',options);
    if(connection)w.connectionId=connection.id;
    await loadServices();const item=serviceConfig.workflows.find(x=>x.id===draft.id)||body;w.entry={category:'workflows',item,kinds:pluginKinds('workflows',item)};
   }
   pluginView='installed';pluginFilter='all';pluginSearch='';render();return ()=>{w.step=3;renderPluginImport();};
  }
 });
 const form=$('#dialog form');
 if(w.forms?.[w.step])for(const [name,value] of w.forms[w.step]){const field=Array.from(form.elements).find(e=>e.name===name);if(field)field.value=value;}
 for(const field of form.querySelectorAll('[name^="map-source-"]'))syncPluginMapping(field);
 if(w.step===2&&w.format==='workflow'&&!serviceConfig.connections.some(c=>c.type==='comfyui'&&!c.disabled)){const select=form.querySelector('[name=connectionId]');select.required=false;}
 if(w.step===0){const zone=$('#dialog .plugin-file-zone');zone.addEventListener('dragover',e=>{e.preventDefault();zone.classList.add('dragover');});zone.addEventListener('dragleave',()=>zone.classList.remove('dragover'));zone.addEventListener('drop',e=>{e.preventDefault();zone.classList.remove('dragover');const file=e.dataTransfer.files[0];if(file){w.file=file;renderPluginImport();}});}
 if(w.step===3)$('#dialog .dialog-actions [data-action=close-dialog]').textContent='关闭';
}
actions['plugin-import-back']=()=>{
 const w=pluginImportState;if(!w||w.installed)return;
 const d=new FormData($('#dialog form'));
 // Snapshot raw input as well as typed state: a validation error must not erase edits.
 w.forms=w.forms||{};w.forms[w.step]=Array.from(d.entries()).filter(([,v])=>typeof v==='string');
 if(w.step===1)w.kind=d.get('kind')||w.kind;
 if(w.step===2){try{w.draft=w.format==='package'?readImportedPlugin(w.draft||w.preview,d):readWorkflowDraft(w,d);}catch{/* Raw input is restored when returning. */}}
 w.step=Math.max(0,w.step-1);renderPluginImport();
};

function syncPluginMapping(field){const index=field.closest('.plugin-mapping-row')?.querySelector('input');if(index)index.hidden=index.disabled=!['image','audio','video','first_frame','last_frame'].includes(field.value);}
document.addEventListener('change',e=>{if(e.target.matches('[name^="map-source-"]'))syncPluginMapping(e.target);});

const dreaminaAccountRequest=(action, fields={})=>api('/api/dreamina/accounts',jsonOptions({action,...fields}));

function renderDreaminaAccounts(accounts){
 return `<div class="cloud-site-heading"><div><h1>Dreamina CLI</h1><p>授权账号后，生成使用所选账号的 Dreamina 点数。</p></div><button class="button primary" data-action="dreamina-add" ${serviceConfig.dreaminaAvailable?'':'disabled'}>添加账号</button></div>${!serviceConfig.dreaminaAvailable?'<p class="inline-error" role="alert">当前运行环境缺少 Dreamina CLI，请更新到包含 CLI 的龙龙AI版本。</p>':''}${accounts.length?`<div class="service-list">${accounts.map(b=>serviceRow(b)).join('')}</div>`:'<div class="service-empty"><p>授权一个 Dreamina 账号后，就能在分镜里选用。</p></div>'}`;
}

function openDreaminaAccount(connection={}){
 let id=connection.id,authorized=false,preparing=false,polling=false;
 let model=connection.videoModel||'seedance_pro_fast';
 const names=new Set(serviceConfig.connections.filter(c=>c.type==='dreamina-cli').map(c=>c.name));
 let number=1;
 while(names.has(`Dreamina 账号 ${number}`))number++;
 const name=connection.name||`Dreamina 账号 ${number}`;
 openDialog(id?'配置 Dreamina 账号':'添加 Dreamina 账号',
  (id?input('账号名称','name',name)+`<label class="field"><span>默认视频模型</span><select name="videoModel"><option value="${esc(model)}">${esc(model==='seedance_pro_fast'?'Seedance 1.0 Pro Fast':model)}</option></select></label>`:'')+
  '<p class="plugin-description">使用账号现有点数，视频模型在「分镜出片」里选择。</p>'+
  '<a class="button primary full" data-dreamina-auth target="_blank" rel="noopener noreferrer" aria-disabled="true" tabindex="-1">正在准备授权…</a>'+
  '<button type="button" class="button primary full" data-dreamina-retry hidden>重新获取授权入口</button>'+
  '<p class="hint" data-dreamina-status role="status">正在连接 Dreamina…</p>',
  '保存账号',async data=>{
   if(!authorized)throw new Error('请先完成 Dreamina 授权。');
   await dreaminaAccountRequest('save',{id,name:data.get('name')||name,videoModel:connection.id?data.get('videoModel'):model});
   if(state)await loadServices({required:true});
   cloudServiceSite='dreamina';
   if(state)render();
   toast('Dreamina 账号已保存。');
  },{readOnlyWhileSaving:true});
 const dialog=$('#dialog'),form=$('form',dialog),status=form.querySelector('[data-dreamina-status]');
 const link=form.querySelector('[data-dreamina-auth]'),retry=form.querySelector('[data-dreamina-retry]');
 const save=form.querySelector('[type="submit"]');
 const live=()=>dialog.open&&dialog.contains(form);
 save.hidden=true;
 const showAuthorized=result=>{
  authorized=true;
  const models=result.models||[];
  if(models.length&&!models.includes(model))model=models[0];
  if(connection.id&&models.length){
   const field=form.elements.videoModel,current=field.value;
   field.replaceChildren(...models.map(value=>new Option(result.modelLabels?.[value]||value,value,value===current,value===current)));
   if(!models.includes(current)){
    const placeholder=new Option('请选择视频模型','',true,true);
    placeholder.disabled=true;field.prepend(placeholder);field.required=true;
   }
  }
  link.hidden=true;retry.hidden=true;save.hidden=false;
  status.textContent=`${name} 已授权，点击「保存账号」即可使用。`;
 };
 const failed=message=>{
  link.hidden=true;retry.hidden=false;
  status.textContent=message;
 };
 const prepare=async()=>{
  if(preparing||!live())return;
  preparing=true;authorized=false;save.hidden=true;retry.hidden=true;link.hidden=false;
  link.removeAttribute('href');link.setAttribute('aria-disabled','true');link.tabIndex=-1;
  link.textContent='正在准备授权…';status.textContent='正在连接 Dreamina…';
  try{
   const login=await dreaminaAccountRequest('start',{id});
   if(!live())return;
   id=login.id;
   if(login.authorized){showAuthorized(login);return;}
   // Prepare the URL before the user's click so the native link opens directly,
   // including in embedded browsers that block popups after an async request.
   link.href=login.authorizationUrl;link.removeAttribute('aria-disabled');link.removeAttribute('tabindex');
   link.textContent='登录 Dreamina 并授权';
   status.textContent='点击按钮打开官方页面，授权后回到这里。';
  }catch(error){if(live())failed(error.message);}
  finally{preparing=false;}
 };
 const waitForAuthorization=async()=>{
  if(polling)return;
  polling=true;
  try{
   for(let attempt=0;attempt<60&&live();attempt++){
    const check=await dreaminaAccountRequest('wait',{id});
    if(!live())return;
    if(check.authorized){showAuthorized(check);return;}
    await new Promise(resolve=>setTimeout(resolve,1200));
   }
   if(live())failed('授权等待已结束，请重新获取入口。');
  }catch(error){if(live())failed(error.message);}
  finally{polling=false;}
 };
 link.addEventListener('click',event=>{
  if(!link.hasAttribute('href')){event.preventDefault();return;}
  link.textContent='重新打开授权页';
  status.textContent='请在官方页面完成授权，随后回到这里保存账号。';
  void waitForAuthorization();
 });
 retry.addEventListener('click',()=>void prepare());
 void prepare();
}
actions['dreamina-add']=()=>openDreaminaAccount();
