import { Failed, Unsettled, must, readStream } from "../js/check.mjs";
import { tokenizer } from "../js/text.mjs";
import { H, signedPart, utf8 } from "../js/wire.mjs";
const [SYSTEM, PAST, THOUGHT] = [1, 2, 3];
const CLIP = 2816;
const P = 2n ** 128n - 9n * 2n ** 32n + 1n;

const count = (x) => Number.isSafeInteger(x) && x >= 0;
const digest = (x) => typeof x === "string" && /^[0-9a-f]{64}$/.test(x);
function settled(condition, otherwise) {
  if (!condition) throw new Unsettled(otherwise);
}

/** What the customer holds of one answer. Call it only on a record that the original verifier has accepted. */
export function sourceOf(record, profile, rawTokenizer) {
  const { receipt, frames, text } = readStream(utf8(record.stream));
  const visible = tokenizer(rawTokenizer).rebuild(text, frames, must);
  const [first, ...others] = record.asked.public_prompt;
  return {
    receipt, visible, context: H("fl2serve.context", signedPart(receipt)),
    tokens: [profile.fl2.start_token ?? first, ...others, ...visible],
  };
}
/** The rules of TurnTape in wire.py. */
export function formed(turn) {
  const { prompt_len: p, reply_len: m, spans, public_tokens: tokens, temperature, seed } = turn;
  settled([p, m, temperature, ...spans.flatMap((s) => [s.start, s.len])].every(count) && p > 0 && m > 0 && spans.length > 0, "Malformed tape");
  let end = 1, kind = 0, hidden = 0;
  for (const s of spans) {
    const [least, most] = s.kind === THOUGHT ? [p, p + m] : [1, p];
    settled([SYSTEM, PAST, THOUGHT].includes(s.kind) && s.kind >= kind && (s.kind !== kind || s.kind === PAST), "Wrong kinds of hidden spans");
    settled(s.len > 0 && s.start >= Math.max(end, least) && s.start + s.len <= most && digest(s.commit), "Misplaced hidden span");
    [end, kind, hidden] = [s.start + s.len, s.kind, hidden + s.len];
  }
  settled(tokens.length === p + m - hidden && tokens.every(count), "The public tokens do not fill the tape");
  settled(temperature <= 320 && digest(seed), "Malformed temperature or seed");
  return turn;
}

/** The form of the export's line, as read_export and Batch in the Python client want it. */
export function lineFormed(line, profile) {
  const element = (x) => typeof x === "string" && /^[0-9a-f]{32}$/.test(x) && BigInt("0x" + x.match(/../g).reverse().join("")) < P;
  const lists = [line.k, line.values, line.rh, line.rl, line.wh, line.wl];
  settled(lists.every((list) => Array.isArray(list) && list.every(element)), "The export has a malformed field element");
  settled([7, 8].includes(line.k.length) && line.rl.length === 32 && line.wl.length > 0 && line.values.length >= line.count &&
    line.wh.length * line.wl.length >= line.vocabulary, "The export has coins of wrong sizes");
  settled([line.first, line.count, line.rows, line.spans, line.vocabulary, line.closing_lag ?? 0].every(count) && line.spans > 0 &&
    Array.isArray(line.listed) && line.listed.length === 2 && line.listed.every(count), "The export has a malformed number");
  settled(Array.isArray(line.depths) && line.depths.length === line.count && line.depths.every(count), "The export lacks a valid depth table");
  must(line.vocabulary === (profile.fl2.vocabulary ?? profile.vocabulary), "The batch was proved for another vocabulary");
  return line;
}

/** Every score [G, K, E] that the key lists for a reply of m tokens. */
export function grades({ listed: [bits] }, m) {
  return Array.from({ length: 42 }, (_, i) => i).filter((i) => Math.floor(bits / 2 ** i) % 2 === 1).map((i) => [
    Math.min([0, 4, 8, 16, 32, 64, CLIP][i % 7] * (m + 128), m * CLIP),
    Math.min([0, 1 + Math.floor(m / 1024), m][Math.floor(i / 7) % 3], m), Math.floor(i / 21),
  ]);
}

/** FL2's own checks of a request's public values, which it can't do for one with hidden tokens. */
export function publicChecks(line, turn, { number, score, lid }) {
  must(line.depths[number - line.first] === 0, "The selected request shares preceding rows");
  const row = 32 * (number % line.spans), length = turn.prompt_len + turn.reply_len;
  must(row + length <= line.rows + 1 && row + length - 2 + (line.closing_lag ?? 0) < line.rows, "The interval does not fit its rows");
  must(line.start == null || turn.public_tokens[0] === line.start, "Wrong start token");
  must(turn.public_tokens.every((x) => x < line.vocabulary), "Public token outside the vocabulary");
  must(turn.temperature <= line.listed[1] && grades(line, turn.reply_len).some((g) => g.every((x, i) => x === score[i])), "Score is not listed");
  must(line.k.length === 8 || /^0+$/.test(lid), "Leaf hash without a safeguard");
}

export { Failed, Unsettled };
