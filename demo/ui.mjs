import {openCases,showCase} from "./verify.mjs";
import {STEPS} from "./js/check.mjs";
const $=id=>document.getElementById(id);
function node(tag,text,cls){
  const n=document.createElement(tag); n.textContent=text;
  if(cls)n.className=cls; return n;
}
const groups=[
  ["Signature & request",["signature","request"]],
  ["Response & token counts",["tokens","commitments","bill"]],
  ["FlashProve 2 · model & batch",["model","batch"]],
  ["HiddenZK · binding & proof",["scalar","statement","proof"]]
];
const signedTests={
  one_more:"The operator signed for 448 instead of 447. The proof score is invalid for the claimed length.",
  move_one:"The signed receipt shifts one private token into the reply. Only 54 visible tokens can be reconstructed.",
  system:"The signature passes, but the system commitment differs from the profile and the original proof statement."
};
const edits={answer:"answer",usageEdit:"usage",missing:"missing",over:"one_more",move:"move_one",sys:"system"};
let api,c,mode="original",index=0;
const set=(id,text)=>$(id).textContent=text;
function lock(busy){
  for(const id of ["pick","go",...Object.keys(edits)])$(id).disabled=busy;
}
function state(status,title,reason){
  document.body.dataset.state=status; set("state",title);set("reason",reason);
}
function display(){
  const view=showCase(c,mode);
  document.body.dataset.mode=mode;
  for(const [id,name] of Object.entries(edits))$(id).setAttribute("aria-pressed",String(name===mode));
  set("go",mode==="original"?"Verify locally":"Restore & verify original");
  set("sample",c.meta.sample?"Call #"+c.meta.sample:c.meta.group==="long"?"Long input":"Length limit");
  const prompt=view.request.messages[0].content;
  const long=c.meta.group==="long";
  $("doc").hidden=!long;
  $("signed").hidden=!long;
  $("sample").textContent=long?(signedTests[mode]?"Signed test":"7,791 tokens"):$("sample").textContent;
  $("doc").open=false;
  set("context",long?prompt:"");
  set("prompt",long?prompt.split("</document>").at(-1).trim():prompt);
  set("copy",mode==="answer"?"Edited copy":"");
  const text=view.text.trim();
  set("reply",text||"No visible text. The reply hit its token limit during private reasoning.");
  if(index===0){
    const value=mode==="answer"?"553":"552";
    if(text.startsWith(value))$("reply").replaceChildren(node("mark",value),text.slice(3));
  }else if(mode==="answer"){
    const original=c.orig.text.trim();
    const at=text.split("").findIndex((v,i)=>original[i]!==v);
    if(at>=0)$("reply").replaceChildren(text.slice(0,at),node("mark",text[at]),text.slice(at+1));
  }
  $("answer").hidden=!text;
  set("answer",index===0?"552 → 553":"Edit answer");
  set("billing",mode==="usage"?"Edited bill":signedTests[mode]?"Signed test usage":"Reported usage");
  set("total",view.bill.total+" tokens");
  $("usage").replaceChildren();$("bar").replaceChildren();
  for(const [key,name,color] of [
    ["prompt_public","Prompt","#4371ed"],["visible","Reply","#51afac"],
    ["hidden_system","System","#43516a"],["hidden_reasoning","Reasoning","#92a3be"]]){
    const bar=node("div",""); bar.style.background=color; bar.style.flex=String(view.bill[key]);
    if(view.bill[key])$("bar").append(bar);
    const row=node("div","","row");
    const item=node("span",name),dot=node("i","");dot.style.background=color;item.prepend(dot);
    row.append(item,node("b",view.bill[key],view.bill[key]!==c.orig.bill[key]?"changed":""));
    $("usage").append(row);
  }
  set("identity",[
    "Request  "+c.meta.id,
    "Profile SHA-256  "+c.meta.pin,
    "FL2  "+c.inputs["bundle/fl2/proof"].length.toLocaleString("en")+" bytes   ·   HiddenZK  "+
        (mode==="missing"?"removed":c.inputs["bundle/hidden.plonk"].length+" bytes"),
    "Recorded whole-reply score [G, K, E]  "+JSON.stringify(c.bundle.score),
    "Reply counts include control tokens. Both the system prompt and reasoning are private."
  ].join("\n"));
}
function progress(steps,waiting){
  const seen=new Map(steps.map(s=>[s.id,s]));
  $("checks").replaceChildren();
  for(const [title,ids] of groups){
    const row=node("div","","row check");
    const statuses=ids.map(id=>seen.get(id)?.status);
    const status=["failed","unsettled","skipped"].find(s=>statuses.includes(s))||
      (statuses.every(s=>s==="passed")?"passed":waiting?"running":"ready");
    row.append(node("span",title),node("span",({failed:"Mismatch",passed:"✓ Pass",unsettled:"Missing",skipped:"Partial",ready:"—",running:"Checking…"})[status],"result "+status));
    $("checks").append(row);
  }
  $("trail").replaceChildren();
  for(const [id,title] of STEPS){
    const s=seen.get(id);
    if(!s)continue;
    const row=node("div","");
    row.append(node("b",title),node("span","   ·   "+s.status+"   "+Math.round(s.ms)+" ms","result "+s.status),node("p",s.says));
    $("trail").append(row);
  }
}
function error(e){
  lock(true);state("FAULT_OR_UNSETTLED","Unable to verify",String(e.message||e));
  set("time","");progress([],false);set("go","Reload evidence");$("go").disabled=false;c=null;
}
async function run(test){
  if(!c){location.reload();return;}
  lock(true);mode=test;display();set("time","");
  state("checking","Checking locally","Reconstructing the public tokens and running both proof verifiers in this browser.");
  const steps=[];progress(steps,true);
  try{
    const r=await c.verify(mode,s=>{steps.push(s);progress(steps,true)});
    const reason=r.steps.find(s=>s.status==="failed"||s.status==="unsettled");
    const score=c.meta.score;
    if(r.verdict==="VERIFIED"){
      state(r.verdict,"Verified","The response matches the receipt. "+(score.exact?"Exact whole-reply score.":score.says_nothing?"The model score gives no useful bound.":"Approximate score. Mean gap ≤ "+(Math.ceil(score.G*10000/(c.orig.receipt.reply_len*1024))/10000)+" nats."));
      set("go","Verify again");
    }else if(r.verdict==="REJECTED"){
      state(r.verdict,"Rejected",signedTests[mode]&&r.steps.find(s=>s.id==="signature").status==="passed"?signedTests[mode]:reason?.id==="tokens"&&mode==="answer"?
        "The signature still passes. The edited text no longer matches the visible tokens in the receipt.":
        reason?.id==="bill"&&mode==="usage"?"The bill lists "+(c.orig.bill.hidden_reasoning+1)+" private reasoning tokens. The signed count is "+c.orig.bill.hidden_reasoning+".":reason?.says);
    }else{
      state(r.verdict,"Unsettled",mode==="missing"?"The HiddenZK proof is missing. A valid receipt alone cannot establish model consistency.":reason?.says);
    }
    progress(r.steps,false);
    set("time",r.steps.filter(s=>s.status==="passed").length+" / 10 passed · "+(r.ms/1000).toFixed(2)+" s");
    lock(false);
  }catch(e){error(e)}
}
async function choose(){
  lock(true);index=Number($("pick").selectedOptions[0].dataset.index??$("pick").selectedIndex);c=null;mode="original";progress([],false);
  for(const id of ["prompt","reply","identity","copy","sample","usage","total","time","bar","billing"])set(id,"");
  $("doc").hidden=true;$("signed").hidden=true;
  state("loading","Loading evidence","Reading the recorded stream, tokenizer and proof files from this site.");
  try{
    c=await api.prepare(index);display();lock(false);
    state("ready","Ready to verify",c.meta.group==="long"?"Verify the original first. Then try a second receipt signed by the operator with the wrong count.":"Check this recorded API call on your device. Then edit a copy to see which checks fail.");
  }catch(e){error(e)}
}
$("pick").onchange=choose;
$("go").onclick=()=>run("original");
for(const [id,test] of Object.entries(edits))$(id).onclick=()=>run(test);
if(location.protocol==="file:")error(Error("Run node serve.mjs in the replay folder and open the local URL."));
else try{
  api=await openCases(async name=>{
    const response=await fetch(name,{credentials:"omit"});
    if(!response.ok)throw Error("Cannot read "+name);
    return new Uint8Array(await response.arrayBuffer());
  });
  const at=api.list.findIndex(m=>m.group==="long");
  if(at>=0){
    const option=node("option","07  Long context");
    option.dataset.index=at;
    $("pick").append(option);
    if(location.hash==="#long")option.selected=true;
    $("long").hidden=false;
    $("signedStory").hidden=false;
    $("tryLong").onclick=$("long").onclick=ev=>{
      ev.preventDefault();
      if(!$("pick").disabled){
        option.selected=true;choose();
        document.querySelector(".intro").scrollIntoView();
      }
    };

  }
  if(!api.list.some(m=>m.group==="history"||m.group==="dialog"))$("chats").hidden=true;
  await choose();
}catch(e){error(e)}
