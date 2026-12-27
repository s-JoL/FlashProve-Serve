// Loads fl2hz.wasm in Node or a browser.
//
//   import { load } from "./fl2hz.mjs";
//   const fl2hz = await load();                    // or load(bytes), load(url), load(await fetch(url))
//   fl2hz({ op: "block", record, export })         // {verdict: "ACCEPT", request_block, digest, scalar_public, ...}
//
// Operations and fields: README.md. The verdict is ACCEPT, REJECT (a check failed) or FAULT (nothing could be checked).

async function bytesOf(source) {
  if (source instanceof Uint8Array || source instanceof ArrayBuffer) return source;
  if (typeof Response !== "undefined" && source instanceof Response) {
    if (!source.ok) throw new Error(`fl2hz.wasm: HTTP ${source.status}`);
    return source.arrayBuffer();
  }
  if (new URL(source, import.meta.url).protocol === "file:") {
    const { readFile } = await import("node:fs/promises");
    return readFile(new URL(source, import.meta.url));
  }
  return bytesOf(await fetch(source));
}

export async function load(source = new URL("./fl2hz.wasm", import.meta.url)) {
  const module = await WebAssembly.compile(await bytesOf(source));
  let instance;

  return function fl2hz(request) {
    const input = new TextEncoder().encode(JSON.stringify(request));
    try {
      instance ??= new WebAssembly.Instance(module, {});
      const { memory, fl2hz_alloc, fl2hz_call } = instance.exports;
      const at = fl2hz_alloc(input.length);
      new Uint8Array(memory.buffer, at, input.length).set(input);
      const answer = fl2hz_call(at, input.length);
      const length = new DataView(memory.buffer).getUint32(answer, true);
      return JSON.parse(new TextDecoder().decode(new Uint8Array(memory.buffer, answer + 4, length)));
    } catch (error) {
      if (!(error instanceof WebAssembly.RuntimeError)) throw error;
      // A trap leaves the memory in an unknown state, so the next call gets a new instance.
      instance = undefined;
      return { verdict: "FAULT", reason: `the module stopped: ${error.message}` };
    }
  };
}
