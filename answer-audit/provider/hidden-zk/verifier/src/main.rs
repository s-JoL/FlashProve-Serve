//! fl2hz scalar --record R.json --export E.json
//! fl2hz block  --record R.json --export E.json
//! fl2hz digest --digests LIST --digest HEX --index I
//! fl2hz verify PROOF --public-values HEX [--program-key 0x...]
//! fl2hz verify PROOF --record R.json --export E.json --digests LIST --index I [--program-key 0x...]
//! fl2hz bench  PROOF --public-values HEX [--program-key 0x...] [--runs 100]
//!
//! LIST is a JSON file with a list of digests in hex, or an object that has one as "digests" (as bundle.json does).
//! Without a record the key is version 1's, unless --program-key names another.
//! Prints one line of JSON. Exit code 0: ACCEPT. 1: REJECT, a check failed. 2: FAULT, nothing could be checked.

use fl2hz::{call, hex};
use serde_json::{json, Map, Value};
use std::process::ExitCode;
use std::time::Instant;

fn read(path: &str) -> Result<Vec<u8>, String> {
    std::fs::read(path).map_err(|why| format!("{path}: {why}"))
}

fn read_json(path: &str) -> Result<Value, String> {
    serde_json::from_slice(&read(path)?).map_err(|why| format!("{path}: {why}"))
}

fn input(args: &[String]) -> Result<(Map<String, Value>, usize), String> {
    let (mut input, mut runs) = (Map::new(), 100);
    let [op, rest @ ..] = args else { return Err("usage: fl2hz scalar|block|digest|verify|bench ...".into()) };
    input.insert("op".into(), op.as_str().into());
    let mut rest = rest.iter();
    while let Some(word) = rest.next() {
        let Some(name) = word.strip_prefix("--") else {
            input.insert("proof".into(), hex(&read(word)?).into());
            continue;
        };
        let given = rest.next().ok_or(format!("{word} lacks a value"))?;
        let value = match name {
            "record" | "export" => read_json(given)?,
            "digests" => {
                let list = read_json(given)?;
                list.get("digests").cloned().unwrap_or(list)
            }
            "index" => given.parse::<u32>().map_err(|_| "--index takes a number")?.into(),
            "digest" | "public-values" | "program-key" => given.as_str().into(),
            "runs" => {
                runs = given.parse::<usize>().map_err(|_| "--runs takes a number")?.max(1);
                continue;
            }
            _ => return Err(format!("there is no option {word}")),
        };
        input.insert(name.replace('-', "_"), value);
    }
    Ok((input, runs))
}

/// How long one check of the proof takes, over many runs in this process.
fn bench(input: &Value, runs: usize) -> Value {
    let mut verify = input.clone();
    verify["op"] = "verify".into();
    let mut answer = call(&verify);
    if answer["verdict"] != "ACCEPT" {
        return answer;
    }
    let mut times = Vec::from_iter((0..runs).map(|_| {
        let start = Instant::now();
        assert_eq!(call(&verify)["verdict"], "ACCEPT");
        start.elapsed().as_secs_f64() * 1e3
    }));
    times.sort_by(f64::total_cmp);
    let at = |share: f64| (times[((runs - 1) as f64 * share).round() as usize] * 1e3).round() / 1e3;
    let (os, arch) = (std::env::consts::OS, std::env::consts::ARCH);
    answer["verify_ms"] = json!({"runs": runs, "min": at(0.0), "p50": at(0.5), "p95": at(0.95), "max": at(1.0)});
    answer["machine"] = format!("{os} {arch}, one thread").into();
    answer
}

fn main() -> ExitCode {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let answer = match input(&args) {
        Err(why) => json!({"verdict": "FAULT", "reason": why}),
        Ok((input, runs)) => {
            let input = Value::Object(input);
            if input["op"] == "bench" { bench(&input, runs) } else { call(&input) }
        }
    };
    println!("{answer}");
    match answer["verdict"].as_str() {
        Some("ACCEPT") => ExitCode::SUCCESS,
        Some("REJECT") => ExitCode::from(1),
        _ => ExitCode::from(2),
    }
}
