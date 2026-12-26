const el=id=>document.getElementById(id);
const write=(id,value)=>el(id).textContent=value;
let session,report,selected=0,thread;
const preview=[
  ["877ae415","3 plus 4 equals 8."],["625a06b0","3 plus 4 equals 7."],
  ["95d66fa7","WORD CLOUD IN UPPERCASE"],["a0a34ea2","五加三等于8。"]
];
function draw(choices) {
  el("choices").replaceChildren(...choices.map(([id,text],i)=>{
    const button=document.createElement("button"), code=document.createElement("code");
    code.textContent=id;
    button.className="choice";
    button.setAttribute("aria-pressed",i===selected);
    button.append(code,document.createTextNode(text));
    button.onclick=()=>{
      selected=i; clear();
      for (const b of el("choices").children) b.setAttribute("aria-pressed",b===button);
      write("status","Ready to check receipt "+id+".");
    };
    return button;
  }));
}
function clear(){
  el("result").hidden=true;
  write("error","");
  report=null;
}
function busy(on) {
  document.body.classList.toggle("busy",on);
  el("pin").disabled=on||Boolean(session);
  el("audit").disabled=el("mode").disabled=on||!session;
  for (const b of el("choices").children) b.disabled=on||!session;
}
function display(result) {
  report={anchor:session.anchor,digest:session.digest,results:[result]};
  const mismatch=result.verdict==="MISMATCH", exact=result.verdict==="EXACT";
  write("headline",mismatch?"Different token at offset "+result.offset:exact?"Visible answer matches":"The evidence leaves this open");
  write("same","Same commitment");
  write("finding",mismatch?"Mismatch":exact?"Exact visible body":"Unresolved");
  write("grade",result.task_pass?"Pass":"Fail");
  write("explain",(mismatch?
    "The provider signed “"+result.delivered+"”. On this request’s own prefix, the reference chose “"+result.reference+"”. The lab edited this reply before signing. The proof checks tokens, not arithmetic.":
    exact?"Every ordinary visible token matches the greedy reference. "+(result.task_pass?"The answer also meets the task rule.":"The model followed its reference exactly but failed the task."):
    "A positive bound (G = "+result.G+") cannot settle exact agreement. The task required digits only.")+
    " Expected text after trimming: “"+result.expected+"”.");
  write("raw",JSON.stringify(report,null,2));
  el("result").dataset.state=result.verdict;
  el("result").hidden=false;
  write("status","Receipt "+result.id.slice(0,8)+" checked against evaluation "+session.digest.slice(0,12)+"…");
  el("result").scrollIntoView({block:"nearest"});
}
function fail(kind,message) {
  clear();busy(false);
  write("status",kind+" · No model verdict for this check.");
  write("error",message);
  el("error").scrollIntoView({block:"nearest"});
}
function begin(){
  busy(true);clear();write("status","Starting the evaluator…");
  try{
    thread=new Worker(new URL("./worker.mjs",import.meta.url),{type:"module"});
    thread.onerror=e=>{thread.terminate();fail("Stopped",e.message||"Worker unavailable. Reset to retry.");};
    thread.onmessage=({data})=>{
      if(data.ready)return thread.postMessage({pin:true});
      if(data.step)return write("status",data.step);
      if(data.error)return fail(data.kind,data.error);
      if(data.anchor){
        session=data;
        const score=data.anchor.tasks.filter(t=>t.pass).length;
        write("score",score+" / 3 task checks passed");
        write("weights",data.anchor.identity.weights);
        write("pin","✓  Evaluation pinned");
        write("status","Signatures checked. Choose a reply, then check it against the pinned profile.");
        draw(data.orders.map(o=>[o.id.slice(0,8),o.text]));
        busy(false);
        if (matchMedia("(max-width:750px)").matches) document.querySelector(".customer").scrollIntoView();
      } else {busy(false);display(data.result);}
    };
  }catch(e){fail("Stopped",e.message);}
}
el("pin").onclick=begin;
el("audit").onclick=()=>{
  clear();busy(true);write("status","Checking profile and proof…");
  thread.postMessage({id:session.orders[selected].id,mode:el("mode").value,digest:session.digest});
};
el("mode").onchange=()=>{clear();write("status","Ready to check the selected evidence.");};
el("save").onclick=()=>{
  if(!report)return;
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:"application/json"}));
  a.download="flashprove-"+report.results[0].id.slice(0,8)+".json";
  a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
};
el("reset").onclick=()=>{
  thread?.terminate();session=null;selected=0;clear();
  el("mode").value="normal";draw(preview);busy(false);
  write("weights","Waiting for verification");write("score","Expected values");
  write("pin","Verify evaluation");write("status","Start with the evaluation. All checks run on this device.");
};
el("reset").click();
if(location.protocol!=="file:")el("loading")?.remove();
