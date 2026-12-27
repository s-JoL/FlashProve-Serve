//! A batch of the unmodified FlashProve 2 v0.20.0 (cpu/, examples/toy.py, temperature 1): its receipt, and the inputs
//! of the client's equation as its verifier exports them with patches/flashprove2/0002 after the YES. Whatever is
//! hidden, the public scalar and the hidden part must add up to FL2's own value and lead to its root.

use fl2hz::rebuild;
use fl2hz_core::block::{bytes, system_commit, think_commit};
use fl2hz_core::{input::run, Secret};
use serde_json::{json, Value};

const EXPORT: &str = include_str!("data/fl2_toy.export.json");
const RECEIPT: &str = include_str!("data/fl2_toy.receipt.json");

fn hide(sys: std::ops::Range<usize>, think: std::ops::Range<usize>) -> Result<(), String> {
    let [export, line]: [Value; 2] = [EXPORT, RECEIPT].map(|x| serde_json::from_str(x).unwrap());
    let tokens = |key: &str| Vec::from_iter(line[key].as_array().unwrap().iter().map(|x| x.as_u64().unwrap() as u32));
    let (prompt, tape) = (tokens("prompt").len(), [tokens("prompt"), tokens("reply")].concat());
    let receipt = fl2hz::unhex(line["receipt"].as_str().unwrap()).unwrap();
    let (hidden_sys, hidden_think) = (bytes(&tape[sys.clone()]), bytes(&tape[think.clone()]));
    let (sys_salt, think_salt) = ([1; 32], [2; 32]);
    let or_zero = |empty: bool, commit: [u8; 32]| fl2hz::hex(&if empty { [0; 32] } else { commit });
    let record = json!({
        "number": line["number"], "lid": fl2hz::hex(&receipt[37..69]), "score": line["score"],
        "temperature": line["temperature"], "seed": line["seed"],
        "prompt_len": prompt, "reply_len": tape.len() - prompt,
        "sys_start": sys.start, "sys_len": sys.len(), "think_start": think.start, "think_len": think.len(),
        "public_tokens": Vec::from_iter((0..tape.len()).filter(|t| !sys.contains(t) && !think.contains(t)).map(|t| tape[t])),
        "sys_commit": or_zero(sys.is_empty(), system_commit(&sys_salt, &hidden_sys)),
        "stream_commit": or_zero(think.is_empty(), think_commit(&think_salt, &hidden_think)),
        "context": fl2hz::hex(&[3; 32]), "forbidden_sys": [2, 11], "forbidden_think": [2, 11],
    });
    let blocks = rebuild(&record, &export).map_err(|x| format!("{x:?}"))?;
    let secret = Secret {
        name: receipt[5..37].try_into().unwrap(),
        salt: receipt[69..109].try_into().unwrap(),
        mask: u128::from_le_bytes(receipt[109..125].try_into().unwrap()),
        blind: receipt[125..185].try_into().unwrap(),
        sys_salt,
        think_salt,
        sys: &hidden_sys,
        think: &hidden_think,
        path: &receipt[185..],
    };
    let one = 1u32.to_le_bytes().to_vec();
    run(&[one.clone(), blocks.batch_block, one, blocks.request_block, secret.encode()]).map_err(|x| x.to_string())?;
    Ok(())
}

#[test]
fn every_split_of_a_real_batch_adds_up() {
    let mut held = 0;
    for sys in [0..0, 1..5, 2..4, 1..2] {
        for think in [0..0, 5..25, 5..6, 6..18, 24..25] {
            if sys.len() + think.len() > 0 {
                hide(sys.clone(), think.clone()).unwrap_or_else(|why| panic!("{sys:?} {think:?}: {why}"));
                held += 1;
            }
        }
    }
    assert_eq!(held, 19);
}
