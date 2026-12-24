import {check, sha256, readStream, overview} from "./js/check.mjs";
import {canonical,utf8} from "./js/wire.mjs";
import {start} from "./js/verifiers.mjs";

const parse=b=>JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(b));
const insist=(ok,msg)=>{if(!ok)throw Error(msg)};
const pins=["b3231b55aec0d10ce9652cde0a2977a956793aa5015d1b473ea881fbaae0db05",
  "1a6bacae4e146f94ac9c0f0bdda36dbe28be4f93cb4010dc55be0cfb0122e31f"];
const pinned={
  history:"63c7f42684e5f65e2503c074c5c9101ebf5b37b959e07cb3729289427b3bf5c9",
  long:"d7fd433cc0e701e5774c02a200e505685c2d503ab716b178f2b5bf78239ee179",
  dialog:"09a12d0cc5654ba18e13d5d8c6c290ebe8c5c5946ece7c3e3f40087ba4c0e77b"
};
export const pinFor=(i,group)=>i<6?pins[i===5?1:0]:pinned[group];
export async function openCases(read) {
  const cache=new Map();
  async function get(name,digest) {
    if(!cache.has(name)){
      const call=Promise.resolve(read(name)).then(async raw=>{
        const b=new Uint8Array(raw);
        if(digest)insist(await sha256(b)===digest,"File digest mismatch for "+name);
        return b;
      });
      cache.set(name,call);
      call.catch(()=>cache.delete(name));
    }
    return cache.get(name);
  }
  const list=parse(await get("data/cases.json","46124d46059d92bd193dbb67674505ef40ab0a4f497a1dc1a6df62071ca35603"));
  insist(list.length>=6,"Expected five sampled calls and one length-limit example");
  let tools;
  async function prepare(index){
    const meta=list[index];
    insist(meta.pin===pinFor(index,meta.group)&&meta.files["profile/profile.json"]===meta.pin,"Unexpected profile");
    const entries=await Promise.all(Object.entries(meta.files).map(async ([path,h])=>{
      insist(/^[0-9a-f]{64}$/.test(h),"Invalid digest");
      return [path,await get("data/"+h+".bin",h)];
    }));
    const inputs=Object.fromEntries(entries);
    const profile=parse(inputs["profile/profile.json"]), bundle=parse(inputs["bundle/bundle.json"]);
    const asked=parse(inputs["record/asked.json"]);
    const orig=overview(inputs);
    const late=meta.group==="history";
    insist(late===Boolean(inputs["external.json"]),"Unexpected key origin");
    insist((late?parse(inputs["external.json"]):profile.fl2).toy===false&&profile.served_model==="ds-r1-8b","Real DeepSeek profile required");
    insist(bundle.v===((late||meta.group==="dialog")?2:1),"Unexpected version");
    insist(asked.profile_sha256===meta.pin&&asked.request_sha256===meta.files["record/request.body"],"Incorrect pin");
    insist(meta.id===orig.receipt.req_id&&orig.bill.req_id===meta.id&&bundle.req_id===meta.id,"Different calls");
    for(const p of ["record","bundle"])insist(canonical(orig.receipt)===canonical(parse(inputs[p+"/stage1.json"])),"Different receipts");
    for(const [name,digest] of Object.entries(bundle.files))insist(meta.files["bundle/"+name]===digest,"Wrong file for "+name);
    if(!tools)tools=start(await get("fl2/verifier.wasm","2a88fedf7e9b5e2b1673f7743252d650efecc8ec21594dfc9ee4f28cce496d1c"));
    await tools.ready;
    async function verify(mode="original",onStep){
      const test=variant(inputs,mode);
      const result=await check(test,tools,{onStep});
      if(result.exported){
        const h=await sha256(utf8(canonical(parse(result.exported))));
        insist(h===meta.native_export,"Native and browser FL2 exports disagree");
      }
      if(result.verdict==="VERIFIED"){
        insist(result.digest===bundle.digests[bundle.index]&&result.shared===(meta.shared??0),"Layout disagrees with native verifier");
        if(late)result.verdict="RETROSPECTIVE_MATCH";
      }
      return result;
    }
    return {meta,orig,inputs,bundle,profile,verify};
  }
  async function chat(group){
    insist(["history","dialog"].includes(group),"Unknown group");
    const turns=[];
    for(const [i,m] of list.entries())if(m.group===group)turns.push(await prepare(i));
    insist(turns.length===4,"Expected all four turns");
    const first=turns[0];
    let history=[];
    const numbers=new Set();
    for(const [i,c] of turns.entries()){
      const {fp,messages}=c.orig.request;
      insist(fp.turn===i&&fp.chat===first.orig.request.fp.chat&&mismatchFree(messages,history),"Conversation history differs");
      history=[...messages,{role:"assistant",content:c.orig.text}];
      insist(c.orig.receipt.sys_commit===first.orig.receipt.sys_commit,"System changed");
      insist(["bundle/hidden.plonk","bundle/fl2/proof","bundle/fl2/layout"].every(key=>c.meta.files[key]===first.meta.files[key]),"Mixed batches");
      numbers.add(c.bundle.number);
    }
    insist(numbers.size===4,"Duplicate turn");
    return turns;
  }
  return {list,prepare,chat};
}
function mismatchFree(messages,history){
  return messages.length===history.length+1 && messages.at(-1).role==="user" &&
    canonical(messages.slice(0,-1))===canonical(history);
}
export function variant(inputs,mode){
  const copy={...inputs};
  if(mode==="answer"){
    let changed=false;
    copy["record/stream.sse"]=utf8(new TextDecoder().decode(inputs["record/stream.sse"]).replace(/^data: (\{.*\})$/gm,(line,raw)=>{
      if(changed)return line;
      const chunk=JSON.parse(raw),delta=chunk.choices[0]?.delta;
      if(!delta?.content||!/[a-zA-Z0-9]/.test(delta.content))return line;
      const text=delta.content;
      delta.content=text.includes("552")?text.replace("552","553"):text.replace(/[a-zA-Z0-9]/,c=>c==="X"?"Y":"X");
      changed=true;
      return "data: "+JSON.stringify(chunk);
    }));
    insist(changed,"The receipt has no visible answer");
  }else if(["one_more","system","move_one"].includes(mode)){
    const fixture=parse(inputs["signed-controls.json"])[mode];
    copy["record/stream.sse"]=utf8(fixture.stream);
    copy["bill.json"]=utf8(JSON.stringify(fixture.bill));
    const issued=readStream(copy["record/stream.sse"]);
    const original=readStream(inputs["record/stream.sse"]);
    insist(issued.receipt.req_id===original.receipt.req_id&&issued.text===original.text,"Wrong signed test case");
  }else if(mode==="history"){
    const req=parse(copy["record/request.body"]);
    insist(req.messages.length>1,"Need a previous turn");
    req.messages[0].content+="!";
    copy["record/request.body"]=utf8(JSON.stringify(req));
  }else if(mode==="usage"){
    const bill=parse(copy["bill.json"]);
    bill.hidden_reasoning++;bill.total++;
    copy["bill.json"]=utf8(JSON.stringify(bill));
  }else if(mode==="missing"){
    delete copy["bundle/hidden.plonk"];
  }else if(mode!=="original")throw Error("Unknown test");
  return copy;
}
export function showCase(c,mode){return overview(variant(c.inputs,mode));}
