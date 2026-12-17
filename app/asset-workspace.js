'use strict';

// View state belongs to a project/episode, never to the saved asset records.
const assetWorkspaceViews=new Map();
function assetWorkspaceView(p){
 const key=JSON.stringify([p.id,p.activeEpisodeId]);
 if(!assetWorkspaceViews.has(key))assetWorkspaceViews.set(key,{id:null,tab:'image',mode:'grid',closed:true,drawer:false,selectionMode:false,checked:[]});
 return assetWorkspaceViews.get(key);
}
function projectNarratorVoice(p,a){
 return a.kind==='voice'&&standaloneVoiceAsset(p,a)&&(p.narratorVoiceId===a.id||voiceLabel(a.name).mode==='narration');
}
function assetWorkspaceScopeAssets(p){
 // One episode means one list: everything in the project shows, so nothing seems lost.
 const scoped=assetLibraryScope==='project'||p.episodes.length<2?p.assets.map(a=>assetView(p,a)):episodeAssets(p);
 return scoped.filter(a=>(a.kind!=='voice'||standaloneVoiceAsset(p,a))&&!projectNarratorVoice(p,a));
}
function assetWorkspaceList(p){
 return assetWorkspaceScopeAssets(p).filter(a=>(assetFilter==='all'||a.kind===assetFilter||assetFilter==='character'&&a.kind==='voice')&&(!assetSearch||[a.name,...a.aliases||[]].join(' ').toLowerCase().includes(assetSearch.toLowerCase())));
}
function assetWorkspaceSelection(p,list){
 const view=assetWorkspaceView(p);
 if(view.selectionMode){
  const valid=new Set(assetWorkspaceScopeAssets(p).map(a=>a.id));
  view.checked=(view.checked||[]).filter(id=>valid.has(id));
  view.closed=true;view.drawer=false;
  return null;
 }
 if(!list.some(a=>a.id===view.id)){view.id=list[0]?.id||null;view.tab=list[0]?.kind==='voice'?'voice':'image';view.closed=true;view.drawer=false;}
 const a=list.find(a=>a.id===view.id);
 if(a?.kind==='voice'&&view.tab==='image'||a&&!['voice','character'].includes(a.kind)&&view.tab==='voice')view.tab=a.kind==='voice'?'voice':'image';
 return a;
}
function assetWorkspaceInteraction(view,a){
 if(view.selectionMode)return 'select';
 return a&&!view.closed?'edit':'browse';
}
function assetWorkspacePrompt(p,a){
 const prompt=(a.imagePrompt||'').trim();
 return `<div class="asset-prompt"><div class="asset-prompt-head"><label for="asset-prompt-${esc(a.id)}">生图提示词</label><button class="text-button" data-action="asset-prompt" data-id="${esc(a.id)}">${prompt?'AI 重写':'AI 写'}</button></div><textarea id="asset-prompt-${esc(a.id)}" class="asset-prompt-input" data-asset-prompt-input="${esc(a.id)}" data-project="${esc(p.id)}" data-episode="${esc(p.activeEpisodeId)}" aria-label="${esc(a.name)}的生图提示词" rows="9" placeholder="直接输入生图提示词，或在下方填入基础草稿。">${esc(a.imagePrompt||'')}</textarea><div class="asset-prompt-footer"><span class="asset-prompt-origin"></span><button class="text-button asset-fill-prompt" data-action="asset-fill-prompt" data-id="${esc(a.id)}" ${prompt?'hidden':''}>填入基础草稿</button><span class="asset-prompt-save" role="status" aria-live="polite"></span><button class="text-button asset-save-retry" data-action="asset-save-retry" hidden>重试保存</button></div></div>`;
}
function assetWorkspaceImage(p,a){
 const version=assetPreviewVersion(p,a),m=getMedia(version.mediaId),isNew=!!m&&m.id!==a.mediaId;if(!m?.mime.startsWith('image/'))return a.mediaId?'<p class="inline-error">参考文件不可用，请重新导入图片。</p>':'';
 return `<div class="asset-image-wrap"><button class="asset-preview ${esc(a.kind)}" data-action="asset-preview" data-id="${esc(a.id)}" aria-label="预览 ${esc(a.name)} 的参考图"><img data-asset-image src="${mediaURL(m.id)}" alt="${esc(a.name)}的参考图"><span class="asset-preview-hint">${isNew?'新生成预览 · 点击放大':'点击放大参考图'}</span></button><div class="asset-image-error" hidden>${icon('assets',28)}<strong>图片加载失败</strong><button class="text-button" data-action="asset-image-retry">重新加载</button></div></div>${isNew?`<div class="asset-preview-choice"><span>新生成预览</span><button class="text-button" data-action="use-asset-version" data-id="${esc(a.id)}" data-version="${esc(version.id)}">设为当前参考</button></div>`:''}`;
}
function assetRelationshipUsage(p,a){
 const episode=p.episodes?.find(e=>e.id===p.activeEpisodeId)||{shots:p.shots},shots=episode.id===p.activeEpisodeId?p.shots:episode.shots||[];
 const rows=shots.flatMap(s=>(s.assetRelations?.states||[]).filter(r=>r.assetIds.includes(a.id)).map(r=>({shot:s.title,...r})));
 if(!rows.length)return '';
 return `<details class="asset-relationship-summary"><summary><span><strong>本集人物与物品关系</strong><small>${rows.length} 条</small></span>${icon('down',14)}</summary><div class="asset-relationship-rows">${rows.map(r=>`<p class="asset-usage"><strong>${esc(r.shot)}${r.view?` · 画面 ${r.view}`:''}</strong><br>${esc(r.text)}</p>`).join('')}<p class="hint">按剧情及当前分镜整理。可在分镜「补全引用」中调整关系。</p></div></details>`;
}
function assetWorkspaceEpisodeShots(p,e){
 return e.id===p.activeEpisodeId?p.shots||[]:e.shots||[];
}
function assetWorkspaceBoundRows(p,a){
 return p.episodes.flatMap((e,episodeIndex)=>assetWorkspaceEpisodeShots(p,e).filter(s=>boundRefs(s).some(r=>r.assetId===a.id)).map((s,shotIndex)=>({episodeId:e.id,episode:e.name||`第 ${episodeIndex+1} 集`,shotId:s.id,shot:s.title||s.id,shotIndex})));
}
function assetBindingGroups(p,a){
 const groups=new Map();
 for(const row of assetWorkspaceBoundRows(p,a)){
  if(!groups.has(row.episodeId))groups.set(row.episodeId,{id:row.episodeId,name:row.episode,shots:[]});
  groups.get(row.episodeId).shots.push(row);
 }
 return [...groups.values()];
}
function assetBindingSummary(p,a){
 const groups=assetBindingGroups(p,a),total=groups.reduce((sum,g)=>sum+g.shots.length,0);
 if(!total)return '<div class="asset-section-heading"><h3>参考图绑定</h3><span>0 镜</span></div><p class="hint">尚无镜头绑定。</p>';
 const counts=groups.slice(0,4).map(g=>`<span>${esc(g.name)} ${g.shots.length}</span>`).join(''),rest=groups.length>4?`<span>另 ${groups.length-4} 章</span>`:'';
 return `<details class="asset-binding-summary"><summary><span class="asset-binding-summary-copy"><strong>参考图绑定</strong><small>已用于 ${total} 镜 · ${groups.length} 章</small><span class="asset-binding-counts">${counts}${rest}</span></span>${icon('down',14)}</summary><div class="asset-binding-chapters">${groups.map(g=>`<section><div class="asset-binding-chapter"><strong>${esc(g.name)}</strong><span>${g.shots.length} 镜</span></div>${g.shots.map(row=>`<button type="button" class="asset-binding-shot" data-action="asset-binding-open" data-episode="${esc(row.episodeId)}" data-shot="${esc(row.shotId)}"><span>${esc(row.shot)}</span>${icon('arrow',14)}</button>`).join('')}</section>`).join('')}</div></details>`;
}
function assetWorkspaceVersions(p,a){
 const uses=(assetSourceCache.get(assetSourceKey(p))?.sceneUsage||[]).filter(x=>x.assetIds?.includes(a.id));
 return `${assetRelationshipUsage(p,a)}<div class="asset-section-heading"><h3>参考版本 <span>${a.versions?.length||0} 个版本</span></h3></div>${a.kind==='voice'?'<p class="hint">声音的试听与版本切换位于「声音」标签页。</p>':`<div class="asset-version-list">${(a.versions||[]).map(v=>`<div class="asset-version"><div class="asset-version-preview">${getMedia(v.mediaId)?renderMedia(getMedia(v.mediaId)):icon('assets',25)}</div><span><strong>${esc(v.name)}</strong><small>${esc(getMedia(v.mediaId)?.name||'文件缺失')}</small></span>${a.currentVersionId===v.id?'<span class="status good">当前</span>':`<button class="text-button" data-action="use-asset-version" data-id="${esc(a.id)}" data-version="${esc(v.id)}">设为当前</button>`}</div>`).join('')||'<p class="hint">生成或导入参考图后，在这里切换版本。</p>'}</div>`}${uses.length?`<div class="asset-section-heading"><h3>本集场景使用</h3><span>${uses.length} 镜</span></div>${uses.map(x=>`<p class="asset-usage">${esc(x.shotTitle||x.shotId)}</p>`).join('')}`:''}${assetBindingSummary(p,a)}`;
}
function assetInspectorMoreMenu(p,a,member,tab){
 const importItem=tab==='image'?`<button data-action="asset-add-version" data-id="${esc(a.id)}">导入参考图</button>`:tab==='voice'?`<button data-action="${a.kind==='character'?'asset-audio':'asset-add-version'}" data-id="${esc(a.id)}">${getMedia(resolvedVoiceMedia(p,a))?.mime.startsWith('audio/')?'更换声音':'导入声音'}</button>`:'';
 const shotCount=selectedShotList().length,bindShots=a.kind==='voice'?'':`<button data-action="asset-use-shots" data-id="${esc(a.id)}">${shotCount?`给已勾选 ${shotCount} 镜绑定当前版本`:'给已勾选镜头绑定当前版本'}</button>`;
 return `<details class="asset-manage asset-detail-more" data-dismiss-menu><summary class="icon-button asset-detail-more-toggle" aria-label="更多操作" title="更多操作">${icon('more',15)}</summary><div>${importItem}${bindShots}${p.episodes.length>1||!member?`<button data-action="${member?'asset-exclude-episode':'asset-include-episode'}" data-id="${esc(a.id)}">${member?'移出本集':'用到本集'}</button>`:''}<button class="danger" data-action="recycle-asset" data-id="${esc(a.id)}">移入回收站</button></div></details>`;
}
function assetWorkspaceInspector(p,a,view){
 if(!a)return '';
 const eid=esc(a.id),member=episodeAssetIds(p).has(a.id),tabs=a.kind==='voice'?[['voice','声音'],['versions','使用与版本']]:[['image','造型与图片'],...(a.kind==='character'?[['voice','声音']]:[]),['versions','使用与版本']];
 const image=getMedia(a.mediaId)?.mime.startsWith('image/');
 return `<aside class="asset-inspector" aria-label="${esc(a.name)}的详情" data-asset-id="${eid}" data-view-key="asset-detail:${esc(p.id)}:${esc(p.activeEpisodeId)}:${eid}"><header class="asset-inspector-head"><button class="text-button asset-back" data-action="asset-workspace-close">返回角色和场景</button><div class="asset-inspector-meta"><span>${esc(a.kind==='voice'?'声音角色':a.kind==='character'?'出镜角色':kindLabel[a.kind]||a.kind)}</span>${['voice','character'].includes(a.kind)&&view.tab==='voice'?'<span class="asset-scope-tag">全篇共用</span>':p.episodes.length>1?`<span class="asset-scope-tag">${member?'本集':'全项目'}</span>`:''}<button class="icon-button" data-action="asset-workspace-close" aria-label="关闭详情">${icon('close',16)}</button></div><div class="asset-inspector-title-row"><h2 tabindex="-1" id="asset-inspector-title">${esc(a.name)}</h2><div class="asset-inspector-title-actions"><button class="icon-button" data-action="edit-asset" data-id="${eid}" aria-label="编辑资料" title="编辑资料">${icon('edit',15)}</button>${assetInspectorMoreMenu(p,a,member,view.tab)}</div></div>${a.description?`<details class="asset-inspector-description" data-view-key="asset-description:${eid}"><summary>简介</summary><p>${esc(a.description)}</p></details>`:''}</header><nav class="asset-inspector-tabs" aria-label="详情分类">${tabs.map(([id,label])=>`<button data-action="asset-workspace-tab" data-tab="${id}" aria-pressed="${view.tab===id}" class="${view.tab===id?'active':''}">${label}</button>`).join('')}</nav><div class="asset-inspector-content" data-view-scroll="asset-detail-${eid}-${view.tab}">
 ${a.kind!=='voice'?`<section ${view.tab==='image'?'':'hidden'}><div class="asset-visual-summary"><div class="asset-current-preview">${assetWorkspaceImage(p,a)}</div><div class="asset-current-look"><div class="asset-section-heading"><h3>${a.kind==='character'?'本集造型':'本集版本'}</h3><button class="text-button" data-action="asset-look-reuse" data-id="${eid}">复用已有</button></div><div class="asset-look-controls"><span>${esc(a.assetLookName||'共用参考')}</span><button class="button subtle small" data-action="asset-look-edit" data-id="${eid}">${a.kind==='character'?'本集换造型':'本集新版本'}</button></div></div></div>${assetWorkspacePrompt(p,a)}<details class="asset-base-details"><summary>基础资料与别名</summary><p>${esc([a.appearance,a.outfit,a.layout,a.scale].filter(Boolean).join('\n')||a.description||'尚未填写')}</p>${a.aliases?.length?`<div class="alias-tags">${a.aliases.map(n=>`<span>${esc(n)}</span>`).join('')}</div>`:''}</details></section>`:''}
 ${['character','voice'].includes(a.kind)?`<section ${view.tab==='voice'?'':'hidden'}>${assetVoiceMarkup(p,a)}</section>`:''}<section ${view.tab==='versions'?'':'hidden'}>${assetWorkspaceVersions(p,a)}</section></div><footer class="asset-inspector-footer">${view.tab==='image'?`<button class="button primary" data-action="asset-generate" data-id="${eid}">${image?'生成新版本':'生成参考图'}</button>`:view.tab==='voice'?`<button class="button primary" data-action="asset-voice-generate" data-id="${eid}">生成音色</button>`:p.episodes.length>1?`<span class="hint">${esc(p.episode)} · ${member?'已在本集':'未加入本集'}</span>`:''}</footer></aside>`;
}
function assetWorkspaceCard(p,a,view){
 const isVoice=a.kind==='voice',isRole=['character','voice'].includes(a.kind),m=getMedia(isVoice?resolvedVoiceMedia(p,a):assetPreviewVersion(p,a).mediaId),ready=isVoice?m?.mime.startsWith('audio/'):m?.mime.startsWith('image/');
 const roleLabel=isVoice?'声音角色':a.kind==='character'?'出镜角色':kindLabel[a.kind]||a.kind;
 const selectMode=view.selectionMode,checked=selectMode&&(view.checked||[]).includes(a.id);
 const referenceStatus=`<span class="asset-card-status">${isVoice?'':`<span class="${ready?'ready':''}">${ready?(m.id!==a.mediaId?'新生成预览':'参考已就绪'):(a.mediaId?'参考文件不可用':'待补图片')}</span>`}</span>`;
 return `<article class="asset-card" data-view-key="asset:${esc(p.id)}:${esc(a.id)}" data-selected="${!selectMode&&!view.closed&&view.id===a.id}" data-checked="${checked}"><button class="asset-select" data-action="asset-workspace-select" data-id="${esc(a.id)}" aria-label="${selectMode?(checked?'取消选择':'选择'):'查看'}${esc(a.name)}" ${selectMode?`aria-pressed="${checked}"`:''}><span class="asset-thumb ${isVoice?'voice-role':''}">${ready&&!isVoice?`<img src="${mediaURL(m.id)}?preview=asset" alt="${esc(a.name)}的参考图" loading="lazy" decoding="async">`:icon(isVoice?'audio':'assets',28)}${selectMode?`<span class="asset-select-mark" aria-hidden="true">${checked?icon('check',15):''}</span>`:''}${isVoice?'':!ready?`<span>${a.mediaId?'参考文件不可用':'暂无参考图'}</span>`:''}</span><span class="asset-card-copy"><span class="asset-card-title"><strong>${esc(a.name)}</strong><span>${esc(roleLabel)}</span></span><span class="asset-card-description" ${a.description?`title="${esc(a.description)}"`:''}>${esc(a.description||'尚未填写说明')}</span>${referenceStatus}</span></button></article>`;
}
function assetWorkspaceMoreMenu(p,view){
 const multi=p.episodes.length>1;
 return `<details class="asset-manage asset-workspace-more" data-dismiss-menu><summary class="button subtle small">更多 ${icon('more',12)}</summary><div><button data-action="new-asset">添加角色或场景</button>${p.script?'<button data-action="text-op" data-op="assets">从剧本重新提取</button>':''}<button data-action="asset-check-sources">补齐漏掉的场景</button><button data-action="merge-assets">合并重复的</button><button data-action="project-voice-settings">全篇声音设置</button><button data-action="asset-workspace-mode-toggle">${view.mode==='grid'?'列表视图':'网格视图'}</button>${multi&&!view.selectionMode?'<button data-action="asset-selection-start">批量调整本集</button>':''}<button data-action="asset-export-all">打包下载图片和声音</button><button data-action="recycle">回收站 ${p.recycleBin.length||''}</button></div></details>`;
}
// The page has one main action: fill what is missing, or move on to 分镜出片 once nothing is.
function assetMainAction(p){
 const t=typeof assetBatchTargets==='function'?assetBatchTargets(p,jobs.filter(assetUnknownRetry).map(j=>j.id)):[],images=t.filter(x=>x.kind==='image').length,voices=t.filter(x=>x.kind==='audio').length;
 const next=`<button class="button ${images||voices?'subtle':'primary'} small" data-action="nav" data-page="board">下一步：分镜出片 ${icon('arrow',14)}</button>`;
 return `${images||voices?`<button class="button primary small" data-action="asset-generate-all">${images&&voices?`生成 ${images} 张参考图和 ${voices} 个声音`:images?`生成 ${images} 张参考图`:`生成 ${voices} 个角色声音`}</button>`:''}${p.shots.length?next:'<button class="button subtle small" data-action="nav" data-page="script">去剧本拆成镜头</button>'}`;
}
function assetWorkspaceSelectionBar(list,view){
 const count=view.checked.length,all=list.length>0&&list.every(a=>view.checked.includes(a.id));
 return `<div class="asset-selection-bar" role="toolbar" aria-label="批量操作" aria-live="polite"><strong>已选 ${count} 项</strong><div class="asset-selection-actions"><button type="button" class="button subtle small" data-action="asset-selection-all">${all?'取消全选':'全选'}</button>${count?`<details class="asset-manage asset-batch-menu" data-dismiss-menu><summary class="button subtle small">批量操作 ${icon('more',12)}</summary><div><button data-action="asset-batch-episode" data-mode="include">加入本集</button><button data-action="asset-batch-episode" data-mode="exclude">移出本集</button></div></details>`:''}<button type="button" class="button subtle small" data-action="asset-selection-exit">完成</button></div></div>`;
}
function renderAssets(p){
 const list=assetWorkspaceList(p),view=assetWorkspaceView(p),a=assetWorkspaceSelection(p,list);
 const group=(items,title,cls)=>items.length?`<div class="asset-group-heading"><h2>${title}</h2><span>${items.length}</span></div><div class="${cls}">${items.map(x=>assetWorkspaceCard(p,x,view)).join('')}</div>`:'';
 const interaction=assetWorkspaceInteraction(view,a),panelOpen=interaction==='edit';
 return `<header class="asset-workspace-header"><h1>角色和场景</h1><div class="asset-workspace-actions">${assetWorkspaceMoreMenu(p,view)}${assetMainAction(p)}</div></header><div class="asset-workspace-scope ${p.episodes.length>1?'':'single-episode'}"><div class="episode-switch" ${p.episodes.length>1?'':'hidden'}><span>当前分集</span><select aria-label="切换分集" data-episode-select>${optionList(p.episodes,p.activeEpisodeId)}</select></div><div class="filters asset-scope-filters" ${p.episodes.length>1?'':'hidden'}>${[['episode','本集'],['project','全项目']].map(([id,label])=>`<button class="${assetLibraryScope===id?'active':''}" data-action="asset-library-scope" data-scope="${id}" aria-pressed="${assetLibraryScope===id}">${label}</button>`).join('')}</div></div><div id="asset-source-status" class="hint" role="status">${assetSourceSummary(p)}</div><div class="asset-workspace ${panelOpen?'has-detail':''} ${view.drawer&&panelOpen?'detail-open':''}" data-asset-workspace data-interaction="${interaction}"><section class="asset-browser" aria-label="角色和场景" data-view-scroll="asset-browser-${esc(p.id)}-${esc(p.activeEpisodeId)}"><div class="asset-browser-toolbar"><div class="filters asset-filters">${[['all','全部'],['character','角色'],['scene','场景'],['prop','道具']].map(([id,label])=>`<button class="${assetFilter===id?'active':''}" data-action="asset-filter" data-id="${id}" aria-pressed="${assetFilter===id}">${label}</button>`).join('')}</div><input class="search-input" data-asset-search aria-label="搜索名称或别名" placeholder="搜索名称或别名" value="${esc(assetSearch)}">${view.selectionMode?assetWorkspaceSelectionBar(list,view):''}</div><div class="asset-collection ${view.mode==='list'?'asset-list-mode':''}">${group(list,{all:'全部',character:'角色',scene:'场景',prop:'道具'}[assetFilter]||'全部','asset-grid')}${!list.length&&assetExtracting(p)&&!assetSearch?`<div class="empty large"><h3>正在从剧本提取</h3><p>角色、场景和道具找到后会自动出现在这里。</p></div>`:!list.length?`<div class="empty large"><h3>没有找到</h3><p>${assetFilter==='scene'&&!assetSearch&&assetLibraryScope==='episode'?'本集还没有关联的场景。可核对已有结果，或补充提取场景。':p.assets.length?'试试其他分类、关键词或全项目范围。':'添加角色、场景或道具；声音在角色详情里设置。'}</p><button class="button subtle" data-action="new-asset">添加角色或场景</button></div>`:''}</div></section>${panelOpen?assetWorkspaceInspector(p,a,view):''}</div>`;
};
// Opening an asset from anywhere shows it in the 角色和场景 detail panel; there is no separate detail dialog.
function openAssetDetail(a){
 const p=project();if(!a||!p)return;
 const view=assetWorkspaceView(p);view.tab=a.kind==='voice'?'voice':'image';view.id=a.id;view.closed=false;view.drawer=true;
 if(page!=='assets')navigate('assets');else render();
 assetWorkspaceFocus();
}
function assetWorkspaceFocus(){const heading=$('#asset-inspector-title');heading?.focus?.({preventScroll:true});}
function focusAssetAction(action,id){Array.from(document.querySelectorAll(`[data-action="${action}"]`)).find(el=>id===undefined||el.dataset.id===id)?.focus?.({preventScroll:true});}
const assetSourceCache=new Map(),assetSourceLoading=new Set();
let assetSourceReview=null;
// An extraction ending (even failed or cancelled, which leaves the workspace revision alone) re-checks the sources.
function assetSourceKey(p){return p.id+':'+p.activeEpisodeId+':'+revision+(assetExtracting(p)?':extracting':'');}
const assetAutoExtracted=new Set();
function assetExtracting(p){return jobs.some(j=>j.projectId===p.id&&j.episodeId===p.activeEpisodeId&&j.operation==='assets'&&!j.assetId&&jobRunningStatus(j.status));}
async function assetAutoExtract(p,r){
 const key=p.id+':'+p.activeEpisodeId;
 // A scene-only supplement still running waits; the next status check after it ends decides.
 if(r.wholeExtraction!==false||r.extractionState==='running'||assetExtracting(p)||!p.script?.trim()||assetAutoExtracted.has(key)||page!=='assets')return;
 // Same rule as the server: only a whole-episode extraction counts, not a scene-only supplement.
 if(jobs.some(j=>j.projectId===p.id&&j.episodeId===p.activeEpisodeId&&j.operation==='assets'&&!j.assetId&&!j.request?.parameters?.kind))return;
 const options=typeof workbenchGenerationDefaults==='function'?workbenchGenerationDefaults(p,{operation:'assets'}):{};if(!options.providerId)return;
 assetAutoExtracted.add(key);
 const data=new FormData();for(const [name,value] of Object.entries({kind:'text',operation:'assets',scope:'episode',providerId:options.providerId,workflowId:options.workflowId||''}))data.set(name,value);
 try{await submitGeneration(data,{p,targets:[],direct:true,quiet:true,defaultScope:'episode'},{...options,autoExtract:true});if(project()===p&&page==='assets')render();}
 catch(e){toast(e.message,true);}
 const box=$('#asset-source-status');if(box&&project()===p)box.textContent=assetSourceSummary(p);
}
function assetSourceSummary(p){
 if(assetExtracting(p))return '正在从剧本提取，找到后会自动显示…';
 const r=assetSourceCache.get(assetSourceKey(p));if(!r)return '';
 const units=r.sceneUsage||[],names=new Set(units.map(x=>x.name)),missing=new Set(units.filter(x=>x.status==='missing').map(x=>x.name));
 // Only what someone can act on; nothing to do means no line.
 return [missing.size?`本集还有 ${missing.size} 个场景没建`:'',r.readyCount?`可直接补上 ${r.readyCount} 项`:'',r.reviewCount?`${r.reviewCount} 项要你确认`:''].filter(Boolean).join(' · ');
}
async function loadAssetSourceStatus(){
 const p=project(),box=$('#asset-source-status');if(!p||!box)return;
 const key=assetSourceKey(p);if(assetSourceCache.has(key)||assetSourceLoading.has(key))return;
 assetSourceLoading.add(key);
 try{const r=await api('/api/assets/reconcile?projectId='+encodeURIComponent(p.id)+'&episodeId='+encodeURIComponent(p.activeEpisodeId));
  if(project()?.id===p.id&&assetSourceKey(project())===key){assetSourceCache.clear();assetSourceCache.set(key,r);const current=$('#asset-source-status');if(current)current.textContent=assetSourceSummary(p);assetAutoExtract(p,r);}
 }catch(e){if(project()?.id===p.id&&assetSourceKey(project())===key&&$('#asset-source-status'))$('#asset-source-status').textContent='场景核对暂不可用：'+e.message;}
 finally{assetSourceLoading.delete(key);}
}
actions['asset-check-sources']=async el=>{
 await saveNow();const p=state.projects.find(x=>x.id===el?.dataset?.projectId)||project(),eid=el?.dataset?.episodeId||p.activeEpisodeId;
 const r=await api('/api/assets/reconcile?projectId='+encodeURIComponent(p.id)+'&episodeId='+encodeURIComponent(eid));
 assetSourceReview={...r,projectId:p.id,episodeId:eid};
 const missing=[...new Set(r.sceneUsage.filter(x=>x.status==='missing').map(x=>x.name))],ambiguous=[...new Set(r.sceneUsage.filter(x=>x.status==='ambiguous').map(x=>x.name))];
 const rows=r.candidates.map((x,i)=>assetSourceCandidate(p,x,i)).join('');
 openDialog('补齐漏掉的场景',`<p>${r.extractionState==='notExtracted'?'本集尚未提取场景。':'检查已有提取结果及当前分镜。'}${missing.length?'当前缺少：'+missing.map(esc).join('、')+'。':''}${ambiguous.length?'存在同名地点：'+ambiguous.map(esc).join('、')+'。':''}</p>${rows||'<p class="hint">没有可从历史结果补齐的候选。</p>'}${eid===p.activeEpisodeId&&p.id===project().id?'<button type="button" class="button subtle small" data-action="asset-supplement-scenes">只补充提取场景</button>':''}`,r.readyCount?'补齐 '+r.readyCount+' 项':null,async()=>assetResolveDecisions(r.candidates.filter(x=>x.status==='ready').map(x=>({id:x.id,action:'recover'}))));
};
function assetSourceCandidate(p,x,i){
 const ready=x.status==='ready',formatIssue=Boolean(x.formatIssue);
 const correction=formatIssue?`<p class="hint">按确认的名称和类别建档，其他字段可在详情里补充；原始条目会保留。</p><label class="field"><span>类别</span><select data-source-kind="${i}"><option value="">选择类别</option>${['character','scene','prop','voice'].map(kind=>`<option value="${kind}" ${x.kind===kind?'selected':''}>${esc(kindLabel[kind])}</option>`).join('')}</select></label>`:'';
 const original=formatIssue?`<details><summary>查看原始条目</summary><pre class="prompt-text">${esc(JSON.stringify(x.raw,null,2))}</pre></details>`:'';
 return `<details class="asset-source-candidate" data-source-candidate="${i}" ${ready||formatIssue?'open':''}><summary><strong>${esc(x.name)}</strong><span class="status ${ready?'':'warn'}">${ready?'可直接补齐':'待核对'}</span></summary><p class="hint">${esc(x.reason||'已与保存时原文和当前内容核对。')}</p>${(x.candidate.evidence||[]).slice(0,1).map(e=>`<blockquote>${esc(e.quote)}</blockquote>`).join('')}${ready?`<button type="button" class="button subtle small" data-action="asset-resolve-source" data-index="${i}" data-choice="recover">补齐此项</button>`:`${correction}<label class="field"><span>名称</span><input data-source-name="${i}" value="${esc(x.candidate.name??x.name)}"></label><button type="button" class="button subtle small" data-action="asset-resolve-source" data-index="${i}" data-choice="create">${formatIssue?'按核对信息添加':'按此名称添加'}</button><label class="field"><span>${formatIssue?'已有的角色或场景':'已有'+esc(kindLabel[x.kind])}</span><select data-source-link="${i}"><option value="">选择角色或场景</option>${p.assets.filter(a=>formatIssue||a.kind===x.kind).map(a=>`<option value="${esc(a.id)}">${esc(a.name)}${formatIssue?' · '+esc(kindLabel[a.kind]):''}</option>`).join('')}</select></label><button type="button" class="button subtle small" data-action="asset-resolve-source" data-index="${i}" data-choice="link">关联已有</button>`}<button type="button" class="text-button" data-action="asset-resolve-source" data-index="${i}" data-choice="ignore">忽略</button>${original}</details>`;
}
async function assetResolveDecisions(decisions){
 const r=assetSourceReview;if(!r)return;await saveNow();const baseline=clone(state);let release;wbMutation=new Promise(resolve=>release=resolve);
 try{const result=await api('/api/assets/reconcile',jsonOptions({projectId:r.projectId,episodeId:r.episodeId,revision:r.revision,decisions}));
  const wr=await api('/api/state');revision=wr.revision;media=wr.media;acceptWorkbenchSave(baseline,wr.state);assetSourceCache.clear();$('#dialog').close();render();toast(`已补齐 ${result.createdIds.length+result.linkedIds.length} 项${result.ignoredIds.length?'，忽略 '+result.ignoredIds.length+' 项':''}`);
 }finally{wbMutation=null;release();}
}
actions['asset-resolve-source']=async el=>{
 if(el.disabled)return;const i=Number(el.dataset.index),row=assetSourceReview?.candidates[i];if(!row)return;el.disabled=true;
 try{await assetResolveDecisions([{id:row.id,action:el.dataset.choice,kind:$(`[data-source-kind="${i}"]`)?.value,name:$(`[data-source-name="${i}"]`)?.value,assetId:$(`[data-source-link="${i}"]`)?.value}]);}
 catch(e){toast(e.message,true);}finally{el.disabled=false;}
};
actions['asset-supplement-scenes']=()=>{const missing=[...new Set((assetSourceReview?.sceneUsage||[]).filter(x=>x.status==='missing').map(x=>x.name))];$('#dialog').close();return openGeneration({operation:'assets',assetKind:'scene',instruction:missing.length?'只补充这些缺少的场景：'+missing.join('、')+'。复用已有场景身份，不重复提取人物、道具或声音。':'只补充本集缺少的场景；复用已有场景身份。'});};
function bindImportedStandaloneVoice(p,a,mediaId){
 a.versions=Array.isArray(a.versions)?a.versions:[];
 let version=a.versions.find(v=>v.mediaId===mediaId);
 if(!version){version={id:uid(),name:'导入声音',mediaId,createdAt:now()};a.versions.push(version);}
 a.mediaId=mediaId;a.currentVersionId=version.id;
}
Object.assign(actions,{
 'asset-voice-card-import':el=>{
  const p=project(),a=p.assets.find(a=>a.id===el.dataset.id);if(!a||!['character','voice'].includes(a.kind))return;
  const projectId=p.id,assetId=a.id;
  pickFile('audio/*',async file=>{
   const m=await upload(file);if(!m?.mime?.startsWith('audio/'))throw Error('请选择音频文件。');
   const live=state.projects.find(x=>x.id===projectId),asset=live?.assets.find(x=>x.id===assetId);
   if(!live||!asset)throw Error('角色已移除，声音未保存。');
   if(asset.kind==='character')setCharacterVoice(live,asset,m.id);else bindImportedStandaloneVoice(live,asset,m.id);
   changed();await saveNow();render();toast(asset.kind==='voice'?'声音角色已绑定。':'角色声音已绑定。');
  });
 },
 'asset-workspace-select':el=>{
  const p=project(),view=assetWorkspaceView(p),a=assetWorkspaceList(p).find(a=>a.id===el.dataset.id);if(!a)return;
  if(view.selectionMode){const checked=new Set(view.checked||[]);checked.has(a.id)?checked.delete(a.id):checked.add(a.id);view.checked=[...checked];render();focusAssetAction('asset-workspace-select',a.id);return;}
  if(view.id!==a.id)view.tab=a.kind==='voice'?'voice':'image';view.id=a.id;view.closed=false;view.drawer=true;render();assetWorkspaceFocus();
 },
 'asset-workspace-tab':el=>{const view=assetWorkspaceView(project());view.tab=el.dataset.tab;render();Array.from(document.querySelectorAll('[data-action="asset-workspace-tab"]')).find(x=>x.dataset.tab===view.tab)?.focus?.({preventScroll:true});},
 'asset-workspace-close':()=>{const view=assetWorkspaceView(project());view.closed=true;view.drawer=false;render();Array.from(document.querySelectorAll('[data-action="asset-workspace-select"]')).find(x=>x.dataset.id===view.id)?.focus?.({preventScroll:true});},
 'asset-workspace-toggle':()=>{const view=assetWorkspaceView(project()),small=typeof matchMedia==='function'&&matchMedia('(max-width:1000px)').matches;if(view.closed||small&&!view.drawer){view.closed=false;view.drawer=true;render();assetWorkspaceFocus();}else actions['asset-workspace-close']();},
 'asset-workspace-mode':el=>{assetWorkspaceView(project()).mode=el.dataset.mode;render();focusAssetAction('asset-workspace-mode-toggle');},
 'asset-workspace-mode-toggle':()=>{const view=assetWorkspaceView(project());view.mode=view.mode==='grid'?'list':'grid';render();focusAssetAction('asset-workspace-mode-toggle');},
 'asset-selection-start':()=>{const view=assetWorkspaceView(project());view.selectionMode=true;view.checked=[];view.closed=true;view.drawer=false;render();focusAssetAction('asset-selection-all');},
 'asset-selection-exit':()=>{const view=assetWorkspaceView(project());view.selectionMode=false;view.checked=[];render();focusAssetAction('asset-selection-start');},
 'asset-selection-all':()=>{
  const p=project(),list=assetWorkspaceList(p),view=assetWorkspaceView(p),checked=new Set(view.checked||[]),allVisible=list.length>0&&list.every(a=>checked.has(a.id));
  if(allVisible)list.forEach(a=>checked.delete(a.id));else list.forEach(a=>checked.add(a.id));
  view.checked=[...checked];render();focusAssetAction('asset-selection-all');
 },
 'asset-batch-episode':async el=>{
  const p=project(),view=assetWorkspaceView(p),e=episodeAssetOwner(p),ids=[...view.checked];
  if(!e||!ids.length)return;
  if(el.dataset.mode==='include')ids.forEach(id=>includeEpisodeAsset(p,id));
  else for(const id of ids){e.assetIds=(e.assetIds||[]).filter(x=>x!==id);e.excludedAssetIds=[...new Set([...(e.excludedAssetIds||[]),id])];}
  view.checked=[];changed();await saveNow();render();focusAssetAction('asset-selection-all');toast(el.dataset.mode==='include'?`已将 ${ids.length} 项加入本集。`:`已从本集移出 ${ids.length} 项，原来的仍保留。`);
 },
 'asset-binding-open':el=>{
  const p=project(),eid=el.dataset.episode,sid=el.dataset.shot;if(!p.episodes.some(e=>e.id===eid))return;
  if(p.activeEpisodeId!==eid)switchEpisode(eid);shotId=sid;candidateId=undefined;navigate('board');
 },
});
function clearAssetWorkspaceLayout(){
 document.querySelectorAll('.asset-library-page').forEach(el=>el.classList.remove('asset-library-page'));
 document.querySelectorAll('.asset-library-main').forEach(el=>el.classList.remove('asset-library-main'));
}
function layoutAssetWorkspace(){
 if(page!=='assets'){clearAssetWorkspaceLayout();return;}
 loadAssetSourceStatus();
 const workspace=$('[data-asset-workspace]');if(!workspace?.hasAttribute?.('data-asset-workspace'))return;
 const content=workspace.closest('.content');content.classList.add('asset-library-page');content.closest('main').classList.add('asset-library-main');
 $(':scope > .page-heading',content)?.remove();
 const activity=$('#production-workspace',content),scope=$('.asset-workspace-scope',content);if(activity&&scope)scope.append(activity);
}
document.addEventListener('keydown',event=>{
 if(event.key!=='Escape'||event.isComposing||event.keyCode===229||pageComposing?.isConnected||page!=='assets'||event.defaultPrevented||document.querySelector('dialog[open],.select-menu,details[data-dismiss-menu][open]'))return;
 const view=assetWorkspaceView(project());if(view.selectionMode){event.preventDefault();actions['asset-selection-exit']();}else if(!view.closed&&view.drawer){event.preventDefault();actions['asset-workspace-close']();}
});
