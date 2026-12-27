import { json } from "../split/verify.mjs";
import { must } from "../js/check.mjs";
import { EXPORT, batch, commitProofs, keyDigest, program } from "../js/fl2.mjs";
import { nestedBlock } from "../js/nested.mjs";
import { start } from "../js/verifiers.mjs";
import { H, batchBlock, hex, lineOf, publicValues } from "../js/wire.mjs";
import { NESTED_PROGRAM_KEY } from "./pins.mjs";
import { Failed, Unsettled, lineFormed, publicChecks } from "./views.mjs";

/** Copies what the caller's load gives. null or undefined means that there is no such file. */
export const reader = (load) => async (path, optional = false) => {
  const raw = await load(path);
  if (raw == null && optional) return null;
  if (raw == null) throw new Unsettled(`${path} is missing`);
  if (!(raw instanceof Uint8Array)) throw new Unsettled(`${path} did not come as bytes`);
  return new Uint8Array(raw);
};

export async function open(read,initialize) {
  let wasm;
  const old = await initialize(async (path) => {
    if (path !== "../fl2/verifier.wasm") return read(`../split/${path}`);
    return wasm = await read(path); // init refuses any but the pinned one, so the same bytes serve below
  });
  const folder = `profile/${old.profile.fl2.key}/`;
  const kit = Object.fromEntries(Object.entries(old.files).filter(([name]) => name.startsWith(folder)).map(([name, raw]) => [name.slice(folder.length), raw]));
  const tools = start(wasm);
  await tools.ready;
  return { ...old, kit, tools };
}
/** FL2's verdict on the new batch, beside that on the setup proofs of the commitments that it names. */
export async function acceptBatch({ profile, kit, tools }, { files, listed }) {
  if (await keyDigest(kit) !== profile.fl2.key_digest) throw new Unsettled("FL2's verifier key is not the pinned one");
  const stacks = Object.keys(profile.fl2.commitments);
  const [main, ...setup] = (await Promise.all([
    tools.fl2(batch.words(listed, profile), program("proof", kit, files)),
    ...stacks.map((stack) => tools.fl2(commitProofs.words(stack, profile), program(commitProofs.program(stack), kit, files))),
  ])).map(accepted);
  stacks.forEach((stack, i) => {
    const named = main.names(stack);
    must(named.split(" ")[1] === profile.fl2.commitments[stack], `The batch was proved for other ${stack}`);
    must(setup[i].names(stack) === named, `The setup proof of ${stack} is about another commitment`);
  });
  const written = main.written.filter(([name]) => name === EXPORT);
  if (written.length !== 1) throw new Unsettled("FL2's verifier exported nothing");
  const exported = json(written[0][1]);
  if (exported.count !== 512 || !Array.isArray(exported.lines)) throw new Unsettled(`Expected 512 slots for the pinned key`);
  exported.lines.forEach((line) => lineFormed(line, profile));
  return exported;
}

export async function checkTurn({ profile, tools }, exported, context, turn, { kind, number, score, lid }) {
  const line = lineOf(exported, number);
  must(line, `The batch has no slot ${number}`);
  publicChecks(line, turn, { number, score, lid });
  const record = { ...turn, number, score, lid, context, forbidden_sys: profile.forbidden_sys, forbidden_think: profile.forbidden_think };
  const told = await tools.build({ op: "block", record, export: exported });
  if (told.verdict !== "ACCEPT") throw new Unsettled(`No statement for ${kind}: ${told.reason}`);
  const shared = batchBlock(exported, line, profile);
  const block = nestedBlock(H("fl2serve.coins", shared), line, record, told.scalar_public);
  const own = { batch_block: hex(shared), request_block: hex(block), digest: H("fl2serve.request", block) };
  for (const [name, value] of Object.entries(own)) if (told[name] !== value) throw new Unsettled(`fl2hz and this page build a different ${name}`);
  return own.digest;
}

/** One PLONK proof for all digests, in the order of views.json. The key comes from pins.mjs and never from the package. */
export async function acceptProof({ tools }, proof, digests, key = NESTED_PROGRAM_KEY) {
  const answer = await tools.prove({ op: "verify", proof: hex(proof), public_values: publicValues(digests), program_key: key });
  if (answer.verdict === "REJECT") throw new Failed(`The hidden proof is rejected: ${answer.reason}`);
  if (answer.verdict !== "ACCEPT") throw new Unsettled(`The hidden proof was not judged: ${answer.reason}`);
}

/** FL2's answer: its last line, and the line on each commitment. Only its own NO accuses anyone. */
function accepted({ code, lines, written }) {
  const said = lines.map((x) => x.trim()).filter(Boolean), last = said.at(-1) ?? "";
  if (code === 1 && /^NO\b(?! VERDICT)/.test(last)) throw new Failed(`FL2 says: ${last.slice(0, 200)}`);
  if (code !== 0 || !last.startsWith("YES")) throw new Unsettled(`FL2 gave no verdict: ${last.slice(0, 200)}`);
  must(!/^YES (TOY|UNCERTIFIED)/.test(last), "The batch was proved under a toy key");
  return {
    written,
    names(stack) {
      const line = said.find((x) => x.startsWith(`${stack} `) && x.split(" ").length === 3);
      if (!line) throw new Unsettled(`FL2 named no commitment of ${stack}`);
      return line;
    },
  };
}
