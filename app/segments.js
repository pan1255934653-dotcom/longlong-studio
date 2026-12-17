'use strict';
// A segment owns a request and its candidates. Its camera plans are editable data.
function segmentViews(s){
 if(s.internalShots)return clone(s.internalShots).map(row=>{for(const k of ['scene','cast','propsText','staging','visualStyle'])if(row[k]===undefined&&s[k])row[k]=s[k];return row;});
 const row={id:'view-'+s.id,duration:s.duration,sourceShotId:s.id};
 for(const k of ['title','source','action','dialogue','opening','ending','framing','sound','scene','timeLayer','transition','function','performance','emotion','cast','propsText','staging','visualStyle','proseNotes'])row[k]=s[k]||'';
 for(const k of ['scriptLink','audioMediaId','audioOffset','speechDuration'])if(s[k]!=null)row[k]=clone(s[k]);
 return [row];
}
function segmentAggregate(rows){return {duration:Math.round(rows.reduce((n,r)=>n+Number(r.duration),0)*1e6)/1e6,
 ...Object.fromEntries(['source','action','dialogue','sound'].map(k=>[k,rows.map(r=>r[k]||'').filter(Boolean).join('\n')])),
 opening:rows[0].opening||'',ending:rows.at(-1).ending||'',framing:[...new Set(rows.map(r=>r.framing).filter(Boolean))].join(' / ')};}
function segmentSetRows(s,rows){
 if(!rows.length)throw new Error('镜头至少保留一个画面。');
 if(rows.some(r=>!Number.isFinite(Number(r.duration))||Number(r.duration)<=0))throw new Error('画面时长需要大于0的秒数。');
 const total=segmentAggregate(rows);if(total.duration>3600)throw new Error('镜头计划时长不能超过3600秒。');
 s.internalShots=rows;Object.assign(s,total);
 if(s.generationDuration<s.duration)delete s.generationDuration;
 s.stale=true;s.staleReason='段内画面已编辑，请核对整段提示词、候选与声音时间。';
 if(s.promptOrigin==='draft'){delete s.prompt;delete s.promptDoc;}
 changed();render();
}
function renderSegmentSummary(p){
 const count=p.shots.reduce((n,s)=>n+segmentViews(s).length,0),duration=p.shots.filter(s=>!isInsertShot(s)).reduce((n,s)=>n+s.duration,0),generated=p.shots.reduce((n,s)=>n+(s.generationDuration||s.duration),0);
 const planned=+duration.toFixed(2),requested=+generated.toFixed(2);
 return `<div class="wb-summary"><strong>镜头 ${p.shots.length}</strong><span>${count} 个画面 · 计划 ${planned} 秒${requested!==planned?' · 生成 '+requested+' 秒':''}</span></div>`;
}
function renderInternalShots(p,s){
 let cursor=0;const rows=segmentViews(s);
 return `<section class="internal-shots"><div class="section-title"><h3>段内分镜 · ${rows.length} 个画面</h3><button class="text-button" data-action="segment-add-view" data-shot="${s.id}">添加画面</button></div>${rows.map((r,i)=>{const start=cursor;cursor+=r.duration;return `<article class="internal-shot"><div class="internal-shot-time"><b>${i+1}</b><span>${+start.toFixed(2)}–${+cursor.toFixed(2)}s</span></div><div class="internal-shot-body"><strong>${esc(r.framing||r.title||'待定画面')}</strong><p>${esc(r.action||'待补充画面与动作')}</p>${r.dialogue?`<p class="internal-dialogue">${esc(r.dialogue)}</p>`:''}<small>${esc([r.scene,r.timeLayer,r.transition].filter(Boolean).join(' · '))}</small>${r.audioMediaId?'<small>保留来源独立音轨，需核对新段声音时间</small>':''}${renderSegmentSourceReview(s,r,i)}</div><div class="internal-shot-actions"><button class="text-button" data-action="segment-edit-view" data-shot="${s.id}" data-index="${i}">编辑画面 ${i+1}</button><button class="text-button" data-action="segment-move-view" data-shot="${s.id}" data-index="${i}" data-dir="-1" ${i?'':'disabled'}>上移</button>${i<rows.length-1?`<button class="text-button" data-action="segment-split" data-shot="${s.id}" data-at="${i+1}">此后分段</button>`:''}</div></article>`;}).join('')}<p class="hint">画面时长用于计划；一个镜头只提交一次视频请求。实际切点以生成出来的画面为准。</p></section>`;
}
function segmentFind(el){return project().shots.find(s=>s.id===el.dataset.shot);}
function segmentInput(label,key,value='',type='text'){return input(label,key,value,type).replace(' required','').replace('type="number"','type="number" step="0.01"');}
function segmentEdit(s,index){
 const rows=segmentViews(s),isNew=index===rows.length,row=isNew?{id:uid(),duration:2,opening:rows.at(-1)?.ending||'',title:'新画面'}:rows[index];
 if(!row)return;
 const before=JSON.stringify(s.internalShots||null),p=project();
 const text=(label,key,lines=2)=>`<label class="field"><span>${label}</span><textarea name="${key}" rows="${lines}">${esc(row[key]||'')}</textarea></label>`;
 openDialog(isNew?'添加段内画面':'编辑段内画面 '+(index+1),`<div class="two-col">${segmentInput('画面名称','title',row.title||'')}${segmentInput('画面时长 / 秒','duration',row.duration,'number')}${segmentInput('场景','scene',row.scene||'')}${segmentInput('时间层 / 如现实、童年闪回','timeLayer',row.timeLayer||'')}${segmentInput('景别与机位','framing',row.framing||'')}${segmentInput('进入本画面的转场','transition',row.transition||'')}</div>${text('画面与动作','action',3)}${text('台词 / 每位说话人一行','dialogue',3)}<div class="two-col">${text('开场状态','opening')}${text('结束状态','ending')}</div>${text('声音安排','sound')}${text('对应原文 / 保留来源文字','source',3)}<p class="hint">保存后按段内内容更新整段摘要。已有手写提示词和候选保留，请核对它们是否仍适用。</p>`,'保存画面',d=>{
  if(project()!==p||!p.shots.includes(s)||JSON.stringify(s.internalShots||null)!==before)throw new Error('镜头已变化，请重新打开编辑。');
  const updated={...row};for(const key of ['title','scene','timeLayer','framing','transition','action','dialogue','opening','ending','sound','source'])updated[key]=d.get(key)||'';
  updated.duration=Number(d.get('duration'));rows[index]=updated;segmentSetRows(s,rows);
 });
 $('#dialog').classList.add('wide-dialog');
}
actions['segment-edit-view']=el=>{const s=segmentFind(el);if(s)segmentEdit(s,Number(el.dataset.index));};
actions['segment-add-view']=el=>{const s=segmentFind(el);if(s)segmentEdit(s,segmentViews(s).length);};
actions['segment-move-view']=el=>{const s=segmentFind(el);if(!s)return;const rows=segmentViews(s),i=Number(el.dataset.index),j=i+Number(el.dataset.dir);if(j<0||j>=rows.length)return;[rows[i],rows[j]]=[rows[j],rows[i]];segmentSetRows(s,rows);};
async function segmentPreview(options){
 await saveNow();const p=project(),r=storyboardSelection(p),request={projectId:p.id,episodeId:p.activeEpisodeId,revision,...options};
 if(r.c&&(r.w||!r.workflowId)){request.targetProviderId=r.providerId;request.targetWorkflowId=r.workflowId;}
 const result=await api('/api/segments/preview',jsonOptions(request));
 openDialog('镜头编排预览',`<div class="segment-preview-summary"><strong>${result.segmentCount} 段 · ${result.internalShotCount} 个画面</strong><p>计划 ${result.previousDuration} → ${result.plannedDuration} 秒${result.durationDelta?`（变化 ${result.durationDelta>0?'+':''}${result.durationDelta} 秒）`:''} · 生成 ${result.generationDuration} 秒</p><p class="hint">${result.durationSchema?'已按所选路线的时长范围编排。':'当前路线未提供时长范围，采用本次填写的容量。'} 保存为新方案，原方案及素材保留。</p></div>${result.warnings.length?`<details class="segment-warnings" open><summary>${result.warnings.length} 项时间与衔接提示</summary>${result.warnings.map(w=>`<p>${esc(w)}</p>`).join('')}</details>`:''}${result.shots.map((s,i)=>`<details class="segment-preview-row"><summary>第 ${i+1} 段 · ${s.duration}s · ${segmentViews(s).length} 个画面 · ${esc(s.title)}</summary>${renderInternalPreview(s)}</details>`).join('')}`,'保存为新方案',async()=>{
  if(project()!==p||dirty||revision!==request.revision)throw new Error('工作区已变化，请重新预览编排。');
  await api('/api/segments/apply',jsonOptions(request));selectedShots.clear();shotId=undefined;candidateId=undefined;await reloadWorkspace();toast('镜头方案已保存。');
 });$('#dialog').classList.add('wide-dialog');
}
function renderInternalPreview(s){let at=0;return segmentViews(s).map(r=>{const start=at;at+=r.duration;return `<div class="segment-preview-camera"><small>${+start.toFixed(2)}–${+at.toFixed(2)}s · ${esc(r.framing||'')}</small><p>${esc(r.action||'')}</p><p>${esc(r.dialogue||'')}</p></div>`;}).join('');}
actions['segment-plan']=()=>{
 const selected=selectedShotList(),count=selected.length||project().shots.length;
 openDialog('重新编排镜头',`<p>将${selected.length?'选中的':'本集'} ${count} 段中的画面按顺序编排；相同场景与时间层优先放在一起。</p>${segmentInput('本次段容量 / 秒；留空沿用模型范围','capacity','', 'number')}<label class="check-inline"><input type="checkbox" name="adjustTiming"> 按发声估时延长过密画面</label><p class="hint">默认保留原稿时长。发声估时只用于提示密度，不能替代试听；预览中会列出总时长变化。段数随内容与容量变化。</p>`,'预览编排',d=>{const capacity=d.get('capacity');setTimeout(()=>segmentPreview({mode:'group',shotIds:selected.map(s=>s.id),...(capacity?{capacity:Number(capacity)}:{}),adjustTiming:!!d.get('adjustTiming')}).catch(e=>toast(e.message,true)),0);});
};
actions['segment-split']=el=>segmentPreview({mode:'split',shotIds:[el.dataset.shot],splitAt:Number(el.dataset.at)});
const segmentLegacySplit=actions['split-shot'];
actions['split-shot']=()=>{const s=currentShot();if(!s.internalShots)return segmentLegacySplit();wbExpandedShot=s.id;render();toast('在段内分镜中选择“此后分段”。');};
actions['merge-shots']=()=>segmentPreview({mode:'merge',shotIds:selectedShotList().map(s=>s.id)});
function segmentDescription(p,s){
 if(s.storyboardText){
  let start=0;const text=[`${p.style||''}，${p.ratio||''}。`,storyboardPlainText([{shots:[s]}])];
  for(const r of s.internalShots||[s]){const from=start;start+=r.duration;const notes=[['timeLayer','时间层'],['transition','转场'],['opening','起态'],['ending','末态']].filter(([k])=>r[k]).map(([k,label])=>`${label}：${r[k]}`);if(notes.length)text.push(`[${+from.toFixed(2)}–${+start.toFixed(2)}秒] ${notes.join('；')}`);}
  return text.join('\n');
 }
 let start=0;return [`${p.style||''}，${p.ratio||''}。生成段：${s.title}；计划时长 ${s.duration} 秒`,...segmentViews(s).map(r=>{const from=start;start+=r.duration;return [`[${+from.toFixed(2)}–${+start.toFixed(2)}秒] ${r.framing||''}`,...[['scene','场景'],['cast','人物'],['propsText','物品'],['staging','站位'],['visualStyle','风格'],['timeLayer','时间层'],['transition','转场'],['opening','起态'],['action','画面与动作'],['dialogue','台词'],['performance','配音表演'],['emotion','情绪'],['sound','声音'],['ending','末态']].filter(([k])=>r[k]).map(([k,label])=>`${label}：${r[k]}`)].join('\n');})].join('\n');
}

function renderSegmentSourceReview(s,r,index){
 const sync=r.scriptSync;if(!sync?.needsReview)return '';
 const attrs=`data-shot="${s.id}" data-index="${index}"`;
 return `<div class="wb-sync"><strong>原文已修改 · 核对这个画面</strong><p>${esc(sync.sourceAfter||'对应原文已删除')}</p>${Object.entries(sync.pending||{}).map(([k,v])=>`<div class="wb-conflict"><b>${esc(wbNames[k]||k)}</b><div class="wb-diff"><p>${esc(r[k]||'')}</p><p>${esc(v.after)}</p></div><button class="text-button" data-action="segment-resolve-source" ${attrs} data-key="${k}" data-choice="keep">保留当前内容</button><button class="text-button" data-action="segment-resolve-source" ${attrs} data-key="${k}" data-choice="use">采用原文更新</button></div>`).join('')}${sync.removed||sync.unresolved?`<button class="text-button" data-action="segment-resolve-source" ${attrs} data-choice="keep-design">保留当前画面设计</button>`:''}</div>`;
}
actions['segment-resolve-source']=el=>{
 const s=segmentFind(el),rows=segmentViews(s),r=rows[Number(el.dataset.index)],sync=r?.scriptSync;if(!sync)return;
 const link=r.scriptLink||={baseline:{},manual:[]};link.baseline||={};link.manual||=[];
 if(el.dataset.choice==='keep-design'){
  const ids=new Set((episodeOwner(project())?.scriptFragments||[]).map(f=>f.id));
  for(const k of ['fragmentIds','contextFragmentIds'])if(link[k])link[k]=link[k].filter(id=>ids.has(id));
  sync.removed=false;sync.unresolved=false;
 }else{
  const k=el.dataset.key,v=sync.pending?.[k];if(!v)return;
  link.baseline[k]=v.after;
  if(el.dataset.choice==='use'){r[k]=v.after;link.manual=link.manual.filter(x=>x!==k);}
  else if(!link.manual.includes(k))link.manual.push(k);
  delete sync.pending[k];
 }
 sync.needsReview=!!sync.removed||!!sync.unresolved||!!Object.keys(sync.pending||{}).length;
 if(!sync.needsReview)delete r.scriptSync;
 segmentSetRows(s,rows);
};
