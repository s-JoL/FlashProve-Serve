import {wordOf} from "./rule.mjs";
import {compare} from "./validate.mjs";
import {readFile} from "node:fs/promises";
const load=async path=>{
  try{return await readFile(new URL(path,import.meta.url));}
  catch(error){if(error.code==="ENOENT")return null;throw error;}
};
try{
  const data={};
  for(const name of process.argv[2]?[process.argv[2]]:["matched","routing"]){
    data[name]=await compare(name,load,step=>{if(process.stderr.isTTY)process.stderr.write("\r"+step.padEnd(84));});
    for(const x of data[name])x.word=wordOf(x);
  }
  if(process.stderr.isTTY)process.stderr.write("\n");
  process.stdout.write(JSON.stringify(data)+"\n",()=>process.exit(0));
}catch(error){console.error(error.stack);process.exit(1);}
