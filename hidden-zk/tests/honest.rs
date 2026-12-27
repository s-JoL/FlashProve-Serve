//! Honest statements hold. Their values come from fl2hz-synth, which has the whole tape and other arithmetic.

use fl2hz_core::block::{proof_digest, request_digest};
use fl2hz_core::input::{join, run, split};
use fl2hz_synth::{build, input, Plan, Shape};
use fl2hz_tests::plan;

const SHAPE: Shape = Shape { prompt: 40, sys: 0, ahead: 0, think: 0, visible: 9, temperature: 0 };

fn holds(plan: &Plan) {
    let batches = [build(plan)];
    let digests = Vec::from_iter(batches[0].cases.iter().map(|x| request_digest(&x.public)));
    let input = input(&batches);
    assert_eq!(split(&join(&input)).as_ref(), Ok(&input));
    assert_eq!(run(&input), Ok(proof_digest(&digests)), "{plan:?}");
}

#[test]
fn all_modes_at_all_temperatures() {
    for temperature in [0, 1, 179, 256, 320] {
        for (sys, think) in [(30, 0), (0, 48), (30, 48), (39, 1), (1, 200)] {
            for (ahead, visible) in [(0, 9), (0, 0), (3, 1), (2, 40)] {
                if think + ahead + visible > 0 {
                    holds(&plan(&[Shape { sys, think, ahead, visible, temperature, ..SHAPE }]));
                }
            }
        }
    }
}

/// The real vocabulary, with a width at which the weights reach past it, and spans that end at each place in a block of rows.
#[test]
fn a_real_vocabulary() {
    for think in [48, 63, 64, 65] {
        let shape = Shape { prompt: 100, sys: 64, think, visible: 3, temperature: 179, ..SHAPE };
        holds(&Plan { vocabulary: 128_256, width: 352, ..plan(&[shape]) });
    }
}

#[test]
fn a_request_that_fills_its_slot() {
    // n = rows + 1: the last token has no row of its own. Only a key without a safeguard has room for it.
    for (visible, think) in [(0, 57), (1, 56)] {
        let mut full = plan(&[Shape { think, visible, temperature: 256, ..SHAPE }]);
        full.guarded = false;
        let mut x = build(&full);
        assert_eq!(x.line.rows, 128);
        x.batch.rh.truncate(3);
        x.line.rows = 96;
        let mut statement = fl2hz_tests::Statement::of(&x, 0);
        // The value without the terms of the rows that were cut off, of which the last token's own is the only one.
        let last = *statement.public.last().filter(|_| visible > 0).unwrap_or_else(|| statement.think.last().unwrap());
        let whole = build(&full).batch;
        let own = fl2hz_core::field::mul(fl2hz_core::field::mul(whole.rh[3], whole.rl[0]), whole.k[0]);
        let own = fl2hz_core::field::mul(own, last.into());
        statement.request.value = fl2hz_core::field::add(statement.request.value, fl2hz_core::field::neg(own));
        statement.link().unwrap();
        statement.run().unwrap();
    }
}

#[test]
fn many_requests_of_several_batches_in_one_proof() {
    let shapes = [(0, 48, 0), (30, 0, 179), (30, 48, 256), (0, 100, 179)]
        .map(|(sys, think, temperature)| Shape { sys, think, temperature, ..SHAPE });
    for (spans, guarded) in [(1, true), (4, true), (5, false)] {
        let batches = [1, 2, 3].map(|seed| build(&Plan { seed, spans, guarded, count: 20 + seed as u32, ..plan(&shapes) }));
        let digests = Vec::from_iter(batches.iter().flat_map(|x| &x.cases).map(|x| request_digest(&x.public)));
        assert_eq!(digests.len(), 12);
        assert_eq!(run(&input(&batches)), Ok(proof_digest(&digests)));
    }
}

#[test]
fn the_client_rebuilds_the_same_blocks_from_its_record_and_the_export() {
    let shapes = [(30, 48, 179), (0, 10, 0)].map(|(sys, think, temperature)| Shape { sys, think, temperature, ..SHAPE });
    let x = build(&Plan { spans: 2, ..plan(&shapes) });
    for (record, case) in x.records().iter().zip(&x.cases) {
        let rebuilt = fl2hz::rebuild(record, &x.export()).unwrap();
        assert!(rebuilt.batch_block == x.batch.encode() && rebuilt.request_block == case.public);
    }
}
