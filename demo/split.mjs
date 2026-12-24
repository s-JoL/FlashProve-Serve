import {init} from "./split/verify.mjs";
import {readStream} from "./js/check.mjs";
import {utf8} from "./js/wire.mjs";
const $=id=>document.getElementById(id);
const say=(id,value)=>$(id).textContent=value;
const read=async name=>{
  const r=await fetch("split/"+name,{credentials:"omit"});
  if(!r.ok)throw Error("Missing file "+name);
  return new Uint8Array(await r.arrayBuffer());
};
const cases=["sdk","browser"];
const add=(type,text)=>{
  const node=document.createElement(type);
  node.textContent=text;
  $("records").append(node);
};
const error=e=>{say("why",e.message);document.body.dataset.state="error";say("go","Check incomplete")};
async function main(){
  const lib=await init(read),data={};
  for(const id of cases){
    const d=JSON.parse(new TextDecoder().decode(await read(id+".json")));
    const {text,receipt}=readStream(utf8(d.record.stream));
    if(id==="browser"?text.trim()!=="42":!text.includes("180 seconds"))throw Error("Unexpected recorded answer");
    data[id]=d;
    say(id+"-count",receipt.usage.hidden_reasoning);
  }
  say("why","The recorded counts are provider claims until verification finishes.");
  say("go","Verify both responses");$("go").disabled=false;
  document.body.dataset.state="ready";
  async function run(){
    document.body.dataset.state="running";
    $("go").disabled=true;$("records").replaceChildren();
    let passed=true;
    for(const id of cases){
      $(id).className="";
      say(id+"-result","Waiting");say(id+"-score","Unchecked");
    }
    for(const id of cases){
      say("go","Checking "+(id==="sdk"?"A":"B")+"…");say(id+"-result","Checking…");
      say("why","Rebuilding tokens and checking both proofs against the pinned model profile.");
      const {record,bundle}=data[id];
      const r=await lib.verify(record,bundle);
      const {text,receipt}=readStream(utf8(record.stream));
      const ok=r.verdict==="VERIFIED";
      passed&&=ok;
      if(ok)say(id+"-score",r.score[0]===0?"Exact":r.score[0]>=receipt.reply_len*2816?"No useful bound":"Approximate");
      $(id).className=ok?"pass":"fail";say(id+"-result",ok?"Verified":r.verdict);
      add("h2",id==="sdk"?"A · SDK":"B · Browser");
      add("p",JSON.parse(record.body).messages[0].content);
      add("p",JSON.stringify(text));
      add("p","Request "+record.id+" · Score "+JSON.stringify(r.score));
      for(const s of r.steps)add("p",s.title+" · "+s.status+". "+s.says);
    }
    say("why",passed?"Both responses verified. The reference score covers the whole reply, including private reasoning. An approximate score allows deviations.":"At least one check did not pass. Inspect the records below.");
    document.body.dataset.state=passed?"verified":"unresolved";
    say("go","Verify again");$("go").disabled=false;
  }
  $("go").onclick=()=>run().catch(error);
}
main().catch(error);
