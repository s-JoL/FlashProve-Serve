import {readFileSync} from "node:fs";
import {fileURLToPath} from "node:url";
import assert from "node:assert/strict";
import {fromDisk} from "../segments/load.mjs";
import {startReplay,customer,evaluation,controls} from "./check.mjs";
import {Unsettled} from "../js/check.mjs";

const load=fromDisk(fileURLToPath(new URL("../live/records/",import.meta.url)));
const say=message=>process.stderr.write(message+"\n");
try {
  const [mode="all",file,choice,pinned]=process.argv.slice(2);
  assert.ok(["all","test","capture","pin","evaluator"].includes(mode),"Use all, test, evaluator, pin FILE or capture FILE ID DIGEST");
  let capture;
  if (mode==="capture" || mode==="pin") {
    capture=JSON.parse(readFileSync(file,"utf8"));
    const records=JSON.parse(new TextDecoder().decode(await load("proof/records.json")));
    assert.deepEqual(Object.keys(capture).sort(),(mode==="pin"?evaluation:[...evaluation,...customer]).map(([id])=>id).sort());
    for (const [id,rec] of Object.entries(capture)) {
      assert.deepEqual(rec.request,JSON.parse(records[id].body),"Different request for "+id);
      assert.equal(rec.stream,records[id].stream,"Different response stream for "+id);
    }
    say("SDK capture matches the selected archived exchanges.");
  }
  const {anchor,digest,audit}=await startReplay(load,say,mode==="pin"||mode==="evaluator");
  say("Evaluator report SHA-256 "+digest);
  if (mode==="capture") assert.equal(pinned,digest,"Different evaluator report");
  const ids=(mode==="pin"||mode==="evaluator")?[]:choice && choice!=="all"?[choice]:customer.map(([id])=>id);
  const results=[];
  for (const id of ids) results.push(await audit(id,"normal",digest));
  if (mode==="test") {
    assert.deepEqual(results.map(r=>[r.verdict,r.task_pass]),[
      ["MISMATCH",false],["EXACT",true],["EXACT",false],["UNRESOLVED",false]]);
    assert.equal(results[0].reference,"7");
    assert.equal(results[0].delivered,"8");
    assert.equal(anchor.tasks.filter(t=>t.pass).length,3);
    await assert.rejects(audit(evaluation[0][0]),/Unknown check/);
    await assert.rejects(audit(ids[0],"normal","0".repeat(64)),/report changed/);
    const expected=[/different profile/,/token total/,/Missing HiddenZK/,/hidden proof is rejected/i];
    for (const mode of controls.slice(1)) {
      await assert.rejects(audit(ids[0],mode),err=>{
        say(mode+" → "+err.message);
        return (err instanceof Unsettled)===(mode==="missing") && expected.shift().test(err.message);
      });
    }
    assert.deepEqual(await audit(ids[0]),results[0]);
    say("All control checks passed.");
  }
  process.stdout.write(mode==="evaluator"?JSON.stringify(anchor):JSON.stringify({anchor,digest,results},null,2)+"\n",()=>process.exit(0));
} catch (e) {console.error(e.stack);process.exit(1);}
