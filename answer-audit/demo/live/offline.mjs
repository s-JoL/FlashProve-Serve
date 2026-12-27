// Local CPU replay. Nothing is printed until the final opening proof passes.
import {verify} from "./verify.mjs";
import {fromDisk} from "../segments/load.mjs";
import {fileURLToPath} from "node:url";
try {
  const read=fromDisk(fileURLToPath(new URL("./records/",import.meta.url)));
  const rows=await verify(read,step=>{if(process.stderr.isTTY)process.stderr.write("\r"+step.padEnd(82));});
  if(process.stderr.isTTY)process.stderr.write("\n");
  process.stdout.write(JSON.stringify(rows,null,2)+"\n",()=>process.exit(0));
}catch(error){console.error(error.stack);process.exit(1);}
