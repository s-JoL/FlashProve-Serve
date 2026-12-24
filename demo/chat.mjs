import {openCases,showCase} from "./verify.mjs";
const $=id=>document.getElementById(id);
const node=(tag,text,cls)=>{
  const n=document.createElement(tag);
  if(text)n.textContent=text;
  if(cls)n.className=cls;
  return n;
};
const set=(id,text)=>$(id).textContent=text;
function lock(busy){for(const id of ["go","change","pick"])$(id).disabled=busy}
function state(code,title,detail){
  document.body.dataset.state=code;
  set("state",title);set("reason",detail);
}
function fatal(e){
  lock(true);state("FAULT_OR_UNSETTLED","Unable to verify",e.message);
}
let api,items,late;
function row(c,i,word,cls){
  const line=node("div","","row check");
  line.append(node("span","#"+(i+1)),node("span",String(c.orig.bill.total)),node("span",String(c.meta.shared)),node("span",word,"result "+cls));
  $("checks").children[i]?.remove();
  $("checks").insertBefore(line,$("checks").children[i]||null);
}
function reset(changed){
  $("turns").replaceChildren();$("checks").replaceChildren();$("trail").replaceChildren();set("time","");
  items.forEach((c,i)=>{
    const u=c.orig.bill;
    const ask=c.orig.request.messages.at(-1).content;
    const d=node("details"),s=node("summary");
    s.append(node("small","0"+(i+1)),node("span",ask.includes("</document>")?ask.split("</document>").at(-1).trim():ask.length>112?ask.slice(0,105)+"…":ask));
    d.open=changed?i===3:i===0;
    d.append(s);
    if(ask.length>112)d.append(node("p",ask,"lengthy"));
    if(changed&&i===3){
      const changedText=showCase(c,"history").request.messages[0].content;
      const p=node("p","Turn 1 in this request now ends with ");
      p.append(node("mark","…"+changedText.slice(-46)));d.append(p);
    }
    d.append(node("p",c.orig.text.trim()||"No visible answer."),
      node("small",u.prompt_public+" prompt · "+u.hidden_system+" system · "+u.hidden_reasoning+" reasoning · "+u.visible+" reply"));
    $("turns").append(d);row(c,i,"—","");
  });
  set("go",changed?"Restore & verify all four":"Verify all four turns");
}
async function choose(){
  lock(true);
  const group=$("pick").value;
  late=group==="history";
  set("topic",late?"A broken temperature sensor":"Four long-context turns");
  set("note",late?"Retrospective check only. The model key was added after the conversation. The original profile alone cannot settle an audit. The longest turn has 844 tokens.":"The 8K model key and nested proof program were pinned before the first message. These four calls are a separate experiment.");
  $("note").dataset.pin=late?"late":"early";
  set("fine",late?"The final answer gives the wrong shipping time. Replaying a proof checks consistency, including those wrong words.":"Turn 3 leaves out what the customer must keep. Save the request, original stream, receipt and profile. The context limit applies per turn.");
  state("loading","Loading evidence","Reading the four recorded streams and shared proof.");
  $("turns").replaceChildren();$("checks").replaceChildren();$("trail").replaceChildren();set("time","");set("identity","");
  try{
    items=await api.chat(group);reset(false);
    set("identity","Profile SHA-256  "+items[0].meta.pin+"\n"+(late?"External key file SHA-256  "+items[0].meta.files["external.json"]+"\n":"")+
      "One FL2 proof  "+items[0].inputs["bundle/fl2/proof"].length.toLocaleString("en")+" bytes · One HiddenZK proof  "+items[0].inputs["bundle/hidden.plonk"].length+" bytes");
    state("ready","Ready to verify","Each request includes the previous messages. Try changing a single character in the last request’s history.");
    lock(false);
  }catch(e){fatal(e)}
}
async function run(change){
  lock(true);reset(change);
  const started=performance.now();
  const results=[];
  try{
    for(const [i,c] of items.entries()){
      const edit=change&&i===3;
      state("running","Checking turn "+(i+1)+" of 4",edit?"The client copy of turn 1 has one extra character in the last request.":"Checking the receipt, token counts and both proofs on this device.");
      row(c,i,"Running","");
      const r=await c.verify(edit?"history":"original");
      results.push(r);
      const ok=r.verdict===(late?"RETROSPECTIVE_MATCH":"VERIFIED");
      row(c,i,ok?(late?"Match":"Pass"):r.verdict==="REJECTED"?"Mismatch":"Unsettled",ok?"passed":"failed");
      const event=node("div","");
      const s=c.meta.score;
      event.append(node("b","Turn "+(i+1)+" · "+r.verdict),node("p",c.meta.id+" · Recorded score "+(s.exact?"exact":"approximate")+" ["+c.bundle.score.join(", ")+"]"));
      for(const step of r.steps)event.append(node("p",step.status+" · "+step.title+" · "+step.says));
      $("trail").append(event);
    }
    set("time",((performance.now()-started)/1000).toFixed(2)+" s");
    const total=items.reduce((n,c)=>n+c.orig.bill.total,0).toLocaleString("en");
    if(results.some(r=>r.verdict==="REJECTED")){
      state("REJECTED","Rejected",change?"Turn 4 no longer contains the history that was signed. The original receipt still has a valid signature.":"At least one turn was rejected. Inspect the evidence below.");
    }else if(!results.every(r=>r.verdict===(late?"RETROSPECTIVE_MATCH":"VERIFIED"))){
      state("FAULT_OR_UNSETTLED","Unsettled","At least one turn is missing a required check.");
    }else if(late){
      state("RETROSPECTIVE_MATCH","Retrospective match","All "+total+" tokens across four turns match under the later key. The original audit remains unsettled.");
    }else{
      state("VERIFIED","4 turns verified",total+" tokens summed over four turns. The model score applies separately to each complete reply.");
    }
    lock(false);
  }catch(e){fatal(e)}
}
$("go").onclick=()=>run(false);$("change").onclick=()=>run(true);$("pick").onchange=choose;
try{
  api=await openCases(async name=>{
    const r=await fetch(name,{credentials:"omit"});
    if(!r.ok)throw Error("Missing file "+name);
    return new Uint8Array(await r.arrayBuffer());
  });
  for(const [group,label] of [["dialog","Long history · pinned"],["history","Sensor · later key"]]){
    if(api.list.some(x=>x.group===group)){
      const opt=node("option",label);opt.value=group;$("pick").append(opt);if(location.hash==="#"+group)opt.selected=true;
    }
  }
  await choose();
}catch(e){fatal(e)}
