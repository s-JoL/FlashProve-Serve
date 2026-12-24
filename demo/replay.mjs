// Node 24+. This verifier never connects to a provider.
import {readFile} from "node:fs/promises";
import assert from "node:assert/strict";
import {sha256} from "./js/check.mjs";
import {openCases,showCase,pinFor} from "./verify.mjs";
const read=name=>readFile(new URL(name,import.meta.url));
async function main(){
  const args=process.argv.slice(2);
  const value=name=>args.includes(name)?args[args.indexOf(name)+1]:undefined;
  const {prepare,list,chat}=await openCases(read);
  const index=value("--case")==="long"?list.findIndex(x=>x.group==="long"):Number(value("--case")??1)-1;
  assert(Number.isInteger(index)&&index>=0&&(index<6||list[index]?.group==="long"),"--case must be 1 through 6 or long");
  if(!args.includes("--chat")&&args.includes("--pin"))assert.equal(value("--pin"),pinFor(index,list[index]?.group),"Wrong trusted profile digest");

  if(args.includes("--all")){
    for(const line of (await read("SHA256SUMS")).toString().trim().split("\n")){
      const [h,path]=line.split("  ");
      assert.equal(await sha256(await read(path)),h,path);
    }
  }
  const group=value("--chat");
  if(group)assert(["dialog","history"].includes(group),"Expected dialog or history");
  if(group||args.includes("--all")){
    for(const key of group?[group]:["dialog","history"].filter(g=>list.some(x=>x.group===g))){
      const turns=await chat(key);
      if(args.includes("--pin"))assert.equal(value("--pin"),turns[0].meta.pin,"Wrong chat pin");
      for(const [i,c] of turns.entries()){
        const r=await c.verify();
        console.log(key,i+1,r.verdict,c.orig.bill.total,"tokens",r.shared,"shared");
        if(!["VERIFIED","RETROSPECTIVE_MATCH"].includes(r.verdict))console.log(r.steps.filter(s=>s.status!=="passed"));
        assert.equal(r.verdict,key==="dialog"?"VERIFIED":"RETROSPECTIVE_MATCH");
      }
      const altered=await turns.at(-1).verify("history");
      assert.equal(altered.verdict,"REJECTED");
      assert.equal(altered.steps.find(s=>s.id==="request").status,"failed");
      console.log("Changed history",altered.verdict);
    }
    if(group)return;
  }
  const single=list.flatMap((x,i)=>!x.group||x.group==="long"?[i]:[]);
  for(const i of args.includes("--all")?single:[index]){
    const c=await prepare(i);
    console.log("Case",c.meta.group??i+1,c.meta.id,c.meta.pin);
    console.log(c.orig.request.messages[0].content.slice(0,160),JSON.stringify(c.orig.text));
    for(const mode of ["original",...(c.meta.group==="long"?["one_more","move_one","system"]:[]),...(i===0||args.includes("--controls")?["usage","missing",...(i===5?[]:["answer"])]:[])]){
      const report=await c.verify(mode);
      const fail=report.steps.filter(s=>!["passed","skipped"].includes(s.status)).map(s=>s.id);
      console.log(mode,report.verdict,Math.round(report.ms)+" ms",fail.join(" "));
      if(mode==="original"||report.verdict==="FAULT_OR_UNSETTLED"&&mode!=="missing")
        for(const s of report.steps)console.log(" ",s.id,s.status,s.says);
      assert.equal(report.verdict,mode==="original"?"VERIFIED":mode==="missing"?"FAULT_OR_UNSETTLED":"REJECTED");
      assert.deepEqual(fail,{original:[],missing:["proof"],answer:["tokens"],usage:["bill"],one_more:["scalar"],move_one:["tokens"],system:["commitments","statement"]}[mode]);
      assert(report.steps.find(x=>x.id==="signature").status==="passed");
      if(mode==="original"){
        assert.equal(report.digest,c.bundle.digests[c.bundle.index]);
        console.log("Whole-reply score",c.bundle.score,"Counts",report.counts);
      }
      if(mode==="answer"&&i===0)assert(showCase(c,mode).text.trimStart().startsWith("553"));
    }
  }
}
main().then(()=>process.exit(0)).catch(e=>{console.error(e);process.exit(1)});
