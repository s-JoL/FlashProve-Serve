// node test.mjs [--json]    runs the page's own modules and both verifiers without a page, on the evidence in data/. No packages.

import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { cpus, release, type } from "node:os";

import { blake2b512 } from "./js/blake2b.mjs";
import { check, STEPS } from "./js/check.mjs";
import { ACCIDENT, ATTACKS, FLIPPED_BYTE, load } from "./js/evidence.mjs";
import { load as loadModule } from "./js/fl2hz.mjs";
import { start } from "./js/verifiers.mjs";
import { H, batchBlock, canonical, hex, requestBlock } from "./js/wire.mjs";

const RUNS = 20;
const wrong = [];
const expect = (truth, what) => truth || wrong.push(what);
const json = (bytes) => JSON.parse(new TextDecoder().decode(bytes));
const having = (result, status) => result.steps.filter((x) => x.status === status).map((x) => x.id);

for (const size of [0, 1, 111, 112, 127, 128, 129, 255, 256, 257, 5000]) {
  const data = Uint8Array.from({ length: size + 3 }, (_, i) => (i * 167 + size) & 255).subarray(3);
  expect(hex(blake2b512(data)) === createHash("blake2b512").update(data).digest("hex"), `BLAKE2b of ${size} bytes`);
}
expect(canonical({ b: [1, "é\u{1f600}\n"], a: { d: null, c: true } }) === '{"a":{"c":true,"d":null},"b":[1,"\\u00e9\\ud83d\\ude00\\n"]}', "canonical JSON");

const verifiers = start(new Uint8Array(await readFile(new URL("fl2/verifier.wasm", import.meta.url))));
await verifiers.ready;
const { inputs, facts } = await load((name) => readFile(new URL(`data/${name}`, import.meta.url)));
const profile = json(inputs["profile/profile.json"]);

// Honest evidence. A draft's second proof is about another request, so that check must fail, and only that one.
const honest = await check(inputs, verifiers);
expect(`${having(honest, "failed")}` === (facts.draft ? "proof" : "") && having(honest, "passed").length === STEPS.length - (facts.draft ? 1 : 0), `honest evidence: ${honest.verdict}: ${honest.steps.filter((x) => x.status !== "passed").map((x) => x.says)}`);
expect(honest.verdict === (facts.draft ? "REJECTED" : "VERIFIED"), `honest evidence: ${honest.verdict}`);

// What the browser's build of FlashProve 2's verifier exports, against the native one's, and the page's bytes of the statement against fl2hz's, which is other code.
const fl2hz = await loadModule(), exported = json(honest.exported), line = exported.lines.find((x) => x.first <= honest.record.number && honest.record.number < x.first + x.count);
const block = fl2hz({ op: "block", record: honest.record, export: exported }), batch = batchBlock(exported, line, profile);
expect(createHash("sha256").update(canonical(exported)).digest("hex") === facts.native.export_sha256, "FlashProve 2's verifier exports something else than the native one did");
expect(hex(batch) === block.batch_block, "batch block differs from fl2hz's");
expect(hex(requestBlock(H("fl2serve.coins", batch), line, honest.record, block.scalar_public)) === block.request_block, "request block differs from fl2hz's");
expect(honest.digest === block.digest, "digest differs from fl2hz's");

const results = { honest };
for (const [name, { apply, fails }] of Object.entries(ATTACKS)) {
  const result = (results[name] = await check(await apply(inputs), verifiers)), wanted = facts.draft && !fails.includes("proof") ? [...fails, "proof"] : fails;
  expect(result.verdict === "REJECTED" && `${having(result, "failed")}` === `${wanted}` && !having(result, "unsettled").length, `${name}: ${result.verdict}, failed: ${having(result, "failed")}, unsettled: ${having(result, "unsettled")}`);
}
const lost = (results.lost_proof = await check(await ACCIDENT.apply(inputs), verifiers));
expect(lost.verdict === "FAULT_OR_UNSETTLED" && `${having(lost, "unsettled")}` === `${ACCIDENT.unsettled}` && !having(lost, "failed").length, `lost proof: ${lost.verdict}`);
const byte = results.byte.steps.find((x) => x.id === "proof").says;
expect(/Pairing check failed/.test(byte), `byte ${FLIPPED_BYTE} of the proof does not reach the pairing check: ${byte}`);

// FlashProve 2's own proofs, each with one byte changed, and the bundle's list brought in line as a provider would.
for (const [name, step] of [["fl2/proof", "batch"], ["fl2/keep/weights.proof", "model"], ["fl2/keep/safeguard.proof", "model"]]) {
  const changed = inputs[`bundle/${name}`].slice(), bundle = json(inputs["bundle/bundle.json"]);
  changed[changed.length >> 1] ^= 1;
  bundle.files[name] = createHash("sha256").update(changed).digest("hex");
  const result = await check({ ...inputs, [`bundle/${name}`]: changed, "bundle/bundle.json": new TextEncoder().encode(JSON.stringify(bundle)) }, verifiers);
  expect(result.verdict === "REJECTED" && having(result, "failed").includes(step), `${name} with a changed byte: ${result.verdict}`);
}

const runs = [];
for (let i = 0; i < RUNS; i++) runs.push(await check(inputs, verifiers));
export const spread = (list) => {
  const sorted = list.toSorted((a, b) => a - b), at = (share) => +sorted[Math.round(share * (sorted.length - 1))].toFixed(1);
  return { median: at(0.5), least: at(0), p90: at(0.9), most: at(1) };
};
const measured = {
  first_ms: +honest.ms.toFixed(1), runs: RUNS, total_ms: spread(runs.map((x) => x.ms)),
  step_ms: Object.fromEntries(STEPS.map(([id], i) => [id, spread(runs.map((x) => x.steps[i].ms))])),
};

const report = {
  ok: !wrong.length, draft: facts.draft, wrong, utc: new Date().toISOString(), machine: `${cpus()[0].model}, ${type()} ${release()}`, node: process.version, measured,
  verdicts: Object.fromEntries(Object.entries(results).map(([name, x]) => [name, { verdict: x.verdict, ...Object.fromEntries(x.steps.map((step) => [step.id, step.status])) }])),
  changed_byte: { at: FLIPPED_BYTE, says: byte },
};
if (process.argv.includes("--json")) {
  console.log(JSON.stringify(report, null, 1));
} else {
  if (facts.draft) console.log(facts.draft);
  for (const [name, { verdict, ms, steps }] of Object.entries(results)) {
    console.log(`\n${name}: ${verdict} in ${ms.toFixed(0)} ms`);
    for (const { id, status, start, ms, says } of steps) console.log(`  ${status.padEnd(9)} ${start.toFixed(0).padStart(5)} + ${ms.toFixed(1).padStart(6)} ms  ${id}: ${says}`);
  }
  const { total_ms: t } = measured;
  console.log(`\n${RUNS} honest runs: median ${t.median} ms, from ${t.least} to ${t.most}; the first took ${measured.first_ms}`);
  console.log(wrong.length ? `FAILED\n${wrong.join("\n")}` : "ok");
}
process.exit(wrong.length ? 1 : 0);
