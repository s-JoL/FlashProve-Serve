import {NAMES} from "./pin.mjs";
import {readStream,sha256,check,FIELDS} from "../js/check.mjs";
import {canonical,utf8} from "../js/wire.mjs";
import {start} from "../js/verifiers.mjs";
export const decode=b=>new TextDecoder("utf-8",{fatal:true}).decode(b);
export const json=b=>JSON.parse(decode(b));
export const bytes=x=>utf8(JSON.stringify(x));
function insist(b,msg){if(!b)throw Error(msg)}
function sameStream(record,profile,receipt){
  const lines=record.stream.split(/\r?\n\r?\n/).filter(x=>x.startsWith("data:"));
  if(lines.pop()?.slice(5).trim()!=="[DONE]")return false;
  const chunks=lines.map(x=>JSON.parse(x.slice(5)));
  const last=chunks.pop();
  const u=last?.usage, counts=receipt.usage;
  return last?.fp_receipt && last.choices.length===0 &&
    [...chunks,last].every(x=>x.id==="chatcmpl-"+record.id && x.model===profile.served_model) &&
    chunks.every((x,i)=>x.fp_receipt==null && x.usage==null && x.choices.length===1 &&
      x.choices[0].index===0 && x.choices[0].finish_reason===(i===chunks.length-1?receipt.finish_reason:null)) &&
    FIELDS.every(k=>Number.isSafeInteger(counts[k]) && counts[k]>=0 && u?.[k]===counts[k]) &&
    u.prompt_tokens===receipt.prompt_len && u.completion_tokens===receipt.reply_len &&
    u.total_tokens===counts.total && u.completion_tokens_details?.reasoning_tokens===counts.hidden_reasoning &&
    u.prompt_tokens_details?.cached_tokens===counts.cached;
}
export async function initPinned(read,profilePin,temperature) {
  const files=Object.fromEntries(await Promise.all(NAMES.map(async n=>["profile/"+n,await read("profile/"+n)])));
  insist(await sha256(files["profile/profile.json"])===profilePin,"Wrong profile");
  const profile=json(files["profile/profile.json"]);
  insist(profile.fl2.toy===false&&profile.tokenizer.sha256==="7d2e3d8f7aec4b3f7d8ef32d819adae213474f27087c534d18b324c0fd59a658","Wrong model");
  insist(await sha256(files["profile/tokenizer.json"])===profile.tokenizer.sha256,"Tokenizer differs");
  const wasm=await read("../fl2/verifier.wasm");
  insist(await sha256(wasm)==="2a88fedf7e9b5e2b1673f7743252d650efecc8ec21594dfc9ee4f28cce496d1c","Verifier differs");
  const tools=start(wasm);
  await tools.ready;
  async function verify(record,bundle=null){
    const {asked,body,stream}=record;
    const input=utf8(body), sse=utf8(stream), r=readStream(sse),req=JSON.parse(body);
    insist(asked.profile_sha256===profilePin&&await sha256(input)===asked.request_sha256,"Changed request");
    insist(req.model===profile.served_model && req.messages.length===1&&req.messages[0].role==="user"&&req.stream===true&&req.temperature===temperature,"Unexpected request");
    insist(r.receipt.req_id===record.id && /^[a-f0-9]{32}$/.test(record.id),"Mismatched response");
    const consistent=sameStream(record,profile,r.receipt);
    const parts={...files,"record/asked.json":bytes(asked),"record/request.body":input,"record/stream.sse":sse,"bill.json":bytes(r.receipt.usage)};
    if(bundle){
      for(const [k,v] of Object.entries(bundle)){
        insist(/^bundle\/[a-z0-9_.\/-]+$/.test(k)&&!k.includes(".."),"Unexpected file");
        insist(typeof v==="string","Invalid file encoding");
        parts[k]=Uint8Array.fromBase64?Uint8Array.fromBase64(v):Uint8Array.from(atob(v),c=>c.charCodeAt(0));
      }
      const b=json(parts["bundle/bundle.json"]);
      insist(b.v===1&&b.req_id===record.id&&canonical(json(parts["bundle/stage1.json"]))===canonical(r.receipt),"Wrong bundle");
      for(const [k,h] of Object.entries(b.files))insist(await sha256(parts["bundle/"+k])===h,"Changed file "+k);
    }else parts["bundle/bundle.json"]=bytes({files:{}});
    const result=await check(parts,tools);
    if(!consistent){
      Object.assign(result.steps.find(x=>x.id==="bill"),{status:"failed",says:"The streamed usage or response metadata differs from the signed record."});
      result.verdict="REJECTED";
    }
    if(!bundle){
      const steps=result.steps.slice(0,5);
      return {steps,verdict:steps.every(x=>x.status==="passed")?"SIGNED":steps.some(x=>x.status==="failed")?"REJECTED":"FAULT_OR_UNSETTLED"};
    }
    return {steps:result.steps,verdict:result.verdict,score:json(parts["bundle/bundle.json"]).score};
  }
  return {profile,files,verify};
}
