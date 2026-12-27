import {PIN} from "./evidence.mjs";
const el=id=>document.getElementById(id);
const show=(id,text)=>el(id).textContent=text;
const statuses={alert:"Mismatch · alert",review:"Mismatch · review",exact:"Exact body",unresolved:"Unresolved",skip:"Not sampled"};
const cohort={digit:"Digit edit",suffix:"3B continuation",signed:"Signed control",sampled:"5% sample",all:"Full sample",short:"Short budget"};
const byKind=r=>r.verdict==="MISMATCH"?(r.alert?"alert":"review"):r.verdict==="NOT_SAMPLED"?"skip":r.verdict.toLowerCase();
const quote=s=>JSON.stringify(s);
let thread,results,labels;
show("pin",PIN);
show("state","Ready to check the recorded trial.");
el("run").disabled=false;
const select=el("response");
function choose(){
  const r=results[Number(select.value)], status=byKind(r);
  show("decision",statuses[status]);el("decision").dataset.kind=status;
  show("receipt",r.id);show("prompt",r.prompt);
  show("answer",r.text.trim()||"No visible text.");
  const pair=r.probed_index!==undefined;
  el("split").hidden=!pair;
  if(pair){
    show("pos","Shared prefix ending at body offset "+r.probed_index+" · zero-based");
    show("prefix",(r.probed_index>15?"…":"")+(r.context||"∅"));
    show("served",quote(r.delivered_piece));
    show("reference",quote(r.reference_piece));
    show("alternative",r.G===0?"Committed choice":"Unconfirmed candidate");
  }
  const notes={
    alert:"A different token is certified on this exact prefix. The delivered bound reached the alert threshold.",
    review:"A different token is certified. The delivered bound stayed below the alert threshold. Review possible numerical drift.",
    exact:"Every ordinary visible token is consistent with the committed greedy choices.",
    unresolved:r.reason==="positive-bound"?"A positive bound alone leaves consistency undecided.":"There is no ordinary answer body to check.",
    skip:"The stream signature passed. This call was outside the audit sample."
  };
  show("explain",notes[status]);
  const info=[cohort[labels[r.id][0]]+" (lab label)",r.hidden+" hidden tokens","finish "+r.finish];
  if(r.G!==undefined)info.push((pair?"alternative":"body")+" G = "+r.G);
  if(r.delivered_G!==undefined)info.push("delivered G = "+r.delivered_G);
  show("info",info.join("   ·   "));
}
function filter(){
  const value=el("filter").value;
  select.replaceChildren();
  results.forEach((r,i)=>{
    if(value!=="all"&&value!==byKind(r))return;
    const [arm]=labels[r.id];
    select.add(new Option(cohort[arm]+"  /  "+r.id.slice(0,6)+"  /  "+r.prompt.slice(0,60),String(i)));
  });
  if(select.length)choose();
}
function present(data){
  labels=data.labels;
  const rank=r=>{const [arm,i,w]=labels[r.id];return arm==="digit"&&i===42?-1:10000*Object.keys(statuses).indexOf(byKind(r))+100*w+i;};
  results=data.rows.sort((a,b)=>rank(a)-rank(b));
  const counts={};
  for(const r of results)counts[byKind(r)]=(counts[byKind(r)]||0)+1;
  el("numbers").replaceChildren();
  for(const [kind,name] of Object.entries(statuses)){
    const n=counts[kind]||0;
    const node=document.createElement("div"),t=document.createElement("b");
    t.textContent=n;node.append(t,name);el("numbers").append(node);
    el("filter").querySelector('[value="'+kind+'"]').disabled=!n;
  }
  el("filter").value="all";filter();
  el("outcome").hidden=false;
  show("state","Verified "+results.length+" signatures and all proof batches.");
  show("run","Verified locally ✓");thread.terminate();
  el("outcome").scrollIntoView({block:"start"});
}
function stop(msg){
  thread?.terminate();show("state","Verification stopped. No conclusions released.");
  show("error",String(msg).slice(0,350));el("run").disabled=false;
}
select.onchange=choose;el("filter").onchange=filter;
el("run").onclick=()=>{
  el("run").disabled=true;el("outcome").hidden=true;show("error","");show("state","Starting verifier…");
  try{
    thread=new Worker(new URL("./worker.mjs",import.meta.url),{type:"module"});
    thread.onerror=e=>stop(e.message||"Could not load the verifier. Check the connection or local files, then try Verify locally again.");
    thread.onmessage=({data})=>{
      if(data.ready)return thread.postMessage("verify");
      if(data.error)return stop(data.error);
      if(data.step)return show("state",data.step);
      try{present(data);}catch(error){stop(error);}
    };
  }catch(error){stop(error);}
};
if(location.hash==="#verify")el("run").click();
