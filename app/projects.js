'use strict';
let projectDeletionPending=false,implicitProjectId=null,projectNavigationPending=false;
let accountWorkspace='personal',accountWorkspaceUser=null;
function workspaceAccount(){return typeof session!=='undefined'&&session.authRequired?session.user:null;}
function projectShared(p){return !p.access?.ownerId||p.access.visibility==='shared';}
function canManageProject(p){const u=workspaceAccount();return !u||p.access?.ownerId===u.id||!p.access?.ownerId&&u.role==='admin';}
function projectAccessLabel(p){
  if(!workspaceAccount())return '';
  return p.access?.ownerId?`${p.access.ownerName||'项目创建者'} · ${projectShared(p)?'已共享':'仅自己可见'}`:'团队共享项目';
}
actions['workspace-switch']=el=>{
  if(!['personal','shared'].includes(el.dataset.workspace))return;
  accountWorkspace=el.dataset.workspace;
  renderProjectHome(homeSummary);
};
actions['project-share']=el=>projectNavigation(async()=>{
  const p=state.projects.find(p=>p.id===el.dataset.id);if(!p||!canManageProject(p))return;
  const shared=projectShared(p);
  if(!await confirmAction({title:shared?'取消项目共享':'共享项目',
    message:shared?`“${p.name}”将仅在你的工作区可见，其他账号将失去访问和编辑权限。`:`共享“${p.name}”后，所有已登录账号都可以查看和编辑项目、使用项目素材并继续制作。`,
    confirmLabel:shared?'取消共享':'开启共享'}))return;
  await saveNow();
  const result=await api('/api/projects/share',jsonOptions({projectId:p.id,shared:!shared,revision}));
  state=result.state;revision=result.revision;media=result.media;rememberWorkspaceResponse(result);
  normalizeWorkspace();render();toast(shared?'已取消共享，项目保留在你的工作区。':'项目已出现在共享工作区。');
});

function projectChoices() {
  return state.projects.map(p=>`<div class="project-choice-row">
    <button type="button" class="project-choice" data-action="switch-project" data-id="${esc(p.id)}">
      ${icon('studio',20)}<span>${esc(p.name)}${p.archived?' <b class="status muted">已归档</b>':''}
      <small>${p.episodes?.length||0} 集 · ${esc(p.episode||'暂无分集')} · ${p.shots.length} 镜</small></span>${icon('arrow',16)}
    </button>
    ${canManageProject(p)?`<button type="button" class="text-button danger project-delete" data-action="delete-project" data-id="${esc(p.id)}" aria-label="永久删除 ${esc(p.name)}">永久删除</button>`:''}
  </div>`).join('');
}

// Project selection is a destination, so returning from an editor never needs a form.
async function leaveProject(){
  if(typeof productionRememberPage==='function')productionRememberPage();
  syncEpisode();
  if(saving)await saving;
  const draft=state.projects.find(p=>p.id===implicitProjectId);
  if(draft&&!dirty&&unusedScriptProject(draft)){
    state.projects=state.projects.filter(p=>p!==draft);implicitProjectId=null;
    if(state.activeProjectId===draft.id)state.activeProjectId=state.projects[0]?.id||null;
  }else if(dirty||saving)await saveNow();
}
async function projectNavigation(action){
  if(projectNavigationPending)return;
  projectNavigationPending=true;
  try{await leaveProject();await action();}finally{projectNavigationPending=false;}
}
function resetProjectSelection(){
  shotId=undefined;candidateId=undefined;filter='all';selectedShots.clear();
}
actions.projects=actions['project-home']=()=>projectNavigation(()=>navigate('home'));
actions['switch-project']=el=>projectNavigation(()=>{
  const p=state.projects.find(p=>p.id===el.dataset.id);if(!p)return;
  state.activeProjectId=p.id;resetProjectSelection();$('#dialog').close();
  // Selection is local until an actual edit; a read-only visit does not save a workspace.
  // The card's next step wins; other entry points (project picker, links) keep the last page.
  let next=el.dataset.next;
  if(next==='export'){
    // The card counts selections across all episodes; export works on the open one, so open an episode that has a pick.
    const picked=e=>(e.id===p.activeEpisodeId?p.shots:e.shots||[]).some(s=>s.selectedId);
    const episode=p.episodes.find(picked);
    if(!episode)next='board';
    else if(!picked({id:p.activeEpisodeId}))switchEpisode(episode.id,{local:true});
  }
  if(next==='script'){
    // "拆分镜" counts scripts across episodes; splitting works on the open one, so open an episode that has a script to split.
    const unsplit=e=>(e.id===p.activeEpisodeId?p.script:e.script)?.trim()&&!(e.id===p.activeEpisodeId?p.shots:e.shots||[]).length;
    const episode=p.episodes.find(unsplit);
    if(episode&&!unsplit({id:p.activeEpisodeId}))switchEpisode(episode.id,{local:true});
  }
  navigate(next||(typeof productionSavedPage==='function'?productionSavedPage(p):'script'));
});
actions['project-archive']=el=>projectNavigation(async()=>{
  const p=state.projects.find(p=>p.id===el.dataset.id);if(!p)return;
  if(!canManageProject(p))return;
  p.archived=!p.archived;changed();render();await saveNow();
  toast(p.archived?'项目已归档，可在首页的已归档项目中找到。':'项目已恢复。');
});

actions['delete-project']=el=>{
  const p=state.projects.find(p=>p.id===(el?.dataset.id||project()?.id));
  if(!p||!canManageProject(p))return;
  openDialog('永久删除项目',
    `<div class="project-delete-summary"><strong>${esc(p.name)}</strong>
    <p>将永久删除全部分集、分镜、资产、历史版本、回收站和任务记录，并清理仅此项目使用的媒体文件。其他项目共用的素材、已导出的文件和备份会保留。</p>
    <p class="danger">删除后无法从回收站恢复。已提交到生成平台的任务不会因此撤销。</p></div>
    ${input('输入项目名称以确认删除','confirmName')}`,
    '永久删除',async data=>{
      if(data.get('confirmName')!==p.name)throw new Error('请输入完整项目名称以确认永久删除。');
      const dialog=$('#dialog'),preventCancel=e=>e.preventDefault();
      const closeButtons=[...dialog.querySelectorAll('[data-action="close-dialog"]')];
      projectDeletionPending=true;
      dialog.addEventListener('cancel',preventCancel);closeButtons.forEach(b=>b.disabled=true);
      try{
        await saveNow();
        const result=await api('/api/projects/delete',jsonOptions({projectId:p.id,confirmName:data.get('confirmName'),revision}));
        state=result.state;revision=result.revision;media=result.media;jobs=result.jobs;
        dirty=false;conflict=false;clearTimeout(timer);
        shotId=undefined;candidateId=undefined;filter='all';selectedShots.clear();
        taskProjectFilter='current';taskEpisodeFilter='all';generationContext=null;
        if(typeof episodeSelection!=='undefined'){episodeSelection.clear();episodeLastDeleted=[];}
        normalizeWorkspace();render();
        // The deleted project's entry can no longer be shown; replace it with what is on screen.
        if(typeof productionWriteRoute==='function')productionWriteRoute();
        toast(result.cleanupWarning||`“${p.name}”已永久删除。`);
      }catch(e){
        if(e.data?.code==='revision_conflict'){conflict=true;saveStatus('版本冲突 · 请先备份',true);}
        throw e;
      }finally{
        projectDeletionPending=false;
        dialog.removeEventListener('cancel',preventCancel);closeButtons.forEach(b=>b.disabled=false);
      }
    });
  $('#dialog [type="submit"]').classList.add('destructive');
};

// Starting a story creates only a local draft; the first edit saves it.
function createScriptProject(){
  const defaults={name:'未命名故事',ratio:'16:9',style:'电影写实',description:''};
  const p={id:uid(),...defaults,episode:'第 01 集',script:'',scriptRevisions:[],assets:[],shots:[],workbenchAutomation:1,projectMetadataAuto:{...defaults}};
  const u=workspaceAccount();if(u)p.access={ownerId:u.id,ownerName:u.displayName||u.username,visibility:'private'};
  accountWorkspace='personal';
  normalizeProject(p);state.projects.push(p);state.activeProjectId=p.id;
  return p;
}
function unusedScriptProject(p){
  return p.projectMetadataAuto&&Object.keys(p.projectMetadataAuto).length===4&&Object.entries(p.projectMetadataAuto).every(([key,value])=>p[key]===value)&&p.name==='未命名故事'&&!p.description&&!p.script.trim()&&!p.shots.length&&!p.assets.length&&!p.scriptRevisions.length&&p.episodes.length===1&&!p.episodes[0].plans?.some(plan=>plan.shots?.length||plan.jobId||plan.sourceScript?.trim())&&!p.recycleBin.length&&!p.canvas.nodes.length&&!jobs.some(j=>j.projectId===p.id);
}
actions['new-project']=()=>projectNavigation(()=>{
  const p=createScriptProject();implicitProjectId=p.id;
  resetProjectSelection();navigate('script');
  document.querySelector('[data-field="script"]')?.focus();
});

function projectCardInfo(p){
  const shots=p.episodes.flatMap(e=>e.id===p.activeEpisodeId?p.shots:e.shots||[]);
  const selected=shots.filter(s=>s.selectedId).length,issues=shots.reduce((n,s)=>n+(s.issues||[]).filter(i=>!i.resolved).length,0);
  const writing=p.episodes.some(e=>(e.id===p.activeEpisodeId?p.script:e.script)?.trim());
  const running=jobs.some(j=>j.projectId===p.id&&j.operation!=='prompt_localize'&&jobRunningStatus(j.status));
  const status=running?'制作中':issues?'有待修改镜头':shots.length?(selected?`已选 ${selected}/${shots.length} 镜`:'待制作'):writing?'待拆分镜':'待写剧本';
  const ids=[...shots.map(s=>s.candidates?.find(c=>c.id===s.selectedId)?.mediaId),...p.assets.map(a=>a.mediaId)];
  const chosen=shots.map(s=>getMedia(s.candidates?.find(c=>c.id===s.selectedId)?.mediaId)).filter(m=>m?.mime?.startsWith('video/'));
  const available=shots.map(s=>[...(s.candidates||[])].reverse().map(c=>getMedia(c.mediaId)).find(m=>m?.mime?.startsWith('video/'))).filter(Boolean);
  let videos=[...new Map((chosen.length?chosen:available).map(m=>[m.id,m])).values()];
  if(videos.length>3)videos=[videos[0],videos[Math.round((videos.length-1)/2)],videos[videos.length-1]];
  const cover=videos.length?{video:true,version:videos.map(m=>`${m.id}:${m.sha256||''}`).join('|')}:ids.map(getMedia).find(m=>m?.mime?.startsWith('image/'));
  return {shots:shots.length,status,cover};
}
// The card says what to do next and opens the page where it is done. It reads the same status the summary and
// the full workspace both provide, so the home page needs no extra data.
function projectNextStep(status=''){
  const picked=/已选 (\d+)\/(\d+) 镜/.exec(status);
  if(status==='待写剧本')return {label:'放进剧本',page:'script'};
  if(status==='待拆分镜')return {label:'拆分镜',page:'script'};
  if(status==='制作中')return {label:'正在生成，去看看',page:'board'};
  if(status==='有待修改镜头')return {label:'有镜头要修改',page:'board'};
  if(picked&&picked[1]===picked[2])return {label:'导出成片',page:'export'};
  if(picked)return {label:`还有 ${picked[2]-picked[1]} 镜没选`,page:'board'};
  return {label:'生成画面',page:'board'};
}
function projectCoverURL(p,cover){
  return cover.video?`/api/projects/cover?projectId=${encodeURIComponent(p.id)}&v=${encodeURIComponent(cover.version)}`:
    mediaURL(cover.id)+'?preview=cover&v='+encodeURIComponent(cover.sha256||'');
}
function projectCard(p,info=projectCardInfo(p)){
  const next=projectNextStep(info.status);
  return `<article class="story-card${p.archived?' archived':''}">
    <button type="button" class="story-card-open" data-action="switch-project" data-id="${esc(p.id)}" data-next="${esc(next.page)}" aria-label="${esc(p.name)}：${esc(next.label)}">
      <div class="story-cover"><span class="story-cover-title" aria-hidden="true">${esc(p.name)}</span>${info.cover?`<img src="${esc(projectCoverURL(p,info.cover))}" alt="" loading="lazy" decoding="async">`:''}<span class="story-cover-label">${p.archived?'已归档':'故事项目'}</span></div>
      <div class="story-card-content"><h2>${esc(p.name)}</h2><p>${info.episodes??p.episodes.length} 集 · ${info.shots} 镜</p>${workspaceAccount()?`<p class="story-access">${esc(projectAccessLabel(p))}</p>`:''}<div class="story-card-footer"><span>${esc(info.status)}</span><span class="story-continue">${esc(next.label)} ${icon('arrow',14)}</span></div></div>
    </button>
    ${canManageProject(p)?`<details class="story-card-menu" data-dismiss-menu><summary aria-label="${esc(p.name)}的更多操作">${icon('more',18)}</summary><div>
      ${workspaceAccount()?`<button type="button" data-action="project-share" data-id="${esc(p.id)}">${projectShared(p)?'取消共享':'共享项目'}</button>`:''}
      <button type="button" data-action="project-archive" data-id="${esc(p.id)}">${p.archived?'恢复项目':'归档项目'}</button>
      <button type="button" class="danger" data-action="delete-project" data-id="${esc(p.id)}">永久删除</button>
    </div></details>`:''}</article>`;
}
let homeSummary=null,homeOpening=false,homePolling=false;
function needsHomeWorkspace(el){
  return !state&&homeSummary&&['switch-project','new-project','project-archive','delete-project','project-share'].includes(el.dataset.action);
}
async function openHomeAction(el){
  if(homeOpening)return;
  homeOpening=true;el.setAttribute('aria-busy','true');el.disabled=true;
  try{
    await loadFullWorkspace();
    homeSummary=null;
    await actions[el.dataset.action](el);
  }finally{homeOpening=false;el.disabled=false;el.removeAttribute('aria-busy');}
}
// Back or forward from the summary home into a project opens the full workspace; the restored route then shows that entry.
// If loading fails, the home entry is shown again and the project entry stays for another try.
async function openHomeRoute(from){
  if(state||!homeSummary||homeOpening||!document.querySelector('.project-home'))return;
  homeOpening=true;
  try{await loadFullWorkspace();homeSummary=null;}
  catch(error){if(!state&&typeof productionReturnToEntry==='function')productionReturnToEntry(from);toast(error.message,true);}
  finally{homeOpening=false;}
}
async function openProjectHome(refresh=false){
  if(state||(refresh&&(homePolling||homeOpening||!document.querySelector('.project-home'))))return;
  homePolling=true;
  try{
    const summary=await api('/api/home',refresh?{onlyChanges:true}:{});
    if(!summary||state||(refresh&&homeOpening)||summary.pollSession!==resourcePollSession)return;
    homeSummary=summary;
    if(typeof productionWriteRoute==='function')productionWriteRoute();
    renderProjectHome(summary);
    if(summary.adoptionPending){
      homeOpening=true;
      try{
        await loadFullWorkspace({requireServices:true});
        homeSummary=null;await pollWorkbench();
      }catch(error){
        // Leave the rendered cards usable and the previous validator intact for the next poll.
        if(summary.pollSession===resourcePollSession)toast(error.message,true);
        return;
      }finally{homeOpening=false;}
    }
    acceptResourcePoll('/api/home',summary);
  }finally{homePolling=false;}
}
function renderProjectHome(summary=null){
  if(!summary)normalizeWorkspace();
  document.body.classList.remove('workbench-page');
  const allProjects=summary?summary.projects:state.projects,u=workspaceAccount();
  if(accountWorkspaceUser!==u?.id){accountWorkspaceUser=u?.id;accountWorkspace='personal';}
  const own=u?allProjects.filter(p=>p.access?.ownerId===u.id):allProjects;
  const shared=allProjects.filter(projectShared);
  const projects=u?(accountWorkspace==='shared'?shared:own):allProjects;
  const card=p=>projectCard(p,summary?p:projectCardInfo(p));
  const active=projects.filter(p=>!p.archived),archived=projects.filter(p=>p.archived);
  app.innerHTML=`<main class="project-home">
    <header class="project-home-top"><div class="brand">龙龙AI <span>STUDIO</span></div><div class="top-actions"><button id="save-status" class="save-status" data-action="save">${icon('check',13)}${conflict?'版本冲突 · 请先备份':dirty?'正在保存':savedLocationText()}</button><button type="button" class="button subtle small" data-action="read-local-draft" ${conflict?'':'data-admin-only'}>查阅本地草稿</button><button type="button" class="button subtle small" data-action="restore-workspace" data-admin-only>${icon('upload',15)} 恢复备份</button>${!projects.length&&(summary?.dreaminaAvailable||serviceConfig.dreaminaAvailable)?'<button type="button" class="button subtle small" data-action="dreamina-add" data-admin-only>添加 Dreamina 账号</button>':''}</div></header>
    <section class="project-home-content" aria-labelledby="project-home-title">${u?`<nav class="account-workspaces" aria-label="工作区"><button type="button" data-action="workspace-switch" data-workspace="personal" aria-pressed="${accountWorkspace==='personal'}">我的工作区 <span>${own.filter(p=>!p.archived).length}</span></button><button type="button" data-action="workspace-switch" data-workspace="shared" aria-pressed="${accountWorkspace==='shared'}">共享工作区 <span>${shared.filter(p=>!p.archived).length}</span></button></nav>`:''}<div class="project-home-heading"><div><h1 id="project-home-title">${u?(accountWorkspace==='shared'?'一起完成好故事':'我的故事'):active.length?'继续你的故事':'开始一个新的故事'}</h1>${u?`<p>${accountWorkspace==='shared'?'团队共享的项目，打开即可继续协作。':'新项目仅自己可见，可在项目菜单中开启共享。'}</p>`:active.length?'':'<p>粘贴或导入剧本开始创作。</p>'}</div>${active.length?`<span class="project-count">${active.length} 个项目</span>`:''}</div>
    <div class="story-grid">${!u||accountWorkspace==='personal'?`<button type="button" class="story-new-card" data-action="new-project"><span class="story-new-icon">${icon('plus',26)}</span><strong>开始新故事</strong><span>直接粘贴或导入剧本</span><small>项目信息自动整理</small></button>`:''}${active.map(card).join('')}</div>
    ${u&&accountWorkspace==='shared'&&!active.length?'<div class="workspace-empty"><h2>还没有共享项目</h2><p>在我的工作区打开项目菜单，选择“共享项目”，就可以一起制作。</p><button class="button subtle" type="button" data-action="workspace-switch" data-workspace="personal">前往我的工作区</button></div>':''}
    ${archived.length?`<details class="archived-projects"><summary>已归档项目 <span>${archived.length}</span>${icon('down',14)}</summary><div class="story-grid">${archived.map(card).join('')}</div></details>`:''}
    <footer class="project-home-footer"><span>${sharedWorkspaceMode()?'数据保存在本机':'数据保存在这台电脑'}</span><span>剧本 · 分镜 · 生成 · 导出</span></footer></section></main>`;
  document.querySelectorAll('.story-cover img').forEach(img=>img.addEventListener('error',()=>img.remove(),{once:true}));
  if(typeof renderIdentity==='function')renderIdentity();
  if(typeof lockAdminControls==='function')lockAdminControls();
  if(typeof renderConflict==='function')renderConflict();
}
icons.more='<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>';
// A missing cover falls back to the title already behind it.
document.addEventListener('error',event=>{if(event.target.matches?.('.story-cover img'))event.target.hidden=true;},true);
const renderWithProjects=render;
render=function(){
  if(state&&(page==='home'||!state.projects.length)){page='home';return renderProjectHome();}
  return renderWithProjects();
};
// Manual choices stop following automatic suggestions, even if the value is unchanged.
document.addEventListener('input',event=>{
  const el=event.target;if(el.dataset.scope==='project'&&project()?.projectMetadataAuto)delete project().projectMetadataAuto[el.dataset.field];
});
document.addEventListener('change',event=>{
  if(event.target.dataset.projectChoice&&project()?.projectMetadataAuto)delete project().projectMetadataAuto[event.target.dataset.projectChoice];
});
