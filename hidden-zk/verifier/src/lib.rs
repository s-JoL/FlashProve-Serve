//! The client's checks of FL2-HiddenZK as functions from JSON to JSON, which the command line (main.rs) and the
//! WebAssembly module (fl2hz.mjs) share. example.record.json shows a client's record; the export is what FL2's
//! verifier with patches/flashprove2/0002 writes after its YES.

use fl2hz_core::block::{self, batch_digest, bytes, proof_digest, request_digest};
use fl2hz_core::check::Weights;
use fl2hz_core::client::{context, scalar_public, Line};
use fl2hz_core::{Batch, Digest, Request};
use serde_json::{json, Value};
use sha2::{Digest as _, Sha256};
use sp1_verifier::{PlonkVerifier, PLONK_VK_BYTES};

#[cfg(target_arch = "wasm32")]
mod wasm;

const PINS: &str = include_str!("../../PINS.json");
/// SP1's encoding: the key's first four bytes, exit code, root of the recursion keys, nonce, and gnark's 864 bytes.
const PROOF_BYTES: usize = 964;

/// A check that failed, or inputs that allow no check.
#[derive(Debug, PartialEq, Eq)]
pub enum No {
    Reject(String),
    Fault(String),
}

pub type Answer<T> = Result<T, No>;

fn fault<T>(why: impl ToString) -> Answer<T> {
    Err(No::Fault(why.to_string()))
}

impl From<fl2hz_core::Refused> for No {
    fn from(refused: fl2hz_core::Refused) -> No {
        No::Reject(refused.to_string())
    }
}

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|x| format!("{x:02x}")).collect()
}

pub fn unhex(text: &str) -> Answer<Vec<u8>> {
    let digit = |x: u8| (x as char).to_digit(16).map(|x| x as u8);
    let pair = |x: &[u8]| Some(digit(x[0])? << 4 | digit(*x.get(1)?)?);
    text.as_bytes().chunks(2).map(pair).collect::<Option<_>>().ok_or(No::Fault("a hex string is malformed".into()))
}

/// Reads a field of a JSON object, with its name in any complaint.
struct Field<'a>(&'a Value, &'a str);

impl<'a> Field<'a> {
    fn value(&self) -> Answer<&'a Value> {
        self.0.get(self.1).ok_or_else(|| No::Fault(format!("{} is missing", self.1)))
    }
    fn wrong<T>(&self, x: Option<T>) -> Answer<T> {
        x.ok_or_else(|| No::Fault(format!("{} is malformed", self.1)))
    }
    fn list(&self) -> Answer<&'a Vec<Value>> {
        self.wrong(self.value()?.as_array())
    }
    fn int(&self) -> Answer<u32> {
        self.wrong(as_u32(self.value()?))
    }
    fn ints(&self) -> Answer<Vec<u32>> {
        self.wrong(self.list()?.iter().map(as_u32).collect())
    }
    /// A number, or null for None.
    fn maybe(&self) -> Answer<Option<u32>> {
        if self.value()?.is_null() { Ok(None) } else { self.int().map(Some) }
    }
    fn bytes(&self) -> Answer<Vec<u8>> {
        unhex(self.wrong(self.value()?.as_str())?)
    }
    fn digest(&self) -> Answer<Digest> {
        self.wrong(self.bytes()?.try_into().ok())
    }
    fn digests(&self) -> Answer<Vec<Digest>> {
        self.wrong(self.list()?.iter().map(|x| unhex(x.as_str()?).ok()?.try_into().ok()).collect())
    }
    fn elements(&self) -> Answer<Vec<u128>> {
        self.wrong(self.list()?.iter().map(as_element).collect())
    }
}

fn as_u32(x: &Value) -> Option<u32> {
    x.as_u64()?.try_into().ok()
}

fn as_element(x: &Value) -> Option<u128> {
    let x = u128::from_le_bytes(unhex(x.as_str()?).ok()?.try_into().ok()?);
    (x < fl2hz_core::field::P).then_some(x)
}

pub struct Rebuilt {
    pub batch_block: Vec<u8>,
    pub request_block: Vec<u8>,
    pub scalar_public: u128,
    pub value: u128,
}

/// The public blocks of a request, from the client's record and the export alone.
pub fn rebuild(record: &Value, export: &Value) -> Answer<Rebuilt> {
    let own = |name| Field(record, name);
    let number = own("number").int()?;
    let holds = |line: &&Value| {
        let [first, count] = ["first", "count"].map(|name| line[name].as_u64().unwrap_or(0));
        (first..first + count).contains(&number.into())
    };
    let Some(line) = Field(export, "lines").list()?.iter().find(holds) else {
        return Err(No::Reject(format!("the batch has no request {number}")));
    };
    let of = |name| Field(line, name);
    let k = of("k").elements()?;
    let (&[_, _, k2, k3, _, _, k6] | &[_, _, k2, k3, _, _, k6, _]) = &k[..] else {
        return fault("k is malformed");
    };
    let batch = Batch {
        count: Field(export, "count").int()?,
        root: Field(export, "batch_root").digest()?,
        k: [k2, k3, k6],
        vocabulary: of("vocabulary").int()?,
        rh: of("rh").elements()?,
        rl: of("rl").elements()?,
        wh: of("wh").elements()?,
        wl: of("wl").elements()?,
        forbidden_sys: own("forbidden_sys").ints()?,
        forbidden_think: own("forbidden_think").ints()?,
    };
    let listed: Option<Vec<_>> = of("listed").list()?.iter().map(Value::as_u64).collect();
    let line = Line {
        first: of("first").int()?,
        count: of("count").int()?,
        rows: of("rows").int()?,
        spans: of("spans").int()?,
        start: of("start").maybe()?,
        marked: of("marked").wrong(line["marked"].as_bool())?,
        closing_lag: of("closing_lag").maybe()?,
        listed: of("listed").wrong(listed.and_then(|x| x.try_into().ok()))?,
        k,
    };
    let values = of("values").list()?;
    let value = of("values").wrong(values.get((number - line.first) as usize).and_then(as_element))?;
    let score: [u32; 3] = own("score").wrong(own("score").ints()?.try_into().ok())?;
    let tokens = bytes(&own("public_tokens").ints()?);

    let batch_block = batch.encode();
    let weights = Weights::new(Batch::decode(&batch_block)?);
    let mut request = Request {
        batch_digest: batch_digest(&batch_block),
        number,
        row0: 32 * (number % line.spans.max(1)),
        lid: own("lid").digest()?,
        value,
        scalar_public: 0,
        temperature: own("temperature").int()?,
        seed: own("seed").digest()?,
        prompt: own("prompt_len").int()?,
        reply: own("reply_len").int()?,
        sys_start: own("sys_start").int()?,
        sys_len: own("sys_len").int()?,
        think_start: own("think_start").int()?,
        think_len: own("think_len").int()?,
        public_tokens: &tokens,
        sys_commit: own("sys_commit").digest()?,
        stream_commit: own("stream_commit").digest()?,
        context: own("context").digest()?,
    };
    request.scalar_public = scalar_public(&weights, &line, &request, score)?;
    Ok(Rebuilt { batch_block, request_block: request.encode(), scalar_public: request.scalar_public, value })
}

/// The 32 bytes that the proof must have committed: `own` stands at `index` among the digests of all its requests.
pub fn placed(own: &Digest, digests: &[Digest], index: usize) -> Answer<Digest> {
    if digests.get(index) != Some(own) {
        return Err(No::Reject("the request's own digest is not at its index in the proof's list".into()));
    }
    Ok(proof_digest(digests))
}

pub fn program_key() -> String {
    let pins: Value = serde_json::from_str(PINS).expect("PINS.json");
    pins["program_key"].as_str().expect("a program key").into()
}

/// SP1's PLONK verifier under its own key for 6.10.0, for a proof that the program committed these bytes and ended well.
pub fn verify_plonk(proof: &[u8], public_values: &[u8], program_key: &str) -> Answer<()> {
    if proof.len() != PROOF_BYTES {
        return fault(format!("the proof has {} bytes in place of {PROOF_BYTES}", proof.len()));
    }
    if public_values.len() != 32 {
        return fault("the public values are not 32 bytes");
    }
    let key = program_key.strip_prefix("0x").map(unhex);
    if !matches!(key, Some(Ok(key)) if key.len() == 32) {
        return fault("the program key is not 0x and 64 hex digits");
    }
    // An assertion inside SP1's verifier is a refusal too.
    match std::panic::catch_unwind(|| PlonkVerifier::verify(proof, public_values, program_key, &PLONK_VK_BYTES)) {
        Ok(Ok(())) => Ok(()),
        Ok(Err(why)) => Err(No::Reject(format!("the PLONK proof does not verify: {why}"))),
        Err(_) => Err(No::Reject("the PLONK proof does not verify: an assertion failed".into())),
    }
}

/// One call: {"op": "scalar" | "block" | "digest" | "verify" | "commit" | "pins", ...}. README.md lists the fields.
/// The answer always has a "verdict": ACCEPT, REJECT (a check failed) or FAULT (nothing could be checked).
pub fn call(input: &Value) -> Value {
    let (verdict, reason) = match answer(input) {
        Ok(mut answer) => {
            answer["verdict"] = "ACCEPT".into();
            return answer;
        }
        Err(No::Reject(why)) => ("REJECT", why),
        Err(No::Fault(why)) => ("FAULT", why),
    };
    json!({"verdict": verdict, "reason": reason})
}

fn answer(input: &Value) -> Answer<Value> {
    let of = |name| Field(input, name);
    let rebuilt = || rebuild(of("record").value()?, of("export").value()?);
    let element = |x: u128| hex(&x.to_le_bytes());
    match of("op").value()?.as_str() {
        Some("scalar") => rebuilt().map(|x| json!({"scalar_public": element(x.scalar_public), "value": element(x.value)})),
        Some("block") => rebuilt().map(|x| {
            json!({
                "batch_block": hex(&x.batch_block), "request_block": hex(&x.request_block),
                "batch_digest": hex(&batch_digest(&x.batch_block)), "digest": hex(&request_digest(&x.request_block)),
                "scalar_public": element(x.scalar_public), "value": element(x.value),
            })
        }),
        Some("digest") => {
            let public = placed(&of("digest").digest()?, &of("digests").digests()?, of("index").int()? as usize)?;
            Ok(json!({"public_values": hex(&public)}))
        }
        Some("verify") => {
            // Either the record and the export, or 32 bytes for which the caller answers.
            let (public, digest) = if input.get("record").is_some() {
                let digest = request_digest(&rebuilt()?.request_block);
                (placed(&digest, &of("digests").digests()?, of("index").int()? as usize)?.to_vec(), Some(hex(&digest)))
            } else {
                (of("public_values").bytes()?, None)
            };
            let key = match input.get("program_key") {
                None => program_key(),
                Some(_) => of("program_key").wrong(input["program_key"].as_str())?.into(),
            };
            verify_plonk(&of("proof").bytes()?, &public, &key)?;
            Ok(json!({"public_values": hex(&public), "digest": digest, "program_key": key}))
        }
        Some("commit") => {
            let tokens = || of("tokens").ints().map(|x| bytes(&x));
            let commit = match of("kind").value()?.as_str() {
                Some("system") => block::system_commit(&of("salt").digest()?, &tokens()?),
                Some("think") => block::think_commit(&of("salt").digest()?, &tokens()?),
                Some("visible") => block::visible_commit(&tokens()?),
                Some("context") => context(&of("bytes").bytes()?),
                _ => return fault("kind is not system, think, visible or context"),
            };
            Ok(json!({"commit": hex(&commit)}))
        }
        Some("pins") => {
            let key = hex(&Sha256::digest(*PLONK_VK_BYTES));
            Ok(json!({"pins": serde_json::from_str::<Value>(PINS).expect("PINS.json"), "plonk_vk_sha256": key}))
        }
        _ => fault("op is not scalar, block, digest, verify, commit or pins"),
    }
}

#[test]
fn the_embedded_keys_are_the_pinned_ones() {
    let answer = call(&json!({"op": "pins"}));
    assert_eq!(answer["plonk_vk_sha256"], answer["pins"]["plonk_vk_sha256"]);
    assert_eq!(answer["pins"]["noise_table_sha256"], hex(&Sha256::digest(fl2hz_core::noise::TABLE)));
}
