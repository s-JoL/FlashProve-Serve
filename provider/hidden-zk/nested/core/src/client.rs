//! `scalar_public` of a nested turn, from version 1's: the turn's whole history is one flat request from row 0 on under
//! the weights rh[..h] and rh[row0 / 32..], but for the next-token terms, which shared rows do not have.

use crate::block::{Kind, Request};
use crate::check::Weights;
use fl2hz_core::block::{bytes, words};
use fl2hz_core::client::Line;
use fl2hz_core::field::{add, mul, neg, Sum};
use fl2hz_core::{need, Batch, Refused, Result};

/// `depths` has for each request of the line the number of spans that it shares; None is the line of a flat layout.
/// The fields `scalar_public` and `value` of the request and its digests are not read.
pub fn scalar_public(weights: &Weights, line: &Line, depths: Option<&[u32]>, x: &Request, score: [u32; 3]) -> Result<u128> {
    let batch = &weights.own.batch;
    need(line.rows as usize == 32 * batch.rh.len(), "the row weights are not those of the line")?;
    let place = x.number.checked_sub(line.first).filter(|i| *i < line.count).ok_or(Refused("the line has no such request"))?;
    let depth = depths.map_or(Some(0), |list| list.get(place as usize).copied()).ok_or(Refused("a depth is missing"))?;
    need(line.spans > 0 && x.row0 == 32 * (x.number % line.spans), "the request does not begin at its first span")?;
    need(x.shared % 32 == 0 && x.shared / 32 == depth, "the request does not share what the batch says")?;
    weights.fits(x)?;

    // The tape without the turn's own thought, and with zeros at the hidden places of the prompt, where they add nothing.
    let runs = x.runs()?;
    let mut tokens = Vec::from_iter(words(runs[0]));
    for (span, behind) in x.spans.iter().zip(&runs[1..]) {
        if span.kind != Kind::Think {
            tokens.resize(tokens.len() + span.len as usize, 0);
        }
        tokens.extend(words(behind));
    }
    let mut next = Sum::default();
    for t in 1..=x.shared as usize {
        next.add_small(mul(batch.rh[(t - 1) / 32], batch.rl[(t - 1) % 32]), tokens[t]);
    }

    let own = x.spans.last().filter(|span| span.kind == Kind::Think);
    // Version 1 wants something hidden: a turn without a thought of its own hides its first span there.
    let system = if own.is_none() { x.spans.first() } else { None };
    if let Some(span) = system {
        tokens.drain(span.start as usize..span.end() as usize);
    }
    let rh = [&batch.rh[..x.shared as usize / 32], &batch.rh[x.row0 as usize / 32..]].concat();
    let line = Line { spans: 1, rows: 32 * rh.len() as u32, ..line.clone() };
    let request = fl2hz_core::Request {
        number: x.number, row0: 0, lid: x.lid, temperature: x.temperature, seed: x.seed, prompt: x.prompt, reply: x.reply,
        sys_start: system.map_or(0, |span| span.start), sys_len: system.map_or(0, |span| span.len),
        think_start: own.map_or(0, |span| span.start), think_len: own.map_or(0, |span| span.len),
        public_tokens: &bytes(&tokens),
        ..Default::default()
    };
    let flat = fl2hz_core::check::Weights::new(Batch { rh, ..batch.clone() });
    let whole = fl2hz_core::client::scalar_public(&flat, &line, &request, score)?;
    Ok(add(whole, neg(mul(batch.k[1], next.value()))))
}
