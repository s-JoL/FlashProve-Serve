import {fromWeb} from "../segments/load.mjs";
import {sha256,must} from "../js/check.mjs";
import {json} from "../split/verify.mjs";
import {compare} from "./validate.mjs";
import {wordOf} from "./rule.mjs";
self.onmessage=async({data:name})=>{
  try{
    const load=fromWeb(new URL("./",import.meta.url));
    const rows=await compare(name,load,step=>self.postMessage({step}));
    const matched=name==="matched";
    const lab=await load(matched?"../live/records/labels.json":"routing/routing.json");
    must(await sha256(lab)===json(await load("index.json"))[name].labels,"Wrong operator log");
    const labels=matched?json(lab):Object.fromEntries(json(lab).rows.map(x=>[x.req,[x.role,x.i]]));
    for(const x of rows){
      const [role,i]=labels[x.id];
      x.role=({digit:"Digit edit",suffix:"Continuation",all:"Untreated",sampled:"Untreated"})[role]||role;
      x.i=i;
      x.word=wordOf(x);x.pass=["exact","consistent"].includes(x.word);
    }
    rows.sort((a,b)=>a.i-b.i||a.role.localeCompare(b.role));
    self.postMessage({rows});
  }catch(e){self.postMessage({error:String(e)});}
};
self.postMessage({ready:true});
