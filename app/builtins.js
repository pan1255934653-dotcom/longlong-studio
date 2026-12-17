'use strict';
/* System capabilities and custom imports share the existing task/configuration chain. */
let capabilityTab='cloud',builtinDialog=null,comfyEditor=null;
const mediaSlotNames={image:'参考图',audio:'参考音频',video:'参考视频',first_frame:'首帧',last_frame:'尾帧'};
const builtinCatalog=()=>serviceConfig.builtinCapabilities||[];
function builtinConnectionEnabled(c,kind){
 const blocked=k=>builtinCatalog().some(b=>b.disabled&&(b.connectionIds||[]).includes(c.id)&&(!b.kinds||b.kinds.includes(k)));
 return !c.disabled&&(kind?!blocked(kind):pluginKinds('connections',c).some(k=>!blocked(k)));
}
const builtinById=id=>builtinCatalog().find(b=>b.id===id);
function builtinAccounts(b){return serviceConfig.connections.filter(c=>!c.aliasOf&&(b.connectionIds||[]).includes(c.id));}
function builtinAccount(b){const cs=builtinAccounts(b);return cs.find(c=>c.id===(pluginConnectionChoices.get(b.id)||b.connectionId))||cs.find(c=>!c.disabled)||cs[0];}
function builtinEntry(b){
 if(b.category==='workflows'){const w=serviceConfig.workflows.find(w=>w.id===b.configuredId);return w?{category:'workflows',item:w,kinds:b.kinds}:null;}
 const c=builtinAccount(b);return c?{category:'connections',item:c,kinds:b.kinds}:null;
}
function builtinStatus(b){
 if(b.disabled||(b.group&&builtinById(b.group)?.disabled))return {label:'已停用',reason:'启用后可继续配置和使用。',ready:false};
 const e=builtinEntry(b);
 if(!e)return {label:'待配置',reason:b.type==='comfyui'?'连接 ComfyUI 服务后使用。':'选择已有账号，或添加服务连接。',ready:false};
 if(b.type==='comfyui'&&b.category==='plugins'){
  const c=e.item,ready=!c.disabled&&(c.servers?.length?c.servers.some(s=>!s.disabled&&s.keyConfigured!==false):c.keyConfigured!==false);
  return {label:c.disabled?'已停用':ready?'已配置服务':'待配置',reason:ready?'选择内置工作流或导入自己的 JSON，再检测所需节点与模型。':'请启用连接并补齐服务器凭证。',ready};
 }
 return pluginState(e);
}
function customCapabilities(){
 const covered=new Set(builtinCatalog().flatMap(b=>b.connectionIds||[]));
 return pluginEntries().filter(e=>!(e.category==='workflows'&&e.item.builtinId)&&!(e.category==='connections'&&covered.has(e.item.id)&&!(e.item.type==='minimax'&&e.kinds.some(k=>k!=='text')))).map(e=>e.category==='connections'&&covered.has(e.item.id)?{...e,kinds:e.kinds.filter(k=>k!=='text')}:e);
}
function capabilityMatches(name,kinds,extra=''){return (pluginFilter==='all'||kinds.includes(pluginFilter))&&[name,extra,...kinds.map(k=>pluginKindNames[k])].join(' ').toLowerCase().includes(pluginSearch.trim().toLowerCase());}
let workflowPopularity={counts:{},status:'unavailable',updatedAt:null},workflowPopularityRequest=null;
function servicePopularity(item){
 if(item.type!=='autodl'||!item.workflowId)return null;
 const count=workflowPopularity.counts?.[item.workflowId];
 return Number.isSafeInteger(count)&&count>=0?count:null;
}
function popularityNumber(n){return n>=10000?(n/10000).toFixed(1)+'万':n.toLocaleString('zh-CN');}
function popularityLabel(item){const n=servicePopularity(item);return n===null?'':`近7天 ${popularityNumber(n)}次`;}
function popularityTime(){const d=new Date(workflowPopularity.updatedAt);return workflowPopularity.updatedAt&&!Number.isNaN(d.getTime())?d.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'';}
function popularityTitle(item){const n=servicePopularity(item);return n===null?'暂无平台公开统计':`AutoDL 原路线近7天调用 ${n.toLocaleString('zh-CN')} 次；非使用人数或画质评分。更新于 ${popularityTime()}${workflowPopularity.status==='stale'?'（缓存，更新暂不可用）':''}`;}
function renderPopularity(item){const label=popularityLabel(item);return label?`<span class="service-popularity" title="${esc(popularityTitle(item))}">${customCloudVariant(item)?'原路线':'平台'}${esc(label)}${workflowPopularity.status==='stale'?' · 缓存':''}</span>`:'';}
function renderSelectedPopularity(item){return servicePopularity(item)===null?'':`<a class="service-popularity" href="https://autodl.art/large-model/comfyui" target="_blank" rel="noopener" title="${esc(popularityTitle(item))}">AutoDL 热度 · ${workflowPopularity.status==='stale'?'缓存于':'更新'} ${esc(popularityTime())}</a>`;}
function renderPopularityStatus(){return `<a href="https://autodl.art/large-model/comfyui" target="_blank" rel="noopener">AutoDL 近7天调用量</a><span>${workflowPopularity.updatedAt?(workflowPopularity.status==='stale'?'缓存于 ':'更新 ')+esc(popularityTime()):'暂未获取'} · 仅供选型参考</span><button class="text-button" data-action="refresh-popularity" ${workflowPopularityRequest?'disabled':''}>${workflowPopularityRequest?'更新中…':'刷新热度'}</button>`;}
function refreshPopularityViews(){
 const results=document.querySelector('#plugin-results');
 if(page==='plugins'&&results){if(results.contains(document.querySelector('.select-menu-open')))pageRenderPending=true;else updateViewRegion(results,()=>{results.innerHTML=renderCapabilityResults();});}
 document.querySelectorAll('[data-service-heat-status]').forEach(el=>{el.innerHTML=renderPopularityStatus();});
 const select=document.querySelector('[data-storyboard-route="choice"]');
 if(page==='board'&&select&&document.activeElement!==select)select.innerHTML=storyboardChoiceMarkup(storyboardSelection());
 const selected=document.querySelector('[data-storyboard-popularity]');if(page==='board'&&selected)selected.innerHTML=renderSelectedPopularity(storyboardSelection().w||{});
}
async function loadWorkflowPopularity(force=false){
 if(workflowPopularityRequest)return workflowPopularityRequest;
 workflowPopularityRequest=(async()=>{
  try{const result=await api('/api/workflow-popularity'+(force?'?refresh=1':''));workflowPopularity={...result,counts:result.counts||{}};}
  catch{workflowPopularity={...workflowPopularity,status:workflowPopularity.updatedAt?'stale':'unavailable'};}
  finally{workflowPopularityRequest=null;refreshPopularityViews();}
 })();
 return workflowPopularityRequest;
}
actions['refresh-popularity']=()=>{const pending=loadWorkflowPopularity(true);document.querySelectorAll('[data-service-heat-status]').forEach(el=>{el.innerHTML=renderPopularityStatus();});return pending;};
function servicePreferenceKey(){return 'longlong.service-favorites.'+(session?.user?.id||'local');}
function serviceFavorites(){try{const list=JSON.parse(localStorage.getItem(servicePreferenceKey())||'[]');return Array.isArray(list)?list:[];}catch{return [];}}
function customCloudVariant(item){return !item.builtinId&&['xilin-h3-v1','autodl-native-v1'].includes(item.adapter);}
function serviceKey(item){return customCloudVariant(item)?item.id:item.workflowId?'workflow:'+item.workflowId:item.builtinId||item.id;}
function serviceUsage(item){const key=serviceKey(item);return (typeof jobs==='undefined'?[]:jobs).filter(j=>serviceKey(j.request?.workflow||{})===key||j.providerId===item.id||item.connectionIds?.includes(j.providerId)).length;}
function serviceRank(item){return (serviceFavorites().includes(serviceKey(item))?100000:0)+serviceUsage(item);}
function serviceSort(items){return [...items].sort((a,b)=>serviceRank(b)-serviceRank(a)||(servicePopularity(b)??-1)-(servicePopularity(a)??-1));}
function serviceFavoriteButton(item){
 const key=serviceKey(item),active=serviceFavorites().includes(key),label=(active?'取消收藏':'收藏')+' '+item.name;
 return `<button class="service-favorite" data-action="service-favorite" data-id="${esc(key)}" aria-label="${esc(label)}" title="${esc(label)}" aria-pressed="${active}"><svg width="17" height="17" viewBox="0 0 24 24" fill="${active?'currentColor':'none'}" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="m12 3 2.8 5.7 6.3.9-4.5 4.4 1 6.2-5.6-3-5.6 3 1-6.2L2 9.6l6.3-.9Z"/></svg></button>`;
}
function serviceGroup(item){return item.type==='comfyui'||item.type==='plugin'||item.customEntry?.category==='plugins'||item.category==='workflows'&&!['autodl','runninghub'].includes(item.type)?'computer':'cloud';}
function capabilityItems(){
 const built=builtinCatalog().filter(b=>!b.hidden).map(b=>({...b,workflowId:serviceConfig.workflows.find(w=>w.id===b.configuredId)?.workflowId}));
 const known=new Set(built.map(b=>b.workflowId).filter(Boolean));
 const custom=customCapabilities().filter(e=>customCloudVariant(e.item)||!e.item.workflowId||!known.has(e.item.workflowId)).map(e=>({...e.item,category:e.category,kinds:e.kinds,customEntry:e}));
 return [...built,...custom];
}
let cloudServiceSite='runninghub';
const cloudSiteNames={runninghub:'RunningHub',autodl:'AutoDL',compshare:'优云智算',grsai:'GrsAI',geeknow:'GeekNow',minimax:'MiniMax',doubao:'火山引擎 · 豆包',bailian:'阿里云 · 百炼',dreamina:'Dreamina CLI',custom:'自定义 API',other:'其他服务'};
function serviceSite(item){
 const c=item.customEntry?pluginConnection(item.customEntry):serviceConfig.connections.find(c=>c.id===item.connectionId)||item;
 const type=item.type||c?.type;
 if(item.id==='builtin-text'||type==='grsai'||type==='minimax'&&/grsai/i.test(c?.baseUrl||''))return 'grsai';
 return ({'dreamina-cli':'dreamina',openai:'custom',runninghub:'runninghub',autodl:'autodl','compshare-h3':'compshare',geeknow:'geeknow',minimax:'minimax','minimax-voice':'minimax','doubao-tts':'doubao','bailian-voice':'bailian'})[type]||'other';
}
function cloudSites(){return Object.keys(cloudSiteNames).filter(site=>site==='custom'||site==='dreamina'||capabilityItems().some(b=>serviceGroup(b)==='cloud'&&serviceSite(b)===site));}
function activeCloudSite(){const sites=cloudSites();return sites.includes(cloudServiceSite)?cloudServiceSite:sites[0]||'runninghub';}
document.addEventListener('change',e=>{if(e.target.matches('[data-cloud-site]')){cloudServiceSite=e.target.value;pluginFilter='all';pluginSearch='';render();}});
const serviceOpenGroups=new Map();
const servicePurposes={
 image:['参考图生视频','用角色、场景图确定画面'],
 voice:['对白与音频参考','多图多音频、音频同步与对口型'],
 frames:['首尾帧过渡','控制镜头的开始和结束'],
 text:['文字生视频','直接用提示词生成画面'],
 motion:['动作与视频参考','动作迁移、白模视频与多参考'],
 audio:['声音插件与配音','设计角色音色，或将台词生成配音'],
 custom:['我的导入与副本','博主工作流、自定义参数和外部程序']
};
function serviceIsConnection(b){if(voicePluginTypes.includes(b.type))return false;return b.category!=='workflows'&&b.customEntry?.category!=='plugins';}
function serviceItemStatus(b){return b.customEntry?pluginState(b.customEntry):builtinStatus(b);}
function serviceWorkflow(b){return b.customEntry?.item||serviceConfig.workflows.find(w=>w.id===b.configuredId)||{};}
function servicePurpose(b){
 if(b.customEntry)return 'custom';
 const w=serviceWorkflow(b),inputs=w.contract?.inputs||{};
 if(b.kinds.includes('audio'))return 'audio';
 if(inputs.video||['builtin-h3-u17','builtin-h3-multiref'].includes(b.id))return 'motion';
 if(inputs.first_frame||inputs.last_frame)return 'frames';
 if(inputs.audio)return 'voice';
 if(w.contract&&!Object.keys(inputs).length)return 'text';
 return 'image';
}
function serviceConfigureAttrs(b){return b.customEntry?`data-action="plugin-configure" ${pluginAttributes(b.customEntry)}`:`data-action="builtin-configure" data-id="${esc(b.id)}"`;}
function serviceModels(b){
 if(b.category==='workflows'||b.customEntry&&b.customEntry.category!=='connections')return '';
 const c=b.customEntry?.item||builtinAccount(b);if(!c)return '';
 const fields=pluginModelFields(c).filter(f=>b.kinds.includes(f.kind));if(!fields.length)return '';
 return `<div class="service-models">${fields.map(f=>`<button type="button" class="service-model" data-action="service-edit-model" data-id="${esc(c.id)}" data-kind="${f.kind}" aria-label="修改${esc(b.name)}的${pluginKindNames[f.kind]}模型：${esc(f.value||'未设置')}" title="${esc(c.name||c.id)} · 点击修改"><span>${pluginKindNames[f.kind]}模型</span><strong>${esc(f.value||'未设置')}</strong>${icon('edit',12)}</button>`).join('')}${!b.customEntry&&builtinAccounts(b).length>1?`<small class="service-model-account">账号：${esc(c.name||c.id)}</small>`:''}</div>`;
}
function serviceSelectedRoute(kind,p=project()){
 if(kind==='video')return storyboardSelection(p);
 return typeof workbenchGenerationDefaults==='function'?workbenchGenerationDefaults(p,{kind}):{providerId:''};
}
function serviceSelectionControls(b){
 const c=b.customEntry?.item;if(!['openai','dreamina-cli'].includes(c?.type)||b.customEntry.category!=='connections')return '';
 return `<div class="service-selections" aria-label="${esc(c.name)}的项目选用状态">${pluginKinds('connections',c).map(kind=>{
  const route=serviceSelectedRoute(kind),selected=route.providerId===c.id,status=pluginState({category:'connections',item:c,kinds:[kind]}),ready=status.ready&&!serviceError&&!route.error;
  const label=selected?(ready?'已选用':'已选用 · 待配置'):'未选用';
  return `<div class="service-selection ${selected&&ready?'selected':''}"><span>${pluginKindNames[kind]} · ${label}</span>${!selected?`<button type="button" class="text-button" data-action="service-select-api" data-id="${esc(c.id)}" data-kind="${kind}" ${!status.ready||serviceError?'disabled':''} aria-label="选用${esc(c.name)}用于${pluginKindNames[kind]}" title="${esc(status.ready?'设为本项目的默认'+pluginKindNames[kind]+'接口':status.reason)}">选用</button>`:''}</div>`;
 }).join('')}</div>`;
}
actions['service-select-api']=el=>{
 const {id,kind}=el.dataset,c=serviceConfig.connections.find(c=>c.id===id);
 if(!['openai','dreamina-cli'].includes(c?.type)||!pluginKinds('connections',c).includes(kind))return toast('该模型已移除，请刷新配置。');
 const status=pluginState({category:'connections',item:c,kinds:[kind]});if(serviceError||!status.ready)return toast(serviceError||status.reason);
 try{
  if(kind==='video')setStoryboardRoute('providerId',c.id,true);
  else {saveWorkbenchGeneration(project(),kind,{providerId:c.id});render();}
  toast(`已选用 ${c.name} 用于本项目${pluginKindNames[kind]}，下次生成时使用。`);
 }catch{toast('选择未保存，请允许浏览器存储后重试。');}
};
function serviceSelectionSummary(){
 return `<div class="service-current"><strong>本项目当前选用</strong><div>${['text','image','video','audio'].map(kind=>{
  const route=serviceSelectedRoute(kind),c=serviceConfig.connections.find(c=>c.id===route.providerId);
  const ready=c&&!serviceError&&!route.error&&!route.chooseConnection&&pluginState({category:'connections',item:c,kinds:[kind]}).ready;
  return `<span>${pluginKindNames[kind]}：<b>${esc(c?.name||'尚未选择')}${c&&!ready?'（待配置）':''}</b></span>`;
 }).join('')}</div><p>选择保存在当前浏览器，按项目生效。仅保存 API 配置不会切换已有选择；生成时仍可更换。</p></div>`;
}
function serviceRow(b,shortcut=false){
 const status=serviceItemStatus(b),connection=serviceIsConnection(b),configure=serviceConfigureAttrs(b);
 const use=connection||!status.ready?configure:b.customEntry?`data-action="plugin-use" ${pluginAttributes(b.customEntry)}`:`data-action="service-use" data-id="${esc(b.id)}"`;
 const label=connection?'配置':!status.ready?'去配置':serviceGroup(b)==='computer'?'测试生成':voiceDesignTypes.includes(b.type)?'生成音色':b.kinds.includes('audio')?'生成配音':'使用';
 const description=b.description||(b.customEntry?pluginDescription(b.customEntry):'');
 return `<article data-view-key="service:${shortcut?'shortcut':'catalog'}:${esc(b.id)}" class="service-row ${shortcut?'service-shortcut':''}" ${b.customEntry?`data-plugin-key="${esc(pluginKey(b.customEntry))}"`:`data-builtin="${esc(b.id)}"`}>${serviceFavoriteButton(b)}<div class="service-row-copy"><h3>${esc(b.name)}</h3>${serviceModels(b)}<p>${esc(description)}</p>${serviceSelectionControls(b)}</div>${renderPopularity(b)}${!status.ready?`<span class="service-row-state" title="${esc(status.reason)}">${esc(status.label)}</span>`:''}<div class="service-row-actions">${!connection&&status.ready?`<button class="text-button" ${configure} aria-label="${esc(b.name)}参数与详情">参数</button>`:''}<button class="button ${shortcut&&status.ready&&!connection?'primary':'subtle'} small" ${use}>${label}</button></div></article>`;
}
function serviceConnections(tab){return capabilityItems().filter(b=>serviceGroup(b)===tab&&(tab!=='cloud'||serviceSite(b)===activeCloudSite())&&(serviceIsConnection(b)||voicePluginTypes.includes(b.type)));}
function renderServiceConnections(tab){
 return serviceConnections(tab).map(b=>{
  const status=serviceItemStatus(b),accounts=b.customEntry?[b.customEntry.item]:builtinAccounts(b);
  return `<section data-builtin="${esc(b.id)}"><h3>${esc(b.name)}</h3>${accounts.map(c=>`<div class="catalog-row"><div><strong>${esc(c.name)}</strong><small>${c.disabled?'已停用':c.keyConfigured===false?'待配置凭证':'已保存连接'}</small></div><button type="button" class="text-button" data-action="builtin-edit-account" data-id="${esc(c.id)}">编辑</button><button type="button" class="text-button" data-action="plugin-toggle" data-category="connections" data-id="${esc(c.id)}">${c.disabled?'启用':'停用'}</button></div>`).join('')||`<p class="hint">${esc(status.reason)}</p>`}${!b.customEntry?`<div class="inline-actions"><button type="button" class="button subtle small" data-action="builtin-new-account" data-id="${esc(b.id)}">${icon('plus',14)} 添加${b.type==='comfyui'?'服务器连接':'账号'}</button><button type="button" class="text-button" ${serviceConfigureAttrs(b)}>默认账号与启用设置</button></div>`:''}</section>`;
 }).join('')||'<p class="hint">尚未添加连接。</p>';
}
function renderCapabilityResults(){
 const tab=capabilityTab==='workflows'?'computer':capabilityTab==='plugins'?'cloud':capabilityTab;
 const all=capabilityItems().filter(b=>serviceGroup(b)===tab&&(tab!=='cloud'||serviceSite(b)===activeCloudSite())&&!serviceIsConnection(b)&&capabilityMatches(b.name,b.kinds,(b.description||'')+' '+(b.workflowId||'')+' '+(b.origin||'')+' '+servicePurposes[servicePurpose(b)].join(' ')));
 if(!all.length)return '<div class="service-empty"><p>没有匹配的工作流，换个名称或分类试试。</p></div>';
 const favorites=all.filter(b=>serviceFavorites().includes(serviceKey(b))),common=serviceSort(all.filter(b=>!favorites.includes(b)&&serviceUsage(b)>0)).slice(0,4);
 const shortcuts=[...favorites,...common],filtered=!!pluginSearch.trim()||pluginFilter!=='all';
 const quick=!filtered?`<section class="service-quick"><div class="service-section-title"><h2>收藏与常用</h2>${shortcuts.length?'<span>收藏优先 · 常用按本地任务次数</span>':''}</div>${shortcuts.length?`<div class="service-list service-quick-list">${shortcuts.map(b=>serviceRow(b,true)).join('')}</div>`:'<p class="service-empty-note">收藏顺手的工作流，下次从这里开始。</p>'}</section>`:'';
 const groups=Object.entries(servicePurposes).map(([id,[name,description]])=>({id,name,description:id==='motion'?(tab==='cloud'?'人物图与动作参考视频':'白模视频、动作与多参考'):description,items:all.filter(b=>servicePurpose(b)===id)})).filter(g=>g.items.length);
 const custom=all.filter(b=>b.customEntry).length,count=filtered?all.length+' 个':[all.length-custom?`${all.length-custom} 条内置`:'',custom?`${custom} 条自定义`:''].filter(Boolean).join(' · ');
 return quick+`<section class="service-library"><div class="service-section-title"><h2>${filtered?'筛选结果':'全部工作流'}</h2><span>${count}</span></div>${groups.map((g,i)=>{
  const key=tab+':'+g.id,open=filtered||(serviceOpenGroups.has(key)?serviceOpenGroups.get(key):!shortcuts.length&&i===0);
  return `<details class="service-purpose" data-service-group="${key}" ${open?'open':''}><summary><span class="service-purpose-title">${g.name}<small>${g.items.length}</small></span><span class="service-purpose-description">${g.description}</span>${icon('arrow',14)}</summary><div class="service-list">${serviceSort(g.items).map(b=>serviceRow(b)).join('')}</div></details>`;
 }).join('')}</section>`;
}
function renderBuiltinCenter(){
 if(capabilityTab==='computer'||capabilityTab==='workflows')return renderComputerCenter();
 const site=activeCloudSite(),accounts=serviceConnections('cloud'),items=capabilityItems().filter(b=>serviceGroup(b)==='cloud'&&serviceSite(b)===site),workflows=items.filter(b=>!serviceIsConnection(b));
 const modelAccounts=accounts.filter(b=>['minimax','grsai','geeknow','openai'].includes(b.type));
 const kinds=new Set(workflows.flatMap(b=>b.kinds)),rh=site==='runninghub';
 const header=`<div class="service-toolbar"><div class="service-tabs" aria-label="服务分类"><button data-action="capability-tab" data-tab="cloud" aria-pressed="true" class="active">云端接口<small>按用量</small></button><button data-action="capability-tab" data-tab="computer" aria-pressed="false">云电脑<small>自管算力</small></button></div><div class="cloud-site-controls"><label class="field cloud-site-picker"><span>网站 / 平台</span><select data-cloud-site aria-label="选择网站或平台">${cloudSites().map(id=>`<option value="${id}" ${site===id?'selected':''}>${cloudSiteNames[id]}</option>`).join('')}</select></label><button class="button subtle" data-action="custom-api-add">${icon('plus',14)} 添加自定义 API</button></div></div>`;
 const filters=workflows.length&&!rh?`<div class="plugin-filterbar service-filterbar"><div class="plugin-filters" aria-label="输出类型">${[['all','全部'],['video','视频'],['audio','配音'],['image','图片'],['text','文字']].filter(([id])=>id==='all'||kinds.has(id)).map(([id,name])=>`<button data-action="plugin-filter" data-filter="${id}" class="${pluginFilter===id?'active':''}" aria-pressed="${pluginFilter===id}">${name}</button>`).join('')}</div><input type="search" class="search-input" data-plugin-search aria-label="搜索工作流" placeholder="搜索本平台的工作流" value="${esc(pluginSearch)}"></div>`:'';
 const content=site==='dreamina'?renderDreaminaAccounts(accounts):site==='custom'?`<div class="cloud-site-heading"><div><h1>自定义 API</h1><p>填写服务商地址和模型，接入文字、图片、视频与音频。</p></div></div>${accounts.length?serviceSelectionSummary():''}${accounts.length?`<div class="service-list">${accounts.map(b=>serviceRow(b)).join('')}</div>`:'<div class="service-empty"><p>还没有自定义 API，点击上方按钮添加。</p></div>'}`:rh?`${typeof renderRunningHub==='function'?renderRunningHub():''}${workflows.length?`<details class="computer-more"><summary>已添加的工作流与参数</summary><div id="plugin-results">${renderCapabilityResults()}</div></details>`:''}`:
  `<div class="cloud-site-heading"><div><h1>${esc(cloudSiteNames[site])}</h1></div><button class="button subtle" data-action="service-connections">账号与连接</button></div>${filters}${workflows.length?`${modelAccounts.length?`<div class="service-list">${modelAccounts.map(b=>serviceRow(b)).join('')}</div>`:''}<div id="plugin-results">${renderCapabilityResults()}</div>`:`<div class="service-list">${accounts.map(b=>serviceRow(b)).join('')}</div><p class="hint">配置一次，即可在剧本、角色和场景或分镜中选择对应服务。</p>`}${site==='autodl'?`<div class="service-heat-status" data-service-heat-status>${renderPopularityStatus()}</div>`:''}`;
 return `<section class="plugin-center service-center cloud-site-center">${header}${serviceError?`<p class="inline-error" role="alert">配置读取失败：${esc(serviceError)}</p>`:''}${content}<div class="service-footer"><span>各平台使用自己的账号与额度。</span><details data-dismiss-menu><summary>高级管理</summary><div><button class="text-button" data-action="refresh-services">刷新配置</button><button class="text-button" data-action="plugin-manage">管理全部配置</button><button class="text-button" data-action="plugin-import">导入其他插件 / 工作流</button><button class="text-button" data-action="edit-plugin">注册本机程序</button></div></details></div></section>`;
}
// The common single-machine path shares the existing connection, probe and workflow APIs.
const computerWorkflowNames={'builtin-h3-multiref':'U06 V6 · H3 多参考视频','builtin-h3-optimized':'U22 · H3 多参考视频优化版','builtin-h3-two-pass':'U24 V2 · H3 双采版','builtin-h3-u17':'U17 · 白模视频参考（需白模视频）'};
function computerChoices(){
 return capabilityItems().filter(b=>serviceGroup(b)==='computer'&&b.category==='workflows'&&b.type!=='plugin');
}
function renderComputerCenter(){
 const connections=serviceConfig.connections.filter(c=>c.type==='comfyui'&&!c.disabled),linked=computerChoices().filter(b=>serviceItemStatus(b).ready);
 return `<section class="plugin-center service-center computer-center"><div class="service-tabs" aria-label="服务分类"><button data-action="capability-tab" data-tab="cloud" aria-pressed="false">云端接口<small>按用量</small></button><button data-action="capability-tab" data-tab="computer" aria-pressed="true" class="active">云电脑<small>自管算力</small></button></div>${serviceError?`<p class="inline-error" role="alert">配置读取失败：${esc(serviceError)}</p>`:''}<section class="computer-connect"><div class="computer-connect-heading"><div><h2>${connections.length?'我的云电脑':'连接你的云电脑'}</h2><p>${connections.length?esc(connections.map(c=>c.name).join(' · '))+' · 已保存地址，开机后可检查连接':'准备好 ComfyUI 地址，其他设置用默认值即可。'}</p></div><button class="button primary" data-action="computer-setup">${icon('settings',16)} ${connections.length?'连接与检查':'连接云电脑'}</button></div><details class="computer-guide" ${connections.length?'':'open'}><summary>连接步骤</summary><ol class="computer-steps"><li><span>1</span><div><strong>在网站开机</strong><p>等待控制面板显示 ComfyUI 已启动。</p></div></li><li><span>2</span><div><strong>连接后选择工作流</strong><p>粘贴 ComfyUI 地址，自动读取已保存的工作流。</p></div></li><li><span>3</span><div><strong>检查后去分镜生成</strong><p>镜头的提示词和参考素材会自动带入。</p></div></li></ol></details><details class="computer-help"><summary>我用的是 AutoDL「MINIMAX-H3 提速500」</summary><p>这是包含多条工作流的应用。开机后进入控制面板 → 启动 ComfyUI，复制「ComfyUI 地址」。龙龙 AI 连接标准 ComfyUI 接口；「工作流服务器 / 桌面端 API」可能是另一种接口，不能仅凭地址名称判断兼容。</p><p>连接后直接选择云端已保存的工作流，无需下载或导入 JSON。没有出现在列表里的工作流，先在 ComfyUI 中打开并保存，再重新读取。应用广场网址和应用 ID 不用填。</p><a href="https://autodl.art/app/market/252" target="_blank" rel="noopener">查看这个应用的说明 ${icon('arrow',12)}</a></details></section>${linked.length?`<section class="computer-ready"><h2>已配置的工作流</h2><div class="service-list">${linked.map(b=>`<article class="service-row"><div class="service-row-copy"><h3>${esc(b.name)}</h3><p>${esc(pluginConnection(b.customEntry||builtinEntry(b))?.name||'云电脑')} · 开机后使用</p></div><button class="button subtle small" data-action="computer-use" data-id="${esc(serviceWorkflow(b).id)}">${serviceWorkflow(b).kind==='image'?'生成图片':'去分镜使用'}</button></article>`).join('')}</div></section>`:''}<details class="computer-more"><summary>其他工作流与高级管理</summary><div class="computer-more-actions"><button class="button subtle small" data-action="comfy-import">${icon('upload',14)} 导入工作流 JSON</button><button class="text-button" data-action="service-connections">多台服务器与连接</button><button class="text-button" data-action="plugin-manage">管理全部配置</button></div><div id="plugin-results">${renderCapabilityResults()}</div></details></section>`;
}
function computerAddress(raw){
 let url;try{url=new URL(String(raw||'').trim());}catch{throw new Error('请粘贴完整的 ComfyUI 地址，以 http:// 或 https:// 开头。');}
 if(!['http:','https:'].includes(url.protocol)||!url.hostname)throw new Error('请使用 http:// 或 https:// 开头的 ComfyUI 地址。');
 if(['autodl.art','www.autodl.art'].includes(url.hostname))throw new Error('这是 AutoDL 网站地址。请到已开机的控制面板复制「ComfyUI 地址」。');
 if(url.username||url.password||url.search||url.hash)throw new Error('请复制不含登录信息、问号参数或 # 的 ComfyUI 服务地址；需要凭证时在高级设置中选择。');
 return url.href.replace(/\/+$/,'');
}
function computerConnection(c,d){
 const baseUrl=computerAddress(d.get('baseUrl')),concurrency=Number(d.get('concurrency')||c.concurrency||1);
 if(!Number.isInteger(concurrency)||concurrency<1||concurrency>64)throw new Error('并发任务数需要为 1 到 64 的整数。');
 const result={...c,type:'comfyui',name:String(d.get('name')||c.name||'我的云电脑').trim(),baseUrl,concurrency,disabled:false};
 if(d.has('keyEnv'))result.keyEnv=pluginCredentialValue(d,'keyEnv');
 if(c.servers?.length){const primary=c.servers.find(s=>!s.disabled);if(!primary)throw new Error('请先在高级管理中启用一台服务器。');result.servers=c.servers.map(s=>s.id===primary.id?{...s,baseUrl}:s);}
 return result;
}
function computerProbePassed(result,workflow){
 const online=result.servers?.filter(s=>s.online)||[];
 return online.length>0&&result.servers.every(s=>s.online)&&(!workflow||online.every(s=>result.checks?.some(c=>c.serverId===s.id&&c.ok)));
}
async function connectComputer(c,d,choice,live=()=>true){
 const connection=computerConnection(c,d);
 await api('/api/connections',jsonOptions(connection));
 if(!live()){await loadServices();return null;}
 const result=await api('/api/comfyui/probe',jsonOptions({connectionId:c.id,...(choice?choice.customEntry?{workflowId:choice.id}:{builtinId:choice.id}:{})}));
 if(!live()){await loadServices();return null;}
 if(!computerProbePassed(result,choice)){await loadServices();return {result,connection,ok:false};}
 let workflow;
 if(choice){
  workflow=await api(choice.customEntry?'/api/workflows':'/api/builtins',jsonOptions(choice.customEntry?{...choice.customEntry.item,connectionId:c.id,disabled:false}:{id:choice.id,connectionId:c.id,disabled:false}));
 }
 await loadServices();
 return {result,connection,workflow,ok:true};
}
async function readComputerLibrary(c,d,live=()=>true){
 const connection=computerConnection(c,d);await api('/api/connections',jsonOptions(connection));
 if(!live()){await loadServices();return null;}
 const library=await api('/api/comfyui/library',jsonOptions({connectionId:connection.id}));await loadServices();
 return live()?{connection,library}:null;
}
function openComputerSetup(connectionId='',workflowId=''){
 const choices=computerChoices(),connections=serviceConfig.connections.filter(c=>c.type==='comfyui'),chosen=choices.find(b=>b.id===workflowId||b.configuredId===workflowId);
 const c=connections.find(c=>c.id===connectionId)||connections.find(c=>c.id===serviceWorkflow(chosen||{}).connectionId)||connections.find(c=>!c.disabled)||{id:uid(),builtinId:'builtin-comfyui',type:'comfyui',name:'我的云电脑',baseUrl:'',concurrency:1};
 const address=c.servers?.find(s=>!s.disabled)?.baseUrl||c.baseUrl||'';let form;
 pluginFlowDialog('连接云电脑',`<p class="hint">粘贴地址，自动读取云电脑里已保存的工作流。</p>${connections.length>1?`<label class="field"><span>已保存的云电脑</span><select data-computer-connection>${optionList(connections,c.id)}</select></label>`:''}<label class="field"><span>ComfyUI 地址</span><input name="baseUrl" type="url" required autocomplete="off" placeholder="https://你的云电脑地址" value="${esc(address)}"><small>AutoDL 控制面板 → 启动 ComfyUI → 复制「ComfyUI 地址」</small></label><details class="advanced"><summary>高级设置</summary>${input('显示名称','name',c.name)}${pluginCredentialField('keyEnv',c.keyEnv||'','连接凭证（可选）')}${optionalInput('并发任务数','concurrency',c.concurrency||1,'number')}<label class="field"><span>使用本机已有工作流（可选）</span><select name="workflowId"><option value="">自动读取云端工作流</option>${choices.map(b=>`<option value="${esc(b.id)}" ${b.id===chosen?.id?'selected':''}>${esc(computerWorkflowNames[b.id]||b.name)}</option>`).join('')}</select></label></details><div id="computer-probe-result" role="status" aria-live="polite"></div><p class="hint">这一步只读取和检查，不会开始生成。</p>`,'连接并读取',async d=>{
  const live=()=>$('#dialog').open&&$('#dialog form')===form,choice=choices.find(b=>b.id===d.get('workflowId')),box=form.querySelector('#computer-probe-result');
  const controls=Array.from(form.querySelectorAll('input,select')).map(el=>({el,disabled:el.disabled}));controls.forEach(({el})=>{el.disabled=true;});
  box.innerHTML='<p class="hint">正在读取云电脑，请稍候…</p>';
  try{
   if(!choice){const outcome=await readComputerLibrary(c,d,live);if(!outcome)return;render();return ()=>openServiceChild(()=>openComputerLibrary(outcome.connection,outcome.library));}
   const outcome=await connectComputer(c,d,choice,live);if(!outcome||!live())return;render();
   if(!outcome.ok){box.innerHTML=`<div class="computer-check"><strong>连接或工作流还需要调整</strong><p>请确认云电脑已开机，工作流版本与节点、模型齐备。</p><details><summary>查看检查详情</summary>${probeHtml(outcome.result)}</details></div>`;return;}
   return ()=>computerWorkflowDone(outcome.workflow);
  }catch(e){if(live())box.innerHTML='';throw e;}finally{controls.forEach(({el,disabled})=>{el.disabled=disabled;});}
 });
 form=$('#dialog form');form.querySelector('[data-computer-connection]')?.addEventListener('change',e=>openComputerSetup(e.target.value));
}
function openComputerLibrary(c,library){
 const files=library.workflows||[],failures=(library.servers||[]).filter(s=>!s.ok);let form;
 pluginFlowDialog('选择云端工作流',`<p class="hint">${esc(c.name)} · 读到 ${files.length} 条已保存工作流</p>${files.length?`<label class="field"><span>工作流</span><select name="remoteWorkflow" required><option value="">选择你要使用的工作流</option>${files.map((w,i)=>`<option value="${i}">${esc(w.path.replace(/\.json$/i,'')+(library.servers.length>1?' · '+w.serverName:''))}</option>`).join('')}</select></label>`:'<div class="computer-check"><strong>还没有读到工作流</strong><p>在云端 ComfyUI 中打开你要用的工作流，点击保存，再回来重新读取。</p></div>'}${failures.map(s=>`<p class="plugin-attention">${esc(s.name)}：${esc(s.message)}</p>`).join('')}<details class="advanced"><summary>列表里没有我要的工作流</summary><p class="hint">这里读取 ComfyUI 已保存的工作流。镜像控制面板里的专属工作流库可能不在这个目录；先在 ComfyUI 打开并保存一次即可尝试读取。未保存的浏览器画布不会出现在列表里。</p><button type="button" class="text-button" data-action="computer-setup" data-connection="${esc(c.id)}">重新连接 / 读取</button></details>`,files.length?'选择并检查':'重新读取',async d=>{
  const live=()=>$('#dialog').open&&$('#dialog form')===form;
  if(!files.length){const updated=await api('/api/comfyui/library',jsonOptions({connectionId:c.id}));if(live())return ()=>openComputerLibrary(c,updated);return;}
  const selected=files[d.get('remoteWorkflow')];if(!selected)throw new Error('请先选择一条云端工作流。');
  const request={connectionId:c.id,serverId:selected.serverId,path:selected.path};
  const select=form.querySelector('[name=remoteWorkflow]');select.disabled=true;
  let detail;try{detail=await api('/api/comfyui/library/preview',jsonOptions(request));}finally{select.disabled=false;}
  if(live())return ()=>openServiceChild(()=>openComputerWorkflow(c,library,request,detail));
 });form=$('#dialog form');if(serviceDialogParents.length)addServiceDialogReturn();
}
function openComputerWorkflow(c,library,request,detail){
 const w=detail.workflow,candidates=detail.promptCandidates||[],ready=detail.check.ok&&(detail.knownMapping||candidates.length>0||Object.keys(detail.inputs||{}).length>0);
 const summary=Object.entries(detail.inputs||{}).map(([k,n])=>`${n} 个${mediaSlotNames[k]||k}`).join(' · ')||'无需参考素材';let form;
 const required=w.bindings.some(b=>b.required),mapped=w.bindings.map(b=>`${b.source==='prompt'?'镜头提示词':mediaSlotNames[b.source]?mediaSlotNames[b.source]+((b.index||0)+1):b.source} → ${w.prompt[b.nodeId]?._meta?.title||w.prompt[b.nodeId]?.class_type} · ${b.input}`);
 pluginFlowDialog(w.name,`<div class="computer-check"><strong>${ready?'工作流已读入，检查通过':'工作流已读入，还需要调整'}</strong><p>${esc(summary)}${required?'；参考素材需填齐。':'。'}</p>${!candidates.length&&!detail.knownMapping&&Object.keys(detail.inputs||{}).length?'<p>这条工作流按参考素材运行，不使用镜头提示词。</p>':''}${detail.check.ok?'':`<p class="plugin-attention">${esc([...(detail.check.missingNodes||[]).map(x=>'缺少节点：'+x),...(detail.check.invalidInputs||[]).map(x=>'模型或参数不可用：'+x)].join('；'))}</p>`}${!detail.knownMapping&&!candidates.length&&!Object.keys(detail.inputs||{}).length?'<p class="plugin-attention">还未识别到提示词输入。这条特殊工作流暂需在高级导入中配置，其他工作流可直接选择使用。</p>':''}</div>${candidates.length>1?`<label class="field"><span>镜头提示词填到哪里</span><select name="promptTarget" required><option value="">选择提示词输入</option>${candidates.map(p=>`<option value="${esc(p.nodeId+'/'+p.input)}">${esc(p.label)}</option>`).join('')}</select><small>其余文字输入保持云端原值。</small></label>`:''}${!w.kind?'<label class="field"><span>生成内容</span><select name="kind" required><option value="">请选择</option><option value="video">视频</option><option value="image">图片</option></select></label>':''}<details class="advanced"><summary>查看输入对应</summary><ul class="computer-mappings">${mapped.map(m=>`<li>${esc(m)}</li>`).join('')}</ul><p class="hint">保存后可在高级管理中调整。使用云端当前版本的副本，后续修改云端文件时可重新读取。</p></details><p class="hint">检查通过表示节点和参数可用，实际出片需在分镜中生成后确认。</p>`,ready?'使用这个工作流':'重新选择',async d=>{
  if(!ready)return ()=>{if(!returnServiceDialog())openComputerLibrary(c,library);};
  const live=()=>$('#dialog').open&&$('#dialog form')===form;
  const result=await api('/api/comfyui/library/use',jsonOptions({...request,contentHash:w.remoteSource.contentHash,promptTarget:d.get('promptTarget')||'',kind:d.get('kind')||w.kind}));
  await loadServices();if(live()){render();return ()=>{serviceDialogParents.length=0;computerWorkflowDone(result.workflow);};}
 });form=$('#dialog form');
}
function computerWorkflowDone(w){
 openDialog('工作流已配置',`<p>${esc(w.name)}</p><p class="hint">到分镜选择镜头，确认提示词和参考素材后生成。工作流已保存，下次可直接使用。</p><button type="button" class="button primary full" data-action="computer-use" data-id="${esc(w.id)}">${w.kind==='image'?'去生成图片':'去分镜使用'}</button>`,null,()=>{});$('#dialog .dialog-actions [data-action=close-dialog]').textContent='完成';
}
actions['computer-setup']=el=>openComputerSetup(el?.dataset.connection||'',el?.dataset.workflow||'');
actions['computer-use']=el=>{
 const w=serviceConfig.workflows.find(w=>w.id===el.dataset.id),c=serviceConfig.connections.find(c=>c.id===w?.connectionId);
 if(!w||!c)return toast('请先连接云电脑并选择工作流。');
 if(!pluginState({category:'workflows',item:w,kinds:[w.kind]}).ready)return actions['computer-setup']({dataset:{connection:c.id,workflow:w.id}});
 $('#dialog').close();
 if(w.kind!=='video')return openGeneration({kind:w.kind,providerId:c.id,workflowId:w.id,modal:true});
 setStoryboardRoute('group','computer');setStoryboardRoute('providerId',c.id);setStoryboardRoute('workflowId',w.id);navigate('board');
};
actions['service-connections']=()=>{
 const tab=capabilityTab==='computer'||capabilityTab==='workflows'?'computer':'cloud';
 openDialog(tab==='cloud'?'账号与连接':'服务器连接',`<p class="hint">配置一次，在各项目中使用。已配置表示连接资料齐备。</p><div class="service-accounts">${renderServiceConnections(tab)}</div><button type="button" class="text-button" data-action="plugin-manage">管理全部连接与配置</button>`,null,()=>{});
 $('#dialog form').dataset.serviceAccountList='true';
};
document.addEventListener('toggle',e=>{if(e.target.matches?.('[data-service-group]')&&!pluginSearch.trim()&&pluginFilter==='all')serviceOpenGroups.set(e.target.dataset.serviceGroup,e.target.open);},true);
actions['service-favorite']=el=>{const key=el.dataset.id,list=serviceFavorites(),next=list.includes(key)?list.filter(x=>x!==key):[...list,key];try{localStorage.setItem(servicePreferenceKey(),JSON.stringify(next));}catch{return toast('浏览器未能保存收藏。');}render();};
actions['comfy-import']=()=>{actions['plugin-import']();pluginImportState.workflowOnly=true;renderPluginImport();};
actions['service-use']=el=>{
 const b=builtinById(el.dataset.id),w=serviceConfig.workflows.find(w=>w.id===b?.configuredId);
 if(voicePluginTypes.includes(b?.type)){
  if(!builtinStatus(b).ready)return actions['builtin-configure'](el);
  if(voiceDesignTypes.includes(b.type))return navigate('assets');
  return openGeneration({current:!!currentShot(),kind:'audio',providerId:builtinAccount(b).id,modal:true});
 }
 if(!w)return actions['builtin-configure'](el);
 const c=serviceConfig.connections.find(c=>c.id===w.connectionId);
 if(!c||!builtinConnectionEnabled(c,w.kind)||!builtinStatus(b).ready)return actions['builtin-configure'](el);
 openGeneration({current:!!currentShot(),kind:w.kind,providerId:c.aliasOf||c.id,workflowId:w.id,modal:true});
};
actions['capability-tab']=el=>{capabilityTab=el.dataset.tab;pluginFilter='all';render();};
document.addEventListener('change',e=>{if(e.target.matches('[data-builtin-account]')){pluginConnectionChoices.set(e.target.dataset.builtinAccount,e.target.value);render();}});
actions['builtin-configure']=async el=>{
 if(el.dataset.id==='builtin-runninghub')return openRunningHub();
 const b=builtinById(el.dataset.id);if(!b)return;
 if(b.category==='workflows')return openBuiltinWorkflow(b.id);
 if(!builtinAccounts(b).length)return actions['builtin-new-account'](el);
 const accounts=builtinAccounts(b),selected=builtinAccount(b);
 openDialog('配置 '+b.name,`<p class="hint">${esc(b.description)}</p>${accounts.map(c=>`<div class="catalog-row"><div><strong>${esc(c.name)}</strong><small>${c.disabled?'已停用':c.keyEnv&&!c.keyConfigured?'凭证未就绪':'已保存连接'}</small></div><button type="button" class="text-button" data-action="builtin-edit-account" data-id="${esc(c.id)}">编辑</button><button type="button" class="text-button" data-action="plugin-toggle" data-category="connections" data-id="${esc(c.id)}">${c.disabled?'启用':'停用'}</button></div>`).join('')||'<p class="hint">尚未添加账号或服务。</p>'}<button type="button" class="button subtle full" data-action="builtin-new-account" data-id="${esc(b.id)}">${icon('plus',14)} 添加${b.type==='comfyui'?'服务器连接':'账号'}</button>${accounts.length?`<label class="field"><span>默认使用账号</span><select name="connectionId">${optionList(accounts,selected?.id)}</select></label>`:''}<label class="check-inline"><input type="checkbox" name="enabled" ${b.disabled?'':'checked'}> 启用这项内置能力</label><p class="hint">${esc(b.origin)}</p>`,'保存',async d=>{await api('/api/builtins',jsonOptions({id:b.id,connectionId:d.get('connectionId')||'',disabled:!d.get('enabled')}));pluginConnectionChoices.delete(b.id);await loadServices();render();});
 $('#dialog').classList.add('plugin-dialog');
};
actions['builtin-new-account']=el=>{
 const b=builtinById(el.dataset.id),p=serviceConfig.providerPresets?.find(p=>p.type===b.type)||{};
 const c={...p,id:uid(),builtinId:b.id,type:b.type,name:b.name,baseUrl:p.baseUrl||(b.type==='comfyui'?'http://127.0.0.1:8188':b.type==='minimax'?'https://grsai.dakka.com.cn':''),keyEnv:p.keyEnv||'',concurrency:1};
 if(b.type==='minimax')c.textModel='';
 if(b.id==='builtin-xilin')c.workflowId='minimax_h3_z0903';
 return b.type==='comfyui'?openComfyConnection(c):openPluginConnection(c);
};
actions['builtin-edit-account']=el=>{const c=serviceConfig.connections.find(c=>c.id===el.dataset.id);if(c)return c.type==='comfyui'?openComfyConnection(c):openPluginConnection(c);};
actions['builtin-details']=async el=>{
 const b=builtinById(el.dataset.id);if(b.category==='workflows')return openBuiltinWorkflow(b.id);
 openDialog(b.name,`<p>${esc(b.description)}</p><dl class="plugin-detail-list"><dt>来源</dt><dd>${esc(b.origin)}</dd>${b.version?`<dt>对齐版本</dt><dd>${esc(b.version)}</dd>`:''}<dt>运行状态</dt><dd>${esc(builtinStatus(b).reason)}</dd></dl><button type="button" class="button subtle" data-action="builtin-configure" data-id="${esc(b.id)}">管理账号与启用状态</button>`,null,()=>{});
};
function workflowField(f,value,prefix='wf-'){
 const name=prefix+f.key,v=value??f.default??'';let control;
 if(f.options?.length){const opts=f.options.includes(v)?f.options:[v,...f.options];control=`<select name="${esc(name)}">${opts.map(o=>`<option value="${esc(o)}" ${String(o)===String(v)?'selected':''}>${esc(f.optionLabels?.[o]??(o===''?'自动 / 跟随镜头':o))}</option>`).join('')}</select>`;}
 else if(f.type==='boolean')control=`<select name="${esc(name)}"><option value="true" ${v?'selected':''}>是</option><option value="false" ${v?'':'selected'}>否</option></select>`;
 else control=`<input name="${esc(name)}" type="${f.type==='number'?'number':'text'}" ${f.type==='number'?`step="${f.step||'any'}"`:''} ${f.min!==undefined?`min="${f.min}"`:''} ${f.max!==undefined?`max="${f.max}"`:''} ${f.placeholder?`placeholder="${esc(f.placeholder)}"`:''} value="${esc(v)}">`;
 return `<label class="field"><span>${esc(f.label)}</span>${control}${f.hint?`<small class="hint">${esc(f.hint)}</small>`:''}</label>`;
}
function workflowParams(d,fields,prefix='wf-',original={},explicit=false){
 const params={...original};
 for(const f of fields){const raw=d.get(prefix+f.key);if(raw===null)continue;
  if(raw===''){if(explicit)params[f.key]='';else delete params[f.key];continue;}
  const value=f.type==='number'?Number(raw):f.type==='boolean'?raw==='true':raw;
  if(f.type==='number'&&!Number.isFinite(value))throw new Error(f.label+'需要有效数字。');
  if(value===f.default&&!explicit)delete params[f.key];else params[f.key]=value;
 }
 return params;
}
async function openBuiltinWorkflow(id,custom=false){
 const request=Symbol();builtinDialog={request};
 openDialog('读取工作流','<p class="hint">正在读取配置…</p>',null,()=>{});
 const owner=$('#dialog form');
 const detail=await api(custom?'/api/workflows/fields?id='+encodeURIComponent(id):'/api/builtins/detail?id='+encodeURIComponent(id));
 if(builtinDialog?.request!==request||!$('#dialog').open||$('#dialog form')!==owner)return;
 if(detail.workflow.type==='runninghub')return openRunningHubWorkflow(detail.workflow,detail);
 if(['xilin-h3-v1','autodl-native-v1'].includes(detail.workflow.adapter))return openXilinWorkflow(id,custom,detail);
 const w=detail.workflow,conns=serviceConfig.connections.filter(c=>c.type==='comfyui'),fields=detail.fields;
 const ctx=builtinDialog={request,id,custom,detail,fields};
 const inputSummary=Object.entries(detail.inputs).map(([k,n])=>n+' 个'+mediaSlotNames[k]).join(' · ')||'不接收参考素材';
 openDialog(w.name,`<p class="hint">${esc(inputSummary)}。使用当前镜头参考顺序；可在生成表单中逐槽调整。</p>${input('工作流名称','name',w.name)}<label class="field"><span>运行服务</span><select name="connectionId"><option value="">尚未关联</option>${optionList(conns,w.connectionId)}</select></label><div class="inline-actions"><button type="button" class="text-button" data-action="builtin-new-account" data-id="builtin-comfyui">添加 ComfyUI 连接</button><button type="button" class="text-button" data-action="builtin-probe">检测所选服务与所需模型</button></div><div id="builtin-probe-result" role="status"></div><h3>默认参数</h3><div class="two-col" id="workflow-main-fields">${fields.filter(f=>!f.advanced).map(f=>workflowField(f,w.parameters?.[f.key])).join('')}</div><p class="hint">留空的时长与画幅跟随镜头。宽高是基础采样尺寸；带放大节点的工作流会继续放大。</p><details class="advanced"><summary>采样、模型与输出</summary>${optionalInput('此工作流并发上限（同一服务内）','concurrency',w.concurrency||2,'number')}<div class="two-col" id="workflow-advanced-fields">${fields.filter(f=>f.advanced).map(f=>workflowField(f,w.parameters?.[f.key])).join('')}</div><label class="field"><span>输出节点（按 Ctrl / ⌘ 可多选；留空取所有输出）</span><select name="outputNodeIds" multiple size="5">${detail.outputNodes.map(n=>`<option value="${esc(n.id)}" ${w.outputNodeIds?.includes(n.id)?'selected':''}>${esc(n.label)}</option>`).join('')}</select></label></details><label class="check-inline"><input type="checkbox" name="enabled" ${w.disabled?'':'checked'}> 启用工作流</label>${!custom?`<details class="advanced"><summary>模板来源与版本</summary><dl class="plugin-detail-list"><dt>原始名称</dt><dd>${esc(w.originalName)}</dd><dt>作者标注</dt><dd>${esc(w.author)}</dd><dt>来源</dt><dd>${esc(w.source.product)} ${esc(w.source.version)} · 模板 v${w.templateVersion}</dd></dl><button type="button" class="button subtle small" data-action="builtin-copy" data-id="${esc(id)}">复制为自定义工作流</button></details>`:''}`,'保存配置',async d=>{
  const parameters=workflowParams(d,ctx.fields,'wf-',w.parameters||{}),body={id,concurrency:Number(d.get('concurrency')),name:d.get('name'),connectionId:d.get('connectionId')||'',parameters,outputNodeIds:d.getAll('outputNodeIds'),disabled:!d.get('enabled')};
  await api(custom?'/api/workflows':'/api/builtins',jsonOptions(custom?{...w,...body}:body));await loadServices();render();toast('工作流配置已保存。');
 });
 ctx.form=$('#dialog form');$('#dialog').classList.add('wide-dialog');
}
function openXilinWorkflow(id,custom,detail){
 const w=detail.workflow,conns=serviceConfig.connections.filter(c=>c.type==='autodl'&&!c.aliasOf),fields=detail.fields;
 const summary=Object.entries(detail.inputs).map(([k,n])=>n+' 个'+mediaSlotNames[k]).join(' · ')||'纯文本生成，无需参考素材';
 openDialog(w.name,`<p class="hint">${esc(w.description)}</p><p>${esc(summary)}</p>${input('工作流名称','name',w.name)}<label class="field"><span>使用账号</span><select name="connectionId">${optionList(conns,w.connectionId)}</select></label><div class="two-col">${fields.map(f=>workflowField(f,w.parameters?.[f.key])).join('')}</div><p class="hint">时长留空跟随镜头；超过本路线支持范围时会在提交前提示。</p><label class="check-inline"><input type="checkbox" name="enabled" ${w.disabled?'':'checked'}> 启用工作流</label><details class="advanced"><summary>来源与平台路线</summary>${optionalInput('此工作流并发上限（同一服务内）','concurrency',w.concurrency||2,'number')}<p>${esc(w.source.product)} · ${esc(w.source.version)}</p><p>${esc(w.workflowId)}</p>${!custom?`<button type="button" class="button subtle small" data-action="builtin-copy" data-id="${esc(id)}">复制为自定义工作流</button>`:''}</details>`,'保存配置',async d=>{
  const body={id,concurrency:Number(d.get('concurrency')),name:d.get('name'),connectionId:d.get('connectionId'),parameters:workflowParams(d,fields,'wf-',w.parameters||{}),disabled:!d.get('enabled')};
  await api(custom?'/api/workflows':'/api/builtins',jsonOptions(custom?{...w,...body}:body));await loadServices();render();toast('工作流配置已保存。');
 });$('#dialog').classList.add('plugin-dialog');
}
function generationRouteCompatible(w,c,kind){
 if(w.disabled||(w.builtinGroup&&builtinById(w.builtinGroup)?.disabled)||(w.kind||'video')!==kind)return false;
 if(!c)return true;
 if(w.type==='runninghub'&&w.connectionId!==c.id)return false;
 if(c.type!==(['autodl','runninghub'].includes(w.type)?w.type:'comfyui'))return false;
 return true;
}
// A ComfyUI / RunningHub connection alone is "waiting for a workflow"; it can generate once one of its workflows is ready.
const workflowConnectionTypes=['comfyui','runninghub'];
function workflowRouteReady(c,w,kind){return !!c&&!!w&&generationRouteCompatible(w,c,kind)&&pluginState({category:'workflows',item:{...w,connectionId:c.id},kinds:[kind]}).ready;}
function readyConnectionWorkflows(c,kind){return c?serviceConfig.workflows.filter(w=>w.connectionId===c.id&&workflowRouteReady(c,w,kind)):[];}
// Ready is judged on the connection together with its workflow, so every caller (automatic pick, pre-submit check, batch fill) agrees.
function connectionRouteReady(c,kind){return workflowConnectionTypes.includes(c.type)?readyConnectionWorkflows(c,kind).length>0:pluginState({category:'connections',item:c,kinds:[kind]}).ready;}
// These are browser preferences for this project, not shared account configuration.
const storyboardRoutes=new Map();
function storyboardAccountId(id){return serviceConfig.connections.find(c=>c.id===id)?.aliasOf||id;}
function storyboardRouteKey(p){return 'longlong.storyboard-route.'+(session?.user?.id||'local')+'.'+p.id;}
function storyboardSavedRoute(p){
 const key=storyboardRouteKey(p);if(storyboardRoutes.has(key))return storyboardRoutes.get(key);
 try{const r=JSON.parse(localStorage.getItem(key));if(r&&typeof r.providerId==='string'&&typeof r.workflowId==='string'){storyboardRoutes.set(key,r);return r;}}catch{}
 return null;
}
function orderedWorkflowChoices(c,kind,selectedId=''){
 const grouped=new Map();
 for(const w of serviceConfig.workflows.filter(w=>generationRouteCompatible(w,c,kind))){
  const key=serviceKey(w),old=grouped.get(key);
  if(!old||w.id===selectedId||old.id!==selectedId&&old.builtinId&&!w.builtinId&&w.connectionId===c?.id)grouped.set(key,w);
 }
 return [...grouped.values()].sort((a,b)=>serviceRank(b)-serviceRank(a));
}
function storyboardWorkflowChoices(c){return c?orderedWorkflowChoices(c,'video',storyboardSavedRoute(project())?.workflowId):[];}
function storyboardDefaultWorkflow(c,choices){
 return choices.find(w=>w.connectionId===c?.id&&w.workflowId===c?.workflowId)?.id||
  choices.find(w=>w.workflowId&&w.workflowId===c?.workflowId)?.id||
  (['comfyui','runninghub'].includes(c?.type)?choices.find(w=>w.connectionId===c.id)?.id||choices[0]?.id:c?.builtinId==='builtin-xilin'?choices[0]?.id:'')||'';
}
function storyboardSelection(p=project(),retry=true){
 const allConnections=serviceConfig.connections.filter(c=>!c.aliasOf&&builtinConnectionEnabled(c,'video')&&pluginKinds('connections',c).includes('video'));
 let saved=storyboardSavedRoute(p);if(saved)saved={...saved,providerId:storyboardAccountId(saved.providerId)};const defaultId=storyboardAccountId(builtinById('builtin-xilin')?.connectionId);
 const previous=serviceConfig.connections.find(c=>c.id===saved?.providerId),initial=saved?previous:defaultId?serviceConfig.connections.find(c=>c.id===defaultId):allConnections.find(c=>c.builtinId==='builtin-xilin')||allConnections[0];
 const previousWorkflow=serviceConfig.workflows.find(w=>w.id===saved?.workflowId);
 const group=saved?.group||serviceGroup(initial||(previousWorkflow?{...previousWorkflow,category:'workflows'}:{}));
 const connections=allConnections.filter(c=>serviceGroup(c)===group);
 const c=saved?connections.find(c=>c.id===saved.providerId):defaultId?connections.find(c=>c.id===defaultId):connections.find(c=>c.builtinId==='builtin-xilin')||connections[0];
 const workflows=storyboardWorkflowChoices(c),workflowId=saved?saved.workflowId:storyboardDefaultWorkflow(c,workflows),w=workflows.find(w=>w.id===workflowId);
 let error=serviceError||'';
 if(!error&&!c)error=saved?.providerId?'原视频服务已停用或移除，请重新选择。':!saved&&defaultId?'默认视频账号已停用或移除，请重新选择。':group==='computer'?'请先在 AI 服务中添加云电脑连接。':'请先在 AI 服务中配置视频服务。';
 if(!error&&workflowId&&!w)error='原工作流已停用或移除，请重新选择。';
 if(!error&&!w&&(['comfyui','runninghub'].includes(c.type)||c.builtinId==='builtin-xilin'))error=workflows.length?'请选择一个视频工作流。':'请到 AI 服务配置或导入视频工作流。';
 if(!error){const status=pluginState(w?{category:'workflows',item:{...w,connectionId:c.id},kinds:['video']}:{category:'connections',item:c,kinds:['video']});if(!status.ready)error=status.reason;}
 // A colleague cannot reopen the route picker, so a stored route that no longer works gives way to the administrator's default.
 if(error&&error!==serviceError&&saved&&retry&&typeof isAdmin==='function'&&!isAdmin()){
  const key=storyboardRouteKey(p);storyboardRoutes.delete(key);try{localStorage.removeItem(key);}catch{}
  return storyboardSelection(p,false);
 }
 return {allConnections,connections,workflows,c,w,group,providerId:c?.id||'',workflowId:w?.id||'',error};
}
function storyboardRouteChoices(r){
 const grouped=new Map();
 for(const w of serviceConfig.workflows.filter(w=>generationRouteCompatible(w,null,'video')&&serviceGroup({...w,category:'workflows'})===r.group)){
  const key=serviceKey(w),old=grouped.get(key);
  if(!old||w.id===r.workflowId||old.id!==r.workflowId&&old.builtinId&&!w.builtinId&&w.connectionId===r.providerId)grouped.set(key,w);
 }
 return serviceSort([...grouped.values()]);
}
function storyboardDirectConnections(r){
 const workflows=storyboardRouteChoices(r);
 return r.connections.filter(c=>!['comfyui','runninghub'].includes(c.type)&&(c.type!=='autodl'||c.builtinId!=='builtin-xilin'&&c.workflowId&&!workflows.some(w=>w.workflowId===c.workflowId)));
}
function setStoryboardRoute(field,value,requirePersistence=false){
 const p=project(),r=storyboardSelection(p),saved=storyboardSavedRoute(p);let route={providerId:r.providerId,workflowId:r.workflowId,group:r.group,byGroup:{...saved?.byGroup}};
 if(field==='group'){
  if(!['cloud','computer'].includes(value)||value===r.group)return;
  route.byGroup[r.group]={providerId:saved?.providerId??r.providerId,workflowId:saved?.workflowId??r.workflowId};
  const previous=route.byGroup[value],cs=r.allConnections.filter(c=>serviceGroup(c)===value),c=cs.find(c=>c.id===storyboardAccountId(builtinById('builtin-xilin')?.connectionId))||cs[0];
  route={...route,...(previous||{providerId:c?.id||'',workflowId:storyboardDefaultWorkflow(c,storyboardWorkflowChoices(c))}),group:value};
 }else if(field==='choice'){
  if(value.startsWith('workflow:')){
   const w=storyboardRouteChoices(r).find(w=>w.id===value.slice(9));if(!w)return;
   const compatible=r.connections.filter(c=>generationRouteCompatible(w,c,'video'));
   const bound=serviceConfig.connections.find(c=>c.id===w.connectionId),c=compatible.find(c=>c.id===r.providerId)||compatible.find(c=>c.id===(bound?.aliasOf||w.connectionId))||compatible.find(c=>c.id===builtinById('builtin-xilin')?.connectionId)||compatible[0];
   if(!c)return;
   route={...route,providerId:c.id,workflowId:w.id};
  }else if(value.startsWith('provider:')){
   const c=storyboardDirectConnections(r).find(c=>c.id===value.slice(9));if(!c)return;
   route={...route,providerId:c.id,workflowId:''};
  }else if(!value)route.workflowId='';else return;
 }else if(field==='providerId'){
  const c=(r.allConnections||r.connections).find(c=>c.id===value);if(!c&&value)return;
  const workflows=storyboardWorkflowChoices(c);
  route={...route,group:c?serviceGroup(c):r.group,providerId:c?.id||'',workflowId:workflows.some(w=>w.id===r.workflowId)?r.workflowId:storyboardDefaultWorkflow(c,workflows)};
 }else if(field==='workflowId'){
  if(value&&!r.workflows.some(w=>w.id===value))return;
  route.workflowId=value;
 }else return;
 const key=storyboardRouteKey(p);try{localStorage.setItem(key,JSON.stringify(route));}catch(e){if(requirePersistence)throw e;}storyboardRoutes.set(key,route);
 if(typeof syncWorkbenchStoryboardRoute==='function')syncWorkbenchStoryboardRoute(p,route);
 render();
}
function storyboardChoiceOptions(r){
 const choices=storyboardRouteChoices(r),favorites=choices.filter(w=>serviceFavorites().includes(serviceKey(w))),common=choices.filter(w=>!favorites.includes(w)&&serviceUsage(w)>0),rest=choices.filter(w=>!favorites.includes(w)&&!common.includes(w));
 const option=w=>`<option value="workflow:${esc(w.id)}" ${w.id===r.workflowId?'selected':''} ${r.connections.some(c=>generationRouteCompatible(w,c,'video'))?'':'disabled'}>${esc((favorites.includes(w)?'★ ':'')+w.name+(popularityLabel(w)?' · '+(customCloudVariant(w)?'原路线':'')+popularityLabel(w)+(workflowPopularity.status==='stale'?'（缓存）':''):''))}</option>`;
 const group=(name,items)=>items.length?`<optgroup label="${esc(name)}">${items.map(option).join('')}</optgroup>`:'';
 const purpose=w=>servicePurpose({...w,id:w.builtinId||w.id,configuredId:w.id,kinds:['video'],customEntry:w.builtinId?null:{item:w}});
 const direct=storyboardDirectConnections(r);
 return group('收藏',favorites)+group('常用',common)+Object.entries(servicePurposes).map(([id,[name]])=>group(name,rest.filter(w=>purpose(w)===id))).join('')+(direct.length?`<optgroup label="其他视频接口">${direct.map(c=>`<option value="provider:${esc(c.id)}" ${c.id===r.providerId&&!r.workflowId?'selected':''}>${esc(c.type==='dreamina-cli'?'Dreamina · '+c.name:c.videoModel||c.name)}</option>`).join('')}</optgroup>`:'');
}
function storyboardChoiceMarkup(r){
 const choices=storyboardChoiceOptions(r),value=r.workflowId?'workflow:'+r.workflowId:storyboardDirectConnections(r).some(c=>c.id===r.providerId)?'provider:'+r.providerId:'';
 return `<option value="" ${value?'':'selected'} disabled>${choices?'选择视频工作流':'尚未添加视频工作流'}</option>${choices}`;
}
function renderStoryboardControls(p,{showCurrent=true}={}){
 const r=storyboardSelection(p);
 return `<section class="storyboard-generation" aria-label="视频生成设置"><div class="storyboard-route-main"><div class="storyboard-route-tabs" aria-label="视频生成方式">${[['cloud','云端接口'],['computer','云电脑']].map(([id,name])=>`<button type="button" data-action="storyboard-group" data-group="${id}" aria-pressed="${r.group===id}">${name}</button>`).join('')}</div><label class="field storyboard-workflow"><span>工作流</span><select data-storyboard-route="choice" aria-label="视频工作流" title="收藏和本地常用优先，其余在各用途中按 AutoDL 近7天调用量排序。调用量不代表画质。">${storyboardChoiceMarkup(r)}</select></label>${showCurrent?`<button class="button primary small" data-action="generate-dialog" data-current="true" ${r.error||!currentShot()?'disabled':''}>${icon('studio',15)} 生成本镜</button>`:''}<button class="text-button" data-action="storyboard-manage">管理服务</button></div><div class="storyboard-route-meta"><span>${r.group==='cloud'?'按用量':'自管算力'}</span>${r.connections.length?`<details class="storyboard-connection" data-dismiss-menu><summary>${r.group==='cloud'?'账号':'服务器'}：${esc(r.c?.name||'尚未选择')}${icon('arrow',12)}</summary><label class="field"><span>${r.group==='cloud'?'使用账号':'运行服务器'}</span><select data-storyboard-route="providerId" aria-label="${r.group==='cloud'?'视频接口账号':'视频运行服务器'}"><option value="">选择${r.group==='cloud'?'账号':'服务器'}</option>${r.connections.map(c=>`<option value="${esc(c.id)}" ${c.id===r.providerId?'selected':''}>${esc(c.name)}</option>`).join('')}</select></label></details>`:''}<span data-storyboard-popularity>${renderSelectedPopularity(r.w||{})}</span>${r.w?.description?`<span class="storyboard-route-description">${esc(r.w.description)}</span>`:''}${r.error?`<span class="storyboard-route-status inline-error" role="status">${esc(r.error)}</span>`:''}</div></section>`;
}
actions['storyboard-group']=el=>setStoryboardRoute('group',el.dataset.group);
actions['storyboard-manage']=()=>{const route=storyboardSelection();capabilityTab=route.group;if(route.c?.type==='dreamina-cli')cloudServiceSite='dreamina';pluginSearch='';pluginFilter='all';navigate('plugins');};
document.addEventListener('change',e=>{if(e.target.matches('[data-storyboard-route]'))setStoryboardRoute(e.target.dataset.storyboardRoute,e.target.value);});
const generateDialogFromOtherPages=actions['generate-dialog'];
actions['generate-dialog']=el=>{
 if(page!=='board')return generateDialogFromOtherPages(el);
 const r=storyboardSelection();if(r.error)return toast(r.error);
 openGeneration({current:el?.dataset.current,selected:el?.dataset.selected,kind:'video',providerId:r.providerId,workflowId:r.workflowId,storyboard:true});
};
function syncGenerationWorkflowChoices(form){
 const select=form.querySelector('[name=workflowId]'),provider=form.querySelector('[name=providerId]');if(!select||!provider)return;
 const kind=form.querySelector('[name=kind]')?.value||'video';
 const valid=serviceConfig.connections.filter(c=>!c.aliasOf&&!(kind==='audio'&&voiceDesignTypes.includes(c.type))&&builtinConnectionEnabled(c,kind)&&pluginKinds('connections',c).includes(kind));
 const previous=provider.value;provider.innerHTML='<option value="">选择已配置服务</option>'+optionList(valid,previous);provider.value=valid.some(c=>c.id===previous)?previous:'';
 const c=serviceConfig.connections.find(c=>c.id===provider.value);
 if(form.querySelector('[name=operation]')?.value!=='generate')return;
 const choices=orderedWorkflowChoices(c,kind,select.value);
 let selected=choices.find(w=>w.id===select.value)?.id||'';
 if(c?.type==='runninghub'&&!selected&&choices.length===1)selected=choices[0].id;
 if(c?.type==='autodl'&&!selected)selected=choices.find(w=>w.workflowId===c.workflowId)?.id||(c.builtinId==='builtin-xilin'?choices[0]?.id:'')||'';
 select.innerHTML=(c?.builtinId==='builtin-xilin'?'':c?.type==='runninghub'?'<option value="">选择工作流</option>':'<option value="">默认 / 不使用</option>')+choices.map(w=>`<option value="${esc(w.id)}" ${w.id===selected?'selected':''}>${esc((serviceFavorites().includes(serviceKey(w))?'★ ':'')+w.name)}</option>`).join('');select.value=selected;
}
actions['builtin-copy']=async el=>{const w=await api('/api/builtins/copy',jsonOptions({id:el.dataset.id}));await loadServices();capabilityTab=serviceGroup({...w,category:'workflows'});render();await openBuiltinWorkflow(w.id,true);};
actions['workflow-parameters']=el=>openBuiltinWorkflow(el.dataset.id,true);
function probeHtml(r){return (r.servers||[]).map(s=>`<p class="${s.online?'inline-ok':'inline-error'}">${esc(s.name)}：${s.online?`在线 · 运行 ${s.running} / 等待 ${s.pending}`:esc(s.message||'不可用')}</p>`).join('')+(r.checks||[]).map(c=>`<div class="${c.ok?'inline-ok':'inline-error'}"><strong>${esc(c.serverName||c.serverId)} · ${c.ok?'节点与当前模型参数可用':'需要处理'}</strong>${c.message?`<p>${esc(c.message)}</p>`:''}${c.missingNodes?.length?`<p>缺少节点：${esc(c.missingNodes.join('、'))}</p>`:''}${c.invalidInputs?.length?`<p>模型或参数不匹配：${esc(c.invalidInputs.join('；'))}</p>`:''}</div>`).join('');}
actions['builtin-probe']=async()=>{
 const ctx=builtinDialog,form=ctx?.form;if(!form?.isConnected)return;
 const connectionId=form.querySelector('[name=connectionId]').value;if(!connectionId)throw new Error('先选择一个已保存的服务连接。');
 const box=form.querySelector('#builtin-probe-result');box.innerHTML='<p class="hint">正在检测服务器、节点和模型选项…</p>';
 const parameters=workflowParams(new FormData(form),ctx.fields,'wf-',ctx.detail.workflow.parameters||{});
 try{const r=await api('/api/comfyui/probe',jsonOptions({connectionId,parameters,...(ctx.custom?{workflowId:ctx.id}:{builtinId:ctx.id})}));
  if(builtinDialog!==ctx||!form.isConnected||form.querySelector('[name=connectionId]').value!==connectionId)return;
  if(JSON.stringify(workflowParams(new FormData(form),ctx.fields,'wf-',ctx.detail.workflow.parameters||{}))!==JSON.stringify(parameters)){box.innerHTML='<p class="hint">参数已变更，请重新检测。</p>';return;}
  box.innerHTML=probeHtml(r)+'<p class="hint">仅检测服务定义，未提交生成。不同服务器的模型目录可能不同。</p>';
  const fields=r.checks?.find(c=>c.fields)?.fields;
  if(fields){const current=workflowParams(new FormData(form),ctx.fields,'wf-',ctx.detail.workflow.parameters||{});ctx.fields=fields;form.querySelector('#workflow-advanced-fields').innerHTML=fields.filter(f=>f.advanced).map(f=>workflowField(f,current[f.key])).join('');}
 }catch(e){if(builtinDialog===ctx&&form.isConnected)box.innerHTML=`<p class="inline-error">${esc(e.message)}</p>`;}
};
function serverRow(s,i){return `<fieldset class="comfy-server"><legend>服务器 ${i+1}</legend><input type="hidden" name="server-id-${i}" value="${esc(s.id)}"><div class="two-col">${input('名称','server-name-'+i,s.name||'服务器 '+(i+1))}${input('服务地址','server-url-'+i,s.baseUrl||'http://127.0.0.1:8188')}</div>${pluginCredentialField('server-key-'+i,s.keyEnv||'','凭证（可选，留空沿用连接凭证）')}<div class="inline-actions"><label class="check-inline"><input type="checkbox" name="server-enabled-${i}" ${s.disabled?'':'checked'}> 启用</label><label class="check-inline"><input type="checkbox" name="server-remove-${i}"> 移除</label></div></fieldset>`;}
function openComfyConnection(c){
 const servers=c.servers?.length?c.servers:[{id:'default',name:'主服务器',baseUrl:c.baseUrl||'http://127.0.0.1:8188',keyEnv:c.keyEnv||''}];
 comfyEditor={c,count:servers.length};
 openDialog('配置 ComfyUI',input('连接名称','name',c.name)+pluginCredentialField('keyEnv',c.keyEnv||'','连接凭证（可选）')+`<div class="two-col"><label class="field"><span>任务分配</span><select name="strategy"><option value="least_queue" ${c.strategy!=='round_robin'?'selected':''}>最空闲优先</option><option value="round_robin" ${c.strategy==='round_robin'?'selected':''}>轮流分配</option></select></label>${optionalInput('总并发任务数','concurrency',c.concurrency||1,'number')}</div><div id="comfy-servers">${servers.map(serverRow).join('')}</div><button type="button" class="text-button" data-action="comfy-add-server">${icon('plus',14)} 添加服务器</button><p class="hint">任务提交后固定服务器；查询、下载与恢复均使用原服务器。</p>${serviceConfig.connections.some(x=>x.id===c.id)?`<button type="button" class="button subtle small" data-action="comfy-health" data-id="${esc(c.id)}">检测已保存的服务器</button><div id="comfy-health-result" role="status"></div>`:''}`,'保存服务',async d=>{
  const values=[];for(let i=0;i<comfyEditor.count;i++){if(d.get('server-remove-'+i))continue;values.push({id:d.get('server-id-'+i),name:d.get('server-name-'+i),baseUrl:d.get('server-url-'+i).trim(),keyEnv:pluginCredentialValue(d,'server-key-'+i),disabled:!d.get('server-enabled-'+i)});}
  if(!values.length||!values.some(s=>!s.disabled))throw new Error('至少保留一台启用的服务器。');
  const concurrency=Number(d.get('concurrency'));if(!Number.isInteger(concurrency)||concurrency<1||concurrency>64)throw new Error('并发数需要为 1 到 64 的整数。');
  await api('/api/connections',jsonOptions({...c,type:'comfyui',name:d.get('name'),baseUrl:values.find(s=>!s.disabled).baseUrl,keyEnv:pluginCredentialValue(d,'keyEnv'),servers:values,strategy:d.get('strategy'),concurrency}));await loadServices();render();toast('ComfyUI 服务已保存，可配置内置工作流。');
 });$('#dialog').classList.add('wide-dialog');
}
actions['comfy-add-server']=()=>{const ctx=comfyEditor;if(ctx.count>=16)return toast('最多添加16台服务器。');$('#comfy-servers').insertAdjacentHTML('beforeend',serverRow({id:uid()},ctx.count++));};
actions['comfy-health']=async el=>{const box=$('#comfy-health-result');box.innerHTML='<p class="hint">正在检测…</p>';try{const r=await api('/api/comfyui/probe',jsonOptions({connectionId:el.dataset.id}));if(box.isConnected)box.innerHTML=probeHtml(r);}catch(e){if(box.isConnected)box.innerHTML=`<p class="inline-error">${esc(e.message)}</p>`;}};

function ttsSampleAllowed(media){return ['audio/wav','audio/x-wav','audio/mpeg'].includes(media.mime);}
function ttsSpeakerFields(ctx,sample=true){
 const names=[...new Set((ctx.p?.shots||[]).flatMap(s=>dialogueParts(s.dialogue).map(t=>voiceLabel(t.who).name)).filter(Boolean))];
 return `<label class="field"><span>本次配音角色</span><select name="ttsSpeaker"><option value="">单人台词自动识别</option>${names.map(name=>`<option value="${esc(name)}">${esc(name)}</option>`).join('')}</select></label><label class="field"><span>发声方式</span><select name="ttsSpeechMode"><option value="">按台词自动识别</option><option value="dialogue">正常对白</option><option value="inner">内心声</option><option value="offscreen">画外对白</option><option value="narration">叙述旁白</option></select></label><p class="hint">一次生成一个角色的声音。多人对白请选择角色；发送内容只包含该角色台词。${sample?'默认沿用该角色全篇音色；需要试用其他音色时可指定样本，情绪参考可留空。':'下方填写或选择音色，不需要上传样本。'}</p>`;
}

function videoResolutionSummary(connection,parameters={}){
 const output=String(parameters.videoQuality||'').toUpperCase(),type=connection?.type;
 let native=parameters.resolution||parameters.size||'';
 if(type==='dreamina-cli')native=parameters.resolution||output||'720P';
 if(type==='compshare-h3')native=parameters.resolution||(output?(output==='1080P'?'1080P':'768P'):connection.resolution||'768P');
 if(type==='openai')native=parameters.size||connection.videoSize||'默认尺寸';
 native=String(native).toUpperCase();
 const shortSide=value=>{const pixels=value.match(/^(\d+)\s*[X×*]\s*(\d+)$/);return pixels?Math.min(Number(pixels[1]),Number(pixels[2])):/^\d+P$/.test(value)?Number(value.slice(0,-1)):/^\d+K$/.test(value)?Number(value.slice(0,-1))*540:0;};
 const from=shortSide(native),to=shortSide(output),upscaled=!!(from&&to&&from<to);
 const resize=upscaled?'放大至':from&&to&&from>to?'缩小至':'下载调整至';
 const text=native?'原生 '+native.replace('X',' × ')+(output&&(output!==native)?' → '+resize+' '+output:''):output?'下载调整至 '+output:'默认画质';
 return {native,output,upscaled,text};
}
function videoRequestResolution(request={}){
 const params=request.parameters||{};
 // Historical snapshots without a native size must not inherit today's defaults.
 return videoResolutionSummary(null,{resolution:params.resolution,size:params.size,videoQuality:request.videoOutput?.quality||params.videoQuality}).text;
}
function dreaminaResolutionChoices(connection,parameters,detail){
 if(connection?.type!=='dreamina-cli')return null;
 const model=parameters.model||connection.videoModel,map=detail?.modelResolutions;
 return map&&Object.hasOwn(map,model)?map[model]:null;
}
function dreaminaResolutionError(connection,parameters,detail){
 const choices=dreaminaResolutionChoices(connection,parameters,detail);
 if(!choices)return '';
 const native=videoResolutionSummary(connection,parameters).native.toLowerCase();
 if(choices.includes(native))return '';
 return choices.length?'当前模型可用的原生分辨率：'+choices.map(v=>v.toUpperCase()).join('、')+'。请调整生成分辨率。':'当前账号暂无该模型可用的原生分辨率，请切换模型或账号。';
}
function syncGenerationOutput(ctx=generationContext){
 if(!generationContextLive(ctx))return;
 const form=ctx.form,value=name=>form.querySelector('[name="'+name+'"]')?.value;
 const c=serviceConfig.connections.find(c=>c.id===value('providerId'));
 const parameters={model:value('gen-wf-model'),videoQuality:value('gen-wf-videoQuality'),resolution:value('gen-wf-resolution'),size:value('gen-wf-size')};
 const spec=videoResolutionSummary(c,parameters),choices=dreaminaResolutionChoices(c,parameters,ctx.workflowFields),error=dreaminaResolutionError(c,parameters,ctx.workflowFields);
 const native=form.querySelector('[name="gen-wf-resolution"]');
 if(native?.options&&['dreamina-cli','compshare-h3'].includes(c?.type)){
  const automatic=[...native.options].find(option=>option.value==='');
  if(automatic)automatic.textContent='自动 · '+videoResolutionSummary(c,{videoQuality:value('gen-wf-videoQuality')}).native;
  for(const option of native.options){
   if(!option.value)continue;
   option.disabled=!!choices&&!choices.includes(option.value.toLowerCase());
   option.textContent=option.value.toUpperCase()+(option.disabled?' · 当前模型不可用':'');
  }
  native.setCustomValidity?.(error);
 }
 const note=form.querySelector('[data-generation-output]');
 if(note){
  note.hidden=!spec.output&&!error;
  const text=note.querySelector('[data-generation-output-text]');
  if(text)text.textContent=error||spec.text+(spec.upscaled?' · 下载放大，清晰度仍按生成规格。':' · 下载按画幅缩放裁切。');
  const button=note.querySelector('[data-action="generation-native-output"]');
  if(button){
   const target=[...(native?.options||[])].find(o=>o.value&&o.value.toUpperCase()===spec.output&&!o.disabled);
   button.hidden=!!error||!spec.upscaled||!target||c?.type==='dreamina-cli'&&!choices;
   button.textContent='改为原生 '+spec.output;
  }
 }
}
actions['generation-native-output']=()=>{
 const ctx=generationContext;if(!generationContextLive(ctx))return;
 syncGenerationOutput(ctx);
 const form=ctx.form,button=form.querySelector('[data-action="generation-native-output"]');
 if(!button||button.hidden)return;
 const native=form.querySelector('[name="gen-wf-resolution"]'),output=form.querySelector('[name="gen-wf-videoQuality"]');
 const target=[...native.options].find(o=>o.value&&o.value.toUpperCase()===output.value.toUpperCase()&&!o.disabled);
 if(!target)return;
 native.value=target.value;output.value='';
 for(const field of [native,output])field.dispatchEvent(new Event('change',{bubbles:true}));
};
for(const type of ['input','change'])document.addEventListener(type,event=>{if(generationContext?.form&&event.target.form===generationContext.form)syncGenerationOutput();});

// The generation form loads only fields actually supported by its selected graph.
async function syncWorkflowGeneration(ctx){
 if(!generationContextLive(ctx))return;
 const form=ctx.form,box=form.querySelector('#workflow-generation-fields');if(!box)return;
 syncGenerationWorkflowChoices(form);
 const request=ctx.workflowRequest=(ctx.workflowRequest||0)+1;
 const workflowId=form.querySelector('[name=workflowId]')?.value,c=serviceConfig.connections.find(c=>c.id===form.querySelector('[name=providerId]')?.value);
 const customAudio=c?.type==='openai'&&form.querySelector('[name=kind]')?.value==='audio';
 const selected=serviceConfig.workflows.find(w=>w.id===workflowId),cloud=selected?.type==='runninghub'||['xilin-h3-v1','autodl-native-v1'].includes(selected?.adapter);
 const simpleVideo=form.querySelector('[name=kind]')?.value==='video'&&['runninghub','comfyui','autodl','geeknow','minimax','compshare-h3','openai','dreamina-cli'].includes(c?.type);
 ctx.workflowFields=null;ctx.workflowLoading=false;ctx.workflowError='';box.innerHTML='';
 const extra=form.querySelector('[data-generation-extra]');if(extra)extra.innerHTML='';
 for(const node of [form.querySelector('[name=workflowId]')?.closest?.('.field'),form.querySelector('.generation-basic-fields')||form.querySelector('.production-media-settings')].filter(Boolean)){
  if(c?.type==='doubao-tts'||customAudio){if(!Object.hasOwn(node.dataset,'voiceHidden'))node.dataset.voiceHidden=String(node.hidden);node.hidden=true;}
  else if(Object.hasOwn(node.dataset,'voiceHidden')){node.hidden=node.dataset.voiceHidden==='true';delete node.dataset.voiceHidden;}
 }
 for(const name of ['model','resolution','duration','ratio']){const field=form.querySelector('[name='+name+']');if(field){const hidden=c?.type==='doubao-tts'||customAudio||(simpleVideo&&['model','resolution','duration'].includes(name))||(c?.type==='comfyui'&&['model','resolution'].includes(name))||(cloud&&(['model','resolution','duration'].includes(name)||selected?.kind==='audio'));field.disabled=hidden||(name==='ratio'&&!!ctx.ratioLoading);field.closest('.field').hidden=hidden;}}
 const submit=ctx.inline&&form.querySelector('[type=submit]');if(submit){submit.disabled=false;submit.textContent=form.querySelector('[name=kind]')?.value==='text'?'开始优化':'开始生成';}
 if(customAudio){box.innerHTML=ttsSpeakerFields(ctx,false)+input('音色名称 / ID','customVoice',c.audioVoice||'alloy')+optionalInput('语速（0.25–4，1 为正常）','customSpeed',1,'number');return;}
 if(c?.type==='doubao-tts'){box.innerHTML=ttsSpeakerFields(ctx,false)+doubaoVoiceFields(c);return;}
 if(!simpleVideo&&((c?.type!=='comfyui'&&!cloud)||!workflowId))return;
 if(simpleVideo&&['comfyui','runninghub'].includes(c.type)&&!workflowId)return;
 ctx.workflowLoading=true;box.innerHTML='<p class="hint">读取工作流参数…</p>';
 if(submit){submit.disabled=true;submit.textContent='读取参数…';}
 try{const detail=await api(simpleVideo?'/api/video/settings?providerId='+encodeURIComponent(c.id)+'&workflowId='+encodeURIComponent(workflowId||''):'/api/workflows/fields?id='+encodeURIComponent(workflowId));if(!generationContextLive(ctx)||ctx.workflowRequest!==request)return;
  ctx.workflowFields=detail;ctx.workflowLoading=false;
  if(!cloud&&!simpleVideo)for(const name of ['duration','ratio']){const supported=detail.fields.some(f=>f.key===(name==='ratio'?'width':'duration')),field=form.querySelector('[name='+name+']');if(field){const ownField=ctx.quickGenerate&&name==='duration';field.disabled=!supported||ownField||(name==='ratio'&&!!ctx.ratioLoading);field.closest('.field').hidden=!supported||ownField;}}
  const slots=Object.entries(detail.inputs),tts=detail.workflow.kind==='audio';
  const available=media||[];
  const basicVideo=simpleVideo;
  const basicFields=detail.fields.filter(f=>!f.advanced&&(simpleVideo||cloud||f.key!=='duration'||ctx.quickGenerate));
  if(basicVideo){const rank={model:-1,videoQuality:0,resolution:1,size:1,duration:2,fps:3,frameRate:3};basicFields.sort((a,b)=>(rank[a.key]??10)-(rank[b.key]??10));}
  const routeNote=detail.note?`<p class="hint">${esc(detail.note)}</p>`:cloud&&detail.workflow.description?`<p class="hint">${esc(detail.workflow.description)}</p>`:'';
  const advancedFields=detail.fields.filter(f=>f.advanced),advancedContents=`<div class="two-col">${advancedFields.map(f=>workflowField(f,detail.workflow.parameters?.[f.key],'gen-wf-')).join('')}</div>${basicVideo?routeNote:''}`;
  const sharedExtra=basicVideo&&extra;
  if(sharedExtra)extra.innerHTML=advancedContents;
  box.innerHTML=`<div class="workflow-generation">${detail.workflow.name?`<h3>${esc(detail.workflow.name)}</h3>`:''}${basicVideo?'':routeNote}${tts?ttsSpeakerFields(ctx):''}<div class="two-col">${basicFields.map(f=>workflowField(f,detail.workflow.parameters?.[f.key],'gen-wf-')).join('')}</div>${basicVideo&&detail.fields.some(f=>f.key==='videoQuality'&&f.advanced)?'<p class="hint generation-output-summary" data-generation-output hidden><span data-generation-output-text></span> <button type="button" class="text-button" data-action="generation-native-output" hidden></button></p>':''}${c.servers?.length?`<label class="field"><span>执行服务器</span><select name="comfyServerId"><option value="">按连接策略自动分配</option>${c.servers.filter(s=>!s.disabled).map(s=>`<option value="${esc(s.id)}">${esc(s.name||s.id)}</option>`).join('')}</select></label>`:''}${slots.length?`<details class="advanced" ${selected?.kind==='audio'?'open':''}><summary>${slots.some(([k])=>['first_frame','last_frame'].includes(k))?'参考素材与首尾帧':'参考素材'}</summary><p class="hint">${tts?'所选音色样本用于本次配音，情绪参考默认不使用。':'默认沿用每个镜头绑定的素材。指定槽位后，对本次所选镜头使用相同素材。'}</p><div class="two-col">${slots.flatMap(([kind,n])=>Array.from({length:n},(_,i)=>`<label class="field"><span>${selected?.kind==='audio'?(i===0?'音色样本':'情绪参考（可选）'):mediaSlotNames[kind]+' '+(i+1)}</span><select name="slot-${kind}-${i}">${tts?`<option value="">${i===0?'沿用角色全篇音色':'不使用'}</option>`:'<option value="__auto__">沿用镜头槽位</option><option value="">不使用</option>'}${available.filter(m=>(m.mime||'').startsWith((['first_frame','last_frame'].includes(kind)?'image':kind)+'/')&&(!tts||ttsSampleAllowed(m))).map(m=>`<option value="${esc(m.id)}">${esc(m.name)}</option>`).join('')}</select><button type="button" class="text-button" data-action="generation-upload" data-slot="slot-${kind}-${i}" data-media-kind="${['first_frame','last_frame'].includes(kind)?'image':kind}">导入${mediaSlotNames[kind]}</button></label>`)).join('')}</div></details>`:''}${!sharedExtra&&(advancedFields.length||basicVideo&&routeNote)?`<details class="advanced"><summary>更多参数</summary>${advancedContents}</details>`:''}</div>`;
  syncGenerationOutput(ctx);
 }catch(e){if(generationContextLive(ctx)&&ctx.workflowRequest===request){ctx.workflowFields=null;ctx.workflowLoading=false;ctx.workflowError=e.message;box.innerHTML=`<p class="inline-error">工作流参数读取失败：${esc(e.message)}</p>`;const settings=form.querySelector('.wb-generation-settings');if(settings)settings.open=true;}}finally{if(generationContextLive(ctx)&&ctx.workflowRequest===request){if(submit){submit.disabled=false;submit.textContent='开始生成';}if(typeof syncWorkbenchGenerationSummary==='function')syncWorkbenchGenerationSummary(ctx);}}
}
function generationWorkflowParams(d,ctx,parameters){
 if(ctx.workflowLoading)throw new Error('工作流参数正在读取，请稍候。');
 if(ctx.workflowError)throw new Error('工作流参数未读取成功，请重新选择工作流。');
 const connection=serviceConfig.connections.find(c=>c.id===d.get('providerId'));
 if(connection?.type==='openai'&&d.get('kind')==='audio')return {...parameters,voice:String(d.get('customVoice')||'').trim(),speed:Number(d.get('customSpeed')||1),ttsSpeaker:d.get('ttsSpeaker')||'',...(d.get('ttsSpeechMode')?{ttsSpeechMode:d.get('ttsSpeechMode')}:{})};
 if(connection?.type==='doubao-tts')return {...parameters,...readDoubaoVoiceFields(d),ttsSpeaker:d.get('ttsSpeaker')||'',...(d.get('ttsSpeechMode')?{ttsSpeechMode:d.get('ttsSpeechMode')}:{})};
 if(!ctx.workflowFields)return parameters;
 const detail=ctx.workflowFields;if((detail.selectionId??detail.workflow.id??'')!==(d.get('workflowId')||'')||detail.videoSettings&&detail.providerId!==d.get('providerId'))throw new Error('工作流已变化，请重新选择。');
 // A per-task reset must override saved defaults, including blank values and -1 seeds.
 parameters={...parameters,...workflowParams(d,detail.fields,'gen-wf-',{},true)};
 // FormData omits a selected disabled option. Retain it for validation after
 // switching models, so a saved 1080P choice cannot silently become 720P.
 if(connection?.type==='dreamina-cli'){
  const native=ctx.form?.querySelector('[name="gen-wf-resolution"]');
  if(native)parameters.resolution=native.value;
 }
 const resolutionError=dreaminaResolutionError(connection,parameters,detail);if(resolutionError)throw new Error(resolutionError);
 if(d.get('comfyServerId'))parameters.serverId=d.get('comfyServerId');
 const slots={};for(const [kind,n] of Object.entries(detail.inputs)){
  const ids=Array.from({length:n},(_,i)=>d.get('slot-'+kind+'-'+i)||'');
  if(ids.some(v=>v&&v!=='__auto__')||ids.some((v,i)=>d.get('slot-'+kind+'-'+i)===''))slots[kind]=ids.map(v=>v==='__auto__'?'__auto__':v||null);
 }
 if(detail.workflow.kind==='audio'){
  parameters.ttsSpeaker=d.get('ttsSpeaker')||'';if(d.get('ttsSpeechMode'))parameters.ttsSpeechMode=d.get('ttsSpeechMode');
  if(!slots.audio)slots.audio=[null];
  if(slots.audio[1]==='__auto__')throw new Error('请选择情绪参考或不使用。');
 }
 if(Object.keys(slots).length)parameters.mediaSlots=slots;
 return parameters;
}

actions['generation-upload']=el=>{
 const ctx=generationContext,workflowId=ctx?.workflowFields?.workflow.id,slot=el.dataset.slot,kind=el.dataset.mediaKind;
 if(!generationContextLive(ctx))return;
 pickFile(kind==='audio'?'.mp3,.wav':kind+'/*',async file=>{
  const m=await upload(file);
  if(!generationContextLive(ctx)||ctx.workflowFields?.workflow.id!==workflowId)return toast('素材已导入，可在新的表单中选择。');
  if(!m.mime.startsWith(kind+'/'))return toast('文件类型与素材槽位不匹配。');
  if(ctx.workflowFields?.workflow.kind==='audio'&&!ttsSampleAllowed(m))return toast('配音样本请使用 MP3 或 WAV。');
  for(const select of ctx.form.querySelectorAll('[name^="slot-"]')){
   const role=select.name.split('-')[1],expected=['first_frame','last_frame'].includes(role)?'image':role;
   if(expected===kind)select.insertAdjacentHTML('beforeend',`<option value="${esc(m.id)}">${esc(m.name)}</option>`);
  }
  const select=ctx.form.querySelector('[name="'+slot+'"]');if(select)select.value=m.id;
  invalidateGenerationPreview(ctx.form);toast('素材已导入并选中。');
 });
};

// Configuration subpages return to their original form, including unsaved inputs.
const editConnectionBeforeService=actions['edit-connection'];
actions['edit-connection']=el=>{
 const c=serviceConfig.connections.find(c=>c.id===el?.dataset.id);
 if(!c)return editConnectionBeforeService(el);
 if(c.type!=='plugin')return openPluginConnection(c);
 openDialog('本机插件连接',input('连接名称','name',c.name)+`<label class="field"><span>本机插件</span><select name="pluginId" required><option value="">请选择</option>${optionList(serviceConfig.plugins,c.pluginId)}</select></label>`+optionalInput('并发任务数','concurrency',c.concurrency||1,'number')+'<p class="hint">保存连接不会运行程序。插件的启动命令与参数可在高级管理中编辑。</p>','保存连接',async d=>{
  const pluginId=d.get('pluginId'),concurrency=Number(d.get('concurrency')||1);
  if(!serviceConfig.plugins.some(p=>p.id===pluginId))throw new Error('请选择已添加的本机插件。');
  if(!Number.isInteger(concurrency)||concurrency<1||concurrency>64)throw new Error('并发任务数需要为 1 到 64 的整数。');
  await api('/api/connections',jsonOptions({...c,name:d.get('name'),pluginId,concurrency}));await loadServices();render();toast('插件连接已保存。');
 });
};
for(const action of ['builtin-configure','builtin-new-account','builtin-edit-account','builtin-details','builtin-copy','plugin-configure','plugin-details','plugin-manage','edit-connection','edit-workflow','edit-plugin']){
 const open=actions[action];actions[action]=el=>openServiceChild(()=>open(el));
}
