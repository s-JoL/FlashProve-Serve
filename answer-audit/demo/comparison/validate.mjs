// Replay every required signature and statement before using any experiment labels.
import {reader,open,acceptBatch,checkTurn,acceptProof} from "../segments/engine.mjs";
import {sourceOf,formed} from "../segments/views.mjs";
import {readStream,must,sha256} from "../js/check.mjs";
import {batch} from "../js/fl2.mjs";
import {utf8} from "../js/wire.mjs";
import {initPinned,json} from "../split/verify.mjs";
import {claim, verify as pilot} from "../live/verify.mjs";
import {RECORDS,PIN} from "../live/evidence.mjs";
import {tokenizer} from "../js/text.mjs";
import {INDEX} from "./integrity.mjs";

function whole({receipt:r,tokens}){
  must(r.sys_start===1 && r.sys_len>0 && r.think_start===r.prompt_len && r.think_len>0,"Unsupported private prefix");
  return formed({prompt_len:r.prompt_len,reply_len:r.reply_len,public_tokens:[...tokens],
    seed:r.seed,temperature:r.temperature,spans:[
      {kind:1,start:r.sys_start,len:r.sys_len,commit:r.sys_commit},
      {kind:3,start:r.think_start,len:r.think_len,commit:r.stream_commit}
    ]});
}

export async function compare(name,load,notify=()=>{}){
  const read=reader(load);
  const manifest=await read("index.json");
  must(await sha256(manifest)===INDEX,"Unrecognized comparison");
  const spec=json(manifest)[name];
  must(spec && ["matched","routing"].includes(name),"Unknown experiment");
  const matched=name==="matched";
  const dir=name+"/";
  const prior={};
  if(matched){
    const rows=await pilot((path,opt)=>load(path.startsWith("proof/")?"../live/records/"+path.slice(6):path,opt),
      s=>notify("Original cohort · "+s));
    for(const row of rows)if(row.body)prior[row.id]=row;
    must(Object.keys(prior).length===58 && spec.pin===PIN,"Missing matched data");
  }
  notify("Checking profile");
  const base=await open(read,resolve=>initPinned(p=>p==="profile/profile.json"?read(dir+"profile.json"):resolve(p),spec.pin,0));
  const raw=await read(matched?"../live/records/records.json":dir+"records.json");
  must(await sha256(raw)===(matched?RECORDS:spec.records),"Recorded responses changed");
  const records=json(raw);
  const keys=matched?Object.keys(prior):Object.keys(records);
  const sources={},items={};
  for(const id of keys){
    const record=records[id];
    must(/^[a-f0-9]{32}$/.test(id)&&record.id===id,"Invalid ID");
    if(!matched)must((await base.verify(record)).verdict==="SIGNED","Invalid signed response");
    const source=sourceOf(record,base.profile,base.files["profile/tokenizer.json"]);
    const r=source.receipt,query=JSON.parse(record.body);
    sources[id]=source;
    items[id]={id,prompt:r.prompt_len,tokens:r.reply_len,finish:r.finish_reason,hidden:r.think_len,
      budget:query.max_tokens,question:query.messages[0].content,text:readStream(utf8(record.stream)).text,claims:[]};
  }
  must(keys.length===spec.receipts,"Wrong cohort size");
  const seen=new Set();
  for(const [num,size] of Object.entries(spec.batches)){
    const get=(path,opt)=>read(dir+num+"/"+path,opt);
    const entries=json(await get("views.json"));
    must(entries.length===size&&size>0&&size<=512&&new Set(entries.map(x=>x.number)).size===size,"Wrong proof membership");
    const files={},listed={files:{}};
    const layout=await get("fl2/layout",true);
    if(layout)listed.files["fl2/layout"]=true;
    for(const f of batch.files(listed,base.profile))files[f]=f==="fl2/layout"?layout:await get(f);
    notify("Batch "+(Number(num)+1)+" / "+Object.keys(spec.batches).length+" · FL2 and setup proofs");
    const exported=await acceptBatch(base,{files,listed}),digests=[];
    const members=new Set();
    for(const e of entries){
      must(Object.hasOwn(sources,e.id)&&!seen.has(e.id),"Unexpected receipt");
      must(Number.isSafeInteger(e.number)&&e.number>=0&&e.number<512&&/^[0-9a-f]{64}$/.test(e.lid),"Invalid slot or leaf");
      must(Array.isArray(e.score)&&e.score.length===3&&e.score.every(x=>Number.isSafeInteger(x)&&x>=0),"Invalid grade");
      const s=sources[e.id];
      const turn=e.choice==="whole"?whole(s):claim(s,e.choice).turn;
      digests.push(await checkTurn(base,exported,s.context,turn,{...e,kind:"comparison"}));
      members.add(e.id);
      items[e.id].claims.push([e.choice,e.score]);
      if(digests.length%8===0)notify("Rebuilding statements · "+digests.length+" / "+size);
    }
    notify("Checking private openings");
    await acceptProof(base,await get("hidden.plonk"),digests);
    for(const id of members)seen.add(id);
  }
  const {render}=tokenizer(base.files["profile/tokenizer.json"]);
  for(const x of Object.values(items)){
    const group=x.claims;
    must(group.length>0 && group[0][0]==="whole","Whole-reply statement missing");
    if(matched){
      const a=prior[x.id];
      must(group.length===(a.probed_index===undefined?1:2) && (group.length===1||group[1][0]===null),"Missing matched body");
      x.bodyG=group.length===1?a.G:group[1][1][0];
      x.verdict=a.verdict;
      x.alert=!!a.alert;
      if(a.probed_index!==undefined){
        x.index=a.probed_index;x.candidateG=a.G;x.deliveredG=a.delivered_G;
      }
    }else if(group.length===1){
      must(x.text.trim()==="","Nonempty body omitted");
      x.verdict="UNRESOLVED";x.alert=false;
    }else{
      must([2,4].includes(group.length)&&group[1][0]===null,"Missing body");
      x.bodyG=group[1][1][0];
      x.alert=false;
      if(group.length===2)x.verdict=x.bodyG===0?"EXACT":"UNRESOLVED";
      else{
        const [ref,got]=group.slice(2);
        must(Array.isArray(ref[0])&&Number.isSafeInteger(ref[0][1])&&Array.isArray(got[0])&&ref[0][0]===got[0][0]&&got[0][1]===null,"Unpaired comparison");
        x.index=ref[0][0];x.candidateG=ref[1][0];x.deliveredG=got[1][0];
        x.verdict=x.candidateG===0?"MISMATCH":"UNRESOLVED";
        must(x.verdict!=="MISMATCH"||x.deliveredG>0,"Contradictory pair");
        x.alert=x.verdict==="MISMATCH"&&x.deliveredG>=2816;
      }
    }
    if(x.index!==undefined){
      const j=x.index;
      const body=claim(sources[x.id],null).body;
      const candidate=matched?prior[x.id].reference:group[2][0][1];
      x.delivered=body[j];
      x.context=render(body.slice(Math.max(0,j-14),j));
      x.piece=render([body[j]]);
      if(candidate!==undefined){x.reference=candidate;x.alternate=render([candidate]);}
    }
    must(x.verdict!=="MISMATCH"||x.bodyG>0,"Incompatible whole-body result");
    must(x.verdict!=="MISMATCH"||group[0][1][0]>0,"Incompatible whole-reply result");
  }
  return Object.values(items);
}
