// Adapted from demo/standalone.mjs for the two-batch developer preview.
// A portable copy of the customer verifier. All proofs, modules and workers
// resolve to embedded bytes. The FL2 runner itself is passed through unchanged.
import {readFileSync,writeFileSync,readdirSync} from "node:fs";
import {gzipSync} from "node:zlib";
import {dirname,join,normalize} from "node:path/posix";
const file=name=>new URL("../"+name,import.meta.url);
const entry="preview/page.mjs";
const output=process.argv[2];
if(!output || !output.endsWith(".html")) throw Error("Choose a new .html output file");
const assets={},sources={};
function asset(name){
  assets[name]=gzipSync(readFileSync(file(name)),{level:8}).toString("base64");
}
function tree(name){
  for(const entry of readdirSync(file(name),{withFileTypes:true})) {
    const next=join(name,entry.name);
    if(entry.isDirectory())tree(next);else if(entry.isFile())asset(next);
  }
}
for(const name of ["fl2/run.mjs","fl2/verifier.wasm","js/fl2hz.wasm"])asset(name);
tree("split/profile");
for(const name of ["profile.json","records.json","selection.json"])asset("live/records/"+name);
tree("live/records/batch-1");
tree("live/records/batch-2");
function moduleFile(path){
  path=normalize(path);
  if(path in sources)return;
  let source=readFileSync(file(path),"utf8").split("\n").filter(line=>!line.trimStart().startsWith("//")).join("\n");
  const dependency=relative=>{
    const name=join(dirname(path),relative);
    if(!(name in assets))moduleFile(name);
    return "@@"+name+"@@";
  };
  source=source.replace(/(\bfrom\s*)["'](\.[^"']+\.mjs)["']/g,
    (_,start,relative)=>start+JSON.stringify(dependency(relative)));
  source=source.replace(/new URL\("(\.[^"]*)",\s*import\.meta\.url\)/g,
    (_,name)=>name==="./" ? 'new URL("file:///'+dirname(path)+'/")' : JSON.stringify(dependency(name)));
  if(path==="segments/load.mjs"){
    source=source.replace("fetch(new URL(path, base))","fetch(localFiles[new URL(path,base).pathname.slice(1)])");
    source="const localFiles=@@assets@@;\n"+source;
  }
  sources[path]=source;
}
moduleFile(entry);

async function boot(){
  const urls={}, parts=JSON.parse(document.getElementById("archive").textContent);
  for(const [name,packed] of Object.entries(parts.assets)){
    const bytes=Uint8Array.from(atob(packed),ch=>ch.charCodeAt(0));
    const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
    const type=name.endsWith(".mjs")?"text/javascript":"application/octet-stream";
    urls[name]=new Blob([await new Response(stream).arrayBuffer()],{type});
  }
  // Files opened directly in Chromium have an opaque origin. Each worker
  // creates its own URLs from the same immutable File API objects.
  async function realm(files,modules,entry) {
    const local={};
    for (const [name,blob] of Object.entries(files)) local[name]=URL.createObjectURL(blob);
    const assets=JSON.stringify(local);
    for(const [name,source] of Object.entries(modules)){
      const resolved=source.replace(/@@([^@]+)@@/g,(_,key)=>{
        if(key==="assets")return assets;
        if(!local[key])throw Error("Missing embedded file "+key);
        return local[key];
      });
      local[name]=URL.createObjectURL(new Blob([resolved],{type:"text/javascript"}));
    }
    async function start({data:{files,modules,entry}}){
      const queue=[];
      self.onmessage=e=>queue.push(e);
      try{
        await realm(files,modules,entry);
        for(const e of queue)self.onmessage(e);
      }catch(e){setTimeout(()=>{throw e});}
    }
    const loader=URL.createObjectURL(new Blob([realm.toString(),"\nself.onmessage=",start.toString()],{type:"text/javascript"}));
    globalThis.Worker=class extends Worker {
      constructor(url){
        const key=Object.keys(local).find(k=>local[k]===String(url));
        // The verified upstream runner makes its own object URL for FL2.
        const entry=key || "fl2/run.mjs";
        if(!["preview/worker.mjs","js/worker.mjs","fl2/run.mjs"].includes(entry))throw Error("Unknown worker");
        super(loader);
        this.postMessage({files,modules,entry});
      }
    };
    await import(local[entry]);
  }
  await realm(urls,parts.sources,parts.entry);
  document.getElementById("loading").remove();
}
const text=path=>readFileSync(file(path),"utf8");
const notices=["../LICENSE","../NOTICE","../THIRD_PARTY.md","fl2/NOTICE","fl2/LICENSE","fl2/THIRD_PARTY.md",
  ...["notices","fl2/licenses"].flatMap(dir=>readdirSync(file(dir)).sort().map(n=>dir+"/"+n))];
const legal=notices.map(name=>name+"\n"+text(name)).join("\n\n").replaceAll("&","&amp;").replaceAll("<","&lt;");
const html=text("preview/index.html")
  .replace(/<link rel="stylesheet"[^>]*><script[^>]*><\/script>/,
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\' \'wasm-unsafe-eval\' blob:; worker-src blob:; connect-src blob:; style-src \'unsafe-inline\'"><style>'+text("preview/style.css")+'</style>')
  .replace('<!-- notices -->',()=>'<details><summary>Licenses and attribution</summary><pre>'+legal+'</pre></details>')
  .replace('</body>',()=>'<script id="archive" type="application/json">'+JSON.stringify({assets,sources,entry}).replaceAll("<","\\u003c")+'</script><script>('+boot.toString()+')().catch(e=>document.getElementById("error").textContent=e.message)</script></body>');
writeFileSync(output,html,{flag:"wx"});
