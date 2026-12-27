// The two verifiers, off the page's own thread, in a browser or Node.
//   fl2(words, files)   FlashProve 2's verifier under FlashProve 2's own run.mjs: a new worker for each call. files maps names to bytes.
//   prove(request)      fl2hz in a standing worker, for the PLONK proof.
//   build(request)      fl2hz in a second one, for the public half of the equation, which so need not wait for the first.

import { ask } from "../fl2/run.mjs";

const node = globalThis.process?.getBuiltinModule;
const Worker = node?.("worker_threads").Worker ?? globalThis.Worker;

function hire() {
  const worker = new Worker(new URL("./worker.mjs", import.meta.url), { type: "module" }), waiting = new Map();
  const hear = ({ id, answer }) => {
    waiting.get(id)(answer);
    waiting.delete(id);
  };
  const stopped = (why) => {
    waiting.forEach((done) => done({ verdict: "FAULT", reason: `the worker stopped: ${why.message ?? why}` }));
    waiting.clear();
  };
  if (node) worker.on("message", hear).on("error", stopped);
  else [worker.onmessage, worker.onerror] = [(event) => hear(event.data), stopped];
  let last = 0;
  return (request) => new Promise((done) => {
    waiting.set(++last, done);
    worker.postMessage({ id: last, request });
  });
}

/** bytes: verifier.wasm. `ready` resolves once both modules are compiled and have answered a call that checks nothing. */
export function start(bytes) {
  const fl2 = (words, files) => ask(bytes, words, files, 1), prove = hire(), build = hire();
  return { fl2, prove, build, ready: Promise.all([fl2([], new Map()), prove({ op: "pins" }), build({ op: "pins" })]) };
}
