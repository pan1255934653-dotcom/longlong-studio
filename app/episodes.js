'use strict';
// Episode actions share one server transaction and keep the active working copy coherent.
let episodeSelection=new Set(),episodeBusy=false,episodeRenameId=null,episodeLastDeleted=[],episodeManageProjectId=null,episodeSelectionProjectId=null;
const episodeOwner=(p=project())=>p.episodes.find(e=>e.id===p.activeEpisodeId);
function syncEpisodeDirectoryViewport(narrow){
 document.querySelectorAll('.episode-mobile-directory').forEach(directory=>{
  if(narrow)directory.open=false;
  else if(!directory.closest('.comparing'))directory.open=true;
 });
}
if(typeof window.matchMedia==='function')window.matchMedia('(max-width:800px)').addEventListener('change',event=>syncEpisodeDirectoryViewport(event.matches));
const episodeShots=(p,e)=>e.id===p.activeEpisodeId?p.shots:e.shots||[];
function episodeSource(e){return ({manual:'手动创建',import:'原文分集',ai:'AI 改编'}[e.source?.kind])||(e.generatedFrom?'历史 AI 结果':!e.script?.trim()&&!e.shots?.length?'待开始':'历史分集');}
function episodeSummary(p,e){if(e.storyboardDraft&&!e.storyboardDraft.confirmedAt)return '待确认分镜';const shots=episodeShots(p,e),script=e.id===p.activeEpisodeId?p.script:e.script;return !script?.trim()&&!shots.length?'待填剧本':!shots.length?'待拆镜':`已选 ${shots.filter(s=>s.selectedId).length}/${shots.length} 镜`;}
async function episodeRequest(action,values={}){
  if(episodeBusy)throw new Error('正在保存分集操作，请稍候。');
  const projectId=project().id;episodeBusy=true;
  const content=$('.content');if(content){content.inert=true;content.setAttribute?.('aria-busy','true');}
  try{await saveNow();const result=await api('/api/episodes',jsonOptions({projectId,revision,action,...values}));
    try{await reloadWorkspace();await loadServices();}catch(e){throw new Error('分集操作已保存，刷新失败，请重新加载页面查看。');}
    episodeSelection=new Set([...episodeSelection].filter(id=>project().episodes.some(e=>e.id===id)));shotId=undefined;candidateId=undefined;selectedShots.clear();render();return result;
  }finally{episodeBusy=false;if(content){content.inert=false;content.removeAttribute?.('aria-busy');}const current=$('.content');if(current){current.inert=false;current.removeAttribute?.('aria-busy');}}
}
function episodeRows(p){
 const managing=episodeManageProjectId===p.id;
 return p.episodes.map((e,i)=>`<article class="episode-row ${e.id===p.activeEpisodeId?'active':''}" data-episode-row="${esc(e.id)}" data-view-key="episode:${esc(e.id)}">
  <div class="episode-row-main">${managing?`<label class="episode-check"><input type="checkbox" aria-label="选择 ${esc(e.name)}" data-episode-check="${esc(e.id)}" ${episodeSelection.has(e.id)?'checked':''}></label>`:''}<button type="button" class="episode-open" data-action="episode-open" data-id="${esc(e.id)}" ${e.id===p.activeEpisodeId?'aria-current="true"':''}><span class="episode-index">${String(i+1).padStart(2,'0')}</span><span><strong>${esc(e.name)}</strong><small data-episode-summary>${esc(episodeSummary(p,e))}</small></span></button></div>
  ${episodeRenameId===e.id?`<div class="episode-rename"><input aria-label="分集新名称" maxlength="200" value="${esc(e.name)}" data-episode-name="${esc(e.id)}"><button type="button" class="text-button accent" data-action="episode-save-name" data-id="${esc(e.id)}">保存</button><button type="button" class="text-button" data-action="episode-cancel-name">取消</button></div>`:`<details class="episode-row-menu" data-dismiss-menu><summary aria-label="${esc(e.name)}的更多操作">更多 ${icon('down',12)}</summary><div><button type="button" class="text-button" data-action="episode-rename" data-id="${esc(e.id)}">重命名</button>${p.episodes.length>1?`<button type="button" class="text-button" data-action="episode-move" data-id="${esc(e.id)}" data-dir="-1" ${i?'':'disabled'}>上移</button><button type="button" class="text-button" data-action="episode-move" data-id="${esc(e.id)}" data-dir="1" ${i<p.episodes.length-1?'':'disabled'}>下移</button>`:''}<button type="button" class="text-button danger" data-action="episode-delete" data-id="${esc(e.id)}">删除</button></div></details>`}
 </article>`).join('')||'<div class="episode-list-empty">还没有分集<br><small>导入剧本，或新建一集开始制作。</small></div>';
}
function episodeDirectory(p,compact=false){
 if(episodeSelectionProjectId!==p.id){episodeSelection.clear();episodeRenameId=null;episodeSelectionProjectId=p.id;}
 episodeSelection=new Set([...episodeSelection].filter(id=>p.episodes.some(e=>e.id===id)));
 const managing=episodeManageProjectId===p.id;
 return `<section class="episode-directory"><header><h2>分集 <span>${p.episodes.length}</span></h2><div class="episode-directory-actions">${p.episodes.length>1||managing?`<button type="button" class="text-button" data-action="episode-manage-selection" aria-pressed="${managing}">${managing?'完成':'多选'}</button>`:''}<button type="button" class="icon-button" title="新建分集" aria-label="新建分集" data-action="new-episode">${icon('plus',17)}</button></div></header>${managing?`<div class="episode-selection"><span>已选 ${episodeSelection.size} 集</span><button type="button" class="text-button danger" data-action="episode-delete-selected" ${episodeSelection.size?'':'disabled'}>删除所选</button></div>`:''}<div class="episode-directory-list">${episodeRows(p)}</div><footer>${compact?'':`<button type="button" class="text-button" data-action="script-import">${icon('upload',14)} 导入剧本</button>`}<button type="button" class="text-button" data-action="recycle">${icon('trash',14)} 回收站 ${p.recycleBin.length||''}</button>${p.episodes.some(e=>e.generatedFrom)?'<button type="button" class="text-button" data-action="episode-migrations" data-admin-only>整理历史分镜方案</button>':''}</footer></section>`;
}
function sourceMaterial(p){const docs=p.sourceDocuments||[];return `<details class="episode-material panel"><summary><span>${icon('script',15)} 原始材料</span><small>${docs.length?docs.length+' 份来源':p.originalText?'已保留原文':'保留整篇原稿与文件来源'}</small></summary>${docs.length?docs.map(d=>`<details class="source-record"><summary>${esc(d.name)} <small>${d.text.length} 字 · 历史 ${d.versions?.length||0} 份</small></summary><pre class="revision-text">${esc(d.text)}</pre>${(d.versions||[]).map((v,i)=>`<details><summary>旧原文 ${i+1}</summary><pre class="revision-text">${esc(v.text)}</pre></details>`).join('')}</details>`).join(''):p.originalText?`<pre class="revision-text">${esc(p.originalText)}</pre>`:'<p class="hint">导入后在这里查看完整原文；制作目录只显示正式分集。</p>'}</details>`;}
const episodePlans=(p,e=episodeOwner(p))=>e?.plans?.length?e.plans:e?[{id:e.id+'-plan',name:'当前分镜',shots:episodeShots(p,e)}]:[];
function episodeVisiblePlans(p,e=episodeOwner(p)){
 const plans=episodePlans(p,e),activeId=e?.activePlanId||plans[0]?.id;
 return plans.filter(plan=>!(plan.id===e?.id+'-plan'&&['原有分镜','当前分镜'].includes(plan.name)&&!plan.jobId&&!(plan.id===activeId?p.shots:plan.shots)?.length));
}
const episodePlanSourceScript=(p,e,plan)=>(plan.id===e?.activePlanId?p.shots:plan.shots)?.length||plan.jobId?plan.sourceScript??jobs.find(j=>j.id===plan.jobId)?.snapshot?.script:undefined;
function episodePlanShotContent(s,shots=[]){
 const value=x=>Array.isArray(x)?x.map(v=>v&&typeof v==='object'?v.name||'':v).join('、'):typeof x==='string'||typeof x==='number'?String(x):'';
 const parent=s.insertFor?shots.find(v=>v.id===s.insertFor||v.sourceId===s.insertFor):null,view={...s,shotType:s.shotType==='insert'?'插入特写':s.shotType==='main'?'主镜头':s.shotType,insertFor:s.insertFor?(parent?.title||'关联主段未包含在此方案中'):''};
 const timingNotes=(s.issues||[]).filter(note=>note.source==='duration_summary'&&!note.resolved);
 return `${timingNotes.map(note=>`<p class="hint episode-timing-note" role="status">${esc(note.text)}</p>`).join('')}<dl class="episode-preview-fields">${[['scene','场景'],['timeLayer','时间层'],['characters','人物'],['props','道具'],['framing','景别 / 运镜'],['transition','进入画面的转场'],['opening','起态'],['action','画面与动作'],['keyActions','关键动作'],['dialogue','台词 / 旁白'],['sound','声音'],['ending','末态'],['cutReason','切段理由'],['function','叙事作用'],['generationDuration','生成时长 / 秒'],['shotType','镜头类型'],['insertFor','关联主段'],['insertAt','插入位置 / 秒']].filter(([key])=>value(view[key])).map(([key,label])=>`<div><dt>${label}</dt><dd>${esc(value(view[key]))}</dd></div>`).join('')}</dl>${s.source?`<details class="episode-preview-source"><summary>原文依据</summary><p>${esc(s.source)}</p></details>`:''}`;
}
function episodePlanShots(shots){return `<div class="episode-preview-shots">${shots.map((s,i)=>`<article><header><span>${String(i+1).padStart(2,'0')}</span><h3>${esc(s.title||'镜头 '+(i+1))}</h3><small>${s.duration?esc(s.duration)+' 秒':''}${s.internalShots?.length?' · '+s.internalShots.length+' 个画面':''}</small></header>${episodePlanShotContent(s,shots)}${s.internalShots?.length?s.internalShots.map((row,j)=>`<section class="episode-preview-internal"><h4>画面 ${j+1}${row.title?' · '+esc(row.title):''}${row.duration?' · '+esc(row.duration)+' 秒':''}</h4>${episodePlanShotContent(row,shots)}</section>`).join(''):''}</article>`).join('')||'<p class="hint">这个方案还没有镜头。</p>'}</div>`;}
function openEpisodePlanPreview(planId){
 const p=project(),e=episodeOwner(p),plans=episodeVisiblePlans(p,e),activeId=e?.activePlanId||episodePlans(p,e)[0]?.id,plan=plans.find(v=>v.id===(planId||activeId));if(!plan)return;
 const shots=plan.id===activeId?p.shots:plan.shots,duration=shots.filter(s=>s.shotType!=='insert').reduce((n,s)=>n+(Number(s.duration)||0),0);
 openDialog('预览分镜方案',`<section class="episode-plan-preview"><div class="episode-preview-toolbar"><label class="field"><span>浏览本集方案</span><select data-plan-preview aria-label="浏览本集方案">${plans.map(v=>`<option value="${esc(v.id)}" ${v.id===plan.id?'selected':''}>${esc(v.name)}${v.id===activeId?' · 当前使用':''}</option>`).join('')}</select></label><p>${shots.length} 个镜头${duration?' · '+duration+' 秒':''}<small>切换预览不改变当前采用的方案</small></p></div><div class="episode-plan-comparison"><section><h3>原文 · 生成时保留</h3><pre>${esc(episodePlanSourceScript(p,e,plan)??'此方案没有可确认的原文快照。')}</pre></section><section><h3>分镜方案</h3>${episodePlanShots(shots)}</section></div></section>`,null,()=>{});
 const close=$('#dialog .dialog-actions [data-action="close-dialog"]');if(close)close.textContent='关闭预览';
}
actions['episode-preview-plan']=el=>openEpisodePlanPreview(el.dataset.id||episodeOwner()?.activePlanId);
document.addEventListener('change',event=>{if(event.target.matches('[data-plan-preview]'))openEpisodePlanPreview(event.target.value);});
const episodeSettingChoices={ratio:[['16:9','16:9 · 横屏'],['9:16','9:16 · 竖屏'],['1:1','1:1 · 方形'],['4:3','4:3 · 经典'],['3:4','3:4 · 竖幅'],['2.39:1','2.39:1 · 宽银幕']],style:[['电影写实','电影写实'],['3D CG 国漫写实','3D CG 国漫写实'],['二维动漫','二维动漫'],['水彩手绘','水彩手绘'],['水墨国风','水墨国风'],['定格动画','定格动画']]};
function episodeSetting(p,key,label){const choices=episodeSettingChoices[key],custom=!choices.some(([v])=>v===p[key]);return `<div class="episode-setting"><label class="field"><span>${label}</span><select data-project-choice="${key}" aria-label="${label}">${choices.map(([v,l])=>`<option value="${esc(v)}" ${p[key]===v?'selected':''}>${esc(l)}</option>`).join('')}<option value="custom" ${custom?'selected':''}>自定义</option></select></label><div data-project-custom="${key}" ${custom?'':'hidden'}>${field('自定义'+label,key,p[key],{scope:'project',textarea:key==='style',rows:2})}</div></div>`;}
document.addEventListener('change',event=>{const el=event.target,key=el.dataset.projectChoice;if(!key)return;const custom=document.querySelector(`[data-project-custom="${key}"]`);custom.hidden=el.value!=='custom';if(el.value==='custom'){custom.querySelector('input,textarea')?.focus({preventScroll:true});return;}project()[key]=el.value;const input=custom.querySelector('input,textarea');if(input)input.value=el.value;changed();});
actions['episode-delete-plan']=el=>{const p=project(),e=episodeOwner(p),plan=episodePlans(p,e).find(x=>x.id===el.dataset.id);if(!plan)return;const shots=plan.id===e.activePlanId?p.shots:plan.shots;openDialog('删除分镜方案',`<p>将「${esc(plan.name)}」移入回收站。</p><p class="hint">包含 ${shots.length} 个镜头及其候选，可在回收站完整恢复。剧本和共享资产保留。</p>`,'移入回收站',async()=>{await episodeRequest('delete-plan',{episodeId:e.id,planId:plan.id});toast('分镜方案已移入回收站。');});};
const episodeCompareOpen=new Set(),episodeCompareChoice=new Map(),episodeScriptEditing=new Set();
const episodeCompareKey=(p=project())=>p.id+':'+p.activeEpisodeId;
function episodeCompareSources(p){
 const e=episodeOwner(p),sources=[];if(!e)return sources;
 const add=(id,label,text,revisionId)=>{if(typeof text==='string'&&text.trim()&&(revisionId||!sources.some(x=>x.text===text)))sources.push({id,label,text,revisionId});};
 const job=jobs.find(j=>j.id===(e.source?.jobId||e.generatedFrom));
 if(job)add('job:'+job.id,'生成前原稿',job.snapshot?.script);
 const doc=p.sourceDocuments?.find(d=>d.id===e.source?.documentId);
 if(typeof e.source?.script==='string')add('source:'+e.source.documentId,'本集导入原文',e.source.script);
 else if(doc&&!doc.versions?.length){const seen={},parts=parseChapters(doc.text).filter(v=>/^(?:第\s*[\d一二三四五六七八九十百千零〇两]+\s*[集章节回]|(?:Episode|EP|Chapter)\s*\d+)/i.test(v.name)).map((v,i)=>{const token=v.name.match(/^(?:第\s*[\d一二三四五六七八九十百千零〇两]+\s*[集章节回]|(?:Episode|EP|Chapter)\s*\d+)/i)[0].replace(/\s+/g,'').toLowerCase();seen[token]=(seen[token]||0)+1;return {...v,key:token+':'+seen[token],index:String(i)};}),part=e.source.sectionKey==='whole'?null:parts.find(v=>v.key===e.source.sectionKey||v.index===e.source.sectionKey);add('source:'+doc.id,part?'本集导入原文':'导入原文 · '+(doc.name||'整篇'),part?.script||doc.text);}
 for(const plan of e.plans||[])add('plan:'+plan.id,'生成方案时原稿 · '+plan.name,episodePlanSourceScript(p,e,plan));
 for(const v of [...(p.scriptRevisions||[])].reverse())add('version:'+v.id,(v.label||'保存版本')+(v.createdAt?' · '+new Date(v.createdAt).toLocaleString('zh-CN'):''),v.text,v.id);
 if(!e.source&&!e.generatedFrom&&p.episodes.length===1)add('original','导入原文',p.originalText);
 return sources;
}
function episodeCompareSource(p){const sources=episodeCompareSources(p);return sources.find(x=>x.id===episodeCompareChoice.get(episodeCompareKey(p)))||sources[0];}
function episodeCompareStatus(p,source=episodeCompareSource(p)){return !source?'暂无修改前版本':source.text===p.script?'与所选原稿一致':'正文已有修改 · 当前 '+p.script.length+' 字 / 原稿 '+source.text.length+' 字';}
function episodeScriptBody(p){
 const compare=episodeCompareOpen.has(episodeCompareKey(p)),sources=episodeCompareSources(p),source=episodeCompareSource(p);
 return `<div class="episode-writing ${compare?'comparing':''}">${compare?`<section class="episode-original" data-view-key="script-original:${esc(source?.id)}"><div class="episode-writing-heading"><label><span>原文 / 保存版本</span><select aria-label="对照原文或版本" data-script-baseline>${sources.map(v=>`<option value="${esc(v.id)}" ${v.id===source?.id?'selected':''}>${esc(v.label)}</option>`).join('')||'<option>尚未保存原稿</option>'}</select></label>${source?.revisionId?`<button class="text-button" data-action="restore-revision" data-id="${esc(source.revisionId)}">恢复此版本</button>`:''}</div><pre>${source?esc(source.text):'尚无可对照的原稿。可点击“留存当前版本”保留当前正文，用于后续对比。'}</pre></section>`:''}<section class="episode-current" data-view-key="script-current"><div class="episode-writing-heading"><strong>本集剧本</strong>${compare?'<span>当前稿</span>':''}</div>${field('本集剧本','script',p.script,{scope:'project',textarea:true,rows:18})}</section></div><div class="panel-footer"><span data-script-compare-status>${compare?esc(episodeCompareStatus(p,source)):'自动保存 · '+p.script.length+' 字'}</span>${compare?'<button class="text-button" data-action="script-revision">留存当前版本</button>':''}</div>`;
}
actions['episode-compare-script']=()=>{const key=episodeCompareKey();episodeCompareOpen.has(key)?episodeCompareOpen.delete(key):episodeCompareOpen.add(key);render();};
document.addEventListener('change',event=>{if(event.target.matches('[data-script-baseline]')){episodeCompareChoice.set(episodeCompareKey(),event.target.value);render();}});
document.addEventListener('input',event=>{const el=event.target;if(el.dataset.field==='script'&&el.dataset.scope==='project'){const p=project(),key=episodeCompareKey(p);if(episodeScriptEditing.has(key))return;episodeScriptEditing.add(key);if(!episodeCompareSources(p).length&&p.script?.trim())preserveScript(p,'首次编辑前原稿');}},true);
document.addEventListener('input',event=>{const el=event.target;if(el.dataset.field==='script'&&el.dataset.scope==='project'){const box=$('[data-script-compare-status]');if(box)box.textContent=episodeCompareOpen.has(episodeCompareKey())?episodeCompareStatus(project()):'自动保存 · '+project().script.length+' 字';}});
function renderEpisodeStoryboard(p){
 const draft=typeof renderStoryboardDraft==='function'?renderStoryboardDraft(p):'';
 const sources=typeof renderStoryboardSources==='function'?renderStoryboardSources(p):'';
 if(draft||!p.shots.length||typeof storyboardPlainText!=='function')return sources+draft;
 return sources+`<div class="episode-writing-heading"><strong>分镜脚本</strong></div><pre class="storyboard-confirmed-text" aria-label="已确认的分镜脚本" tabindex="0">${esc(storyboardPlainText([{shots:p.shots}]))}</pre>`;
}
function episodeScriptChanged(p){const e=episodeOwner(p),plans=episodePlans(p,e),active=plans.find(v=>v.id===(e?.activePlanId||plans[0]?.id));return !!p.shots.length&&active?.sourceScript!==undefined&&active.sourceScript!==p.script;}
function episodeStoryboardPending(p){const d=episodeOwner(p)?.storyboardDraft;return !!d&&!d.confirmedAt;}
// One decision per state: split the script, or carry on to 角色和场景 once there are shots.
function episodeNextStep(p){
 if(episodeStoryboardPending(p))return '';
 if(!p.shots.length)return `<button class="button primary" data-action="production-storyboard" ${p.script?.trim()?'':'disabled'}>${icon('grid',16)} 拆成镜头</button>`;
 const old=episodeScriptChanged(p);
 return `<span class="episode-split-note" role="status">已拆成 ${p.shots.length} 个镜头${old?' · 剧本已改，镜头还是旧的':''}</span>${old?'<button class="button subtle small" data-action="production-storyboard">重新拆成镜头</button>':''}<button class="button primary" data-action="script-next">下一步：角色和场景 ${icon('arrow',14)}</button>`;
}
actions['script-next']=()=>navigate('assets');
function episodeScriptMore(p){
 const compare=episodeCompareOpen.has(episodeCompareKey(p)),single=p.episodes.length<2;
 return `<details class="wb-menu episode-script-more" data-dismiss-menu><summary>更多</summary><div class="wb-menu-panel"><button class="text-button" data-action="episode-compare-script" aria-pressed="${compare}">${compare?'收起版本对比':'版本与对比'}</button><button class="text-button" data-action="import-storyboard">导入已有镜头</button>${p.shots.length?`<button class="text-button" data-action="edit-storyboard-prose">用文字批量改镜头</button>${episodeScriptChanged(p)?'':'<button class="text-button" data-action="production-storyboard">重新拆成镜头</button>'}`:''}<button class="text-button" data-action="text-op" data-op="novel">把小说改成剧本</button><button class="text-button" data-action="parse-episodes">把剧本分成多集</button><button class="text-button" data-action="recycle">回收站${p.recycleBin.length?' '+p.recycleBin.length:''}</button></div></details>`;
}
function renderScript(p){
 const e=episodeOwner(p),compare=episodeCompareOpen.has(episodeCompareKey(p)),narrow=typeof window.matchMedia==='function'&&window.matchMedia('(max-width:800px)').matches;
 // A one-episode project shows no episode controls; adding the second episode brings the directory back.
 const multi=p.episodes.length>1||episodeManageProjectId===p.id;
 const side=multi?`<aside class="episode-side" data-view-scroll><details class="episode-mobile-directory" ${compare||narrow?'':'open'}><summary>分集目录 · ${p.episodes.length} 集</summary>${episodeDirectory(p,true)}</details></aside>`:'';
 const editor=e?`<section class="panel episode-editor">${multi?`<div class="episode-focus-heading"><h2>${esc(p.episode)}</h2></div>`:''}<div class="episode-script-toolbar"><button class="button subtle small" data-action="script-import">${icon('upload',14)} 导入剧本</button><div class="episode-look">${episodeSetting(p,'ratio','画幅')}${episodeSetting(p,'style','风格')}</div>${episodeScriptMore(p)}${multi?'':`<button class="text-button episode-add" data-action="new-episode">${icon('plus',14)} 加一集</button>`}<div class="episode-next-step">${episodeNextStep(p)}</div></div><div class="episode-source-columns"><section class="episode-script-column" aria-label="剧本原文"><p class="hint" data-empty-script-hint ${p.script?.trim()?'hidden':''}>在下方粘贴剧本，或点上方「导入剧本」。</p>${episodeScriptBody(p)}</section><section class="episode-storyboard-column" aria-label="分镜脚本"><div id="episode-storyboard-body">${renderEpisodeStoryboard(p)}</div></section></div><div class="episode-results-slot"></div></section>`:renderEpisodeEmpty();
 return `<div class="episode-workspace episode-focus ${multi?'':'single-episode'} ${compare?'comparing':''}">${side}<div class="episode-content">${editor}<details class="episode-project-settings panel" data-view-key="project-settings"><summary>项目信息 <small>片名、简介、原稿和人物关系</small></summary><div class="episode-project-fields">${field('项目名称','name',p.name,{scope:'project'})}</div>${field('项目简介','description',p.description||'',{scope:'project',textarea:true,rows:2})}${sourceMaterial(p)}<details class="episode-memory-settings"><summary>人物关系与前情 <span>写作时 AI 会参考</span></summary><div data-story-memory></div></details></details></div></div>`;
}
function renderEpisodeEmpty(){return `<section class="panel episode-empty"><div class="episode-empty-icon">${icon('script',30)}</div><h2>从第一集开始</h2><p>导入剧本识别分集，或先建立一集再写。<br>已删除的分集可以从回收站恢复。</p><div class="inline-actions"><button class="button primary" data-action="script-import">导入剧本</button><button class="button subtle" data-action="new-episode">新建分集</button><button class="text-button" data-action="recycle">打开回收站</button></div></section>`;}
function refreshEpisodeManager(){if($('#dialog')?.open&&$('#episode-manager'))$('#episode-manager').innerHTML=episodeDirectory(project());else render();}
actions['episode-manage-selection']=()=>{episodeManageProjectId=episodeManageProjectId===project().id?null:project().id;episodeSelection.clear();episodeRenameId=null;refreshEpisodeManager();};
actions['manage-episodes']=()=>{openDialog('管理分集',`<div id="episode-manager">${episodeDirectory(project())}</div>`,null,()=>{});$('#dialog').classList.add('episode-manager-dialog');};
actions['new-episode']=()=>openDialog('新建分集',input('分集名称','name','第 '+String(project().episodes.length+1).padStart(2,'0')+' 集'),'创建并打开',async d=>{await episodeRequest('create',{name:d.get('name')});navigate('script');});
actions['episode-open']=el=>{episodeRenameId=null;$('#dialog').close();switchEpisode(el.dataset.id);};
actions['episode-rename']=el=>{episodeRenameId=el.dataset.id;refreshEpisodeManager();};
actions['episode-cancel-name']=()=>{episodeRenameId=null;refreshEpisodeManager();};
actions['episode-save-name']=async el=>{const input=document.querySelector(`[data-episode-name="${CSS.escape(el.dataset.id)}"]`),name=input.value;await episodeRequest('rename',{episodeId:el.dataset.id,name});episodeRenameId=null;refreshEpisodeManager();};
actions['episode-move']=async el=>{await episodeRequest('move',{episodeId:el.dataset.id,direction:Number(el.dataset.dir)});refreshEpisodeManager();};
async function deleteEpisodes(ids){
  const p=project(),list=p.episodes.filter(e=>ids.includes(e.id));if(!list.length)return;
  const shots=list.flatMap(e=>episodeShots(p,e)),candidates=shots.reduce((n,s)=>n+(s.candidates?.length||0),0);
  const perform=async()=>{const r=await episodeRequest('delete',{episodeIds:ids});episodeLastDeleted=r.recycleIds;episodeSelection.clear();toast(`已删除 ${list.length} 集，可在回收站恢复。`);render();};
  const hasContent=list.some(e=>(e.id===p.activeEpisodeId?p.script:e.script)?.trim()||e.shots?.length||e.scriptRevisions?.length||e.plans?.length||e.storyboardDraft)||jobs.some(j=>j.projectId===p.id&&ids.includes(j.episodeId));
  if(!hasContent){await perform();return;}
  openDialog('删除 '+list.length+' 个分集',`<p>将「${list.map(e=>esc(e.name)).join('、')}」移入回收站。</p><p class="hint">包含 ${shots.length} 个当前方案镜头、${candidates} 个候选，以及本集历史版本和其他方案。共享资产与媒体文件保留，可完整恢复。</p><p class="hint">尚未发送的本集任务会停止；已经发送的任务继续收取结果，恢复分集后可采用。</p>`,'移入回收站',perform);
}
actions['episode-delete']=el=>deleteEpisodes([el.dataset.id]);
actions['episode-delete-selected']=()=>deleteEpisodes([...episodeSelection]);
actions['episode-undo-delete']=async()=>{const ids=episodeLastDeleted.filter(id=>project().recycleBin.some(r=>r.id===id&&r.kind==='episode'));if(ids.length)await episodeRequest('restore',{recycleIds:ids});episodeLastDeleted=[];toast('已恢复删除的分集。');};
actions.recycle=()=>{
  const labels={shot:'镜头',asset:'资产',plan:'分镜方案',episode:'分集'};
  const rows=project().recycleBin.map(record=>{
    const {id,kind,payload,reason,deletedAt}=record;
    const action=kind==='episode'?'episode-restore':'restore-item';
    const detail=kind==='plan'||kind==='episode'?'':' '+esc(reason||'');
    return `<div class="catalog-row"><div><strong>${esc(payload.title||payload.name||'记录')}</strong><small>${labels[kind]||'资产'} · ${new Date(deletedAt).toLocaleString('zh-CN')}${detail}</small></div><button type="button" class="button subtle small" data-action="${action}" data-id="${esc(id)}" data-kind="${esc(kind)}">恢复</button></div>`;
  });
  openDialog('回收站','<p class="hint">恢复保留原 ID、媒体、候选和方案；分集恢复到原来的位置。</p>'+
    (rows.join('')||'<p class="empty">回收站为空。</p>'),null,()=>{});
};
actions['episode-restore']=async el=>{await episodeRequest('restore',{recycleId:el.dataset.id});actions.recycle();toast('分集已恢复。');};
actions['restore-item']=el=>{
  const p=project(),records=p.recycleBin.filter(record=>record.id===el.dataset.id);
  if(records.length>1)return toast('回收站记录编号重复，无法确定要恢复的内容，记录已保留。');
  const [r]=records;
  if(!r||!['asset','shot','plan'].includes(r.kind)||el.dataset.kind&&el.dataset.kind!==r.kind)return toast('回收站记录不存在或已变化。');
  const e=p.episodes.find(episode=>episode.id===r.episodeId);
  if(r?.kind==='plan'){episodeRequest('restore-plan',{recycleId:r.id}).then(()=>{actions.recycle();toast('分镜方案已恢复。');}).catch(e=>toast(e.message,true));return;}
  if(r?.kind==='shot'&&!e)return toast('原分集已删除，请先在回收站恢复分集。');
  if(r?.kind==='shot'&&r.planId&&e.plans?.length&&r.planId!==e.activePlanId){
    const plan=e.plans.find(x=>x.id===r.planId);if(!plan)return toast('原分镜方案不存在，回收站记录已保留。');
    if(!plan.shots.some(s=>s.id===r.payload.id))plan.shots.splice(Math.min(r.originalIndex??plan.shots.length,plan.shots.length),0,r.payload);
    p.recycleBin=p.recycleBin.filter(record=>record!==r);changed();actions.recycle();return toast('镜头已恢复到原分镜方案。');
  }
  if(r.kind==='asset'){
    if(!p.assets.some(asset=>asset.id===r.payload.id))p.assets.push(r.payload);
  }else{
    syncEpisode(p);
    const target=p.episodes.find(episode=>episode.id===r.episodeId)||episodeOwner(p);
    const shots=target.id===p.activeEpisodeId?p.shots:target.shots;
    if(!shots.some(shot=>shot.id===r.payload.id))shots.splice(Math.min(r.originalIndex??shots.length,shots.length),0,r.payload);
  }
  p.recycleBin=p.recycleBin.filter(record=>record!==r);
  changed();$('#dialog').close();render();actions.recycle();
};
actions['parse-episodes']=()=>{const p=project(),text=p.script;actions['script-import']();const ctx=importContext;ctx.sourceId=episodeOwner(p)?.source?.documentId;ctx.area.value=text;for(const [key] of importMetadataFields){ctx.metaInputs[key].value=p[key]||'';ctx.manualMetadata.add(key);}actions['import-check']();};
function renderEpisodeImport(ctx,structure,text){
  structure||={kind:'single',episodes:[],preamble:''};ctx.episodeStructure=structure;ctx.sourceId||=structure.sourceId;
  if(ctx.structureText!==text){ctx.episodeMode=structure.kind==='episodes'?'split':'single';ctx.structureText=text;ctx.episodeChoices=structure.episodes.map(e=>({key:e.key,name:e.name}));}
  const split=ctx.episodeMode==='split';
  return `<section class="episode-import-structure"><h3>分集安排</h3>${structure.episodes.length?`<div class="segmented"><label><input type="radio" name="episodeMode" value="split" ${split?'checked':''}><span>按${structure.kind==='chapters'?'章节':'标题'}建立 ${structure.episodes.length} 集</span></label><label><input type="radio" name="episodeMode" value="single" ${!split?'checked':''}><span>整篇作为一集</span></label></div>`:'<p class="inline-ok">未发现分集标题，整篇作为一集，不额外创建“序章”。</p>'}${structure.kind==='chapters'?'<p class="hint">章节不一定等于成片分集，可选择保留整篇。</p>':''}${split?`<div class="episode-import-parts">${structure.episodes.map(e=>`<div class="episode-import-part"><label><input type="checkbox" data-import-episode="${e.key}" ${ctx.episodeChoices.some(c=>c.key===e.key)?'checked':''}><input type="text" aria-label="分集 ${Number(e.key)+1} 名称" data-import-episode-name="${e.key}" maxlength="200" value="${esc(ctx.episodeChoices.find(c=>c.key===e.key)?.name||e.name)}"></label><small>${e.script.length} 字 · ${{create:'新建',update:'更新已有集',unchanged:'相同内容，跳过'}[e.action]||'新建'}</small><details><summary>查看本集正文</summary><pre class="revision-text">${esc(e.script)}</pre></details></div>`).join('')}</div>${structure.preamble?'<p class="hint">标题前的内容保留在原始材料中，不额外创建一集。</p>':''}`:`<p class="hint">${text.length} 字 · ${ctx.project.activeEpisodeId?'更新「'+esc(ctx.project.episode)+'」，旧正文与镜头保留':'创建第一集并打开'}</p>`}</section>`;
}
function bindEpisodeImport(ctx){
  ctx.box.querySelectorAll('[name="episodeMode"]').forEach(el=>el.onchange=()=>{ctx.episodeMode=el.value;ctx.box.innerHTML=renderEpisodeImport(ctx,ctx.episodeStructure,ctx.area.value);bindEpisodeImport(ctx);updateImportSubmit(ctx);});
  const collect=()=>{ctx.episodeChoices=[...ctx.box.querySelectorAll('[data-import-episode]:checked')].map(el=>({key:el.dataset.importEpisode,name:ctx.box.querySelector(`[data-import-episode-name="${el.dataset.importEpisode}"]`).value}));updateImportSubmit(ctx);};
  ctx.box.querySelectorAll('[data-import-episode],[data-import-episode-name]').forEach(el=>el.onchange=collect);
  ctx.box.querySelectorAll('[data-import-episode-name]').forEach(el=>el.oninput=collect);
  ctx.submit.textContent=ctx.episodeMode==='split'?'确认分集并导入':'导入并打开本集';
}
document.addEventListener('change',async event=>{const el=event.target;if(el.dataset.episodeCheck){el.checked?episodeSelection.add(el.dataset.episodeCheck):episodeSelection.delete(el.dataset.episodeCheck);refreshEpisodeManager();}if(el.matches('[data-episode-plan]')){try{await episodeRequest('switch-plan',{episodeId:project().activeEpisodeId,planId:el.value});toast('已切换分镜方案，原候选保留。');}catch(e){toast(e.message,true);render();}}});
const renderWithEpisodes=render;
render=function(){renderWithEpisodes();if(!state)return;const p=project();if(!p.activeEpisodeId&&['board','export'].includes(page)){$('.content').innerHTML=($('.page-heading')?.outerHTML||'')+($('.compact-nav')?.outerHTML||'')+renderEpisodeEmpty();}if(page==='script'&&episodeLastDeleted.length&&p.recycleBin.some(r=>episodeLastDeleted.includes(r.id)))$('.episode-directory footer')?.insertAdjacentHTML('beforeend','<button class="text-button accent" data-action="episode-undo-delete">撤销删除</button>');
 if(page==='tasks')document.querySelectorAll('.job-card').forEach(decorateEpisodeJobCard);
};
const episodeBaseNewShot=actions['new-shot'];actions['new-shot']=()=>project().activeEpisodeId?episodeBaseNewShot():actions['new-episode']();
const episodeBaseInspection=loadExportInspection;loadExportInspection=()=>project()?.activeEpisodeId?episodeBaseInspection():undefined;
actions['locate-job']=async el=>{const j=jobs.find(j=>j.id===el.dataset.id),p=state.projects.find(p=>p.id===j?.projectId);if(!p)return toast('原项目不存在。');if(j.assetId||j.canvasNodeId||j.operation==='memory'){state.activeProjectId=p.id;changed();navigate(j.canvasNodeId?'canvas':j.assetId?'assets':'script');return;}const eid=j.adoption?.episodeId||j.episodeId,e=p.episodes.find(e=>e.id===eid);if(!e){state.activeProjectId=p.id;render();actions.recycle();return toast('原分集已删除，请先恢复分集。');}state.activeProjectId=p.id;switchEpisode(e.id);const planId=j.adoption?.planId||j.planId;if(planId&&e.plans?.some(x=>x.id===planId)&&e.activePlanId!==planId)await episodeRequest('switch-plan',{episodeId:e.id,planId});shotId=j.targetId;candidateId=undefined;navigate('board');};
function decorateEpisodeJobCard(card){const id=card.querySelector('[data-action="job-detail"]')?.dataset.id,j=jobs.find(j=>j.id===id);if(!j)return;const p=state.projects.find(p=>p.id===j.projectId),e=p?.episodes.find(e=>e.id===j.episodeId);if(p&&(j.assetId||j.canvasNodeId||j.operation==='memory'))return;if(!e){card.querySelector('.job-top')?.insertAdjacentHTML('beforeend',`<span class="status warn">${p?'原分集已删除':'原项目不存在'}</span>`);card.querySelectorAll('[data-kind="apply"],[data-kind="retry"]').forEach(el=>el.disabled=true);const locate=card.querySelector('[data-action="locate-job"]');if(locate){locate.textContent=p?'恢复原分集':'原项目不存在';locate.disabled=!p;}}else if(j.planId&&e.plans?.length>1){const plan=e.plans.find(x=>x.id===j.planId);if(plan)card.querySelector('.job-summary')?.insertAdjacentHTML('beforeend',`<small>方案：${esc(plan.name)}</small>`);}}

actions['episode-migrations']=async()=>{
  await saveNow();const r=await api('/api/episodes/migrations?projectId='+encodeURIComponent(project().id));
  openDialog('整理历史分镜方案',`<p class="hint">把旧版 AI 拆镜创建的独立分集，放回来源集的方案列表。这里只显示能通过原任务确认归属的条目，镜头与候选完整保留。来源集也被勾选时，沿来源关系归入保留的上级分集，各方案独立保留。</p>${r.candidates.map(c=>`<label class="migration-choice"><input type="checkbox" name="migrationIds" value="${esc(c.episodeId)}" checked><span><strong>${esc(c.name)}</strong><small>${c.shots} 镜 → ${esc(c.targetName)} · 本集方案</small></span></label>`).join('')||'<p class="empty">没有发现可确认归属的历史分镜方案。</p>'}`,r.candidates.length?'归入来源集':null,async d=>{await episodeRequest('migrate-plans',{episodeIds:d.getAll('migrationIds')});toast('旧分镜已归入来源集，原独立条目保留在回收站。');});
};
