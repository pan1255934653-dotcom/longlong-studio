'use strict';

// Older conflict files contain the whole local workspace, without a per-field merge base.
function localDraftFields(project){
  const rows=[];
  function add(scope,record,fields){
    for(const [key,label] of Object.entries(fields)){
      const value=record?.[key];
      if(typeof value==='string'&&value.trim())rows.push({label:scope+' / '+label,value});
    }
  }
  function episode(scope,record){
    add(scope,record,{script:'剧本'});
    const shotFields={title:'镜头名',source:'原文',action:'动作',dialogue:'台词',opening:'开场',ending:'结束',framing:'机位',sound:'声音',prompt:'视频描述',blockingPrompt:'首帧描述'};
    if(Array.isArray(record.shots))record.shots.forEach((shot,index)=>{
      add(scope+' · 第 '+(index+1)+' 镜'+(shot?.title?' · '+shot.title:''),shot,shotFields);
    });
  }
  add('项目信息',project,{name:'项目名',description:'简介',storyMemory:'故事记忆',style:'风格',originalText:'导入原文'});
  const episodes=Array.isArray(project.episodes)?project.episodes.filter(e=>e&&typeof e==='object'):[];
  // The open episode is edited on the project until it is synchronized to the episode.
  const active=episodes.find(e=>e.id===project.activeEpisodeId);
  episode(project.episode||active?.name||'当前分集',{script:project.script??active?.script,shots:project.shots??active?.shots});
  for(const ep of episodes){
    if(ep!==active)episode(ep.name||'其他分集',ep);
  }
  const visualFields={name:'名称',description:'描述',appearance:'外观',outfit:'服装',layout:'布局',scale:'比例',imagePrompt:'生图描述',voicePrompt:'声音描述'};
  if(Array.isArray(project.assets))for(const asset of project.assets){
    const scope='素材 · '+(asset?.name||'未命名');
    add(scope,asset,visualFields);
    for(const [id,look] of Object.entries(asset?.episodeLooks||{})){
      add(scope+' · '+(episodes.find(e=>e.id===id)?.name||id),look,visualFields);
    }
  }
  return rows;
}

function showLocalDraft(fileName,projects,activeId){
  openDialog('查阅本地草稿',`<p class="hint"></p>
    <label class="field"><span>项目</span><select data-draft-project></select></label>
    <label class="field"><span>查找文字</span><input type="search" data-draft-search placeholder="输入镜头名、字段或原文"></label>
    <label class="field"><span>草稿字段</span><select data-draft-field></select></label>
    <div data-draft-pages><button type="button" class="button subtle small" data-draft-prev>上一页</button>
      <span class="hint" data-draft-count aria-live="polite"></span>
      <button type="button" class="button subtle small" data-draft-next>下一页</button></div>
    <label class="field"><span>原文</span><textarea data-draft-text rows="7" readonly></textarea></label>
    <button type="button" class="button subtle" data-draft-copy>复制这段文字</button>`,null,()=>{});
  const dialog=$('#dialog'),form=$('form',dialog);
  $('.hint',form).textContent=fileName+' · 选择文字，复制到原项目的相应位置后保存。';
  form.onsubmit=e=>e.preventDefault();
  const projectSelect=$('[data-draft-project]',form),fieldSelect=$('[data-draft-field]',form);
  const search=$('[data-draft-search]',form),body=$('[data-draft-text]',form),copy=$('[data-draft-copy]',form);
  const prev=$('[data-draft-prev]',form),next=$('[data-draft-next]',form),count=$('[data-draft-count]',form);
  const pageSize=80;
  let rows=[],matches=[],offset=0;
  function selectField(){
    body.value=rows[Number(fieldSelect.value)]?.value||'';
    copy.disabled=!fieldSelect.options.length;
    if(copy.disabled)body.value='';
  }
  function showPage(){
    const end=Math.min(offset+pageSize,matches.length);
    fieldSelect.replaceChildren(...matches.slice(offset,end).map(i=>new Option(rows[i].label,String(i))));
    prev.disabled=offset===0;next.disabled=end>=matches.length;
    prev.hidden=next.hidden=matches.length<=pageSize;
    count.textContent=matches.length?'第 '+(offset+1)+'–'+end+' 项，共 '+matches.length+' 项':'没有符合条件的字段';
    selectField();
  }
  function filter(){
    const term=search.value.trim();matches=[];offset=0;
    rows.forEach(({label,value},index)=>{
      if(!term||label.includes(term)||value.includes(term))matches.push(index);
    });
    showPage();
  }
  prev.onclick=()=>{offset=Math.max(0,offset-pageSize);showPage();};
  next.onclick=()=>{if(offset+pageSize<matches.length){offset+=pageSize;showPage();}};
  function selectProject(){
    rows=localDraftFields(projects[Number(projectSelect.value)]);search.value='';filter();
  }
  projects.forEach((p,index)=>projectSelect.add(new Option(p.name||'未命名项目',String(index),false,p.id===activeId)));
  selectProject();projectSelect.onchange=selectProject;fieldSelect.onchange=selectField;search.oninput=filter;
  copy.onclick=async()=>{
    try{await copyText(body.value);toast('已复制草稿原文。');}catch(e){body.select();toast(e.message,true);}
  };
  dialog.addEventListener('close',()=>{if(form.parentNode===dialog)form.remove();},{once:true});
}

actions['read-local-draft']=()=>{
  const generation=resourcePollSession;
  pickFile('.json,application/json',async file=>{
    let data;
    try{data=JSON.parse(await file.text());}catch{throw Error('无法读取 JSON，请选择下载的本地未保存改动文件。');}
    if(resourcePollSession!==generation)return;
    const projects=data?.state?.projects;
    if(data?.format!=='longlong-workspace'||data.localUnsaved!==true||!Array.isArray(projects)||
       !projects.length||projects.some(p=>!p||typeof p!=='object'||Array.isArray(p))){
      throw Error('请选择「下载本地改动」保存的草稿 JSON。');
    }
    if($('#dialog').open)throw Error('请先关闭当前窗口，再查阅本地草稿。');
    showLocalDraft(file.name,projects,project()?.id||data.state.activeProjectId);
  });
};
