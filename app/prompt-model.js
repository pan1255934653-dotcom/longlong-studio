/* Versioned prompt documents. Pure functions shared by the UI and its tests. */
(function(root){
'use strict';
const copy=x=>JSON.parse(JSON.stringify(x));
// Unicode CASE_FOLD exceptions to simple lowercase, generated with Python Unicode 16.0.0.
const caseFold={"µ":"μ","ß":"ss","ŉ":"ʼn","ſ":"s","ǰ":"ǰ","ͅ":"ι","ΐ":"ΐ","ΰ":"ΰ","ς":"σ","ϐ":"β","ϑ":"θ","ϕ":"φ","ϖ":"π","ϰ":"κ","ϱ":"ρ","ϵ":"ε","և":"եւ","Ꭰ":"Ꭰ","Ꭱ":"Ꭱ","Ꭲ":"Ꭲ","Ꭳ":"Ꭳ","Ꭴ":"Ꭴ","Ꭵ":"Ꭵ","Ꭶ":"Ꭶ","Ꭷ":"Ꭷ","Ꭸ":"Ꭸ","Ꭹ":"Ꭹ","Ꭺ":"Ꭺ","Ꭻ":"Ꭻ","Ꭼ":"Ꭼ","Ꭽ":"Ꭽ","Ꭾ":"Ꭾ","Ꭿ":"Ꭿ","Ꮀ":"Ꮀ","Ꮁ":"Ꮁ","Ꮂ":"Ꮂ","Ꮃ":"Ꮃ","Ꮄ":"Ꮄ","Ꮅ":"Ꮅ","Ꮆ":"Ꮆ","Ꮇ":"Ꮇ","Ꮈ":"Ꮈ","Ꮉ":"Ꮉ","Ꮊ":"Ꮊ","Ꮋ":"Ꮋ","Ꮌ":"Ꮌ","Ꮍ":"Ꮍ","Ꮎ":"Ꮎ","Ꮏ":"Ꮏ","Ꮐ":"Ꮐ","Ꮑ":"Ꮑ","Ꮒ":"Ꮒ","Ꮓ":"Ꮓ","Ꮔ":"Ꮔ","Ꮕ":"Ꮕ","Ꮖ":"Ꮖ","Ꮗ":"Ꮗ","Ꮘ":"Ꮘ","Ꮙ":"Ꮙ","Ꮚ":"Ꮚ","Ꮛ":"Ꮛ","Ꮜ":"Ꮜ","Ꮝ":"Ꮝ","Ꮞ":"Ꮞ","Ꮟ":"Ꮟ","Ꮠ":"Ꮠ","Ꮡ":"Ꮡ","Ꮢ":"Ꮢ","Ꮣ":"Ꮣ","Ꮤ":"Ꮤ","Ꮥ":"Ꮥ","Ꮦ":"Ꮦ","Ꮧ":"Ꮧ","Ꮨ":"Ꮨ","Ꮩ":"Ꮩ","Ꮪ":"Ꮪ","Ꮫ":"Ꮫ","Ꮬ":"Ꮬ","Ꮭ":"Ꮭ","Ꮮ":"Ꮮ","Ꮯ":"Ꮯ","Ꮰ":"Ꮰ","Ꮱ":"Ꮱ","Ꮲ":"Ꮲ","Ꮳ":"Ꮳ","Ꮴ":"Ꮴ","Ꮵ":"Ꮵ","Ꮶ":"Ꮶ","Ꮷ":"Ꮷ","Ꮸ":"Ꮸ","Ꮹ":"Ꮹ","Ꮺ":"Ꮺ","Ꮻ":"Ꮻ","Ꮼ":"Ꮼ","Ꮽ":"Ꮽ","Ꮾ":"Ꮾ","Ꮿ":"Ꮿ","Ᏸ":"Ᏸ","Ᏹ":"Ᏹ","Ᏺ":"Ᏺ","Ᏻ":"Ᏻ","Ᏼ":"Ᏼ","Ᏽ":"Ᏽ","ᏸ":"Ᏸ","ᏹ":"Ᏹ","ᏺ":"Ᏺ","ᏻ":"Ᏻ","ᏼ":"Ᏼ","ᏽ":"Ᏽ","ᲀ":"в","ᲁ":"д","ᲂ":"о","ᲃ":"с","ᲄ":"т","ᲅ":"т","ᲆ":"ъ","ᲇ":"ѣ","ᲈ":"ꙋ","ẖ":"ẖ","ẗ":"ẗ","ẘ":"ẘ","ẙ":"ẙ","ẚ":"aʾ","ẛ":"ṡ","ẞ":"ss","ὐ":"ὐ","ὒ":"ὒ","ὔ":"ὔ","ὖ":"ὖ","ᾀ":"ἀι","ᾁ":"ἁι","ᾂ":"ἂι","ᾃ":"ἃι","ᾄ":"ἄι","ᾅ":"ἅι","ᾆ":"ἆι","ᾇ":"ἇι","ᾈ":"ἀι","ᾉ":"ἁι","ᾊ":"ἂι","ᾋ":"ἃι","ᾌ":"ἄι","ᾍ":"ἅι","ᾎ":"ἆι","ᾏ":"ἇι","ᾐ":"ἠι","ᾑ":"ἡι","ᾒ":"ἢι","ᾓ":"ἣι","ᾔ":"ἤι","ᾕ":"ἥι","ᾖ":"ἦι","ᾗ":"ἧι","ᾘ":"ἠι","ᾙ":"ἡι","ᾚ":"ἢι","ᾛ":"ἣι","ᾜ":"ἤι","ᾝ":"ἥι","ᾞ":"ἦι","ᾟ":"ἧι","ᾠ":"ὠι","ᾡ":"ὡι","ᾢ":"ὢι","ᾣ":"ὣι","ᾤ":"ὤι","ᾥ":"ὥι","ᾦ":"ὦι","ᾧ":"ὧι","ᾨ":"ὠι","ᾩ":"ὡι","ᾪ":"ὢι","ᾫ":"ὣι","ᾬ":"ὤι","ᾭ":"ὥι","ᾮ":"ὦι","ᾯ":"ὧι","ᾲ":"ὰι","ᾳ":"αι","ᾴ":"άι","ᾶ":"ᾶ","ᾷ":"ᾶι","ᾼ":"αι","ι":"ι","ῂ":"ὴι","ῃ":"ηι","ῄ":"ήι","ῆ":"ῆ","ῇ":"ῆι","ῌ":"ηι","ῒ":"ῒ","ΐ":"ΐ","ῖ":"ῖ","ῗ":"ῗ","ῢ":"ῢ","ΰ":"ΰ","ῤ":"ῤ","ῦ":"ῦ","ῧ":"ῧ","ῲ":"ὼι","ῳ":"ωι","ῴ":"ώι","ῶ":"ῶ","ῷ":"ῶι","ῼ":"ωι","ꭰ":"Ꭰ","ꭱ":"Ꭱ","ꭲ":"Ꭲ","ꭳ":"Ꭳ","ꭴ":"Ꭴ","ꭵ":"Ꭵ","ꭶ":"Ꭶ","ꭷ":"Ꭷ","ꭸ":"Ꭸ","ꭹ":"Ꭹ","ꭺ":"Ꭺ","ꭻ":"Ꭻ","ꭼ":"Ꭼ","ꭽ":"Ꭽ","ꭾ":"Ꭾ","ꭿ":"Ꭿ","ꮀ":"Ꮀ","ꮁ":"Ꮁ","ꮂ":"Ꮂ","ꮃ":"Ꮃ","ꮄ":"Ꮄ","ꮅ":"Ꮅ","ꮆ":"Ꮆ","ꮇ":"Ꮇ","ꮈ":"Ꮈ","ꮉ":"Ꮉ","ꮊ":"Ꮊ","ꮋ":"Ꮋ","ꮌ":"Ꮌ","ꮍ":"Ꮍ","ꮎ":"Ꮎ","ꮏ":"Ꮏ","ꮐ":"Ꮐ","ꮑ":"Ꮑ","ꮒ":"Ꮒ","ꮓ":"Ꮓ","ꮔ":"Ꮔ","ꮕ":"Ꮕ","ꮖ":"Ꮖ","ꮗ":"Ꮗ","ꮘ":"Ꮘ","ꮙ":"Ꮙ","ꮚ":"Ꮚ","ꮛ":"Ꮛ","ꮜ":"Ꮜ","ꮝ":"Ꮝ","ꮞ":"Ꮞ","ꮟ":"Ꮟ","ꮠ":"Ꮠ","ꮡ":"Ꮡ","ꮢ":"Ꮢ","ꮣ":"Ꮣ","ꮤ":"Ꮤ","ꮥ":"Ꮥ","ꮦ":"Ꮦ","ꮧ":"Ꮧ","ꮨ":"Ꮨ","ꮩ":"Ꮩ","ꮪ":"Ꮪ","ꮫ":"Ꮫ","ꮬ":"Ꮬ","ꮭ":"Ꮭ","ꮮ":"Ꮮ","ꮯ":"Ꮯ","ꮰ":"Ꮰ","ꮱ":"Ꮱ","ꮲ":"Ꮲ","ꮳ":"Ꮳ","ꮴ":"Ꮴ","ꮵ":"Ꮵ","ꮶ":"Ꮶ","ꮷ":"Ꮷ","ꮸ":"Ꮸ","ꮹ":"Ꮹ","ꮺ":"Ꮺ","ꮻ":"Ꮻ","ꮼ":"Ꮼ","ꮽ":"Ꮽ","ꮾ":"Ꮾ","ꮿ":"Ꮿ","ﬀ":"ff","ﬁ":"fi","ﬂ":"fl","ﬃ":"ffi","ﬄ":"ffl","ﬅ":"st","ﬆ":"st","ﬓ":"մն","ﬔ":"մե","ﬕ":"մի","ﬖ":"վն","ﬗ":"մխ"};
// Normalize clusters together and retain UTF-16 source spans, including expansions.
function normalizedText(value){
  let text='',starts=[],ends=[],buffer='',start=0,offset=0,space=null;
  const emit=(chunk,left,right)=>{
    const folded=Array.from(chunk.normalize('NFKC'),c=>caseFold[c]??c.toLowerCase()).join('');
    for(const c of folded){
      if(/[\s\u001c-\u001f]/u.test(c)){if(text)space=space?[space[0],right]:[left,right];continue;}
      if(space){text+=' ';starts.push(space[0]);ends.push(space[1]);space=null;}
      text+=c;for(let i=0;i<c.length;i++){starts.push(left);ends.push(right);}
    }
  };
  for(const c of String(value)){
    if(buffer&&(/\p{M}/u.test(c)||(buffer+c).normalize('NFKC')!==buffer.normalize('NFKC')+c.normalize('NFKC')))buffer+=c;
    else{if(buffer)emit(buffer,start,offset);buffer=c;start=offset;}
    offset+=c.length;
  }
  if(buffer)emit(buffer,start,offset);return {text,starts,ends};
}
const nameKey=value=>normalizedText(value||'').text;

const identity=r=>JSON.stringify([r.assetId||'',r.versionId||'',r.mediaId||'',r.role||'']);
const ref=r=>({...copy(r),bindingId:r.bindingId||'ref:'+identity(r)});
const nodes=d=>(d?.doc?.content||[]).flatMap(p=>p.content||[]);
function references(d){
  const values=[...(d.doc.attrs?.references||[]),...nodes(d).filter(n=>n.type==='assetMention').map(n=>n.attrs.ref)],byId=new Map();
  for(const r of values){const v=ref(r);if(!byId.has(v.bindingId))byId.set(v.bindingId,v);}
  const order=d.doc.attrs?.referenceOrder||[];
  return [...new Set([...order,...byId.keys()])].filter(id=>byId.has(id)).map(id=>copy(byId.get(id)));
}
const readableLabel=n=>/^<Picture\s+\d+>$/.test(n.attrs.label||'')?(n.attrs.ref.name||'资产'):(n.attrs.label||n.attrs.ref.name||'资产');
function text(d,mention=n=>n.attrs.label||n.attrs.ref.name||'资产'){
  return (d.doc.content||[]).map(p=>(p.content||[]).map(n=>n.type==='text'?n.text:n.type==='hardBreak'?'\n':mention(n)).join('')).join('\n');
}
const matchingNames=(a,eid)=>[a?.name,a?.sourceName,...a?.aliases||[],...(a?.nameVariants||[]).filter(v=>v.status==='verified'&&(eid?v.episodeIds?.includes(eid):!v.episodeIds?.length)).map(v=>v.name)].filter(Boolean);
function protectedSpans(value){
 const spans=[...value.matchAll(/<d>[\s\S]*?<\/d>/gi)].map(m=>[m.index,m.index+m[0].length]);
 const speech=/(?:说(?:道)?|问(?:道)?|回答|喊(?:道)?|低语|对白|台词|\b(?:says?|said|asks?|asked|repl(?:ies|ied)|shouts?|whispers?|dialogue)\b)\s*[:：,，]?\s*(“[\s\S]*?”|"[\s\S]*?"|「[\s\S]*?」|『[\s\S]*?』)/gi;
 for(const m of value.matchAll(speech))spans.push([m.index+m[0].length-m[1].length,m.index+m[0].length]);
 const metadata=/(?:\b(?:primary\s+)?(?:cinematic|film|movie|director|style)\s+reference\s*[:：]|\bdirector\s*[:：]|(?:参考导演|导演参考|电影参考|影片参考|影视参考|风格参考)\s*[:：])/gi;
 const prose=/\b(?:inspired\s+by|in\s+the\s+style\s+of|(?:borrows|draws)\s+from)\s+(?:(?:the\s+)?director\s+)?|(?:参考|借鉴|致敬)(?:导演|影片|电影|作品|风格)/gi;
 for(const m of [...value.matchAll(metadata),...value.matchAll(prose)]){const start=m.index+m[0].length,end=/[;；\n。]|\.(?=\s|$)/.exec(value.slice(start));spans.push([m.index,end?start+end.index+end[0].length:value.length]);}
 return spans;
}
// New source-faithful candidates carry the identity labels they were compiled
// with. A readable name next to its own numbered tag is metadata, not another
// occurrence to bind. Never infer this policy for saved legacy documents.
function referenceMetadataSpans(value,p,bindings,policy){
 if(!policy||policy.version!==1||(policy.episodeId||null)!==(p.activeEpisodeId||null)||!Array.isArray(policy.references))return [];
 const uploads={image:[],audio:[],video:[]},seen=new Set();
 for(const r of bindings){
  if(!r.mediaId||seen.has(r.mediaId))continue;
  const type=p._mediaTypes?.[r.mediaId]||({reference_audio:'audio',reference_video:'video'}[r.role])||'image';
  if(uploads[type]){uploads[type].push(r);seen.add(r.mediaId);}
 }
 // Automatic character voices are frozen in the generated request but are
 // not sidebar image bindings. Only an explicit current voice link may prove
 // that missing audio slot; matching names alone never establishes ownership.
 const voiceMedia=asset=>{
  const visited=new Set();
  while(asset?.voiceOwnerId){
   if(visited.has(asset.id))return null;visited.add(asset.id);
   asset=(p.assets||[]).find(a=>a.id===asset.voiceOwnerId);
  }
  if(!asset)return null;
  if(asset.kind==='voice')return asset.legacySpeechMode?null:asset.mediaId;
  const direct=['audioId','voiceMediaId','audioMediaId'].map(k=>asset[k]).find(Boolean);
  if(direct)return direct;
  const voices=(p.assets||[]).filter(a=>a.kind==='voice'&&!a.legacySpeechMode);
  const explicit=voices.find(a=>a.id===asset.voiceAssetId);
  if(explicit)return explicit.mediaId;
  const owned=voices.filter(a=>a.voiceOwnerId===asset.id);
  return (owned.find(a=>a.mediaId)||owned[0])?.mediaId;
 };
 for(const entry of [...policy.references].filter(e=>e&&e.type==='audio').sort((a,b)=>a.slot-b.slot)){
  const imageEntry=policy.references.find(e=>e&&e.type==='image'&&e.assetId===entry.assetId&&Number.isInteger(e.slot)&&e.slot>0&&uploads.image[e.slot-1]?.assetId===e.assetId&&uploads.image[e.slot-1]?.mediaId===e.mediaId);
  const source=imageEntry&&uploads.image[imageEntry.slot-1],asset=(p.assets||[]).find(a=>a.id===entry.assetId);
  if(source&&Number.isInteger(entry.slot)&&entry.slot===uploads.audio.length+1&&!seen.has(entry.mediaId)&&p._mediaTypes?.[entry.mediaId]==='audio'&&voiceMedia(asset)===entry.mediaId){
   uploads.audio.push({...source,mediaId:entry.mediaId});seen.add(entry.mediaId);
  }
 }
 const slots=new Map(),duplicates=new Set(),declared=new Set();
 for(const entry of policy.references){
  if(!entry||!uploads[entry.type]||!Number.isInteger(entry.slot)||entry.slot<1)continue;
  const key=entry.type+':'+entry.slot;
  if(declared.has(key)){duplicates.add(key);continue;}declared.add(key);
  const r=uploads[entry.type][entry.slot-1],a=(p.assets||[]).find(a=>a.id===entry.assetId);
  if(!r||r.assetId!==entry.assetId||r.mediaId!==entry.mediaId||typeof entry.name!=='string'||!nameKey(entry.name)||nameKey(r.name)!==nameKey(entry.name)||!matchingNames(a,p.activeEpisodeId).some(name=>nameKey(name)===nameKey(entry.name)))continue;
  slots.set(key,entry);
 }
 const fields=[...value.matchAll(/^([a-z_]+):/gm)],fieldAt=position=>fields.findLast(m=>m.index<=position)?.[1];
 const metadata=position=>['subject_definitions','retention_analysis','integrated_multimodal_description'].includes(fieldAt(position));
 const spans=[];
 for(const [key,entry] of slots){
  if(duplicates.has(key))continue;
  const tag='<'+({image:'Picture',audio:'Audio',video:'Video'}[entry.type])+' '+entry.slot+'>',name=escapePattern(entry.name);
  // Match the complete verified name, rather than a punctuation-free token:
  // names themselves can contain parentheses, commas or colons.
  for(const [open,close] of [['(',')'],['（','）']]){
   const pattern=new RegExp('('+escapePattern(tag)+'[ \\t]*'+escapePattern(open)+'[ \\t]*)('+name+')[ \\t]*'+escapePattern(close),'giu');
   for(const m of value.matchAll(pattern))if(m[1].includes(tag)&&metadata(m.index)&&nameKey(m[2])===nameKey(entry.name))spans.push([m.index+m[1].length,m.index+m[1].length+m[2].length]);
  }
  if(entry.type==='image'){
   const pattern=new RegExp('(^[ \\t]*(?:(?:subject_definitions|integrated_multimodal_description):[ \\t]*)?'+escapePattern(tag)+'[ \\t]*[:：][ \\t]*)('+name+')(?=[ \\t]*(?:[,，;；。!?！？]|$))','gimu');
   for(const m of value.matchAll(pattern))if(m[1].includes(tag)&&metadata(m.index)&&nameKey(m[2])===nameKey(entry.name))spans.push([m.index+m[1].length,m.index+m[1].length+m[2].length]);
  }else if(entry.type==='audio'){
   const pattern=new RegExp('(^[ \\t]*(?:overall_soundscape:[ \\t]*)?'+escapePattern(tag)+'[ \\t]*[:：][ \\t]*)('+name+')的音色参考','gimu');
   for(const m of value.matchAll(pattern))if(m[1].includes(tag)&&fieldAt(m.index)==='overall_soundscape'&&nameKey(m[2])===nameKey(entry.name))spans.push([m.index+m[1].length,m.index+m[1].length+m[2].length]);
  }
 }
 return spans;
}
function referenceLiteralSpans(value,policy){
 if(!policy||policy.version!==1)return [];
 return [...value.matchAll(/^[ \t]*(?:detailed_description:[ \t]*)?(?:全段)?画面字幕[：:][^\n]*/gm)].map(m=>[m.index,m.index+m[0].length]);
}
const escapePattern=s=>s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
function nameSpans(value,p){
 const names=[...new Set((p.assets||[]).flatMap(a=>matchingNames(a,p.activeEpisodeId)).map(nameKey).filter(Boolean))].sort((a,b)=>b.length-a.length);
 if(!names.length)return [];
 const normalized=normalizedText(value),spans=[];
 for(const m of normalized.text.matchAll(new RegExp(names.map(escapePattern).join('|'),'gu'))){
  const left=m.index,right=left+m[0].length;
  if(/^[a-z0-9_]/.test(m[0])&&/[a-z0-9_]/.test(normalized.text[left-1]||''))continue;
  if(/[a-z0-9_]$/.test(m[0])&&/[a-z0-9_]/.test(normalized.text[right]||''))continue;
  if((left&&normalized.starts[left]===normalized.starts[left-1])||(right<normalized.text.length&&normalized.ends[right-1]===normalized.ends[right]))continue;
  spans.push([normalized.starts[left],normalized.ends[right-1]]);
 }return spans;
}
// Keep automatic text decoration in step with reference_resolution.py. These
// checks never rewrite an existing, explicit assetMention editor node.
function bodyPartEnd(after){
 const body=/^(?:['’]s\s+(?:(?:left|right|both)\s+)?(?:palms?|hands?|fingers?|arms?|forearms?|elbows?|shoulders?|chest|back|legs?|knees?|feet|foot|toes?|eyes?|face|head|lips?|mouth|neck|cheeks?|ears?|nose)\b(?![-\w])|的\s*(?:左|右|双)?(?:手掌|手指|手臂|胳膊|肩膀|胸口|后背|膝盖|脚掌|脚趾|眼睛|脸颊|嘴唇|脖子|耳朵|鼻子|手|脚|腿|眼|脸|头))/i.exec(after);
 if(!body)return 0;
 // A body word must finish its phrase or lead into an action/state; it cannot
 // be just the prefix of an owned object such as a manuscript or head office.
 const rest=after.slice(body[0].length),boundary=/^\s*(?:$|[,;.!?:，；。！？：、)）\]】])/;
 const predicate=after.startsWith('的')?
  /^\s*(?:(?:仍然|依旧|始终|缓缓|慢慢|轻轻|略微|轻微|微微|正在|已经|仍|正|已|还)\s*)*(?:托(?:着|住|起|举)|停(?:在|留)|伸(?:出|向|入)|抬(?:起|高)|放(?:在|下)|垂(?:在|下)|握(?:住|着|紧)|持(?:有|着)|触(?:碰|摸)|颤(?:抖|动)|抖动|张开|闭(?:合|上)|睁开|看(?:向|着)|望(?:向|着)|转(?:向|动)|起伏|贴(?:着|在)|靠(?:着|在)|搭(?:在|着)|落(?:在|下)|滑(?:落|向)|松开|收紧|变(?:浅|白|红)|是|在|保持)/:
  /^\s+(?:(?:still|only|already|slowly|gently|slightly)\s+)*(?:is|are|was|were|remains?|stays?|rests?|supports?|holds?|touch(?:es)?|moves?|trembles?|shakes?|opens?|closes?|reaches?|extends?|rises?|falls?|turns?|looks?|becomes?|lies?|hangs?|relaxes?|tightens?|lifts?|in|on|under|beside|towards?|against|and|while|but)\b/i;
 return boundary.test(rest)||predicate.test(rest)?body[0].length:0;
}
function visualOccurrence(value,from,to,kind,nextStart=value.length){
 const tail=value.slice(to,nextStart),bodyEnd=kind==='character'?bodyPartEnd(value.slice(to)):0;
 if(kind==='character'&&/^(?:['’]s\b|的)(?:\s*\w|[\u3400-\u9fff])/i.test(value.slice(to))&&!bodyEnd)return false;
 const sentence=/[；;。！？!?\n]|\.(?=\s|$)/,separator=/[、，,；;。\n]|\b(?:and|while|but)\b/i;
 const before=value.slice(0,from).split(sentence).at(-1).split(separator).at(-1),following=tail.slice(bodyEnd).split(sentence)[0],after=following.split(separator)[0];
 const nonvisual=String.raw`画外|内心|旁白|不出镜|不入镜|off[- ]?screen|voice[- ]?over|\b[OV]\.?(?:S|O)\.?\b|未出镜|只闻其声|仅闻其声|不在(?:画面|镜头)中|\b(?:not\s+(?:visible|shown)|out\s+of\s+frame)\b`;
 const prefix=String.raw`(?:(?:他|她|其|本人|但|并|且|仍然|依旧|始终|全程|一直|仅|只)|\b(?:he|she|they|it|is|are|was|were|remains?|stays?|remaining|still|only)\b|\s)*`;
 if(new RegExp(String.raw`^\s*[（(]?\s*`+prefix+'(?:'+nonvisual+')','i').test(after)||new RegExp('[,，]\\s*'+prefix+'(?:'+nonvisual+')','i').test(following)||new RegExp('(?:^|\\s)(?:'+nonvisual+')\\s*$','i').test(before))return false;
 if(/(?:想起|记起|回忆起|想念|思念|提起|提到|谈起|谈论|\b(?:remembers?|recalled?|mentions?|talk(?:s|ed)?\s+about|think(?:s|ing)?\s+(?:about|of)|thought\s+of)\b)[^，,；;。\n]*$/i.test(before))return false;
 if(/^\s*(?:[（(]\s*)?(?:(?:已经|早已|现已|已然|已|早就)\s*(?:离开|离场|退场|走远|走出画面)|(?:尚未|还未|并未|没有)(?:到场|入场|出现|出镜)|不在(?:画面|镜头|现场)|(?:(?:has|had)\s+(?:already\s+)?(?:left|departed|exited)\b)|(?:is\s+(?:already\s+)?(?:absent|no\s+longer\s+(?:here|present|visible))))/i.test(after))return false;
 return true;
}
function tokenize(value,p,bindings,choices={},protectedRanges=protectedSpans(value),context=value,offset=0,boundaries=nameSpans(context,p),literalRanges=[]){

  const index=new Map(),all=new Map(),visual=new Map();
  const add=(map,name,id)=>{if(!name)return;const k=nameKey(name);if(!k)return;if(!map.has(k))map.set(k,new Set());map.get(k).add(id);};
  // A character and its voice may share a name. Bare names prefer visual assets;
  // voice references remain available explicitly, and visual homonyms stay ambiguous.
  for(const a of p.assets||[])for(const name of matchingNames(a,p.activeEpisodeId)){add(all,name,a.id);if(a.kind!=='voice')add(visual,name,a.id);}
  for(const r of bindings){if(choices[r.assetId]==='exclude')continue;const a=(p.assets||[]).find(a=>a.id===r.assetId),audio=a?.kind==='voice'||r.role==='reference_audio';for(const name of [r.name,...matchingNames(a,p.activeEpisodeId)]){if(!name)continue;const k=nameKey(name);if(!k||(audio&&visual.has(k))||((visual.get(k)||all.get(k))?.size||0)>1)continue;add(index,name,r.bindingId);}}
  const names=[...index.keys()].filter(k=>index.get(k).size===1).sort((a,b)=>b.length-a.length),byId=new Map(bindings.map(r=>[r.bindingId,r]));
  const pattern=names.length?new RegExp('@?('+names.map(s=>s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|')+')','gu'):null;
  // Compilation uploads each media ID once, even when several bindings use it.
  const seenMedia=new Set(),pictures=bindings.filter(r=>{if(!r.mediaId||seenMedia.has(r.mediaId)||(p._mediaTypes?.[r.mediaId]||'image')!=='image')return false;seenMedia.add(r.mediaId);return true;});
  const out=[];let start=0;
  // Numbered picture tags can only refer to the supplied, frozen reference order.
  const candidates=[];
  for(const m of value.matchAll(/<Picture\s+(\d+)>/g)){const r=pictures[Number(m[1])-1];if(r&&!literalRanges.some(([a,b])=>m.index<b&&m.index+m[0].length>a))candidates.push({from:m.index,to:m.index+m[0].length,label:m[0],ref:r});}
  const normalized=normalizedText(value);
  if(pattern)for(const m of normalized.text.matchAll(pattern)){
    const k=m[1],left=m.index,right=left+m[0].length;
    if(/^[a-z0-9_]/.test(k)&&/[a-z0-9_]/.test(normalized.text[left-1]||''))continue;
    if(/[a-z0-9_]$/.test(k)&&/[a-z0-9_]/.test(normalized.text[right]||''))continue;
    if((left&&normalized.starts[left]===normalized.starts[left-1])||(right<normalized.text.length&&normalized.ends[right-1]===normalized.ends[right]))continue;
    const from=normalized.starts[left],to=normalized.ends[right-1],r=byId.get([...index.get(k)||[]][0]);
    const asset=(p.assets||[]).find(a=>a.id===r?.assetId);
    const nextStart=boundaries.find(([a,b])=>a>=offset+to)?.[0]??context.length;
    if(protectedRanges.some(([a,b])=>from<b&&to>a)||!visualOccurrence(context,offset+from,offset+to,asset?.kind,nextStart))continue;
    if(r)candidates.push({from,to,label:m[0].length>k.length?value.slice(from,to).slice(1):value.slice(from,to),ref:r});
  }
  candidates.sort((a,b)=>a.from-b.from||b.to-a.to);
  for(const m of candidates){if(m.from<start)continue;if(m.from>start)out.push({type:'text',text:value.slice(start,m.from)});out.push({type:'assetMention',attrs:{label:m.label,ref:copy(m.ref)}});start=m.to;}
  if(start<value.length)out.push({type:'text',text:value.slice(start)});
  return out;
}
function create(value,p,bindings=[],choices={},decorateText=true,referencePolicy=null){
  const refs=bindings.map(ref);
  const d={version:1,doc:{type:'doc',attrs:{references:refs,referenceOrder:refs.map(r=>r.bindingId)},content:String(value).split('\n').map(line=>({type:'paragraph',content:line?[{type:'text',text:line}]:[]}))}};
  if(referencePolicy)d.doc.attrs.referencePolicy=copy(referencePolicy);
  return decorateText?decorate(d,p,choices):d;
}
function sync(shot,d){shot.promptDoc=copy(d);shot.prompt=text(d);shot.referenceBindings=references(d);shot.referenceIds=[...new Set(shot.referenceBindings.map(r=>r.assetId).filter(Boolean))];return shot;}
// External sidebar changes are a document transaction too, so undo restores both.
function rebind(d,bindings){
  d=copy(d);const before=references(d),incoming=bindings.map(r=>{
    if(r.bindingId)return ref(r);
    const exact=before.find(b=>identity(b)===identity(r));
    const same=before.filter(b=>b.assetId&&b.assetId===r.assetId);
    return ref({...r,bindingId:exact?.bindingId||(same.length===1?same[0].bindingId:undefined)});
  }),byId=new Map(incoming.map(r=>[r.bindingId,r]));
  const explicit=new Set((d.doc.attrs.references||[]).map(r=>r.bindingId));
  for(const r of incoming)if(!before.some(b=>b.bindingId===r.bindingId))explicit.add(r.bindingId);
  d.doc.attrs.references=incoming.filter(r=>explicit.has(r.bindingId));d.doc.attrs.referenceOrder=incoming.map(r=>r.bindingId);
  for(const p of d.doc.content)p.content=(p.content||[]).map(n=>{
    if(n.type!=='assetMention')return n;const r=byId.get(n.attrs.ref.bindingId);
    return r?{...n,attrs:{...n.attrs,ref:copy(r)}}:{type:'text',text:readableLabel(n)};
  });return d;
}
// Existing selections keep their own identity, role and send order. New versions
// retain the replaced slot; the caller supplies its compatible role.
function replaceBinding(d,bindingId,selected,label){
  d=copy(d);const before=references(d),existing=before.find(r=>r.bindingId===selected.bindingId);
  const target=existing||{...copy(selected),bindingId},change=r=>r.bindingId===bindingId?copy(target):r;
  d.doc.attrs.references=[...new Map((d.doc.attrs.references||[]).map(change).map(r=>[r.bindingId,r])).values()];
  if(existing&&existing.bindingId!==bindingId)d.doc.attrs.referenceOrder=before.filter(r=>r.bindingId!==bindingId).map(r=>r.bindingId);
  for(const n of nodes(d))if(n.type==='assetMention'&&n.attrs.ref.bindingId===bindingId)n.attrs={label,ref:copy(target)};
  return d;
}
function decorate(d,p,choices={}){d=copy(d);const refs=references(d),full=text(d),literalRanges=referenceLiteralSpans(full,d.doc.attrs?.referencePolicy),protectedRanges=[...protectedSpans(full),...referenceMetadataSpans(full,p,refs,d.doc.attrs?.referencePolicy),...literalRanges],boundaries=nameSpans(full,p);let offset=0;for(const para of d.doc.content){para.content=(para.content||[]).flatMap(n=>{const value=n.type==='text'?n.text:n.type==='hardBreak'?'\n':n.attrs.label||'',localRanges=spans=>spans.filter(([a,b])=>a<offset+value.length&&b>offset).map(([a,b])=>[Math.max(0,a-offset),Math.min(value.length,b-offset)]),result=n.type==='text'?tokenize(value,p,refs,choices,localRanges(protectedRanges),full,offset,boundaries,localRanges(literalRanges)):[n];offset+=value.length;return result;});offset++;}return d;}
// Saved manuscripts preserve their annotations and frozen references. A fresh
// storyboard draft has no saved annotations yet, so expose its bound assets too.
const matchingDocument=s=>s.promptDoc&&s.prompt===text(s.promptDoc)?s.promptDoc:null;
function compiledText(shot, fallback){
  const document=matchingDocument(shot);
  if(document)return text(document);
  return shot.prompt!==undefined?shot.prompt:fallback();
}
function forShot(p,s,fallback='',decorateText=false){
  let d=matchingDocument(s);
  if(!d&&(s.prompt===undefined||s.promptOrigin==='draft'))decorateText=true;
  if(d)d=decorateText?rebind(d,s.referenceBindings||[]):copy(d);
  d=d||create(s.prompt!==undefined?s.prompt:fallback,p,s.referenceBindings||[],s.referenceBindingDecisions,decorateText);
  return decorateText?decorate(d,p,s.referenceBindingDecisions):d;
}
function remap(d,from,target,versionMap){
  if(!d)return d;d=copy(d);const update=r=>{if(r.assetId!==from)return;r.assetId=target.id;r.name=target.name;r.versionPinned=true;if(versionMap?.has(r.versionId))r.versionId=versionMap.get(r.versionId);};
  (d.doc.attrs.references||[]).forEach(update);nodes(d).filter(n=>n.type==='assetMention').forEach(n=>{if(n.attrs.ref.assetId===from){update(n.attrs.ref);n.attrs.label=target.name;}});return d;
}
const api={nameKey,normalizedText,replaceBinding,copy,identity,ref,nodes,references,text,readableLabel,create,sync,rebind,decorate,matchingDocument,compiledText,forShot,remap};
if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.PromptModel=api;
})(globalThis);
