'use strict';
// Working pages are transient; task records and explicitly opened history are not.
const feedbackLifetime=5000,feedbackSeen=new Map(),feedbackNodes=new WeakMap();
let feedbackTimer,feedbackQueued=false;
function feedbackStorageKey(){return 'longlong.operation-errors.'+(session?.user?.id||'local');}
function feedbackText(value){return String(value||'').replace(/(Bearer\s+)[^\s]+/gi,'$1[已隐藏]').replace(/((?:api[_-]?key|token|password|secret)\s*[=:：]\s*)[^\s,;，；]+/gi,'$1[已隐藏]').slice(0,1500);}
function feedbackRecords(){try{const value=JSON.parse(localStorage.getItem(feedbackStorageKey())||'[]');return Array.isArray(value)?value.slice(0,100):[];}catch{return [];}}
function feedbackRecord(message){
 const text=feedbackText(message);if(!text.trim())return;
 try{const records=feedbackRecords(),projectId=state?.activeProjectId||'',last=records[0];if(last?.text===text&&last.projectId===projectId&&Date.now()-last.at<5000)return;
 records.unshift({text,at:Date.now(),projectId,page});localStorage.setItem(feedbackStorageKey(),JSON.stringify(records.slice(0,100)));}catch{}
}
function feedbackDeadline(key,at=Date.now()){
 if(!feedbackSeen.has(key)){feedbackSeen.set(key,at+feedbackLifetime);if(feedbackSeen.size>500)feedbackSeen.delete(feedbackSeen.keys().next().value);}
 return feedbackSeen.get(key);
}
function feedbackHistory(){
 const records=feedbackRecords();return `<details class="feedback-history" data-feedback-retain><summary>操作错误记录 · ${records.length}</summary><p class="hint">本浏览器最近 100 条操作错误。生成任务的完整记录保留在上方任务列表。</p>${records.map(r=>`<div><time>${esc(new Date(r.at).toLocaleString('zh-CN'))}</time><small>${esc(r.text)}</small></div>`).join('')||'<p class="hint">暂无操作错误。</p>'}</details>`;
}
function feedbackRearm(root){
 if(!root)return;
 root.querySelectorAll('.inline-error,.wb-generate-error,.asset-image-error,.production-export-result.error').forEach(node=>{const old=feedbackNodes.get(node);if(old){feedbackSeen.delete(old.key);feedbackNodes.delete(node);}});
}
document.addEventListener('submit',event=>feedbackRearm(event.target),true);
document.addEventListener('click',event=>{
 const button=event.target.closest('[data-action]');if(!button)return;
 const action=button.dataset.rowAction||button.dataset.action;
 if(/(?:retry|refresh|reconnect|test-connection|save|generate|optimize|production-apply|production-preview)/.test(action))feedbackRearm(button.closest('form,dialog,[data-wb-row],.asset-card,.panel')||button.parentElement);
},true);
const renderTasksBeforeFeedback=renderTasks;
renderTasks=function(...args){return `<div data-feedback-retain>${renderTasksBeforeFeedback(...args)}</div>`+feedbackHistory();};
function refreshFeedback(){
 clearTimeout(feedbackTimer);let next=Infinity,view;const at=Date.now();
 const beforeChange=()=>{if(!pageRendering&&!view)view=captureRenderViewport();};
 document.querySelectorAll('[data-feedback-until]').forEach(node=>{
  const deadline=Number(node.dataset.feedbackUntil);if(at>=deadline){if(!node.classList.contains('feedback-expired')){beforeChange();globalThis.motionLeave?.(node,'fade');node.classList.add('feedback-expired');}if(typeof refreshProductionActivity==='function')refreshProductionActivity();}else next=Math.min(next,deadline);
 });
 document.querySelectorAll('.inline-error,.wb-generate-error,.asset-image-error,.production-export-result.error,#save-status.error,[data-save-status="error"] .asset-prompt-save').forEach(node=>{
  if(node.closest('[data-feedback-retain],.production-history,.wb-job-history,.job-card,[data-feedback-until]'))return;
  // A version conflict is not a failed save to retry; it stays until the conflict is resolved.
  if(node.id==='save-status'&&typeof conflict!=='undefined'&&conflict)return;
  const previous=feedbackNodes.get(node);
  if(node.hidden||!node.textContent.trim()){
   if(previous){feedbackSeen.delete(previous.key);feedbackNodes.delete(node);node.classList.remove('feedback-expired');}return;
  }
  if(!node.getClientRects().length&&(!node.classList.contains('feedback-expired')||!node.parentElement?.getClientRects().length))return;
  const owner=node.closest('[data-wb-row],[data-asset-id],dialog'),message=node.textContent.trim();
  const key=[feedbackStorageKey(),state?.activeProjectId,page,owner?.dataset.wbRow||owner?.dataset.assetId||owner?.id||'',node.id||'',message].join('|');
  const known=feedbackSeen.has(key),deadline=feedbackDeadline(key,at);
  if(previous?.key!==key){feedbackNodes.set(node,{key});if(!known)feedbackRecord(message);}
  const expired=at>=deadline;
  if(expired&&node.id==='save-status'){
   beforeChange();node.textContent='尚未保存 · 点击重试';node.classList.remove('error');node.classList.add('feedback-unsaved');
  }else if(node.classList.contains('feedback-expired')!==expired){beforeChange();if(expired)globalThis.motionLeave?.(node,'fade');node.classList.toggle('feedback-expired',expired);}
  if(!expired)next=Math.min(next,deadline);
 });
 if(view)restoreRenderViewport(view);
 if(Number.isFinite(next))feedbackTimer=setTimeout(refreshFeedback,Math.max(1,next-Date.now()));
}
function feedbackMutationRelevant(mutation){
 const target=mutation?.target,el=target&&target.nodeType===3?target.parentElement:target;
 if(!el||typeof el.closest!=='function')return true;
 // Progress clocks and prompt typing rewrite text constantly. They are not new errors.
 if(el.closest('[data-job-progress],.prompt-editable,[contenteditable="true"]'))return false;
 if(mutation.type==='characterData')return !!el.closest('.inline-error,.wb-generate-error,.asset-image-error,.production-export-result,#save-status,.asset-prompt-save');
 return true;
}
if(typeof MutationObserver!=='undefined'){
 new MutationObserver(mutations=>{if(!feedbackQueued&&mutations.some(feedbackMutationRelevant)){feedbackQueued=true;queueMicrotask(()=>{feedbackQueued=false;refreshFeedback();});}}).observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['hidden','class','open']});
 refreshFeedback();
}
