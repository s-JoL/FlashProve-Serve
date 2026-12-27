// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0
// Runs fv.wasm. Each thread is a worker that runs this file. A page has more than one only if it is cross-origin isolated, and not on Apple's engine.
const node = globalThis.process?.getBuiltinModule, threads = node?.("worker_threads") ?? globalThis;
const parent = node ? threads.parentPort : globalThis.WorkerGlobalScope && self;
const listen = (port, hear) => node ? port.on("message", hear) : port.onmessage = event => hear(event.data);
const hired = new Set(), modules = new WeakMap();
export const CORES = node || crossOriginIsolated && !/Apple |WebKit\/6/.test(navigator.vendor + navigator.userAgent) ? Math.min(navigator.hardwareConcurrency, 8) || 1 : 1;

// Some engines set the maximum aside, and have little room for that.
function room(cores, maximum = 0xff00) {
  try {
    return new WebAssembly.Memory({ initial: 256 + 64 * cores, maximum, shared: true });
  } catch (why) {
    if (maximum < 8192) throw why;
    return room(cores, maximum >> 1);
  }
}

// files maps names to Blobs or bytes, or under node to paths. Gives the exit code, the lines, the threads, and the names and bytes of what was written.
export function ask(wasm, words, files, cores = CORES) {
  const workers = Array.from({ length: cores }, () => new threads.Worker(new URL(import.meta.url), { type: "module" }));
  hired.add(workers);
  return new Promise((resolve, reject) => {
    modules.has(wasm) || modules.set(wasm, WebAssembly.compile(wasm));
    for (const worker of workers) {
      listen(worker, resolve);
      node ? worker.on("error", reject).on("exit", () => reject(Error("a thread ended"))) : worker.onerror = worker.onmessageerror = reject;
    }
    const memory = cores > 1 ? room(cores) : undefined;  // made here, so that a refusal frees those of earlier calls
    modules.get(wasm).then(module => workers.forEach((worker, id) => worker.postMessage({ module, words, files, cores, id, memory }))).catch(reject);
  }).finally(() => (hired.delete(workers), Promise.all(workers.map(worker => worker.terminate()))))
    .catch(why => cores > 1 ? ask(wasm, words, files, 1) : { code: -1, lines: [why.message], written: [] });
}

// v128.any_true of a word in both lanes. Firefox before 153 on arm64 gives 0 if the lanes add up to 0 (Mozilla's bug 2042331).
const PROBE = Uint8Array.of(0, 97, 115, 109, 1, 0, 0, 0, 1, 6, 1, 96, 1, 126, 1, 127, 3, 2, 1, 0, 7, 5, 1, 1, 102, 0, 0, 10, 10, 1, 8, 0, 32, 0, 253, 18, 253, 83, 11);

// From 16 MiB on each thread has 4: paint, more than any frame, since nothing else guards its stack, that stack, and a page for its own variables.
function run({ module, words, files, cores, id, memory = room(1) }) {
  if (!new WebAssembly.Instance(new WebAssembly.Module(PROBE)).exports.f(1n << 63n)) throw Error("this browser computes wrongly, so update it");
  const bytes = (at, n) => (memory.grow(0), new Uint8Array(memory.buffer, Number(at), Number(n)));
  const text = (at, n) => new TextDecoder().decode(bytes(at, n).slice());
  const file = (at, n) => n ? files.get(text(at, n)) : new TextEncoder().encode(["fv", ...words].join("\0"));
  const paint = k => new Int32Array(memory.buffer, (4 + k) * 2 ** 22, 2 ** 16), written = [], fs = node?.("fs");
  const host = {
    find: (at, n, x = file(at, n)) => BigInt(x ? x.size ?? x.byteLength ?? ((x = fs.statSync(x, { throwIfNoEntry: false }))?.isFile() ? x.size : -1) : -1),
    fetch(at, n, from, to, size, x = file(at, n)) {
      let got;
      if (x.trim) fs.closeSync(x = fs.openSync(x), void (got = fs.readSync(x, bytes(to, size), { position: from })));
      else x = x.slice(Number(from), Number(from + size)), x = x.buffer ? x : new Uint8Array(new FileReaderSync().readAsArrayBuffer(x)), bytes(to, size).set(x), got = x.length;
      if (got != size) throw Error("a file ended early");
    },
    write: (at, n, from, size) => written.push([text(at, n), bytes(from, size).slice()]),
    end(code, at, n) {
      for (let k = 1; k < cores; k++) for (let x = paint(k), i = x.length; i--;) if (x[i] != 0x5a5a5a5a) throw Error("a stack ran over");
      throw parent.postMessage({ code, lines: text(at, n).split("\n"), written, cores, memory: memory.buffer.byteLength }), host;
    },
  };
  for (let k = 1; k < cores && !id; k++) paint(k).fill(0x5a5a5a5a);
  const { exports } = new WebAssembly.Instance(module, { env: { memory }, host }), own = BigInt((5 + id) * 2 ** 22 - 2 ** 16);
  exports.__wasm_init_tls(own);
  try {
    throw id ? exports.help(exports.__stack_pointer.value = own) : exports.main(0, 0n);
  } catch (thrown) {
    if (thrown !== host) throw Error(`The verifier stopped without an answer (${thrown})`);
  }
}

if (parent) parent.onmessageerror = () => { throw Error("a message didn't arrive"); };
parent && listen(parent, run);
