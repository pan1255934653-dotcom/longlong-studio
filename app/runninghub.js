'use strict';
// One saved account, a reusable local workflow list, and a link for new entries.
let runningHubSelected='';
function runningHubAccount(){return serviceConfig.connections.find(c=>c.type==='runninghub'&&!c.disabled);}
function renderRunningHub(){
 const c=runningHubAccount(),ready=!!c?.keyConfigured,flows=serviceSort(serviceConfig.workflows.filter(w=>w.type==='runninghub'&&!w.disabled&&w.connectionId===c?.id));
 const presets=(serviceConfig.runninghubPresets||[]).filter(p=>!flows.some(w=>w.workflowId===p.id)).map(p=>({...p,id:'rh-preset-'+p.id}));
 const choices=[...flows,...presets],selected=choices.some(w=>w.id===runningHubSelected)?runningHubSelected:choices[0]?.id||'';
 return `<section class="runninghub-panel"><div class="runninghub-heading"><div><h2>RunningHub</h2>${ready?'':'<p>连接账号后按需生成。</p>'}</div><button class="${ready?'text-button':'button primary'}" data-action="runninghub-connect">${ready?'连接设置':'连接 RunningHub'}</button></div>${ready?`<div class="runninghub-picker">${choices.length?`<label class="field"><span>常用工作流</span><select data-runninghub-choice aria-label="RunningHub 常用工作流">${optionList(choices,selected)}</select></label><button class="button primary" data-action="runninghub-use">使用</button>`:'<p class="hint">复制 RunningHub 工作流链接，添加你的第一条工作流。</p>'}<button class="${choices.length?'text-button':'button subtle'}" data-action="runninghub-add">${choices.length?'添加链接':'粘贴工作流链接'}</button></div>`:''}</section>`;
}
function openRunningHub(c=runningHubAccount()){
 c=c||{id:uid(),type:'runninghub',builtinId:'builtin-runninghub',name:'RunningHub',baseUrl:'https://www.runninghub.cn',concurrency:1};
 const ready=!!c.keyConfigured;
 pluginFlowDialog('连接 RunningHub',`<p class="hint">使用 RunningHub 国内站的 API Key，保存后不需要重复填写。</p><label class="field"><span>API Key</span><input type="password" name="apiKey" autocomplete="new-password" spellcheck="false" ${ready?'':'required'} placeholder="${ready?'已保存；留空保留，填写可更换':'粘贴 API Key'}"></label><p class="hint">密钥保存在本机，不包含在项目备份里。</p><a href="https://www.runninghub.cn/call-api/bill-task?tab=keys&type=consumer" target="_blank" rel="noopener">打开 RunningHub 获取 API Key ↗</a>`,ready?'保存连接':'连接并保存',async d=>{
  const saved=await api('/api/connections',jsonOptions({...c,baseUrl:'https://www.runninghub.cn',apiKey:String(d.get('apiKey')||'').trim(),disabled:false}));
  const secret=$('#dialog [name=apiKey]');if(secret)secret.value='';
  c={...saved,keyConfigured:true};await loadServices();render();
  await api('/api/connections/test',jsonOptions({id:c.id}));
  return ()=>{$('#dialog').close();toast('RunningHub 已连接，选择常用工作流或添加链接。');};
 });
}
function openRunningHubAdd(request=null,detail=null){
 const c=runningHubAccount();if(!c?.keyConfigured)return openRunningHub(c);
 const candidates=detail?.promptCandidates||[];
 pluginFlowDialog(detail?'确认工作流输入':'添加 RunningHub 工作流',
  (detail?`<p class="hint">这条工作流有多个输入，选一次后会记住。</p>`:`<p class="hint">粘贴工作流详情页链接，自动读取并保存；不用下载 JSON。</p>`)+
  `<label class="field"><span>工作流链接</span><input name="link" required value="${esc(request?.link||'')}" placeholder="https://www.runninghub.cn/post/…" ${detail?'readonly':''}></label>`+
  (detail?input('工作流名称','name',detail.name):`<details class="advanced"><summary>自定义名称</summary>${optionalInput('工作流名称（可不填）','name','')}</details>`)+
  (candidates.length>1?`<label class="field"><span>镜头提示词填入哪里</span><select name="promptTarget" required><option value="">请选择正向提示词输入</option>${candidates.map(p=>`<option value="${esc(p.nodeId+'/'+p.input)}">${esc(p.label)}</option>`).join('')}</select></label>`:'')+
  (detail&&!detail.kind?`<label class="field"><span>这条工作流生成什么</span><select name="kind" required><option value="">请选择</option><option value="video">视频</option><option value="image">图片</option></select></label>`:''),
  detail?'保存到常用':'添加工作流',async d=>{
   const payload={connectionId:c.id,link:String(d.get('link')||'').trim(),name:String(d.get('name')||'').trim(),promptTarget:d.get('promptTarget')||'',kind:d.get('kind')||detail?.kind||'',...(detail?{contentHash:detail.contentHash}:{})};
   const result=await api('/api/runninghub/workflows',jsonOptions(payload));
   if(result.needsSelection)return ()=>openServiceChild(()=>openRunningHubAdd(payload,result));
   runningHubSelected=result.workflow.id;await loadServices();render();
   return ()=>{serviceDialogParents.length=0;$('#dialog').close();toast(result.reused?'已选中保存过的工作流。':'已添加到常用工作流，可直接选用。');};
  });
}
async function openRunningHubWorkflow(w,loadedDetail=null){
 const dialog=$('#dialog'),owner=$('#dialog form'),wasOpen=dialog.open;
 const detail=loadedDetail||await api('/api/workflows/fields?id='+encodeURIComponent(w.id));
 if(!loadedDetail&&(dialog.open!==wasOpen||$('#dialog form')!==owner))return;
 const fields=detail.fields||[];
 pluginFlowDialog(w.name,input('工作流名称','name',w.name)+`<p class="hint">镜头提示词与参考素材会自动带入。缺少必填素材时，会在生成前提示。</p><details class="advanced"><summary>生成参数</summary><label class="field"><span>运行规格</span><select name="instanceType">${[['default','24G（默认）'],['plus','48G'],['ultra','84G']].map(([v,label])=>`<option value="${v}" ${(w.instanceType||'default')===v?'selected':''}>${label}</option>`).join('')}</select></label>${fields.map(f=>workflowField(f,w.parameters?.[f.key])).join('')}</details><a href="${esc(w.remoteSource?.url||'https://www.runninghub.cn/workflow/'+w.workflowId)}" target="_blank" rel="noopener">在 RunningHub 查看 ↗</a>`,'保存',async d=>{
  await api('/api/workflows',jsonOptions({...w,name:d.get('name'),instanceType:d.get('instanceType'),parameters:workflowParams(d,fields,'wf-',w.parameters||{})}));
  await loadServices();render();return ()=>{if(!returnServiceDialog())$('#dialog').close();toast('已保存。');};
 });
}
actions['runninghub-connect']=()=>openRunningHub();
actions['runninghub-add']=()=>openRunningHubAdd();
actions['runninghub-use']=async el=>{
 const id=$('[data-runninghub-choice]')?.value||runningHubSelected,c=runningHubAccount();
 let w=serviceConfig.workflows.find(w=>w.id===id);
 if(c&&id?.startsWith('rh-preset-')){
  const preset=(serviceConfig.runninghubPresets||[]).find(p=>'rh-preset-'+p.id===id);if(!preset)return;
  if(el)el.disabled=true;
  try{const payload={connectionId:c.id,link:preset.id,name:preset.name},result=await api('/api/runninghub/workflows',jsonOptions(payload));
   if(result.needsSelection)return openRunningHubAdd(payload,result);
   w=result.workflow;await loadServices();
  }finally{if(el)el.disabled=false;}
 }
 if(!w||!c)return;
 runningHubSelected=w.id;
 if(w.kind==='video'){
  const p=project(),route={group:'cloud',providerId:c.id,workflowId:w.id};storyboardRoutes.set(storyboardRouteKey(p),route);localStorage.setItem(storyboardRouteKey(p),JSON.stringify(route));
  $('#dialog').close();navigate('board');toast('已选用 '+w.name+'，准备镜头后点击生成。');
 }else actions['plugin-use']({dataset:{category:'workflows',id:w.id,kind:w.kind}});
};
document.addEventListener('change',e=>{if(e.target.matches('[data-runninghub-choice]'))runningHubSelected=e.target.value;});
