// node run_wasm.mjs RUN_MJS VERIFIER.wasm RUNS PROGRAM PROOF [the verifier's options]
// Runs the verifier by FL2's own page code (proved/web/run.mjs) on one thread: under node, or in headless Chrome if the variable CHROME names it.
// Paths among the words are the files it may read. What it writes is written if there is no such file. Prints its lines, then a JSON line of facts.
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [run, wasm, runs, ...words] = process.argv.slice(2);
const paths = words.map(word => word.replace(/^\w+=/, "")).filter(existsSync);

async function repeat(ask, module, words, files, runs) {
  const times = [];
  let got;
  for (let k = 0; k < runs; k++) {
    const start = performance.now();
    got = await ask(module, words, files, 1);
    times.push(Math.round(performance.now() - start));
  }
  const written = got.written.map(([path, bytes]) => [path, new TextDecoder().decode(bytes)]);
  return { code: got.code, lines: got.lines, written, facts: { milliseconds: times, memory_mib: got.memory / 2 ** 20 } };
}

const page = `<script type="module">
${repeat}
const say = x => fetch("/said", { method: "POST", body: JSON.stringify(x) });
try {
  const { ask } = await import("/run.mjs"), blob = async at => (await fetch(at)).blob();
  const files = new Map(await Promise.all(${JSON.stringify(paths)}.map(async (path, i) => [path, await blob("/" + i)])));
  const x = await repeat(ask, await (await blob("/wasm")).arrayBuffer(), ${JSON.stringify(words)}, files, ${+runs});
  await say({ ...x, facts: { ...x.facts, browser: navigator.userAgent, crossOriginIsolated } });
} catch (why) { await say({ code: 3, lines: [String(why)], written: [], facts: {} }); }
</script>`;

function browse(chrome) {
  return new Promise((resolve, reject) => {
    const kinds = { "/": "text/html", "/run.mjs": "text/javascript" };
    const server = http.createServer(async (request, reply) => {
      const body = Buffer.concat(await request.toArray()), at = request.url;
      if (at == "/said") return reply.end(), resolve(JSON.parse(body));
      const file = { "/run.mjs": run, "/wasm": wasm }[at] ?? paths[at.slice(1)];
      if (at != "/" && !file) return reply.writeHead(404).end();
      reply.writeHead(200, { "content-type": kinds[at] ?? "application/octet-stream" }).end(at == "/" ? page : readFileSync(file));
    }).listen(0, "127.0.0.1", () => {
      const folder = `--user-data-dir=${mkdtempSync(join(tmpdir(), "chrome-"))}`;
      const child = spawn(chrome, ["--headless=new", folder, "--no-first-run", `http://127.0.0.1:${server.address().port}/`], { stdio: "ignore" });
      child.on("error", reject);
      process.on("exit", () => child.kill());
      setTimeout(() => reject(Error("the page gave no answer")), 120_000);
    });
  });
}

const node = async () => repeat((await import(pathToFileURL(run))).ask, readFileSync(wasm), words, new Map(paths.map(path => [path, path])), runs);
const { code, lines, written, facts } = await (process.env.CHROME ? browse(process.env.CHROME) : node());
for (const [path, text] of written) writeFileSync(path, text, { flag: "wx" });
console.log([...lines, JSON.stringify(process.env.CHROME ? facts : { ...facts, node: process.version })].join("\n"));
process.exit(code);
