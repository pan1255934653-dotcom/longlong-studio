'use strict';
// Keep only validators, never a second mutable copy of the workspace or jobs.
const resourcePollTags=new Map();
let resourcePollSession=0;
const polledResources=new Set(['/api/state','/api/jobs','/api/home']);
function resetResourcePollSession(){
  resourcePollTags.clear();
  resourcePollSession++;
}

// The session cookie is shared by tabs; an open editor belongs to the account that loaded it.
function workspaceFetch(path,options={}){
  const owner=typeof session!=='undefined'&&session.authRequired&&session.user?.id;
  if(owner&&!['/api/auth/setup','/api/auth/login','/api/auth/session'].includes(path)){
    options={...options,headers:{'X-Longlong-User':owner,...options.headers}};
  }
  return fetch(path,options);
}
const startupReads=new Set(['/api/auth/session','/api/home','/api/state','/api/catalog','/api/templates','/api/jobs']);
async function requestWorkspaceJson(path, options, requestSession) {
  const retryRead=(options.method||'GET').toUpperCase()==='GET'&&startupReads.has(path);
  let r,data;
  for(let attempt=0;;attempt++){
    r=null;
    try{
      r=await workspaceFetch(path,options);
      data=await r.json();
      break;
    }catch(error){
      if(error.name==='AbortError')throw error;
      if(r&&!r.ok){data={};break;}
      const sameSession=requestSession===resourcePollSession;
      if(attempt===0&&retryRead&&sameSession&&!options.signal?.aborted&&
         globalThis.navigator?.onLine!==false&&error.name==='TypeError')continue;
      if(r)throw new Error('工作台没有返回有效回执。请检查网络或远程登录状态，再重试。');
      throw new Error('连接服务失败，请检查网络和服务是否运行后重试。');
    }
  }
  if(!r.ok){
    const err=new Error(data?.error||(r.status===401?'登录已失效，请重新登录。':'请求未完成'));
    err.status=r.status;err.data=data;
    const authRequest=String(path).startsWith('/api/auth/');
    const currentRequest=requestSession===resourcePollSession;
    if(r.status===401&&currentRequest&&(!authRequest||data?.code==='account_changed')&&typeof onUnauthorized==='function')onUnauthorized(err);
    throw err;
  }
  if(r.headers?.get&&polledResources.has(path)&&!options.method){
    Object.defineProperties(data,{pollTag:{value:r.headers.get('ETag')},pollSession:{value:requestSession}});
  }
  rememberWorkspaceResponse(data);return data;
}

// Full network snapshots may share long values. Expand before exposing jobs or accepting a validator.
function readJobHistory(payload){
 if(!Array.isArray(payload?.jobs))throw Error('任务列表未完整载入。');
 if(!Object.hasOwn(payload,'jobStrings'))return payload;
 const strings=payload.jobStrings;
 if(!Array.isArray(strings)||strings.some(s=>typeof s!=='string'))throw Error('任务列表的共享文字格式不正确。');
 function expand(value){
  if(typeof value==='string'&&value.startsWith('\0')){
   if(value[1]==='\0')return value.slice(1);
   const ref=value.slice(1),index=Number(ref);
   if(!Number.isSafeInteger(index)||index<0||index>=strings.length||String(index)!==ref)throw Error('任务列表的文字引用无效。');
   return strings[index];
  }
  if(value&&typeof value==='object')for(const key of Object.keys(value))value[key]=expand(value[key]);
  return value;
 }
 expand(payload.jobs);
 delete payload.jobStrings;
 return payload;
}
// On low-power hosts, sharing strings saves bandwidth but costs CPU on a cold snapshot.
// Use transfers this page already made. Cache hits and 304s don't measure the link.
function jobHistoryFormat(){
 const perf=globalThis.performance,origin=window.location?.origin;
 if(!perf?.getEntriesByType||!origin)return 'gzip-v1';
 let observed=false;
 const since=perf.now()-60000;
 for(const entry of perf.getEntriesByType('resource')){
  const {encodedBodySize:bytes,transferSize,responseStart,responseEnd}=entry;
  const ms=responseEnd-responseStart;
  if(![bytes,transferSize,responseStart,responseEnd].every(Number.isFinite)||
     responseStart<=0||responseEnd<since||ms<=0||typeof entry.name!=='string'||!entry.name.startsWith(origin+'/')||
     entry.workerStart||entry.responseStatus===304||entry.deliveryType==='cache'||bytes<128*1024||transferSize<bytes)continue;
  observed=true;
  if(bytes*8/ms>=160000)return 'gzip-v1'; // 160 Mbit/s
 }
 return observed?'strings-v1':'gzip-v1';
}
const uploadPartBytes=16*1024*1024;
async function uploadParts(path,options,requestSession){
 const id=uid().replaceAll('-','');
 const target=path.replace(/^([^?]+)/,'$1/chunks');
 const file=options.body;
 for(let offset=0;offset<file.size;offset+=uploadPartBytes){
  if(requestSession!==resourcePollSession)throw new Error('登录已变化，请重新选择文件。');
  const end=Math.min(offset+uploadPartBytes,file.size);
  const headers={...options.headers,'X-Upload-Id':id,'X-Upload-Offset':String(offset),'X-Upload-Length':String(file.size)};
  const result=await requestWorkspaceJson(target,{...options,headers,body:file.slice(offset,end,file.type)},requestSession);
  if(end===file.size)return result;
  if(result.received!==end)throw new Error('文件上传未完成，请重新选择文件。');
 }
}

async function api(path,options={}){
 const history=path==='/api/jobs'&&(!options.method||options.method==='GET');
 if(path==='/api/jobs'||path==='/api/projects/delete'||/^\/api\/jobs\/[^/]+\/action$/.test(path)){
  const headers={...options.headers,'X-Longlong-Job-Media':'metadata-v1'};
  if(history)headers['X-Longlong-Job-History']=jobHistoryFormat();
  options={...options,headers};
 }
 const changes=options.onlyChanges&&polledResources.has(path);
 if(String(path).startsWith('/api/auth/')&&options.method&&options.method!=='GET'){resetResourcePollSession();}
 const sessionAtStart=resourcePollSession;
 if(!changes){
  try{
   if(options.method==='POST'&&/^\/api\/(media(\/attach)?|restore)(\?|$)/.test(path)&&
      options.body instanceof Blob&&options.body.size>uploadPartBytes){
    return await uploadParts(path,options,sessionAtStart);
   }
   const result=await requestWorkspaceJson(path,options,sessionAtStart);
   return history?readJobHistory(result):result;
  }
  catch(error){
   if(error.status===401&&sessionAtStart===resourcePollSession){resetResourcePollSession();}
   throw error;
  }
 }
 const headers={...options.headers};
 if(resourcePollTags.has(path))headers['If-None-Match']=resourcePollTags.get(path);
 if(path==='/api/jobs')headers['X-Longlong-Job-Delta']='1';
 const response=await workspaceFetch(path,{headers});
 if(sessionAtStart!==resourcePollSession)return null;
 if(response.status===304)return null;
 const value=await response.json().catch(()=>({}));
 if(sessionAtStart!==resourcePollSession)return null;
 if(!response.ok){const error=new Error(value.error||(response.status===401?'登录已失效，请重新登录。':'请求未完成'));error.status=response.status;error.data=value;if(response.status===401){resetResourcePollSession();if(typeof onUnauthorized==='function')onUnauthorized(error);}throw error;}
 if(history)readJobHistory(value);
 // The caller acknowledges only after accepting the response; a concurrent
 // save or project deletion must not consume a revision it discarded.
 Object.defineProperties(value,{pollTag:{value:response.headers.get('ETag')},pollSession:{value:sessionAtStart}});
 rememberWorkspaceResponse(value);
 return value;
}
