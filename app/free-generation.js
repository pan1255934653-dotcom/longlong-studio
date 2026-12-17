// Project conversations use the existing canvas task, media and workspace APIs.
const freeGeneration = (() => {
  const desktop = matchMedia('(min-width: 900px)');
  const legacy = 'legacy-canvas';
  const pending = new Set();
  let scope, draft, drafts, dialog, allowSend=false;

  function blank(thread = '') { return {thread, kind:'text', text:'', refs:[], history:false}; }
  function key(p) { return 'longlong.free-generation.' + (session.user?.id || 'local') + '.' + p.id; }
  function remember() {
    drafts.set(draft.thread,draft);
    try { sessionStorage.setItem(scope,JSON.stringify({active:draft.thread,entries:[...drafts]})); } catch {}
  }
  function enter(p) {
    if (key(p) === scope) return;
    scope=key(p);drafts=new Map();draft=blank();
    try {
      const saved=JSON.parse(sessionStorage.getItem(scope));
      if(Array.isArray(saved?.entries)){
        drafts=new Map(saved.entries);
        draft=drafts.get(saved.active) || blank();
      } else if(Array.isArray(saved?.refs)) draft=saved;
      draft.history=false;
    } catch {}
  }
  function switchThread(id) {
    if(!draft.thread && (draft.text.trim() || draft.refs.length)){
      drafts.delete('');
      draft.thread=uid();
    }
    remember();
    draft=drafts.get(id) || blank(id);
    draft.history=false;
  }
  function asset(id) {
    const m = getMedia(id);
    return m && {id,kind:m.mime?.startsWith('video/')?'video':'image',name:m.name,url:mediaURL(id)};
  }
  function route(p) {
    const kind = draft.kind;
    const options = workbenchGenerationDefaults(p,{kind});
    const providers = workbenchConnections(kind).map(c => {
      const workflows = serviceConfig.workflows.filter(w => generationRouteCompatible(w,c,kind));
      return {id:c.id,name:[c[kind+'Model'],c.name].filter(Boolean).join(' · '),workflows,requiresFlow:['comfyui','runninghub'].includes(c.type)};
    }).filter(c => !c.requiresFlow || c.workflows.length);
    // Colleagues do not pick models or workflows: workbenchGenerationDefaults already chose a ready one for them.
    const staff = typeof isAdmin === 'function' && !isAdmin();
    const provider = providers.find(c => c.id === options.providerId) || (!staff && providers.length===1 ? providers[0] : null);
    const workflows = provider?.workflows || [];
    const workflowId = workflows.find(w => w.id === options.workflowId)?.id || (provider?.requiresFlow && (workflows.length===1 || staff) ? workflows[0].id : '');
    return {providers,providerId:provider?.id || '',workflows,workflowId,canGenerate:!!provider && (!provider.requiresFlow || !!workflowId)};
  }
  function recentJob(p,id) { return jobs.find(j => j.projectId===p.id && j.canvasNodeId===id); }
  function output(p,n) {
    const j = recentJob(p,n.id);
    const result = j?.result || n.results?.at(-1);
    let status = j?.status || (result?'done':'draft');
    if (jobExecutingStatus(status)) status='running';
    if (['failed','remote_failed'].includes(status)) status='failed';
    else if (!['running','queued','done','draft'].includes(status)) status='attention';
    return {id:n.id,kind:n.type,prompt:n.chatPrompt,status,text:result?.text || j?.partial || '',
      media:(result?.media || []).map(m=>asset(m.id)).filter(Boolean),
      references:(n.chatRefs || []).map(asset).filter(Boolean),stateLabel:j && jobStateLabel(j),retried:!!n.retriedBy,taskLabel:'查看任务',error:j?(typeof jobPlainError==='function'?jobPlainError(j,j.errorSummary||(typeof j.error==='string'?j.error:'')):(j.errorSummary||j.error||'')):''};
  }
  function oldTurns(nodes) {
    return nodes.flatMap(n => {
      const results = [...(n.results || [])];
      if ((n.text && !results.some(r=>r.text===n.text)) || (n.mediaId && !results.some(r=>r.media?.some(m=>m.id===n.mediaId))) || !results.length)
        results.push({text:n.text,media:n.mediaId?[{id:n.mediaId}]:[]});
      return results.map((r,i)=>({id:n.id+'-'+i,prompt:n.title || '旧画布记录',kind:n.type,status:'done',text:r.text,
        media:(r.media || []).map(m=>asset(m.id)).filter(Boolean),references:[]}));
    });
  }
  function model(p) {
    const threads = new Map(), turns = [], old = [];
    for (const n of p.canvas.nodes) {
      if (n.chatReference) continue;
      if (!n.chatThread) { old.push(n); continue; }
      if (!threads.has(n.chatThread)) threads.set(n.chatThread,{id:n.chatThread,title:n.chatPrompt});
      if (n.chatThread===draft.thread) turns.push(output(p,n));
    }
    for(const [id,local] of drafts){
      if(id && id!==legacy && !threads.has(id) && (local.text.trim() || local.refs.length))
        threads.set(id,{id,title:local.text.trim().slice(0,60) || '参考素材草稿'});
    }
    const list = [...threads.values()].reverse();
    if (old.length) list.push({id:legacy,title:'旧画布记录'});
    if (draft.thread===legacy) turns.push(...oldTurns(old));
    const options=route(p);
    const busy=pending.has(scope) || turns.some(t=>['running','queued'].includes(t.status));
    allowSend=options.canGenerate && !busy;
    return {...options,kind:draft.kind,draft:draft.text,activeId:draft.thread,threads:list,turns,
      pinnedHistory:desktop.matches,historyOpen:draft.history,attachments:draft.refs.map(asset).filter(Boolean),
      busy};
  }
  function panel(p) { enter(p); return '<section id="free-generation" aria-label="自由生成">'+FreeGenerationView.render(model(p))+'</section>'; }
  function fit() {
    const box=document.getElementById('free-generation');
    if (box) box.style.height=Math.max(240,(window.visualViewport?.height || innerHeight)-box.getBoundingClientRect().top-16)+'px';
  }
  function refresh(bottom=false) {
    const box=document.getElementById('free-generation');
    if (!box || page!=='canvas' || !state) return;
    const p=project(); enter(p);
    const input=box.querySelector('[data-fg-input]'), focused=document.activeElement===input;
    const pos=focused?[input.selectionStart,input.selectionEnd]:null;
    const scroll=box.querySelector('[data-fg-scroll]'), top=scroll?.scrollTop||0;
    const follow=bottom || !scroll || scroll.scrollHeight-scroll.clientHeight-top<40;
    box.innerHTML=FreeGenerationView.render(model(p));
    const target=box.querySelector('[data-fg-scroll]');
    target.scrollTop=follow?target.scrollHeight:top;
    if(pos){const next=box.querySelector('[data-fg-input]');next.focus({preventScroll:true});next.setSelectionRange(...pos);}
    fit();
  }
  async function submit(p,n) {
    const owner=scope;
    if (pending.has(owner)) return;
    pending.add(owner);refresh(true);
    try {
      await saveNow();
      if (!state || key(project())!==owner) return;
      const parameters=n.type==='video'?{ratio:await resolveVideoRatio(p)}:{};
      if (!state || key(project())!==owner) return;
      const response=await api('/api/jobs',jsonOptions({operation:'canvas',kind:n.type,projectId:p.id,
        episodeId:n.chatEpisode,canvasNodeId:n.id,providerId:n.providerId,workflowId:n.workflowId||null,
        chatTurnId:n.id,shotIds:[],parameters,autoAdopt:true,submitDirectly:n.type!=='text'}));
      if (!state || key(project())!==owner) return;
      for (const j of response.jobs || []) if (!jobs.some(old=>old.id===j.id)) jobs.unshift(j);
      productionSubmitted();
    } finally {pending.delete(owner);if(scope===owner)refresh(true);}
  }
  async function send(p) {
    const vm=model(p), prompt=draft.text.trim();
    if (!prompt || !vm.canGenerate || vm.busy) return;
    const thread=draft.thread && draft.thread!==legacy ? draft.thread : uid();
    const history=vm.turns.filter(t=>t.status==='done').flatMap(t=>['用户：'+t.prompt,...(t.text?['回复：'+t.text]:[])]);
    const n={id:uid(),type:draft.kind,title:prompt.slice(0,60),chatPrompt:prompt,chatThread:thread,chatEpisode:p.activeEpisodeId,
      chatRefs:[...draft.refs],text:history.length?[...history,'用户：'+prompt].join('\n\n'):prompt,
      providerId:vm.providerId,workflowId:vm.workflowId,parameters:{}};
    for(const id of n.chatRefs){
      const m=asset(id);
      if(!m) throw new Error('参考素材已移除，请重新选择。');
    }
    for(const id of n.chatRefs){
      const ref={id:uid(),type:asset(id).kind,mediaId:id,chatReference:true,text:''};
      p.canvas.nodes.push(ref);p.canvas.edges.push({id:uid(),from:ref.id,to:n.id});
    }
    p.canvas.nodes.push(n);changed();
    drafts.delete(draft.thread);draft={...blank(thread),kind:n.type};remember();
    await submit(p,n);
  }
  function showMedia(id) {
    const m=asset(id);if(!m)return;
    if(!dialog?.isConnected){dialog=document.createElement('dialog');dialog.className='fg-dialog';document.body.append(dialog);}
    dialog.innerHTML=FreeGenerationView.renderLightbox(m);if(!dialog.open)dialog.showModal();
    if(!dialog.dataset.outsideClose){dialog.dataset.outsideClose='1';dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close();});}
  }
  // A result goes back into the main line as a reference image of a character or place, or as a version of a shot.
  // The media is already in the workspace, so this only records where it is used.
  const planOf=(v,eid=v.activeEpisodeId)=>v.episodes?.find(e=>e.id===eid)?.activePlanId||eid+'-plan';
  const episodeShots=(v,eid)=>eid===v.activeEpisodeId?v.shots:v.episodes.find(e=>e.id===eid)?.shots||[];
  let lastUse=null;
  function useOptions(p,id,image,eid){
    const looks=image?p.assets.filter(a=>a.kind!=='voice'):[],shots=episodeShots(p,eid),no=s=>String(shots.indexOf(s)+1).padStart(2,'0');
    const kinds={character:'角色',scene:'场景',prop:'道具'};
    const firstShot=shots.find(s=>!s.selectedId)||shots[0],firstLook=looks.find(a=>!assetView(p,a,eid).mediaId)||looks[0];
    const pick=image&&firstLook?'asset:'+firstLook.id:'shot:'+firstShot?.id;
    const assetOptions=looks.map(a=>`<option value="asset:${esc(a.id)}" ${pick==='asset:'+a.id?'selected':''}>${esc((kinds[a.kind]||'')+' · '+a.name)}</option>`).join(''),shotOptions=shots.map(s=>`<option value="shot:${esc(s.id)}" ${pick==='shot:'+s.id?'selected':''}>${esc(no(s)+' · '+s.title)}</option>`).join('');
    // A video can only be a shot version, so it lists the shots without grouping.
    return image?(assetOptions?`<optgroup label="角色和场景的参考图">${assetOptions}</optgroup>`:'')+(shotOptions?`<optgroup label="镜头的一个版本">${shotOptions}</optgroup>`:''):shotOptions;
  }
  function useInMainline(p,id){
    const m=getMedia(id);if(!m)return toast('这个素材已经不在了。',true);
    const image=m.mime.startsWith('image/'),video=m.mime.startsWith('video/');if(!image&&!video)return;
    const episodes=p.episodes||[],multi=episodes.length>1,anyShots=p.shots.length||episodes.some(e=>episodeShots(p,e.id).length);
    if(!(image&&p.assets.some(a=>a.kind!=='voice'))&&!anyShots)return toast(image?'这个项目还没有角色、场景或镜头。先在剧本里拆成镜头。':'这个项目还没有镜头。先在剧本里拆成镜头。');
    const prompt=p.canvas.nodes.find(n=>(n.results||[]).some(r=>(r.media||[]).some(x=>x.id===id))||n.mediaId===id)?.chatPrompt||'';
    // The lists belong to the episode and plan shown when the dialog opened. A colleague can switch either meanwhile.
    const plans=Object.fromEntries(episodes.map(e=>[e.id,planOf(p,e.id)]));
    // Open on an episode that has somewhere to put it: a video needs shots. A project without episodes writes to the project itself.
    // The episode is fixed here, so a refresh that changes the open episode while the dialog is up cannot move the result.
    const looks=image&&p.assets.some(a=>a.kind!=='voice'),start=!episodes.length?undefined:looks||episodeShots(p,p.activeEpisodeId).length?p.activeEpisodeId:(episodes.find(e=>episodeShots(p,e.id).length)||episodes[0]).id;
    const episodeField=multi?`<label class="field"><span>分集</span><select name="episode" data-fg-use-episode>${optionList(p.episodes,start)}</select></label>`:'';
    openDialog(image?'把这张图用到项目':'把这段视频加到镜头',`${episodeField}<label class="field"><span>${image?'放到':'镜头'}</span><select name="target" data-fg-use-target>${useOptions(p,id,image,start)}</select></label><p class="hint">${image?'原图':'原视频'}仍留在这段对话里。</p>`,'确定',async data=>{
      // Let a running background refresh land first, so the checks below see where this will be written.
      await saveNow();
      let cur=project();if(cur?.id!==p.id)throw new Error('项目已切换，请回到原项目再试。');
      const episodeId=start===undefined?undefined:String(data.get('episode')||start),[kind,target]=String(data.get('target')).split(':');
      const gone=episodeId===undefined?!!cur.episodes?.length:!cur.episodes?.some(e=>e.id===episodeId)||kind==='shot'&&planOf(cur,episodeId)!==plans[episodeId];
      if(gone)throw new Error('分集或分镜方案已经换了。请关掉这个窗口，再点一次「用到项目」重新选择。');
      if(!target)throw new Error('这一集还没有镜头，换一集再试。');
      // Everything that can stop it is checked before the episode changes, so a refusal leaves the person where they were.
      if(kind==='shot'){
        const s=episodeShots(cur,episodeId).find(s=>s.id===target);if(!s)throw new Error('这个镜头已经不在了。');
        if(s.candidates.some(c=>c.mediaId===id))return toast(`镜头「${s.title}」里已经有这一版，去「分镜出片」可换用。`);
      }else if(!cur.assets.some(a=>a.id===target))throw new Error('这个角色或场景已经不在了。');
      // Writing happens in the open episode, so the existing save and conflict checks cover it.
      if(episodeId!==undefined&&cur.activeEpisodeId!==episodeId){switchEpisode(episodeId);cur=project();}
      const episodeName=cur.episode;
      // Success is only reported once saved: a conflicting plan switch or episode removal stops the save instead.
      const commit=async(message,use)=>{
        changed();
        try{await saveNow();}catch(e){
          const shared=e.status===409&&e.data?.state?.projects.find(x=>x.id===p.id);
          if(shared&&episodeId!==undefined&&!shared.episodes?.some(x=>x.id===episodeId))throw new Error('这一集已移入回收站，这次没有保存。请载入共享新版本后，再点「用到项目」重新选择。');
          throw e;
        }
        lastUse={...use,projectId:p.id,episodeId};
        toast((multi?episodeName+'：':'')+message);
        toastActions('<button type="button" class="toast-action" data-action="fg-use-open">去看看</button>');
      };
      if(kind==='shot'){
        const s=cur.shots.find(s=>s.id===target);
        const c={id:uid(),mediaId:id,createdAt:now(),inputSnapshot:{title:s.title,prompt,provenance:'自由生成'}};
        s.candidates.push(c);const used=!s.selectedId;if(used)s.selectedId=c.id;
        return commit(used?`已加到镜头「${s.title}」，并已用这一版。`:`已加到镜头「${s.title}」，去「分镜出片」可换用这一版。`,{kind:'shot',shotId:s.id,candidateId:c.id});
      }
      const a=cur.assets.find(a=>a.id===target);
      // Same rule as importing a reference: the first image is shared; after that it is this episode's look.
      const record=a.episodeLooks?.[episodeId]||(assetView(cur,a,episodeId).mediaId?ensureAssetVisualRecord(cur,a,episodeId):a);
      record.versions||=[];
      if(!record.versions.some(v=>v.mediaId===id))record.versions.push({id:uid(),name:'自由生成',description:prompt.slice(0,200),mediaId:id,createdAt:now()});
      const v=record.versions.find(v=>v.mediaId===id);record.currentVersionId=v.id;record.mediaId=id;
      includeEpisodeAsset(cur,a.id,episodeId);return commit(`已设为「${a.name}」的参考图。`,{kind:'asset',assetId:a.id});
    });
    // Another episode brings its own shots; reference images stay listed.
    const pickEpisode=document.querySelector('#dialog [data-fg-use-episode]'),targetBox=document.querySelector('#dialog [data-fg-use-target]');
    pickEpisode?.addEventListener('change',()=>{if(targetBox)targetBox.innerHTML=useOptions(project(),id,image,pickEpisode.value);});
  }
  // The toast after 用到项目 offers one look at where the result went.
  function lastUseHere(){
    const u=lastUse,p=project();
    if(!u||p?.id!==u.projectId)return null;
    if(p.activeEpisodeId!==u.episodeId)switchEpisode(u.episodeId);
    return {u,p:project()};
  }
  actions['fg-use-open']=()=>{
    $('#toast')?.classList.remove('show');const here=lastUseHere();if(!here)return toast('已经换到别的项目了。');
    const {u,p}=here;
    if(u.kind==='shot'){const s=p.shots.find(s=>s.id===u.shotId);if(!s)return toast('这个镜头已经不在了。');shotId=s.id;candidateId=u.candidateId;filter='all';navigate('board');return;}
    const a=p.assets.find(a=>a.id===u.assetId);if(!a)return toast('这个角色或场景已经不在了。');
    // A filter or search left on the asset page would hide it and close the detail again.
    if(!assetWorkspaceList(p).some(x=>x.id===a.id)){assetFilter='all';assetSearch='';}
    if(!assetWorkspaceList(p).some(x=>x.id===a.id))assetLibraryScope='project';
    openAssetDetail(a);
  };
  async function act(el){
    const p=project(),action=el.dataset.fgAction,id=el.dataset.id;
    if(action==='send')return send(p);
    if(action==='resume'){const n=p.canvas.nodes.find(n=>n.id===id && n.chatThread===draft.thread);if(n && !recentJob(p,id))return submit(p,n);return;}
    if(action==='retry'){
      // One turn maps to one job on the server, so a retry is a fresh turn with the same words and references.
      const n=p.canvas.nodes.find(n=>n.id===id && n.chatThread===draft.thread),old=recentJob(p,id);
      if(!n || n.retriedBy || !['failed','remote_failed'].includes(old?.status) || pending.has(scope) || model(p).busy)return;
      // A new turn is only safe when the lifecycle table (app/job-status.js) says so: the whole record proves nothing
      // left the app, or the model gave a final answer. Anything else is picked up in the original task, which keeps
      // its one charge.
      const exit=jobExit(old);
      if(!['unsent','model_failed'].includes(exit?.phase))return openJobReview(old.id,'原任务可能已接单或已记入预算，直接新建可能多花一次钱。请先在任务里继续或核对。');
      const owner=scope;
      const again=()=>{
        const cur=project(),live=cur?.canvas.nodes.find(x=>x.id===id);
        if(!state || key(cur)!==owner || !live || live.retriedBy || pending.has(scope) || model(cur).busy)return;
        const next={...live,id:uid(),results:[]};delete next.retriedBy;live.retriedBy=next.id;
        cur.canvas.nodes.push(next);
        for(const e of cur.canvas.edges.filter(e=>e.to===live.id))cur.canvas.edges.push({id:uid(),from:e.from,to:next.id});
        changed();return submit(cur,next);
      };
      // A failure before anything reached the provider cannot be billed twice: send it again straight away.
      if(!exit.risk)return again();
      return openDialog('重新生成','<p>将用相同的文字和参考素材新建任务。原任务可能已被模型端接单，重新生成可能多花一次钱。</p>','仍要重新生成',async()=>again());
    }
    if(action==='task'){const j=recentJob(p,id);if(j)return openJobReview(j.id);return;}
    if(action==='open'){showMedia(id);return;}
    if(action==='close-modal'){dialog.close();return;}
    if(action==='use'){if(dialog?.open)dialog.close();return useInMainline(p,id);}
    if(action==='reference'){
      if(dialog?.open)dialog.close();
      if(!draft.refs.includes(id))draft.refs.push(id);
      if(draft.kind==='text')draft.kind=asset(id)?.kind || 'image';
    }
    if(action==='remove')draft.refs=draft.refs.filter(ref=>ref!==id);
    if(action==='attach'){
      const owner=scope,current=draft;
      return pickFile('image/*,video/*',async file=>{
        if(!/^(image|video)\//.test(file.type))throw new Error('请选择图片或视频。');
        const m=await upload(file);if(scope!==owner || draft!==current || page!=='canvas')return;
        draft.refs.push(m.id);if(draft.kind==='text')draft.kind=m.mime.startsWith('video/')?'video':'image';
        remember();refresh();
      });
    }
    if(action==='kind'){
      if(el.dataset.kind==='text' && draft.refs.length){toast('请先移除参考素材，再切换为文字。');return;}
      draft.kind=el.dataset.kind;
    }
    if(action==='new' || action==='thread')switchThread(action==='thread'?id:'');
    const drawer=desktop.matches?null:document.querySelector('#free-generation .fg-drawer-wrap.is-open');
    if(action==='history')draft.history=!draft.history;
    if(action==='close-history')draft.history=false;
    // The page re-renders, so the drawer is told where it came from and where it goes.
    if(drawer&&!draft.history){globalThis.motionLeave?.(drawer.querySelector('.fg-drawer'),'drawer');globalThis.motionLeave?.(drawer.querySelector('.fg-backdrop'),'fade');}
    remember();refresh(action==='thread');
    if(action==='history'&&draft.history&&!desktop.matches){const wrap=document.querySelector('#free-generation .fg-drawer-wrap.is-open');if(wrap){wrap.classList.add('motion-open');setTimeout(()=>wrap.classList.remove('motion-open'),420);}}
  }
  document.addEventListener('click',e=>{
    const el=e.target.closest('[data-fg-action]');
    if(!el || !(el.closest('#free-generation') || dialog?.contains(el)))return;
    act(el).catch(err=>toast(err.message,true));
  });
  document.addEventListener('input',e=>{
    if(!e.target.matches('#free-generation [data-fg-input]'))return;
    draft.text=e.target.value;remember();
    document.querySelector('#free-generation [data-fg-action="send"]').disabled=!draft.text.trim() || !allowSend;
  });
  document.addEventListener('change',e=>{
    if(!e.target.matches('#free-generation select'))return;
    const p=project(), vm=route(p), provider=e.target.hasAttribute('data-fg-provider');
    saveWorkbenchGeneration(p,draft.kind,{providerId:provider?e.target.value:vm.providerId,workflowId:provider?'':e.target.value});
    refresh();
  });
  document.addEventListener('keydown',e=>{
    if (!e.target.closest('#free-generation'))return;
    if(e.key==='Escape' && draft.history){draft.history=false;refresh();}
    if(e.target.matches('[data-fg-input]') && e.key==='Enter' && !e.shiftKey && !e.isComposing && e.keyCode!==229){
      e.preventDefault();send(project()).catch(err=>toast(err.message,true));
    }
  });
  desktop.addEventListener('change',()=>{if(draft)draft.history=false;refresh();});
  window.addEventListener('resize',fit);
  window.visualViewport?.addEventListener('resize',fit);
  return {panel,refresh,fit};
})();
function refreshFreeGeneration(){freeGeneration.refresh();}
