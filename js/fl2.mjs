// How a client calls FlashProve 2's verifier: the words of its command line, the files behind them, and the digest of the pinned key.
// Two calls in one: a yes on a batch counts only beside the yes on the setup proofs of the commitments that it names.

import { H, u32, utf8 } from "./wire.mjs";

export const EXPORT = "export.json";
const PROGRAMS = { weights: "ranges", safeguard: "guard" };
const stacks = (profile) => Object.keys(profile.fl2.commitments);
const toy = (profile) => (profile.fl2.toy ? ["--toy"] : []);
const keep = (stack, kind) => `fl2/keep/${stack}.${kind}`;

export const batch = {
  files: (bundle, profile) => ["fl2/proof", ...stacks(profile).flatMap((stack) => [keep(stack, "proof"), keep(stack, "names")]), ...("fl2/layout" in bundle.files ? ["fl2/layout"] : [])],
  words: (bundle, profile) => [
    "proof.thin", "fl2/proof", "--seal", "proof.seal",
    ...stacks(profile).flatMap((stack) => ["--head", `${stack}=${keep(stack, "proof")}`, "--names", `${stack}=${keep(stack, "names")}`]),
    ...("fl2/layout" in bundle.files ? ["--layout", "fl2/layout"] : []), ...toy(profile), "--export-client-inputs", EXPORT,
  ],
};

export const commitProofs = {
  program: (stack) => PROGRAMS[stack],
  files: (profile) => stacks(profile).flatMap((stack) => [keep(stack, "proof"), keep(stack, "names")]),
  words: (stack, profile) => [`${PROGRAMS[stack]}.thin`, keep(stack, "proof"), "--seal", `${PROGRAMS[stack]}.seal`, "--names", `${stack}=${keep(stack, "names")}`, ...toy(profile)],
};

/** One program of the key, and the files that its call reads beside it. */
export const program = (name, kit, files) => new Map([...Object.entries(kit).filter(([file]) => file.startsWith(`${name}.`)), ...Object.entries(files)]);

/** PROTOCOL.md section 6: names, in order, and SHA-256 of all files of the key. */
export async function keyDigest(kit) {
  const names = Object.keys(kit).sort(), digests = await Promise.all(names.map((name) => crypto.subtle.digest("SHA-256", kit[name])));
  return H("fl2serve.fl2key", u32(names.length), ...names.flatMap((name, i) => [u32(name.length), utf8(name), new Uint8Array(digests[i])]));
}
