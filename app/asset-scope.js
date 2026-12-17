'use strict';
let assetLibraryScope='episode';
const assetVisualFields=['description','appearance','outfit','layout','scale','imagePrompt','imagePromptOrigin','imagePromptJobId','imagePromptStale','imagePromptVersions','mediaId','currentVersionId','versions'];
function episodeAssetOwner(p,eid=p.activeEpisodeId){return p.episodes?.find(e=>e.id===eid);}
function assetIdentityMedia(a){return a.identityMediaId||a.mediaId||(a.kind==='character'?[...(a.lookHistory||[]),...Object.values(a.episodeLooks||{})].find(v=>v.mediaId)?.mediaId:null);}
function assetView(p,a,eid=p.activeEpisodeId){
 if(!a)return a;const look=a.episodeLooks?.[eid],identity=assetIdentityMedia(a);if(!look)return identity&&!a.mediaId&&!a.identityMediaId?{...a,identityMediaId:identity}:a;
 return {...a,...Object.fromEntries(assetVisualFields.filter(k=>k in look).map(k=>[k,look[k]])),assetLookId:look.id,assetLookName:look.name||'本集版本',identityMediaId:identity};
}
function assetVisualRecord(p,a,eid=p.activeEpisodeId){return a.episodeLooks?.[eid]||a;}
function ensureAssetVisualRecord(p,a,eid=p.activeEpisodeId){
 if(a.kind==='voice'||!episodeAssetOwner(p,eid))return a;if(a.episodeLooks?.[eid])return a.episodeLooks[eid];
 const v=assetView(p,a,eid),look={...Object.fromEntries(assetVisualFields.filter(k=>k in v).map(k=>[k,clone(v[k])])),id:uid(),name:'本集版本'};
 (a.episodeLooks||={})[eid]=look;includeEpisodeAsset(p,a.id,eid);return look;
}
function episodeAssetIds(p,eid=p.activeEpisodeId){
 const e=episodeAssetOwner(p,eid);if(!e)return new Set();const ep=eid===p.activeEpisodeId?p:e;
 if(p.episodes.length===1&&!ep.script&&!ep.shots?.length&&!('assetIds' in e))return new Set(p.assets.map(a=>a.id));
 const ids=new Set(e.assetIds||[]),parts=[ep.script||''];
 for(const s of ep.shots||[]){
  for(const key of ['title','source','action','dialogue','opening','ending','framing','scene','characters','props','keyActions']){const v=s[key];if(typeof v==='string')parts.push(v);else if(Array.isArray(v))parts.push(v.filter(x=>typeof x==='string').join(' '));}
  for(const id of s.referenceIds||[])ids.add(id);for(const b of s.referenceBindings||[])ids.add(b.assetId);
 }
 const owners=new Map();for(const a of p.assets)for(const n of [a.name,...a.aliases||[]])if(n){const k=n.toLocaleLowerCase();if(!owners.has(k))owners.set(k,new Set());owners.get(k).add(a.id);}
 const text=parts.join('\n').toLocaleLowerCase();
 for(const a of p.assets){
  if(a.episodeLooks?.[eid])ids.add(a.id);
  if([a.name,...a.aliases||[]].some(n=>{if(!n||owners.get(n.toLocaleLowerCase()).size!==1)return false;const lower=n.toLocaleLowerCase();if(!/^[\x00-\x7F]*$/.test(n))return text.includes(lower);const escaped=lower.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');return new RegExp('(^|[^\\w])'+escaped+'($|[^\\w])').test(text);}))ids.add(a.id);
 }
 for(const a of p.assets)if(ids.has(a.id))ids.add(voiceOwner(p,a).id);
 for(const s of ep.shots||[])for(const turn of dialogueParts(s.dialogue||'')){
  const label=voiceLabel(turn.who),speaker=label.mode==='narration'?p.assets.find(a=>a.id===p.narratorVoiceId):p.assets.find(a=>a.kind==='character'&&a.name===label.name)||p.assets.find(a=>a.kind==='voice'&&voiceLabel(a.name).name===label.name);
  if(speaker)ids.add(voiceOwner(p,speaker).id);
 }
 for(const id of e.excludedAssetIds||[])ids.delete(id);return ids;
}
function episodeAssets(p,eid=p.activeEpisodeId){const ids=episodeAssetIds(p,eid);return p.assets.filter(a=>ids.has(a.id)).map(a=>assetView(p,a,eid));}
function includeEpisodeAsset(p,id,eid=p.activeEpisodeId){const e=episodeAssetOwner(p,eid);if(!e)return;e.assetIds=[...new Set([...(e.assetIds||[]),id])];e.excludedAssetIds=(e.excludedAssetIds||[]).filter(x=>x!==id);}
function assetLookPrompt(p,a){
 const fields=[['风格',p.style],['画幅',p.ratio],['名称',a.name],['外貌',a.appearance],['本集造型',a.outfit],['布局',a.layout],['尺寸与状态',a.scale],['说明',a.description]];
 return fields.filter(([,v])=>v).map(([k,v])=>k+'：'+v).join('\n')+'\n'+(a.kind==='character'?'保持参考人物的面部身份与体型，服装按本集造型。制作同一人物的正面、侧面、背面三视图设定板。':a.kind==='scene'?'保持场景空间结构，按本集状态制作无人场景参考图。':'按本集状态制作单独物件参考图。');
}
function makeEpisodeLook(p,a,values,eid=p.activeEpisodeId){
 const current=assetView(p,a,eid),old=a.episodeLooks?.[eid];
 if(old)(a.lookHistory||=[]).push({episodeId:eid,...clone(old)});
 const look={...Object.fromEntries(['description','appearance','outfit','layout','scale'].map(k=>[k,current[k]||''])),...values,id:uid(),mediaId:null,currentVersionId:null,versions:[],imagePromptOrigin:'basic',imagePromptStale:false};
 look.imagePrompt=values.imagePrompt||assetLookPrompt(p,{...a,...look,name:a.name});(a.episodeLooks||={})[eid]=look;includeEpisodeAsset(p,a.id,eid);return look;
}
function episodeBinding(p,r,eid=p.activeEpisodeId){
 if(['reference_audio','reference_video','first_frame','last_frame'].includes(r.role)||['audio','video'].includes(r.type))return r;
 const a=p.assets.find(a=>a.id===r.assetId),v=assetView(p,a,eid);if(!v?.assetLookId||r.versionPinned||r.mediaId&&['audioId','voiceMediaId','audioMediaId'].some(k=>a[k]===r.mediaId))return r;
 return {...r,mediaId:v.mediaId,versionId:v.currentVersionId,assetLookId:v.assetLookId,description:v.description||''};
}
function episodeShotView(p,s,eid=p.activeEpisodeId){
 const v=clone(s);v.referenceBindings=(v.referenceBindings||[]).map(r=>episodeBinding(p,r,eid));
 function walk(n){if(!n||typeof n!=='object')return;if(n.assetId)Object.assign(n,episodeBinding(p,n,eid));for(const value of Object.values(n))walk(value);}
 walk(v.promptDoc);return v;
}
function assetBinding(asset){
  const view=assetView(project(),asset);
  const version=view.versions.find(item=>item.id===view.currentVersionId);
  return {assetId:view.id,versionId:view.currentVersionId,name:view.name,
    description:[view.description,version?.description].filter(Boolean).join('；'),mediaId:view.mediaId,
    ...(view.assetLookId?{assetLookId:view.assetLookId}:{})};
}
actions['asset-library-scope']=el=>{assetLibraryScope=el.dataset.scope;render();};
actions['asset-include-episode']=async el=>{includeEpisodeAsset(project(),el.dataset.id);changed();await saveNow();render();toast('已加入本集，沿用已有资料与参考图。');};
actions['asset-exclude-episode']=async el=>{const p=project(),e=episodeAssetOwner(p);if(!e)return;e.assetIds=(e.assetIds||[]).filter(id=>id!==el.dataset.id);e.excludedAssetIds=[...new Set([...(e.excludedAssetIds||[]),el.dataset.id])];changed();await saveNow();render();toast('已移出本集，可从全项目资产重新加入；已绑定镜头保留。');};
actions['asset-look-edit']=el=>{
 const p=project(),eid=p.activeEpisodeId,a=p.assets.find(a=>a.id===el.dataset.id);if(!a||a.kind==='voice')return;
 const v=assetView(p,a,eid),field=a.kind==='character'?'outfit':a.kind==='scene'?'layout':'scale',label=a.kind==='character'?'本集服装与配饰':a.kind==='scene'?'本集场景布局、时间与天气':'本集道具外观与状态';
 openDialog(a.name+' · 本集'+(a.kind==='character'?'造型':'版本'),`<p class="hint">用于「${esc(episodeAssetOwner(p,eid)?.name||p.episode)}」。共用身份和声音，其他集的图片保留。本集后续生成使用新版本，已有成片保留。</p>${input('版本名称','name',v.assetLookName||'本集'+(a.kind==='character'?'造型':'版本'))}<label class="field"><span>${label}</span><textarea name="detail" rows="4" required>${esc(v[field]||'')}</textarea></label><p class="hint">保存后可生成或导入这一版参考图。人物新造型会沿用原人物图作为身份参考。</p>`,'保存本集版本',async d=>{
  const live=state.projects.find(x=>x.id===p.id),asset=live?.assets.find(x=>x.id===a.id);if(!asset||!episodeAssetOwner(live,eid))throw Error('原资产或分集已移除。');
  const detail=String(d.get('detail')||'').trim();if(!detail)throw Error('请填写本集造型或状态。');
  makeEpisodeLook(live,asset,{name:String(d.get('name')||'本集版本').trim(),[field]:detail},eid);changed();await saveNow();render();toast('本集版本已保存，可以生成或导入参考图。');
 });
};
function visualVersion(record){
 return Object.fromEntries(assetVisualFields.filter(key=>record[key]!==undefined).map(key=>[key,record[key]]));
}
function reusableLooks(project,asset,destination){
 const choices=[{id:'shared',name:'共用版本',record:asset,shared:true}];
 const add=(id,episodeId,record,history)=>{
  const episode=episodeAssetOwner(project,episodeId);
  const name=(episode?.name||'历史分集')+' · '+(record.name||'本集版本')+(history?'（历史）':'');
  choices.push({id,episodeId,name,record});
 };
 for(const [episodeId,look] of Object.entries(asset.episodeLooks||{})){
  if(episodeId!==destination&&episodeAssetOwner(project,episodeId))add('episode:'+episodeId,episodeId,look,false);
 }
 (asset.lookHistory||[]).forEach((look,i)=>add('history:'+i,look.episodeId,look,true));
 return choices;
}
actions['asset-look-reuse']=el=>{
 const p=project(),pid=p.id,eid=p.activeEpisodeId,id=el.dataset.id,asset=p.assets.find(a=>a.id===id);
 if(!asset)return;
 // Polling can change existing objects in place, including a look that has since moved into history.
 const choices=reusableLooks(p,asset,eid).map(({record,...choice})=>({
  ...choice,lookId:record.id,versionName:record.name,visual:clone(visualVersion({...asset,...record}))
 }));
 const attempts=new Map();
 openDialog(asset.name+' · 复用已有版本',`<p class="hint">将选中版本用于本集，其他集保持原样。</p><label class="field"><span>已有版本</span><select name="source">${optionList(choices,'shared')}</select></label>`,'用于本集',async data=>{
  const source=choices.find(choice=>choice.id===data.get('source'));
  if(!source)throw Error('请选择已有版本。');
  // The same choice keeps its ID if a previous response never reached this dialog.
  if(!attempts.has(source.id))attempts.set(source.id,uid());
  const identifier=attempts.get(source.id);
  await saveNow();
  const result=await api('/api/assets/reuse-look',jsonOptions({projectId:pid,episodeId:eid,assetId:id,id:identifier,
   source:{kind:source.shared?'shared':source.id.startsWith('episode:')?'episode':'history',episodeId:source.episodeId,
     lookId:source.lookId,versionName:source.versionName,visual:source.visual}}));
  if(result.id!==identifier||result.projectId!==pid||result.episodeId!==eid||result.assetId!==id||!Number.isInteger(result.revision))
   throw Error('未收到原分集的版本回执，窗口已保留。');
  const refreshed=await refreshScopedWrite(result.revision);
  render();toast(refreshed?'本集已复用选中版本。':'本集已复用选中版本，列表将在刷新后显示。');
 },{readOnlyWhileSaving:true});
};
// Import and selection write only the current episode's look when one exists.
actions['asset-add-version']=el=>{
 const p=project(),eid=p.activeEpisodeId,a=p.assets.find(a=>a.id===el.dataset.id);
 if(!a||!episodeAssetOwner(p,eid))return;
 const look=a.kind==='voice'?null:a.episodeLooks?.[eid],record=look||a;
 const target={kind:'assetVersion',projectId:p.id,episodeId:eid,assetId:a.id,assetKind:a.kind,lookId:look?.id||null,
  selectedId:record.currentVersionId||null,selectedMediaId:record.mediaId||null,legacyLook:look&&!look.id?clone(look):null};
 $('#dialog').close();
 openDialog('导入参考版本',input('版本名称','name','版本 '+((record.versions||[]).length+1))+optionalInput('版本说明','description'),'选择参考文件',data=>{
  const request={...target,name:data.get('name'),description:data.get('description')||''};
  pickFile(a.kind==='voice'?'audio/*':'image/*',file=>importScopedMedia(file,request,(result,refreshed)=>{
   render();toast((result.selected?'参考版本已保存。':'已添加参考版本，保留了其他窗口的新选用。')+(refreshed?'':'列表将在刷新后显示。'));
  }));
 });
};
actions['use-asset-version']=async el=>{
 const p=project(),a=p.assets.find(a=>a.id===el.dataset.id),record=ensureAssetVisualRecord(p,a),v=(record.versions||[]).find(v=>v.id===el.dataset.version);if(!v)return;
 record.currentVersionId=v.id;record.mediaId=v.mediaId;changed();await saveNow();$('#dialog').close();render();if(!document.querySelector('.asset-inspector'))openAssetDetail(a);
};
