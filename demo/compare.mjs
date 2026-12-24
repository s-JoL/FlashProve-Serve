import {openCases,showCase} from "./verify.mjs";
const $=id=>document.getElementById(id);
const say=(id,value)=>$(id).textContent=value;
const label={passed:"Valid",failed:"Failed",skipped:"Skipped",unsettled:"Unresolved"};
const go=$("go");
function stop(e){
  go.disabled=true;go.textContent="Check incomplete";
  say("why",location.protocol==="file:"?"Run node demo/serve.mjs from the repository and open the printed URL.":e.message);
  document.body.dataset.state="error";
}
function showStep(id,step){
  const key=step.id==="signature"?"sig":step.id==="bill"?"bill":null;
  if(!key)return;
  const node=$(id+"-"+key);
  node.textContent=step.status==="passed"&&key==="bill"?"Matches":label[step.status];
  node.className=step.status==="passed"?"ok":step.status==="failed"?"fail":"";
}
function details(id,steps){
  const h=document.createElement("h2"),list=document.createElement("ol");
  h.textContent=id==="a"?"A · Original":"B · Signed test";
  for(const item of steps){
    const li=document.createElement("li");
    li.textContent=item.title+" · "+item.status+". "+item.says;
    list.append(li);
  }
  $("steps").append(h,list);
}
async function run(c){
  document.body.dataset.state="running";
  go.disabled=true;
  $("steps").replaceChildren();
  for(const id of ["a","b"]){
    $(id).className="";
    for(const k of ["sig","bill","result"]){
      $(id+"-"+k).className="";
      say(id+"-"+k,"Waiting");
    }
  }
  const results=[];
  for(const [id,mode] of [["a","original"],["b","one_more"]]){
    go.textContent="Checking "+id.toUpperCase()+"…";
    say("why",id==="a"?"Your device is verifying the original response and the two proofs.":"Checking the second signature and the same proof against the new count.");
    say(id+"-result","Checking…");
    const r=await c.verify(mode,step=>showStep(id,step));
    results.push(r);
    for(const step of r.steps)showStep(id,step);
    details(id,r.steps);
    const v=r.verdict;
    $(id).className=v==="VERIFIED"?"pass":v==="REJECTED"?"fail":"";
    say(id+"-result",v==="VERIFIED"?"Verified":v==="REJECTED"?"Rejected":"Unresolved");
  }
  const [a,b]=results;
  const matches=a.verdict==="VERIFIED" && b.verdict==="REJECTED" &&
    b.steps.filter(s=>["signature","bill"].includes(s.id)).every(s=>s.status==="passed") &&
    b.steps.some(s=>s.id==="scalar"&&s.status==="failed");
  go.disabled=false;go.textContent="Verify again";
  say("why",matches?"Both signatures are valid. The proof supports 447. Its score is invalid for the length claimed by the second receipt.":"The expected comparison did not complete. Inspect the individual checks below.");
  document.body.dataset.state=matches?"compared":"unexpected";
}
try{
  const api=await openCases(async name=>{
    const r=await fetch(name,{credentials:"omit"});
    if(!r.ok)throw Error("Missing file "+name);
    return new Uint8Array(await r.arrayBuffer());
  });
  const c=await api.prepare(api.list.findIndex(m=>m.group==="long"));
  const copy=showCase(c,"one_more");
  if(c.orig.receipt.usage.hidden_reasoning!==447 || copy.receipt.usage.hidden_reasoning!==448 ||
    copy.text!==c.orig.text || copy.receipt.req_id!==c.orig.receipt.req_id)throw Error("Wrong pair of receipts");
  say("question",c.orig.request.messages[0].content);
  say("answer",c.orig.text);
  say("pin","Request "+c.meta.id+"\nProfile SHA-256 "+c.meta.pin);
  go.disabled=false;go.textContent="Verify both receipts";
  go.onclick=()=>run(c).catch(stop);
  say("why","The visible answer stays the same. Both verifiers run locally on your CPU.");
  document.body.dataset.state="ready";
}catch(e){stop(e)}
