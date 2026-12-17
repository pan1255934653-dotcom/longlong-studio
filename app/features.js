'use strict';
/* Shared project records power the storyboard, canvas, jobs and edit handoff. */
let jobs=[], serviceConfig={connections:[],workflows:[],plugins:[]}, serviceError='';
let lastJobListRead=null;
function noteJobListRead(){lastJobListRead={session:resourcePollSession,at:Date.now()};}
function jobListReadLabel(job,at=Date.now()){
 if(!jobRunningStatus(job.status)||!lastJobListRead||lastJobListRead.session!==resourcePollSession)return '';
 const seconds=Math.max(0,Math.floor((at-lastJobListRead.at)/1000));
 return seconds<5?'刚刚更新':jobDurationLabel(seconds)+'前更新';
}
function acceptResourcePoll(path,value){
 if(value?.pollSession!==resourcePollSession)return;
 if(value.pollTag)resourcePollTags.set(path,value.pollTag);
 if(path==='/api/jobs')noteJobListRead();
}
function mergePolledJobs(value){
 if(!value?.delta)return value?.jobs||[];
 const removed=new Set(value.removedJobIds||[]),updates=new Map((value.jobs||[]).map(j=>[j.id,j]));
 const merged=jobs.filter(j=>!removed.has(j.id)).map(j=>{const updated=updates.get(j.id);updates.delete(j.id);return updated||j;});
 return [...updates.values(),...merged];
}
// A scoped import is already committed when its receipt arrives. Poll the list
// independently so a refresh outage or a new local edit never replays the upload.
async function refreshScopedWrite(committedRevision){
 if(revision>=committedRevision)return true;
 const canRefresh=()=>!dirty&&!saving&&!conflict&&!wbMutation;
 if(!canRefresh())return false;
 const start=state,at=revision;
 try{
  const value=await api('/api/state',{onlyChanges:true});
  if(!value?.state||state!==start||revision!==at||!canRefresh())return revision>=committedRevision;
  if(value.revision<committedRevision)return false;
  const before=clone(state);
  acceptResourcePoll('/api/state',value);media=value.media||[];revision=value.revision;
  acceptWorkbenchSave(before,value.state);return true;
 }catch{return false;}
}

async function importScopedMedia(file,target,onSaved){
 if(!file||!file.size||file.size>256*1024*1024)throw Error('请选择非空且不超过 256MB 的文件。');
 const importId=uid(),owner=typeof session!=='undefined'&&session.authRequired?session.user?.id:null;
 const metadata=new Blob([JSON.stringify({...target,importId,filename:file.name})]);
 if(metadata.size>1024*1024)throw Error('本次输入记录过大，最多可导入 1MB 的输入说明。');
 const body=new Blob([metadata,file],{type:'application/octet-stream'});
 const send=async()=>{
  if(owner&&session.user?.id!==owner)throw Error('原工作台账号已切换，请用原账号继续。');
  const result=await api('/api/media/attach',{method:'POST',headers:{'X-Longlong-Target-Bytes':String(metadata.size)},body});
  const keys=target.kind==='candidate'?['projectId','episodeId','planId','shotId']:['projectId','episodeId','assetId'];
  if(result?.importId!==importId||result.media?.id!==importId.replaceAll('-','')||!Number.isInteger(result.revision)||keys.some(k=>result[k]!==target[k]))
   throw Error('未收到原导入位置的保存回执。');
  const refreshed=await refreshScopedWrite(result.revision);
  onSaved(result,refreshed);
 };
 await saveNow();
 toast('正在导入 '+file.name+'…');
 try{await send();}
 catch(error){
  if(error.status&&error.status<500)throw error;
  openDialog('核对导入结果',`<p>尚未收到「${esc(file.name)}」的完整回执。恢复连接后可以用同一份文件重试，工作台会核对原目标和已登记的版本。</p>`,'用同一份文件重试',send);
 }
}
let selectedShots=new Set(), assetFilter='all', assetSearch='', taskFilter='all', taskSearch='', taskProjectFilter='current', taskEpisodeFilter='all';
let generationContext=null;
// A snapshot must never be applied to a different project, even through a new switch path.
const jobLabels={queued:'排队中',submitting:'提交中',polling:'远程处理中',downloading:'下载中',done:'已取回',paused:'已暂停',unknown:'状态待确认',failed:'失败',remote_failed:'远程生成失败',poll_failed:'查询中断',download_failed:'下载中断',cancelled:'已取消'};
function batchValidationError(j){const error=j.request?.outputContract?.version==='h3-batch-v1'?j.result?.validationError||'':'';return j.applied&&j.localValidation?.status==='valid'&&j.localValidation?.scope==='split_duration_summary'&&j.localValidation?.previousError===error?'':error;}
function jobValidationMessage(j){
 const error=batchValidationError(j);
 if(j.operation!=='prompt'||!error.startsWith('台词标记缺失、重复或顺序错误'))return error;
 // Explain old stored errors from their own frozen input, never today's shot.
 try{
  const input=(j.request.messages||[]).filter(m=>m.role==='user').map(m=>{try{return JSON.parse(m.content);}catch{return null;}}).find(v=>Array.isArray(v?.dialogueLedger));
  if(!input)return error;
  const value=JSON.parse(j.result.text),body=value.fields?.detailed_description??value.fields?.integrated_multimodal_description??value.prompt;
  if(typeof body!=='string')return error;
  const expected=input.dialogueLedger.map(r=>r.id),actual=[...body.matchAll(/<line:([^>]+)>/g)].map(m=>m[1]);
  const missing=expected.filter(id=>!actual.includes(id)),extra=[...new Set(actual.filter(id=>!expected.includes(id)))],repeated=[...new Set(actual.filter((id,i)=>actual.indexOf(id)!==i))];
  const reasons=[missing.length?'缺少台词标记：'+missing.join('、'):'',extra.length?'多出未定义的台词标记：'+extra.join('、'):'',repeated.length?'重复台词标记：'+repeated.join('、'):''].filter(Boolean);
  if(!reasons.length&&JSON.stringify(actual)!==JSON.stringify(expected))reasons.push('台词标记顺序不符');
  return reasons.length?reasons.join('；')+'。'+(expected.length?'本次应为 '+expected.join(' → ')+'。':'本次没有对白。'):error;
 }catch{return error;}
}
// These are the server's exact messages (service/jobs.py), not display text.
function legacyTimingValidationError(j){return j.operation==='split'&&['生成段duration须等于各internalShots正数时长之和','生成段时长与段内画面合计不一致。'].includes(batchValidationError(j));}
function jobState(j){return j.discarded?'discarded':j.applyStatus==='needs_review'?'needs_review':legacyTimingValidationError(j)?'needs_revalidation':batchValidationError(j)?'validation_failed':j.status;}
function jobStateLabel(j){if(j.discarded&&j.applyStatus==='needs_review')return '已放弃结果 · 引用待复核';return ({needs_review:'引用已变化 · 待复核',discarded:'已放弃结果',needs_revalidation:'时长待重新校验',validation_failed:'内容需修复'})[jobState(j)]||jobLabels[j.status]||j.status;}
function jobElapsedSeconds(j,at=Date.now(),include=jobRunningStatus){
 const events=(j.events||[]).map(e=>({status:e.status,at:Date.parse(e.at)})).filter(e=>Number.isFinite(e.at)).sort((a,b)=>a.at-b.at);
 if(!events.length){const start=Date.parse(j.createdAt);return include===jobRunningStatus&&jobRunningStatus(j.status)&&Number.isFinite(start)?Math.max(0,(at-start)/1000):null;}
 let elapsed=0;
 for(let i=0;i<events.length;i++){
  const e=events[i],end=events[i+1]?.at??(jobRunningStatus(j.status)?at:e.at);
  if(include(e.status))elapsed+=Math.max(0,Math.min(end,at)-e.at);
 }
 return elapsed/1000;
}
function jobDurationLabel(seconds){
 if(seconds===null)return '未知';
 const n=Math.max(0,Math.floor(seconds)),s=n%60,m=Math.floor(n/60)%60,h=Math.floor(n/3600);
 return h?`${h}小时${m}分${s}秒`:n>=60?`${Math.floor(n/60)}分${s}秒`:`${s}秒`;
}
function textJobProgress(j,at=Date.now()){
 const p=j.textProgress,known=Number.isSafeInteger(p?.receivedChars)&&p.receivedChars>=0;
 const chars=known?p.receivedChars:[...String(j.partial||j.result?.text||'')].length;
 const running=jobRunningStatus(j.status),last=Date.parse(p?.lastReceivedAt),gap=Number.isFinite(last)?Math.max(0,(at-last)/1000):null;
 const disconnected=page==='tasks'?!!serviceError:typeof productionFetchError!=='undefined'&&!!productionFetchError;
 let activity=jobStateLabel(j);
 if(running){
  if(disconnected)activity='连接暂时中断，等待状态更新';
  else if(j.status==='queued')activity='排队中';
  else if(p?.phase==='received')activity='回复已收齐，正在整理';
  else if(gap!==null)activity=gap<15?'正在接收回复':`已有 ${jobDurationLabel(gap)}未收到新内容`;
  else activity=chars?'已收到部分正文，等待更新':'等待回复';
 }
 return {elapsed:`已用时间 ${jobDurationLabel(jobElapsedSeconds(j,at))}`,count:`${known&&p.attempt>1?'第 '+p.attempt+' 次回复 · 本次':''}已接收 ${chars.toLocaleString('zh-CN')} 字符`,activity};
}
function mediaJobProgress(j,at=Date.now()){
 const running=jobRunningStatus(j.status),provider=j.request?.provider?.type;
 const disconnected=page==='tasks'?!!serviceError:typeof productionFetchError!=='undefined'&&!!productionFetchError;
 const remote=String(j.remoteStatus||'').toLowerCase(),where=provider==='comfyui'?'生成服务':'云端';
 let activity=jobStateLabel(j),count='';
 if(running){
  activity=({queued:'等待开始',submitting:provider==='plugin'?'本机程序处理中':'正在提交请求',downloading:'正在下载结果',checking:'正在检查结果'})[j.status]||'等待生成结果';
  if(j.status==='polling'){
   const updated=Date.parse(j.remoteStatusAt);
   activity=Number.isFinite(updated)?(['queued','queue','pending','waiting','queueing'].includes(remote)?where+'排队中':['running','processing','in_progress'].includes(remote)?where+'生成中':'等待生成结果'):'正在查询生成状态';
   if(Number.isFinite(updated))count=`状态更新于 ${jobDurationLabel(Math.max(0,(at-updated)/1000))}前`;
   if(Number.isSafeInteger(j.pollRecovery?.attempt)&&j.pollRecovery.attempt>0)activity=`查询暂时中断，正在自动重试（第 ${j.pollRecovery.attempt} 次）`;
  }
  if(disconnected)activity='连接暂时中断，等待状态更新';
 }
 const queued=jobElapsedSeconds(j,at,status=>status==='queued');
 const processing=jobElapsedSeconds(j,at,jobExecutingStatus);
 const elapsed=queued===null?`累计用时 ${jobDurationLabel(jobElapsedSeconds(j,at))}`:
  [queued>0||j.status==='queued'?`排队等待 ${jobDurationLabel(queued)}`:'',processing>0||j.status!=='queued'?`处理用时 ${jobDurationLabel(processing)}`:''].filter(Boolean).join(' · ');
 return {elapsed,count,activity};
}
function jobProgressValues(j,at=Date.now()){return j.kind==='text'?textJobProgress(j,at):mediaJobProgress(j,at);}
// Percentages describe measured file transfer, never an estimate of model execution.
function jobMeasuredProgress(j){
 const p=j.downloadProgress;
 if(j.status!=='downloading'||!Number.isSafeInteger(p?.totalBytes)||p.totalBytes<=0||!Number.isSafeInteger(p.receivedBytes)||p.receivedBytes<0||p.receivedBytes>p.totalBytes)return '';
 return `下载${p.sourceCount>1?' '+p.sourceIndex+'/'+p.sourceCount:''} · ${Math.floor(p.receivedBytes/p.totalBytes*100)}%`;
}
// What a person reads when a job fails. A reason the server already wrote in Chinese stays as it is (it usually
// says what to change); only bare codes, HTTP statuses and raw exceptions become one sentence on what happened and
// what to do. The original stays in the job record and in the job detail for admins.
const jobFailedStatuses=['failed','remote_failed','poll_failed','download_failed','unknown','paused'];
// Provider statuses the server passes through as "<名称> failed [code]：detail" or "远程生成failed：detail".
const jobRawStatusPattern=/\b(failed|error|cancelled|canceled|blocked)\b\s*(\[[^\]]*\])?\s*[：:]/i;
function jobTechnicalError(text){
 const value=String(text||'').trim();if(!value)return false;
 if(!/[一-鿿]/.test(value))return true;
 return /HTTP\s*\d+|[（(]\s*-?\d+\s*[)）]\s*$/.test(value)||jobRawStatusPattern.test(value);
}
// The provider's own reason after the raw status, kept when it is readable Chinese ("内容不合规" says what to change).
function jobProviderReason(text){
 const match=String(text||'').match(jobRawStatusPattern);if(!match)return '';
 const detail=String(text).slice(match.index+match[0].length).trim().replace(/[。.]$/,'');
 return /[一-鿿]/.test(detail)&&!jobTechnicalError(detail)&&!/请用任务号|平台未返回失败原因/.test(detail)?detail:'';
}
function jobPlainError(j,text=j?.error){
 if(!text)return '';
 if(!jobFailedStatuses.includes(j?.status)||!jobTechnicalError(text))return String(text);
 const stage=j.errorStage,category=j.errorCategory,phase=jobPhase(j)?.name,exit=jobExit(j);
 // The sentence names the one button the job shows (app/job-status.js) and what pressing it does.
 const press='点「'+(exit?.label||jobLifecycle.exitLabels.failed)+'」',kind=({image:'图片',audio:'配音'})[j.kind]||'视频';
 // Only a record that proves nothing left the app and nothing was booked can promise no charge.
 const neverSent=phase==='unsent';
 if(category==='cancelled')return '已停止。';
 // The model reached a final failure: asking it again returns the same answer.
 if(phase==='model_failed'){const reason=jobProviderReason(text);return '模型这次没有生成出来'+(reason?'：'+reason+'。':'。')+'可以再试一次。';}
 // The result exists and only the transfer broke: same result, no new charge.
 if(phase==='downloadable')return kind+'已经生成好了，只是下载时断了。'+press+'重新下载，不会多花钱。';
 if(phase==='remote_pending')return ['poll','download'].includes(stage)?'暂时没收到回应，可能还在生成中。'+press+'接着取结果，不会多花钱。':'这次已经发出去了，还没拿到结果。'+press+'接着取结果，不会多花钱。';
 // Without a task number only an admin on the platform can check whether it was accepted.
 if(phase==='submit_unknown')return '这次可能已经发出去了。先找管理员确认没在生成，再'+press+'，否则可能多花一次钱。';
 if(phase==='charged_unsent')return '这次还没发出去。'+press+'接着发，不会多花钱。';
 if(['received','text_partial'].includes(phase))return '已经收到的结果都保留着。'+press+'接着做，不用从头再来。';
 if(neverSent&&stage==='route')return '生成用的机器暂时连不上，这次没有发出去，不会花钱。稍后再试一次；一直不行请联系管理员。';
 if(neverSent)return '这次没有发出去，不会花钱。可以再试一次；一直不行请联系管理员。';
 if(category==='parsing')return '结果的格式没认出来，原始结果已保留。可以再试一次，或请管理员查看。';
 if(category==='network')return '暂时连不上生成服务。请先在任务里核对，一直不行请联系管理员。';
 if(['poll','download'].includes(stage))return '模型这次没有生成出来。可以再试一次。';
 return '生成服务这次没有完成。请先在任务里核对；一直不行请联系管理员。';
}
function jobFailureNotice(j){return jobFailedStatus(j.status)||!!(j.autoAdoptError||batchValidationError(j));}
function jobFailureDeadline(j){
 const event=(j.events||[]).slice().reverse().find(e=>e.status===j.status);
 const stamp=Date.parse(j.errorAt||event?.at||j.updatedAt||j.createdAt);
 return Number.isFinite(stamp)?stamp+5000:0;
}
function jobFailureExpired(j,at=Date.now()){return jobFailureNotice(j)&&at>=jobFailureDeadline(j);}
function jobProgressFieldHidden(j,key,value){
 return !value||key==='elapsed'&&jobElapsedSeconds(j)===null||key==='count'&&!jobRunningStatus(j.status)&&value==='已接收 0 字符';
}
function jobProgressMarkup(j){
 const values={...jobProgressValues(j),percent:jobMeasuredProgress(j),checked:jobListReadLabel(j)},kind=({text:'文字',video:'视频',image:'图片',audio:'配音'})[j.kind]||'生成';
 return `<div class="job-progress" data-job-progress="${esc(j.id)}" aria-label="${kind}任务进度">${Object.entries(values).map(([key,value])=>`<span data-progress-field="${key}"${jobProgressFieldHidden(j,key,value)?' hidden':''}>${esc(value)}</span>`).join('')}</div>`;
}
function progressStructure(markup){
 return markup.replace(/(<span data-progress-field="(?:elapsed|count|activity|percent|checked)")(?: hidden)?>[^<]*(<\/span>)/g,'$1>$2');
}
function refreshJobProgress(){
 if(document.hidden)return;
 const boxes=document.querySelectorAll('[data-job-progress]');if(!boxes.length)return;
 const byId=new Map(jobs.map(j=>[j.id,j]));
 boxes.forEach(box=>{
  const j=byId.get(box.dataset.jobProgress);if(!j)return;
  const values={...jobProgressValues(j),percent:jobMeasuredProgress(j),checked:jobListReadLabel(j)};
  box.querySelectorAll('[data-progress-field]').forEach(node=>{const value=values[node.dataset.progressField];if(node.textContent!==value)node.textContent=value;node.hidden=jobProgressFieldHidden(j,node.dataset.progressField,value);});
 });
}
// Tick only the three text nodes: no network calls, card remounts or focus changes.
setInterval(refreshJobProgress,1000);
function jobCanSaveCandidate(j){return j.status==='done'&&['image','video'].includes(j.kind)&&j.operation==='generate'&&!j.assetId&&!j.canvasNodeId&&!!j.targetId&&!!j.result?.media?.length;}
const retiredJobHint='提示词语言同步已停用，仅保留历史记录';
function jobFidelityComparison(j){const value=j.operation==='prompt'&&j.result?.fidelityComparison;return value?.version===1&&Array.isArray(value.views)?value:null;}
function jobFidelityCandidate(j){return j.operation==='prompt'&&!j.request?.autoApplyPrompt&&(j.request?.sourcePolicy==='storyboard-faithful-v1'||!!jobFidelityComparison(j));}
function jobFidelitySourcePending(j){
 if(j.applied||jobFidelityComparison(j)?.requiresSourceAdoption!==true)return false;
 const review=typeof productionPromptSourceReview==='function'?productionPromptSourceReview(j):null;
 return review?.matches!==true||review.requiresSourceAdoption!==false;
}
const fidelitySourcePendingHint='候选使用了修订后的分镜，请先核对并保存对应分镜，再采用提示词。';
function jobResultActions(j){
 const button=(kind,label)=>`<button class="text-button" data-action="job-action" data-id="${esc(j.id)}" data-kind="${kind}">${label}</button>`;
 if(j.operation==='prompt_localize')return `<span class="hint">${retiredJobHint}</span>`;
 if(j.applied)return '<span class="hint">已保存</span>';
 if(jobRunningStatus(j.status))return '';
 if(jobFidelitySourcePending(j))return '<span class="hint">'+fidelitySourcePendingHint+'</span>';
 if(legacyTimingValidationError(j))return '<span class="hint">按段内画面汇总时长后重新校验</span>'+button('revalidate','重新校验并采用');
 if(j.operation==='split'&&!j.canvasNodeId&&!j.discarded&&j.applyStatus!=='needs_review'&&(jobValidationMessage(j)||j.autoAdoptError||j.applyError))return `<button class="text-button" data-action="storyboard-open-result" data-id="${esc(j.id)}">编辑分镜</button>`+button('revalidate','重新保存');
 if(batchValidationError(j))return `<span class="inline-error">${esc(jobValidationMessage(j))}</span>`+button('retry','重新生成');
 if(j.discarded)return '<span class="hint">结果与媒体保留供审计</span>'+(j.changedReferences?.length?`<button class="text-button" data-action="job-reference-diff" data-id="${esc(j.id)}">查看差异</button>`:'')+(jobCanSaveCandidate(j)?`<button class="text-button" data-action="job-review" data-id="${esc(j.id)}">保留为候选</button>`:button('revalidate','重新校验并采用'));
 if(j.applyStatus==='needs_review')return `<span class="status warn">待复核</span><button class="text-button" data-action="job-reference-diff" data-id="${esc(j.id)}">查看差异</button>`+button('discard','放弃结果')+(jobCanSaveCandidate(j)?`<button class="text-button" data-action="job-review" data-id="${esc(j.id)}">保留为候选</button>`:button('revalidate','重新校验并采用'));
 if(j.status==='done'&&typeof storyboardPendingDraft==='function'&&storyboardPendingDraft(j))return `<button class="text-button" data-action="storyboard-open-result" data-id="${esc(j.id)}">继续编辑分镜</button>`;
 if(j.status==='done'&&j.autoAdopt&&!jobFidelityCandidate(j)&&!j.autoAdoptError&&!j.applyError&&!j.error)return '<span class="hint">正在保存</span>';
 return j.status==='done'||j.kind==='text'&&j.partial?button('apply',j.status==='done'?'保存结果':'保存已收到正文'):'';
}
function jobRecoveryActions(j){
 if(j.operation==='prompt_localize')return '';
 const button=(kind,label)=>`<button class="text-button" data-action="job-action" data-id="${esc(j.id)}" data-kind="${kind}">${label}</button>`;
 // Stopping and the single way forward both come from the lifecycle table (app/job-status.js): the server decided
 // whether picking the original up again or regenerating is safe, and refuses every other recovery.
 const allowed=jobActions(j),exit=jobExit(j);let html='';
 if(allowed.includes('pause'))html+=button('pause','停止等待');
 // Only a job that may have reached the model can still be generating there.
 if(j.status==='paused'&&exit&&!['unsent','charged_unsent'].includes(exit.phase))html+='<span class="hint">已停止等待，模型端可能仍在生成。</span>';
 if(exit)html+=button(exit.action,exit.label);
 if(allowed.includes('cancel'))html+=button('cancel','取消任务');
 return html;
}
function referenceDiffMarkup(result){
 const labels={name:'名称',aliases:'别名',kind:'类型',description:'描述',appearance:'外观',outfit:'服装',voice:'声音描述',layout:'场景布局',scale:'尺寸与材质',shots:'出场位置',needsReference:'是否需要参考',imagePrompt:'生图词',mediaId:'参考图片',audioId:'声音',voiceMediaId:'声音',audioMediaId:'声音',voiceAssetId:'声音归属'};
 const value=v=>v==null||v===''?'未填写':Array.isArray(v)?v.join('、'):typeof v==='boolean'?(v?'是':'否'):typeof v==='object'?JSON.stringify(v):String(v);
 const refs=rows=>rows?.length?rows.map(r=>`<div class="reference-review-media"><strong>${esc(r.name||'参考素材')}</strong>${r.order?`<small>第 ${esc(r.order)} 项</small>`:''}${r.mediaId&&r.media?.mime?renderMedia(r.media):r.media?.name?`<span>${esc(r.media.name)}</span>`:''}</div>`).join(''):'<p class="hint">无参考素材</p>';
 return result.changedReferences?.length?result.changedReferences.map(r=>`<section class="reference-review-change"><h3>${esc(r.name)}</h3>${r.fields?.length?r.fields.map(f=>`<div class="reference-review-field"><strong>${esc(labels[f.field]||f.field)}</strong><div class="production-comparison"><section><span class="hint">生成时</span><pre>${esc(['mediaId','audioId','voiceMediaId','audioMediaId','voiceAssetId'].includes(f.field)?r.before?.[0]?.media?.name||r.before?.[0]?.name||'未设置':value(f.before))}</pre></section><section><span class="hint">现在</span><pre>${esc(['mediaId','audioId','voiceMediaId','audioMediaId','voiceAssetId'].includes(f.field)?r.after?.[0]?.media?.name||r.after?.[0]?.name||'未设置':value(f.after))}</pre></section></div></div>`).join(''):`<div class="production-comparison"><section><span class="hint">生成时</span>${refs(r.before)}</section><section><span class="hint">现在</span>${refs(r.after)}</section></div>${r.baselineAvailable===false?'<p class="hint">旧任务未保存完整字段，无法还原逐字差异。</p>':''}`}</section>`).join(''):'<p class="hint">当前没有影响保存的素材变化，可以直接保存结果。</p>';
}
async function openJobReview(id,error=''){
 const j=jobs.find(j=>j.id===id);if(!j)return toast('任务已不存在。');
 const retired=j.operation==='prompt_localize';
 const running=jobRunningStatus(j.status),ready=!running&&(j.status==='done'||j.kind==='text'&&!!j.partial);
 if(ready&&!j.applied&&!j.discarded&&typeof storyboardPendingDraft==='function'&&storyboardPendingDraft(j))return openGeneratedStoryboardDraft(id);
 const assetPrompt=j.operation==='asset_prompt'&&j.assetId;
 const hasText=!!(j.result?.text||j.partial),hasMedia=!!j.result?.media?.length;
 const validation=jobValidationMessage(j)||(typeof productionAssetFormatError==='function'?productionAssetFormatError(j):'');
 let report=null,previewError='';
 if(j.applyStatus==='needs_review'||j.changedReferences?.length){
  try{report=await api('/api/jobs/'+encodeURIComponent(id)+'/references');}catch(e){previewError=e.message;}
 }
 if(ready&&!retired&&typeof productionPreparePreview==='function'){
  try{await productionPreparePreview(j);}catch(e){previewError=previewError||e.message;}
 }
 const changed=report?.currentlyChanged?.length??report?.changedReferences?.length??0;
 const accept=assetPrompt&&changed&&!j.applied;
 const candidate=jobCanSaveCandidate(j)&&(changed||j.discarded)&&!j.applied;
 const promptOnly=changed&&report.changedReferences.every(r=>r.fields?.length&&r.fields.every(f=>f.field==='imagePrompt'));
 // Raw errors, request details and the full record are for admins; colleagues read the plain sentence only.
 const admin=typeof isAdmin!=='function'||isAdmin();
 const plainJobError=jobPlainError(j),issue=error||previewError||validation||(j.applyStatus==='needs_review'?'':j.autoAdoptError||j.applyError||plainJobError)||(typeof productionErrors!=='undefined'?productionErrors.get(id):''),technical=admin&&issue===plainJobError&&plainJobError!==String(j.error||'')?j.error:'';
 const text=typeof productionResultText==='function'?productionResultText(j):j.result?.text||j.partial||'';
 let preview=assetPrompt&&typeof report?.currentText==='string'?`<div class="production-comparison"><section><span class="production-version-tag">当前稿</span><pre>${esc(report.currentText||'尚无正文')}</pre></section><section><span class="production-version-tag new">本次生成</span><pre>${esc(text)}</pre></section></div>`:typeof productionResultPreview==='function'?productionResultPreview(j,true):'';
 if(!preview&&hasText)preview=`<section><h3>已收到的正文</h3><pre class="production-text-result expanded">${esc(text)}</pre></section>`;
 if(!preview&&hasMedia)preview=`<div class="production-media-results">${j.result.media.map(m=>m.mime?renderMedia(m):`<p class="hint">${esc(m.name||'生成媒体')}：媒体信息不完整，可打开对应位置查看。</p>`).join('')}</div>`;
 if(!preview)preview=`<p class="hint">${running?'结果生成中，收到后可在这里查看。':j.status==='needs_confirm'?'这条旧任务尚未提交。':j.result?.urls?.length||(j.result?.hasEncodedMedia||j.result?.base64?.length)?'结果已返回，下载完成后可预览。':'尚未收到可显示的生成结果。'}</p>`;
 const button=(action,label,extra='',primary=false)=>`<button type="button" class="button ${primary?'primary':'subtle'}" data-action="${action}" data-id="${esc(id)}" ${extra}>${label}</button>`;
 let controls='';
 if(!retired){
  if(ready&&!j.applied){
   if(j.operation==='split'&&!j.canvasNodeId)controls+=button('storyboard-open-result','编辑分镜','',!!validation);
   if(jobFidelitySourcePending(j))controls+=`<p class="hint">${fidelitySourcePendingHint}</p>`;
   else if((!validation||legacyTimingValidationError(j))&&!previewError)controls+=button('job-review-save',accept?'使用本次生图词':candidate?'保留为候选':changed?'重新检查并保存':issue?'重新保存':jobFidelityCandidate(j)?'采用保真候选':'保存结果',`data-kind="${accept?'accept_asset_prompt':candidate?'save_candidate':'revalidate'}"${accept?` data-review-token="${esc(report.reviewToken)}"`:''}`,true);
   if(validation&&j.status==='done')controls+=button('job-action','重新生成','data-kind="retry"');
   if(!j.discarded&&(j.applyStatus==='needs_review'||j.operation==='split'))controls+=button('job-review-discard',assetPrompt?'保留当前稿':'放弃本次结果');
  }
  if(hasText)controls+=button('job-review-copy',jobFidelityCandidate(j)&&jobFidelityComparison(j)?'复制保真候选':'复制生成正文');
  if((hasText||hasMedia)&&typeof productionOutcome==='function')controls+=button('production-next','打开对应位置','data-review="true"');
  controls+=jobRecoveryActions(j);
 }
 const status=retired?retiredJobHint:j.applied?'结果已保存。':candidate?'可将本次结果保留为镜头候选；当前提示词、素材引用和已选用画面保持。':promptOnly?'当前生图词在生成后有修改，请对照选择。':changed?'生成期间内容有变化，请对照后选择。':j.discarded?'本次结果已搁置，仍可查看。':issue?'生成结果需要处理。':ready&&jobFidelityCandidate(j)?'保真候选已保存，尚未采用。当前提示词、分镜和素材保持。':ready?'生成结果已准备好。':jobStateLabel(j);
 openDialog(typeof productionTitle==='function'?productionTitle(j):'生成结果',`<div class="job-review" data-feedback-retain><p class="hint">${esc(status)}</p>${issue?`<p class="inline-error" role="alert">${esc(issue)}</p>${technical?`<details class="job-technical"><summary>技术详情（管理员）</summary><pre>${esc(technical)}</pre></details>`:''}`:''}${running?jobProgressMarkup(j):''}${preview}<div class="job-review-actions">${controls}</div>${accept?'<p class="hint">替换后，当前生图词仍保留在历史版本中。</p>':''}${report?`<details class="job-review-changes" ${changed&&!promptOnly?'open':''}><summary>${promptOnly?'查看生成时的旧稿':changed?'发生了哪些变化':'素材检查'}</summary>${referenceDiffMarkup(report)}</details>`:''}${admin?`<details class="job-review-technical"><summary>技术详情</summary>${typeof templateLabel==='function'&&templateLabel(j.request?.template)?`<p class="hint">${esc(templateLabel(j.request?.template))}</p>`:''}${typeof textCallDetail==='function'?textCallDetail(j):''}<details class="raw-json"><summary>原始记录</summary><pre class="revision-text">${esc(JSON.stringify(j,null,2))}</pre></details></details>`:''}</div>`,null,()=>{});
 $('#dialog').classList.add('wide-dialog');
}
const now=()=>new Date().toISOString();
const jsonOptions=body=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
function parseInputJSON(text,label='文件',kind){
 let value;try{value=JSON.parse(text);}catch{throw new Error(label+'格式不正确，请检查内容后重试。');}
 if(kind==='object'&&(!value||typeof value!=='object'||Array.isArray(value)))throw new Error(label+'需要填写 JSON 对象（如 {}）。');
 if(kind==='array'&&!Array.isArray(value))throw new Error(label+'需要填写 JSON 数组（如 []）。');
 return value;
}
const optionalInput=(label,name,value='',type='text')=>`<label class="field"><span>${label}</span><input name="${name}" type="${type}" value="${esc(value)}"></label>`;
const optionList=(items,value,label='name')=>items.map(i=>`<option value="${esc(i.id)}" ${value===i.id?'selected':''}>${esc(i[label]||i.id)}</option>`).join('');
const workflowOptions=(value,kind)=>optionList(serviceConfig.workflows.filter(w=>!w.disabled&&(!kind||(w.kind||'video')===kind)),value)+serviceConfig.workflows.filter(w=>w.id===value&&(w.disabled||kind&&(w.kind||'video')!==kind)).map(w=>`<option value="${esc(w.id)}" selected disabled>${esc(w.name||w.id)} · ${w.disabled?'已停用':'类型不适用'}，请更换</option>`).join('');
const selectedShotList=()=>project().shots.filter(s=>selectedShots.has(s.id));
function normalizeProject(p) {
  p.script||='';p.scriptRevisions||=[];p.shots||=[];p.assets||=[];p.recycleBin||=[];
  if(!p.episodes?.length&&!p.episodesInitialized) {const id=uid();p.episodes=[{id,name:p.episode||'第 01 集',script:p.script,scriptRevisions:clone(p.scriptRevisions),shots:clone(p.shots)}];p.activeEpisodeId=id;}
  p.episodesInitialized=true;
  if(!p.episodes.length){p.activeEpisodeId=null;p.episode='';p.script='';p.scriptRevisions=[];p.shots=[];}
  else if(!p.activeEpisodeId||!p.episodes.some(e=>e.id===p.activeEpisodeId)){const e=p.episodes[0];p.activeEpisodeId=e.id;p.episode=e.name;p.script=e.script||'';p.scriptRevisions=clone(e.scriptRevisions||[]);p.shots=clone(e.shots||[]);}
  p.canvas||={nodes:[],edges:[],zoom:1,pan:{x:30,y:30}};
  p.canvas.pan||={x:30,y:30};p.canvas.zoom||=1;
  p.assets.forEach(a=>{a.aliases||=[];a.versions||=[];if(a.mediaId&&!a.versions.length){const v={id:uid(),name:'初始版本',description:a.description||'',mediaId:a.mediaId,createdAt:now()};a.versions.push(v);a.currentVersionId=v.id;}if(a.versions.length&&!a.currentVersionId)a.currentVersionId=(a.versions.find(v=>v.mediaId===a.mediaId)||a.versions[0]).id;});
  p.shots.forEach(s=>{s.candidates||=[];s.issues||=[];s.referenceBindings||=[];s.edit||={in:s.trimIn||0,out:s.trimOut??null,audioSource:s.audioMediaId?'independent':s.muteOriginal?'muted':'original',audioMediaId:s.audioMediaId||null,audioOffset:s.audioOffset||0};});
}
function normalizeWorkspace(){state.projects.forEach(normalizeProject);state.templates||={};}
function syncEpisode(p=project()) {if(!p)return;normalizeProject(p);const e=p.episodes.find(e=>e.id===p.activeEpisodeId);if(!e)return;Object.assign(e,{name:p.episode,script:p.script,scriptRevisions:clone(p.scriptRevisions),shots:clone(p.shots)});}
function switchEpisode(id,{local=false}={}) {const p=project();syncEpisode(p);const e=p.episodes.find(e=>e.id===id);if(!e)return;p.activeEpisodeId=id;p.episode=e.name;p.script=e.script||'';p.scriptRevisions=clone(e.scriptRevisions||[]);p.shots=clone(e.shots||[]);shotId=undefined;candidateId=undefined;selectedShots.clear();if(!local)changed();render();}
async function reloadWorkspace(){
  const sessionAtStart=resourcePollSession;
  for(;;){
    if(sessionAtStart!==resourcePollSession)throw new Error('登录身份已变化，请重新打开工作区。');
    if(conflict||dirty||saving)await saveNow();
    if(sessionAtStart!==resourcePollSession)throw new Error('登录身份已变化，请重新打开工作区。');
    const r=await api('/api/state');
    if(sessionAtStart!==resourcePollSession)throw new Error('登录身份已变化，请重新打开工作区。');
    // An edit or save can start while a background operation is fetching state.
    // Reconcile it through the ordinary save path before accepting any snapshot.
    if(conflict||dirty||saving)continue;
    if(r.revision<revision)return;
    const selectedProjectId=state?.activeProjectId;
    state=r.state;if(state.projects.some(p=>p.id===selectedProjectId))state.activeProjectId=selectedProjectId;
    revision=r.revision;media=r.media;acceptResourcePoll('/api/state',r);normalizeWorkspace();render();
    return r;
  }
}
function connectionProbeResult(reply,type){
 if(typeof reply?.ok!=='boolean')return {ok:false,message:'工作台未收到有效的连接检测回执。'};
 const detail=[reply.message,reply.details].find(value=>typeof value==='string' && value.trim());
 let message=detail;
 if(reply.ok && reply.scope==='configuration')message='本机配置已检查；API Key、平台权限与额度尚未验证，未发起生成。';
 if(!message && reply.ok && type==='plugin')message='插件清单可读取，尚未执行生成。';
 if(!message)message=reply.ok?'连接检测通过，生成权限与额度以实际使用结果为准。':'连接检测未通过。';
 return {ok:reply.ok,message};
}

async function loadServices({required=false}={}){const generation=resourcePollSession;try{const [c,j]=await Promise.all([api('/api/catalog'),api('/api/jobs')]);if(generation!==resourcePollSession)return;serviceConfig=c.config||c;serviceConfig.connections||=[];serviceConfig.workflows||=[];serviceConfig.plugins||=[];jobs=j.jobs||[];acceptResourcePoll('/api/jobs',j);serviceError='';}catch(e){if(resourcePollSession===generation)serviceError=e.message;if(required)throw e;}}
// Restore already wrote to the server: refresh both sides independently and report what failed.
async function refreshAfterRestore(){const failed=[];try{await reloadWorkspace();}catch(e){failed.push('工作区');}try{await loadServices();if(serviceError)failed.push('服务配置与任务');}catch(e){serviceError=e.message;failed.push('服务配置与任务');}render();return failed;}
async function refreshJobs(workspaceReceipt){
  const sessionAtStart=resourcePollSession,atRevision=revision;
  try{
    const reuse=workspaceReceipt?.revision===atRevision&&workspaceReceipt?.media===media;
    const [jr,wr]=await Promise.all([api('/api/jobs'),reuse?workspaceReceipt:api('/api/state')]);
    if(resourcePollSession!==sessionAtStart||revision!==atRevision||wr.revision<revision)return;
    jobs=jr.jobs||[];
    if(!reuse){
      media=wr.media||[];
      for(const p of state?.projects||[]){
        const current=wr.state?.projects.find(x=>x.id===p.id);
        if(current){
          p.spent=Math.max(p.spent||0,current.spent||0);
          p.spentUnknown=Math.max(p.spentUnknown||0,current.spentUnknown||0);
        }
      }
    }
    serviceError='';
  }catch(e){
    if(resourcePollSession!==sessionAtStart)return;
    serviceError=e.message;
  }
  if(page==='tasks'){
    if(document.querySelector('.select-menu')?.isConnected)pageRenderPending=true;
    else render();
  }
}
const baseRender=render;
render=function(){if(!state)return;normalizeProject(project());baseRender();const p=project();
  const navigation=$('.side-nav');if(navigation){navigation.insertAdjacentHTML('beforeend',`<button data-action="nav" data-page="canvas" class="${page==='canvas'?'active':''}">${icon('move')}<span>自由生成</span></button>`);}
  $('.compact-nav')?.insertAdjacentHTML('beforeend',`<button data-action="nav" data-page="canvas" class="${page==='canvas'?'active':''}">${icon('move',15)} 自由生成</button>`);
  $('.top-actions')?.insertAdjacentHTML('afterbegin',`<button class="text-button compact-project-button" data-action="projects">${icon('assets',14)} 项目</button>`);
  // Script, 角色和场景 and 分镜出片 carry their own episode controls; export only switches, and only when there is a choice.
  const heading=$('.page-heading');if(heading&&page==='export'&&p.episodes.length>1)heading.insertAdjacentHTML('afterend',`<div class="episode-toolbar"><div class="episode-switch"><span>当前分集</span><select aria-label="切换分集" data-episode-select>${optionList(p.episodes,p.activeEpisodeId)}</select></div></div>`);
  if(page==='canvas')$('h1').textContent='自由生成';
  if(page==='export')queueMicrotask(loadExportInspection);
};
// Preview new results without changing the reference or candidate chosen for production.
const generationPreviews=new Map();
function generationPreview(key,versions,currentId,explicitId){
 const storageKey='longlong:generation-preview:'+key;
 let previous=generationPreviews.get(key);
 if(!previous){try{previous=JSON.parse(localStorage.getItem(storageKey));}catch{}if(!Array.isArray(previous?.seen))previous=null;}
 const find=id=>versions.find(v=>v.id===id),added=versions.filter(v=>v.jobId&&!previous?.seen.includes(v.id));
 const selected=find(explicitId)||(previous&&currentId!==previous.currentId?find(currentId):null)||added.at(-1)||find(previous?.previewId)||find(currentId)||versions.at(-1);
 const next={seen:versions.map(v=>v.id),previewId:selected?.id||null,currentId:currentId||null};
 generationPreviews.set(key,next);
 if(JSON.stringify(previous)!==JSON.stringify(next))try{localStorage.setItem(storageKey,JSON.stringify(next));}catch{}
 return selected;
}
function assetPreviewVersion(p,a,explicitId){
 const current=a.currentVersionId||(a.versions||[]).find(v=>v.mediaId===a.mediaId)?.id;
 return generationPreview(JSON.stringify(['asset',p.id,p.activeEpisodeId||'',a.assetLookId||'',a.id]),a.versions||[],current,explicitId)||{mediaId:a.mediaId};
}
Object.assign(actions,{
 'edit-asset-prompt':el=>Array.from(document.querySelectorAll('[data-asset-prompt-input]')).find(input=>input.dataset.assetPromptInput===el.dataset.id)?.focus({preventScroll:true}),
});

let exportFormat='mp4';
// Two ways to take the film away; the material pack is for the occasional handover and sits under 更多.
const exportFormats={mp4:['成片视频','连好的完整视频，可直接播放或发给别人','导出成片'],jianying:['剪映草稿','带时间线和字幕，导入剪映继续剪','导出剪映草稿'],zip:['素材包','选好的原始素材、镜头清单和字幕','导出素材包']};
const exportAudioLabel=ed=>ed.audioSource==='muted'?'静音':ed.audioSource==='independent'?'独立音轨':'视频原声';
function exportThumb(m){
 if(!m)return '';
 if(m.mime.startsWith('image/'))return `<img src="${esc(mediaURL(m.id))}" alt="" loading="lazy" draggable="false">`;
 return m.mime.startsWith('video/')?`<video muted playsinline preload="metadata" src="${esc(mediaURL(m.id))}#t=0.1" tabindex="-1" aria-hidden="true"></video>`:'';
}
// Which shots are left out, by number: each is one click away; many show the first ones until asked for all.
let exportMissingAll='';
function exportMissing(p,missing){
 const all=exportMissingAll===p.id+'/'+p.activeEpisodeId,no=s=>String(p.shots.indexOf(s)+1).padStart(2,'0'),shown=all?missing:missing.slice(0,8),more=missing.length-shown.length;
 return `<div class="export-missing"><p><strong>还有 ${missing.length} 镜没选</strong>，这次不会导出。点编号去补。</p><div class="export-missing-shots">${shown.map(s=>`<button type="button" class="export-missing-shot" data-action="export-fix-shot" data-id="${esc(s.id)}" title="${esc(s.title)}">${no(s)}</button>`).join('')}${more?`<button type="button" class="text-button" data-action="export-missing-all">另有 ${more} 镜</button>`:''}</div></div>`;
}
// A missing independent audio track is fixed right where it is reported.
function exportAudioFix(s,row){
 if(s?.edit?.audioSource!=='independent'||!/独立音轨/.test(row?.error||''))return '';
 return `<span class="export-shot-fix"><button type="button" class="button subtle small" data-action="export-audio-reimport" data-id="${esc(s.id)}">导入音轨</button><button type="button" class="button subtle small" data-action="export-audio-original" data-id="${esc(s.id)}">改回视频原声</button></span>`;
}
// Order follows 分镜出片: the number is the shot's own, and order is changed there, not here.
function renderExport(p){
 if(!['mp4','jianying'].includes(exportFormat))exportFormat='mp4';
 const chosen=p.shots.filter(s=>s.candidates.some(c=>c.id===s.selectedId)),missing=p.shots.filter(s=>!chosen.includes(s)),audios=media.filter(m=>m.mime.startsWith('audio/'));
 const seconds=Math.round(chosen.reduce((n,s)=>n+(Number(s.duration)||0),0));
 const rows=chosen.map(s=>{
  const c=s.candidates.find(c=>c.id===s.selectedId),m=getMedia(c?.mediaId),ed=s.edit||{},no=String(p.shots.indexOf(s)+1).padStart(2,'0');
  return `<article class="edit-shot export-shot" data-view-key="export:${esc(s.id)}"><div class="export-row"><span class="export-thumb">${exportThumb(m)}<b>${no}</b></span><div class="export-shot-name"><strong>${esc(s.title)}</strong><small data-export-duration="${esc(s.id)}">${esc(s.duration)} 秒 · ${exportAudioLabel(ed)}</small></div></div><details class="export-shot-settings" data-view-key="export-settings:${esc(s.id)}"><summary>裁切与声音${ed.in||ed.out!=null||ed.audioSource&&ed.audioSource!=='original'?' · 已调整':''}</summary><div class="edit-controls"><label>入点 / 秒<input type="number" min="0" step="0.1" data-edit-shot="${s.id}" data-key="in" value="${ed.in||0}"></label><label>出点 / 秒<input type="number" min="0.1" step="0.1" data-edit-shot="${s.id}" data-key="out" placeholder="完整素材" value="${ed.out??''}"></label><label>声音来源<select data-edit-shot="${s.id}" data-key="audioSource"><option value="original" ${!ed.audioSource||ed.audioSource==='original'?'selected':''}>视频原声</option><option value="independent" ${ed.audioSource==='independent'?'selected':''}>独立音轨</option><option value="muted" ${ed.audioSource==='muted'?'selected':''}>静音</option></select></label><label data-audio-track="${esc(s.id)}" ${ed.audioSource==='independent'?'':'hidden'}>独立音轨<select data-edit-shot="${s.id}" data-key="audioMediaId"><option value="">未绑定</option>${optionList(audios,ed.audioMediaId)}</select></label><label data-audio-track="${esc(s.id)}" ${ed.audioSource==='independent'?'':'hidden'}>音轨偏移 / 秒<input type="number" step="0.1" data-edit-shot="${s.id}" data-key="audioOffset" value="${ed.audioOffset||0}"></label><button class="text-button" data-action="import-audio" data-id="${esc(s.id)}">导入音轨</button></div></details></article>`;
 }).join('');
 const formats=['mp4','jianying'].map(id=>`<label class="export-format-option"><input type="radio" name="export-format" value="${id}" data-export-format ${exportFormat===id?'checked':''}><span><strong>${exportFormats[id][0]}</strong><small>${exportFormats[id][1]}</small></span></label>`).join('');
 if(!chosen.length)return `<div class="export-layout export-simple export-empty"><section class="panel export-shots"><div class="empty large"><h3>${p.shots.length?'还没选镜头':'还没有镜头'}</h3><p>${p.shots.length?'去「分镜出片」给镜头选好版本，就能导出。选一镜也能先导出看看。':'先在剧本里拆成镜头，再到「分镜出片」生成画面。'}</p>${p.shots.length?`<button class="button primary" data-action="export-fix-shot" data-id="${esc(p.shots[0].id)}">去分镜出片 ${icon('arrow',14)}</button>`:'<button class="button primary" data-action="nav" data-page="script">去剧本</button>'}</div></section></div>`;
 return `<div class="export-layout export-simple"><section class="panel export-shots" data-feedback-retain><div class="section-title"><h2>本集成片</h2><span id="export-total">已选 ${chosen.length} / ${p.shots.length} 镜${chosen.length?` · 约 ${seconds} 秒`:''}</span><button class="button subtle small" data-action="sequence-preview">预览成片</button></div>${rows}</section><section class="panel export-info" data-view-key="export-info">${missing.length?exportMissing(p,missing):''}<div id="export-inspection" aria-live="polite" data-feedback-retain></div><fieldset class="export-formats"><legend>导出为</legend>${formats}</fieldset><button class="button primary full" data-action="production-save-export" data-export-save>${icon('export',16)} <span>${exportFormats[exportFormat][2]}</span></button><div id="production-export-status" aria-live="polite"></div>${canChooseDownloadLocation()?'':`<p class="hint export-browser-help">内嵌浏览器里下载后，可在下载列表打开文件夹。要选保存位置，点右上角「在浏览器中打开」。<button class="text-button" data-action="production-copy-export-link">复制本页链接</button></p>`}<details class="export-more" data-dismiss-menu><summary>更多</summary><button class="text-button" data-action="production-retry-export" data-format="zip">导出素材包</button>${!sharedWorkspaceMode()&&(typeof isAdmin==='undefined'||isAdmin())?`<button class="text-button" data-action="install-jianying">创建本机剪映草稿</button>`:''}</details></section></div>`;
};
document.addEventListener('change',event=>{
 if(!event.target.matches?.('[data-export-format]')||!exportFormats[event.target.value])return;
 exportFormat=event.target.value;const label=$('[data-export-save] span');if(label)label.textContent=exportFormats[exportFormat][2];
});
// Keep async inspection tied to this page and edit revision; a late response cannot relabel new edits.
let exportInspectionSeq=0;
// What the person needs per shot: how long it plays, or what is wrong with it.
function exportShotLabel(row,ed={}){
  if(row.error)return row.error.replace(/^镜头\d+[：:]\s*/,'');
  const trimmed=Number(ed.in)>0||ed.out!=null&&ed.out!=='';
  const seconds=Math.round(Number(row.duration??row.plannedDuration)*10)/10;
  return `${seconds} 秒${trimmed?'（已裁切）':''} · ${exportAudioLabel(ed)}`;
}
// These describe the material as it is now, so they stay until it changes (data-feedback-retain), unlike one-off errors.
// Colleagues see only what stops the film; the consistency checklist (dialogue, versions) is for admins.
function exportInspectionSummary(result){
  const warnings=[...new Set(result.checklist?.warnings||[])],admin=typeof isAdmin!=='function'||isAdmin();
  const warnHtml=admin&&warnings.length?`<details class="export-check-list"><summary>${warnings.length} 条核对提示（台词/时长/版本）</summary>${warnings.map(w=>`<p class="hint">${esc(w)}</p>`).join('')}<p class="hint">一致性清单随剪映草稿保存；台词检查依据计划，声音可通过预览检查。</p></details>`:'';
  // A shot's own problem is written beside that shot; here only what concerns the whole film.
  const listed=new Set((typeof project==='function'&&project()?.shots||[]).filter(s=>s.candidates?.some(c=>c.id===s.selectedId)).map(s=>s.id));
  const own=new Set(result.rows.filter(row=>row.error&&listed.has(row.shotId)).map(row=>row.error));
  return `${result.errors.filter(error=>!own.has(error)).map(error=>`<p class="inline-error">${esc(error)}</p>`).join('')}${warnHtml}`;
}
async function loadExportInspection(){
  const box=$('#export-inspection');if(page!=='export'||!box)return;
  const seq=++exportInspectionSeq,p=project(),pid=p.id,eid=p.activeEpisodeId;
  const live=()=>seq===exportInspectionSeq&&page==='export'&&box.isConnected&&project().id===pid&&project().activeEpisodeId===eid;
  try{
    await saveNow();if(!live())return;
    const result=await api('/api/export/inspect?project='+encodeURIComponent(pid)+'&episode='+encodeURIComponent(eid));
    if(!live())return;
    updateViewRegion(box,()=>{box.innerHTML=exportInspectionSummary(result);box.dataset.inspected='true';});
    for(const el of document.querySelectorAll('[data-export-duration]')){
      const row=result.rows.find(r=>r.shotId===el.dataset.exportDuration),s=project().shots.find(s=>s.id===el.dataset.exportDuration);
      if(row){const fix=exportAudioFix(s,row);el.textContent=fix?'音轨文件不在了。':exportShotLabel(row,s?.edit);el.classList.toggle('inline-error',!!row.error);
        el.parentElement.querySelector('.export-shot-fix')?.remove();el.insertAdjacentHTML('afterend',fix);}
    }
    const total=$('#export-total');if(total&&result.duration!=null)total.textContent=`已选 ${result.includedShots} / ${result.totalShots} 镜 · 约 ${Math.round(result.duration)} 秒`;
  }catch(error){if(live())box.innerHTML=`<p class="inline-error">检查未完成：${esc(error.message)}</p>`;}
}
function renderSettings(p){return `<div class="settings-layout"><section class="panel settings-panel"><div class="settings-row"><h2>制作设置</h2><div class="inline-actions"><button class="button subtle small" data-action="nav" data-page="plugins">${icon('plug',16)} AI 服务</button><button class="button subtle small" data-action="nav" data-page="prompts">系统提示词</button></div></div><div class="settings-row"><h2>备份与恢复</h2><div class="inline-actions"><button class="button subtle small" data-action="backup-full">完整备份（含媒体，可迁移）</button><button class="button subtle small" data-action="backup">仅项目数据 JSON（不含媒体）</button><button class="button subtle small" data-action="restore-workspace">合并恢复 ZIP / JSON</button></div></div><div class="settings-row"><h2>当前项目</h2><div class="inline-actions"><button class="button subtle small" data-action="archive-project">${p.archived?'恢复项目':'归档项目'}</button><button class="text-button danger" data-action="delete-project">永久删除项目</button></div></div></section></div>`;};

function taskSearchText(j){
  const pr=state.projects.find(p=>p.id===j.projectId),ep=pr?.episodes?.find(e=>e.id===j.episodeId);
  const shot=(pr?.activeEpisodeId===j.episodeId?pr.shots:ep?.shots||pr?.shots||[]).find(s=>s.id===j.targetId);
  const asset=pr?.assets?.find(a=>a.id===j.targetId);
  return [j.id,j.targetId,j.remoteId,j.error,j.kind,j.operation,pr?.name,ep?.name,shot?.title,asset?.name,j.snapshot?.episodeName,j.snapshot?.shot?.title,j.snapshot?.asset?.name].filter(Boolean).join(' ').toLowerCase();
}
const jobKindLabels={text:'文字',image:'图片',video:'视频',audio:'配音'};
const jobOperationLabels={asset_relations:'整理人物与物品关系',reference_align:'补全引用',generate:'生成',split:'分镜方案',novel:'小说改编',assets:'资产提取',asset_prompt:'资产写词',prompt:'视频提示词',prompt_localize:'提示词语言同步（历史）',blocking:'首帧描述',memory:'故事记忆',canvas:'画布执行'};
const jobOperationLabel=op=>jobOperationLabels[op]||(op&&typeof textOperationLabel==='function'?textOperationLabel(op):null)||op||'';
const jobResultOpen=new Set();
document.addEventListener('toggle',e=>{const id=e.target.dataset?.jobResult;if(id)e.target.open?jobResultOpen.add(id):jobResultOpen.delete(id);},true);
function jobPartialSummary(j){
  if(j.status==='done'&&jobFidelityComparison(j))return `<div class="inline-actions"><span class="hint">保真候选已保存</span><button class="text-button" data-action="job-detail" data-id="${esc(j.id)}">查看候选</button></div>`;
  const raw=typeof j.partial==='string'?j.partial:JSON.stringify(j.partial);
  let summary='',data=null;try{data=typeof j.partial==='string'?JSON.parse(j.partial):j.partial;}catch{}
  if(data&&typeof data==='object'&&!Array.isArray(data)){
    if(j.operation==='split'&&Array.isArray(data.shots))summary=`${data.shots.length} 个镜头 · ${data.shots.reduce((n,s)=>n+(Array.isArray(s.internalShots)?s.internalShots.length:0),0)} 个段内画面`;
    else if(j.operation==='novel'&&Array.isArray(data.episodes))summary=`${data.episodes.length} 个分集`;
    else if(j.operation==='assets'&&Array.isArray(data.assets))summary=`${data.assets.length} 项资产`;
    else if(Array.isArray(data.fields))summary='H3 分字段正文';
    else if(typeof data.prompt==='string'&&data.prompt.trim())summary='提示词正文';
  }
  if(!data&&typeof j.partial==='string'){
    const text=j.partial.trim();
    if(text){
      const headings=(text.match(/(?:^|\n)\s*#{0,3}\s*第\s*[0-9一二三四五六七八九十百零两]+\s*[集章回节]/g)||[]).length;
      if(j.operation==='novel')summary=(headings?`已收到 ${headings} 个分集 · `:'改编正文 ')+`${text.length} 字符`;
      else if(j.operation==='split')summary=`分镜正文 ${text.length} 字符（尚未形成完整结构）`;
      else summary=`正文 ${text.length} 字符`;
    }
  }
  const shown=raw.length>4000?raw.slice(0,4000)+'\n…':raw;
  return `<details class="job-result" data-job-result="${esc(j.id)}"${jobResultOpen.has(j.id)?' open':''}><summary>已收到部分结果<span>${esc(summary?summary+' · ':'')}查看原始结果 ${raw.length} 字符</span></summary><pre class="job-partial">${esc(shown)}</pre></details>`;
}
// The task center opens on the current project and grows by pages; a 300-card wall is unreadable and slow to repaint.
const TASK_PAGE_SIZE=30;let taskLimit=TASK_PAGE_SIZE,taskLimitKey='';
function taskProjectScope(){return taskProjectFilter==='current'?(state&&project()?.id||'all'):taskProjectFilter;}
// Keyboard focus moves to the first card just shown; the button itself may disappear with the last page.
actions['task-more']=()=>{const first=taskLimit;taskLimit+=TASK_PAGE_SIZE;render();document.querySelectorAll('.task-panel .job-card')[first]?.querySelector('button')?.focus({preventScroll:true});};
function renderTasks(p){const projectFilter=taskProjectScope(),episodes=projectFilter==='all'?state.projects.flatMap(p=>p.episodes):(state.projects.find(p=>p.id===projectFilter)?.episodes||[]);
 // An episode left over from another project would hide every card while the menu reads "全部分集".
 if(taskEpisodeFilter!=='all'&&!episodes.some(e=>e.id===taskEpisodeFilter))taskEpisodeFilter='all';
 const limitKey=JSON.stringify([projectFilter,taskEpisodeFilter,taskFilter,taskSearch]);if(limitKey!==taskLimitKey){taskLimitKey=limitKey;taskLimit=TASK_PAGE_SIZE;}const list=jobs.filter(j=>(projectFilter==='all'||j.projectId===projectFilter)&&(taskEpisodeFilter==='all'||j.episodeId===taskEpisodeFilter)&&(taskFilter==='all'||jobState(j)===taskFilter)&&(!taskSearch||taskSearchText(j).includes(taskSearch.toLowerCase())));return `<section class="panel task-panel"><div class="task-toolbar"><div class="section-title"><div class="inline-actions"><a class="text-button" href="/api/jobs/ledger" download data-admin-only>导出执行台账</a><button class="button subtle small" data-action="refresh-jobs">${icon('clock',14)} 刷新</button><button class="button primary small" data-action="generate-dialog" data-admin-only>新建任务</button></div></div><div class="collection-toolbar"><select aria-label="任务项目筛选" data-task-project><option value="all">全部项目</option>${optionList(state.projects,projectFilter)}</select><select aria-label="任务分集筛选" data-task-episode><option value="all">全部分集</option>${optionList(episodes,taskEpisodeFilter)}</select><select aria-label="任务状态筛选" data-task-filter><option value="all">全部状态</option>${Object.entries({...jobLabels,needs_review:'待复核',discarded:'已放弃结果',needs_revalidation:'时长待重新校验',validation_failed:'内容需修复'}).map(([v,n])=>`<option value="${v}" ${taskFilter===v?'selected':''}>${n}</option>`).join('')}</select><input class="search-input" data-task-search aria-label="搜索任务" placeholder="搜索任务、镜头或错误" value="${esc(taskSearch)}"><span class="hint">${list.length} / ${jobs.length} 个任务</span></div></div>${serviceError?`<p class="inline-error">${esc(serviceError)}</p>`:''}${list.slice(0,taskLimit).map(j=>{const pr=state.projects.find(x=>x.id===j.projectId),ep=pr?.episodes.find(x=>x.id===j.episodeId),sh=(ep?.shots||pr?.shots||[]).find(s=>s.id===j.targetId);return `<article class="job-card" data-view-key="job:${esc(j.id)}" data-job-running="${jobRunningStatus(j.status)}"><div class="job-top"><span class="status ${['needs_review','needs_revalidation','validation_failed'].includes(jobState(j))?'warn':j.status==='done'?'good':['failed','remote_failed','unknown','download_failed','poll_failed'].includes(j.status)?'warn':'purple'}">${esc(jobStateLabel(j))}</span><strong>${esc(sh?.title||jobOperationLabel(j.operation)||j.kind)}</strong><small>${esc(pr?.name||'原项目不存在')} · ${esc(ep?.name||'')} · ${esc(jobKindLabels[j.kind]||j.kind)}</small><button class="text-button" data-action="job-detail" data-id="${j.id}">详情</button></div><div class="job-summary"><small>${new Date(j.createdAt).toLocaleString('zh-CN')}</small><span>费用 ${j.cost?.actual!=null?esc(j.cost.actual):typeof j.cost==='number'?j.cost:'未知'}</span></div>${j.error?`<p class="inline-error">${esc(jobPlainError(j))}</p>`:''}${j.partial&&!j.applied?jobPartialSummary(j):''}<div class="job-footer">${jobProgressMarkup(j)}<div class="job-actions">${jobRecoveryActions(j)}${jobResultActions(j)}<button class="text-button" data-action="locate-job" data-id="${j.id}">定位镜头</button></div></div></article>`;}).join('')||`<div class="empty large">${typeof isAdmin!=='function'||isAdmin()?'还没有匹配任务。配置连接后，可从本镜、批选或画布创建任务。':'还没有生成记录。'}</div>`}${list.length>taskLimit?`<div class="task-more"><button class="button subtle small" data-action="task-more">显示更多 · 还有 ${list.length-taskLimit} 个</button></div>`:''}</section><section class="panel media-panel" data-admin-only><details class="media-panel-details" data-view-key="task-media"><summary class="section-title"><h2>全部素材</h2><span>${media.length} 个文件</span></summary>${media.map(m=>`<div class="media-row" data-view-key="media:${esc(m.id)}">${icon(m.mime.startsWith('video/')?'studio':'assets',18)}<span>${esc(m.name)}</span><small>${(m.size/1024/1024).toFixed(2)} MB</small><button class="text-button" data-action="media-meta" data-id="${m.id}">检测</button>${m.mime.startsWith('video/')?`<button class="text-button" data-action="media-tool" data-id="${m.id}" data-kind="frame">取帧</button><button class="text-button" data-action="media-tool" data-id="${m.id}" data-kind="audio">提取音频</button>`:''}<a class="text-button" href="${mediaURL(m.id)}" target="_blank" rel="noopener">打开</a></div>`).join('')||'<p class="empty">尚未导入素材。</p>'}</details></section>`;};
const isInsertShot=s=>(s?.shotType||'main')==='insert';
function newShot(data={}) {return {id:uid(),title:'新的镜头',duration:6,action:'',dialogue:'',opening:'',ending:'',framing:'稳定机位',source:'',notes:'',referenceIds:[],referenceBindings:[],candidates:[],selectedId:null,issues:[],edit:{in:0,out:null,audioSource:'original',audioMediaId:null,audioOffset:0},...data};}
function preserveScript(p,label='修改前版本'){if(p.script.trim())p.scriptRevisions.unshift({id:uid(),createdAt:now(),text:p.script,label});}
function parseChapters(text){const lines=text.replace(/\r/g,'').split('\n'),parts=[];let part=null;for(const line of lines){const trimmed=line.trim();if(/^(?:#{1,4}\s*)?(?:第\s*[\d一二三四五六七八九十百千零〇两]+\s*[集章节回]|(?:Episode|EP|Chapter)\s*\d+)/i.test(trimmed)){if(part)parts.push(part);part={name:trimmed.replace(/^#+\s*/,''),script:''};}else if(part)part.script+=(part.script?'\n':'')+line;else if(trimmed){part={name:'序章',script:line};}}if(part)parts.push(part);return parts;}
const DERIVED_RESET=['repairs','generationDuration','prompt','promptDoc','promptVersions','promptParams','splitPlan','blockingPrompt','blockingPromptVersions','trimIn','trimOut','edit','audioMediaId','audioVersions','audioOffset','muteOriginal'];
function derivedShot(base,extra){
  const q=clone(base);for(const k of DERIVED_RESET)delete q[k];
  return newShot({...q,candidates:[],selectedId:null,issues:[],stale:true,staleReason:'由拆分/合并产生：请核对剧情分配，按目标模型重新预览生成时长与写词',...extra});
}
function splitDurations(total,count){
  if(!Number.isInteger(count)||count<2||count>20)throw new Error('请输入2到20之间的整数。');
  if(!Number.isFinite(total)||total<=0)throw new Error('原镜时长无效。');
  const ms=Math.round(total*1000),base=Math.floor(ms/count);
  if(Math.abs(ms/1000-total)>1e-9)throw new Error('请先把原镜时长调整到最多三位小数，再按毫秒拆分。');
  if(base<100)throw new Error('每段不足0.1秒，请减少段数。');
  return Array.from({length:count},(_,n)=>(n===count-1?ms-base*(count-1):base)/1000);
}
function timelineMillis(value,label){
  const n=Number(value),ms=Math.round(n*1000);
  if(!Number.isFinite(n)||n<0||Math.abs(n*1000-ms)>1e-6)throw new Error(label+'需要非负秒数且最多三位小数，请先调整。');
  return ms;
}
function shotDialogueText(s){
  const silent=value=>/^(?:无(?:对白|台词|配音)|不(?:说话|发声)|no\s+(?:dialogue|speech)|none)[。.!！]?$/i.test(String(value||'').trim());
  const notes=row=>String(row.proseNotes||'').split('\n').some(silent);
  const voiceRows=row=>[...String(row.proseNotes||'').matchAll(/^\s*配音指令\s*[:：]\s*([^|｜\n]+?)[|｜]([^\n]*)$/gm)].flatMap(m=>{
    const speech=m[2].match(/(?:^|[|｜])\s*对白\s*[:：]\s*(.+?)(?=\s*[|｜]\s*(?:状态|语气特点|VoiceID|语言)\s*[:：]|$)/);
    return speech&&!silent(m[1])&&!silent(speech[1])&&m[1].trim()!=='无'?[m[1].trim()+'：'+speech[1].trim()]:[];
  });
  const raw=String(s.dialogue||''),rows=s.internalShots||[],aggregate=rows.map(r=>r.dialogue||'').filter(Boolean).join('\n');
  if(raw.trim()&&(!rows.length||raw.trim()!==aggregate.trim()))return silent(raw)?'':raw;
  if(s.dialogueExplicitlySilent||notes(s))return '';
  if(!rows.length)return voiceRows(s).join('\n');
  const turns=[],directions=[],words=value=>{const text=String(value).replace(/^\s*\[[^\]]+\]\s*/,'').trim(),pairs={'“':'”','「':'」','『':'』','"':'"'};return text.length>=2&&pairs[text[0]]===text.at(-1)?text.slice(1,-1).trim():text;};
  rows.forEach((r,i)=>{
    if(r.dialogue?.trim()){if(!silent(r.dialogue))turns.push({view:i+1,line:r.dialogue});}
    voiceRows(r).forEach(line=>directions.push({view:i+1,line}));
  });
  voiceRows(s).forEach(line=>directions.push({view:rows.length+1,line}));
  for(const turn of directions){
    const text=words(turn.line.replace(/^[^：]+：/,'')),matches=rows.flatMap((r,i)=>[...String(r.action||'').matchAll(/“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"/gs)].some(m=>words(m[0])===text)?[i+1]:[]);
    if(matches.length===1)turn.view=matches[0];
    const r=rows[turn.view-1];if(r&&(r.dialogue?.trim()||r.dialogueExplicitlySilent||notes(r)))continue;
    turns.push(turn);
  }
  return turns.sort((a,b)=>a.view-b.view).map(t=>t.line).join('\n');
}
function dialogueParts(text){
  const turns=[],value=String(text||'');let start=0,quote=null;
  for(let i=0;i<value.length;i++){
    const ch=value[i];
    if(quote){if(ch===quote)quote=null;}
    else if('“「『"'.includes(ch))quote=({'“':'”','「':'」','『':'』','"':'"'})[ch];
    else if(ch==='\n'||(';；'.includes(ch)&&/^\s*[^：:；;\n]{1,60}[：:]/.test(value.slice(i+1)))){turns.push(value.slice(start,i));start=i+1;}
  }
  turns.push(value.slice(start));
  return turns.map(x=>x.trim()).filter(x=>x&&x!=='无对白').map(l=>{const m=l.match(/^([^：:]{1,60})[：:](.*)$/s);return m?{who:m[1].trim(),say:m[2].replace(/\s+/g,'')}:{who:'',say:l.replace(/\s+/g,'')};});
}
function checkDialogueSplit(original,pieces){
  const grouped=turns=>{const groups=[];for(const t of turns){const last=groups.at(-1);if(last&&last.who===t.who)last.say+=t.say;else groups.push({...t});}return groups;};
  if(JSON.stringify(grouped(dialogueParts(original)))!==JSON.stringify(grouped(pieces.flatMap(dialogueParts))))
    throw new Error('各段台词须按原顺序、原说话人逐字拼回原文，不增删、重复或改标点；一句拆到两段时，每段都需保留说话人。');
}
function applyShotSplit(s,pieces){
  const p=project(),i=p.shots.indexOf(s);if(i<0)throw new Error('原镜已经变化，请重新打开拆分。');
  const durs=splitDurations(Number(s.duration),pieces.length);checkDialogueSplit(s.dialogue,pieces.map(x=>x.dialogue));
  const ms=durs.map(x=>Math.round(x*1000)),starts=ms.map((_,k)=>ms.slice(0,k).reduce((a,b)=>a+b,0)),ids=durs.map(()=>uid());
  const moves=p.shots.filter(x=>isInsertShot(x)&&x.insertFor===s.id).map(x=>{
    const at=timelineMillis(x.insertAt,'插镜起点'),len=timelineMillis(x.duration,'插镜时长');
    const k=starts.findIndex((st,n)=>at>=st&&at<st+ms[n]);
    if(!Number.isFinite(at)||!Number.isFinite(len)||len<=0||k<0||at-starts[k]+len>ms[k])
      throw new Error('插镜「'+x.title+'」跨越拆分点或时间无效，请先调整它的起点或时长再拆分。');
    return [x,ids[k],(at-starts[k])/1000];
  });
  const origin=isInsertShot(s)?timelineMillis(s.insertAt,'插镜起点'):0;
  const parts=ids.map((id,k)=>derivedShot(s,{id,title:s.title+' · '+(k+1),duration:durs[k],action:pieces[k].action,dialogue:pieces[k].dialogue,keyActions:k===0?clone(s.keyActions||[]):[],opening:k===0?s.opening:'',ending:k===durs.length-1?s.ending:'',derivedFrom:[s.id],...(isInsertShot(s)?{insertAt:(origin+starts[k])/1000,muteOriginal:s.muteOriginal!==false}:{})}));
  recycle('shot',s,{originalIndex:i,reason:'拆分来源'});
  moves.forEach(([x,id,at])=>{x.insertFor=id;x.insertAt=at;});
  p.shots.splice(i,1,...parts);shotId=parts[0].id;selectedShots.delete(s.id);changed();render();
}
function openShotSplit(){
  const s=currentShot();if(!s)return;
  const drafts=[{action:s.action||'',dialogue:s.dialogue||''}];
  openDialog('拆分当前镜头',`<p class="hint">这是结构拆分，请手动分配各段剧情。原动作和台词默认只放在第1段；各段台词须按原顺序和说话人拼回原文、不重复。原镜连同候选保留在回收站，新镜需重新预览生成时长和写词。</p><label class="field"><span>拆成几镜</span><input name="count" type="number" min="2" max="20" value="2" required></label><div id="split-rows"></div>`,'拆分',d=>{
    const count=Number(d.get('count'));splitDurations(Number(s.duration),count);
    if($('#split-rows').children.length!==count)throw new Error('段数刚变化，请检查各段内容后再确认。');
    applyShotSplit(s,Array.from({length:count},(_,k)=>({action:String(d.get('action'+k)||'').trim(),dialogue:String(d.get('dialogue'+k)||'').trim()})));
  });
  const drawRows=n=>{
    const box=$('#split-rows');box.querySelectorAll('.split-row').forEach((r,k)=>{drafts[k]={action:r.querySelector('[name^=action]').value,dialogue:r.querySelector('[name^=dialogue]').value};});
    const errorBox=$('#dialog .dialog-error');let durs;try{durs=splitDurations(Number(s.duration),n);}catch(e){errorBox.textContent=e.message;errorBox.hidden=false;return;}errorBox.hidden=true;errorBox.textContent='';
    box.innerHTML=durs.map((duration,k)=>`<section class="split-row"><h3>第 ${k+1} 段 · ${duration} 秒</h3><label class="field"><span>第 ${k+1} 段动作</span><textarea name="action${k}" rows="3">${esc(drafts[k]?.action||'')}</textarea></label><label class="field"><span>第 ${k+1} 段台词</span><textarea name="dialogue${k}" rows="3">${esc(drafts[k]?.dialogue||'')}</textarea></label></section>`).join('');
  };
  $('#dialog').classList.add('wide-dialog');drawRows(2);
  $('#dialog [name=count]').oninput=e=>{const n=Number(e.target.value);if(Number.isInteger(n)&&n>=2&&n<=20)drawRows(n);};
}

function recycle(kind,payload,extra={}){const p=project(),ep=p.episodes.find(e=>e.id===p.activeEpisodeId);p.recycleBin.unshift({id:uid(),kind,payload:clone(payload),deletedAt:now(),episodeId:p.activeEpisodeId,planId:ep?.activePlanId||ep?.id+'-plan',...extra});}
const ASSET_VOICE_KEYS=['audioId','voiceMediaId','audioMediaId'];
function voiceLabel(value){
 let name=String(value||'').normalize('NFKC').trim(),mode='dialogue';
 if(['旁白','旁白声音','全篇旁白','叙述旁白','narrator','narration'].includes(name.toLowerCase()))return {name:'旁白',mode:'narration'};
 if(/内心|心声|心里|独白|\(旁白\)/.test(name))mode='inner';
 else if(/画外|出画|镜外|(?:\s|(?<=[\u3400-\u9fff])|\()VO(?:\)|\s|$)/i.test(name))mode='offscreen';
 else if(/(?:\s|(?<=[\u3400-\u9fff])|\()OS(?:\)|\s|$)/i.test(name))mode='inner';
 name=name.replace(/\((?:OS|VO|内心[^)]*|心声|画外[^)]*|独白|旁白)\)/gi,'').trim();
 name=name.replace(/\((?!(?:童年|少年|青年|成年|老年|幼年|幼童)\))[^)]*\)/g,'').trim();
 for(let i=0;i<3;i++){
  const old=name;name=name.replace(/(?:声音|音色|配音)$/,'').trim();
  if(['旁白','全篇旁白','叙述旁白','narrator','narration'].includes(name.toLowerCase()))return {name:'旁白',mode:'narration'};
  const marker=name.match(/(?:\s|(?<=[\u3400-\u9fff]))(OS|VO)$/i);
  if(marker){if(mode==='dialogue')mode=marker[1].toUpperCase()==='OS'?'inner':'offscreen';name=name.slice(0,marker.index).trim();}
  for(const suffix of ['内心独白','内心旁白','内心声','心声','画外音','画外对白','旁白'])if(name.endsWith(suffix)&&name!==suffix){if(mode==='dialogue')mode=suffix.startsWith('画外')?'offscreen':'inner';name=name.slice(0,-suffix.length).trim();break;}
  if(old===name)break;
 }
 if(['旁白','全篇旁白','叙述旁白','narrator','narration'].includes(name.toLowerCase()))return {name:'旁白',mode:'narration'};
 return {name,mode};
}
function voiceOwner(p,a){const seen=new Set();while(a?.voiceOwnerId&&!seen.has(a.id)){seen.add(a.id);const next=p.assets.find(x=>x.id===a.voiceOwnerId);if(!next)break;a=next;}return a;}
function assetVoice(a){for(const key of ASSET_VOICE_KEYS)if(a?.[key])return {key,value:a[key]};return a?.voiceAssetId?{key:'voiceAssetId',value:a.voiceAssetId}:null;}
function setAssetVoice(a,v){for(const key of [...ASSET_VOICE_KEYS,'voiceAssetId'])delete a[key];if(v)a[v.key]=v.value;}
function characterVoiceAssets(p,a){
  const name=String(a.name||'').trim().toLowerCase();
  return p.assets.filter(v=>v.kind==='voice'&&(v.voiceOwnerId===a.id||v.id===a.voiceAssetId||[v.name,...(v.aliases||[])].some(n=>String(n).trim().toLowerCase()===name)));
}
function characterVoiceAsset(p,a){
  if(a.voiceAssetId){const explicit=p.assets.find(v=>v.id===a.voiceAssetId&&v.kind==='voice'&&!v.legacySpeechMode);if(explicit)return explicit;}
  const matches=characterVoiceAssets(p,a).filter(v=>!v.legacySpeechMode);return matches.find(v=>v.mediaId)||matches[0]||null;
}
function standaloneVoiceAsset(p,a){return a.kind==='voice'&&voiceOwner(p,a).id===a.id&&!p.assets.some(c=>c.kind==='character'&&characterVoiceAssets(p,c).includes(a));}
function resolvedVoiceMedia(p,a){
  a=voiceOwner(p,a);
  if(a.kind==='voice')return a.mediaId||null;
  const direct=ASSET_VOICE_KEYS.map(k=>a[k]).find(Boolean);
  return direct||characterVoiceAsset(p,a)?.mediaId||null;
}
function assetVoiceDescription(p,a){a=voiceOwner(p,a);return a.voice||characterVoiceAsset(p,a)?.voice||characterVoiceAsset(p,a)?.description||(a.kind==='voice'?a.description:a.description?'根据人物设定设计自然中文音色：'+Array.from(a.name||'').slice(0,32).join('')+'。'+Array.from(a.description).slice(0,420).join(''):'')||'';}
function assetVoiceVersions(p,a){
  a=voiceOwner(p,a);
  const records=a.kind==='voice'?p.assets.filter(v=>v.kind==='voice'&&voiceOwner(p,v).id===a.id):characterVoiceAssets(p,a),versions=[...(a.kind==='voice'?[]:a.voiceVersions||[])];
  for(const r of records){const items=[...(r.versions||[]),...(r.mediaId?[{mediaId:r.mediaId,name:'已导入声音'}]:[])];versions.push(...items.map(v=>({...v,...(r.legacySpeechMode?{legacySpeechMode:r.legacySpeechMode}:{})})));}
  if(a.kind==='character')for(const k of ASSET_VOICE_KEYS)if(a[k])versions.push({mediaId:a[k],name:'人物声音样本'});
  const seen=new Set();return versions.filter(v=>v.mediaId&&!seen.has(v.mediaId)&&seen.add(v.mediaId));
}
function setCharacterVoice(p,a,mediaId,details={}){
  const versions=assetVoiceVersions(p,a);
  if(!versions.some(v=>v.mediaId===mediaId))versions.push({id:uid(),name:'导入声音',mediaId,createdAt:now(),...details});
  a.voiceVersions=versions;a.audioId=mediaId;
  delete a.voiceMediaId;delete a.audioMediaId;
}
function assetVoiceMarkup(p,a){
  const mid=resolvedVoiceMedia(p,a),audio=getMedia(mid),ready=audio?.mime.startsWith('audio/'),description=assetVoiceDescription(p,a);
  const status=ready?'已设置':mid?'声音文件不可用':a.voiceAssetId&&!characterVoiceAsset(p,a)?'关联已移除':'尚未设置';
  return `<section class="asset-voice" aria-label="${esc(a.name)}的声音"><div class="asset-voice-heading"><strong>${a.kind==='character'?'角色声音':'声音样本'}</strong><span>${status}</span></div><p class="hint">${p.narratorVoiceId===a.id?'全篇旁白 · ':''}音色全篇共用${a.kind==='character'?'，内心声沿用此音色':''}。</p>${description?`<p class="asset-voice-description" title="${esc(description)}">${esc(description)}</p>`:''}${ready?`<audio controls preload="none" src="${mediaURL(mid)}" aria-label="试听${esc(a.name)}的原声"></audio>`:''}<div class="asset-voice-tools">${ready&&(a.kind==='character'||p.narratorVoiceId!==a.id)?`<button class="text-button" data-action="voice-inner-preview" data-id="${esc(a.id)}">试听内心声</button>`:''}<button class="text-button" data-action="project-voice-settings">全篇声音设置</button></div><div class="asset-voice-actions"><button class="button subtle small" data-action="asset-voice-generate" data-id="${esc(a.id)}">生成音色</button><button class="button subtle small" data-action="${a.kind==='character'?'asset-audio':'asset-add-version'}" data-id="${esc(a.id)}">${ready?'更换声音':'导入声音'}</button></div><button class="text-button" data-action="asset-voice-settings" data-id="${esc(a.id)}">声音描述与版本${assetVoiceVersions(p,a).length?' · '+assetVoiceVersions(p,a).length:''}</button></section>`;
}
function remapOverrides(overrides,from,to){let hit=false;for(const name of Object.keys(overrides||{}))if(overrides[name]===from){overrides[name]=to;hit=true;}return hit;}
const referenceIdentity=r=>JSON.stringify([r.assetId,r.versionId||'',r.mediaId||'',r.role||'',r.description||'']);
function mergeAssetInto(p,target,source,voiceChoice){
  if(!target||!source||target.id===source.id)throw new Error('请选择两个不同资产。');
  const kind=target.kind||'character';
  if(kind!==(source.kind||'character'))throw new Error('只能合并同类资产。');
  const tm=resolvedVoiceMedia(p,target),sm=resolvedVoiceMedia(p,source),conflict=!!(tm&&sm&&tm!==sm);
  if(conflict&&!['target','source'].includes(voiceChoice))throw new Error('两个资产的声音不同，请选择保留哪一个作为当前声音。');
  const useSource=!!sm&&(!tm||(conflict&&voiceChoice==='source'));
  // Preserve the original source before normalization or any reference changes.
  const snapshot=clone(source),at=now(),versionMap=new Map();
  if(kind==='character'){
    const seen=new Set();target.voiceVersions=[...assetVoiceVersions(p,target),...assetVoiceVersions(p,source)].filter(v=>!seen.has(v.mediaId)&&seen.add(v.mediaId));
  }
  syncEpisode(p);
  const have=new Map(target.versions.map(v=>[v.id,v]));
  for(const v of source.versions){
    const duplicate=have.get(v.id);
    if(duplicate?.mediaId===v.mediaId)continue;
    const copy=clone(v);
    if(duplicate){copy.id=uid();copy.mergedFrom={assetId:source.id,versionId:v.id};versionMap.set(v.id,copy.id);}
    target.versions.push(copy);have.set(copy.id,copy);
  }
  for(const e of p.episodes){
    const ids=episodeAssetIds(p,e.id),included=ids.has(source.id)||ids.has(target.id);
    for(const key of ['assetIds','excludedAssetIds'])if(e[key])e[key]=[...new Set(e[key].map(id=>id===source.id?target.id:id))];
    remapOverrides(e.sceneAssetLinks,source.id,target.id);
    if(included)includeEpisodeAsset(p,target.id,e.id);
  }
  for(const [eid,look] of Object.entries(source.episodeLooks||{})){
    if(!target.episodeLooks?.[eid])(target.episodeLooks||={})[eid]=clone(look);
    else (target.lookHistory||=[]).push({episodeId:eid,...clone(look),mergedFrom:source.id});
  }
  if(source.lookHistory?.length)(target.lookHistory||=[]).push(...clone(source.lookHistory));
  target.aliases=[...new Set([...target.aliases,source.name,...source.aliases])].filter(x=>x&&x!==target.name);
  if(kind==='voice'){
    if(useSource){
      if(tm)(target.mergeHistory||=[]).push({replacedVoice:{mediaId:target.mediaId,currentVersionId:target.currentVersionId},from:source.id,at});
      target.mediaId=source.mediaId;target.currentVersionId=versionMap.get(source.currentVersionId)||source.currentVersionId;
    }else if(conflict)(target.mergeHistory||=[]).push({droppedVoice:{mediaId:source.mediaId,currentVersionId:versionMap.get(source.currentVersionId)||source.currentVersionId},from:source.id,at});
  }else if(useSource){
    if(tm)(target.mergeHistory||=[]).push({replacedVoice:assetVoice(target),from:source.id,at});
    setAssetVoice(target,assetVoice(source)||{key:'audioId',value:sm});
  }else if(conflict)(target.mergeHistory||=[]).push({droppedVoice:assetVoice(source),from:source.id,at});
  const voiceUsers=p.assets.filter(a=>a.id!==source.id&&a.voiceAssetId===source.id);
  for(const a of voiceUsers)a.voiceAssetId=target.id;
  for(const a of p.assets)if(a.voiceOwnerId===source.id)a.voiceOwnerId=target.id;
  if(p.narratorVoiceId===source.id)p.narratorVoiceId=target.id;
  // Each active plan has a working copy; skip its stored mirror, not other plans
  // that happen to reuse the same shot IDs.
  const shots=p.episodes.flatMap(e=>[
    ...(e.id===p.activeEpisodeId?p.shots:e.shots||[]),
    ...(e.plans||[]).filter(plan=>plan.id!==e.activePlanId).flatMap(plan=>plan.shots||[])
  ]);let touched=0;
  for(const s of shots){let hit=false;
    for(const r of boundRefs(s))if(r.assetId===source.id){r.assetId=target.id;r.name=target.name;r.versionPinned=true;if(versionMap.has(r.versionId))r.versionId=versionMap.get(r.versionId);hit=true;}
    if(hit){const seen=new Set();s.referenceBindings=boundRefs(s).filter(r=>{const key=referenceIdentity(r);if(seen.has(key))return false;seen.add(key);return true;});}
    if(s.referenceIds?.includes(source.id)){s.referenceIds=[...new Set(s.referenceIds.map(id=>id===source.id?target.id:id))];hit=true;}
    if(remapOverrides(s.assetOverrides,source.id,target.id))hit=true;
    if(s.promptDoc&&typeof PromptModel!=='undefined'){PromptModel.sync(s,PromptModel.remap(s.promptDoc,source.id,target,versionMap));}
    if(hit){s.stale=true;s.staleReason='资产「'+source.name+'」已合并到「'+target.name+'」：请重新预览';touched++;}
  }
  recycle('asset',snapshot,{reason:'合并来源',mergedInto:target.id});
  p.assets=p.assets.filter(a=>a.id!==source.id);syncEpisode(p);
  for(const e of p.episodes){const active=(e.plans||[]).find(plan=>plan.id===e.activePlanId);if(active)active.shots=clone(e.shots||[]);}
  return {touched,voiceUsers:voiceUsers.length};
}
function assetFormSnapshot(p,base,eid,key){
 const view=assetView(p,base,eid),look=base.episodeLooks?.[eid]?.id||null;
 if(key==='voiceAssetId'){
  const binding=assetVoice(base),value=binding?.key==='voiceAssetId'?binding.value:'';
  return {value,token:JSON.stringify(binding),label:binding?(p.assets.find(x=>x.id===value)?.name||'当前人物声音'):'自动匹配同名声音'};
 }
 if(key==='aliases'){const aliases=base.aliases||[];return {value:aliases.join('，'),token:JSON.stringify(aliases)};}
 const value=String(view[key]||'');return {value,token:assetFormValue(key,value),look};
}
function assetFormValue(key,value){
 if(key==='aliases')return JSON.stringify(value.split(/[,，、\n]/).map(x=>x.trim()).filter(Boolean));
 if(key==='voiceAssetId')return JSON.stringify(value?{key,value}:null);
 return key==='description'?value:value.trim();
}
function showAssetFormConflicts(rows,opened,pending){
 const box=$('#dialog [data-asset-conflicts]');if(!box)return;
 box.innerHTML=rows.map(({key,label,live})=>`<div class="field"><strong>${esc(label)} · 当前共享值</strong><span style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(live.label??live.value)||'（空）'}</span><div><button class="button subtle small" type="button" data-field="${key}" data-use="shared">采用共享值</button> <button class="button subtle small" type="button" data-field="${key}" data-use="mine">保留我的修改</button></div></div>`).join('');
 box.onclick=e=>{
  const button=e.target.closest('button[data-field]');if(!button)return;
  const {key,live}=rows.find(r=>r.key===button.dataset.field),field=box.closest('form').elements.namedItem(key);
  opened[key]=live;pending.delete(key);
  if(button.dataset.use==='shared'){
   if(field.tagName==='SELECT'&&![...field.options].some(o=>o.value===live.value))field.add(new Option(live.label,live.value));
   field.value=live.value;
  }
  button.closest('.field').remove();
 };
}
function assetDetailFields(a){const area=(label,name,value,rows)=>`<label class="field"><span>${label}</span><textarea name="${name}" rows="${rows}">${esc(value||'')}</textarea></label>`;return (ASSET_DETAIL_FIELDS[a.kind]||[]).map(([k,l])=>area(l,k,a[k],2)).join('')+area('生图提示词 / 采用写词任务后自动填入，可手动修改','imagePrompt',a.imagePrompt,5);}
function editAssetDialog(asset){
 const p=project(),pid=p.id,eid=p.activeEpisodeId,id=asset.id,kind=asset.kind,a=assetView(p,asset,eid);
 const labels={name:'名称',aliases:'别名',description:'稳定特征与用途',...(kind!=='voice'?{voiceAssetId:'绑定声音',imagePrompt:'生图提示词'}:{}),...Object.fromEntries(ASSET_DETAIL_FIELDS[kind]||[])};
 const opened=Object.fromEntries(Object.keys(labels).map(k=>[k,assetFormSnapshot(p,asset,eid,k)]));
 const pending=new Map(),direct=ASSET_VOICE_KEYS.some(k=>asset[k]);
 const voiceFields=kind==='voice'?`<label class="field"><span>声音归属与音色</span><textarea name="voice" rows="3">${esc(a.voice||'')}</textarea></label>`:`<label class="field"><span>绑定声音</span><select name="voiceAssetId"><option value="">${direct?'保留当前人物声音':'自动匹配同名声音'}</option>${optionList(p.assets.filter(v=>v.kind==='voice'),opened.voiceAssetId.value)}</select></label>${assetDetailFields(a)}`;
 openDialog('编辑资产与绑定',input('名称','name',a.name)+optionalInput('别名（逗号分隔）','aliases',opened.aliases.value)+textInput('稳定特征与用途','description',a.description||'')+voiceFields+'<div data-asset-conflicts></div>','保存资产',data=>{
  const projectNow=state.projects.find(x=>x.id===pid),base=projectNow?.assets.find(x=>x.id===id);
  if(!base||base.kind!==kind||!episodeAssetOwner(projectNow,eid))throw Error('原资产或分集已移除。表单中的文字可以复制。');
  const edits={},conflicts=[];
  for(const [key,label] of Object.entries(labels)){
   if(!data.has(key))continue;
   const raw=String(data.get(key)||''),mine=assetFormValue(key,raw),start=opened[key];
   if(mine===assetFormValue(key,start.value))continue;
   const live=assetFormSnapshot(projectNow,base,eid,key);
   if(mine===live.token){pending.delete(key);continue;}
   const replaced=assetVisualFields.includes(key)&&start.look&&start.look!==live.look;
   if(live.token!==start.token||replaced)conflicts.push({key,label,live});
   else edits[key]=key==='aliases'?JSON.parse(mine):key==='voiceAssetId'?raw:mine;
  }
  if(conflicts.length){showAssetFormConflicts(conflicts,opened,pending);throw Error('其他窗口已修改'+conflicts.map(r=>'「'+r.label+'」').join('、')+'。请选择要保留的值，再保存；你的输入还在。');}
  if('name' in edits){
   if(!edits.name)throw Error('请填写资产名称。');
   if(kind==='voice'&&projectNow.narratorVoiceId!==id&&voiceLabel(edits.name).mode==='narration')throw Error('旁白统一从「更多 → 全篇声音设置」管理。');
  }
  if(edits.voiceAssetId&&!projectNow.assets.some(v=>v.kind==='voice'&&v.id===edits.voiceAssetId))throw Error('所选声音已移除，请重新选择。');
  if(Object.keys(edits).length){
   if('voiceAssetId' in edits){
    if(kind==='character')base.voiceVersions=assetVoiceVersions(projectNow,base);
    setAssetVoice(base,edits.voiceAssetId?{key:'voiceAssetId',value:edits.voiceAssetId}:null);
   }
   for(const key of ['name','aliases','voice'])if(key in edits){if(key==='voice'&&!edits.voice)delete base.voice;else base[key]=edits[key];}
   const delta=Object.fromEntries(Object.entries(edits).filter(([key])=>assetVisualFields.includes(key)));
   if(Object.keys(delta).length){
    const marker=kind==='character'?'outfit':kind==='scene'?'layout':'scale';
    const record=kind!=='voice'&&marker in delta?makeEpisodeLook(projectNow,base,{...delta,name:'本集版本'},eid):Object.assign(ensureAssetVisualRecord(projectNow,base,eid),delta);
    if('imagePrompt' in delta){record.imagePrompt=delta.imagePrompt;record.imagePromptOrigin='manual';delete record.imagePromptJobId;}
   }
   // These values are now our own local draft. If transport fails the employee may
   // edit or undo them before retrying; they are not evidence of a peer change.
   for(const key of Object.keys(edits)){opened[key]=assetFormSnapshot(projectNow,base,eid,key);pending.set(key,opened[key].token);}
   changed();render();
  }
  // A failed network save keeps this dialog open. An unchanged retry must still await that save.
  if(sharedWorkspaceMode())return saveNow().then(()=>{
   if(!pending.size)return;
   // A lost response followed by a 409 can legally merge back a peer value, even
   // after a 200. Do not close until the acknowledged workspace contains our intent.
   const saved=workspaceSaveBases.get(revision)?.projects.find(x=>x.id===pid),target=saved?.assets.find(x=>x.id===id);
   if(!target||!episodeAssetOwner(saved,eid))throw Error('未在保存回执中找到原资产或分集，表单已保留。');
   const missed=[];
   for(const [key,token] of pending){
    const live=assetFormSnapshot(saved,target,eid,key);
    if(live.token!==token)missed.push({key,label:labels[key],live});
    else pending.delete(key);
   }
   if(missed.length){showAssetFormConflicts(missed,opened,pending);throw Error('共享工作区保存的值与你提交的不同。请选择要保留的值，再保存；你的输入还在。');}
  });
 },{readOnlyWhileSaving:true});
}
const ASSET_DETAIL_FIELDS={character:[['appearance','外貌 / 脸、发型、体型、年龄段'],['outfit','当前造型 / 服装与配饰'],['voice','声音要点']],scene:[['layout','固定布局 / 门窗、朝向、通路、光源']],prop:[['scale','材质与尺寸 / 与手掌比例']],voice:[['voice','声音归属与音色']]};
Object.assign(actions,{
  'open-episode':el=>{$('#dialog').close();switchEpisode(el.dataset.id);},
  'rename-episode':el=>{const p=project(),ep=p.episodes.find(e=>e.id===el.dataset.id);$('#dialog').close();openDialog('重命名分集',input('名称','name',ep.name),'保存',d=>{ep.name=d.get('name');if(ep.id===p.activeEpisodeId)p.episode=ep.name;changed();render();});},
  'move-episode':el=>{const p=project(),i=p.episodes.findIndex(e=>e.id===el.dataset.id),j=i+Number(el.dataset.dir);if(j<0||j>=p.episodes.length)return;[p.episodes[i],p.episodes[j]]=[p.episodes[j],p.episodes[i]];changed();$('#dialog').close();actions['manage-episodes']();render();},
  'import-storyboard':()=>actions['import-preview']({dataset:{kind:'storyboard'}}),
  'script-generate':()=>openGeneration({operation:'split'}),
  'extract-assets':()=>openGeneration({operation:'assets'}),
  'restore-revision':el=>{const p=project(),v=p.scriptRevisions.find(v=>v.id===el.dataset.id);const text=v.text;preserveScript(p,'恢复前版本');p.script=text;changed();render();},
  'toggle-shot':el=>{selectedShots.has(el.dataset.id)?selectedShots.delete(el.dataset.id):selectedShots.add(el.dataset.id);render();},
  'copy-shots':el=>{
    const p=project(),items=el?.dataset.current?[currentShot()].filter(Boolean):selectedShotList(),idMap=new Map(),pairs=[];
    for(const s of items){
      const copy=clone(s);copy.id=uid();idMap.set(s.id,copy.id);copy.title+=' · 副本';copy.derivedFrom=[s.id];
      const candidateIds=new Map();
      copy.candidates.forEach(c=>{const id=uid();candidateIds.set(c.id,id);if(copy.selectedId===c.id)copy.selectedId=id;copy.issues.forEach(i=>{if(i.candidateId===c.id)i.candidateId=id;});c.id=id;});
      copy.issues.forEach(i=>i.id=uid());
      pairs.push([s,copy]);
    }
    let overlap=0;
    for(const [,copy] of pairs)if(isInsertShot(copy)&&copy.insertFor){if(idMap.has(copy.insertFor))copy.insertFor=idMap.get(copy.insertFor);else overlap++;}
    for(const [s,copy] of pairs)p.shots.splice(p.shots.indexOf(s)+1,0,copy);
    changed();render();toast('已复制 '+items.length+' 个镜头，候选媒体保持关联。'+(overlap?overlap+' 个插镜副本仍叠在原主镜同一位置，请调整起点或删除。':''));
  },
  'split-shot':openShotSplit,
  'merge-shots':()=>{
    const p=project(),list=selectedShotList();if(list.length<2)return;
    const mains=list.filter(s=>!isInsertShot(s)),mainIds=new Set(mains.map(s=>s.id));
    if(mains.length<2)return toast('至少选择两个主镜；插镜会随所属主镜一起保留。');
    const orphan=list.find(s=>isInsertShot(s)&&!mainIds.has(s.insertFor));
    if(orphan)return toast('插镜「'+orphan.title+'」的主镜未选中，请一起选中或取消该插镜。');
    const track=p.shots.filter(s=>!isInsertShot(s)),pos=mains.map(s=>track.indexOf(s));
    if(pos.some((v,k)=>k&&v!==pos[k-1]+1))return toast('只能合并主轨上相邻的主镜。');
    const offset=new Map();let totalMs=0,moves;
    try{
      for(const s of mains){offset.set(s.id,totalMs);totalMs+=timelineMillis(s.duration,'主镜时长');}
      moves=p.shots.filter(x=>isInsertShot(x)&&mainIds.has(x.insertFor)).map(x=>[x,(offset.get(x.insertFor)+timelineMillis(x.insertAt,'插镜起点'))/1000]);
    }catch(e){return toast(e.message,true);}
    const total=totalMs/1000;if(total<=0||total>3600)return toast('合并时长需要在0到3600秒之间，请调整后重试。');
    const merged=derivedShot({},{title:mains.map(s=>s.title).join(' + '),duration:total,action:mains.map(s=>s.action).filter(Boolean).join('\n\n'),dialogue:mains.map(s=>s.dialogue).filter(Boolean).join('\n'),opening:mains[0].opening,ending:mains.at(-1).ending,source:mains.map(s=>s.source).join('\n'),derivedFrom:mains.map(s=>s.id),referenceBindings:clone([...new Map(mains.flatMap(boundRefs).map(r=>[referenceIdentity(r),r])).values()]),shotType:'main',insertFor:null});
    const i=p.shots.indexOf(mains[0]);
    mains.forEach(s=>recycle('shot',s,{originalIndex:p.shots.indexOf(s),reason:'合并来源'}));
    moves.forEach(([x,at])=>{x.insertAt=at;x.insertFor=merged.id;});
    p.shots=p.shots.filter(s=>!mainIds.has(s.id));p.shots.splice(i,0,merged);selectedShots.clear();shotId=merged.id;changed();render();
  },
  'recycle-shots':()=>{const p=project(),list=selectedShotList();list.forEach(s=>recycle('shot',s,{originalIndex:p.shots.indexOf(s)}));p.shots=p.shots.filter(s=>!selectedShots.has(s.id));selectedShots.clear();changed();render();toast('已移入回收站，可随时恢复。');},
  'asset-filter':el=>{assetFilter=el.dataset.id;render();},
  'edit-asset':el=>editAssetDialog(project().assets.find(a=>a.id===el.dataset.id)),
  'upload-asset':el=>{actions['asset-add-version'](el);},
  'asset-use-shots':el=>{const p=project(),base=p.assets.find(a=>a.id===el.dataset.id),a=base&&assetView(p,base),list=selectedShotList();if(!list.length)return toast('先在分镜出片勾选镜头。');if(!a||!getMedia(a.mediaId)?.mime.startsWith('image/'))return toast('当前资产没有可用参考图，请先导入或生成图片。');list.forEach(s=>{s.referenceBindings=s.referenceBindings.filter(r=>r.assetId!==a.id);s.referenceBindings.push(assetBinding(a));});changed();toast('已更新 '+list.length+' 镜的资产引用。');},
  'recycle-asset':el=>{const p=project(),a=p.assets.find(x=>x.id===el.dataset.id);recycle('asset',a);p.assets=p.assets.filter(x=>x.id!==a.id);for(const v of p.assets)if(v.voiceOwnerId===a.id)delete v.voiceOwnerId;if(p.narratorVoiceId===a.id)delete p.narratorVoiceId;changed();render();toast('资产已回收；已有镜头保留参考快照。');},
  'merge-assets':()=>{
    const p=project();if(p.assets.length<2)return toast('至少需要两个资产。');
    const sameKind=id=>{const target=p.assets.find(a=>a.id===id);return p.assets.filter(a=>a.id!==id&&(a.kind||'character')===(target?.kind||'character'));},first=p.assets[0].id;
    openDialog('合并重复资产',`<label class="field"><span>保留的资产</span><select name="target">${optionList(p.assets,first)}</select></label><label class="field"><span>合入的资产（只列同类）</span><select name="source">${optionList(sameKind(first),'')}</select></label><label class="field"><span>双方声音不同时</span><select name="voice"><option value="">请选择（无冲突时不用选）</option><option value="target">保留目标声音</option><option value="source">改用来源声音</option></select></label><p class="hint">别名、造型版本、声音及所有分集的引用和名称映射都会合入保留条目；镜头已选旧图保持原版本。合并声音资产时，绑定它们的人物将使用所选当前声音。来源进回收站；恢复来源不会撤销本次改挂。</p>`,'合并',d=>{
      const target=p.assets.find(a=>a.id===d.get('target')),source=p.assets.find(a=>a.id===d.get('source'));
      if(!target||!source)throw new Error('请选择保留资产和同类的合入资产。');
      const result=mergeAssetInto(p,target,source,d.get('voice'));changed();render();toast('已合并，'+result.touched+' 个镜头已更新引用'+(result.voiceUsers?'，'+result.voiceUsers+' 个资产的声音已改挂':'')+'，请重新预览。');
    });
    $('#dialog [name=target]').onchange=e=>{$('#dialog [name=source]').innerHTML=optionList(sameKind(e.target.value),'');$('#dialog [name=voice]').value='';};
    $('#dialog [name=source]').onchange=()=>{$('#dialog [name=voice]').value='';};
  },
  'move-ref':el=>{const r=boundRefs(currentShot()),i=Number(el.dataset.index),j=i+Number(el.dataset.dir);if(j<0||j>=r.length)return;[r[i],r[j]]=[r[j],r[i]];changed();render();},
  'refresh-bindings':()=>{const s=currentShot(),p=project();s.referenceBindings=boundRefs(s).map(r=>{const a=assetView(p,p.assets.find(a=>a.id===r.assetId));return a?.mediaId?{...assetBinding(a),bindingId:r.bindingId,role:r.role}:r;});changed();render();},
  'batch-prompt':async()=>{const p=project();await saveNow();const r=await api('/api/compile',jsonOptions({projectId:p.id,episodeId:p.activeEpisodeId,shotIds:selectedShotList().map(s=>s.id),kind:'video'}));openDialog('批量编译结果',`<div class="compiled-list">${(r.items||[]).map(item=>`<article><h3>${esc(p.shots.find(s=>s.id===item.shotId)?.title||item.shotId)}</h3><pre class="prompt-text">${esc(item.prompt)}</pre>${item.warnings?.length?`<p class="hint">${esc(item.warnings.join('；'))}</p>`:''}<p class="hint">${(item.references||[]).map(ref=>`${esc(ref.type)} ${esc(ref.slot)}：${esc(ref.name)}`).join(' / ')}${item.voices?.length?'<br>声音：'+item.voices.map(v=>`${esc(v.name)} → 说话人${esc(v.speaker)}`).join(' / '):''}</p></article>`).join('')}</div>`,'下载提示词 JSON',()=>downloadJSON(r,p.name+'_批量提示词.json'));},
  'generate-dialog':el=>openGeneration({current:el?.dataset.current,selected:el?.dataset.selected}),
  'go-connections':()=>{$('#dialog').close();navigate('plugins');},
  'refresh-services':async()=>{await loadServices();render();},
  'refresh-jobs':refreshJobs,
  'job-reference-diff':el=>openJobReview(el.dataset.id),
  'job-review':el=>openJobReview(el.dataset.id),
  'job-review-copy':async el=>{const j=jobs.find(j=>j.id===el.dataset.id);if(!j)return;await copyText(typeof productionResultText==='function'?productionResultText(j):j.result?.text||j.partial||'');toast('生成正文已复制。');},
  'job-review-save':async el=>{
    const id=el.dataset.id,action=el.dataset.kind;if(jobFidelitySourcePending(jobs.find(j=>j.id===id)||{}))return toast(fidelitySourcePendingHint);el.disabled=true;
    try{
      await saveNow();
      const r=await api('/api/jobs/'+encodeURIComponent(id)+'/action',jsonOptions({action,...(action==='accept_asset_prompt'?{reviewToken:el.dataset.reviewToken}:{})}));
      if(!r.job?.applied)throw Error(r.job?.applyError||'结果尚未保存。');
      await refreshJobs(await reloadWorkspace());$('#dialog').close();render();toast(action==='accept_asset_prompt'?'已使用本次生图词，原稿保留在历史版本中。':action==='save_candidate'?'已保留为镜头候选，可在分镜出片预览。':'结果已保存。');
    }catch(error){await refreshJobs();await openJobReview(id,error.message);}
    finally{el.disabled=false;}
  },
  'job-review-discard':async el=>{el.disabled=true;try{await api('/api/jobs/'+encodeURIComponent(el.dataset.id)+'/action',jsonOptions({action:'discard'}));await refreshJobs();$('#dialog').close();render();toast('已保留当前内容，本次结果仍可从任务中找回。');}finally{el.disabled=false;}},
  'job-action':async el=>{
    const action=el.dataset.kind,j=jobs.find(job=>job.id===el.dataset.id);
    if(['apply','revalidate'].includes(action)&&jobFidelitySourcePending(j||{}))return toast(fidelitySourcePendingHint);
    // A regenerated media job runs straight away. The server rechecks the original and marks it replaced,
    // so a second click or an old page gets the same new job back.
    const body={action,...(action==='retry'&&j?.kind!=='text'?{submitDirectly:true}:{})};
    const execute=async()=>{
      if(['apply','revalidate'].includes(action))await saveNow();
      let workspaceReceipt;
      try{
        await api('/api/jobs/'+encodeURIComponent(el.dataset.id)+'/action',jsonOptions(body));
        if(['apply','revalidate'].includes(action))workspaceReceipt=await reloadWorkspace();
      }finally{await refreshJobs(workspaceReceipt);render();}
      toast(action==='discard'?'结果已放弃，原结果和媒体保留。':['apply','revalidate'].includes(action)?'校验通过，结果已采用。':'任务状态已更新。');
    };
    // Ask first unless the lifecycle table proves the original never reached the provider.
    if(action==='retry'&&jobExit(j||{})?.risk!==false)return openDialog('重新生成', '<p>将用原来的内容新建一个任务。原任务可能已经发到模型那边，重新生成可能多花一次钱。</p>', '仍要重新生成',execute);
    return execute();
  },
  'job-detail':el=>openJobReview(el.dataset.id),
  'media-meta':async el=>{const r=await api('/api/media-meta',jsonOptions({mediaId:el.dataset.id})),m=r.metadata||r;const rows=[['可读取',m.readable===true?'是':m.readable===false?'否':'未确认'],['时长',Number.isFinite(m.duration)?m.duration+' 秒':'未提供'],['画面尺寸',m.width&&m.height?m.width+' × '+m.height:'无视频画面'],['音轨数量',m.audioTracks??'未提供'],['视频编码',m.videoCodec||'无'],['音频编码',(m.audioCodecs||[]).filter(Boolean).join('、')||'无']];openDialog('素材检测',`<dl class="media-metadata">${rows.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl><details><summary>完整技术信息</summary><pre class="revision-text">${esc(JSON.stringify(m,null,2))}</pre></details>`,null,()=>{});},
  'media-tool':async el=>{if(el.dataset.kind==='frame'){openDialog('从视频取帧',optionalInput('时间 / 秒','time','0','number'),'提取图片',async d=>{const r=await api('/api/media-tools',jsonOptions({action:'frame',mediaId:el.dataset.id,time:Number(d.get('time'))}));if(r.media)media.push(r.media);render();toast('图片已保存到全部素材。');});}else {const r=await api('/api/media-tools',jsonOptions({action:'audio',mediaId:el.dataset.id}));if(r.media)media.push(r.media);render();toast('音频已保存到全部素材。');}},
});
let sequencePreview=null;
function releaseSequencePreview(){
  const run=sequencePreview;sequencePreview=null;if(!run)return;
  run.controller.abort();run.dialog.removeEventListener('close',run.onClose);
  if(run.video){run.video.pause();run.video.removeAttribute('src');run.video.load();}
  if(run.url)URL.revokeObjectURL(run.url);
}
const nativeDownloads=new Map();
function cancelNativeDownloads(){
 for(const request of nativeDownloads.values()){
  request.cancelled=true;
  request.stop?.(new Error('账号已退出。请在浏览器下载列表检查已开始的文件。'));
 }
}
// The browser streams the attachment. The cookie is the fast path, with a
// small session-scoped status request for gateways that strip the receipt.
function downloadNotice(name,message,confirmReceipt,stopWaiting){
 const box=document.createElement('section');box.className='panel download-notice';
 box.innerHTML='<strong></strong><p role="status"></p><div><button type="button" class="button small">下载列表里已看到</button> <button type="button" class="button subtle small">停止等待</button></div>';
 $('strong',box).textContent=name;$('p',box).textContent=message;
 const buttons=box.querySelectorAll('button');
 buttons[0].onclick=confirmReceipt;buttons[1].onclick=stopWaiting;
 $('#download-notices').append(box);
 return box;
}
function canChooseDownloadLocation(){return typeof window.showSaveFilePicker==='function';}
async function saveDownloadToFile(handle,path,owner,request,onProgress){
 const controller=new AbortController();let writer,reader;
 request.stop=error=>controller.abort(error);
 const checkAccount=()=>{if(request.cancelled||owner!==(typeof session==='undefined'?'':session.user?.id||''))throw Error('下载账号已切换，请重新下载。');};
 try{
  checkAccount();
  const response=await fetch(path,{credentials:'same-origin',cache:'no-store',redirect:'error',headers:owner?{'X-Longlong-User':owner}:{},signal:controller.signal});
  if(!response.ok){let data;try{data=await response.json();}catch{}throw Error(data?.error||'下载失败（'+response.status+'），请重试。');}
  if(!response.body||!response.headers.get('Content-Disposition')?.includes('attachment'))throw Error('服务未返回下载文件，请重新登录后重试。');
  checkAccount();writer=await handle.createWritable();reader=response.body.getReader();
  let received=0;const total=Number(response.headers.get('Content-Length'))||0;
  while(true){
   const {done,value}=await reader.read();checkAccount();if(done)break;
   await writer.write(value);received+=value.byteLength;onProgress?.({received,total});
  }
  if(total&&received!==total)throw Error('文件传输不完整，请重新下载。');
  checkAccount();await writer.close();writer=null;
  return {saved:true,name:handle.name,bytes:received};
 }catch(error){controller.abort();try{await writer?.abort();}catch{}throw error;}
 finally{try{reader?.releaseLock();}catch{}request.stop=null;}
}
function downloadEndpoint(path,name,projectScoped=true,{onProgress,chooseLocation=false}={}){
 const owner=typeof session==='undefined'?'':session.user?.id||'';
 const key=JSON.stringify([owner,path]);
 const existing=nativeDownloads.get(key);if(existing)return existing.promise;
 const request={cancelled:false};
 const changedAccount=()=>request.cancelled||owner!==(typeof session==='undefined'?'':session.user?.id||'');
 const work=(async()=>{
  // Open within the original click, before workspace saving consumes user activation.
  let handle;
  if(chooseLocation&&canChooseDownloadLocation()){
   try{handle=await window.showSaveFilePicker({suggestedName:name,startIn:'downloads'});}
   catch(error){
    if(error.name==='AbortError')return {cancelled:true};
    if(!['SecurityError','NotAllowedError','NotSupportedError'].includes(error.name))throw error;
   }
  }
  if(changedAccount())throw Error('下载账号已切换，请重新下载。');
  if(projectScoped||dirty||saving)await saveNow();
  if(handle)return saveDownloadToFile(handle,path,owner,request,onProgress);
  if(changedAccount())throw Error('下载账号已切换，请确认当前账号后再下载。');
  return new Promise((resolve,reject)=>{
   const token=uid(),cookie='longlong_download_'+token,frame=document.createElement('iframe');
   const query=new URLSearchParams({downloadToken:token,downloadName:name});
   if(owner)query.set('downloadUser',owner);
   let settled=false,poll,timeout,checking=false,probeController=null,unknownSince=0,nextStatus=Date.now()+3000;
   let notice=null,serverPrepared=false;
   const finish=error=>{
    if(settled)return;settled=true;clearInterval(poll);clearTimeout(timeout);probeController?.abort();
    document.cookie=cookie+'=; Max-Age=0; Path=/; SameSite=Strict';
    frame.removeEventListener('load',loaded);frame.removeEventListener('error',failed);
    // A header receipt arrives BEFORE the body. Removing this browsing context
    // here can cancel a WebView's attachment transfer. Keep it until page unload.
    if(error)frame.remove();
    notice?.remove();
    if(error)reject(error);else resolve({started:true});
   };
   const failed=()=>finish(new Error('下载连接失败，请检查服务后重试。'));
   const awaitBrowser=()=>{
    const message=serverPrepared?'服务已准备好文件，正在等待浏览器接收。请查看浏览器下载列表。':'还没有收到下载回执。请查看浏览器下载列表。';
    if(notice){$('p',notice).textContent=message;return;}
    notice=downloadNotice(name,message,()=>{
     if(changedAccount())return finish(new Error('下载账号已切换，请确认当前账号。'));
     finish();
    },()=>finish(new Error('已停止等待。请先检查浏览器下载列表，再决定是否重试。')));
   };
   const unconfirmed=()=>{
    if(!unknownSince)unknownSince=Date.now();
    else if(Date.now()-unknownSince>=60000)awaitBrowser();
   };
   const remoteStatus=async()=>{
    checking=true;nextStatus=Date.now()+(serverPrepared?15000:5000);
    const controller=globalThis.AbortController?new AbortController():null;
    probeController=controller;let timer;
    try{
     const deadline=new Promise((_,reject)=>{timer=setTimeout(()=>{controller?.abort();reject(Error('下载确认超时'));},10000);});
     const probe=fetch('/api/download-status?downloadToken='+encodeURIComponent(token),{
      credentials:'same-origin',cache:'no-store',redirect:'manual',headers:owner?{'X-Longlong-User':owner}:{},
      signal:controller?.signal
     }).then(async response=>{
      if(response.status===401||response.status===403||response.type==='opaqueredirect')return {status:'login'};
      return response.ok?await response.json():{status:'unknown'};
     });
     const report=await Promise.race([probe,deadline]),status=report?.status;
     if(settled)return;
     if(status==='login')return finish(new Error('下载登录已失效，请确认当前账号并重新登录远程工作台。'));
     if(status==='started'){serverPrepared=true;awaitBrowser();return;}
     if(status==='failed')return finish(new Error(report.message||'服务未能生成文件，请检查导出内容后重试。'));
     if(status==='preparing'){unknownSince=0;return;}
     unconfirmed();
    }catch{if(!settled)unconfirmed();}
    finally{clearTimeout(timer);probeController=null;checking=false;}
   };
   const check=()=>{
    if(changedAccount())return finish(new Error('下载账号已切换，请确认当前账号后再下载。'));
    if(document.cookie.split(';').some(value=>value.trim()===cookie+'=started'))return finish();
    if(!settled&&!checking&&Date.now()>=nextStatus)void remoteStatus();
   };
   const loaded=()=>{
    check();if(settled)return;
    try{
     const doc=frame.contentDocument;
     if(!doc)return finish(new Error('下载被转到其他站点，请重新登录远程工作台后再试。'));
     if(doc.URL==='about:blank')return;
     const body=doc.body?.textContent||'';let data;try{data=JSON.parse(body);}catch{}
     finish(new Error(data?.error||'文件未能开始下载，请检查服务后重试。'));
    }catch{failed();}
   };
   request.stop=finish;
   frame.hidden=true;frame.title='下载 '+name;frame.setAttribute('aria-hidden','true');
   frame.addEventListener('load',loaded);frame.addEventListener('error',failed);
   poll=setInterval(check,250);
   timeout=setTimeout(awaitBrowser,10*60*1000);
   document.body.append(frame);
   frame.src=path+(path.includes('?')?'&':'?')+query.toString();
  });
 })();
 request.promise=work.finally(()=>{if(nativeDownloads.get(key)===request)nativeDownloads.delete(key);});
 nativeDownloads.set(key,request);
 return request.promise;
}
Object.assign(actions,{
  'edit-connection':el=>{const c=serviceConfig.connections.find(c=>c.id===el?.dataset.id)||{id:uid(),name:'新的连接',type:el?.dataset.type||'minimax',baseUrl:'',keyEnv:'',concurrency:1,...(serviceConfig.providerPresets||[]).find(p=>p.type===el?.dataset.type),...(el?.dataset.pluginId?{type:'plugin',pluginId:el.dataset.pluginId,name:serviceConfig.plugins.find(p=>p.id===el.dataset.pluginId)?.name||'本机插件连接'}:{})};if(c.type==='openai')return openCustomApi(c);openDialog('服务连接',`<input type="hidden" name="id" value="${esc(c.id)}">`+input('连接名称','name',c.name)+`<label class="field"><span>连接类型</span><select name="type">${(t=>t.some(([v])=>v===c.type)?t:[...t,[c.type,c.type]])([['minimax','MiniMax API'],['comfyui','ComfyUI API'],['plugin','本机插件'],...(serviceConfig.providerPresets||[]).map(p=>[p.type,p.name||p.type])]).map(([v,l])=>`<option value="${esc(v)}" ${c.type===v?'selected':''}>${esc(l)}</option>`).join('')}</select></label>`+optionalInput('服务地址','baseUrl',c.baseUrl)+optionalInput('密钥环境变量名','keyEnv',c.keyEnv)+(c.type==='geeknow'?`<div class="two-col">${optionalInput('请求适配器（GeekNow）','adapter',c.adapter)}${optionalInput('分辨率（GeekNow）','resolution',c.resolution)}</div>`+optionalInput('素材公网地址（GeekNow）','assetBaseUrl',c.assetBaseUrl):'')+(c.type==='autodl'?optionalInput('平台工作流ID（AutoDL）','workflowId',c.workflowId):'')+`<div class="two-col">${optionalInput('文字模型','textModel',c.textModel)}${optionalInput('图片模型','imageModel',c.imageModel)}</div><div class="two-col">${optionalInput('视频模型','videoModel',c.videoModel)}${optionalInput('并发数','concurrency',c.concurrency||1,'number')}</div><label class="field"><span>插件（插件连接时选择）</span><select name="pluginId"><option value="">不选择</option>${optionList(serviceConfig.plugins,c.pluginId)}</select></label><div class="stack-actions"><button type="button" class="button subtle small" data-action="test-connection" ${serviceConfig.connections.some(x=>x.id===c.id)?'':'disabled'}>检测已保存连接</button><span class="hint">先保存更改，再检测。</span></div><div id="connection-test"></div><p class="hint">凭证从运行龙龙AI的主机服务进程环境变量读取，项目备份不保存密钥。设置不会自动发起生成。</p>`,'保存连接',async d=>{const concurrency=Number(d.get('concurrency'));if(!Number.isInteger(concurrency)||concurrency<1||concurrency>64)throw new Error('并发数需为1到64的整数。');const fields=Object.fromEntries([...d].filter(([k,v])=>v!==''||k in c));await api('/api/connections',jsonOptions({...c,...fields,concurrency,disabled:!!c.disabled}));await loadServices();render();toast('连接配置已保存。');});},
  'edit-autodl-workflow':el=>{const H3='minimax_h3_image_audio_to_video_v2_15s',SRC=['prompt','duration','resolution','ratio','width','height','seed','image','audio','video'];const w=serviceConfig.workflows.find(x=>x.id===el?.dataset.id)||{id:uid(),name:'新的AutoDL工作流',type:'autodl',workflowId:'',payload:{},bindings:[]};const conns=serviceConfig.connections.filter(c=>c.type==='autodl'&&(!c.disabled||c.id===w.connectionId));openDialog('AutoDL工作流与输入槽位',input('工作流名称','name',w.name)+`<label class="field"><span>AutoDL连接</span><select name="connectionId"><option value="">请选择</option>${optionList(conns,w.connectionId)}</select></label>`+input('平台工作流ID','workflowId',w.workflowId||'')+`<label class="field"><span>参考标签格式</span><select name="tagStyle"><option value="generic" ${w.tagStyle!=='h3'?'selected':''}>通用参考图/音频编号</option><option value="h3" ${w.tagStyle==='h3'?'selected':''}>H3 Picture / Audio 标签</option></select></label><details class="advanced" data-workflow-definition><summary>工作流定义与输入映射</summary><label class="field"><span>固定参数 payload JSON</span><textarea name="payload" rows="5">${esc(JSON.stringify(w.payload||{},null,2))}</textarea></label><label class="field"><span>字段映射 bindings JSON：path / source / index / encoding / optional</span><textarea name="bindings" rows="12">${esc(JSON.stringify(w.bindings||[],null,2))}</textarea></label><p class="hint">source 可用 ${SRC.join('、')}；index 从0开始；encoding 为 data_url 或 base64。平台工作流ID为内置H3时，服务端使用默认绑定。保存不会发起生成。</p></details>`,'保存工作流',async d=>{const workflowId=String(d.get('workflowId')||'').trim(),connectionId=d.get('connectionId');if(!connectionId)throw new Error('请选择AutoDL连接。');if(!/^[A-Za-z0-9_.-]+$/.test(workflowId))throw new Error('平台工作流ID只能包含字母、数字、_ . -。');let payload,bindings;try{payload=parseInputJSON(d.get('payload')||'{}','固定参数','object');bindings=parseInputJSON(d.get('bindings')||'[]','输入映射','array');const seen=new Set();bindings.forEach((b,i)=>{const n='第'+(i+1)+'条映射';if(!b||typeof b!=='object'||!SRC.includes(b.source))throw new Error(n+'的source不正确。');if(!Array.isArray(b.path)||!b.path.length||b.path.some(x=>!(typeof x==='string'&&x!==''||Number.isInteger(x)&&x>=0)))throw new Error(n+'的path需要非空字段路径数组。');const k=JSON.stringify(b.path);if(seen.has(k))throw new Error(n+'重复绑定了同一字段。');seen.add(k);if(b.index!==undefined&&!(Number.isInteger(b.index)&&b.index>=0))throw new Error(n+'的index需要从0开始的整数。');if(b.encoding!==undefined&&!['data_url','base64'].includes(b.encoding))throw new Error(n+'的encoding只支持data_url或base64。');if(b.optional!==undefined&&typeof b.optional!=='boolean')throw new Error(n+'的optional需要true或false。');});if(workflowId!==H3&&!Object.keys(payload).length&&!bindings.length)throw new Error('自定义 AutoDL 工作流需要固定参数或输入映射。');}catch(error){const advanced=$('#dialog [data-workflow-definition]');if(advanced)advanced.open=true;throw error;}await api('/api/workflows',jsonOptions({...w,type:'autodl',name:d.get('name'),connectionId,workflowId,tagStyle:d.get('tagStyle'),payload,bindings,disabled:!!w.disabled}));await loadServices();render();toast('AutoDL工作流已保存。');});$('#dialog').classList.add('wide-dialog');},
  'edit-workflow':el=>{const existing=serviceConfig.workflows.find(w=>w.id===el?.dataset.id);if(existing?.type==='runninghub')return openRunningHubWorkflow(existing);if(existing&&(existing.builtinId||['xilin-h3-v1','autodl-native-v1'].includes(existing.adapter))&&typeof openBuiltinWorkflow==='function')return openBuiltinWorkflow(existing.builtinId||existing.id,!existing.builtinId);const w=existing||{id:uid(),name:'新的工作流',kind:'video',prompt:{},bindings:[]};const shownBindings=existing?(w.bindings===undefined?[]:w.bindings):[{nodeId:'6',input:'text',source:'prompt'},{nodeId:'10',input:'image',source:'image',index:0}];if(w.type==='autodl')return actions['edit-autodl-workflow'](el);openDialog(serviceConfig.workflows.find(x=>x.id===el?.dataset.id)?.type==='autodl'?'AutoDL工作流与输入槽位':'工作流与输入槽位',input('工作流名称','name',w.name)+`<label class="field"><span>输出能力</span><select name="kind"><option value="video" ${w.kind==='video'?'selected':''}>视频</option><option value="image" ${w.kind==='image'?'selected':''}>图片</option></select></label><label class="field"><span>参考标签格式</span><select name="tagStyle"><option value="generic" ${w.tagStyle!=='h3'?'selected':''}>通用参考图/音频编号</option><option value="h3" ${w.tagStyle==='h3'?'selected':''}>H3 Picture / Audio 标签</option></select></label><label class="field"><span>ComfyUI连接（编辑器格式转换时选择）</span><select name="connectionId"><option value="">API格式可留空</option>${optionList(serviceConfig.connections.filter(c=>c.type==='comfyui'&&(!c.disabled||c.id===w.connectionId)),w.connectionId)}</select></label><button type="button" class="button subtle small" data-action="workflow-file">导入工作流 JSON</button><details class="advanced" data-workflow-definition><summary>工作流定义与输入映射</summary><label class="field"><span>工作流 JSON</span><textarea id="workflow-json" name="prompt" rows="9" required>${esc(JSON.stringify(w.uiWorkflow||w.prompt||{},null,2))}</textarea></label><label class="field"><span>输入映射 JSON：nodeId / input / source / index</span><textarea name="bindings" rows="6">${esc(JSON.stringify(shownBindings,null,2))}</textarea></label><p class="hint">source 可用 prompt、negative_prompt、duration、width、height、seed、image、audio、video、first_frame、last_frame；index 是媒体顺序，从0开始。</p></details>`,'保存工作流',async d=>{let prompt,bindings;try{prompt=parseInputJSON(d.get('prompt'),'工作流 JSON','object');bindings=parseInputJSON(d.get('bindings'),'输入映射','array');}catch(error){const advanced=$('#dialog [data-workflow-definition]');if(advanced)advanced.open=true;throw error;}if(Array.isArray(prompt.nodes)&&!d.get('connectionId'))throw new Error('编辑器格式需要选择 ComfyUI 连接以读取节点定义并转换。');await api('/api/workflows',jsonOptions({...w,uiWorkflow:undefined,name:d.get('name'),kind:d.get('kind'),tagStyle:d.get('tagStyle'),connectionId:d.get('connectionId')||undefined,prompt,bindings,disabled:!!w.disabled}));await loadServices();render();toast('工作流与输入槽位已保存。');});$('#dialog').classList.add('wide-dialog');},
  'workflow-file':()=>{const field=$('#workflow-json'),form=$('#dialog form');return pickFile('.json',async f=>{const raw=await f.text();if(!field||$('#workflow-json')!==field||$('#dialog form')!==form||field.isConnected===false)return;const data=parseInputJSON(raw,'工作流文件','object');field.value=JSON.stringify(data.prompt||data,null,2);});},
  'delete-config':async el=>{await api('/api/'+el.dataset.kind,jsonOptions({delete:el.dataset.id}));await loadServices();render();toast('配置已停用。');},
  'backup-full':async()=>{toast('正在准备完整备份…');await downloadEndpoint('/api/backup','龙龙AI_完整备份_'+now().slice(0,10)+'.zip',false);toast('已交给浏览器下载完整备份，请在下载栏确认文件已保存。');},
  backup:()=>{syncEpisode();downloadJSON({format:'longlong-workspace',revision,state,media},'龙龙AI_工作区数据备份.json');},
  'restore-workspace':()=>pickFile('.zip,.json',async file=>{
    if(dirty||saving)await saveNow();
    let receipt,postError;
    try{
      receipt=await api('/api/restore',{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
      if(![receipt?.projects,receipt?.media,receipt?.missingMedia].every(n=>Number.isSafeInteger(n)&&n>=0))throw new Error();
    }catch(error){
      const rejected=error.status>=400&&error.status<500&&error.status!==408;
      postError=rejected?error:new Error('没有收到有效的恢复回执。请先查看项目列表中是否已有恢复的项目，再决定是否重新导入。');
    }
    const failed=await refreshAfterRestore();
    if(postError)throw postError;
    const {projects,media,reusedMedia,missingMedia,conflictingMedia}=receipt;
    const reuse=reusedMedia?'已接回 '+reusedMedia+' 项已有素材，':'';
    const conflicts=conflictingMedia?'（其中 '+conflictingMedia+' 项同编号素材不匹配，请从含原片的 ZIP 恢复）':'';
    const counts=`${projects} 个项目、${media} 个媒体，${reuse}缺失媒体引用 ${missingMedia} 个${conflicts}`+(receipt.heldDreaminaProfiles?`。另有 ${receipt.heldDreaminaProfiles} 个 Dreamina 账号与现有绑定冲突，已保留为停用。可在系统设置中核对账号后启用`:'');
    toast(failed.length?`备份已恢复（${counts}），但${failed.join('、')}刷新失败，请重新加载页面查看，无需再次导入。`:`备份已合并恢复：${counts}。`);
  }),
  'archive-project':()=>{const p=project();p.archived=!p.archived;p.archivedAt=p.archived?now():null;changed();render();toast(p.archived?'项目已归档，可在项目列表恢复。':'项目已恢复。');},
  'export-missing-all':()=>{const p=project();exportMissingAll=p.id+'/'+p.activeEpisodeId;render();},
  // Upload only: a shot can keep spare tracks, and the person picks one in the shot they are looking at.
  // Only fixing a missing track (export-audio-reimport) binds the new file straight away.
  'import-audio':el=>pickFile('audio/*',async f=>{
    const m=await upload(f);changed();render();
    const id=el?.dataset?.id;
    if(id&&m?.id)document.querySelectorAll(`[data-audio-track="${CSS.escape(id)}"]`).forEach(n=>{n.hidden=false;});
    toast(m?.id?'音轨已导入，在「独立音轨」里选用即可替换本镜原声。':'音轨已导入。');}),
  'export-audio-reimport':el=>exportImportAudio(el.dataset.id),
  'export-audio-original':el=>{const s=project().shots.find(s=>s.id===el.dataset.id);if(!s)return;exportSetAudio(s,{audioSource:'original'});toast('已改回视频原声。');},
  'sequence-preview':async()=>{
    if(sequencePreview?.dialog.open&&sequencePreview.box.isConnected)return;
    const p=project();if(!p.shots.some(s=>s.selectedId))return toast('还没有选用的镜头。');
    const projectId=p.id,episodeId=p.activeEpisodeId;
    openDialog('预览成片','',null,()=>{});
    const dialog=$('#dialog'),box=document.createElement('div'),status=document.createElement('p'),mediaBox=document.createElement('div');
    dialog.classList.add('wide-dialog');box.className='sequence-preview';box.id='sequence-preview';status.className='hint';status.setAttribute('role','status');
    status.textContent='正在准备成片预览，较长分集需要等待…';mediaBox.className='sequence-media';box.append(status,mediaBox);$('.dialog-actions',dialog).before(box);
    const run={dialog,box,controller:new AbortController(),video:null,url:null,onClose:null};sequencePreview=run;
    const alive=()=>sequencePreview===run&&dialog.open&&box.isConnected;
    run.onClose=()=>{if(!dialog.open&&sequencePreview===run)releaseSequencePreview();};dialog.addEventListener('close',run.onClose);
    try{
      await saveNow();if(!alive())return;
      const r=await workspaceFetch('/api/export?project='+encodeURIComponent(projectId)+'&episode='+encodeURIComponent(episodeId)+'&format=mp4',{signal:run.controller.signal});
      if(!alive())return;
      if(!r.ok){let data={};try{data=await r.json();}catch{}if(!alive())return;const err=new Error(data.error||(r.status===401?'登录已失效，请重新登录。':'成片预览生成未完成'));err.status=r.status;err.data=data;if(r.status===401&&typeof onUnauthorized==='function')onUnauthorized(err);throw err;}
      const blob=await r.blob();if(!alive())return;
      run.url=URL.createObjectURL(blob);const video=document.createElement('video');run.video=video;video.controls=true;video.playsInline=true;video.preload='metadata';video.src=run.url;mediaBox.append(video);
      status.textContent='已按当前入出点、插镜和声音设置合成，与导出成片一致。';
    }catch(e){if(!alive())return;status.textContent=e.message;status.className='inline-error';status.setAttribute('role','alert');}
  },
  'skip-to-content':()=>{const main=$('main .content')||$('main');if(!main)return;main.tabIndex=-1;main.focus();},
});
// Track and offset only matter for an independent track; picking a track chooses it.
// The one place a shot's sound choice is written, so the export reads the same fields the editor shows.
function exportSetAudio(s,changes){
 s.edit={...s.edit,...changes};exportAudioFields(s);
 s.audioMediaId=s.edit.audioSource==='independent'?s.edit.audioMediaId:null;s.muteOriginal=s.edit.audioSource!=='original';s.audioOffset=s.edit.audioOffset||0;
 changed();render();
}
// An imported track goes straight onto the shot it was imported for. Shot ids repeat across plans,
// so if the project, episode or plan changed during the upload it is only uploaded, never bound.
function exportImportAudio(id){
 const where=v=>v&&[v.id,v.activeEpisodeId,v.episodes?.find(e=>e.id===v.activeEpisodeId)?.activePlanId||v.activeEpisodeId+'-plan'].join('/'),at=where(project());
 // A sound choice made while the file uploads is newer than this import, so it wins.
 const sound=s=>JSON.stringify([s?.edit?.audioSource||'original',s?.edit?.audioMediaId||null,s?.edit?.audioOffset||0,s?.audioMediaId||null,!!s?.muteOriginal]),started=sound(project().shots.find(s=>s.id===id));
 pickFile('audio/*',async f=>{
  const m=await upload(f);if(!m?.id)return;
  const cur=project(),s=where(cur)===at&&cur.shots.find(s=>s.id===id);
  if(!s||sound(s)!==started){changed();render();return toast('音轨已导入，没自动换上，到「裁切与声音」里选。');}
  exportSetAudio(s,{audioSource:'independent',audioMediaId:m.id});toast(`已换上新音轨：${s.title}`);
 });
}
function exportAudioFields(s){
 const independent=s.edit?.audioSource==='independent';
 document.querySelectorAll(`[data-audio-track="${CSS.escape(s.id)}"]`).forEach(n=>{n.hidden=!independent;});
 const source=document.querySelector(`[data-edit-shot="${CSS.escape(s.id)}"][data-key="audioSource"]`);if(source&&source.value!==(s.edit?.audioSource||'original'))source.value=s.edit.audioSource;
}
document.addEventListener('change',e=>{const el=e.target;if(el.matches('[data-episode-select]'))switchEpisode(el.value);if(el.matches('[data-select-all]')){selectedShots=el.checked?new Set(project().shots.map(s=>s.id)):new Set();render();}if(el.matches('[data-prompt-limit]')){const n=Number(el.value);if(!Number.isInteger(n)||n<1){el.value=project().promptMaxLength||7000;return toast('长度上限需为正整数。');}project().promptMaxLength=n;changed();}if(el.matches('[data-task-project]')){taskProjectFilter=el.value===project()?.id?'current':el.value;taskEpisodeFilter='all';render();}if(el.matches('[data-task-episode]')){taskEpisodeFilter=el.value;render();}if(el.matches('[data-task-filter]')){taskFilter=el.value;render();}if(el.dataset.editShot){const s=project().shots.find(s=>s.id===el.dataset.editShot),key=el.dataset.key;let v=el.value;if(['in','out','audioOffset'].includes(key)){v=v===''&&key==='out'?null:Number(v);if(v!==null&&!Number.isFinite(v))return toast('请输入有效的秒数。');if(['in','out'].includes(key)&&v!==null&&v<0){el.value=s.edit[key]??'';return toast('入出点不能小于0。');}const next={...s.edit,[key]:v};if(next.out!==null&&next.out<=next.in){el.value=s.edit[key]??'';return toast('出点需要大于入点。');}}s.edit[key]=v;if(key==='audioMediaId'&&v)s.edit.audioSource='independent';exportAudioFields(s);s.trimIn=s.edit.in||0;s.trimOut=s.edit.out;s.audioMediaId=s.edit.audioSource==='independent'?s.edit.audioMediaId:null;s.muteOriginal=s.edit.audioSource!=='original';s.audioOffset=s.edit.audioOffset||0;changed();loadExportInspection();}if(el.dataset.refRole!==undefined){const r=boundRefs(currentShot())[Number(el.dataset.refRole)];if(r){r.role=el.value;changed();}}});
let collectionSearchComposing=null;
function updateCollectionSearch(el){
 const asset=el.matches('[data-asset-search]');if(!asset&&!el.matches('[data-task-search]'))return;
 if(asset)assetSearch=el.value;else taskSearch=el.value;
 const start=el.selectionStart,end=el.selectionEnd,direction=el.selectionDirection;
 render();const target=$(asset?'[data-asset-search]':'[data-task-search]');
 target.focus({preventScroll:true});target.setSelectionRange(start,end,direction);
}
document.addEventListener('compositionstart',e=>{if(e.target.matches('[data-asset-search],[data-task-search]'))collectionSearchComposing=e.target;});
document.addEventListener('compositionend',e=>{if(e.target!==collectionSearchComposing)return;collectionSearchComposing=null;updateCollectionSearch(e.target);});
document.addEventListener('input',e=>{const el=e.target;if(!e.isComposing&&el!==collectionSearchComposing)updateCollectionSearch(el);if(el.dataset.field&&el.dataset.scope!=='project'&&['prompt','action','dialogue','source','opening','ending'].includes(el.dataset.field))markDownstreamStale();});
document.addEventListener('keydown',e=>{if(e.target.matches('.shot-check')&&[' ','Enter'].includes(e.key)){e.preventDefault();actions['toggle-shot'](e.target);}});
document.addEventListener('wheel',e=>{if(page!=='canvas'||!e.target.closest('#canvas-viewport')||!e.ctrlKey&&!e.metaKey)return;e.preventDefault();const c=project().canvas,viewport=$('#canvas-viewport'),rect=viewport.getBoundingClientRect(),old=c.zoom;c.zoom=Math.min(2,Math.max(.25,old*(e.deltaY<0?1.1:.9)));c.pan.x=e.clientX-rect.left-(e.clientX-rect.left-c.pan.x)*c.zoom/old;c.pan.y=e.clientY-rect.top-(e.clientY-rect.top-c.pan.y)*c.zoom/old;changed();render();},{passive:false});
// The workbench poll also refreshes the task page; do not fetch the same history twice.
Object.assign(actions,{
  'asset-generate':el=>{$('#dialog').close();openGeneration({assetId:el.dataset.id});},
  'asset-prompt':el=>{$('#dialog').open&&$('#dialog').close();openGeneration({assetId:el.dataset.id,operation:'asset_prompt'});},
  'asset-audio':el=>{const p=project(),a=p.assets.find(a=>a.id===el.dataset.id);pickFile('audio/*',async file=>{const m=await upload(file);setCharacterVoice(p,a,m.id);changed();await saveNow();$('#dialog').close();render();toast('人物声音样本已绑定。');});},
  'assign-shots':()=>openDialog('批量指定负责人',optionalInput('负责人','owner'),'保存',d=>{selectedShotList().forEach(s=>s.owner=d.get('owner'));changed();render();}),
});
Object.assign(actions,{
  'asset-mapping':()=>{const s=currentShot(),p=project();const names=[...new Set([...Object.keys(s.assetOverrides||{}),...[...`${s.dialogue}\n${s.action}\n${s.prompt||''}`.matchAll(/@([^\s@，。；：、,;:\n]+)|(?:^|\n)\s*([^：:\n]{1,15})[:：]/g)].map(m=>m[1]||m[2])])];openDialog('本镜名称映射',`<p class="hint">当别名或拼音匹配多个资产时，在本镜指定对应条目。</p>${names.map((name,i)=>`<label class="field"><span>${esc(name)}</span><select name="map-${i}"><option value="">按名称自动匹配</option>${optionList(p.assets,s.assetOverrides?.[name])}</select></label>`).join('')}<div class="two-col">${optionalInput('增加名称','extraName')}<label class="field"><span>对应资产</span><select name="extraAsset"><option value="">选择资产</option>${optionList(p.assets,'')}</select></label></div>`,'保存映射',d=>{s.assetOverrides={};names.forEach((name,i)=>{if(d.get('map-'+i))s.assetOverrides[name]=d.get('map-'+i);});if(d.get('extraName').trim()&&d.get('extraAsset'))s.assetOverrides[d.get('extraName').trim()]=d.get('extraAsset');changed();render();});},
});


function markDownstreamStale(){const p=project(),s=currentShot();if(!s)return;const index=p.shots.indexOf(s),next=p.shots.slice(index+1);next.forEach(sh=>{sh.stale=true;sh.staleReason='前镜“'+s.title+'”输入已修改';});if(next.length&&!$('.edit-stale-notice'))$('.editor-heading')?.insertAdjacentHTML('afterend',`<p class="edit-stale-notice">后续 ${next.length} 镜已标记承接待核对，已有候选保留。</p>`);}
Object.assign(actions,{'new-project-from-list':()=>{$('#dialog').close();actions['new-project']();},'archive-project-from-list':()=>{$('#dialog').close();actions['archive-project']();},'clear-stale':()=>{const s=currentShot();s.stale=false;s.staleReason='';changed();render();}});
/* Start after every deferred script (auth.js, extensions.js) has registered its hooks. */
document.addEventListener('DOMContentLoaded',boot);

const kindLabel={character:'角色 · 出镜',scene:'场景',prop:'道具',voice:'角色 · 仅声音'};
