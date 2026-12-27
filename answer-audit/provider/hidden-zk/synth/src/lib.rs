//! Synthetic batches. The value of a request is FL2's equation (spec/ENDS.md, sections 2 to 4) taken literally over the
//! whole tape, in big integers and with another BLAKE2b, so that it shares no arithmetic with the code under test.

use fl2hz_core::block::{batch_digest, bytes, system_commit, think_commit};
use fl2hz_core::check::Weights;
use fl2hz_core::client::{scalar_public, Line};
use fl2hz_core::{noise::TABLE, Batch, Digest, Request, Secret};
use num_bigint::BigInt;
use serde_json::{json, Value};

pub mod chat;

#[derive(Clone, Copy, Debug)]
pub struct Shape {
    pub prompt: u32,
    pub sys: u32,
    pub ahead: u32,
    pub think: u32,
    pub visible: u32,
    pub temperature: u32,
}

#[derive(Clone, Debug)]
pub struct Plan {
    pub seed: u64,
    pub vocabulary: u32,
    /// The length of wl.
    pub width: u32,
    /// At least so many rows; more if a request needs them.
    pub rows: u32,
    pub spans: u32,
    /// The requests of the whole batch, of which `shapes` are the ones with a hidden part.
    pub count: u32,
    pub guarded: bool,
    pub shapes: Vec<Shape>,
    /// Token numbers to take in place of random ones, from the start and again and again.
    pub tokens: Option<Vec<u32>>,
}

/// One FL2 batch: the shared block, and for each hidden request its two blocks and what a client records of it.
pub struct Instance {
    pub line: Line,
    pub batch: Batch,
    pub cases: Vec<Case>,
}

pub struct Case {
    pub public: Vec<u8>,
    pub secret: Vec<u8>,
    pub score: [u32; 3],
}

const LAG: u32 = 24;

struct Random {
    seed: u64,
    count: u64,
}

impl Random {
    fn bytes<const N: usize>(&mut self) -> [u8; N] {
        self.count += 1;
        let text = format!("fl2hz-synth {} {}", self.seed, self.count);
        blake2b_simd::blake2b(text.as_bytes()).as_bytes()[..N].try_into().unwrap()
    }
    fn below(&mut self, n: u32) -> u32 {
        (u64::from_le_bytes(self.bytes()) % u64::from(n)) as u32
    }
    fn element(&mut self) -> u128 {
        u128::from_le_bytes(self.bytes()) % fl2hz_core::field::P
    }
    fn elements(&mut self, n: u32) -> Vec<u128> {
        (0..n).map(|_| self.element()).collect()
    }

    /// The coins of one input line that has all requests of the batch, whose root is still to be set.
    fn line(&mut self, plan: &Plan, rows: u32, spans: u32, count: u32) -> (Line, Batch) {
        let special = special(plan.vocabulary);
        let line = Line {
            first: 0,
            count,
            rows,
            spans,
            start: Some(special.start),
            marked: plan.guarded,
            closing_lag: plan.guarded.then_some(LAG),
            listed: [(1 << 42) - 1, 320],
            k: self.elements(7 + u32::from(plan.guarded)),
        };
        let batch = Batch {
            count,
            root: [0; 32],
            k: [line.k[2], line.k[3], line.k[6]],
            vocabulary: plan.vocabulary,
            rh: self.elements(rows / 32),
            rl: self.elements(32),
            wh: self.elements(plan.vocabulary.div_ceil(plan.width)),
            wl: self.elements(plan.width),
            forbidden_sys: special.clone().collect(),
            forbidden_think: vec![special.start + STOP, special.start + THINK_END],
        };
        (line, batch)
    }

    /// The next text token: that of the plan's list at place `at`, or any that is not special.
    fn word(&mut self, plan: &Plan, at: &mut usize) -> u32 {
        let special = special(plan.vocabulary);
        let given = plan.tokens.as_ref().map(|list| list[*at % list.len()]);
        *at += 1;
        given.filter(|x| *x < special.start).unwrap_or_else(|| self.below(special.start))
    }

    fn receipt(&mut self, guarded: bool) -> Receipt {
        let (seed, name, salt) = (self.bytes(), self.bytes(), self.bytes());
        let lid = if guarded { self.bytes() } else { [0; 32] };
        let (mask, mut blind) = (self.element(), self.bytes::<60>());
        blind[40..].fill(0);
        Receipt { seed, name, salt, lid, mask, blind }
    }
}

/// What a request's seal has beside the tape.
struct Receipt {
    seed: Digest,
    name: Digest,
    salt: [u8; 40],
    lid: Digest,
    mask: u128,
    blind: [u8; 60],
}

impl Receipt {
    fn leaf(&self, tape: &[u32], prompt: usize, temperature: u32) -> Digest {
        let own = [&self.salt[..], &self.mask.to_le_bytes()].concat();
        let head = [&(prompt as u32 + 9).to_le_bytes()[..], &self.seed, &temperature.to_le_bytes()].concat();
        let reply = (tape.len() - prompt) as u32;
        let text = [bytes(&tape[..prompt]), reply.to_le_bytes().to_vec(), bytes(&tape[prompt..])].concat();
        let seal = tagged(&[&own, &tagged(&[&self.blind], 23), &head, &text], 6);
        tagged(&[&seal, &self.name, &self.lid], 22)
    }
}

fn plain(pieces: &[&[u8]]) -> Digest {
    blake2b_simd::blake2b(&pieces.concat()).as_bytes()[..32].try_into().unwrap()
}

/// H(bytes; tag) of spec/MACHINE.md, section 1.
fn tagged(pieces: &[&[u8]], tag: u8) -> Digest {
    let bytes = pieces.concat();
    if bytes.len() % 2 == 0 { plain(&[&bytes, &[tag]]) } else { plain(&[&bytes, &[0, tag + 128]]) }
}

/// The special tokens: the last ids of the vocabulary, as in Llama 3. The first is BOS, the second the end of the text.
pub fn special(vocabulary: u32) -> std::ops::Range<u32> {
    vocabulary - (vocabulary / 8).min(256)..vocabulary
}
const STOP: u32 = 1;
const THINK_END: u32 = 14;

pub fn build(plan: &Plan) -> Instance {
    let mut random = Random { seed: plan.seed, count: 0 };
    let special = special(plan.vocabulary);
    assert!(special.len() > THINK_END as usize && plan.shapes.len() <= plan.count as usize, "too small a vocabulary or batch");
    let length = |x: &Shape| x.prompt + x.ahead + x.think + x.visible;
    // The numbers of the hidden requests, spread over the batch.
    let numbers = Vec::from_iter((0..plan.shapes.len()).map(|i| (i * plan.count as usize / plan.shapes.len()) as u32));
    let longest = numbers.iter().zip(&plan.shapes).map(|(i, x)| 32 * (i % plan.spans) + length(x)).max().unwrap();
    let rows = (longest + LAG).next_multiple_of(32).max(plan.rows);
    let (line, mut batch) = random.line(plan, rows, plan.spans, plan.count);

    let mut leaves = Vec::from_iter((0..plan.count).map(|_| random.bytes::<32>()));
    let mut drafts = Vec::new();
    let mut at = 0;
    for (&number, shape) in numbers.iter().zip(&plan.shapes) {
        // Only the places set below hold special tokens.
        let mut tape = Vec::from_iter((0..length(shape)).map(|_| random.word(plan, &mut at)));
        let (p, n) = (shape.prompt as usize, tape.len());
        tape[0] = special.start;
        if shape.visible > 1 {
            tape[n - shape.visible as usize] = special.start + THINK_END;
        }
        if shape.visible > 0 {
            tape[n - 1] = special.start + STOP;
        }
        let sys_start = if shape.sys == 0 { 0 } else { 1 + random.below(shape.prompt - shape.sys) };
        let think_start = if shape.think == 0 { 0 } else { shape.prompt + shape.ahead };
        let spans = [(sys_start, shape.sys), (think_start, shape.think)].map(|(a, l)| a as usize..(a + l) as usize);
        let public = Vec::from_iter((0..n).filter(|t| !spans.iter().any(|x| x.contains(t))).map(|t| tape[t]));
        let [sys, think] = spans.map(|x| bytes(&tape[x]));

        let receipt = random.receipt(plan.guarded);
        let salts = [random.bytes::<32>(), random.bytes::<32>()];
        leaves[number as usize] = receipt.leaf(&tape, p, shape.temperature);

        let score = score(shape.ahead + shape.think + shape.visible);
        let value = full_value(&line, &batch, &tape, p, [number % plan.spans * 32, 0], &receipt, shape.temperature, score);
        drafts.push((number, *shape, public, [sys, think], [sys_start, think_start], receipt, salts, score, value));
    }
    let tree = tree(leaves);
    batch.root = tree[tree.len() - 1][0];

    let (digest, weights) = (batch_digest(&batch.encode()), Weights::new(batch.clone()));
    let cases = drafts.into_iter().map(|draft| {
        let (number, shape, public, [sys, think], starts, receipt, salts, score, value) = draft;
        let Receipt { seed, name, salt, lid, mask, blind } = receipt;
        let tokens = bytes(&public);
        let mut request = Request {
            batch_digest: digest,
            number,
            row0: number % plan.spans * 32,
            lid,
            value,
            scalar_public: 0,
            temperature: shape.temperature,
            seed,
            prompt: shape.prompt,
            reply: shape.ahead + shape.think + shape.visible,
            sys_start: starts[0],
            sys_len: shape.sys,
            think_start: starts[1],
            think_len: shape.think,
            public_tokens: &tokens,
            sys_commit: if sys.is_empty() { [0; 32] } else { system_commit(&salts[0], &sys) },
            stream_commit: if think.is_empty() { [0; 32] } else { think_commit(&salts[1], &think) },
            context: plain(&[b"fl2serve.context", b"synthetic", &number.to_le_bytes()]),
        };
        request.scalar_public = scalar_public(&weights, &line, &request, score).expect("a well-formed request");
        let path = path(&tree, number as usize);
        let [sys_salt, think_salt] = salts;
        let secret = Secret { name, salt, mask, blind, sys_salt, think_salt, sys: &sys, think: &think, path: &path };
        Case { public: request.encode(), secret: secret.encode(), score }
    });
    Instance { cases: cases.collect(), line, batch }
}

/// The second grade, with the end confirmed, for a reply of m tokens.
fn score(m: u32) -> [u32; 3] {
    [(4 * (m + 128)).min(m * 2816), 0, 1]
}

fn tree(leaves: Vec<Digest>) -> Vec<Vec<Digest>> {
    let mut levels = vec![leaves];
    while levels[levels.len() - 1].len() > 1 {
        let pairs = levels[levels.len() - 1].chunks(2);
        let next = pairs.map(|x| if let [a, b] = x { plain(&[a, b]) } else { x[0] }).collect();
        levels.push(next);
    }
    levels
}

fn path(tree: &[Vec<Digest>], leaf: usize) -> Vec<u8> {
    let sibling = |(i, level): (usize, &Vec<Digest>)| level.get((leaf >> i) ^ 1).copied();
    tree[..tree.len() - 1].iter().enumerate().filter_map(sibling).flatten().collect()
}

/// value = mask + k0 G + k1 K + k7 (1 + 2 marked) r[closing row]
///       + sum over all rows t of r[t] (k2 x_t + k3 x_(t+1) + k4 judged + k5 end + k6 sum over v of w[v] D(t, v)).
/// The first `shared` tokens lie in rows of earlier turns: each has the row of its position and the term k2 x_t alone.
#[allow(clippy::too_many_arguments)]
fn full_value(
    line: &Line, batch: &Batch, tape: &[u32], prompt: usize, [row0, shared]: [u32; 2], receipt: &Receipt, temperature: u32, score: [u32; 3],
) -> u128 {
    let (seed, shared) = (&receipt.seed, shared as usize);
    // Token t of the turn's own lies in row ahead + t.
    let ahead = row0 as usize - shared;
    let k = Vec::from_iter(line.k.iter().map(|&x| BigInt::from(x)));
    let r = |row: usize| BigInt::from(batch.rh[row / 32]) * batch.rl[row % 32];
    let prime = (BigInt::from(1) << 128) - (BigInt::from(9) << 32) + 1;
    let (n, x) = (tape.len(), |t: usize| tape.get(t).copied().unwrap_or(0));
    let width = batch.wl.len();
    let w = Vec::from_iter((0..batch.vocabulary as usize).map(|v| {
        let w: BigInt = BigInt::from(batch.wh[v / width]) * batch.wl[v % width] % &prime;
        let w = u128::try_from(w).unwrap();
        [w as u64, (w >> 64) as u64].map(i128::from)
    }));
    let [g, far, end] = score;
    let mut value = &k[0] * g + &k[1] * far + receipt.mask;
    if let Some(lag) = line.closing_lag {
        assert!(!line.marked || *seed != [255; 32]);
        value += &k[7] * r(ahead + n - 2 + lag as usize);
    }
    let judged = Vec::from_iter(prompt - 1..n - 1);
    let threads = std::thread::available_parallelism().map_or(4, |n| n.get());
    let sums: Vec<BigInt> = std::thread::scope(|scope| {
        let part = |rows: Vec<usize>| {
            let w = &w;
            scope.spawn(move || Vec::from_iter(rows.into_iter().map(|t| over_vocabulary(w, seed, t, tape[t + 1], temperature))))
        };
        let parts = Vec::from_iter(judged.chunks(judged.len().div_ceil(threads)).map(|rows| part(rows.to_vec())));
        parts.into_iter().flat_map(|x| x.join().unwrap()).collect()
    });
    (0..shared).for_each(|t| value += r(t) * &k[2] * x(t));
    for t in shared..line.rows as usize - ahead {
        let mut row = &k[2] * x(t) + &k[3] * x(t + 1);
        if prompt - 1 <= t && t + 2 <= n {
            row += &k[4] + &k[6] * &sums[t + 1 - prompt];
        }
        if t + 2 == n {
            row += &k[5] * end;
        }
        value += r(ahead + t) * row;
    }
    u128::try_from(((value % &prime) + &prime) % &prime).unwrap()
}

/// The sum of w[v] D(t, v), where D(t, v) = N(t, v) - N(t, next) + (1 if v < next).
fn over_vocabulary(w: &[[i128; 2]], seed: &Digest, t: usize, next: u32, temperature: u32) -> BigInt {
    let sixteen = |block: u32| {
        let hash = blake2b_simd::blake2b(&[&seed[..], &(t as u32).to_le_bytes(), &block.to_le_bytes(), &[64]].concat());
        let word = |i: usize| u32::from_le_bytes(hash.as_bytes()[4 * i..4 * i + 4].try_into().unwrap());
        std::array::from_fn::<i128, 16, _>(|i| {
            let a = word(i).min(u32::MAX - word(i)) as u64;
            let (side, k) = (a / (1 << 30), a.min((1 << 31) - 1 - a));
            let e = u64::from(64 - k.leading_zeros());
            let index = ((side << 15) + (e << 10) + (((k << 11) / (1 << e)) % 1024)) as usize;
            i128::from(u32::from(u16::from_le_bytes([TABLE[2 * index], TABLE[2 * index + 1]])) * temperature / 256)
        })
    };
    let own = if temperature == 0 { 0 } else { sixteen(next / 16)[next as usize % 16] };
    let mut sum = [0i128; 2];
    for (block, w) in w.chunks(16).enumerate() {
        let noise = if temperature == 0 { [0; 16] } else { sixteen(block as u32) };
        for (i, w) in w.iter().enumerate() {
            let d = noise[i] - own + i128::from(((16 * block + i) as u32) < next);
            sum[0] += w[0] * d;
            sum[1] += w[1] * d;
        }
    }
    BigInt::from(sum[0]) + (BigInt::from(sum[1]) << 64)
}

/// The guest's input for these batches in one proof.
pub fn input(batches: &[Instance]) -> Vec<Vec<u8>> {
    let mut input = vec![(batches.len() as u32).to_le_bytes().to_vec()];
    for x in batches {
        input.extend([x.batch.encode(), (x.cases.len() as u32).to_le_bytes().to_vec()]);
        x.cases.iter().for_each(|case| input.extend([case.public.clone(), case.secret.clone()]));
    }
    input
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|x| format!("{x:02x}")).collect()
}

/// In the shape of patches/flashprove2's export of a verified batch. `given` has the values of some numbers.
fn export(line: &Line, batch: &Batch, given: impl Iterator<Item = (u32, u128)>) -> Value {
    let list = |x: &[u128]| Vec::from_iter(x.iter().map(|x| hex(&x.to_le_bytes())));
    let mut values = vec![hex(&[0; 16]); line.count as usize];
    given.for_each(|(number, value)| values[number as usize] = hex(&value.to_le_bytes()));
    json!({
        "synthetic": "not the export of an FL2 proof",
        "program_sha256": hex(&[0; 32]), "batch_root": hex(&batch.root), "count": batch.count,
        "lines": [{
            "first": line.first, "count": line.count, "rows": line.rows, "vocabulary": batch.vocabulary, "spans": line.spans,
            "start": line.start, "marked": line.marked, "closing_lag": line.closing_lag, "listed": line.listed,
            "k": list(&line.k), "rh": list(&batch.rh), "rl": list(&batch.rl), "wh": list(&batch.wh), "wl": list(&batch.wl), "values": values,
        }],
    })
}

impl Instance {
    pub fn export(&self) -> Value {
        let requests = self.cases.iter().map(|case| Request::decode(&case.public).unwrap());
        export(&self.line, &self.batch, requests.map(|x| (x.number, x.value)))
    }

    /// The clients' records (hidden-zk/verifier/example.record.json).
    pub fn records(&self) -> Vec<Value> {
        let record = |case: &Case| {
            let x = Request::decode(&case.public).unwrap();
            json!({
                "number": x.number, "lid": hex(&x.lid), "score": case.score, "temperature": x.temperature,
                "seed": hex(&x.seed), "prompt_len": x.prompt, "reply_len": x.reply, "sys_start": x.sys_start,
                "sys_len": x.sys_len, "think_start": x.think_start, "think_len": x.think_len,
                "public_tokens": Vec::from_iter(fl2hz_core::block::words(x.public_tokens)),
                "sys_commit": hex(&x.sys_commit), "stream_commit": hex(&x.stream_commit), "context": hex(&x.context),
                "forbidden_sys": self.batch.forbidden_sys, "forbidden_think": self.batch.forbidden_think,
            })
        };
        self.cases.iter().map(record).collect()
    }
}
