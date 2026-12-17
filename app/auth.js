'use strict';
/* Local workspace session. */
let session={authRequired:false,setupRequired:false,setupAllowed:false,user:null};
const isAdmin=()=>!session.authRequired||session.user?.role==='admin';
function checkedSession(reply){
  if(typeof reply?.authRequired!=='boolean'||(reply.user!==null&&!(reply.authRequired&&typeof reply.user?.id==='string'&&reply.user.id)))
    throw new Error('未收到工作台的有效账号信息，请检查远程登录状态。');
  return reply;
}
async function ensureSession(){
  try{session=checkedSession(await api('/api/auth/session'));}
  catch(e){if(e.status===404){session={authRequired:false,setupRequired:false,setupAllowed:false,user:null};return true;}throw e;}
  if(!session.authRequired||session.user)return true;
  renderAuthPage();return false;
}

function onUnauthorized(){toast('本地会话异常，请重新启动工作台。');}
function renderAuthPage(){onUnauthorized();}
function closeRelogin(){}

function renderIdentity() {}
let loggingOut=false;

/* 409 revision conflict: keep local edits, never auto-overwrite others; user chooses explicitly. */
function renderConflict(){
  if(!conflict||!state)return;
  const host=$('.content')||$('main');if(!host||$('.conflict-banner',host))return;
  host.insertAdjacentHTML('afterbegin',`<div class="conflict-banner"><span>其他其他窗口已保存了新版本，你的改动暂未保存，仍保留在本页面。请先下载本地改动并确认文件已保存到电脑，再决定是否载入共享新版本。</span><div class="stack-actions"><button class="button subtle small" data-action="conflict-download">下载本地改动</button><button class="button subtle small" data-action="read-local-draft">查阅草稿</button><button class="button primary small" data-action="conflict-load">载入共享新版本</button></div></div>`);
}
actions['conflict-download']=()=>{downloadJSON({format:'longlong-workspace',revision,state,media,localUnsaved:true,savedAt:new Date().toISOString()},'龙龙AI_本地未保存改动.json');toast('已交给浏览器下载本地改动。请确认文件已保存，再载入共享新版本。');};
actions['conflict-load']=async()=>{
  if(!await confirmAction({title:'载入共享新版本',message:'载入后，本页面未保存的改动会被替换。请先确认本地改动文件已保存到电脑。',confirmLabel:'已保存，载入新版本'}))return;
  // Always fetch the current shared version: colleagues may have saved again since the 409.
  const draft=state,confirmed=JSON.stringify(draft);
  let edited=false;
  const markEdited=()=>{edited=true;};
  // Some forms keep pending text in the input until their own Save button is used.
  const editEvents=['beforeinput','input','change','compositionstart','compositionupdate'];
  for(const type of editEvents)document.addEventListener(type,markEdited,true);
  let shared;
  try{shared=await api('/api/state');}
  catch(e){return toast('无法读取共享新版本，本地改动仍保留：'+e.message);}
  finally{for(const type of editEvents)document.removeEventListener(type,markEdited,true);}
  if(state!==draft)return;
  if(edited||JSON.stringify(draft)!==confirmed)return toast('载入期间又有输入，已保留在本页。请先保留表单里的文字，再载入共享版本。');
  state=shared.state;revision=shared.revision;if(shared.media)media=shared.media;
  if(typeof normalizeWorkspace==='function')normalizeWorkspace();
  conflict=false;dirty=false;render();saveStatus('已载入共享新版本');toast('已载入共享新版本。');
};

/* Admin-only entry points (contract): config save/test, full ZIP backup/restore, server-side Jianying install.
   Backend returns 403 regardless; employees simply do not see these controls. */
const ADMIN_ACTIONS=['asset-voice-connect','production-connect','storyboard-manage','go-connections','plugin-add','dreamina-add','custom-api-add','service-edit-model','runninghub-connect','runninghub-add','computer-setup','comfy-import','builtin-configure','builtin-new-account','builtin-edit-account','builtin-copy','builtin-probe','comfy-add-server','comfy-health','workflow-parameters','plugin-import','plugin-import-back','plugin-preset','plugin-configure','plugin-manage','plugin-toggle','plugin-probe','plugin-connect','plugin-param-add','edit-connection','edit-workflow','edit-autodl-workflow','edit-plugin','delete-config','workflow-file','test-connection','backup-full','restore-workspace','install-jianying'];
/* Wrap after every deferred script (extensions.js included) has registered its actions. */
function guardAdminActions(){
  for(const name of ADMIN_ACTIONS){
    const original=actions[name];if(typeof original!=='function'||original.adminGuarded)continue;
    const guarded=function(...args){if(!isAdmin())return toast('此操作需要管理员。请联系管理员处理。');return original.apply(this,args);};
    guarded.adminGuarded=true;actions[name]=guarded;
  }
}
document.addEventListener('DOMContentLoaded',guardAdminActions);
/* Parts marked data-admin-only (model connections, workflows, routes, raw parameters, request previews) are not shown to
   colleagues at all. A hidden model choice still has to carry a value, so an empty one takes the first configured model. */
function hideAdminOnly(admin){
  for(const n of document.querySelectorAll('[data-admin-only]')){
    if(!admin&&!n.dataset.adminHidden){n.dataset.adminHidden=n.hidden?'kept':'1';n.hidden=true;}
    else if(admin&&n.dataset.adminHidden){if(n.dataset.adminHidden==='1')n.hidden=false;delete n.dataset.adminHidden;}
  }
  // A required field the colleague cannot see would block the form silently; the system picks those values
  // (workbenchGenerationDefaults) and the submit handler explains when nothing is set up.
  for(const f of document.querySelectorAll(admin?'[data-admin-required]':'[data-admin-only] [required]')){
    if(admin){f.required=true;delete f.dataset.adminRequired;}
    else{f.required=false;f.dataset.adminRequired='1';}
  }
}
function lockAdminControls(){
  const admin=isAdmin();
  for(const b of document.querySelectorAll(ADMIN_ACTIONS.map(a=>`[data-action="${a}"]`).join(','))){
    if(!admin&&!b.disabled){
      b.dataset.adminTitle=b.title;b.disabled=true;b.title='需要管理员';b.classList.add('admin-locked');
    }else if(admin&&b.classList.contains('admin-locked')){
      b.disabled=false;b.title=b.dataset.adminTitle||'';delete b.dataset.adminTitle;b.classList.remove('admin-locked');
    }
  }
  document.querySelectorAll('details.admin-locked,.admin-only-note[data-admin-note]').forEach(n=>{if(admin)n.matches('details')?n.classList.remove('admin-locked'):n.remove();});
  hideAdminOnly(admin);
  if(admin)return;
  // A menu whose every item is admin-only disappears with them; a section whose only action was hidden says who can do it.
  for(const menu of document.querySelectorAll('details[data-dismiss-menu]')){
    const items=[...menu.querySelectorAll(':scope>:not(summary) button')];
    if(items.length&&items.every(b=>b.classList.contains('admin-locked')))menu.classList.add('admin-locked');
  }
  for(const b of document.querySelectorAll('.button.admin-locked')){
    const host=b.parentElement;if(!host||host.querySelector('.admin-only-note[data-admin-note]'))continue;
    if([...host.querySelectorAll('button,a[href],select,input')].some(n=>!n.classList.contains('admin-locked')&&n.getClientRects().length))continue;
    b.insertAdjacentHTML('afterend','<p class="admin-only-note" data-admin-note>请联系管理员处理。</p>');
  }
}

/* Task cards show who created a job; the technical details keep its template and text calls. */
const shortSha=s=>s?String(s).slice(0,8):'';
function templateLabel(t){
  if(!t)return '';
  if(t.origin==='manual')return '模板：手动全文';
  const parts=[t.common,t.module].filter(Boolean),custom=parts.filter(x=>x.origin&&!['builtin','none'].includes(x.origin));
  if(parts.length&&parts.every(x=>x.origin==='none'))return '模板：未使用';
  if(custom.length)return '模板：自定义（'+[...new Set(custom.map(x=>({workspace:'工作区',project:'项目'}[x.origin]||x.origin)))].join('、')+'）';
  return '模板：'+(t.version||'内置')+(t.sha256?' · '+shortSha(t.sha256):'');
}
// Cards name the creator only; template version and per-call finish reasons live in the job's technical details.
function jobMetaLine(j){
  return j.createdBy?esc('创建：'+(j.createdBy.displayName||j.createdBy.username)):'';
}
/* Task detail: readable per-call text usage; the full raw JSON stays available below it. */
function textCallDetail(j){
  const res=j?.textResponses||j?.result?.textResponses;
  if(!Array.isArray(res)||!res.length)return '';
  const n=v=>v==null?'—':Number(v).toLocaleString('zh-CN');
  const sum={p:0,c:0,t:0,known:true};
  const rows=res.map((r,i)=>{
    const u=r.usage||{},cached=u.prompt_tokens_details?.cached_tokens;
    if(u.prompt_tokens==null||u.completion_tokens==null)sum.known=false;
    sum.p+=u.prompt_tokens||0;sum.c+=u.completion_tokens||0;sum.t+=u.total_tokens??((u.prompt_tokens||0)+(u.completion_tokens||0));
    return `<tr><td>${esc(r.attempt??i+1)}</td><td>${esc(r.status||'—')}</td><td>${esc(r.finishReason??'未提供')}</td><td>${n(u.prompt_tokens)}</td><td>${n(u.completion_tokens)}</td><td>${n(u.total_tokens)}</td><td>${n(cached)}</td><td>${n(r.responseChars)}</td></tr>`;
  }).join('');
  const total=`<tr class="call-total"><td colspan="3">合计 ${res.length} 次调用${sum.known?'':'（部分用量未提供）'}</td><td>${n(sum.p)}</td><td>${n(sum.c)}</td><td>${n(sum.t)}</td><td></td><td></td></tr>`;
  const note=String(j.costSource||'').startsWith('exempt:text')?'<p class="hint">文字按实际用量计费，未计入此媒体预算；以下为供应商返回的 token 用量，不是积分。</p>':'';
  return `<section class="text-calls"><h3>逐次调用明细</h3>${note}<table class="call-table"><thead><tr><th>次</th><th>状态</th><th>结束原因</th><th>输入 tokens</th><th>输出 tokens</th><th>合计</th><th>缓存</th><th>返回字数</th></tr></thead><tbody>${rows}${total}</tbody></table></section>`;
}
const renderBeforeAuth=render;
render=function(){
  renderBeforeAuth();
  renderIdentity();
  renderConflict();
  lockAdminControls();
  if(page!=='tasks')return;
  document.querySelectorAll('.job-card').forEach(card=>{
    if(card.querySelector('.job-owner'))return;
    const id=card.querySelector('[data-id]')?.dataset.id,j=jobs.find(x=>x.id===id);if(!j)return;
    const meta=jobMetaLine(j);if(meta)card.querySelector('.job-summary')?.insertAdjacentHTML('beforeend',`<small class="job-owner">${meta}</small>`);
  });
};
