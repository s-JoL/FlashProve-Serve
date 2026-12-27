// A thread of its own for fl2hz, in a browser or Node. It takes {id, request} and answers {id, answer}.

import { load } from "./fl2hz.mjs";

const port = globalThis.process?.getBuiltinModule("worker_threads").parentPort ?? self;
const ready = load();
port.onmessage = async ({ data: { id, request } }) => {
  let answer;
  try {
    answer = (await ready)(request);
  } catch (why) {
    answer = { verdict: "FAULT", reason: why.message };
  }
  port.postMessage({ id, answer });
};
