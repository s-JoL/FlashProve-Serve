// Functional controls for the synthetic Chrome example. Never modifies the source file.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {init} from "./verify.mjs";
import {sha256} from "../js/check.mjs";
import {utf8} from "../js/wire.mjs";

try {
  const base=new URL("./",import.meta.url);
  const {verify}=await init(async p=>new Uint8Array(await readFile(new URL(p,base))));
  const {record,bundle}=JSON.parse(await readFile(process.argv[2],"utf8"));
  const signed=await verify(record);
  assert.equal(signed.verdict,"SIGNED");
  assert.equal(signed.steps.length,5);
  const changed=structuredClone(record);
  changed.body=changed.body.replace("after 41","after 40");
  assert.notEqual(changed.body,record.body);
  changed.asked.request_sha256=await sha256(utf8(changed.body));
  const wrong=await verify(changed);
  assert.equal(wrong.verdict,"REJECTED");
  assert.equal(wrong.steps.find(x=>x.id==="request").status,"failed");
  const stream=record.stream.replace('"content":"42"','"content":"43"');
  assert.notEqual(stream,record.stream);
  const edited=await verify({...record,stream});
  assert.equal(edited.verdict,"REJECTED");
  assert.equal(edited.steps.find(x=>x.id==="tokens").status,"failed");
  const count=record.stream.replace('"hidden_reasoning":271','"hidden_reasoning":272');
  assert.notEqual(count,record.stream);
  const over=await verify({...record,stream:count});
  assert.equal(over.verdict,"REJECTED");
  assert.equal(over.steps.find(x=>x.id==="bill").status,"failed");
  const both=record.stream.replaceAll('"hidden_reasoning":271','"hidden_reasoning":272');
  const forged=await verify({...record,stream:both});
  assert.equal(forged.steps.find(x=>x.id==="signature").status,"failed");
  const total=record.stream.replace('"total_tokens":320','"total_tokens":321');
  assert.equal((await verify({...record,stream:total})).verdict,"REJECTED");
  console.log("Signed receipt OK. Changed question, visible answer, and hidden count each rejected.");
  if(bundle){
    const verified=await verify(record,bundle);
    assert.equal(verified.verdict,"VERIFIED");
    assert.equal(verified.steps.length,10);
    const partial={...bundle};
    delete partial["bundle/hidden.plonk"];
    await assert.rejects(verify(record,partial));
    console.log("Full proof OK.",verified.score,"Missing proof cannot verify.");
  }
  process.exit(0);
} catch(e){console.error(e.stack.slice(0,360));process.exit(1)}
