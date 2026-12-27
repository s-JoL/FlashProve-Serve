const $=id=>document.getElementById(id);
const set=(id,s)=>{$(id).textContent=s;};
const option=(title,value)=>new Option(title,value);
const mismatch=r=>r.verdict==="MISMATCH";
const exact=r=>r.verdict==="EXACT";
const local=r=>r.pass&&mismatch(r);
const controls=["matched","routing"];
let current=[], rows=[], filters;
function show(){
  const x=current[$("response").selectedIndex];
  if(!x)return;
  const g=x.claims[0][1];
  set("role",x.role+" · operator label");
  set("receipt",x.id);
  set("full",x.word.split(", which")[0]);
  set("grade","[G, K, E] = ["+g.join(", ")+"]");
  set("body",x.bodyG===undefined?"No body":x.bodyG?"Inconclusive":"Exact");
  set("bound",x.bodyG===undefined?"No visible statement":"G = "+x.bodyG);
  set("decision",x.verdict);
  $("decision").dataset.kind=exact(x)?"exact":x.alert?"alert":"";
  set("action",x.alert?"Alert":mismatch(x)?"Review":"No alert");
  set("question",x.question);set("answer",x.text.trim()?x.text:"[No visible answer]");
  $("answer").scrollTop=0;
  $("split").hidden=x.index===undefined;
  if(x.index!==undefined){
    set("pos","Body token "+(x.index+1)+" · end of shared visible prefix");
    set("prefix",x.context);
    set("served",JSON.stringify(x.piece));
    set("got","ID "+x.delivered+" · G = "+x.deliveredG);
    set("other",mismatch(x)?"Certified choice":"Tested alternative");
    set("reference",x.reference===undefined?"—":JSON.stringify(x.alternate));
    set("ref","ID "+(x.reference??"—")+" · G = "+x.candidateG);
  }
  set("explain",exact(x)?"Every ordinary visible token matches the committed model at its supplied prefix.":
    mismatch(x)?"A different token has a zero bound at this prefix. "+
    (x.alert?"The delivered bound reached the escalation threshold.":"The delivered bound stayed below the escalation threshold."):
    x.bodyG===undefined?"No ordinary visible body was available to check.":
    "A positive upper bound by itself cannot establish a mismatch.");
  set("info",x.tokens+" reply tokens · "+x.hidden+" private · "+x.finish+" · temperature 0");
}
function select(){
  current=rows.filter(filters.get($("filter").value));
  $("response").replaceChildren(...current.map((r,i)=>option(r.role+" · "+r.question.slice(0,72)+" · "+r.id.slice(0,8),i)));
  const example=current.findIndex(r=>r.id.startsWith("877ae415"));
  if(example>=0)$("response").selectedIndex=example;
  show();
}
function report(name,data){
  rows=data;
  const num=f=>rows.filter(f).length;
  const metrics=[["Alerts",r=>r.alert],["For review",r=>mismatch(r)&&!r.alert],["Body exact",exact],
    ["Unresolved",r=>r.verdict==="UNRESOLVED"],["FL2 pass",r=>r.pass]];
  $("numbers").replaceChildren(...metrics.map(([label,f])=>{
    const div=document.createElement("div"), b=document.createElement("b");
    b.textContent=num(f);div.append(b,label);return div;
  }));
  filters=new Map([["All replies",()=>true],["FL2 pass + mismatch",local],["Whole positive + body exact",x=>x.claims[0][1][0]>0&&exact(x)],
    ...metrics,...Array.from(new Set(rows.map(x=>x.role)),k=>[k,x=>x.role===k])]);
  $("filter").replaceChildren(...Array.from(filters,([k,f])=>num(f)?option(k+" ("+num(f)+")",k):null).filter(Boolean));
  if(num(local)&&name==="matched")$("filter").value="FL2 pass + mismatch";
  set("heading",name==="matched"?"Matched receipts · 58 eligible answers":"Full routing · 40 prompts × 2 backends");
  $("outcome").hidden=false;
  select();
  $("outcome").scrollIntoView({block:"start"});
}
$("filter").onchange=select;
$("response").onchange=show;
function run(name){
  for(const k of controls)$(k).disabled=true;
  $("outcome").hidden=true;
  set("state","Starting local verifier…");set("error","");
  let worker;
  function finish(error){
    worker?.terminate();
    if(error){set("error",String(error));set("state","Verification stopped.");}
    for(const k of controls)$(k).disabled=false;
  }
  try{
    worker=new Worker(new URL("./worker.mjs",import.meta.url),{type:"module"});
    worker.onerror=e=>finish(e.message||"Could not load the verifier. Check the connection or local files, then select the study again.");
    worker.onmessage=({data:d})=>{
      if(d.ready)worker.postMessage(name);
      if(d.error)finish(d.error);
      if(d.step)set("state",d.step);
      if(d.rows){
        finish();
        set("state","Verified all proof batches for "+d.rows.length+" comparison receipts.");
        report(name,d.rows);
      }
    };
  }catch(e){finish(e);}
}
for(const k of controls){$(k).disabled=false;$(k).onclick=()=>run(k);}
if(location.hash==="#matched" || location.hash==="#routing")run(location.hash.slice(1));
