// Fixed greedy, single-turn research fixtures. Both CLI and site use the same inputs and WASM.
import {check,readStream,sha256,must} from './check.mjs';
import {utf8,hex,join,unhex} from './wire.mjs';
import {start} from './verifiers.mjs';

const pins = {
  'data/pairs8b.json':'867f4f69837699ffa3b1c36623079d3efabe0ea7ed3afdbedda919ca81c66036',
  'data/pieces.json':'7dd4d8cf59eafecda3404234d1cb89d286a6ae3c432cb3634e2252c6f1ccfe44',
  'proofs/profile/profile.json':'5721273a5b9119692d363501f55c7616f277e0c44ae374f96a5fa5bd93168214'
};
const parse = b => JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(b));
async function pinned(read,path){
  const b=await read(path);
  must(await sha256(b)===pins[path],'Unexpected '+path);
  return parse(b);
}
export const cases = read => pinned(read,'data/pairs8b.json');
export const limit = n => 64*(n+128); // grade 5 ceiling for these reply lengths
export function grade(G,n){
  for (let a=1;a<=5;a++) if(G<=4*Math.min(704*n,(n+128)*2**(a-1))) return a;
  return 6;
}
export async function makeVerifier(read){
  const [tasks,pieces,profile,wasm]=await Promise.all([cases(read),pinned(read,'data/pieces.json'),
    pinned(read,'proofs/profile/profile.json'),read('fl2/nested.wasm')]);
  const keyFiles=['profile.json',...['guard','ranges','proof'].flatMap(k=>
    (k==='proof'?['seal','thin']:['bound','seal','thin']).map(s=>'kit/'+k+'.'+s))];
  const inputs={};
  await Promise.all(keyFiles.map(async path=>inputs['profile/'+path]=await read('proofs/profile/'+path)));
  must(await sha256(inputs['profile/profile.json'])===pins['proofs/profile/profile.json'],'Profile changed');
  const verifiers=start(wasm);
  await verifiers.ready;
  const tokenByBytes=new Map(Object.entries(pieces).map(([id,b])=>[b,Number(id)]));
  function rebuild(frames,text){
    const bytes=utf8(text);
    let at=0;
    const tokens=frames.map(n=>{
      must(Number.isSafeInteger(n) && n!==0,'Invalid frame');
      if(n<0){
        const id=-1-n;
        must(profile.forbidden_sys.includes(id),'Unexpected control token');
        return id;
      }
      const token=tokenByBytes.get(hex(bytes.subarray(at,at+n)));
      at+=n;
      must(token!==undefined,'Unknown token bytes');
      return token;
    });
    must(at===bytes.length,'Frame length mismatch');
    return tokens;
  }
  return async (task,arm,progress=()=>{},{omitHidden=false}={})=>{
    const sample=tasks[task]?.[arm];
    must(['reference','quantized','substitute'].includes(arm) && /^T(0[1-9]|10)$/.test(task) && sample,'Unknown fixture');
    const base='proofs/'+arm+'/'+task+'/';
    const data={...inputs};
    await Promise.all(['asked.json','request.body','stream.sse','bundle.json'].map(async name=>{
      data[(name==='bundle.json'?'bundle/':'record/')+name]=await read(base+name);
    }));
    const bundle=parse(data['bundle/bundle.json']), asked=parse(data['record/asked.json']);
    const {text,receipt}=readStream(data['record/stream.sse']);
    const request=parse(data['record/request.body']);
    must(receipt.req_id===sample.id && receipt.model===profile.id && text===sample.text,'Different archived reply');
    must(receipt.temperature===0 && request.temperature===0 && receipt.finish_reason==='stop','Only greedy natural stops are supported');
    const prompt=asked.public_prompt;
    must(prompt[0]===128000 && prompt[1]===128011 && String(prompt.slice(-3))==='128012,128013,198','Unexpected chat template');
    const promptBytes=join(...prompt.slice(2,-3).map(id=>unhex(pieces[id])));
    must(hex(promptBytes)===hex(utf8(tasks[task].prompt)) && request.messages[0].content===tasks[task].prompt,'Wrong prompt');
    data['bill.json']=utf8(JSON.stringify(receipt.usage));
    const names=['fl2/layout','fl2/proof','hidden.plonk','fl2/keep/weights.proof','fl2/keep/weights.names','fl2/keep/safeguard.proof','fl2/keep/safeguard.names'];
    await Promise.all(names.map(async name=>{
      // The negative example omits exactly one input. The same verifier still
      // runs every check, including the FlashProve 2 batch and setup checks.
      if(omitHidden && name==='hidden.plonk') return;
      const id=bundle.files[name];
      must(/^[a-f0-9]{64}$/.test(id),'Bad object ID');
      data['bundle/'+name]=await read('proofs/objects/'+id);
    }));
    const result=await check(data,verifiers,{rebuild,onStep:progress});
    if(result.verdict!=='VERIFIED'){
      const problems=result.steps.filter(x=>['failed','unsettled'].includes(x.status));
      const why=Error(problems.map(x=>x.id+' '+x.says).join(', '));
      why.verdict=result.verdict;
      why.steps=result.steps;
      throw why;
    }
    must(!omitHidden,'Unexpected acceptance without the hidden proof');
    const [G]=result.record.score, n=result.record.reply_len, a=grade(G,n);
    must(n===sample.n && G===sample.G && a===sample.grade,'Verified score differs from published result');
    return {task,arm,G,n,grade:a,over:a===6,limit:limit(n),passed:sample.passed,id:sample.id,counts:result.counts,
      proofBytes:data["bundle/hidden.plonk"].length,shared:bundle.digests.length};
  };
}
