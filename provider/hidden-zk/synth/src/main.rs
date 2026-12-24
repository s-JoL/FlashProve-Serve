//! fl2hz-synth OUT [--NAME VALUE ...]
//!   shape of each request: --prompt 200 --sys 0 --ahead 0 --think 0 --visible 250 --temperature 0
//!   --requests 1 hidden requests, in --batches 1 FL2 batches of --count 64 requests each
//!   --vocabulary 128256 --width 256 --rows 0 --spans 1 --guarded 1 --seed 1 --tokens FILE (numbers, any separators)
//!   --turns N makes one chat of N turns in place of requests, for version 2 of the guest: each turn has --think and
//!   --visible tokens in its reply, --question 60, and --sys the system prompt before all. --keep 1 keeps earlier thoughts.
//! Writes OUT.hzin, the guest's input, and OUT.json with the clients' records, the exports and the digest to commit.

use fl2hz_core::{block::request_digest, input as file};
use fl2hz_synth::{build, chat, input, Plan, Shape};
use serde_json::json;
use std::collections::HashMap;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [out, options @ ..] = &args[..] else { return Err("usage: fl2hz-synth OUT [--NAME VALUE ...]".into()) };
    let mut given = HashMap::new();
    for pair in options.chunks(2) {
        let [name, value] = pair else { return Err(format!("{} lacks a value", pair[0]).into()) };
        given.insert(name.trim_start_matches("--"), value);
    }
    let tokens = match given.remove("tokens") {
        None => None,
        Some(path) => {
            let text = std::fs::read_to_string(path)?;
            let numbers = text.split(|c: char| !c.is_ascii_digit()).filter(|x| !x.is_empty());
            Some(numbers.map(str::parse).collect::<Result<Vec<u32>, _>>()?)
        }
    };
    let mut number = |name: &str, default: u32| given.remove(name).map_or(Ok(default), |x| x.parse::<u32>());
    let shape = Shape {
        prompt: number("prompt", 200)?,
        sys: number("sys", 0)?,
        ahead: number("ahead", 0)?,
        think: number("think", 0)?,
        visible: number("visible", 250)?,
        temperature: number("temperature", 0)?,
    };
    let (requests, batches) = (number("requests", 1)?, number("batches", 1)?);
    let (turns, question, keep) = (number("turns", 0)?, number("question", 60)?, number("keep", 0)? == 1);
    let mut plan = Plan {
        seed: number("seed", 1)?.into(),
        vocabulary: number("vocabulary", 128_256)?,
        width: number("width", 256)?,
        rows: number("rows", 0)?,
        spans: number("spans", 1)?,
        count: number("count", 64)?,
        guarded: number("guarded", 1)? == 1,
        shapes: Vec::new(),
        tokens,
    };
    if let Some(name) = given.keys().next() {
        return Err(format!("there is no option --{name}").into());
    }
    let hex = |x: &[u8]| String::from_iter(x.iter().map(|x| format!("{x:02x}")));
    if turns > 0 {
        let Shape { sys: system, think, visible: answer, temperature, .. } = shape;
        let chat = chat::Chat { turns, system, question, think, answer, temperature, keep };
        let built = chat::build(&plan, &chat);
        let input = built.input();
        let digest = fl2hz_nested_core::run(&input)?;
        std::fs::write(format!("{out}.hzin"), file::join(&input))?;
        let requests = Vec::from_iter(built.cases.iter().map(|x| fl2hz_nested_core::Request::decode(&x.public).unwrap()));
        let shared = Vec::from_iter(requests.iter().map(|x| x.shared));
        let tokens = Vec::from_iter(requests.iter().map(|x| x.prompt + x.reply));
        let about = json!({
            "synthetic": "random coins and a made-up batch; measures cost and is no FL2 proof",
            "command": args, "chat": format!("{chat:?}"), "rows": built.line.rows, "count": built.batch.count, "tokens": tokens, "shared": shared,
            "digest": hex(&digest), "digests": Vec::from_iter(built.cases.iter().map(|x| hex(&request_digest(&x.public)))),
            "exports": [built.export()], "records": [built.records()],
        });
        std::fs::write(format!("{out}.json"), serde_json::to_string(&about)? + "\n")?;
        println!("{out}.hzin digest {} (synthetic, not an FL2 proof)", hex(&digest));
        return Ok(());
    }
    let mut built = Vec::new();
    for i in 0..batches {
        plan.shapes = vec![shape; (requests * (i + 1) / batches - requests * i / batches) as usize];
        built.push(build(&plan));
        plan.seed += 1 << 32;
    }
    let input = input(&built);
    let digest = file::run(&input)?;
    std::fs::write(format!("{out}.hzin"), file::join(&input))?;
    let cases = built.iter().flat_map(|x| &x.cases);
    let about = json!({
        "synthetic": "random coins and a made-up batch; measures cost and is no FL2 proof",
        "command": args, "shape": format!("{shape:?}"), "requests": requests, "batches": batches,
        "digest": hex(&digest), "digests": Vec::from_iter(cases.map(|x| hex(&request_digest(&x.public)))),
        "exports": Vec::from_iter(built.iter().map(|x| x.export())),
        "records": Vec::from_iter(built.iter().map(|x| x.records())),
    });
    std::fs::write(format!("{out}.json"), serde_json::to_string(&about)? + "\n")?;
    println!("{out}.hzin digest {} (synthetic, not an FL2 proof)", hex(&digest));
    Ok(())
}
