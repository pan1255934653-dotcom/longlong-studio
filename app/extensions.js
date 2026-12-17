'use strict';
/* Entry points for backend capabilities: provider presets, budget gate, request preview, story memory, blocking prompts, face checks, inserts. */
const presets=()=>serviceConfig.providerPresets||[];
const typeLabels={'dreamina-cli':'Dreamina CLI',openai:'自定义 API','doubao-tts':'豆包 TTS','minimax-voice':'MiniMax 音色设计',minimax:'MiniMax API','compshare-h3':'优云智算 MiniMax-H3',comfyui:'ComfyUI API',plugin:'本机插件',geeknow:'GeekNow 视频',grsai:'GrsAI 图片',autodl:'AutoDL 工作流'};
const connectionKinds=c=>c.type==='openai'?pluginKinds('connections',c).map(k=>pluginKindNames[k]).join(' / '):({'doubao-tts':'台词配音','minimax-voice':'音色设计','dreamina-cli':'视频',geeknow:'视频','compshare-h3':'视频',grsai:'图片',autodl:'图片 / 视频',comfyui:'图片 / 视频',minimax:'文字 / 图片 / 视频',plugin:'按插件'}[c.type]||'');
const fmtCost=v=>v==null?'未知':Number(v).toLocaleString('zh-CN');
/* costSource 'exempt:text' 只表示不纳入媒体积分预算，不代表免费；文字按供应商实际用量计费。 */
const TEXT_COST_NOTE='文字按实际用量计费，未计入此媒体预算';
const isTextCostExempt=j=>String(j?.costSource||'').startsWith('exempt:text');
function quoteUnit(j){if(j?.request?.provider?.type==='dreamina-cli')return 'Dreamina 点';return j?.request?.provider?.priceTable?.currency==='CNY'?'元':j?.request?.pluginManifest?.runtime?'（按连接计价单位）':'积分';}
function costLabel(j){
  const unitLabel=quoteUnit(j);
  const estimate=isTextCostExempt(j)?TEXT_COST_NOTE:'报价 '+fmtCost(j?.estimatedCost)+(j?.estimatedCost==null?'':' '+unitLabel);
  const actual=j?.cost?.actual,unit=j?.cost?.unit;
  const receipt=typeof actual==='number'&&Number.isFinite(actual)&&typeof unit==='string'&&unit.trim()?'供应商返回实付 '+fmtCost(actual)+' '+unit:'实付未提供';
  return estimate+' · '+receipt+(j?.request?.provider?.type==='comfyui'?' · 云电脑租用费用以云平台账单为准':'');
}
function mediaUsageDetail(j){
  if(j.kind==='text'||!j.usage||!Object.keys(j.usage).length)return '';
  return `<details class="job-usage"><summary>供应商返回用量（不是实付金额）</summary><pre class="revision-text">${esc(JSON.stringify(j.usage,null,2))}</pre></details>`;
}
const gateText={dreamina_credits:'使用 Dreamina 账号点数',unknown_price:'报价未知',over_budget:'超出预算'};

actions['test-connection']=async()=>{
 const form=$('#dialog form'),d=new FormData(form),box=$('#connection-test');box.textContent='正在检测…';
 try{
  const id=d.get('id');if(!id)throw new Error('请先保存连接。');
  const result=connectionProbeResult(await api('/api/connections/test',jsonOptions({id})),d.get('type'));
  box.innerHTML=`<p class="${result.ok?'inline-ok':'inline-error'}">${result.ok?icon('check',13):''} ${esc(result.message)}</p>`;
 }catch(e){box.innerHTML=`<p class="inline-error">${esc(e.message)}</p>`;}
};

const textOps=[['split','生成分镜'],['assets','找角色和场景'],['novel','小说改编为剧本'],['prompt','写视频提示词'],['blocking','站位 / 首帧词'],['memory','整理故事记忆']];
const textOperationLabel=op=>(textOps.find(x=>x[0]===op)||[])[1]||(op==='generate'?'生成':op);
function generationJobTitle(p,j){
  if(j.operation==='memory')return '整个项目 · 整理故事记忆';
  const req=j.request||{},ep=p.episodes.find(e=>e.id===j.episodeId);
  const shot=(ep?.id===p.activeEpisodeId?p.shots:ep?.shots||[]).find(s=>s.id===(j.targetId||req.shotId));
  const epName=j.snapshot?.episodeName||ep?.name||j.episodeId||'未标分集',asset=p.assets.find(a=>a.id===j.assetId);
  return `${epName} · ${shot?.title||asset?.name||'整集'} · ${textOperationLabel(j.operation)||j.kind}`;
}
function generationContextLive(ctx){return generationContext===ctx&&(!ctx?.embedded||ctx.originPage===page&&ctx.p.id===project()?.id&&ctx.originEpisodeId===project()?.activeEpisodeId)&&(ctx?.inline||ctx?.embedded||ctx?.dialog?.open)&&ctx.form?.isConnected&&$('form',ctx.dialog)===ctx.form;}
function generationScopeChoices(p,targets,options,op,defaultScope){
 if(options.assetId)return '';
 const scopes=[...(targets.length?[['shots',options.current?'当前镜':`选中 ${targets.length} 镜`]]:[]),['episode',['novel','assets','memory','split'].includes(op)?'当前分集':`当前集 ${p.shots.length} 镜`],...(p.episodes.length>1?[['episodes','多个分集']]:[])];
 if(scopes.length===1)return `<input type="hidden" name="scope" value="episode">`;
 return `<div class="segmented generation-scope" role="radiogroup" aria-label="处理范围" ${op==='memory'?'hidden':''}>${scopes.map(([v,l])=>`<label><input type="radio" name="scope" value="${v}" ${v===defaultScope?'checked':''}><span>${l}</span></label>`).join('')}</div>${p.episodes.length>1?`<div class="episode-picks" hidden>${p.episodes.map(e=>`<label class="check-inline"><input type="checkbox" name="episodeIds" value="${esc(e.id)}" ${e.id===p.activeEpisodeId?'checked':''}> ${esc(e.name)}</label>`).join('')}</div>`:''}`;
}
function syncGenerationScope(form){
  const memory=form.querySelector('[name=operation]')?.value==='memory',scope=form.querySelector('[name=scope]:checked')?.value;
  const group=form.querySelector('.generation-scope'),picks=form.querySelector('.episode-picks');
  if(group)group.hidden=memory;
  if(picks)picks.hidden=memory||scope!=='episodes';
}
function invalidateGenerationPreview(form){
  const ctx=generationContext;if(!ctx||ctx.form!==form)return;
  ctx.formRevision++;clearGenerationPreview(ctx);
}
function clearGenerationPreview(ctx){
  ctx.previewSeq++;const box=ctx.dialog?.querySelector('#generation-preview');
  if(box?.childNodes?.length)box.innerHTML='<p class="hint">参数已变更，请重新预览。</p>';
}
function generationRatioField(p,personal=false){
 const value=personal?videoRatioPreference(p).value||p.ratio:p.ratio;
 if(typeof wbVideoRatioField==='function')return wbVideoRatioField(value,false,personal);
 return optionalInput('画面比例','ratio',value);
}
function saveGenerationRatio(field,ctx=generationContext){
 if(field?.name!=='ratio'||field.form!==ctx?.form||!generationContextLive(ctx)||ctx.assetId||ctx.p!==project()||ctx.form.querySelector('[name=kind]')?.value!=='video')return;
 let ratio;try{ratio=generationRatioValue(field.value);}catch(error){field.setCustomValidity?.(error.message);return;}
 field.setCustomValidity?.('');field.value=ratio;
 return resolveVideoRatio(ctx.p,ratio).catch(error=>{if(generationContextLive(ctx))toast('个人画幅保存失败。'+error.message,true);});
}
document.addEventListener('change',e=>saveGenerationRatio(e.target));
function openGeneration(options={}){
  const p=project();
  const inline=!options.modal&&options.kind!=='audio'&&page==='board'&&!options.assetId&&['generate','prompt','blocking'].includes(options.operation||'generate')&&typeof openWorkbenchGeneration==='function';
  if(typeof workbenchGenerationDefaults==='function')options=workbenchGenerationDefaults(p,options);
  const embedded=!inline&&!options.modal&&['script','assets','board','canvas'].includes(page)&&typeof openProductionGeneration==='function';
  const sel=selectedShotList(),targets=options.storyboardPlan?[]:options.episodeGenerate?[...p.shots]:options.current?[currentShot()].filter(Boolean):sel;
  const defaultScope=targets.length?'shots':'episode';
  const op=options.storyboardPlan?'split':options.operation||'generate',text=op!=='generate',asset=options.assetId,conns=typeof workbenchConnections==='function'?workbenchConnections(text?'text':asset?'image':options.kind):serviceConfig.connections.filter(c=>typeof builtinConnectionEnabled==='function'?builtinConnectionEnabled(c,text?'text':asset?'image':undefined):!c.disabled);
  const ctx=generationContext={p,targets,assetId:asset,op,defaultScope,originPage:page,originEpisodeId:p.activeEpisodeId,previewSeq:0,formRevision:0,dialog:null,form:null};
  const board=!!options.storyboard&&!text&&!asset,chosenConnection=conns.find(c=>c.id===options.providerId),chosenWorkflow=serviceConfig.workflows.find(w=>w.id===options.workflowId);
  const routeSummary=board?`<div class="generation-route-summary" data-admin-only><span>分镜出片所选路线</span><strong>${esc(chosenConnection?.name||'未选择')} · ${esc(chosenWorkflow?.name||'模型默认设置')}</strong></div>`:'';
  const kinds=text?'<option value="text">文字</option>':asset?'<option value="image">图片</option>':'<option value="video">视频</option><option value="image">图片</option><option value="audio">配音</option>';
  const scope=generationScopeChoices(p,targets,options,op,defaultScope);
  const target=`<details class="production-route-choice" data-admin-only ${['prompt','split'].includes(op)?'':'hidden'}><summary>视频生成规格 <span>沿用分镜出片，可展开调整</span></summary><fieldset class="target-route"><legend>目标视频路线</legend><div class="two-col"><label class="field"><span>视频连接</span><select name="targetProviderId"><option value="">${op==='prompt'?'同写词连接 / 默认路线':'通用描述 / 暂不指定'}</option>${optionList(serviceConfig.connections.filter(c=>!c.disabled&&(typeof builtinConnectionEnabled!=='function'||builtinConnectionEnabled(c,'video'))),'')}</select></label><label class="field"><span>视频工作流</span><select name="targetWorkflowId"><option value="">不使用</option>${workflowOptions('','video')}</select></label></div><div class="four-col">${optionalInput('模型','tModel')}${optionalInput('分辨率','tResolution')}${optionalInput('模式','tMode')}${optionalInput('时长','tDuration','','number')}</div></fieldset></details>`;
  const media=text?'':`<details class="production-media-settings" open><summary>基础参数 <span>留空沿用模型默认值</span></summary><div class="generation-basic-fields">${generationRatioField(p,!asset&&(!options.kind||options.kind==='video'))}<div class="two-col">${optionalInput('分辨率','resolution')}<div data-generation-video-only>${optionalInput('时长 / 秒','duration','','number')}</div></div></div><div id="workflow-generation-fields"></div></details>`;
  const kindName={character:'人物',scene:'场景',prop:'道具'}[options.assetKind];
  let textInfo={split:['AI 设计分镜','使用项目的导演拆镜模板设计动作、台词、机位和时长；保留原剧本。'],assets:['提取人物、场景、道具','从剧本里找出人物、场景和道具，完成后直接加入「角色和场景」。'],novel:['小说改写成剧本','把小说原文改写成带对白的剧本。'],prompt:['写视频提示词','为镜头写视频生成用的提示词。'],blocking:['写站位和首帧描述','为镜头写人物站位和第一帧画面描述。'],memory:['整理故事记忆','整理人物关系和伏笔，之后写作会参考它。']}[op];
  if(op==='assets'&&kindName)textInfo=['提取'+kindName,'只从剧本里找出'+kindName+'，完成后直接加入「角色和场景」。'];
  const destination=`<input type="hidden" name="operation" value="${op}">`;
  const contents=`${destination}${routeSummary}${typeof productionContract==='function'?productionContract({operation:op,kind:text?'text':options.kind||'video',assetId:asset,autoAdopt:['generate','prompt','blocking','asset_prompt','assets','memory','split','novel','canvas'].includes(op)}):''}${text?`<p class="hint">${textInfo?.[1]||''}</p>`:''}<label class="field" ${text||board||asset||options.kind?'hidden':''}><span>生成类型</span><select name="kind">${kinds}</select></label>${options.assetKind?`<input type="hidden" name="assetKind" value="${esc(options.assetKind)}">`:''}${scope}<details class="production-model-choice" data-admin-only ${board?'hidden':''} ${options.providerId?'':'open'}><summary><strong>${esc(conns.find(c=>c.id===options.providerId)?.name||'选择模型连接')}</strong><span>更换模型 / 本项目沿用上次选择</span></summary><label class="field"><span>模型连接</span><select name="providerId" required><option value="">选择一个已连接的模型</option>${optionList(conns,options.providerId||'')}</select></label><label class="field" ${text||board?'hidden':''}><span>工作流 / 可选</span><select name="workflowId"><option value="">默认 / 不使用</option>${workflowOptions(options.workflowId||'',asset?'image':options.kind||'video')}</select></label></details>${media}${text?'<div id="workflow-generation-fields"></div>':''}${target}${op==='split'?'<label class="check-inline"><input type="checkbox" name="preparePrompts"> 分镜保存后，接着生成首版视频提示词</label><p class="hint">默认保留分镜中的提示词，之后可在分镜出片里优化。勾选后才会接着写词。</p>':''}${text?optionalInput('补充要求（可选），例如：每镜不超过 8 秒','instruction',options.instruction||(kindName?'只提取'+kindName+'，忽略其他类型的资产。':'')):''}${options.kind==='audio'?'<label class="field"><span>配音台词（留空使用本镜台词）</span><textarea name="prompt" rows="4"></textarea></label>':''}<details class="advanced" data-admin-only><summary>高级设置</summary><div data-generation-extra></div>${text?'':optionalInput('模型（留空沿用连接）','model')}${options.kind==='audio'?'':optionalInput('完整提示词（留空使用当前内容）','prompt')}<label class="field"><span>附加参数（JSON 格式）</span><textarea name="parameters" rows="3">{}</textarea></label></details><button type="button" class="button subtle small" data-action="preview-generation" data-admin-only>${icon('help',14)} 预览发送内容和费用</button><div id="generation-preview" data-admin-only></div>`;
  const title=options.storyboardPlan?'生成分镜方案':asset?(text?'写资产生图词':'生成资产图片'):text?(textInfo?.[0]||'AI 文字处理'):board?'生成视频':options.kind==='audio'?'生成角色配音':options.kind==='image'?'生成首帧图片':'生成画面';
  ctx.submit=(d,overrides={})=>submitGeneration(d,ctx,{...options,...overrides});
  (inline?openWorkbenchGeneration:embedded?openProductionGeneration:openDialog)(options.quickOptimize?(op==='prompt'?'提示词选项':'优化选项'):options.quickGenerate?'生成参数':title,inline?workbenchGenerationContents({p,options,targets,conns,text,op,board}):contents,conns.length?(inline?(text?'开始优化':'开始生成'):'提交任务'):null,ctx.submit,options);
  ctx.kind=options.kind||'video';ctx.quickOptimize=!!options.quickOptimize;ctx.quickGenerate=!!options.quickGenerate;ctx.batchGenerate=!!options.batchGenerate;ctx.episodeGenerate=!!options.episodeGenerate;ctx.batchOptimize=!!options.batchOptimize;
  ctx.inline=inline;ctx.embedded=embedded;ctx.dialog=inline?$('#wb-generation'):embedded?$('#production-generation'):$('#dialog');ctx.form=$('form',ctx.dialog);

  if(inline){const route=storyboardSelection(p);ctx.storyboardRoute={providerId:route.providerId,workflowId:route.workflowId};}
  if((inline&&op==='prompt'||op==='split')&&typeof storyboardSelection==='function'){const route=storyboardSelection(p);const provider=ctx.form.querySelector('[name=targetProviderId]'),workflow=ctx.form.querySelector('[name=targetWorkflowId]');if(provider)provider.value=route.providerId||'';if(workflow)workflow.value=route.workflowId||'';
   // Split plans against the model this episode's shared generation parameters already chose; the form stays editable.
   if(op==='split'&&typeof wbLocalRead==='function'&&typeof wbEpisodeParametersKey==='function'){const shared=wbLocalRead(wbEpisodeParametersKey(p,route)).fields||{};for(const [from,to] of [['gen-wf-model','tModel'],['gen-wf-resolution','tResolution']]){const input=ctx.form.querySelector('[name='+to+']'),value=shared[from]?.value;if(input&&!input.value&&typeof value==='string'&&value.trim())input.value=value.trim();}}}
  if(options.kind&&ctx.form.querySelector('[name=kind]'))ctx.form.querySelector('[name=kind]').value=options.kind;syncGenerationScope(ctx.form);syncGenerationMediaKind(ctx);
  if(typeof syncWorkflowGeneration==='function')ctx.workflowReady=syncWorkflowGeneration(ctx);
  if(inline&&ctx.quickGenerate&&typeof wbRestoreGenerationDraft==='function')ctx.workflowReady=wbRestoreGenerationDraft(ctx);
  if(asset&&text)ctx.dialog.querySelector('h2,h3').textContent='写资产生图提示词';
  if(!inline&&!embedded)ctx.dialog.classList.add('wide-dialog');
  if(inline){if(typeof syncWorkbenchOptimizeButtons==='function')syncWorkbenchOptimizeButtons();if(typeof syncWorkbenchGenerateButtons==='function')syncWorkbenchGenerateButtons();}
  if(!conns.length&&!inline&&!embedded){ctx.form.insertAdjacentHTML('beforeend','<div class="production-no-model"><p>还没有可用的模型连接。</p><button type="button" class="button primary" data-action="production-connect">配置 AI 服务</button></div>');}
  if(typeof lockAdminControls==='function')lockAdminControls();
}
// True when nothing would be replaced; otherwise the answer to an in-app confirmation (a promise).
function confirmStoryboardReplacement(p,body){
 if(body.operation!=='split'||body.assetId||body.canvasNodeId)return true;
 const ids=body.episodeIds||[body.episodeId||p.activeEpisodeId];
 const populated=p.episodes.filter(e=>ids.includes(e.id)).some(e=>{
  const draft=e.storyboardDraft,shots=e.id===p.activeEpisodeId?p.shots:e.shots;
  return shots?.length||draft&&!draft.confirmedAt&&Boolean(draft.text?.trim()||draft.reviewText?.trim()||draft.sourceText?.trim()||draft.parts?.some(part=>part.shots?.length));
 });
 return !populated||confirmAction({title:'替换已有分镜',message:(ids.length>1?'所选分集已有分镜内容，':'本集已有分镜内容，')+'生成成功后会替换为新内容。',confirmLabel:'生成并替换'});
}
async function submitGeneration(d,ctx,options={}){
 const {p,inline}=ctx,formRevision=ctx.formRevision;
 if(ctx.ratioLoading&&d.get('kind')==='video'&&d.get('ratio')===null)d.set('ratio',await loadFormVideoRatio(ctx));
 const body=generationBody(d,options.targets?{...ctx,targets:options.targets}:ctx);
 if(!ctx.direct&&!generationContextLive(ctx))throw new Error('任务表单已关闭或内容已变更，请重新确认后提交。');
 const allowed=confirmStoryboardReplacement(p,body);
 if(allowed!==true&&!await allowed)return;
 // Opening or cancelling settings must not create an empty episode look that
 // hides an image still being generated for the shared asset.
 const asset=body.assetId&&p.assets.find(a=>a.id===body.assetId);
 if(asset&&(body.operation==='asset_prompt'||body.kind==='image'&&asset.mediaId)&&!asset.episodeLooks?.[body.episodeId]){ensureAssetVisualRecord(p,asset,body.episodeId);changed();}
 await saveNow();
 if(!ctx.direct&&(!generationContextLive(ctx)||ctx.formRevision!==formRevision))throw new Error('任务表单已关闭或内容已变更，请重新确认后提交。');
 if(ctx.beforeSubmit)ctx.beforeSubmit();
 if(options.autoExtract)body.autoExtract=true;
 const r=await api('/api/jobs',jsonOptions(body));
 if(typeof rememberWorkbenchGeneration==='function')rememberWorkbenchGeneration(p,options,body);
 const list=r.jobs||[],knownIds=new Set(jobs.map(j=>j.id));jobs.unshift(...list.filter(j=>!knownIds.has(j.id)));
 if(!ctx.direct&&!generationContextLive(ctx)){const message='上一批 '+list.length+' 个任务已保存，可在原页面查看；无需重复提交。';toast(message);throw new Error(message);}
 if(typeof productionSubmitted==='function')productionSubmitted(list,ctx);else if(!inline)render();
 if(!ctx.quiet){
  if(body.autoApplyPrompt)toast(list.length===1?'提示词生成中，完成后会写入本镜。':`正在为 ${list.length} 镜生成提示词，完成后会自动写入。`);
  else if(ctx.quickGenerate&&body.kind==='video')toast(list.length===1?'已加入生成队列。':`已将 ${list.length} 镜加入生成队列。`);
  else toast(inline&&body.kind==='text'?(body.operation==='prompt'?'已开始整理提示词，完成后保留候选，可查看中文分镜对照。':'已开始处理，完成后自动回填。'):`已保存 ${list.length} 个任务。`);
 }
 if(inline)pollWorkbench();
}
function generationBody(d,ctx=generationContext){
  const {p,targets,assetId}=ctx,op=d.get('operation');
  let parameters;try{parameters=JSON.parse(d.get('parameters')||'{}');}catch{throw new Error('附加参数不是有效 JSON，请检查引号、逗号和括号。');}
  if(!parameters||typeof parameters!=='object'||Array.isArray(parameters))throw new Error('附加参数需要 JSON 对象，例如 {}。');
  if(typeof generationWorkflowParams==='function')parameters=generationWorkflowParams(d,ctx,parameters);
  for(const k of ['model','resolution','ratio','instruction'])if(d.get(k)?.trim())parameters[k]=d.get(k).trim();
  if(d.get('kind')==='video'&&d.get('ratio')!==null)parameters.ratio=generationRatioValue(d.get('ratio'));
  if(d.get('duration'))parameters.duration=Number(d.get('duration'));
  if(d.get('assetKind'))parameters.kind=d.get('assetKind');
  if(!d.get('providerId'))throw new Error(typeof isAdmin!=='function'||isAdmin()?'先选择服务连接。':'这项生成还没设置好，请联系管理员。');
  const body={autoAdopt:['generate','prompt','blocking','asset_prompt','assets','memory','split','novel','canvas'].includes(op),kind:d.get('kind')||'text',operation:op,projectId:p.id,providerId:d.get('providerId'),workflowId:d.get('workflowId')||null,prompt:d.get('prompt')?.trim()||undefined,parameters};
  if(assetId)Object.assign(body,{assetId,episodeId:p.activeEpisodeId,shotIds:[]});
  else if(op!=='memory'){const scope=d.get('scope')||ctx.defaultScope;if(scope==='shots'&&!targets.length)throw new Error('没有选中的镜头，请改选当前集或多个分集。');if(scope==='episodes'){body.episodeIds=d.getAll('episodeIds');if(!body.episodeIds.length)throw new Error('至少选择一个分集。');}else{body.episodeId=p.activeEpisodeId;body.shotIds=(scope==='episode'?p.shots:targets).map(s=>s.id);if(['generate','blocking'].includes(op)&&!body.shotIds.length)throw new Error('请先添加或选择镜头。');}}
  if(op==='prompt'||op==='split'){const t={};if(d.get('tModel'))t.model=d.get('tModel');if(d.get('tResolution'))t.resolution=d.get('tResolution');if(d.get('tMode'))t.mode=d.get('tMode');if(d.get('tDuration'))t.duration=Number(d.get('tDuration'));Object.assign(body,{targetProviderId:d.get('targetProviderId')||undefined,targetWorkflowId:d.get('targetWorkflowId')||undefined,targetParameters:t});}
  if(op==='prompt'){
    Object.assign(body,{promptMode:d.get('promptMode')||'auto',sourcePolicy:'storyboard-faithful-v1',autoAdopt:!!ctx.quickOptimize});
    if(ctx.quickOptimize)body.autoApplyPrompt=true;
  }
  if(body.kind!=='text')body.submitDirectly=true;
  if(['prompt','blocking','split'].includes(op)&&!assetId)body.prepareRelations=true;
  if(op==='prompt')body.prepareRelations=false;
  if(op==='split')body.preparePrompts=d.get('preparePrompts')==='on';
  return body;
}

actions['preview-generation']=async()=>{
  const ctx=generationContext;if(!generationContextLive(ctx))return;
  const seq=++ctx.previewSeq,box=$('#generation-preview',ctx.dialog);
  const live=()=>generationContextLive(ctx)&&ctx.previewSeq===seq&&box.isConnected;
  box.innerHTML='<p class="hint">正在准备发送内容…</p>';
  try{
    const targets=ctx.quickGenerate&&ctx.episodeGenerate?wbVideoTargets(ctx.p,'episode').filter(s=>!wbGenerateBusy(ctx.p,s)):ctx.targets;
    if(ctx.quickGenerate&&ctx.episodeGenerate&&!targets.length){box.innerHTML='<p class="hint">当前没有可提交的未出片镜头。参数仍可修改，之后生成时沿用。</p>';return;}
    const data=new FormData(ctx.form);
    if(ctx.ratioLoading&&data.get('kind')==='video'&&data.get('ratio')===null)data.set('ratio',await loadFormVideoRatio(ctx));
    if(!live())return;
    const body=generationBody(data,{...ctx,targets});
    await saveNow();if(!live())return;
    const response=await workspaceFetch('/api/jobs/preview',jsonOptions(body));
    const r=await response.json().catch(()=>({}));if(!live())return;
    if(!response.ok){const error=new Error(r.error||(response.status===401?'登录已失效，请重新登录。':'请求预览未完成'));error.status=response.status;error.data=r;if(response.status===401&&typeof onUnauthorized==='function')onUnauthorized(error);throw error;}
    const p=ctx.p;
    const mediaJobs=(r.jobs||[]).filter(j=>!isTextCostExempt(j)),textBilled=(r.jobs||[]).length-mediaJobs.length;const totals=new Map();for(const j of mediaJobs){if(j.estimatedCost==null)continue;const unit=quoteUnit(j),key=unit==='（按连接计价单位）'?(j.request?.provider?.id||'')+unit:unit,previous=totals.get(key);totals.set(key,{unit,total:(previous?.total||0)+Number(j.estimatedCost),name:unit==='（按连接计价单位）'?j.request?.provider?.name||'':''});}const totalText=[...totals.values()].map(v=>`${v.name?v.name+' · ':''}${fmtCost(v.total)} ${v.unit}`).join(' / ')||'暂无已知报价',unknown=mediaJobs.filter(j=>j.estimatedCost==null).length;
    box.innerHTML=`<div class="preview-summary"><span>${(r.jobs||[]).length} 个任务</span><span>已知报价合计 <b>${esc(totalText)}</b></span>${unknown?`<span class="status warn">${unknown} 个报价未知</span>`:''}${textBilled?`<span>${textBilled} 个${esc(TEXT_COST_NOTE)}</span>`:''}${checkedBudgetLine(r.jobs||[],p)}</div><div class="generation-compiled">${(r.jobs||[]).map(j=>{const req=j.request||{},refs=req.references||req.compiled?.references||[];const title=generationJobTitle(p,j);return `<article><header><h3>${esc(title)}</h3><span>${isTextCostExempt(j)?esc(TEXT_COST_NOTE):esc(fmtCost(j.estimatedCost))+(j.estimatedCost==null?'':' '+esc(quoteUnit(j)))}</span>${j.budgetGate?`<span class="status warn">${gateText[j.budgetGate]||esc(j.budgetGate)}</span>`:''}</header>${j.kind==='video'?`<p class="hint">${esc(videoRequestResolution(req))}</p>`:''}${req.prompt?`<button type="button" class="text-button" data-action="copy-compiled-preview">${icon('copy',14)} 复制提交词</button><pre class="prompt-text">${esc(req.prompt)}</pre>`:''}${refs.length?`<p class="hint">${refs.map(x=>`${esc(x.type||'')} ${esc(x.slot??'')}：${esc(x.name||x.mediaId||'')}${x.role?' · '+esc(x.role):''}`).join(' / ')}</p>`:''}<details><summary>完整请求快照</summary><pre class="revision-text">${esc(JSON.stringify(req,null,2))}</pre></details></article>`;}).join('')}</div><p class="hint">预览不创建任务、不调用供应商；提交时会重新读取预算。</p>`;
  }catch(e){if(live())box.innerHTML=`<p class="inline-error" role="alert">${esc(e.message)}</p>`;}
};
// Budgets are not part of the staff workflow; a limit set before still shows where it applies.
function budgetLine(p){if(p.budget==null)return '';return `<span>预算 ${fmtCost(p.spent||0)} / ${fmtCost(p.budget)}${p.spentUnknown?` · ${p.spentUnknown} 次未知报价`:''}</span>`;}
function checkedBudgetLine(list,p){
  const snapshots=new Map();
  for(const job of list)if(job.budgetSnapshot&&!snapshots.has(job.projectId))snapshots.set(job.projectId,job.budgetSnapshot);
  if(!snapshots.size)return budgetLine(p);
  return [...snapshots].map(([id,s])=>`<span>${esc(state.projects.find(x=>x.id===id)?.name||'项目')} · 核对时${budgetLine(s)}${s.reserved?' · 已排队预留 '+fmtCost(s.reserved):''}</span>`).join('');
}
document.addEventListener('change',e=>{
  const f=e.target.form;if(!f||!f.closest('#dialog,#wb-generation,#production-generation'))return;
  if(e.target.name==='providerId'){const summary=f.querySelector('.production-model-choice summary strong');if(summary)summary.textContent=serviceConfig.connections.find(c=>c.id===e.target.value)?.name||'选择模型连接';}
  if(e.target.name==='operation'){const route=f.querySelector('.target-route');if(route)route.hidden=!['prompt','split'].includes(e.target.value);}
  if(e.target.name==='scope'||e.target.name==='operation')syncGenerationScope(f);
  if(['providerId','workflowId','kind'].includes(e.target.name)&&generationContext?.form===f&&typeof syncWorkflowGeneration==='function'){
   const ctx=generationContext,restoreDraft=typeof wbPrepareGenerationRouteChange==='function'&&wbPrepareGenerationRouteChange(ctx);
   ctx.workflowReady=syncWorkflowGeneration(ctx);
   if(restoreDraft)ctx.workflowReady=wbRestoreGenerationDraft(ctx);
  }
});
for(const event of ['input','change'])document.addEventListener(event,e=>{if(e.target.form)invalidateGenerationPreview(e.target.form);});

Object.assign(jobLabels,{needs_confirm:'未提交',checking:'正在检查结果'});
const listText=v=>Array.isArray(v)?v.join('\n'):(v||'');
const renderAfterFeatures=render;
render=function(){
  renderAfterFeatures();if(!state)return;const p=project(),s=currentShot();
  if(page==='script'){const side=$('[data-story-memory]');side?.insertAdjacentHTML('beforeend',`<div class="memory-card ${p.storyMemoryStale?'stale':''}"><div class="section-title mini"><h3>人物关系与前情</h3>${p.storyMemoryStale?'<span class="status warn">需复核</span>':p.storyMemory?'<span class="status good">已整理</span>':''}</div><p class="hint">记录人物关系、伏笔和连续性，后续写作会带上它。</p><textarea data-field="storyMemory" data-scope="project" rows="7" placeholder="可手写，也可由文字模型整理全部分集">${esc(p.storyMemory||'')}</textarea><div class="inline-actions"><button class="button subtle small" data-action="text-op" data-op="memory">${icon('script',14)} 自动整理</button>${p.storyMemoryVersions?.length?`<button class="text-button" data-action="memory-history">历史 ${p.storyMemoryVersions.length}</button>`:''}</div></div>`);}
  if(page==='tasks'){document.querySelectorAll('.job-card').forEach(card=>{const id=card.querySelector('[data-action="job-detail"]')?.dataset.id,j=jobs.find(x=>x.id===id);if(!j)return;card.querySelector('.job-summary')?.insertAdjacentHTML('afterend',mediaUsageDetail(j));const cost=card.querySelector('.job-summary span');if(cost&&('estimatedCost' in j||isTextCostExempt(j)))cost.textContent=costLabel(j)+(j.budgetGate&&j.budgetGate!=='unknown_price'?' · '+(gateText[j.budgetGate]||j.budgetGate):'');});}
};

function renderPromptExtras(s){
  const params=s.promptParams,issues=(s.issues||[]).filter(i=>i.source==='prompt'&&!i.resolved),plan=s.splitPlan;
  if(!params&&!issues.length&&!plan?.length)return '';
  return `<div class="field-group"><div class="field-group-title">写词结果说明</div>${params?`<pre class="prompt-text small">${esc(typeof params==='string'?params:JSON.stringify(params,null,2))}</pre>`:''}${issues.length?`<ul class="issue-list">${issues.map(i=>`<li>${icon('help',13)} ${esc(i.text)}</li>`).join('')}</ul>`:''}${plan?.length?`<div class="split-plan">${plan.map((x,i)=>`<div><b>段 ${i+1} · ${esc(x.duration??'')}s</b><span>${esc((x.actions||[]).join(' / '))}</span></div>`).join('')}</div><p class="hint">拆段只是建议，不会自动拆镜。</p>`:''}</div>`;
}
actions['text-op']=el=>openGeneration({operation:el.dataset.op,current:el.dataset.current,assetKind:el.dataset.assetKind});
actions['memory-history']=()=>{const p=project();openDialog('故事记忆历史',(p.storyMemoryVersions||[]).map((v,i)=>`<article class="history-item"><header><strong>版本 ${(p.storyMemoryVersions.length-i)}</strong><small>${v.createdAt?new Date(v.createdAt).toLocaleString('zh-CN'):''}${v.stale?' · 生成期间来源已变化':''}</small><button type="button" class="text-button" data-action="memory-restore" data-index="${i}">恢复到当前</button></header><pre class="revision-text">${esc(v.text||v.memory||'')}</pre></article>`).join('')||'<p class="empty">暂无历史。</p>',null,()=>{});$('#dialog').classList.add('wide-dialog');};
actions['memory-restore']=el=>{const p=project(),v=p.storyMemoryVersions[Number(el.dataset.index)];p.storyMemory=v.text||v.memory||'';p.storyMemoryStale=false;changed();$('#dialog').close();render();toast('已恢复到当前故事记忆。');};
let importContext=null;
const activeImport=ctx=>ctx&&importContext===ctx&&ctx.dialog.open&&ctx.area.isConnected;
const importFileTypes='.docx,.xlsx,.xls,.pdf,.txt,.md,.csv,.tsv,.json,.doc';
const importFormat=(ctx,text)=>ctx.fileFormat||'auto';
const importMetadataFields=[['name','项目名称'],['ratio','画幅'],['style','视觉方向']];
function updateImportSubmit(ctx){
  const missing=importMetadataFields.filter(([key])=>!ctx.metaInputs[key].value.trim()).map(([,label])=>label);
  const ratio=ctx.metaInputs.ratio.value.trim(),parts=ratio.match(/^(\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)$/);
  const invalidRatio=ratio&&(!parts||Number(parts[1])<=0||Number(parts[2])<=0);
  ctx.submit.disabled=(ctx.episodeMode==='split'&&(!(ctx.episodeChoices||[]).length||ctx.episodeChoices.some(x=>!x.name.trim())))||ctx.readyText!==ctx.area.value||!ctx.readyText||ctx.loading||ctx.submitting||missing.length>0||!!invalidRatio;
  ctx.metaStatus.textContent=missing.length?'请补充：'+missing.join('、'):invalidRatio?'画幅请填写明确比例，例如16:9、9:16或1:1。':'已自动准备好项目设置，可直接导入，也可以展开修改。';
}
function applyImportMetadata(ctx,metadata={}){
  for(const [key] of importMetadataFields){
    if(ctx.manualMetadata.has(key))continue;
    const field=metadata[key]||{},p=ctx.project||{},automatic=p.projectMetadataAuto;
    const kept=p[key]&&(!automatic||!(key in automatic));
    ctx.metaInputs[key].value=kept?p[key]:field.value||p[key]||({name:'未命名故事',ratio:'16:9',style:'电影写实'})[key];
    ctx.metaHints[key].textContent=kept?'保留当前项目设置，可修改。':field.value?(field.status==='default'?'默认 · ':'自动识别 · ')+field.source:'默认设置，可随时修改。';
  }
  updateImportSubmit(ctx);
}
function resetImportMetadata(ctx){
  ctx.manualMetadata.clear();applyImportMetadata(ctx);
}
function invalidateImport(ctx,message){
  message??=ctx.kind==='storyboard'?'内容已读取，准备导入…':'内容已修改，正在更新预览…';
  clearTimeout(ctx.previewTimer);ctx.previewRequest++;ctx.readyText=null;ctx.submit.disabled=true;ctx.submit.textContent=ctx.kind==='script'?'更新本集剧本':'导入分镜脚本';
  ctx.box.textContent=message;
}
function showImportSection(ctx){
  const section=ctx.file?.sections[Number(ctx.section.value)||0];if(!section)return;
  const table=ctx.kind==='storyboard'&&section.storyboardText!==undefined;
  ctx.area.value=table?section.storyboardText:section.text;
  ctx.fileText=ctx.area.value;ctx.filename=ctx.file.filename;ctx.fileFormat=table?section.storyboardFormat:'auto';
  // A file read into the dialog is lost on close like typed text, so closing asks first.
  if(typeof markDialogEdited==='function')markDialogEdited(ctx.area);
  invalidateImport(ctx,'正在解析所选内容…');
  if(ctx.source)ctx.source.open=false;
  $('#import-file-name').textContent='已读取：'+ctx.filename+(ctx.file.sections.length>1?' · '+section.name:'');
}
actions['script-import']=()=>actions['import-preview']({dataset:{kind:'script'}});
actions['import-preview']=el=>{
  const p=project(),kind=el?.dataset?.kind==='script'?'script':'storyboard',isScript=kind==='script';
  const ctx={kind,projectId:p.id,episodeId:p.activeEpisodeId,project:p,filename:'',fileText:null,previewRequest:0,fileRequest:0,loading:false,manualMetadata:new Set()};
  importContext=ctx;
  openDialog(isScript?'导入剧本文件':'导入已有分镜',`<div class="import-destination"><strong>${esc(p.name)} · ${esc(p.episode||'')}</strong><p>${isScript?'识别原文中的分集结构，预览后建立或更新分集，旧稿和已有镜头保留。':'先导入到页面右侧，再编辑分镜脚本、调整划分并确认。'}</p></div><p class="hint">${isScript?'明确分集标题会自动识别；单条广告保持一集，章节可选择是否拆分。':'导入后留在当前页，确认镜头后再接着做；不经过小说改编。'}</p><div class="import-file-row"><button type="button" class="button subtle" data-action="import-file">${icon('upload',14)} 选择文件</button><span class="hint">也可以在下方粘贴内容 · 本地读取，无模型费用</span></div><p class="hint">支持 Word（DOCX）、Excel（XLSX/XLS）、文字型 PDF、TXT/Markdown、JSON/CSV/TSV，单文件不超过 16MB。</p><p class="hint" id="import-file-name"></p><label class="field" id="import-section-field" hidden><span>选择导入内容 · 本次只导入这一项</span><select name="importSection" id="import-section"></select></label><p class="hint" id="import-file-warnings"></p><details class="import-metadata"><summary>项目设置 · 已自动填写，可修改</summary><p class="hint">根据剧本整理，缺少的信息先用默认设置；手动设置会保留。</p><div class="import-metadata-grid">${importMetadataFields.map(([key,label])=>`<label class="field"><span>${label}</span><${key==='style'?'textarea rows="2"':'input'} id="import-meta-${key}" name="project-${key}" aria-label="${label}" aria-describedby="import-meta-hint-${key}" data-import-metadata="${key}" required maxlength="${key==='name'?200:key==='ratio'?40:500}" placeholder="${key==='name'?'填写新项目名称':key==='ratio'?'例如 16:9 或 9:16':'例如 写实电影、水墨动画'}">${key==='style'?'</textarea>':''}<small id="import-meta-hint-${key}">等待读取文件</small></label>`).join('')}</div><p class="hint" id="import-metadata-status" aria-live="polite"></p></details>${isScript?'':'<details id="import-source"><summary>或粘贴分镜脚本</summary>'}<label class="field"><span>${isScript?'剧本内容 · 可直接修改':'分镜脚本 · 导入后在右侧编辑'}</span><textarea name="text" id="import-text" rows="${isScript?8:5}" required placeholder="${isScript?'选择文件，或粘贴本集剧本。':'选择分镜表，或粘贴已有分镜。纯文本可用独立一行的 - 或 --- 分隔镜头；没有分隔线时按空行或镜号识别。'}"></textarea></label>${isScript?'':'</details>'}<button type="button" class="button subtle small" data-action="import-check" ${isScript?'':'hidden'}>更新预览</button><div id="import-result" aria-live="polite"></div>`,isScript?'更新本集剧本':'导入分镜脚本',async d=>{
    if(ctx.imported)throw new Error('本次已导入，请重新加载页面查看。');
    if(ctx.submitting)throw new Error('正在导入，请勿重复提交。');
    if(ctx.loading)throw new Error('正在读取文件，请稍候再导入。');
    if(!activeImport(ctx))throw new Error('请重新打开导入。');
    const text=d.get('text');
    if(ctx.readyText!==text)throw new Error(ctx.kind==='script'?'请等待预览完成，或点击“更新预览”后再导入。':'请等待读取完成后再导入。');
    const filename=ctx.filename&&text===ctx.fileText?ctx.filename:undefined;
    const description=filename&&ctx.file?.suggestedMetadata?.description;
    const documentDescription=description?.source==='剧本简介'?description.value:undefined;
    const projectMetadata=Object.fromEntries(importMetadataFields.map(([key])=>[key,ctx.metaInputs[key].value.trim()]));
    const missing=importMetadataFields.filter(([key])=>!projectMetadata[key]).map(([,label])=>label);
    if(missing.length)throw new Error('请手动设置：'+missing.join('、')+'。');
    for(const el of Object.values(ctx.metaInputs))el.readOnly=true;
    ctx.submitting=true;ctx.area.readOnly=true;ctx.section.disabled=true;
    try{
      await saveNow();if(!activeImport(ctx))return;
      const r=await api('/api/import',jsonOptions({kind:ctx.kind,stage:ctx.kind==='storyboard'?'draft':undefined,text,projectId:ctx.projectId,episodeId:ctx.episodeId,revision,filename,projectMetadata,documentDescription,manualMetadata:[...ctx.manualMetadata],format:importFormat(ctx,text),...(ctx.kind==='script'?{episodeMode:ctx.episodeMode||'single',episodeChoices:ctx.episodeMode==='split'?ctx.episodeChoices:undefined,sourceId:ctx.sourceId}:{} )}));
      ctx.imported=true;importContext=null;
      try{await reloadWorkspace();}catch(e){throw new Error('已导入，但刷新工作区失败，请重新加载页面。');}
      const target=state.projects.find(p=>p.id===(r.projectId||ctx.projectId));
      if(target){state.activeProjectId=target.id;if(target.activeEpisodeId!==(r.episodeId||ctx.episodeId))switchEpisode(r.episodeId||ctx.episodeId);}
      filter='all';selectedShots.clear();candidateId=undefined;
      navigate('script');
      toast(ctx.kind==='script'?(r.message||'本集剧本已更新，旧正文已保存到剧本版本。'):'分镜脚本已导入右侧，可继续修改和确认。');
    }finally{ctx.submitting=false;ctx.area.readOnly=false;ctx.section.disabled=false;for(const el of Object.values(ctx.metaInputs))el.readOnly=false;}
  });
  ctx.dialog=$('#dialog');ctx.area=$('#import-text');ctx.box=$('#import-result');ctx.section=$('#import-section');ctx.submit=$('[type="submit"]',ctx.dialog);ctx.source=$('#import-source',ctx.dialog);
  ctx.metaInputs=Object.fromEntries(importMetadataFields.map(([key])=>[key,$('#import-meta-'+key,ctx.dialog)]));
  ctx.metaHints=Object.fromEntries(importMetadataFields.map(([key])=>[key,$('#import-meta-hint-'+key,ctx.dialog)]));
  ctx.metaStatus=$('#import-metadata-status',ctx.dialog);resetImportMetadata(ctx);
  invalidateImport(ctx,isScript?'选择文件后自动预览，确认内容后再导入。':'选择文件并导入，分镜内容会显示在页面右侧。');
  ctx.section.onchange=async()=>{if(ctx.submitting)return;ctx.fileRequest++;ctx.loading=false;showImportSection(ctx);await actions['import-check']();};
  ctx.dialog.classList.add('wide-dialog');
  $('form',ctx.dialog).addEventListener('input',e=>{
    if(ctx.submitting)return;
    const metadataKey=e.target.dataset?.importMetadata;
    if(metadataKey){ctx.manualMetadata.add(metadataKey);ctx.metaHints[metadataKey].textContent=e.target.value.trim()?'手动设置，将随导入保存。':'请手动设置。';updateImportSubmit(ctx);return;}
    if(e.target!==ctx.area)return;
    ctx.fileRequest++;ctx.loading=false;invalidateImport(ctx);
    $('.dialog-error',ctx.dialog).hidden=true;
    $('#import-file-name').textContent=ctx.filename?(ctx.area.value===ctx.fileText?'已读取：'+ctx.filename:'内容已修改，将按当前文本导入。'):'';
    clearTimeout(ctx.previewTimer);ctx.previewTimer=setTimeout(()=>{if(activeImport(ctx))actions['import-check']();},350);
  });
};
actions['import-file']=()=>{
  const ctx=importContext;if(!activeImport(ctx)||ctx.submitting)return;
  pickFile(importFileTypes,async f=>{
    if(!activeImport(ctx)||ctx.submitting)return;
    const request=++ctx.fileRequest;
    const current=()=>activeImport(ctx)&&ctx.fileRequest===request;
    if(!current())return;
    ctx.loading=true;ctx.sourceId=undefined;ctx.structureText=null;resetImportMetadata(ctx);invalidateImport(ctx,'正在读取 '+f.name+'…');
    try{
      if(f.size>16*1024*1024)throw new Error('剧本文件请控制在 16MB 内。');
      const result=await api('/api/import/file?name='+encodeURIComponent(f.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:f});
      if(!current())return;
      ctx.file=result;
      ctx.section.innerHTML=result.sections.map((s,i)=>`<option value="${i}" ${ctx.kind==='storyboard'&&s.scriptOnly?'disabled':''}>${esc(s.name)}${ctx.kind==='storyboard'?(s.scriptOnly?' · 仅剧本导入':s.storyboardTable?' · '+s.storyboardTable.count+' 个分镜':' · 文本表'):''}</option>`).join('');
      let recommended=ctx.kind==='storyboard'?result.sections.findIndex(s=>s.storyboardTable):0;
      if(recommended<0)recommended=result.sections.findIndex(s=>!s.scriptOnly);
      ctx.section.value=String(Math.max(0,recommended));$('#import-section-field').hidden=result.sections.length<2;
      $('#import-file-warnings').textContent=(result.warnings||[]).join(' ');
      $('.dialog-error',ctx.dialog).hidden=true;showImportSection(ctx);
      ctx.loading=false;await actions['import-check']();
    }catch(e){if(current())ctx.box.innerHTML=`<p class="inline-error" role="alert">${esc(e.message)}${ctx.area.value?' 下方仍是上次内容，本次未导入。':''}</p>`;}
    finally{if(current())ctx.loading=false;}
  });
};
function storyboardPreviewMarkup(r){
      const shots=r.shots||[],labels={title:'镜头名称',action:'画面与动作',dialogue:'台词 / 口播',duration:'时长',notes:'备注',framing:'机位',source:'来源',opening:'开场',ending:'结束'};
      if(!shots.length)throw new Error('没有识别出分镜，请核对内容。');
      let body=`<p class="inline-ok">${icon('check',13)} 请核对 ${shots.length} 个分镜 · 合计 ${Number(shots.reduce((n,s)=>n+s.duration,0).toFixed(2))} 秒</p>`;
      body+='<p class="hint">修改上方分镜脚本后会更新这里的划分；确认后进入「分镜出片」。</p>';
      if(r.defaultDurationCount)body+=`<p class="hint">${r.defaultDurationCount} 镜未填写时长，暂按每镜 6 秒，可在工作台修改。</p>`;
      if(r.separation==='delimiter')body+='<p class="hint">已按独立一行的分隔线识别镜头；每镜内部的空行保留。</p>';
      if(r.table)body+=`<p class="hint">表头位于第 ${r.table.headerRow} 行。${r.table.columns.filter(c=>c.field).map(c=>esc(c.label)+' → '+esc(labels[c.field]||c.field)).join('；')}。其他文字列保留在镜头来源中。</p>`;
      body+=`<div class="import-shot-preview">${shots.map((s,i)=>`<details open><summary><strong><b class="import-shot-number">${String(i+1).padStart(2,'0')}</b>${esc(s.title||'镜头 '+(i+1))}</strong><span>${esc(s.duration)} 秒</span></summary><dl><dt>画面与动作</dt><dd>${esc(s.action||'未提供')}</dd><dt>台词 / 口播</dt><dd>${esc(s.dialogue||'未提供')}</dd>${[['framing','机位与运镜'],['opening','开场'],['ending','结束'],['sound','声音'],['prompt','已有视频提示词'],['notes','备注']].filter(([key])=>s[key]&&(key!=='prompt'||s.promptOrigin!=='draft')).map(([key,label])=>`<dt>${label}</dt><dd>${esc(s[key])}</dd>`).join('')}</dl>${(s.issues||[]).map(issue=>`<p class="hint">${esc(issue.text||issue.message||'')}</p>`).join('')}</details>`).join('')}</div>`;
  return body;
}
let storyboardDraftView=null,storyboardStaging=false;
const storyboardStageErrors=new Map();
const storyboardDrafts=(e=episodeOwner())=>[e?.storyboardDraft,...(e?.storyboardImportHistory||[])].filter(Boolean);
const storyboardEpisodeJob=j=>j?.operation==='split'&&!j.assetId&&!j.canvasNodeId;
const storyboardPendingDraft=j=>{const p=state.projects.find(p=>p.id===j.projectId),e=p?.episodes.find(e=>e.id===j.episodeId);return storyboardEpisodeJob(j)?storyboardDrafts(e).find(d=>d.sourceJobId===j.id&&!d.confirmedAt):null;};
const storyboardGeneratedJobs=(p=project())=>jobs.filter(j=>j.projectId===p.id&&j.episodeId===p.activeEpisodeId&&storyboardEpisodeJob(j)).sort((a,b)=>String(b.createdAt||'').localeCompare(String(a.createdAt||'')));
const storyboardDraftStamp=d=>d?.parts?JSON.stringify([d.parts,d.sourceText,d.reviewText]):d?.text;
const storyboardDraftPayload=d=>d.parts?{...(d.sourceJobId?{sourceJobId:d.sourceJobId}:{sourcePlanId:d.sourcePlanId}),draftId:d.id,parts:d.parts,...(d.sourceText!==undefined?{sourceText:d.sourceText}:{}),...(d.reviewText!==undefined?{reviewText:d.reviewText}:{})}:{text:d.text,format:d.format};
const storyboardResultError=j=>j.autoAdoptError||j.applyError||jobValidationMessage(j)||(typeof productionErrors!=='undefined'&&productionErrors.get(j.id))||'';
function renderStoryboardSources(p){
 const list=storyboardGeneratedJobs(p);
 const status=list.filter(j=>!j.applied&&!j.discarded&&!j.supersededBy&&(j.status!=='cancelled'||j.partial)&&(j.status!=='done'||!storyboardPendingDraft(j)||storyboardStageErrors.has(j.id)||storyboardResultError(j))).map(j=>`<div class="storyboard-result-status" data-view-key="storyboard-job:${esc(j.id)}">${j.status==='queued'?'':`<strong>${esc(productionProgress(j))}</strong>`}${jobRunningStatus(j.status)?jobProgressMarkup(j):''}${storyboardStageErrors.has(j.id)||storyboardResultError(j)?`<p class="inline-error" role="alert" data-feedback-retain>${esc(storyboardStageErrors.get(j.id)||storyboardResultError(j))}</p>`:''}${j.status==='done'?(storyboardResultError(j)||storyboardStageErrors.has(j.id)?`<button class="text-button" data-action="storyboard-open-result" data-id="${esc(j.id)}">编辑分镜</button>`:j.autoAdopt&&!storyboardPendingDraft(j)?'':`<button class="text-button" data-action="production-apply" data-id="${esc(j.id)}">保存分镜</button>`):`${j.error?`<p class="inline-error">${esc(jobPlainError(j))}</p>`:''}${!jobRunningStatus(j.status)&&j.partial?`<button class="text-button" data-action="storyboard-open-result" data-id="${esc(j.id)}">核对已收到的分镜</button>`:''}${jobRecoveryActions(j)}`}</div>`).join('');
 return status;
}
const storyboardContentFields=['title','duration','scene','cast','propsText','staging','visualStyle','action','dialogue','framing','opening','ending','sound','performance','emotion','proseNotes'];
function storyboardContent(s){const value=Object.fromEntries(storyboardContentFields.filter(k=>s[k]!==undefined).map(k=>[k,s[k]]));if(s.internalShots?.length)value.internalShots=s.internalShots.map(storyboardContent);return value;}
function storyboardOriginalText(s){return s.storyboardText&&JSON.stringify(s.storyboardContent)===JSON.stringify(storyboardContent(s))?s.storyboardText:null;}
function storyboardCameraContext(lines,row,s,original=''){
 for(const [label,key] of [['场景','scene'],['人物','cast'],['物品','propsText'],['站位','staging'],['风格','visualStyle']])if(row[key]&&row[key]!==s[key]&&!original.includes(label+'：'+row[key])&&!original.includes(label+':'+row[key]))lines.push(label+'：'+row[key]);
}
function storyboardFreeNotes(text,group=false){
 text=text.replace(/^【([^\n【】]+?)[｜|]\s*\d+(?:\.\d+)?\s*秒】[ \t]*$/gm,'').replace(/^【[^\n【】]*?[，,·\s]*约?\s*\d+(?:\.\d+)?\s*秒[：:][\s\S]*?】[ \t]*(?=\n|$)/gm,'').replace(/【配音指令[：:][\s\S]*?】[ \t]*(?=\n|$)/g,'');
 const labels=group?['场景','人物',/^物品[：:]/m.test(text)?'物品':'道具','站位','风格']:['场景','人物','物品','道具','站位','风格','情绪','起始','落点','音效'];
 for(const label of labels)text=text.replace(new RegExp('^'+label+String.raw`[：:][ \t]*([^\n]*(?:\n(?![^\n：:]{1,16}[：:]|【|[（(]no\b|@|---)[^\n]+)*)`,group?'m':'gm'),'');
 return text.trim();
}
function storyboardProseNotes(s,group=false){
 if(s.proseNotes!==undefined)return s.proseNotes;
 const text=s.storyboardText||'',at=text.search(/^【[^\n【】]*?[，,·\s]*约?\s*\d+(?:\.\d+)?\s*秒[：:]/m);
 return group&&at>=0?[storyboardFreeNotes(text.slice(0,at),true),...(text.match(/^[（(]no\b[^\n]*[)）][ \t]*$/gim)||[])].filter(Boolean).join('\n'):storyboardFreeNotes(text);
}
function storyboardWithoutCommonNotes(text,common){const lines=new Set(common.split('\n').map(s=>s.trim()));return common?text.split('\n').filter(s=>!lines.has(s.trim())).join('\n').trim():text;}
function storyboardPlainText(parts){
 return parts.flatMap(part=>part.shots).map((s,index)=>{
  const original=storyboardOriginalText(s);if(original)return original;
  const rows=s.internalShots?.length?s.internalShots:[s],duration=rows.reduce((n,r)=>n+(r.duration||6),0);
  const lines=[`【分镜${String(index+1).padStart(2,'0')} · ${(s.title||'未命名分镜').replace(/\n/g,' ')}｜${duration}秒】`];
  for(const [label,key] of [['场景','scene'],['人物','cast'],['物品','propsText'],['站位','staging'],['风格','visualStyle']])if(s[key])lines.push(label+'：'+s[key]);
  const commonNotes=storyboardProseNotes(s,true);if(commonNotes)lines.push(commonNotes);
  for(const row of rows){
   lines.push('');const original=storyboardOriginalText(row);if(original){lines.push(storyboardWithoutCommonNotes(original,commonNotes));storyboardCameraContext(lines,row,s,original);continue;}
   lines.push(`【${row.framing||'画面'}，约${row.duration||6}秒：${row.action||''}】`);
   const directions=row.performance?row.performance.split('\n'):[],turns=row.dialogue?row.dialogue.split('\n'):[];
   for(let i=0;i<Math.max(directions.length,turns.length);i++){
    const turn=turns[i]||'',n=turn.indexOf('：'),speaker=n<0?'':turn.slice(0,n);let direction=(directions[i]||speaker).split(/[｜|]\s*对白[：:]/)[0];
    if(n>=0&&direction&&direction.split(/[｜|]/)[0].trim()!==speaker.trim())direction=[speaker,...direction.split(/[｜|]/).slice(1).filter(s=>!/^\s*VoiceID\s*[：:]/i.test(s))].join('｜');
    lines.push('【配音指令：'+(direction?direction+'｜':'')+'对白：'+(n<0?turn:turn.slice(n+1))+'】');
   }
   if(row.emotion)lines.push('情绪：'+row.emotion);
   if(row.sound)lines.push('音效：'+row.sound);
   storyboardCameraContext(lines,row,s);
   const notes=storyboardWithoutCommonNotes(storyboardProseNotes(row),commonNotes);if(notes)lines.push(notes);
  }
  return lines.join('\n');
 }).join('\n\n@\n\n');
}
function renderGeneratedStoryboard(draft){
 const raw=draft.sourceText!==undefined,issues=(draft.parts||[]).flatMap(p=>p.shots.flatMap(s=>(s.issues||[]).filter(i=>!i.resolved).map(i=>s.title+'：'+i.text)));
 return `<label class="field"><span>分镜脚本</span><textarea data-storyboard-draft data-view-key="storyboard-text:${esc(draft.id)}" rows="18" aria-label="${raw?'收到的分镜正文':'分镜脚本'}">${esc(raw?draft.sourceText:draft.reviewText??storyboardPlainText(draft.parts))}</textarea></label>${issues.length?`<details class="storyboard-text-notes"><summary>分镜提示 · ${issues.length}</summary>${issues.map(t=>`<p class="hint">${esc(t)}</p>`).join('')}</details>`:''}`;
}
function renderStoryboardDraft(p){
 const draft=episodeOwner(p)?.storyboardDraft;
 if(!draft||draft.confirmedAt||draft.sourceJobId&&jobs.find(j=>j.id===draft.sourceJobId)?.applied)return '';
 if(typeof queueMicrotask==='function')queueMicrotask(bindStoryboardDraft);
 return `<section class="storyboard-draft" id="storyboard-draft" data-view-key="storyboard-draft:${esc(draft.id)}"><div class="episode-writing-heading"><strong>分镜脚本</strong><span>${draft.sourcePlanId?'正文编辑':draft.sourceJobId?'AI 已生成':'已导入'} · 修改后自动保存</span></div><p class="hint storyboard-separator-help">按完整分镜正文编辑，配音指令、语气和情绪会一起保存。每组以【分镜编号｜秒数】开头，组间用独立一行 <code>@</code> 分隔。</p>${draft.parts?renderGeneratedStoryboard(draft):`<label class="field"><span>分镜脚本</span><textarea data-storyboard-draft data-view-key="storyboard-text:${esc(draft.id)}" rows="18" aria-label="已导入的分镜脚本">${esc(draft.text)}</textarea></label>`}<div data-storyboard-preview aria-live="polite" data-feedback-retain><p class="hint">正在核对分镜…</p></div><div class="storyboard-draft-actions"><button class="button subtle small" type="button" data-storyboard-refresh>重新核对</button><button class="button primary" type="button" data-storyboard-confirm disabled>确认镜头，去角色和场景</button></div></section>`;
}
actions['edit-storyboard-prose']=async()=>{
 if(storyboardStaging)return;storyboardStaging=true;let release;
 try{
  const p=project(),e=episodeOwner(p);await saveNow();const baseline=clone(state);
  wbMutation=new Promise(resolve=>release=resolve);
  await api('/api/import',jsonOptions({kind:'storyboard',stage:'plan',projectId:p.id,episodeId:e.id,sourcePlanId:e.activePlanId||e.id+'-plan',revision}));
  const r=await api('/api/state');revision=r.revision;media=r.media;acceptWorkbenchSave(baseline,r.state);refreshStoryboardWorkspace(true);
 }finally{if(release){wbMutation=null;release();}storyboardStaging=false;}
};
function storyboardDraftLive(ctx){
 return storyboardDraftView===ctx&&ctx.panel.isConnected&&storyboardDraftCurrent(ctx);
}
function storyboardDraftCurrent(ctx){
 return page==='script'&&project()?.id===ctx.projectId&&project().activeEpisodeId===ctx.episodeId&&episodeOwner()?.storyboardDraft?.id===ctx.draftId;
}
function storyboardDraftChanged(ctx){
 changed();ctx.readyText=null;ctx.seq++;ctx.submit.disabled=true;
 ctx.box.innerHTML='<p class="hint">内容已修改，正在核对…</p>';
 clearTimeout(ctx.timer);ctx.timer=setTimeout(()=>previewStoryboardDraft(ctx),350);
}
function bindStoryboardDraft(){
 const panel=$('#storyboard-draft'),p=project(),draft=episodeOwner(p)?.storyboardDraft;
 if(!panel||!draft||draft.confirmedAt||storyboardDraftView?.panel===panel)return;
 const ctx=storyboardDraftView={panel,projectId:p.id,episodeId:p.activeEpisodeId,draftId:draft.id,seq:0,readyText:null,busy:false,
   area:$('[data-storyboard-draft]',panel),box:$('[data-storyboard-preview]',panel),submit:$('[data-storyboard-confirm]',panel)};
 const textKey=draft.parts?(draft.sourceText!==undefined?'sourceText':'reviewText'):'text';
 ctx.area.oninput=()=>{if(!storyboardDraftLive(ctx)||ctx.busy)return;episodeOwner().storyboardDraft[textKey]=ctx.area.value;storyboardDraftChanged(ctx);};
 $('[data-storyboard-refresh]',panel).onclick=()=>previewStoryboardDraft(ctx);ctx.submit.onclick=()=>confirmStoryboardDraft(ctx);previewStoryboardDraft(ctx);
}
async function previewStoryboardDraft(ctx){
 if(!storyboardDraftLive(ctx)||ctx.busy)return;
 clearTimeout(ctx.timer);const draft=episodeOwner().storyboardDraft,text=storyboardDraftStamp(draft),seq=++ctx.seq;ctx.readyText=null;ctx.submit.disabled=true;
 const live=()=>storyboardDraftLive(ctx)&&seq===ctx.seq&&storyboardDraftStamp(episodeOwner().storyboardDraft)===text;
 if(!draft.sourceJobId&&!text.trim()){ctx.box.innerHTML='<p class="hint">填写分镜脚本后再确认。</p>';return;}
 try{
  await saveNow();if(!live())return;
  const r=await api('/api/import/preview',jsonOptions({kind:'storyboard',allowWarnings:true,projectId:ctx.projectId,episodeId:ctx.episodeId,...storyboardDraftPayload(episodeOwner().storyboardDraft)}));
  if(!live())return;
  if(r.proseText&&r.parts&&draft.reviewText!==r.proseText){
   const before={parts:draft.parts,reviewText:draft.reviewText};draft.parts=r.parts;draft.legacyReviewText=draft.reviewText;draft.reviewText=r.proseText;changed();
   try{await saveNow();}catch(e){if(storyboardDraftLive(ctx)&&seq===ctx.seq&&draft.reviewText===r.proseText){Object.assign(draft,before);changed();}throw e;}
   if(storyboardDraftLive(ctx))refreshStoryboardWorkspace(true);return;
  }
  if(draft.sourceJobId&&draft.sourceText!==undefined&&r.parts){
   const unconverted=clone(draft);
   draft.parts=r.parts;draft.recoveredText=draft.sourceText;delete draft.sourceText;delete draft.parseError;
   changed();
   try{await saveNow();}catch(e){
    if(storyboardDraftLive(ctx)&&seq===ctx.seq){
     const current=episodeOwner().storyboardDraft;
     if(current.sourceText===undefined&&current.recoveredText===unconverted.sourceText&&JSON.stringify(current.parts)===JSON.stringify(r.parts)){
      for(const key of ['parts','sourceText','recoveredText','parseError']){if(key in unconverted)current[key]=unconverted[key];else delete current[key];}
      changed();
     }
    }
    throw e;
   }
   if(storyboardDraftLive(ctx))refreshStoryboardWorkspace(true);return;
  }
  ctx.box.innerHTML=draft.parts?`<p class="inline-ok">已核对 ${r.shots.length} 个分镜 · ${r.shots.reduce((n,s)=>n+(s.internalShots?.length||1),0)} 个画面 · ${Number(r.shots.filter(s=>s.shotType!=='insert').reduce((n,s)=>n+s.duration,0).toFixed(2))} 秒</p><p class="hint">保存为新方案，原分镜与候选保留。</p>`:`<p class="inline-ok">已核对 ${r.shots.length} 个分镜 · ${Number(r.shots.reduce((n,s)=>n+s.duration,0).toFixed(2))} 秒</p>${r.defaultDurationCount?`<p class="hint">${r.defaultDurationCount} 镜未填时长，暂按每镜 6 秒。</p>`:''}`;
  if(r.warnings?.length)ctx.box.innerHTML=`${r.warnings.map(message=>`<p class="inline-error">${esc(message)}</p>`).join('')}<p class="hint">可以先确认这 ${r.shots.length} 个镜头，之后在分镜出片里接着改。</p>`;
  ctx.readyText=text;ctx.submit.disabled=false;ctx.submit.textContent=`确认这 ${r.shots.length} 个镜头，去角色和场景`;
 }catch(e){if(live())ctx.box.innerHTML=`<p class="inline-error" role="alert">${esc(e.message)}</p><p class="hint">内容已保留，可在上方修改后重新确认。</p>`;}
}
async function confirmStoryboardDraft(ctx){
 if(!storyboardDraftLive(ctx)||ctx.busy||storyboardStaging||ctx.readyText!==storyboardDraftStamp(episodeOwner().storyboardDraft))return;
 const readyText=ctx.readyText;storyboardStaging=true;
 ctx.busy=true;ctx.panel.inert=true;let release;
 try{
  await saveNow();if(!storyboardDraftCurrent(ctx)||readyText!==storyboardDraftStamp(episodeOwner().storyboardDraft))return;
  const draft=episodeOwner().storyboardDraft,baseline=clone(state);
  wbMutation=new Promise(resolve=>release=resolve);
  const r=await api('/api/import',jsonOptions({kind:'storyboard',stage:'confirm',allowWarnings:true,draftId:draft.id,...storyboardDraftPayload(draft),projectId:ctx.projectId,episodeId:ctx.episodeId,revision}));
  const wr=await api('/api/state');revision=wr.revision;media=wr.media;acceptWorkbenchSave(baseline,wr.state);
  if(draft.sourceJobId){const jr=await api('/api/jobs');jobs=jr.jobs||jobs;}
  if(project()?.id===ctx.projectId&&project().activeEpisodeId===ctx.episodeId){selectedShots.clear();candidateId=undefined;filter='all';shotId=r.shotIds?.[0];navigate('assets');}
  toast('镜头已保存。');
 }catch(e){const current=storyboardDraftCurrent(ctx)?storyboardDraftView:ctx;if(current?.panel.isConnected)current.box.innerHTML=`<p class="inline-error" role="alert">${esc(e.message)}</p>`;}
 finally{if(release){wbMutation=null;release();}ctx.busy=false;ctx.panel.inert=false;storyboardStaging=false;}
}
async function selectStoryboardDraft(id){
 const ep=episodeOwner(),history=ep.storyboardImportHistory||[],index=history.findIndex(d=>d.id===id);if(ep.storyboardDraft?.id===id)return;
 if(index<0)return;const next=history.splice(index,1)[0];if(ep.storyboardDraft)history.push(ep.storyboardDraft);ep.storyboardDraft=next;changed();await saveNow();refreshStoryboardWorkspace(true);
}
async function openGeneratedStoryboardDraft(id,explicit=true){
 if(storyboardStaging)return;const j=jobs.find(j=>j.id===id);if(!j)return;
 storyboardStaging=true;storyboardStageErrors.delete(id);let release;
 try{
  if(explicit){
   $('#dialog')?.close?.();
   if(page!=='script'||project()?.id!==j.projectId||project().activeEpisodeId!==j.episodeId){
    await saveNow();if(!state.projects.some(p=>p.id===j.projectId))throw Error('原项目不存在，请先恢复项目。');state.activeProjectId=j.projectId;switchEpisode(j.episodeId);navigate('script');
   }
  }
  await saveNow();const baseline=clone(state);wbMutation=new Promise(resolve=>release=resolve);
  const r=await api('/api/import',jsonOptions({kind:'storyboard',stage:'generated',sourceJobId:id,projectId:j.projectId,episodeId:j.episodeId,revision}));
  const wr=await api('/api/state');revision=wr.revision;media=wr.media;acceptWorkbenchSave(baseline,wr.state);
  wbMutation=null;release();release=null;
  if(explicit&&page==='script'&&project()?.id===j.projectId&&project().activeEpisodeId===j.episodeId)await selectStoryboardDraft(r.draftId);
 }catch(e){storyboardStageErrors.set(id,e.message);}
 finally{if(release){wbMutation=null;release();}storyboardStaging=false;refreshStoryboardWorkspace();}
}
function refreshStoryboardWorkspace(force=false){
 if(page!=='script'||!state)return;const host=$('#episode-storyboard-body');if(!host)return;
 if(!force&&storyboardDraftView?.busy)return;
 const p=project(),list=storyboardGeneratedJobs(p),ep=episodeOwner(p),drafts=storyboardDrafts(ep);
 const key=JSON.stringify([list.map(j=>[j.id,j.status,j.applied,j.discarded,j.result,j.partial,j.error]),drafts,[...storyboardStageErrors],p.shots]);
 if(force||host.dataset.storyboardKey!==key){
  if(!force&&document.activeElement?.closest('#episode-storyboard-body'))return;
  updateViewRegion(host,()=>{host.innerHTML=renderEpisodeStoryboard(p);host.dataset.storyboardKey=key;});
 }
 const newest=list.find(j=>!j.applied&&!j.discarded&&j.status==='done'&&(storyboardResultError(j)));
 if(newest&&!drafts.some(d=>d.sourceJobId===newest.id)&&!storyboardStaging&&!storyboardStageErrors.has(newest.id))openGeneratedStoryboardDraft(newest.id,false);
}
actions['storyboard-open-result']=el=>openGeneratedStoryboardDraft(el.dataset.id);
document.addEventListener('focusout',event=>{if(event.target.closest?.('#episode-storyboard-body'))setTimeout(()=>refreshStoryboardWorkspace(),0);});
actions['import-check']=async()=>{
  const ctx=importContext;if(!activeImport(ctx)||ctx.loading||ctx.submitting)return;
  clearTimeout(ctx.previewTimer);
  const text=ctx.area.value;invalidateImport(ctx,text.trim()?'正在解析…':'请选择文件或粘贴内容。');
  if(!text.trim())return;
  if(ctx.kind==='storyboard'){
    ctx.readyText=text;ctx.box.textContent=`已读取 ${text.length} 字，导入后在右侧显示。`;
    applyImportMetadata(ctx,ctx.file?.suggestedMetadata||ctx.file?.metadata||{});
    ctx.submit.textContent='导入分镜脚本';return;
  }
  const request=ctx.previewRequest,current=()=>activeImport(ctx)&&ctx.previewRequest===request&&ctx.area.value===text;
  try{
    await saveNow();if(!current())return;
    const r=await api('/api/import/preview',jsonOptions({kind:ctx.kind,text,filename:text===ctx.fileText?ctx.filename:undefined,format:importFormat(ctx,text),projectId:ctx.projectId,episodeId:ctx.episodeId,sourceId:ctx.sourceId}));
    if(!current())return;
    let body;
    if(ctx.kind==='script'){
      body=typeof renderEpisodeImport==='function'?renderEpisodeImport(ctx,r.episodeStructure,text):`<p class="inline-ok">${icon('check',13)} 已准备 ${text.length} 字，将更新「${esc(ctx.project.episode)}」的剧本正文。</p>`;
    }else{
      body=storyboardPreviewMarkup(r);
    }
    ctx.box.innerHTML=body;ctx.readyText=text;
    if(ctx.kind==='script'&&typeof bindEpisodeImport==='function')bindEpisodeImport(ctx);
    applyImportMetadata(ctx,text===ctx.fileText&&ctx.file?.metadata?(ctx.file.suggestedMetadata||ctx.file.metadata):(r.suggestedMetadata||r.metadata));

  }catch(e){if(current())ctx.box.innerHTML=`<p class="inline-error" role="alert">${esc(e.message)}</p>`;}
};
document.addEventListener('input',e=>{const el=e.target;
  if(el.dataset.listField){const s=currentShot();s[el.dataset.listField]=el.value.split('\n').map(x=>x.trim()).filter(Boolean);s.actionCount=s.keyActions?.length||0;changed();}
  if(el.dataset.field==='storyMemory'){project().storyMemoryStale=false;}
});
document.addEventListener('change',e=>{const el=e.target,s=currentShot();
  if(el.matches('[data-shot-type]')&&s){s.shotType=el.value;if(el.value==='main'){s.insertFor=null;}changed();render();}
  if(el.dataset.insertField&&s){const k=el.dataset.insertField;let v=el.value;if(k==='insertAt'){v=Number(v);if(!Number.isFinite(v)||v<0){el.value=s.insertAt??0;return toast('起点需为非负秒数。');}}if(k==='muteOriginal')v=v==='true';if(k==='insertFor')v=v||null;s[k]=v;changed();}
});


actions['asset-prompt-save']=async el=>{const p=project(),base=p.assets.find(a=>a.id===el.dataset.id);if(!base)return;const a=ensureAssetVisualRecord(p,base);a.imagePrompt=$('#asset-image-prompt').value;a.imagePromptOrigin='manual';delete a.imagePromptJobId;changed();await saveNow();render();toast('生图词已保存。');};
actions['asset-prompt-write']=el=>{$('#dialog').close();openGeneration({operation:'asset_prompt',assetId:el.dataset.id});};


// Deterministic preview/apply is local; semantic alignment is an explicit text job.
let referenceMatchContext=null;
function referenceMatchLive(ctx){return referenceMatchContext===ctx&&ctx.dialog?.open&&ctx.form?.isConnected&&$('form',ctx.dialog)===ctx.form;}
function referenceMatchBody(ctx){
  const scope=ctx.form.querySelector('[name=scope]').value;
  const body={projectId:ctx.projectId,episodeId:ctx.episodeId,scope};
  if(scope==='current')body.shotId=ctx.shotId;
  if(scope==='selected'){if(!ctx.shotIds.length)throw new Error('请先勾选镜头。');body.shotIds=ctx.shotIds;}
  return body;
}
function referenceMatchSummary(ctx,result){
  const names=items=>items.map(x=>esc(x.name)).join('、');
  return `<p class="hint">${result.shots.length} 镜，新增 ${result.addedCount} 个引用${result.removedCount?`，取消 ${result.removedCount} 个非出镜自动引用`:""}${result.formattedCount?`，更新 ${result.formattedCount} 镜提示词标签`:""}。原有版本和手动取消的选择会保留。</p>`+result.shots.map(r=>`<article class="history-item" data-feedback-retain><h3>${esc(ctx.titles[r.shotId]||r.shotId)}</h3><p>新增：${names(r.added)||'无'}；已有：${names(r.existing)||'无'}；手动排除：${names(r.excluded)||'无'}</p>${(r.removed||[]).length?`<p>取消非出镜自动引用：${names(r.removed)}</p>`:''}${(r.retainedNonvisual||[]).length?`<p class="hint">仅声音或被提及，保留已有选择：${names(r.retainedNonvisual)}</p>`:''}${r.withoutMedia.length?'<p class="hint">其中有资产尚无参考文件，将先保留文字描述，请到角色和场景补齐。</p>':''}${(r.unmapped||[]).length?`<p class="hint">正文尚未对应：${names(r.unmapped)}。可用 AI 补全译名。</p>`:''}${(r.relations||[]).length?`<details><summary>人物与物品状态</summary>${r.relations.map(x=>`<p>${x.view?`画面 ${x.view}：`:''}${esc(x.text)}</p>`).join('')}</details>`:''}${(r.unresolved||[]).map(x=>`<p class="inline-error">${esc(x)} 请核对本镜描述及引用；关系可在下方 AI 入口补充说明。</p>`).join('')}${r.ambiguous.map(a=>`<p class="inline-error">“${esc(a.name)}”对应 ${names(a.candidates)}，请在本镜参考中手动选择。</p>`).join('')}</article>`).join('');
}
actions['auto-bind-assets']=()=>{
  const p=project(),shot=currentShot();if(!shot)return toast('请先添加镜头。');
  const ctx=referenceMatchContext={projectId:p.id,episodeId:p.activeEpisodeId,shotId:shot.id,shotIds:selectedShotList().map(s=>s.id),titles:Object.fromEntries(p.shots.map(s=>[s.id,s.title])),sequence:0,preview:null};
  openDialog('自动关联本集资产',`<p class="hint">先按本镜人物、物品和场景自动关联。英文译名、人物与物品的使用状态可用下方 AI 补全。整理关系会补充参考，现有正文保留；之后写词会带入这些状态。</p><label class="field"><span>关联范围</span><select name="scope"><option value="current">当前镜头</option>${ctx.shotIds.length?`<option value="selected">勾选的 ${ctx.shotIds.length} 镜</option>`:''}<option value="episode">当前整集</option></select></label><button type="button" class="button subtle" data-action="preview-auto-bind">预览关联</button><div id="reference-match-result"></div><details class="advanced"><summary>AI 补全关系与引用</summary><p class="hint">使用所选文字服务批量核对当前范围，完成后保存引用。已有图片继续使用。</p><label class="field"><span>文字服务</span><select name="alignmentProvider">${optionList(workbenchConnections('text'),'')}</select></label><label class="field"><span>关系调整（可选）</span><textarea name="relationInstruction" rows="2" placeholder="例如：她放下物品后，物品留在桌上"></textarea></label><button type="button" class="button subtle small" data-action="analyze-asset-relations">整理人物与物品关系</button><button type="button" class="text-button" data-action="align-asset-references">仅补全译名</button><p class="hint">写提示词前会自动整理本集关系；同一份剧情复用结果。</p></details>`,'应用关联',async()=>{
    if(!referenceMatchLive(ctx)||!ctx.preview)throw new Error('请先预览关联。');
    const plan=ctx.preview;
    await saveNow();
    const signature=JSON.stringify(state);
    if(!referenceMatchLive(ctx)||ctx.preview!==plan||plan.revision!==revision||JSON.stringify(plan.body)!==JSON.stringify(referenceMatchBody(ctx)))throw new Error('内容或范围已变化，请重新预览。');
    const r=await api('/api/assets/auto-bind',jsonOptions({...plan.body,revision:plan.revision,preview:false}));
    if(!referenceMatchLive(ctx)||dirty||JSON.stringify(state)!==signature){
      toast('关联已保存，请重新加载工作区查看；当前输入仍保留。');
      throw new Error('关联已保存，请重新加载工作区查看，无需重复应用。');
    }
    state=r.state;revision=r.revision;dirty=false;normalizeWorkspace();render();
    toast(`已为 ${r.shots.length} 镜补充 ${r.addedCount} 个引用${r.removedCount?`，取消 ${r.removedCount} 个非出镜自动引用`:""}。`);
  });
  ctx.dialog=$('#dialog');ctx.form=$('form',ctx.dialog);
  ctx.dialog.classList.add('wide-dialog');
  ctx.form.querySelector('[type=submit]').disabled=true;
  ctx.form.querySelector('[name=scope]').addEventListener('change',()=>{ctx.sequence++;ctx.preview=null;ctx.form.querySelector('[type=submit]').disabled=true;$('#reference-match-result',ctx.dialog).textContent='范围已变化，请重新预览。';});
};
actions['preview-auto-bind']=async()=>{
  const ctx=referenceMatchContext;if(!referenceMatchLive(ctx))return;
  const seq=++ctx.sequence,box=$('#reference-match-result',ctx.dialog);
  const live=()=>referenceMatchLive(ctx)&&ctx.sequence===seq;
  ctx.preview=null;ctx.form.querySelector('[type=submit]').disabled=true;box.textContent='正在匹配…';
  try{
    await saveNow();if(!live())return;
    const body=referenceMatchBody(ctx),expected=revision;
    const response=await workspaceFetch('/api/assets/auto-bind',jsonOptions({...body,revision:expected,preview:true}));
    const r=await response.json().catch(()=>({}));if(!live())return;
    if(!response.ok){const error=new Error(r.error||(response.status===401?'登录已失效，请重新登录。':'关联预览未完成'));error.status=response.status;error.data=r;if(response.status===401&&typeof onUnauthorized==='function')onUnauthorized(error);throw error;}
    ctx.preview={body,revision:r.revision};box.innerHTML=referenceMatchSummary(ctx,r);
    ctx.form.querySelector('[type=submit]').disabled=!(r.addedCount||r.removedCount||r.formattedCount);
  }catch(e){if(live())box.innerHTML=`<p class="inline-error" role="alert">${esc(e.message)}</p>`;}
};

// Copy exactly the text from this request preview, including its numbered media tags.
actions['copy-compiled-preview']=async el=>{const text=el.closest('article')?.querySelector('.prompt-text')?.textContent;if(text!=null){await copyText(text);toast('已复制当前预览的提交词。');}};

function displayGenerationRatio(field,value){
 if(field.options&&![...field.options].some(o=>o.value===value))field.add(new Option(value,value));
 field.value=value;field.disabled=!!field.closest?.('.field')?.hidden;
}
function applyFormVideoRatio(ctx,field,value,previewSeq){
 // A preview started during the read already waits for this value.
 if(field.value!==value&&ctx.previewSeq===previewSeq)clearGenerationPreview(ctx);
 displayGenerationRatio(field,value);
 if(typeof syncWorkbenchGenerationSummary==='function')syncWorkbenchGenerationSummary(ctx);
}
async function loadFormVideoRatio(ctx){
 const previewSeq=ctx.previewSeq;
 const value=await resolveVideoRatio(ctx.p);
 if(generationContextLive(ctx)&&ctx.ratioKind==='video'&&ctx.ratioLoading){
  ctx.ratioLoading=false;
  const field=ctx.form.querySelector('[name=ratio]');
  if(field)applyFormVideoRatio(ctx,field,value,previewSeq);
 }
 return value;
}
function refreshFormVideoRatio(ctx,keepInvalid=true){
 const field=ctx.form.querySelector('[name=ratio]');
 if(ctx.ratioKind!=='video'||!field||keepInvalid&&field.validity?.valid===false)return;
 const pref=videoRatioPreference(ctx.p);
 if(!pref.owner)applyFormVideoRatio(ctx,field,localVideoRatio(ctx.p,pref),ctx.previewSeq);
 else{
  ctx.ratioLoading=true;field.disabled=true;
  loadFormVideoRatio(ctx).catch(error=>{if(generationContextLive(ctx)&&ctx.ratioKind==='video')toast('个人画幅读取失败。'+error.message,true);});
 }
}
function syncGenerationMediaKind(ctx){
 const kind=ctx.form.querySelector('[name=kind]')?.value||ctx.kind;
 const field=ctx.form.querySelector('[name=ratio]'),personal=kind==='video'&&!ctx.assetId;
 const note=ctx.form.querySelector('[data-generation-ratio-note]');if(note)note.hidden=!personal;
 const wrapper=field?.closest?.('.wb-video-ratio');if(wrapper)wrapper.dataset.ratioPersonal=String(personal);
 if(field&&ctx.p&&ctx.ratioKind!==kind){
  if(ctx.ratioKind&&ctx.ratioKind!=='video')ctx.nonVideoRatio=field.value;
  ctx.ratioKind=kind;ctx.ratioLoading=false;
  if(personal)refreshFormVideoRatio(ctx,false);
  else displayGenerationRatio(field,ctx.nonVideoRatio||ctx.p.ratio);
 }
 for(const box of ctx.form.querySelectorAll('[data-generation-video-only]')){box.hidden=kind!=='video';for(const el of box.querySelectorAll('input'))el.disabled=box.hidden;}
}
document.addEventListener('change',e=>{const ctx=generationContext;if(ctx&&e.target.name==='kind'&&ctx.form.contains(e.target))syncGenerationMediaKind(ctx);});

actions['analyze-asset-relations']=el=>actions['align-asset-references'](el,'asset_relations');
actions['align-asset-references']=async (el,operation='reference_align')=>{
 const ctx=referenceMatchContext;if(!referenceMatchLive(ctx)||ctx.alignmentPending)return;
 const providerId=ctx.form.querySelector('[name=alignmentProvider]')?.value;if(!providerId)throw new Error('请先配置并选择文字服务。');
 ctx.alignmentPending=true;if(el)el.disabled=true;
 try{
  await saveNow();if(!referenceMatchLive(ctx))return;
  const scope=referenceMatchBody(ctx),shotIds=scope.scope==='current'?[scope.shotId]:scope.scope==='selected'?scope.shotIds:[];
  const r=await api('/api/jobs',jsonOptions({projectId:ctx.projectId,episodeId:ctx.episodeId,kind:'text',operation,providerId,shotIds,autoAdopt:true,parameters:operation==='asset_relations'?{instruction:ctx.form.querySelector('[name=relationInstruction]')?.value||''}:{}}));
  jobs.unshift(...r.jobs);toast(`已提交 ${r.jobs.length} 个${operation==='asset_relations'?'关系整理':'引用匹配'}任务。`);if(referenceMatchLive(ctx))$('#dialog').close();render();
 }finally{ctx.alignmentPending=false;if(el)el.disabled=false;}
};
