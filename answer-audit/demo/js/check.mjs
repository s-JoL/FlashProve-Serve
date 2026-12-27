// The customer's checks. Every one computes from the customer's own record, and the two verifiers run beside each other.
// A check ends in one of three ways, as in PROTOCOL.md section 10: passed, failed (material was complete and is wrong), or
// unsettled (something is missing or this browser lacks a tool). One that needs the result of another is skipped without it.

import { nestedBlock } from "./nested.mjs";
import { tokenizer } from "./text.mjs";
import { batch, commitProofs, keyDigest, program } from "./fl2.mjs";
import { H, ZERO32, batchBlock, hex, lineOf, publicValues, requestBlock, signedPart, unhex, utf8, vecU32 } from "./wire.mjs";

export const FIELDS = ["prompt_public", "hidden_system", "hidden_reasoning", "visible", "cached", "total"];

export const STEPS = [
  ["signature", "The provider signed this receipt"],
  ["request", "The receipt answers the request that you sent"],
  ["tokens", "The visible tokens are the ones that you received"],
  ["commitments", "The hidden texts were fixed before you asked for a proof"],
  ["bill", "The bill matches the tokens"],
  ["batch", "FlashProve 2 accepts the batch that holds your request"],
  ["model", "The weights behind the batch are the ones that you pinned"],
  ["scalar", "Your half of FlashProve 2's equation can be computed"],
  ["statement", "The second proof covers your request, with these numbers"],
  ["proof", "The second proof holds"],
];
export const LABELS = { prompt_public: "Your prompt", hidden_system: "Hidden system prompt", hidden_reasoning: "Hidden reasoning", visible: "Visible reply", total: "Total" };
// What takes long begins first, in threads of its own. The rest is short and runs on the page's thread meanwhile.
const FIRST = ["proof", "batch", "model"];

export class Failed extends Error {}
export class Unsettled extends Error {}
class Skipped extends Error {}

export function must(condition, otherwise) {
  if (!condition) throw new Failed(otherwise);
}

export const sha256 = async (bytes) => hex(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)));
const short = (text) => `${text.slice(0, 10)}…`;
const decode = (bytes) => new TextDecoder("utf-8", { fatal: true }).decode(bytes);
const json = (bytes) => JSON.parse(decode(bytes));

/** Frames, receipt and end of a recorded server-sent event stream. */
export function readStream(raw) {
  const events = decode(raw).split(/\r?\n\r?\n/).filter((x) => x.startsWith("data:")).map((x) => x.slice(5).trim());
  if (events.pop() !== "[DONE]") throw new Unsettled("the recorded stream is cut");
  const chunks = events.map((x) => JSON.parse(x));
  const last = chunks.find((x) => x.fp_receipt);
  if (!last) throw new Unsettled("the recorded stream has no receipt");
  return {
    frames: chunks.flatMap((x) => x.fp?.b ?? []),
    text: chunks.map((x) => x.choices[0]?.delta?.content ?? "").join(""),
    finish: chunks.map((x) => x.choices[0]?.finish_reason).find(Boolean),
    receipt: last.fp_receipt,
  };
}

/** What the page shows before any check: the numbers as the provider states them. */
export function overview(inputs) {
  const { receipt, text, finish } = readStream(inputs["record/stream.sse"]);
  return { receipt, text, finish, request: json(inputs["record/request.body"]), bill: json(inputs["bill.json"]) };
}

/**
 * inputs: the files of data/ by name, as bytes. verifiers: from verifiers.mjs. onStep hears of each check as it ends.
 * began: the time of the click on the clock of performance.now(), from which all times count.
 * Gives {verdict, ms, steps: [{id, title, status, start, ms, says}], counts}.
 */
export async function check(inputs, verifiers, { onStep = () => {}, began = performance.now() } = {}) {
  const got = {}, ended = {};
  const profile = json(inputs["profile/profile.json"]), asked = json(inputs["record/asked.json"]), body = inputs["record/request.body"];
  const bundle = json(inputs["bundle/bundle.json"]), bill = json(inputs["bill.json"]), request = json(body);
  const { receipt, frames, finish, text } = readStream(inputs["record/stream.sse"]);
  const usage = receipt.usage;
  const late=Boolean(inputs["external.json"]);
  if(late){
    if(Object.keys(profile.fl2??{}).length || await sha256(inputs["external.json"])!=="1a0a1df14c01e2aa0166b89c94058f79ec7fc9d5c81352cfd2d202db0b3b1ba8")
      throw new Unsettled("Wrong external key");
    profile.fl2=json(inputs["external.json"]);
  }

  /** The bundle's files by their names, each as the bundle lists it. What was damaged on its way accuses nobody. */
  const take = (names) => {
    const lost = names.filter((name) => !inputs[`bundle/${name}`]);
    if (lost.length) throw new Unsettled(`the file ${lost.join(" and ")} did not arrive, so there is nothing to judge`);
    const whole = Promise.all(names.map(async (name) => {
      if ((await sha256(inputs[`bundle/${name}`])) !== bundle.files[name]) throw new Unsettled(`the file ${name} was damaged on its way`);
    }));
    whole.catch(() => {}); // awaited later, beside the verifier's answer
    return { files: Object.fromEntries(names.map((name) => [name, inputs[`bundle/${name}`]])), whole };
  };
  const folder = `profile/${profile.fl2.key}/`;
  const kit = Object.fromEntries(Object.entries(inputs).filter(([name]) => name.startsWith(folder)).map(([name, bytes]) => [name.slice(folder.length), bytes]));
  const pinnedKey = keyDigest(kit).then((own) => {
    if (own !== profile.fl2.key_digest) throw new Unsettled("FlashProve 2's verifier key on this page is not the one that you pinned");
  });
  pinnedKey.catch(() => {});

  const run = {
    async signature() {
      const key = profile.receipt_keys[receipt.key_id];
      if (!key) throw new Unsettled(`the pinned profile has no key ${receipt.key_id}`);
      if (!globalThis.crypto?.subtle) throw new Unsettled("this page needs a secure context (localhost or https) for WebCrypto");
      const pinned = await sha256(inputs["profile/profile.json"]);
      if (receipt.profile_sha256 !== pinned) throw new Unsettled("the receipt names another model profile than the pinned one");
      let imported;
      try {
        imported = await crypto.subtle.importKey("raw", unhex(key), "Ed25519", false, ["verify"]);
      } catch {
        throw new Unsettled("this browser has no Ed25519 in WebCrypto");
      }
      const message = new Uint8Array([...utf8("fl2serve.stage1\0"), ...signedPart(receipt)]);
      must(await crypto.subtle.verify("Ed25519", imported, unhex(receipt.sig), message), "the signature does not fit the receipt and the pinned key");
      return `Ed25519, under key ${receipt.key_id}, which you pinned before the request. A signature binds the provider to its numbers. It does not make them true.`;
    },

    async request() {
      must(request.model === profile.served_model && receipt.model === profile.id,"Wrong model");
      must(request.fp.client_nonce===asked.client_nonce && request.fp.hand_id===asked.hand_id,"Wrong handshake");
      const own = await sha256(body);
      must(receipt.request_sha256 === own, "the receipt names other request bytes than you sent");
      must(receipt.client_nonce === asked.client_nonce, "the receipt has another nonce than you sent");
      must(receipt.server_seed_commit === asked.server_seed_commit && H("fl2serve.hand", unhex(receipt.server_seed)) === asked.server_seed_commit,
        "the provider's share of the seed is not the one that it committed to before it saw yours");
      must(receipt.seed === H("fl2serve.seed", unhex(receipt.server_seed), unhex(asked.client_nonce), unhex(own)), "the seed does not follow from both shares");
      must(Math.abs(request.temperature * 256 - receipt.temperature) <= 0.5, "the receipt has another temperature than you asked for");
      return `It names the hash of your request. The seed of the model's random choices, ${short(receipt.seed)}, mixes a share of yours with one of the provider's, so neither could pick it.`;
    },

    async tokens() {
      if (receipt.framing !== "bytes-v1") throw new Unsettled("the provider could not frame this reply");
      const raw=inputs["profile/tokenizer.json"];
      const template=utf8(json(inputs["profile/tokenizer_config.json"]).chat_template);
      if(await sha256(raw)!==profile.tokenizer.sha256 || await sha256(template)!==profile.template.sha256)
        throw new Unsettled("Tokenizer or template differs from the pin");
      const vocab=tokenizer(raw);
      const rendered=vocab.prompt(request.messages);
      must(JSON.stringify(rendered)===JSON.stringify(asked.public_prompt),"The recorded public input differs from the rendered request");
      const visible=vocab.rebuild(text,frames,must);
      must(visible.length===receipt.reply_len-receipt.think_len,"Inconsistent number of visible token IDs");
      must(H("fl2serve.visible", vecU32(visible)) === receipt.visible_commit, "the receipt commits to other visible tokens than the stream brought");
      const wanted = asked.public_prompt.length;
      must(receipt.prompt_len - receipt.sys_len === wanted, `your prompt has ${wanted} public tokens, the receipt says ${receipt.prompt_len - receipt.sys_len}`);
      got.visible = visible;
      return `${wanted} in your prompt and ${visible.length} in the reply, read from the ${inputs["record/stream.sse"].length.toLocaleString("en")} bytes that your client recorded.`;
    },

    async commitments() {
      const version = Object.entries(profile.system_prompts).find(([, commit]) => commit === receipt.sys_commit)?.[0];
      if (receipt.sys_len) must(version, `the receipt's system prompt has commitment ${short(receipt.sys_commit)}, which the provider never published`);
      else must(receipt.sys_commit === ZERO32, "there is a commitment to a system prompt of no tokens");
      must((receipt.stream_commit === ZERO32) === (receipt.think_len === 0), "hidden reasoning and its commitment do not go together");
      const system = version ? `The system prompt is version ${version}, whose commitment ${short(receipt.sys_commit)} stood in the profile that you pinned. ` : "";
      return `${system}${receipt.think_len ? `The reasoning has commitment ${short(receipt.stream_commit)} in the signed receipt.` : ""}`;
    },

    async bill(needs) {
      await needs("tokens");
      const own = {
        prompt_public: asked.public_prompt.length, hidden_system: receipt.sys_len, hidden_reasoning: receipt.think_len, visible: got.visible.length,
      };
      own.total = own.prompt_public + own.hidden_system + own.hidden_reasoning + own.visible;
      got.counts = own;
      const wrong = Object.keys(own).filter((name) => own[name] !== bill[name] || own[name] !== usage[name]);
      must(!wrong.length, wrong.map((name) => `${LABELS[name]}: ${bill[name]} billed, ${usage[name]} signed, ${own[name]} counted`).join(". "));
      must(bill.cached === usage.cached && usage.cached <= receipt.prompt_len, "the bill's cached tokens are not those that were signed");
      const limit = Math.min(request.max_completion_tokens ?? request.max_tokens ?? Infinity, profile.max_context - receipt.prompt_len);
      must(receipt.reply_len <= limit, `${receipt.reply_len} reply tokens are billed, but your request allowed ${limit}`);
      must(finish === receipt.finish_reason && (finish !== "length" || receipt.reply_len === limit), "the reply ended otherwise than the receipt says");
      must(finish!=="stop" || profile.tokens.stop.includes(got.visible.at(-1)), "Missing stop token");
      const stop=got.visible.findIndex(token=>profile.tokens.stop.includes(token));
      must(stop<0?finish!=="stop":finish==="stop"&&stop===got.visible.length-1,"Stop boundary differs");
      const prefix=receipt.think_start-receipt.prompt_len;
      must(!receipt.think_len || prefix===0 || (prefix===1&&got.visible[0]===128013),"Unexpected reasoning prefix");
      const after = got.visible[prefix];
      must(!receipt.think_len || after === undefined || profile.forbidden_think.includes(after), "a visible token follows the hidden reasoning without its end mark");
      return `Billed, signed and counted numbers agree in five fields. The sixth, cached (${bill.cached}), is a claim that no proof covers.`;
    },

    async batch() {
      const { files, whole } = take(batch.files(bundle, profile));
      const answer = verifiers.fl2(batch.words(bundle, profile), program("proof", kit, files));
      await Promise.all([whole, pinnedKey]);
      const { said, named, written } = verdictOf(await answer);
      for (const [stack, commitment] of Object.entries(profile.fl2.commitments)) must(named[stack]?.id === commitment, `the batch was proved for other ${stack}`);
      if (!written) throw new Unsettled("FlashProve 2's verifier exported nothing");
      const exported = json(written), line = lineOf(exported, bundle.number);
      must(exported.count === bundle.count && line, `the proof has ${exported.count} requests, the bundle says ${bundle.count}`);
      must(line.vocabulary === (profile.fl2.vocabulary ?? profile.vocabulary), "the batch was proved for another vocabulary");
      Object.assign(got, { exported, line, named, written });
      return `${files["fl2/proof"].length.toLocaleString("en")} bytes, checked by FlashProve 2's own verifier: “${said}”. The padded layout has ${exported.count} positions. This request is at position ${bundle.number + 1}.`;
    },

    async model() {
      const { files, whole } = take(commitProofs.files(profile));
      const answers = Object.keys(profile.fl2.commitments).map(async (stack) => {
        const { named } = verdictOf(await verifiers.fl2(commitProofs.words(stack, profile), program(commitProofs.program(stack), kit, files)));
        must(named[stack]?.id === profile.fl2.commitments[stack], `the setup proof of the ${stack} is about another commitment than the one that you pinned`);
        return [stack, named[stack]];
      });
      const [setup] = await Promise.all([Promise.all(answers), whole, pinnedKey]);
      got.setup = Object.fromEntries(setup);
      return `The provider's setup proofs hold for ${setup.map(([stack, { id }]) => `the ${stack}, ${short(id)}`).join(" and ")}, ${late?'retrospective commitments in the external key file':'the two commitments in your profile'}.`;
    },

    async scalar(needs) {
      await needs("tokens", "batch", "model");
      for (const [stack, { head }] of Object.entries(got.setup)) must(got.named[stack].head === head, `the batch and the setup proof name different copies of the ${stack}`);
      if (bundle.req_id !== receipt.req_id) throw new Unsettled("the bundle is for another request");
      const [first, ...others] = asked.public_prompt; // A key for a class of models has its own number for every model's start token.
      const depth=got.line.depths?.[bundle.number-got.line.first] ?? 0;
      must(bundle.v===1 ? depth===0 : bundle.v===2 && Array.isArray(got.line.depths),"Unexpected guest or layout");
      const row=32*(bundle.number%got.line.spans),shared=32*depth;
      const length=receipt.prompt_len+receipt.reply_len;
      must(shared<=row && shared<receipt.prompt_len && row-shared+length<=got.line.rows+1 &&
        row-shared+length-2+(got.line.closing_lag||0)<got.line.rows,"Invalid shared prefix or length");
      const [grades,hottest]=got.line.listed, m=receipt.reply_len;
      must(receipt.temperature<=hottest && Array.from({length:42},(_,i)=>i).some(i=>{
        const grade=[Math.min([0,4,8,16,32,64,2816][i%7]*(m+128),m*2816),
          Math.min([0,1+Math.floor(m/1024),m][Math.floor(i/7)%3],m),Math.floor(i/21)];
        return (Math.floor(grades/(2**i))%2===1)&&grade.every((x,n)=>x===bundle.score[n]);
      }),"Score is outside the committed schedule");
      got.shared=shared;
      const record = {
        number: bundle.number, score: bundle.score, lid: bundle.lid, public_tokens: [profile.fl2.start_token ?? first, ...others, ...got.visible],
        context: H("fl2serve.context", signedPart(receipt)), forbidden_sys: profile.forbidden_sys, forbidden_think: profile.forbidden_think,
      };
      must(record.public_tokens.every(x=>x>=0&&x<got.line.vocabulary) &&
        (got.line.start==null||record.public_tokens[0]===got.line.start),"Public token outside the model vocabulary");
      for (const name of ["seed", "temperature", "prompt_len", "reply_len", "sys_start", "sys_len", "think_start", "think_len", "sys_commit", "stream_commit"]) {
        record[name] = receipt[name];
      }
      if(bundle.v===2) {
        record.spans=[
          {kind:1,start:receipt.sys_start,len:receipt.sys_len,commit:receipt.sys_commit},
          {kind:3,start:receipt.think_start,len:receipt.think_len,commit:receipt.stream_commit}
        ].filter(s=>s.len);
        for(const k of ["sys_start","sys_len","think_start","think_len","sys_commit","stream_commit"])delete record[k];
      }
      got.record = record;
      got.scalar = settle(await verifiers.build({ op: "scalar", record, export: got.exported })).scalar_public;
      const score = `score ${bundle.score[0]}, ${bundle.score[0] ? "where 0 would mean" : "which means"} that every token was a top choice under the reference rule`;
      return `From ${record.public_tokens.length} public tokens, the seed, ${receipt.reply_len} × ${got.line.vocabulary.toLocaleString("en")} noise terms and FlashProve 2's ${score}. The hidden tokens and a random mask are the other half.`;
    },

    async statement(needs) {
      await needs("scalar");
      const block=bundle.v===2?nestedBlock:requestBlock;
      const own = H("fl2serve.request", block(H("fl2serve.coins", batchBlock(got.exported, got.line, profile)), got.line, got.record, got.scalar));
      got.digest = own;
      must(bundle.digests[bundle.index] === own, `your numbers give the statement ${short(own)}, and the proof is not about it`);
      return `Your numbers give the statement ${short(own)}, which is ${bundle.digests.length > 1 ? `number ${bundle.index + 1} of the ${bundle.digests.length}` : "the one"} that the proof covers.`;
    },

    async proof() {
      const { files: { "hidden.plonk": proof }, whole } = take(["hidden.plonk"]);
      if (!bundle.digests.every((x) => /^[0-9a-f]{64}$/.test(x))) throw new Unsettled("the bundle's list of statements is malformed");
      const key = bundle.v===2?profile.hidden_zk.nested_program_key:profile.hidden_zk.program_key;
      const answer = verifiers.prove({ op: "verify", proof: hex(proof), public_values: publicValues(bundle.digests), program_key: key });
      await whole;
      settle(await answer);
      return `PLONK over BN254, ${proof.length} bytes, made by the pinned program (${short(key)}). It proves ${bundle.digests.length > 1 ? `the ${bundle.digests.length} statements` : "the statement"} in the provider's bundle without disclosing the hidden text. Lengths remain public. Whether yours is there is the check above.`;
    },
  };

  const steps = Object.fromEntries(STEPS.map(([id, title]) => [id, { id, title }]));
  const go = async (id) => {
    const step = steps[id];
    let from = performance.now();
    const needs = async (...others) => {
      for (const other of others) if ((await ended[other]) !== "passed") throw new Skipped(`Not run, since it needs “${steps[other].title}”.`);
      from = performance.now();
    };
    try {
      [step.says, step.status] = [await run[id](needs), "passed"];
    } catch (why) {
      step.status = why instanceof Failed ? "failed" : why instanceof Skipped ? "skipped" : "unsettled";
      step.says = why.message;
    }
    [step.start, step.ms] = [from - began, performance.now() - from];
    onStep(step);
    return step.status;
  };
  // All stand in `ended` before the first one looks for another there.
  for (const id of [...FIRST, ...STEPS.map(([id]) => id).filter((id) => !FIRST.includes(id))]) ended[id] = Promise.resolve().then(() => go(id));
  const statuses = await Promise.all(Object.values(ended));
  // The two hidden lengths are the provider's word until the second proof holds, and holds for them.
  if (got.counts && !["statement", "proof"].every((id) => steps[id].status === "passed")) for (const name of ["hidden_system", "hidden_reasoning", "total"]) got.counts[name] = null;
  const verdict = statuses.includes("failed") ? "REJECTED" : statuses.every((x) => x === "passed") ? "VERIFIED" : "FAULT_OR_UNSETTLED";
  return {
    verdict, ms: performance.now() - began, steps: Object.values(steps), counts: got.counts ?? null, record: got.record ?? null,
    digest: got.digest ?? null, shared: got.shared, exported: got.written ?? null,
  };
}

/** What FL2's verifier said: its last line, and each commitment that it names. Anything but its own NO accuses nobody. */
function verdictOf({ code, lines, written }) {
  const text = lines.filter(Boolean), said = text.at(-1) ?? "";
  if (code === 1 && /^NO\b(?! VERDICT)/.test(said)) throw new Failed(`FlashProve 2's verifier says: ${said.slice(0, 200)}`);
  if (code !== 0 || !said.startsWith("YES")) throw new Unsettled(`FlashProve 2's verifier gave no verdict: ${said.slice(0, 200)}`);
  const named = Object.fromEntries(text.map((line) => line.split(" ")).filter((x) => x.length === 3).map(([stack, id, head]) => [stack, { id, head }]));
  return { said: said.replace(/, 0 requests.*/, ""), named, written: written[0]?.[1] };
}

function settle(answer) {
  if (answer.verdict === "REJECT") throw new Failed(answer.reason);
  if (answer.verdict !== "ACCEPT") throw new Unsettled(answer.reason);
  return answer;
}
