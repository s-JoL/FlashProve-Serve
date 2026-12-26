// Two distinct batches from the public trial. Role assignment and answer keys
// are retrospective. Keep the archived signed streams, proof slots and IDs.
import {PIN, RECORDS, SELECTION, BATCHES} from "../live/evidence.mjs";
import {verifyBatch} from "../live/verify.mjs";
import {NESTED_PROGRAM_KEY} from "../segments/pins.mjs";
import {open, reader} from "../segments/engine.mjs";
import {initPinned, json} from "../split/verify.mjs";
import {must, sha256, readStream, Unsettled} from "../js/check.mjs";
import {utf8} from "../js/wire.mjs";

export const evaluation = [
  ["efcfe86308f8f178488c382132f3bff7", "walked"],
  ["c76f2ce54c4a9e664d0b670c71ab15b3", "60"],
  ["ca8458576723a27becc875fe39bc4f5b", "苹果"]
];
export const customer = [
  ["877ae41526d658486fcb4d5267f02f46", "3 plus 4 equals 7."],
  ["625a06b022f4b92459e870da3a8ddb6f", "3 plus 4 equals 7."],
  ["95d66fa78dca28b5317c33759095e041", "CLOUD"],
  ["a0a34ea2f3d6f64c9a72057dabc94954", "8"]
];
const rubric = new Map([...evaluation,...customer]);
const hash = value => sha256(utf8(JSON.stringify(value)));
export const controls = ["normal","other-profile","bill","missing","damaged"];

function describe(record) {
  const req = JSON.parse(record.body);
  const {receipt,text} = readStream(utf8(record.stream));
  must(receipt.profile_sha256 === PIN && req.max_tokens === 640 &&
    req.temperature === 0 && receipt.temperature === 0, "Unexpected serving settings");
  return {id:record.id, prompt:req.messages[0].content, text:text.trim(),
    expected:rubric.get(record.id), hidden:receipt.think_len};
}

export async function startReplay(load, progress = () => {}, evaluatorOnly = false) {
  const read = reader(load);
  const raw = await read("proof/records.json");
  const draw = await read("proof/selection.json");
  must(await sha256(raw) === RECORDS && await sha256(draw) === SELECTION, "Wrong archive");
  const records = json(raw), selected = new Set(json(draw));
  const base = await open(read, resolve => initPinned(
    path => path==="profile/profile.json" ? read("proof/profile.json") : resolve(path), PIN, 0));
  const profile = base.profile;
  const identity = {
    profile_sha256:PIN, weights:profile.fl2.commitments.weights,
    safeguard:profile.fl2.commitments.safeguard, fl2_key:profile.fl2.key_digest,
    private_program:NESTED_PROGRAM_KEY, temperature:0, max_tokens:640
  };
  // The profile also commits to the tokenizer, template and receipt key.
  const checked = new Set();
  async function signed(id) {
    const rec = records[id];
    must(selected.has(id) && rec?.id===id, "Unexpected receipt");
    if (!checked.has(id)) {
      must((await base.verify(rec)).verdict==="SIGNED","Invalid signed stream");
      checked.add(id);
    }
    return describe(rec);
  }
  async function batch(n, mode="normal") {
    const sub = async (path,optional) => {
      const file=path.slice(6);
      if (file==="hidden.plonk" && mode==="missing") throw new Unsettled("Missing HiddenZK proof");
      const data=await read("proof/batch-"+n+"/"+file, optional);
      if (file==="hidden.plonk" && mode==="damaged") data[data.length-1]^=1;
      return data;
    };
    const entries=json(await sub("proof/views.json"));
    must(entries.length===BATCHES[n] && new Set(entries.map(e=>e.number)).size===entries.length,
      "Incomplete or duplicate slots");
    const ids=new Set(entries.map(e=>e.id));
    progress("Verifying "+ids.size+" signed streams in batch "+n);
    for (const id of ids) await signed(id);
    const rows=await verifyBatch(base, sub, records, entries, selected, new Set(), progress);
    return new Map(rows.map(row=>[row.id,row]));
  }
  const tested=await batch(1);
  const tasks=[];
  for (const [id,expected] of evaluation) {
    const row=tested.get(id);
    must(row?.verdict==="EXACT","No exact evaluation evidence");
    tasks.push({...describe(records[id]),exact:true,pass:row.text.trim()===expected});
  }
  const anchor={format:"flashprove-demo/1", scope:"retrospective public fixtures",
    identity, batch:1, rule:"trim then exact string equality",tasks};
  const digest=await hash(anchor);
  if (evaluatorOnly) return {anchor,digest};
  const orders=[];
  for (const [id] of customer) {
    must(!tested.has(id),"Reused evaluation record");
    orders.push(await signed(id));
  }
  let validRows;
  async function audit(id,mode="normal",pinned=digest) {
    must(pinned===digest,"Evaluation report changed");
    must(controls.includes(mode) && customer.some(([key])=>key===id),"Unknown check");
    const record=records[id], order=describe(record);
    let offered=await read("proof/profile.json");
    if (mode==="other-profile") {
      // Preserve the name in the supplied profile while changing the commitment.
      const altered=json(offered);
      altered.fl2.commitments.weights="0".repeat(64);
      offered=utf8(JSON.stringify(altered));
    }
    must(await sha256(offered)===identity.profile_sha256,"Same model name, different profile. Refused before checking the reply.");
    if (mode==="bill") {
      const altered=record.stream.split("\n").map(line=>{
        if (!line.startsWith("data: {")) return line;
        const event=JSON.parse(line.slice(6));
        if (!event.fp_receipt) return line;
        event.usage.total_tokens++;
        return "data: "+JSON.stringify(event);
      }).join("\n");
      const check=await base.verify({...record,stream:altered});
      must(check.verdict==="SIGNED","Streamed token total differs from the signed receipt.");
    }
    // Cache only a successfully verified, immutable public batch in this session.
    // Each fault demonstration reads a fresh copy and bypasses the cache.
    if (mode==="missing" || mode==="damaged") await batch(2,mode);
    must(mode==="normal","Control did not produce the expected refusal");
    if (!validRows) validRows=await batch(2);
    const row=validRows.get(id);
    must(row?.id===id && row.text.trim()===order.text,"Wrong response in batch");
    return {evaluation_sha256:digest,identity, batch:2, ...order,
      task_pass:order.text===order.expected,verdict:row.verdict,G:row.G,
      delivered_G:row.delivered_G,offset:row.probed_index,
      delivered:row.delivered_piece, reference:row.reference_piece};
  }
  return {anchor,digest,orders,audit};
}
