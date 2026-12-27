//! The statement: every turn's hidden tokens are those of FL2's request commitment and of the published commitments,
//! none is forbidden, and they complete FL2's client equation for a turn that shares its first `shared` rows.

use crate::block::{Kind, Request, Secret, Text};
use fl2hz_core::blake::{climb, Blake};
use fl2hz_core::block::{batch_digest, proof_digest, request_digest, words};
use fl2hz_core::check::{Drawn, Weights as Flat};
use fl2hz_core::field::add;
use fl2hz_core::noise::seed_words;
use fl2hz_core::{need, Batch, Digest, Refused, Result};

/// `next` hands out the input's byte strings: the hidden texts, then the batches with their turns. Returns the digest
/// to commit, which is formed as in version 1.
pub fn check(mut next: impl FnMut() -> Result<Vec<u8>>) -> Result<Digest> {
    let number = |bytes: Vec<u8>| bytes.try_into().map(u32::from_le_bytes).map_err(|_| Refused("a count is not a u32"));
    let blocks = (0..number(next()?)?).map(|_| next()).collect::<Result<Vec<_>>>()?;
    let texts = blocks.iter().map(|block| Text::decode(block)).collect::<Result<Vec<_>>>()?;
    let mut digests = Vec::new();
    for _ in 0..number(next()?)? {
        let block = next()?;
        let (weights, digest) = (Weights::new(Batch::decode(&block)?), batch_digest(&block));
        for _ in 0..number(next()?)? {
            let (public, secret) = (next()?, next()?);
            weights.check(&digest, &texts, &Request::decode(&public)?, &Secret::decode(&secret)?)?;
            digests.push(request_digest(&public));
        }
    }
    need(!digests.is_empty(), "the proof is of no request")?;
    Ok(proof_digest(&digests))
}

/// Version 1's weights twice. A row that an earlier turn owns has no term for its next token, so `plain`, which has
/// k3 = 0, is right for a token under a shared row and for the first one behind them.
pub struct Weights {
    pub own: Flat,
    plain: Flat,
}

impl Weights {
    pub fn new(batch: Batch) -> Weights {
        let [k2, _, k6] = batch.k;
        Weights { plain: Flat::new(Batch { k: [k2, 0, k6], ..batch.clone() }), own: Flat::new(batch) }
    }

    /// What the tokens from position `first` on add to the turn's value. A shared token has the weight of the row at its
    /// position, and one of the turn's own that of the row where it lies.
    fn run(&self, x: &Request, tokens: &[u8], first: u32, reply: Option<Drawn>, forbidden: &[u32]) -> Result<u128> {
        // The first token behind the shared rows. Of a turn that shares nothing, no token stands behind a shared row.
        let border = if x.shared == 0 { 0 } else { x.shared + 1 };
        let cut = |position: u32| tokens.len().min(4 * position.saturating_sub(first) as usize);
        let (before, high) = tokens.split_at(cut(border));
        let (low, middle) = before.split_at(cut(x.shared));
        let own = x.row0 - x.shared;
        let sums = [
            self.plain.run(low, first, 0, None, forbidden)?,
            self.plain.run(middle, first.max(x.shared), own, None, forbidden)?,
            self.own.run(high, first.max(border), own, reply, forbidden)?,
        ];
        Ok(sums.into_iter().fold(0, add))
    }

    fn check(&self, digest: &Digest, texts: &[Text], x: &Request, secret: &Secret) -> Result<()> {
        let batch = &self.own.batch;
        need(x.batch_digest == *digest, "the request names another batch block")?;
        let runs = x.runs()?;
        need(x.number < batch.count, "the batch has no such request")?;
        self.fits(x)?;
        need(x.temperature <= 320, "the temperature is over 320")?;
        need(words(x.public_tokens).all(|v| v < batch.vocabulary), "a token is outside the vocabulary")?;
        need(secret.texts.len() == 4 * x.spans.len(), "each hidden span needs one text")?;
        need(secret.blind[40..] == [0; 20], "the receipt's reply part does not end in zeros")?;

        // The seal hashes the tape in its order, so the hidden texts go into it as the spans come.
        let mut seal = Blake::new()
            .and(&secret.salt).and(&secret.mask.to_le_bytes()).and(&Blake::new().and(&secret.blind).end_tagged(23))
            .and(&(x.prompt + 9).to_le_bytes()).and(&x.seed).and(&x.temperature.to_le_bytes());
        let (mut told, mut at) = (add(x.scalar_public, secret.mask), 0);
        for ((span, i), ahead) in x.spans.iter().zip(words(secret.texts)).zip(&runs) {
            let text = texts.get(i as usize).ok_or(Refused("a hidden span names no text"))?;
            need(text.system == (span.kind == Kind::System), "a hidden span has a text of another kind")?;
            need(text.tokens.len() as u64 == 4 * u64::from(span.len), "the number of hidden tokens is not the stated one")?;
            need(text.commit == span.commit, "the hidden tokens are not the committed ones")?;
            seal = tape(tape(seal, x, at, ahead), x, span.start, text.tokens);
            at = span.end();
            let forbidden = if text.system { &batch.forbidden_sys } else { &batch.forbidden_think };
            let drawn = (span.kind == Kind::Think).then(|| Drawn { seed: seed_words(&x.seed), temperature: x.temperature });
            told = add(told, self.run(x, text.tokens, span.start, drawn, forbidden)?);
        }
        let seal = tape(seal, x, at, runs[x.spans.len()]).end_tagged(6);
        let leaf = Blake::new().and(&seal).and(&secret.name).and(&x.lid).end_tagged(22);
        let (root, rest) = climb(leaf, x.number, batch.count, secret.path).ok_or(Refused("the path is too short"))?;
        need(rest.is_empty(), "the path is too long")?;
        need(root == batch.root, "the request is not the one in the batch")?;
        need(told == x.value, "the hidden tokens do not complete the client equation")
    }

    /// As FL2's line `input` demands: the shared rows lie ahead in the slot, some token of the prompt is the turn's own,
    /// and its own tokens fit the rows. The rows up to the last but one token score the next.
    pub fn fits(&self, x: &Request) -> Result<()> {
        need(x.row0 % 32 == 0 && x.shared % 32 == 0, "a request begins at a span")?;
        need(x.shared <= x.row0 && x.shared < x.prompt, "the request shares too much")?;
        let end = u64::from(x.row0 - x.shared) + u64::from(x.prompt) + u64::from(x.reply);
        need(end <= 32 * self.own.batch.rh.len() as u64 + 1, "the request does not fit its rows")
    }
}

/// Hashes the tokens from position `at` on. The seal has the reply's length between the prompt and the reply.
fn tape(seal: Blake, x: &Request, at: u32, tokens: &[u8]) -> Blake {
    let end = at + tokens.len() as u32 / 4;
    if at < x.prompt && x.prompt <= end {
        let (prompt, reply) = tokens.split_at(4 * (x.prompt - at) as usize);
        seal.and(prompt).and(&x.reply.to_le_bytes()).and(reply)
    } else {
        seal.and(tokens)
    }
}
