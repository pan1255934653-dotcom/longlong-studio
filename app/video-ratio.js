'use strict';

const videoRatioPreferences=new Map();

function generationRatioValue(value){
 const ascii=String(value||'').replace(/\p{Decimal_Number}/gu,digit=>{
  if(digit>='0'&&digit<='9')return digit;
  // Unicode decimal digits come in consecutive sets of ten.
  const point=digit.codePointAt(0);let first=point;
  while(/\p{Decimal_Number}/u.test(String.fromCodePoint(first-1)))first--;
  return String((point-first)%10);
 });
 const parts=ascii.trim().match(/^(\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)$/);
 if(!parts||!parts.slice(1).every(v=>Number(v)>0&&Number(v)<=10000))throw new Error('请填写有效画幅，例如 9:16 或 16:9。');
 return parts[1]+':'+parts[2];
}

function videoRatioPreference(p){
 const owner=session.user?.id||null,key='longlong.video-ratio.'+JSON.stringify([owner,p.id]);
 if(!videoRatioPreferences.has(key)){
  videoRatioPreferences.set(key,{key,owner,pending:null});
 }
 const pref=videoRatioPreferences.get(key);
 if(!owner){
  try{
   const stored=localStorage.getItem(key);
   if(stored!==pref.lastStored){
    pref.value=stored?generationRatioValue(stored):null;
    pref.lastStored=stored;
   }
  }catch{} // Keep the in-memory preference when browser storage is unavailable.
 }
 return pref;
}

function defaultVideoRatio(p){
 try{return generationRatioValue(p.ratio);}catch{return '16:9';}
}

function localVideoRatio(p,pref,ratio){
 const value=ratio??pref.value??defaultVideoRatio(p);
 if(ratio!==undefined||!pref.value){
  try{localStorage.setItem(pref.key,value);pref.lastStored=value;}catch{}
 }
 return applyVideoRatioPreference(pref,value);
}

function applyVideoRatioPreference(pref,value){
 const changed=pref.value!==value||pref.loadFailed;
 pref.value=value;pref.loadFailed=false;
 if(changed&&typeof wbRefreshNextSettings==='function')wbRefreshNextSettings();
 return value;
}

function resolveVideoRatio(p,ratio,{readOnly=false}={}){
 const pref=videoRatioPreference(p);
 if(!pref.owner)return Promise.resolve(readOnly?pref.value:localVideoRatio(p,pref,ratio));
 if(ratio===undefined&&pref.pending&&(readOnly||!pref.pendingReadOnly))return pref.pending;
 const send=async()=>{
  // Materialize a new project or an edited project default before its first read.
  if(!readOnly&&!pref.value&&ratio===undefined&&(dirty||saving||typeof implicitProjectId!=='undefined'&&implicitProjectId===p.id)){
   const base=workspaceSaveBases.get(revision)?.projects.find(project=>project.id===p.id);
   if(!base||base.ratio!==p.ratio)await saveNow();
  }
  if(session.user?.id!==pref.owner)throw new Error('登录账号已切换，请重新打开生成参数。');
  const body={projectId:p.id,ratio};
  if(readOnly)body.readOnly=true;
  const result=await api('/api/projects/video-ratio',{...jsonOptions(body),keepalive:true});
  return applyVideoRatioPreference(pref,readOnly&&result.ratio===null?null:generationRatioValue(result.ratio));
 };
 // Preserve the order of rapid edits even if an earlier save failed.
 const pending=pref.pending?pref.pending.then(send,send):send();
 pref.pending=pending;pref.pendingReadOnly=readOnly;
 const clear=()=>{if(pref.pending===pending)pref.pending=null;};
 pending.then(clear,clear);
 return pending;
}
