// node wasm_calls.mjs FL2HZ.mjs CALLS.json ANSWERS.json: a list of calls for fl2hz.wasm, and its answers in the same order, each with its milliseconds.
import { readFile, writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";

const [module, calls, answers] = process.argv.slice(2);
const fl2hz = await (await import(pathToFileURL(module))).load();
const timed = (call) => {
  const start = performance.now();
  return { ...fl2hz(call), ms: performance.now() - start };
};
await writeFile(answers, JSON.stringify(JSON.parse(await readFile(calls)).map(timed)));
