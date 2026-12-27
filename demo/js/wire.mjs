// The bytes of hidden-zk/PROTOCOL.md: hashes, canonical JSON, commitments and the two public blocks.

import { blake2b512 } from "./blake2b.mjs";

const encoder = new TextEncoder();
export const ZERO32 = "00".repeat(32);

export const utf8 = (text) => encoder.encode(text);
export const hex = (bytes) => Array.from(bytes, (x) => x.toString(16).padStart(2, "0")).join("");

export function unhex(text) {
  if (typeof text !== "string" || text.length % 2 || /[^0-9a-f]/.test(text)) throw new TypeError("malformed hex");
  return Uint8Array.from({ length: text.length / 2 }, (_, i) => parseInt(text.slice(2 * i, 2 * i + 2), 16));
}

export function join(...parts) {
  const all = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0));
  let at = 0;
  for (const part of parts) {
    all.set(part, at);
    at += part.length;
  }
  return all;
}

export const u32 = (...numbers) => words(numbers);

function words(numbers) {
  const view = new DataView(new ArrayBuffer(4 * numbers.length));
  numbers.forEach((x, i) => {
    if (!Number.isInteger(x) || x < 0 || x > 0xffffffff) throw new TypeError(`${x} is no u32`);
    view.setUint32(4 * i, x, true);
  });
  return new Uint8Array(view.buffer);
}

export const vecU32 = (numbers) => words([numbers.length].concat(numbers));
const vecF = (elements) => join(u32(elements.length), ...elements.map(unhex)); // the export writes them as little-endian hex
const domain = (name) => join(utf8(name), new Uint8Array(16 - name.length));

/** H of the protocol under a 16-byte domain, in hex. */
export const H = (name, ...parts) => hex(blake2b512(join(domain(name), ...parts)).subarray(0, 32));

/** json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) for objects without floats. */
export function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value !== null && typeof value === "object") {
    return `{${Object.keys(value).sort().map((key) => `${canonical(key)}:${canonical(value[key])}`).join(",")}}`;
  }
  if (typeof value === "string") {
    return JSON.stringify(value).replace(/[\u007f-\uffff]/g, (x) => `\\u${x.charCodeAt(0).toString(16).padStart(4, "0")}`);
  }
  if (typeof value === "number" && !Number.isSafeInteger(value)) throw new TypeError("a receipt has no floats");
  return JSON.stringify(value);
}

export function signedPart(receipt) {
  const { sig, ...rest } = receipt;
  return utf8(canonical(rest));
}

/** The input line of FlashProve 2's export that serves this request. */
export function lineOf(exported, number) {
  return exported.lines.find((line) => line.first <= number && number < line.first + line.count);
}

/** What the requests of one FlashProve 2 batch share. */
export function batchBlock(exported, line, profile) {
  const [k2, k3, k6] = [2, 3, 6].map((i) => unhex(line.k[i]));
  return join(
    utf8("FL2HZB01"), u32(exported.count), unhex(exported.batch_root), k2, k3, k6, u32(line.vocabulary),
    vecF(line.rh), vecF(line.rl), vecF(line.wh), vecF(line.wl), vecU32(profile.forbidden_sys), vecU32(profile.forbidden_think),
  );
}

/** What the proof says of one request. `record` has the fields that fl2hz takes. */
export function requestBlock(batchDigest, line, record, scalar) {
  const r = record;
  return join(
    utf8("FL2HZR01"), unhex(batchDigest), u32(r.number, 32 * (r.number % line.spans)), unhex(r.lid),
    unhex(line.values[r.number - line.first]), unhex(scalar), u32(r.temperature), unhex(r.seed),
    u32(r.prompt_len, r.reply_len, r.sys_start, r.sys_len, r.think_start, r.think_len),
    vecU32(r.public_tokens), unhex(r.sys_commit), unhex(r.stream_commit), unhex(r.context),
  );
}

export const publicValues = (digests) => H("fl2serve.proof", u32(digests.length), ...digests.map(unhex));
