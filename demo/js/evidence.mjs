// The files of data/, and the ways in which the page lets you spoil them. Each way gives a changed copy.

import { hex, utf8 } from "./wire.mjs";

/** read(name) gives the bytes of one file of data/. case.json lists the others. */
export async function load(read) {
  const facts = json(await read("case.json")), names = Object.keys(facts.files);
  return { facts, inputs: Object.fromEntries(await Promise.all(names.map(async (name) => [name, new Uint8Array(await read(name))]))) };
}

const json = (bytes) => JSON.parse(new TextDecoder().decode(bytes));

/** The provider states other numbers. It signs its false receipt, since it can: data/attacks.json holds such streams and bills. */
const resigned = (name) => async (inputs) => {
  const { stream, bill } = json(inputs["attacks.json"])[name];
  return { ...inputs, "record/stream.sse": utf8(stream), "bill.json": utf8(JSON.stringify(bill)) };
};

async function flipped(inputs) {
  const proof = inputs["bundle/hidden.plonk"].slice(), bundle = json(inputs["bundle/bundle.json"]);
  proof[FLIPPED_BYTE] ^= 1;
  // The bundle lists the new file's digest. A proof that merely arrived damaged would be no evidence against anybody.
  bundle.files["hidden.plonk"] = hex(new Uint8Array(await crypto.subtle.digest("SHA-256", proof)));
  return { ...inputs, "bundle/hidden.plonk": proof, "bundle/bundle.json": utf8(JSON.stringify(bundle)) };
}

async function lost({ "bundle/hidden.plonk": _, ...inputs }) {
  return inputs;
}

/** test.mjs looks for a byte whose change reaches the last pairing check, and fails if this is none. */
export const FLIPPED_BYTE = 500;

/** `fails`: the checks that must catch it. */
export const ATTACKS = {
  move_one: { label: "Bill 47 hidden and 1 visible", apply: resigned("move_one"), fails: ["bill", "scalar"] },
  one_more: { label: "Bill one more hidden token", apply: resigned("one_more"), fails: ["bill", "statement"] },
  system: { label: "Swap the system prompt", apply: resigned("system"), fails: ["commitments", "statement"] },
  byte: { label: "Change one byte of the proof", apply: flipped, fails: ["proof"] },
};
export const ACCIDENT = { label: "Lose the proof file", apply: lost, unsettled: ["proof"] };
