import {startReplay} from "./check.mjs";
import {fromWeb} from "../segments/load.mjs";
import {Unsettled, Failed} from "../js/check.mjs";
const web=fromWeb(new URL("./",import.meta.url));
const load=path=>web(path.startsWith("proof/")?"../live/records/"+path.slice(6):path);
let session;
async function handle({data}) {
  try {
    if (data.pin) {
      session=await startReplay(load,step=>self.postMessage({step}));
      // The FL2 runner registers a parent message handler when imported.
      // Reclaim this worker's UI channel after its first load.
      self.onmessage=handle;
      const {anchor,digest,orders}=session;
      self.postMessage({anchor,digest,orders});
    } else {
      const result=await session.audit(data.id,data.mode,data.digest);
      self.postMessage({result});
    }
  } catch(e) {
    self.postMessage({error:e.message,kind:e instanceof Unsettled?"Unsettled":e instanceof Failed?"Rejected":"Stopped"});
  }
}
self.onmessage=handle;
self.postMessage({ready:true});
