//! The statement (PROTOCOL.md, sections 3 to 5): for every request, the hidden tokens are those of FL2's request
//! commitment and of the published commitments, none is forbidden, and they complete FL2's client equation.

use crate::blake::{climb, Blake};
use crate::block::{batch_digest, proof_digest, request_digest, system_commit, think_commit, words};
use crate::field::{add, mul, neg, Sum};
use crate::noise::{noise, seed_words};
use crate::{need, Batch, Digest, Refused, Request, Result, Secret};

/// `next` hands out the input's byte strings. Returns the digest to commit.
pub fn check(mut next: impl FnMut() -> Result<Vec<u8>>) -> Result<Digest> {
    let number = |bytes: Vec<u8>| bytes.try_into().map(u32::from_le_bytes).map_err(|_| Refused("a count is not a u32"));
    let mut digests = Vec::new();
    for _ in 0..number(next()?)? {
        let block = next()?;
        let (batch, digest) = (Weights::new(Batch::decode(&block)?), batch_digest(&block));
        for _ in 0..number(next()?)? {
            let (public, secret) = (next()?, next()?);
            batch.check(&digest, &Request::decode(&public)?, &Secret::decode(&secret)?)?;
            digests.push(request_digest(&public));
        }
    }
    need(!digests.is_empty(), "the proof is of no request")?;
    Ok(proof_digest(&digests))
}

/// A batch block with the products that all of its tokens use.
pub struct Weights {
    pub batch: Batch,
    /// Row 32 h + l has the weight rh[h] rl[l]. By l, what multiplies token t + 1 in the block h of row t:
    /// itself, the sum of w ahead of it, and its noise. In row 31 the token's own row lies in the next block,
    /// where `first` multiplies it.
    token: [u128; 32],
    first: u128,
    below: [u128; 32],
    noise: [u128; 32],
    /// Sums of wl, and those of wh times the sum of wl.
    low: Vec<u128>,
    high: Vec<u128>,
}

/// What a run of reply tokens needs for the noise.
#[derive(Clone, Copy)]
pub struct Drawn {
    pub seed: [u64; 4],
    pub temperature: u32,
}

impl Drawn {
    pub fn of(request: &Request) -> Drawn {
        Drawn { seed: seed_words(&request.seed), temperature: request.temperature }
    }
}

impl Weights {
    pub fn new(batch: Batch) -> Weights {
        let sums = |list: &[u128], by: u128| {
            let mut sums = vec![0];
            list.iter().for_each(|&x| sums.push(add(sums[sums.len() - 1], mul(x, by))));
            sums
        };
        let low = sums(&batch.wl, 1);
        let high = sums(&batch.wh, low[batch.wl.len()]);
        // The weights may reach past the vocabulary, but no sum does.
        let all = ahead(&batch, &low, &high, batch.vocabulary);
        let ([k2, k3, k6], rl) = (batch.k, &batch.rl);
        let own = |l: usize| if l < 31 { mul(k2, rl[l + 1]) } else { 0 };
        Weights {
            token: core::array::from_fn(|l| add(mul(k3, rl[l]), own(l))),
            first: mul(k2, rl[0]),
            below: core::array::from_fn(|l| mul(k6, rl[l])),
            noise: core::array::from_fn(|l| neg(mul(mul(k6, rl[l]), all))),
            batch,
            low,
            high,
        }
    }

    /// The tokens x_first, ... of a request, summed: k2 r[t] x_t + k3 r[t-1] x_t, and for those of the reply
    /// also k6 r[t-1] (the sum of w ahead of x_t - the sum of all w times N(t-1, x_t)).
    pub fn run(&self, tokens: &[u8], first: u32, row0: u32, reply: Option<Drawn>, forbidden: &[u32]) -> Result<u128> {
        // A request may fill the slot, and its last token then has no row of its own.
        let block = |row: u32| self.batch.rh.get(row as usize / 32).copied().unwrap_or(0);
        let (mut total, mut sum, mut t) = (0, Sum::default(), first - 1);
        for v in words(tokens) {
            need(v < self.batch.vocabulary, "a token is outside the vocabulary")?;
            need(allowed(v, forbidden), "a forbidden token is hidden")?;
            let l = t as usize % 32;
            sum.add_small(self.token[l], v);
            if let Some(drawn) = reply {
                sum.add(self.below[l], ahead(&self.batch, &self.low, &self.high, v));
                if drawn.temperature > 0 {
                    sum.add_small(self.noise[l], noise(&drawn.seed, t, v, drawn.temperature));
                }
            }
            if l == 31 {
                total = add(total, mul(block(row0 + t), sum.value()));
                sum = Sum::default();
                sum.add_small(self.first, v);
            }
            t += 1;
        }
        Ok(add(total, mul(block(row0 + t), sum.value())))
    }

    fn check(&self, digest: &Digest, x: &Request, secret: &Secret) -> Result<()> {
        let batch = &self.batch;
        need(x.batch_digest == *digest, "the request names another batch block")?;
        let [before, after, ahead, visible] = x.runs()?;
        need(x.number < batch.count, "the batch has no such request")?;
        need(x.row0 % 32 == 0 && self.fits(x), "the request does not fit its rows")?;
        need(x.temperature <= 320, "the temperature is over 320")?;
        need(words(x.public_tokens).all(|v| v < batch.vocabulary), "a token is outside the vocabulary")?;

        let opens = |tokens: &[u8], n: u32, commit: Digest, open: fn(&Digest, &[u8]) -> Digest, salt| {
            need(tokens.len() as u64 == 4 * u64::from(n), "the number of hidden tokens is not the stated one")?;
            let expected = if n == 0 { [0; 32] } else { open(salt, tokens) };
            need(expected == commit, "the hidden tokens are not the committed ones")
        };
        opens(secret.sys, x.sys_len, x.sys_commit, system_commit, &secret.sys_salt)?;
        opens(secret.think, x.think_len, x.stream_commit, think_commit, &secret.think_salt)?;

        need(secret.blind[40..] == [0; 20], "the receipt's reply part does not end in zeros")?;
        let seal = Blake::new()
            .and(&secret.salt).and(&secret.mask.to_le_bytes()).and(&Blake::new().and(&secret.blind).end_tagged(23))
            .and(&(x.prompt + 9).to_le_bytes()).and(&x.seed).and(&x.temperature.to_le_bytes())
            .and(before).and(secret.sys).and(after)
            .and(&x.reply.to_le_bytes()).and(ahead).and(secret.think).and(visible)
            .end_tagged(6);
        let leaf = Blake::new().and(&seal).and(&secret.name).and(&x.lid).end_tagged(22);
        let (root, rest) = climb(leaf, x.number, batch.count, secret.path).ok_or(Refused("the path is too short"))?;
        need(rest.is_empty(), "the path is too long")?;
        need(root == batch.root, "the request is not the one in the batch")?;

        let think = self.run(secret.think, x.think_start.max(1), x.row0, Some(Drawn::of(x)), &batch.forbidden_think)?;
        let sys = self.run(secret.sys, x.sys_start.max(1), x.row0, None, &batch.forbidden_sys)?;
        let told = [x.scalar_public, sys, think, secret.mask].into_iter().fold(0, add);
        need(told == x.value, "the hidden tokens do not complete the client equation")
    }

    /// The rows 0 to n - 2 score the next token.
    pub fn fits(&self, x: &Request) -> bool {
        let n = u64::from(x.prompt) + u64::from(x.reply);
        u64::from(x.row0) + n <= 32 * self.batch.rh.len() as u64 + 1
    }
}

/// The sum of w[u] over all u < v, which may be p too large.
#[inline(always)]
fn ahead(batch: &Batch, low: &[u128], high: &[u128], v: u32) -> u128 {
    let width = batch.wl.len() as u32;
    let (h, l) = ((v / width) as usize, (v % width) as usize);
    let mut sum = Sum::of(high[h] as u64 as u128, high[h] >> 64);
    if l > 0 {
        sum.add(batch.wh[h], low[l]);
    }
    sum.nearly()
}

/// `forbidden` rises. Most tokens lie outside its range.
#[inline(always)]
fn allowed(v: u32, forbidden: &[u32]) -> bool {
    let within = forbidden.first().is_some_and(|&x| x <= v) && forbidden.last().is_some_and(|&x| v <= x);
    !within || forbidden.binary_search(&v).is_err()
}
