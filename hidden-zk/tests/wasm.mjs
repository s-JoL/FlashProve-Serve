// The WebAssembly module and the command line tool must answer alike. After verifier/build.sh: node --test tests/wasm.mjs
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import { load } from "../verifier/fl2hz.mjs";

const here = (path) => fileURLToPath(new URL(path, import.meta.url));
const read = (path) => JSON.parse(readFileSync(here(path)));
const [record, export_] = [read("../verifier/example.record.json"), read("data/fl2_toy.export.json")];
const fl2hz = await load();
const scratch = mkdtempSync(join(tmpdir(), "fl2hz-"));
after(() => rmSync(scratch, { recursive: true }));

function both(record, export_, verdict, status) {
  const files = ["record", "export"].map((name) => join(scratch, name));
  [record, export_].forEach((value, i) => writeFileSync(files[i], JSON.stringify(value)));
  const args = ["block", "--record", files[0], "--export", files[1]];
  const native = spawnSync(here("../verifier/target/release/fl2hz"), args, { encoding: "utf8" });
  const answer = fl2hz({ op: "block", record, export: export_ });
  assert.deepEqual(JSON.parse(native.stdout), answer);
  assert.deepEqual([answer.verdict, native.status], [verdict, status]);
  return answer;
}

test("the example, at three temperatures", () => {
  const digests = [0, 179, 256].map((temperature) => {
    const marked = temperature > 0;
    const lines = [{ ...export_.lines[0], marked }];
    return both({ ...record, temperature }, { ...export_, lines }, "ACCEPT", 0).digest;
  });
  assert.equal(new Set(digests).size, 3);
});

test("what does not fit or cannot be read", () => {
  both({ ...record, number: 4 }, export_, "REJECT", 1);
  both({ ...record, think_len: 19 }, export_, "REJECT", 1);
  both({ ...record, seed: "00" }, export_, "FAULT", 2);
  both(record, { ...export_, lines: [{ ...export_.lines[0], k: [] }] }, "FAULT", 2);
});

test("forged proofs, down to the curve equations", () => {
  const { plonk_vk_sha256 } = fl2hz({ op: "pins" });
  const keys = "002f850ee998974d6cc00e50cd0814b098c05bfade466d28573240d057f25352"; // SP1 6.10.0's recursion keys
  const zeros = (bytes) => "00".repeat(bytes);
  const reasons = [
    zeros(964),
    plonk_vk_sha256.slice(0, 8) + zeros(960),
    plonk_vk_sha256.slice(0, 8) + zeros(32) + keys + zeros(896),
    plonk_vk_sha256.slice(0, 8) + zeros(32) + keys + zeros(32) + "ff".repeat(864),
  ].map((proof) => {
    writeFileSync(join(scratch, "proof"), Buffer.from(proof, "hex"));
    const public_values = "22".repeat(32);
    const args = ["verify", join(scratch, "proof"), "--public-values", public_values];
    const native = spawnSync(here("../verifier/target/release/fl2hz"), args, { encoding: "utf8" });
    const answer = fl2hz({ op: "verify", proof, public_values });
    assert.deepEqual(JSON.parse(native.stdout), answer);
    assert.deepEqual([answer.verdict, native.status], ["REJECT", 1]);
    return answer.reason;
  });
  assert.equal(new Set(reasons).size, 4);
});

test("a real proof", () => {
  const given = { op: "verify", ...read("data/proof.json") };
  assert.equal(fl2hz(given).verdict, "ACCEPT");
  for (const at of [40, 80, 200, 500, 700, 960]) {
    const proof = Buffer.from(given.proof, "hex");
    proof[at] ^= 1;
    assert.equal(fl2hz({ ...given, proof: proof.toString("hex") }).verdict, "REJECT");
  }
  assert.equal(fl2hz({ ...given, record: { ...given.record, temperature: 1 } }).verdict, "REJECT");
});
