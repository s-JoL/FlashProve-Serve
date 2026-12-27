import {createServer} from "node:http";
import {readFileSync,createReadStream,existsSync,statSync} from "node:fs";
import {extname} from "node:path";
const file=path=>new URL(path,import.meta.url);
const paths=new Set(readFileSync(file("SHA256SUMS"),"utf8").trimEnd().split("\n").map(s=>s.slice(66)));
paths.add("SHA256SUMS");

const port=Number(process.argv[2]||18745);
if(!Number.isInteger(port)||port<1024||port>65535)throw Error("Choose a port from 1024 to 65535");
const types={".html":"text/html",".css":"text/css",".svg":"image/svg+xml",".mjs":"text/javascript",".json":"application/json",".txt":"text/plain",".md":"text/plain",".wasm":"application/wasm",".zip":"application/zip"};
createServer((req,res)=>{
  let key=req.url.split("?")[0].slice(1)||"index.html";
  if(!["GET","HEAD"].includes(req.method)||!["127.0.0.1:"+port,"localhost:"+port].includes(req.headers.host)||!paths.has(key)||!existsSync(file(key))){
    res.writeHead(404).end();return;
  }
  res.writeHead(200,{"Content-Type":types[extname(key)]||"application/octet-stream","Content-Length":statSync(file(key)).size,
    "X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer","Cross-Origin-Resource-Policy":"same-origin",
    "Content-Security-Policy":"default-src 'self'; script-src 'self' 'wasm-unsafe-eval' blob:; style-src 'self' 'unsafe-inline'; worker-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"});
  if(req.method==="HEAD")res.end();else createReadStream(file(key)).on("error",()=>res.destroy()).pipe(res);
}).listen(port,"127.0.0.1",()=>console.log("http://127.0.0.1:"+port+"/"));
