// Exercise client behavior on altered inputs. A control passes only when verification refuses the package.
import {verify,groupClaims} from "./verify.mjs";
import {fromDisk} from "../segments/load.mjs";
import {fileURLToPath} from "node:url";
import assert from "node:assert/strict";
const load=fromDisk(fileURLToPath(new URL("./records/",import.meta.url)));
const encode=x=>new TextEncoder().encode(JSON.stringify(x));
const decode=x=>JSON.parse(new TextDecoder().decode(x));
const path="batch-0/views.json";
try {
  const ok=await verify(load);
  assert.equal(ok.length,256);
  const views=decode(await load("proof/"+path));
  const groups=groupClaims(views);
  const [ref,delivered]=groups.find(([a,b])=>b);
  for(const bad of [[ref],[delivered,ref],[ref,{...delivered,choice:[ref.choice[0]+1,null]}],[ref,{...delivered,id:""}],[ref,delivered,ref,delivered]]){
    assert.throws(()=>groupClaims(bad));
  }
  console.log("Five malformed pairs withheld");
  function edit(slot,change){
    const copy=structuredClone(views);
    change(copy.find(e=>e.number===slot.number));
    return ()=>encode(copy);
  }
  const cases=[
    ["changed stream","records.json",x=>x.slice(1)],
    ["omitted draw","selection.json",x=>encode(decode(x).slice(1))],
    ["different receipt",path,edit(ref,r=>r.id="0".repeat(32))],
    ["changed alternative",path,edit(ref,r=>r.choice[1]=(r.choice[1]+1)%128000)],
    ["different grade",path,edit(ref,r=>r.score[0]=r.score[0]?0:1)],
    ["modified alert evidence",path,edit(delivered,r=>r.score[0]=r.score[0]===2816?516:2816)],
    ["absent opening proof","batch-0/hidden.plonk",()=>null]
  ];
  for (const [name,target,change] of cases){
    let applied=false;
    await assert.rejects(verify(async p=>{
      const bytes=await load(p);
      if(p!=="proof/"+target)return bytes;
      applied=true;
      return change(bytes);
    }));
    assert(applied);
    console.log("No verdict for "+name);
  }
  process.exit(0);
}catch(error){console.error(error.stack);process.exit(1);}
