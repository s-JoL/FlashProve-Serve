import {fromWeb} from "../segments/load.mjs";
import {verify} from "./verify.mjs";
self.onmessage=async()=>{
  try{
    const web=fromWeb(new URL("./",import.meta.url));
    const rows=await verify(path=>web(path.startsWith("proof/")?"records/"+path.slice(6):path),
      step=>self.postMessage({step}));
    const labels=JSON.parse(new TextDecoder().decode(await web("records/labels.json")));
    if(rows.length!==Object.keys(labels).length || rows.some(r=>!Array.isArray(labels[r.id])))throw Error("Incomplete experiment labels");
    self.postMessage({rows,labels});
  }catch(error){self.postMessage({error:String(error)});}
};
self.postMessage({ready:true});
