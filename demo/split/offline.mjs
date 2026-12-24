import {readFile} from "node:fs/promises";
import {init} from "./verify.mjs";
import {PIN} from "./pin.mjs";
try {
  const [file,pin]=process.argv.slice(2);
  if(!file||pin!==PIN)throw Error("Usage: node offline.mjs saved.json TRUSTED_PROFILE_SHA256");
  const {record,bundle}=JSON.parse(await readFile(file,"utf8"));
  const {verify}=await init(async path=>new Uint8Array(await readFile(new URL(path,import.meta.url))));
  const report=await verify(record,bundle);
  console.log(JSON.stringify(report,null,2));
  process.exit(report.verdict==="VERIFIED"?0:report.verdict==="SIGNED"?2:1);
} catch(e){console.error(e.message);process.exit(1)}
