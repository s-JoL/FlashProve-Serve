//! Attacks on the statement. Each starts from an honest request and, unless it says otherwise, plays the strongest
//! provider: the client's blocks and public scalar follow the false claim, and the secrets fit it as well as they can.
//! Every one must fail at the check that is there to stop it.

use fl2hz_core::block::{bytes, proof_digest, system_commit, think_commit};
use fl2hz_core::field::{add, mul, neg, P};
use fl2hz_core::{input, Result};
use fl2hz_synth::{build, special, Shape};
use fl2hz_tests::{plan, Statement, PLAN};

const ANOTHER_BATCH: &str = "the request is not the one in the batch";
const NOT_COMMITTED: &str = "the hidden tokens are not the committed ones";
const EQUATION: &str = "the hidden tokens do not complete the client equation";
const COUNT: &str = "the number of hidden tokens is not the stated one";
const PUBLIC_COUNT: &str = "the number of public tokens is wrong";
const FORBIDDEN: &str = "a forbidden token is hidden";
const BLOCK: &str = "the request names another batch block";
const SYS_PLACE: &str = "the hidden system prompt lies outside the prompt";
const THINK_PLACE: &str = "the hidden reasoning lies outside the reply";
const VOCABULARY: &str = "a token is outside the vocabulary";

fn honest(visible: u32, temperature: u32) -> Statement {
    let shape = Shape { prompt: 40, sys: 20, ahead: 0, think: 48, visible, temperature };
    let statement = Statement::of(&build(&plan(&[shape, shape])), 1);
    assert!(statement.run().is_ok());
    statement
}

/// Commits to the hidden tokens as they now are.
fn recommit(x: &mut Statement) {
    x.request.sys_commit = system_commit(&x.secret.sys_salt, &bytes(&x.sys));
    x.request.stream_commit = think_commit(&x.secret.think_salt, &bytes(&x.think));
}

type Change = fn(&mut Statement);

fn refused(visible: u32, attacks: &[(&str, &str, Change)]) {
    for temperature in [0, 179, 256] {
        for (name, reason, change) in attacks {
            let mut x = honest(visible, temperature);
            let reply = x.request.reply;
            change(&mut x);
            if x.request.reply != reply {
                // The same grade for the false length, or else the client stops there.
                x.score[0] = (4 * (x.request.reply + 128)).min(x.request.reply * 2816);
            }
            // The client may already stop at its own checks, for the same reason.
            let outcome: Result<_> = x.link().and_then(|()| x.run());
            assert_eq!(outcome.map_err(|x| x.0), Err(*reason), "{name}, temperature {temperature}");
        }
    }
}

#[test]
fn a_false_count() {
    refused(0, &[
        ("48/0 told as 47/1, the last token shown", NOT_COMMITTED, |x| {
            x.request.think_len -= 1;
            x.public.push(x.think.pop().unwrap());
        }),
        ("48/0 told as 47/1, 48 tokens opened", COUNT, |x| {
            x.request.think_len -= 1;
            x.public.push(x.think[47]);
        }),
        ("48/0 told as 47/1, another token shown, committed anew", ANOTHER_BATCH, |x| {
            x.request.think_len -= 1;
            x.think.pop();
            x.public.push(5);
            recommit(x);
        }),
        ("one more hidden token, not in the commitment", COUNT, |x| {
            x.request.think_len += 1;
            x.request.reply += 1;
        }),
        ("one more hidden token, committed anew", ANOTHER_BATCH, |x| {
            x.request.think_len += 1;
            x.request.reply += 1;
            x.think.push(5);
            recommit(x);
        }),
        ("one more hidden token in the reply as proved", THINK_PLACE, |x| x.request.think_len += 1),
        ("one more system token, committed anew", ANOTHER_BATCH, |x| {
            x.request.sys_len += 1;
            x.request.prompt += 1;
            x.request.think_start += 1;
            x.sys.push(5);
            recommit(x);
        }),
        ("one token fewer hidden", ANOTHER_BATCH, |x| {
            x.request.think_len -= 1;
            x.request.reply -= 1;
            x.think.pop();
            recommit(x);
        }),
    ]);
    // The tape is the proved one, but the hidden span takes in the token behind it.
    let longer: Change = |x| {
        x.request.think_len += 1;
        x.think.push(x.public.remove(20));
        recommit(x);
    };
    refused(1, &[("the end of the text told as reasoning", FORBIDDEN, longer)]);
    refused(5, &[
        ("</think> told as reasoning", FORBIDDEN, longer),
        ("one more hidden token beside all visible ones", PUBLIC_COUNT, |x| x.request.think_len += 1),
        ("a public prompt token told as hidden", NOT_COMMITTED, |x| {
            x.request.sys_len += 1;
            let place = x.request.sys_start as usize;
            x.sys.push(x.public.remove(place));
        }),
    ]);
}

#[test]
fn other_hidden_tokens() {
    refused(5, &[
        ("a forbidden token that was run as the first of the reasoning", FORBIDDEN, |x| {
            x.batch.forbidden_think = vec![x.think[0]];
        }),
        ("a forbidden token that was run as the last of the reasoning", FORBIDDEN, |x| {
            x.batch.forbidden_think = vec![x.think[47]];
        }),
        ("a role token that was run inside the system prompt", FORBIDDEN, |x| {
            x.batch.forbidden_sys = Vec::from_iter([0, x.sys[3], 999].into_iter().filter(|v| *v > 0));
        }),
        ("a public token past the vocabulary", VOCABULARY, |x| x.public[3] = PLAN.vocabulary),
        ("</think> put inside the reasoning", ANOTHER_BATCH, |x| {
            x.think[20] = special(PLAN.vocabulary).start + 14;
            recommit(x);
        }),
        ("the end of the text put inside the reasoning", ANOTHER_BATCH, |x| {
            x.think[47] = special(PLAN.vocabulary).start + 1;
            recommit(x);
        }),
        ("another system prompt than published", NOT_COMMITTED, |x| x.sys[0] ^= 1),
        ("another system prompt than run, published", ANOTHER_BATCH, |x| {
            x.sys[0] ^= 1;
            recommit(x);
        }),
        ("other reasoning than streamed", NOT_COMMITTED, |x| x.think[9] ^= 1),
        ("two hidden tokens in another order", ANOTHER_BATCH, |x| {
            x.think.swap(3, 4);
            recommit(x);
        }),
        ("another stream_commit", NOT_COMMITTED, |x| x.request.stream_commit[0] ^= 1),
        ("another sys_commit", NOT_COMMITTED, |x| x.request.sys_commit[31] ^= 1),
        ("another salt", NOT_COMMITTED, |x| x.secret.think_salt[0] ^= 1),
        ("the commitment of an absent span", NOT_COMMITTED, |x| {
            x.public.splice(x.request.sys_start as usize..x.request.sys_start as usize, x.sys.drain(..));
            (x.request.sys_start, x.request.sys_len) = (0, 0);
        }),
        ("a visible token that was not proved", ANOTHER_BATCH, |x| *x.public.last_mut().unwrap() ^= 2),
        ("a prompt token that was not proved", ANOTHER_BATCH, |x| x.public[3] ^= 1),
    ]);
}

#[test]
fn another_batch_or_place() {
    refused(5, &[
        ("another root", ANOTHER_BATCH, |x| x.batch.root[5] ^= 1),
        ("another number", ANOTHER_BATCH, |x| x.request.number -= 1),
        ("a number past the batch", "the line has no such request", |x| x.request.number = x.batch.count),
        ("a smaller batch", "the batch has no such request", |x| x.batch.count = 2),
        ("another safeguard leaf", ANOTHER_BATCH, |x| x.request.lid[0] ^= 1),
        ("another seed", ANOTHER_BATCH, |x| x.request.seed[0] ^= 1),
        ("another temperature", ANOTHER_BATCH, |x| x.request.temperature ^= 1),
        ("another name", ANOTHER_BATCH, |x| x.secret.name[0] ^= 1),
        ("another receipt salt", ANOTHER_BATCH, |x| x.secret.salt[39] ^= 1),
        ("another mask", ANOTHER_BATCH, |x| x.secret.mask ^= 1),
        ("another blind", ANOTHER_BATCH, |x| x.secret.blind[0] ^= 1),
        ("a reply part that ends otherwise", "the receipt's reply part does not end in zeros", |x| x.secret.blind[59] = 1),
        ("another path", ANOTHER_BATCH, |x| x.path[0] ^= 1),
        ("a longer path", "the path is too long", |x| x.path.extend([0; 32])),
        ("a shorter path", "the path is too short", |x| x.path.truncate(64)),
        ("a prompt that ends a token later", THINK_PLACE, |x| {
            x.request.prompt += 1;
            x.request.reply -= 1;
        }),
        ("a prompt that ends a token earlier", ANOTHER_BATCH, |x| {
            x.request.prompt -= 1;
            x.request.reply += 1;
        }),
    ]);
}

#[test]
fn another_value() {
    refused(5, &[
        ("another value", EQUATION, |x| x.request.value = add(x.request.value, 1)),
        ("the value of another request", EQUATION, |x| x.request.value = 12345),
        ("a better score", EQUATION, |x| x.score = [0, 0, 1]),
        ("an ending that was not confirmed", EQUATION, |x| x.score[2] = 0),
        ("other coins", EQUATION, |x| {
            x.line.k[6] = add(x.line.k[6], 1);
            x.batch.k[2] = x.line.k[6];
        }),
        ("other row weights", EQUATION, |x| x.batch.rh[1] = add(x.batch.rh[1], 1)),
        ("other weights of the vocabulary", EQUATION, |x| x.batch.wl[5] = add(x.batch.wl[5], 1)),
        ("a score that is not listed", "the score is not listed", |x| x.score = [1, 0, 1]),
        ("a temperature over the key's", "the temperature is not listed", |x| x.request.temperature = 321),
        ("another start token", "the request starts with a wrong token", |x| x.public[0] = 4),
        ("another first span", "the request does not begin at its first span", |x| x.request.row0 = 32),
        ("a safeguard's verdict without a safeguard", "a request has a verdict without a safeguard", |x| {
            x.line.closing_lag = None;
            x.line.k.pop();
        }),
    ]);
    // A client that skips its own checks still gets no proof.
    let mut x = honest(5, 179);
    for (change, reason) in [
        ((|x| x.request.temperature = 321) as Change, "the temperature is over 320"),
        (|x| x.request.row0 = 31, "the request does not fit its rows"),
        (|x| x.request.row0 = 32 * 60, "the request does not fit its rows"),
        (|x| x.request.scalar_public = add(x.request.scalar_public, 1), EQUATION),
        (|x| x.request.number = 13, "the batch has no such request"),
        (|x| x.request.batch_digest[0] ^= 1, BLOCK),
        (|x| x.batch.count += 1, BLOCK),
        (|x| x.batch.forbidden_think.clear(), BLOCK),
    ] {
        let mut x = x.clone();
        change(&mut x);
        assert_eq!(x.run().map_err(|x| x.0), Err(reason));
    }
    let weights = fl2hz_core::check::Weights::new(x.batch.clone());
    for v in [PLAN.vocabulary, u32::MAX] {
        assert_eq!(weights.run(&v.to_le_bytes(), 50, 0, None, &[]).map_err(|x| x.0), Err(VOCABULARY));
    }
    // The equation alone, for hidden tokens that everything else lets pass: each token counts.
    x.request.value = add(x.request.value, neg(mul(x.batch.k[0], x.batch.rl[0])));
    assert_eq!(x.run().map_err(|x| x.0), Err(EQUATION));
}

#[test]
fn malformed_spans() {
    refused(5, &[
        ("a hidden first token", SYS_PLACE, |x| {
            x.request.sys_start = 0;
        }),
        ("nothing hidden", "nothing is hidden", |x| {
            (x.request.sys_start, x.request.sys_len, x.request.think_start, x.request.think_len) = (0, 0, 0, 0)
        }),
        ("spans that overlap", THINK_PLACE, |x| {
            // The reasoning would begin inside the hidden system prompt.
            x.request.think_start = x.request.sys_start + 1;
        }),
        ("a system prompt that reaches into the reply", SYS_PLACE, |x| x.request.sys_start = 21),
        ("reasoning past the end", THINK_PLACE, |x| x.request.think_start += 6),
        ("reasoning a token later", ANOTHER_BATCH, |x| x.request.think_start += 1),
        ("a system prompt a token earlier or later", ANOTHER_BATCH, |x| {
            x.request.sys_start = if x.request.sys_start > 1 { x.request.sys_start - 1 } else { 2 };
        }),
        ("the start of an absent span", SYS_PLACE, |x| {
            x.request.sys_len = 0;
            x.request.sys_start = x.request.sys_start.max(1);
        }),
        ("an empty reply", "the prompt or the reply is empty", |x| x.request.reply = 0),
        ("lengths that overflow", SYS_PLACE, |x| (x.request.sys_start, x.request.sys_len) = (u32::MAX, u32::MAX)),
        ("reasoning that overflows", THINK_PLACE, |x| (x.request.think_start, x.request.think_len) = (u32::MAX, u32::MAX)),
        ("a public token too many", PUBLIC_COUNT, |x| x.public.push(1)),
    ]);
}

/// The strings of an honest input, one of them changed.
fn with(input: &[Vec<u8>], i: usize, change: impl FnOnce(&mut Vec<u8>)) -> Result<[u8; 32]> {
    let mut input = input.to_vec();
    change(&mut input[i]);
    input::run(&input)
}

#[test]
fn malformed_bytes() {
    let x = honest(5, 179);
    let (input, digest) = (x.input(), x.run().unwrap());
    let refused = |i, change: &dyn Fn(&mut Vec<u8>)| with(&input, i, |x| change(x)).unwrap_err().0;
    // Field elements that are not reduced: k2 in the batch block, value and scalar in the request block, the mask.
    for (i, at) in [(1, 44), (3, 80), (3, 96), (4, 72)] {
        for x in [P, u128::MAX] {
            let change = |b: &mut Vec<u8>| b[at..at + 16].copy_from_slice(&x.to_le_bytes());
            assert_eq!(refused(i, &change), "a field element is not reduced");
        }
    }
    for i in [1, 3] {
        assert_eq!(refused(i, &|b| b.push(0)), "a block has bytes left over");
        assert!(refused(i, &|b| b[7] ^= 1).starts_with("this is no "));
    }
    for i in 0..input.len() {
        for n in 0..input[i].len() {
            assert!(with(&input, i, |b| b.truncate(n)).is_err(), "string {i} cut to {n} bytes");
        }
    }
    assert_eq!(input::run(&input[..4]).unwrap_err().0, "the input ends early");
    assert_eq!(input::run(&[0u32.to_le_bytes().to_vec()]).unwrap_err().0, "the proof is of no request");
    let mut list = x.clone();
    list.batch.forbidden_think.reverse();
    assert_eq!(list.run().unwrap_err().0, "a list of forbidden tokens does not rise");

    // Any changed byte leads to no proof, or to one whose digest is not the client's.
    let (mut refusals, mut others) = (0, 0);
    for i in 0..input.len() {
        for at in 0..input[i].len() {
            for flip in [1, 0x80] {
                match with(&input, i, |b| b[at] ^= flip) {
                    Err(_) => refusals += 1,
                    Ok(other) => {
                        others += 1;
                        assert_ne!(other, digest, "byte {at} of string {i}");
                        // Only the context, the last field of the request block, is bound without a check.
                        assert!(i == 3 && at >= input[3].len() - 32, "byte {at} of string {i} is not checked");
                    }
                }
            }
        }
    }
    assert_eq!(others, 64);
    println!("{refusals} changed bytes refused, {others} in the context lead to another digest");
}

#[test]
fn a_place_in_a_list_of_digests() {
    let list = [[1; 32], [2; 32], [3; 32]];
    assert_eq!(fl2hz::placed(&list[1], &list, 1), Ok(proof_digest(&list)));
    for (own, index) in [(list[1], 0), (list[1], 3), ([4; 32], 1)] {
        assert!(matches!(fl2hz::placed(&own, &list, index), Err(fl2hz::No::Reject(_))));
    }
    assert_ne!(proof_digest(&list), proof_digest(&list[..2]));
}
