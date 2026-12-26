// Verify a single tenant's recorded live batches from customer records only.
import {reader, open, acceptBatch, checkTurn, acceptProof} from "../segments/engine.mjs";
import {sourceOf, formed} from "../segments/views.mjs";
import {readStream, must, sha256} from "../js/check.mjs";
import {tokenizer} from "../js/text.mjs";
import {batch} from "../js/fl2.mjs";
import {utf8} from "../js/wire.mjs";
import {initPinned, json} from "../split/verify.mjs";

import {PIN,RECORDS,SELECTION,BATCHES} from "./evidence.mjs";
export {PIN};
export function claim(source, choice) {
  const {receipt:r,visible,tokens}=source;
  const p=r.prompt_len, h=r.think_len;
  must(r.sys_start===1 && r.sys_len>0 && r.think_start===p && h>0, "Unsupported prefix");
  must(visible[0]===128014 && ["stop","length"].includes(r.finish_reason), "No visible answer");
  const stop=r.finish_reason==="stop";
  must(!stop || visible.at(-1)===128001,"Stop token is missing");
  const body=visible.slice(1,stop?-1:undefined);
  must(body.length>0 && body.every(x=>Number.isSafeInteger(x)&&x>=0&&x<128000),"No ordinary visible tokens");
  const first=p+h+1;
  const header=tokens.slice(0,first-h-r.sys_len);
  let j=0, reply=body;
  if(choice!==null){
    must(Array.isArray(choice)&&choice.length===2&&Number.isSafeInteger(choice[0]) && (choice[1]===null || Number.isSafeInteger(choice[1])),"Malformed reference token");
    const [offset,token]=choice;
    must(offset>=0&&offset<body.length&&(token===null || (token>=0&&token<128000&&body[offset]!==token)),"Reference is not a different token");
    j=offset;
    reply=[token===null?body[j]:token];
  }
  const turn=formed({prompt_len:first+j,reply_len:reply.length,public_tokens:[...header,...body.slice(0,j),...reply],
    seed:r.seed,temperature:r.temperature,spans:[
      {kind:1,start:1,len:r.sys_len,commit:r.sys_commit},
      {kind:2,start:p,len:h,commit:r.stream_commit}
    ]});
  return {turn,body};
}


export async function verify(load,notify=()=>{}){
  const read=reader(load);
  notify("Checking the pinned 8B profile");
  const base=await open(read,resolve=>initPinned(path=>path==="profile/profile.json"?read("proof/profile.json"):resolve(path),PIN,0));
  const raw=await read("proof/records.json"),draw=await read("proof/selection.json");
  must(await sha256(raw)===RECORDS && await sha256(draw)===SELECTION,"Unrecognized request or selection log");
  const records=json(raw),selected=new Set(json(draw));
  must(selected.size===json(draw).length && selected.size>0,"Invalid selection");
  const accounted=new Set(),results=[];
  const n=Object.keys(records).length;
  let count=0;
  for(const [id,record] of Object.entries(records)){
    must(record.id===id && /^[a-f0-9]{32}$/.test(id) && (await base.verify(record)).verdict==="SIGNED","Invalid signed response "+id);
    if(++count%8===0)notify("Checking signed streams · "+count+" / "+n);
    const {visible,receipt:r}=sourceOf(record,base.profile,base.files["profile/tokenizer.json"]);
    const text=readStream(utf8(record.stream)).text;
    const common={id,prompt:JSON.parse(record.body).messages[0].content,hidden:r.think_len,text,finish:r.finish_reason};
    if(!selected.has(id)){
      results.push({...common,verdict:"NOT_SAMPLED"});
    }else if(!text){
      must(visible[0]!==128014||visible.length===(r.finish_reason==="stop"?2:1),"A visible answer was omitted");
      results.push({...common,verdict:"UNRESOLVED",reason:visible[0]===128014?"no-ordinary-visible-answer":"no-visible-answer"});
      accounted.add(id);
    }
  }
  for(const [i,size] of BATCHES.entries()){
    const sub=(p,opt)=>read("proof/batch-"+i+"/"+p.slice(6),opt);
    const entries=json(await sub("proof/views.json"));
    must(Array.isArray(entries)&&entries.length>0&&entries.length<=512&&entries.length===size,"Incomplete set of statements");
    must(new Set(entries.map(e=>e.number)).size===entries.length,"Repeated proof slot");
    const verdicts=await verifyBatch(base,sub,records,entries,selected,accounted,
      text=>notify("Batch "+(i+1)+" / "+BATCHES.length+" · "+text));
    for(const r of verdicts){accounted.add(r.id);results.push(r);}
  }
  must(accounted.size===selected.size && results.length===n,"A selection is missing evidence");
  return results;
}
// Developer preview also checks individual, complete archived batches.
export async function verifyBatch(base,read,records,entries,selected,accounted,notify){
  const statements=[];
  const groups=groupClaims(entries);
  for(const e of entries){
    must(/^[0-9a-f]{32}$/.test(e.id)&&Object.hasOwn(records,e.id)&&e.id===records[e.id].id,"Unknown request");
    must(Number.isSafeInteger(e.number)&&e.number>=0&&e.number<512&&/^[0-9a-f]{64}$/.test(e.lid),"Invalid slot or leaf");
    must(Array.isArray(e.score)&&e.score.length===3&&e.score.every(x=>Number.isSafeInteger(x)&&x>=0),"Bad grade");
    const record=records[e.id];
    must(selected.has(e.id) && !accounted.has(e.id),"Wrong batch selection");
    const source=sourceOf(record,base.profile,base.files["profile/tokenizer.json"]);
    const {turn,body}=claim(source,e.choice);
    statements.push({e,source,turn,body,record});
    if(statements.length%5===0)notify("Preparing claims · "+statements.length+" / "+entries.length);
  }
  notify("Verifying FL2 and the two setup proofs");
  const files={},listed={files:{}};
  const layout=await read("proof/fl2/layout",true);
  if(layout)listed.files["fl2/layout"]=true;
  for(const f of batch.files(listed,base.profile))files[f]=f==="fl2/layout"?layout:await read("proof/"+f);
  const exported=await acceptBatch(base,{files,listed});
  const digests=[];
  for(const {e,source,turn} of statements){
    digests.push(await checkTurn(base,exported,source.context,turn,{...e,kind:"visible"}));
    if(digests.length%4===0)notify("Rebuilding signed statements · "+digests.length+" / "+entries.length);
  }
  notify("Checking all private openings");
  await acceptProof(base,await read("proof/hidden.plonk"),digests);
  const {render}=tokenizer(base.files["profile/tokenizer.json"]);
  const bySlot=new Map(statements.map(x=>[x.e.number,x]));
  return groups.map(([entry,observed])=>{
    const {e,turn,body,source,record}=bySlot.get(entry.number);
    const out={id:e.id,G:e.score[0],prompt:JSON.parse(record.body).messages[0].content,
      text:readStream(utf8(record.stream)).text,hidden:source.receipt.think_len,
      body,finish:source.receipt.finish_reason,position:turn.prompt_len};
    if(e.choice!==null){
      const [index,candidate]=e.choice;
      out.context=render(body.slice(Math.max(0,index-15),index));
      out.delivered_piece=render([body[index]]);
      out.reference_piece=render([candidate]);
      out.probed_index=index;
    }
    out.alert=false;
    if(observed)out.delivered_G=observed.score[0];
    if(e.score[0])return {...out,verdict:"UNRESOLVED",reason:"positive-bound"};
    if(e.choice===null)return {...out,verdict:"EXACT",tokens:body.length};
    const [index,reference]=e.choice;
    {
      must(out.delivered_G>0,"Incompatible exact claims");
      out.alert=out.delivered_G>=2816;
    }
    return {...out,verdict:"MISMATCH",index,reference,delivered:body[index]};
  });
}

// A second bound can suppress escalation. It never establishes the mismatch.
export function groupClaims(entries){
  const groups=[], seen=new Set();
  for(let i=0;i<entries.length;i++){
    const e=entries[i];
    must(!seen.has(e.id),"Repeated receipt");
    seen.add(e.id);
    let other=null;
    if(e.choice!==null){
      must(Array.isArray(e.choice)&&Number.isSafeInteger(e.choice[1]),"Missing reference");
      {
        other=entries[++i];
        must(other?.id===e.id && Array.isArray(other.choice) && other.choice.length===2 &&
             other.choice[0]===e.choice[0] && other.choice[1]===null,"Expected the delivered token at the same index");
      }
    }
    groups.push([e,other]);
  }
  return groups;
}
