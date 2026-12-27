//! `scalar_public`: FL2's client equation without its hidden tokens and its mask (PROTOCOL.md, section 2), and the
//! checks that verifier/src/requests.rs and functions/ends/rules.py of FlashProve 2 make of a request's public side.

use crate::block::words;
use crate::blake::Blake;
use crate::check::{Drawn, Weights};
use crate::field::{add, mul, Sum};
use crate::lanes::{Lanes, LANES};
use crate::noise::{hash, table};
use crate::{need, Digest, Refused, Request, Result};
use std::sync::atomic::{AtomicU32, Ordering};

/// `context` of a request block: it binds the proof to the client's stage-1 receipt.
pub fn context(receipt: &[u8]) -> Digest {
    Blake::named("fl2serve.context").and(receipt).end()
}

/// 2.75 nats.
const CLIP: u64 = 2816;

/// One input line of FL2's verifier, beside what the batch block has of it.
#[derive(Clone, PartialEq, Debug, Default)]
pub struct Line {
    pub first: u32,
    pub count: u32,
    pub rows: u32,
    /// How many request numbers share a slot.
    pub spans: u32,
    /// The token that every request begins with, if the key names one.
    pub start: Option<u32>,
    /// Whether the line has the mark of a piece, whose seed has all bits 1.
    pub marked: bool,
    /// With a safeguard, how many rows behind the last judged one its question ends.
    pub closing_lag: Option<u32>,
    /// The grades and the top temperature that the key lists.
    pub listed: [u64; 2],
    /// Coins 0 to 7: G, K, token, next token, judged, end, sum over the vocabulary, closing row.
    pub k: Vec<u128>,
}

/// Whether the key lists a grade with this score [G, K, E] for a reply of m tokens.
fn is_listed(score: [u32; 3], m: u64, grades: u64) -> bool {
    let sum = |i: usize| ([0, 4, 8, 16, 32, 64, CLIP][i % 7] * (m + 128)).min(m * CLIP);
    let grade = |i: usize| [sum(i), [0, 1 + m / 1024, m][i / 7 % 3].min(m), i as u64 / 21];
    (0..42).any(|i| grades >> i & 1 == 1 && grade(i) == score.map(u64::from))
}

/// The value that `request.scalar_public` must have. That field, `value` and the digests are not read.
pub fn scalar_public(weights: &Weights, line: &Line, request: &Request, score: [u32; 3]) -> Result<u128> {
    let (batch, x) = (&weights.batch, request);
    let [before, after, ahead, visible] = x.runs()?;
    need(line.rows as usize == 32 * batch.rh.len(), "the row weights are not those of the line")?;
    need(line.k.len() == 7 + usize::from(line.closing_lag.is_some()), "the number of coins is wrong")?;
    need([line.k[2], line.k[3], line.k[6]] == batch.k, "the batch block has other coins than the line")?;
    need(line.first <= x.number && x.number - line.first < line.count, "the line has no such request")?;
    need(line.spans > 0 && x.row0 == 32 * (x.number % line.spans), "the request does not begin at its first span")?;
    need(weights.fits(x), "the request does not fit its rows")?;
    need(line.closing_lag.is_some() || x.lid == [0; 32], "a request has a verdict without a safeguard")?;
    need(is_listed(score, x.reply.into(), line.listed[0]), "the score is not listed")?;
    need(u64::from(x.temperature) <= line.listed[1], "the temperature is not listed")?;
    // The first token is public, since a hidden system prompt starts behind it.
    let start = words(x.public_tokens).next().ok_or(Refused("the first token is hidden"))?;
    need(line.start.is_none_or(|token| token == start), "the request starts with a wrong token")?;
    need(start < batch.vocabulary, "a token is outside the vocabulary")?;

    let row = |t: u32| mul(batch.rh[(x.row0 + t) as usize / 32], batch.rl[(x.row0 + t) as usize % 32]);
    let k = |i: usize| line.k[i];
    let last = x.prompt + x.reply - 2; // the last judged row
    let mut sum = Sum::default();
    sum.add_small(k(0), score[0]);
    sum.add_small(k(1), score[1]);
    sum.add_small(mul(k(5), row(last)), score[2]);
    sum.add_small(mul(k(2), row(0)), start);
    if let Some(lag) = line.closing_lag {
        need(x.row0 + last + lag < line.rows, "the safeguard's question does not fit the rows")?;
        sum.add_small(mul(k(7), row(last + lag)), if line.marked && x.seed == [255; 32] { 3 } else { 1 });
    }

    let drawn = Drawn::of(x);
    let judged = x.prompt - 1..last + 1;
    for (t, noise) in judged.clone().zip(noise_sums(weights, drawn, judged)) {
        sum.add(row(t), add(k(4), mul(k(6), noise)));
    }

    // Every public token counts as a hidden one would.
    let head = if x.sys_len == 0 { [&[][..], &after[4..]] } else { [&before[4..], after] };
    let mut total = sum.value();
    for (tokens, first, reply) in [
        (head[0], 1, None),
        (head[1], x.prompt - head[1].len() as u32 / 4, None),
        (ahead, x.prompt, Some(drawn)),
        (visible, x.prompt + x.reply - visible.len() as u32 / 4, Some(drawn)),
    ] {
        total = add(total, weights.run(tokens, first.max(1), x.row0, reply, &[])?);
    }
    Ok(total)
}

/// For each row t the sum over the vocabulary of w[v] N(t, v).
fn noise_sums(weights: &Weights, drawn: Drawn, rows: std::ops::Range<u32>) -> Vec<u128> {
    if drawn.temperature == 0 {
        return vec![0; rows.len()];
    }
    let scaled = Vec::from_iter((0..65536).map(|i| (table(i) * drawn.temperature / 256) as u16));
    let limbs = Vec::from_iter(weights.batch.wl.iter().map(|x| [0, 32, 64, 96].map(|shift| (x >> shift) as u32)));
    let next = AtomicU32::new(rows.start);
    let work = || {
        let (mut noise, mut done) = (vec![0; weights.batch.vocabulary as usize], Vec::new());
        loop {
            let t = next.fetch_add(1, Ordering::Relaxed);
            if t >= rows.end {
                return done;
            }
            draw(&drawn.seed, t, scaled[..].try_into().unwrap(), &mut noise);
            done.push((t, weigh(&noise, &limbs, &weights.batch.wh)));
        }
    };
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get()).min(rows.len());
    let mut sums = vec![0; rows.len()];
    let done = if threads == 1 {
        work()
    } else {
        std::thread::scope(|scope| {
            let workers = Vec::from_iter((0..threads).map(|_| scope.spawn(work)));
            workers.into_iter().flat_map(|worker| worker.join().unwrap()).collect()
        })
    };
    done.into_iter().for_each(|(t, sum)| sums[(t - rows.start) as usize] = sum);
    sums
}

/// The noise of row t for all tokens.
fn draw(seed: &[u64; 4], t: u32, scaled: &[u16; 65536], noise: &mut [u16]) {
    for (i, out) in noise.chunks_mut(16 * LANES).enumerate() {
        let counters: [u64; LANES] = std::array::from_fn(|lane| u64::from(t) | ((i * LANES + lane) as u64) << 32);
        let words = hash(seed, Lanes::from(counters)).map(<[u64; LANES]>::from);
        let half = |x: [u64; LANES], i: usize| (x[i / 2] >> (i % 2 * 32)) as u32;
        let entries: [[u32; 2 * LANES]; 8] = words.map(|x| std::array::from_fn(|i| entry_in_lanes(half(x, i))));
        for (v, out) in out.iter_mut().enumerate() {
            *out = scaled[entries[v % 16 / 2][v / 16 * 2 + v % 2] as u16 as usize];
        }
    }
}

/// `noise::entry` without a count of leading zeros, which vector instructions lack. As a float, k shows its bit length
/// and the ten bits behind its first; clearing a bit keeps the rounding from a carry.
#[inline(always)]
fn entry_in_lanes(word: u32) -> u32 {
    let a = word.min(!word);
    let k = a.min(a ^ 0x7fff_ffff);
    let top = ((k & !(k >> 12)) as i32 as f32).to_bits() >> 13;
    (a >> 30) << 15 | top.saturating_sub(126 << 10)
}

/// The sum of w[v] noise[v]. A noise is under 2^15, so a digit's sum has room for 2^17 tokens.
fn weigh(noise: &[u16], limbs: &[[u32; 4]], wh: &[u128]) -> u128 {
    let mut total = Sum::default();
    for (noise, &high) in noise.chunks(limbs.len()).zip(wh) {
        let mut low = 0;
        for part in noise.chunks(1 << 16).zip(limbs.chunks(1 << 16)) {
            let mut digits = [0u64; 4];
            for (&n, limb) in part.0.iter().zip(part.1) {
                (0..4).for_each(|i| digits[i] += u64::from(n) * u64::from(limb[i]));
            }
            let [a, b, c, d] = digits.map(u128::from);
            low = add(low, Sum::of(a + (b << 32), c + (d << 32)).value());
        }
        total.add(high, low);
    }
    total.value()
}

#[test]
fn both_ways_to_pick_an_entry_agree() {
    let near = |x: u32| (0..5000).flat_map(move |i| [x.wrapping_add(i), x.wrapping_sub(i)]);
    let powers = (0..32).flat_map(|bit| near(1 << bit)).chain(near(0));
    for word in powers.chain((0..1 << 22).map(|i: u32| i.wrapping_mul(0x9e37_79b1))) {
        assert_eq!(crate::noise::entry(word), entry_in_lanes(word) as usize, "{word}");
    }
}
