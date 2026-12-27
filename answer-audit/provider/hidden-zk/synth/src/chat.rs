//! A synthetic chat whose turns share spans, laid in one slot as FL2 lays a nested one (its spec/ENDS.md, section 7).

use crate::{export, full_value, hex, path, plain, score, special, tree, Case, Plan, Random, Receipt, LAG, STOP, THINK_END};
use fl2hz_core::block::{batch_digest, bytes, system_commit, think_commit, words};
use fl2hz_core::{client::Line, Batch};
use fl2hz_nested_core::{check::Weights, client::scalar_public, Kind, Request, Secret, Span, Text};
use serde_json::{json, Value};

/// Lengths in tokens, the same for each turn. An answer begins with </think> and ends with the end of the text.
#[derive(Clone, Copy, Debug)]
pub struct Chat {
    pub turns: u32,
    pub system: u32,
    pub question: u32,
    pub think: u32,
    pub answer: u32,
    pub temperature: u32,
    /// Whether earlier thoughts stay in the prompt, hidden. Else the history lacks them, as chat templates have it between
    /// user turns, and a turn shares the prompt of the one before.
    pub keep: bool,
}

/// The template's tokens between question and reply. The last of them only open a reply: without the thought, the history lacks them too.
const HEADER: u32 = 4;
const OPENING: u32 = 2;

pub struct Instance {
    pub line: Line,
    /// For each number how deep its span lies: of a turn's first span, how many it shares.
    pub depths: Vec<u32>,
    pub batch: Batch,
    pub texts: Vec<Vec<u8>>,
    pub cases: Vec<Case>,
}

struct Turn {
    tape: Vec<u32>,
    prompt: u32,
    /// The hidden spans, each with the place of its text.
    spans: Vec<(Span, u32)>,
    number: u32,
    shared: u32,
}

/// Of the plan it takes seed, vocabulary, width, rows, guarded, tokens and, rounded up to whole slots, count.
pub fn build(plan: &Plan, chat: &Chat) -> Instance {
    let (mut random, mut at) = (Random { seed: plan.seed, count: 0 }, 0);
    let special = special(plan.vocabulary);
    let mut draw = |n: u32| Vec::from_iter((0..n).map(|_| random.word(plan, &mut at)));
    let (mut texts, mut turns, mut depths) = (Vec::new(), Vec::<Turn>::new(), Vec::new());
    let mut hide = |kind: Kind, start: usize, text: &[u32]| {
        let (system, salt, tokens) = (kind == Kind::System, plain(&[b"salt", &(texts.len() as u32).to_le_bytes()]), bytes(text));
        let commit = if system { system_commit(&salt, &tokens) } else { think_commit(&salt, &tokens) };
        texts.push(Text::encode(system, &salt, &tokens));
        (Span { kind, start: start as u32, len: text.len() as u32, commit }, texts.len() as u32 - 1)
    };

    let mut history = [vec![special.start], draw(chat.system)].concat();
    let mut hidden = if chat.system == 0 { vec![] } else { vec![hide(Kind::System, 1, &history[1..])] };
    for _ in 0..chat.turns {
        let mut tape = [history, draw(chat.question + HEADER)].concat();
        let (prompt, think, mut answer) = (tape.len(), draw(chat.think), draw(chat.answer));
        answer[0] = special.start + THINK_END;
        answer[chat.answer as usize - 1] = special.start + STOP;
        let mut spans = hidden.clone();
        if chat.think > 0 {
            spans.push(hide(Kind::Think, prompt, &think));
        }
        tape.extend([&think[..], &answer].concat());
        // What the gateway tells FL2 as "common": how much of the earlier tape this turn may share.
        let common = |x: &Turn| if chat.keep { x.tape.len() as u32 } else { x.prompt - OPENING };
        let shared = turns.last().map_or(0, |x| common(x).min(prompt as u32 - 1) / 32);
        let number = depths.len() as u32;
        depths.extend(shared..(tape.len() as u32 + LAG).div_ceil(32));
        history = if chat.keep { tape.clone() } else { [&tape[..prompt - OPENING as usize], &answer].concat() };
        if chat.keep {
            hidden = Vec::from_iter(spans.iter().map(|(x, text)| {
                (Span { kind: if x.kind == Kind::System { x.kind } else { Kind::Past }, ..*x }, *text)
            }));
        }
        turns.push(Turn { tape, prompt: prompt as u32, spans, number, shared: 32 * shared });
    }

    let spans = (depths.len() as u32).max(plan.rows.div_ceil(32));
    let count = plan.count.next_multiple_of(spans);
    depths.resize(count as usize, 0);
    let (line, mut batch) = random.line(plan, 32 * spans, spans, count);
    let mut leaves = Vec::from_iter((0..count).map(|_| random.bytes::<32>()));
    let receipts = Vec::from_iter(turns.iter().map(|x| {
        let receipt = random.receipt(plan.guarded);
        leaves[x.number as usize] = receipt.leaf(&x.tape, x.prompt as usize, chat.temperature);
        receipt
    }));
    let tree = tree(leaves);
    batch.root = tree[tree.len() - 1][0];

    let (digest, weights) = (batch_digest(&batch.encode()), Weights::new(batch.clone()));
    let cases = turns.iter().zip(receipts).map(|(turn, receipt)| {
        let (n, row0) = (turn.tape.len() as u32, 32 * turn.number);
        let is_public = |t: &u32| !turn.spans.iter().any(|(x, _)| (x.start..x.end()).contains(t));
        let public = bytes(&Vec::from_iter((0..n).filter(is_public).map(|t| turn.tape[t as usize])));
        let score = score(n - turn.prompt);
        let mut request = Request {
            batch_digest: digest,
            number: turn.number,
            row0,
            shared: turn.shared,
            lid: receipt.lid,
            value: full_value(&line, &batch, &turn.tape, turn.prompt as usize, [row0, turn.shared], &receipt, chat.temperature, score),
            scalar_public: 0,
            temperature: chat.temperature,
            seed: receipt.seed,
            prompt: turn.prompt,
            reply: n - turn.prompt,
            spans: turn.spans.iter().map(|x| x.0).collect(),
            public_tokens: &public,
            context: plain(&[b"fl2serve.context", b"synthetic", &turn.number.to_le_bytes()]),
        };
        request.scalar_public = scalar_public(&weights, &line, Some(&depths), &request, score).expect("a well-formed turn");
        let (texts, path) = (bytes(&Vec::from_iter(turn.spans.iter().map(|x| x.1))), path(&tree, turn.number as usize));
        let Receipt { name, salt, mask, blind, .. } = receipt;
        Case { public: request.encode(), secret: Secret { name, salt, mask, blind, texts: &texts, path: &path }.encode(), score }
    });
    let cases = cases.collect();
    Instance { line, depths, batch, texts, cases }
}

impl Instance {
    /// The version 2 guest's input for this chat alone.
    pub fn input(&self) -> Vec<Vec<u8>> {
        let count = |n: usize| (n as u32).to_le_bytes().to_vec();
        let mut input = [vec![count(self.texts.len())], self.texts.clone(), vec![count(1), self.batch.encode(), count(self.cases.len())]].concat();
        self.cases.iter().for_each(|case| input.extend([case.public.clone(), case.secret.clone()]));
        input
    }

    fn requests(&self) -> impl Iterator<Item = Request<'_>> {
        self.cases.iter().map(|case| Request::decode(&case.public).unwrap())
    }

    /// In the shape of the export with patches/flashprove2-v2/nested/0001-export-depths.
    pub fn export(&self) -> Value {
        let mut export = export(&self.line, &self.batch, self.requests().map(|x| (x.number, x.value)));
        export["lines"][0]["depths"] = json!(self.depths);
        export
    }

    /// The client's records (hidden-zk/verifier/README.md).
    pub fn records(&self) -> Vec<Value> {
        let span = |x: &Span| json!({"kind": x.kind as u32, "start": x.start, "len": x.len, "commit": hex(&x.commit)});
        let record = |(x, case): (Request, &Case)| {
            json!({
                "number": x.number, "lid": hex(&x.lid), "score": case.score, "temperature": x.temperature, "seed": hex(&x.seed),
                "prompt_len": x.prompt, "reply_len": x.reply, "shared": x.shared, "spans": Vec::from_iter(x.spans.iter().map(span)),
                "public_tokens": Vec::from_iter(words(x.public_tokens)), "context": hex(&x.context),
                "forbidden_sys": self.batch.forbidden_sys, "forbidden_think": self.batch.forbidden_think,
            })
        };
        self.requests().zip(&self.cases).map(record).collect()
    }
}
