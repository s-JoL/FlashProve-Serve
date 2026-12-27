import { FIELDS, LABELS, STEPS, check, overview } from "./check.mjs";
import { ACCIDENT, ATTACKS, load } from "./evidence.mjs";
import { start } from "./verifiers.mjs";

const NAMES = { ...LABELS, cached: "Cached, of the prompt" };
const WAYS = { ...ATTACKS, lost_proof: ACCIDENT };
const TOLD = {
  move_one: "The provider bills one of the hidden tokens as a visible one, keeps the total, and signs a receipt that says so.",
  one_more: "The provider bills one hidden token more than there were, and signs a receipt that says so.",
  system: "The provider signs a commitment to another system prompt than the one that it had published.",
  byte: "The provider sends a second proof in which one byte differs.",
  lost_proof: "The file with the second proof is not there.",
};
const STATES = { passed: "passed", failed: "failed", unsettled: "could not be checked", skipped: "not run", waiting: "waiting" };
const VERDICTS = { VERIFIED: ["Verified", "passed"], REJECTED: ["Rejected", "failed"], FAULT_OR_UNSETTLED: ["Not settled", "unsettled"] };

const at = (id) => document.getElementById(id);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const time = (ms) => (ms < 0.1 ? "< 0.1 ms" : ms < 10 ? `${ms.toFixed(1)} ms` : `${Math.round(ms).toLocaleString("en")} ms`);

const sentence = (text) => text[0].toUpperCase() + text.slice(1) + (/[.”]$/.test(text) ? "" : ".");

function make(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function showRequest({ receipt, text, request }, profile) {
  const { usage } = receipt, limit = request.max_completion_tokens ?? request.max_tokens;
  at("returned").textContent = `${text.split(/\s+/).filter(Boolean).length} visible words came back.`;
  at("billed").textContent = `${usage.hidden_reasoning} hidden thinking tokens were billed.`;
  document.title = `${at("returned").textContent} ${at("billed").textContent}`;
  at("story").textContent = "Language models read and write text in tokens, pieces about as long as a short word, and providers bill by the token. "
    + `You asked a model a question and allowed it ${plural(limit, "token")} for the reply. It spent ${usage.visible ? usage.hidden_reasoning : `all ${usage.hidden_reasoning}`} on reasoning, which the provider does not show. `
    + `The provider also set a system prompt of ${plural(usage.hidden_system, "token")} ahead of your question, and does not show that either. Both are on the bill.`;
  at("question").textContent = request.messages.map((x) => x.content).join("\n");
  at("reply").replaceChildren(text || make("span", { className: "empty", textContent: "no text" }));
  at("ended").textContent = receipt.finish_reason === "length" ? `at your limit of ${plural(limit, "token")}${usage.visible ? "" : ", while the model was still reasoning"}` : "by the model itself";
  at("settings").textContent = `temperature ${request.temperature}, model profile ${profile.id}, vocabulary of ${profile.vocabulary.toLocaleString("en")} tokens`;
}

function showBill({ receipt, bill }, counts) {
  const parts = FIELDS.slice(0, 4), bar = at("bar");
  bar.replaceChildren(...parts.filter((name) => bill[name]).map((name) => {
    const part = make("span", { className: name, title: `${NAMES[name]}: ${plural(bill[name], "token")}`, textContent: bill[name] / bill.total > 0.06 ? bill[name] : "" });
    part.style.flex = `${bill[name]} 0 0`;
    return part;
  }));
  bar.setAttribute("aria-label", `${bill.total} billed tokens: ${parts.map((name) => `${NAMES[name].toLowerCase()} ${bill[name]}`).join(", ")}`);
  at("fields").replaceChildren(...FIELDS.map((name) => {
    const own = !counts ? "–" : name === "cached" ? "not proved" : counts[name] ?? "not confirmed", differs = typeof own === "number" && own !== bill[name];
    const title = make("th", { scope: "row" }, ...(parts.includes(name) ? [make("span", { className: `key ${name}` })] : []), NAMES[name]);
    return make("tr", {}, title, make("td", { textContent: bill[name] }), make("td", { textContent: receipt.usage[name] }),
      make("td", { textContent: own, className: differs ? "differs" : "" }));
  }));
}

const setIcon = (node, name) => node.querySelector("use").setAttribute("href", `#${name}`);

const rows = new Map(STEPS.map(([id, title]) => {
  const row = make("li", {});
  row.innerHTML = '<svg class="icon" aria-hidden="true"><use></use></svg><span class="title"></span><span class="time"></span><span class="track" aria-hidden="true"><i></i></span><span class="says"></span>';
  row.querySelector(".title").append(title, make("span", { className: "unseen" }));
  return [id, row];
}));

function showStep(id, { status, ms, says } = { status: "waiting" }) {
  const row = rows.get(id), ran = status !== "waiting" && status !== "skipped";
  row.className = status;
  setIcon(row, status);
  row.querySelector(".unseen").textContent = `: ${STATES[status]}`;
  row.querySelector(".time").textContent = ran ? time(ms) : "";
  row.querySelector(".says").textContent = says ? sentence(says) : "";
  row.querySelector("i").style = "";
}

/** Once the total is known: when each check ran. */
function showSpans({ ms: total, steps }) {
  for (const { id, status, start, ms } of steps) {
    if (status !== "skipped") rows.get(id).querySelector("i").style = `left: ${(100 * start) / total}%; width: ${(100 * ms) / total}%`;
  }
}

function showResult({ verdict, ms, steps }, way) {
  const titles = (status) => steps.filter((x) => x.status === status).map((x) => `“${x.title}”`), caught = titles("failed"), open = titles("unsettled");
  const [word, icon] = VERDICTS[verdict], box = at("result");
  box.className = `result ${verdict}`;
  box.dataset.verdict = verdict;
  setIcon(box, icon);
  at("verdict").textContent = `${word} in ${time(ms)}`;
  at("summary").textContent = [
    way && TOLD[way],
    { VERIFIED: `All ${steps.length} checks passed.`, REJECTED: `Caught by ${caught.join(" and ")}.`, FAULT_OR_UNSETTLED: `${open.join(" and ")} could not be checked. The bill is neither confirmed nor refuted, and this accuses nobody. Ask for the file again.` }[verdict],
  ].filter(Boolean).join(" ");
}

async function begin() {
  const fetched = async (name) => {
    const answer = await fetch(name);
    if (!answer.ok) throw new Error(`${name}: HTTP ${answer.status}`);
    return new Uint8Array(await answer.arrayBuffer());
  };
  rows.forEach((_, id) => showStep(id));
  at("steps").append(...rows.values());
  const [{ facts, inputs }, module] = await Promise.all([load((name) => fetched(`data/${name}`)), fetched("fl2/verifier.wasm")]);
  at("draft").textContent = facts.draft;
  at("draft").hidden = !facts.draft;
  at("toy").hidden = !facts.toy_key;
  at("proof-size").textContent = inputs["bundle/hidden.plonk"].length;
  showRequest(overview(inputs), JSON.parse(new TextDecoder().decode(inputs["profile/profile.json"])));
  showBill(overview(inputs));
  at("files").append(...Object.entries(inputs).map(([name, { length }]) => make("li", {}, make("a", { href: `data/${name}`, textContent: name }), ` ${length.toLocaleString("en")} bytes`)));

  const verifiers = start(module);
  await verifiers.ready;
  let busy = false;

  async function run(event, way) {
    if (busy) return;
    busy = true;
    all.forEach((x) => {
      x.setAttribute("aria-disabled", "true");
      x.setAttribute("aria-pressed", x === event.currentTarget);
    });
    const evidence = way ? await WAYS[way].apply(inputs) : inputs, seen = overview(evidence), box = at("result");
    delete box.dataset.verdict;
    box.className = "result";
    setIcon(box, "waiting");
    at("verdict").textContent = "Checking…";
    at("summary").textContent = way ? TOLD[way] : "";
    showBill(seen);
    rows.forEach((_, id) => showStep(id));
    const outcome = await check(evidence, verifiers, { onStep: (step) => showStep(step.id, step), began: event.timeStamp });
    showBill(seen, outcome.counts);
    showSpans(outcome);
    showResult(outcome, way);
    all.forEach((x) => x.setAttribute("aria-disabled", "false"));
    busy = false;
    window.lastOutcome = outcome;
  }

  const buttons = Object.entries(WAYS).map(([way, { label }]) => {
    const button = make("button", { type: "button", id: `way-${way}`, textContent: label, onclick: (event) => run(event, way) });
    at(way in ATTACKS ? "attacks" : "accident").append(button);
    return button;
  });
  const all = [at("verify"), ...buttons];
  at("verify").onclick = (event) => run(event);
  at("verify").setAttribute("aria-disabled", "false");
  at("loading").textContent = "";
  performance.mark("ready");
}

begin().catch((why) => {
  at("loading").textContent = `This page could not start: ${why.message}`;
});
