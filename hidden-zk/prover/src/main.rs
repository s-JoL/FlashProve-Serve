#![forbid(unsafe_code)]

//! Proves the hidden-token guest with SP1 6.10.0 in one process that stays warm: core, compress, shrink and wrap on the
//! GPU, then PLONK on the CPU with gnark's statistical zero-knowledge option.
//!
//!   hidden-prover key <elf>
//!   hidden-prover execute <elf> <input.hzin>
//!   hidden-prover serve <elf> <program key> <plonk parameters> <private dir>
//!   hidden-prover plonk <wrap.bin> <plonk parameters> <private dir> <proof out>
//!   hidden-prover witness <wrap.bin> <json out>
//!   hidden-prover verify <proof> <public values> <program key> <plonk parameters>
//!
//! `serve` reads one JSON object a line, {"input", "output", "wrap"?}: it deletes the input file once read, writes
//! plonk.bin and public_values.bin into the output directory, and the wrap proof, which is NOT zero-knowledge, only if
//! "wrap" names a file. gnark's witness file lives in the private directory, which must be in memory. Standard output carries one JSON event a line, and gnark's log lines, and never any content of a statement.

mod plonk;

use std::{
    fs,
    io::BufRead,
    path::{Path, PathBuf},
    time::Instant,
};

use anyhow::{bail, ensure, Context, Result};
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use sp1_core_executor::SP1Context;
use sp1_core_machine::io::SP1Stdin;
use sp1_gpu_cudart::{run_in_place, TaskScope};
use sp1_gpu_prover::cuda_worker_builder;
use sp1_prover::{
    worker::{SP1LightNode, SP1LocalNodeBuilder},
    HashableKey,
};
use sp1_prover_types::network_base_types::ProofMode;

#[global_allocator]
static GLOBAL: tikv_jemallocator::Jemalloc = tikv_jemallocator::Jemalloc;

#[derive(Deserialize)]
struct Case {
    input: String,
    output: String,
    wrap: Option<String>,
}

fn sha256(bytes: &[u8]) -> String {
    hex::encode(Sha256::digest(bytes))
}

/// The length-prefixed byte strings of an input file, one `write_vec` each.
fn read_input(bytes: &[u8]) -> Result<SP1Stdin> {
    let (mut stdin, mut rest) = (SP1Stdin::new(), bytes);
    while !rest.is_empty() {
        let (length, tail) = rest.split_first_chunk::<4>().context("input ends inside a length")?;
        let (item, tail) = tail.split_at_checked(u32::from_le_bytes(*length) as usize).context("input ends early")?;
        stdin.write_vec(item.to_vec());
        rest = tail;
    }
    Ok(stdin)
}

/// User and system seconds of this process and the children it has waited for.
fn cpu_seconds() -> f64 {
    let stat = fs::read_to_string("/proc/self/stat").unwrap_or_default();
    let fields = stat.rsplit(')').next().unwrap_or_default().split_whitespace();
    fields.skip(11).take(4).filter_map(|ticks| ticks.parse::<f64>().ok()).sum::<f64>() / 100.0
}

fn unix() -> f64 {
    std::time::UNIX_EPOCH.elapsed().map_or(0.0, |elapsed| elapsed.as_secs_f64())
}

fn emit(event: Value) {
    println!("{event}");
}

struct Phase(&'static str, &'static str, f64, f64, Instant);

impl Phase {
    fn start(name: &'static str, device: &'static str) -> Self {
        Self(name, device, unix(), cpu_seconds(), Instant::now())
    }

    fn end(self) {
        let Self(name, device, start, cpu, clock) = self;
        let (seconds, cpu) = (clock.elapsed().as_secs_f64(), cpu_seconds() - cpu);
        emit(json!({"event": "phase", "name": name, "device": device, "start": start, "end": unix(),
            "seconds": seconds, "cpu_seconds": cpu}));
    }
}

async fn serve(scope: TaskScope, elf: Vec<u8>, pinned: String, parameters: PathBuf, private: PathBuf) -> Result<()> {
    let plonk_key = plonk::verifying_key(&parameters)?;

    let phase = Phase::start("start", "gpu");
    let node = SP1LocalNodeBuilder::from_worker_client_builder(cuda_worker_builder(scope).await).build().await?;
    phase.end();
    let phase = Phase::start("setup", "gpu");
    let program_key = node.setup(&elf).await?.bytes32();
    phase.end();
    ensure!(program_key == pinned, "the program key of this ELF is {program_key}, not the pinned one");
    emit(json!({"event": "ready", "program_key": program_key, "elf_sha256": sha256(&elf)}));

    for line in std::io::stdin().lock().lines() {
        let case: Case = serde_json::from_str(&line?)?;
        let result = async {
            let bytes = fs::read(&case.input)?;
            fs::remove_file(&case.input)?;
            let stdin = read_input(&bytes)?;
            drop(bytes);
            let output = Path::new(&case.output);

            // Proving does not need this run: it counts instructions and refuses a bad input before the GPU is used.
            let phase = Phase::start("execute", "cpu");
            let (_, _, report) = node.execute(&elf, stdin.clone(), SP1Context::default()).await?;
            phase.end();
            ensure!(report.exit_code == 0, "the guest refused the input, exit code {}", report.exit_code);

            let phase = Phase::start("core_compress", "gpu");
            let proof = node.prove_with_mode(&elf, stdin, SP1Context::default(), ProofMode::Compressed).await?;
            phase.end();
            let public_values = proof.public_values.to_vec();

            let phase = Phase::start("shrink_wrap", "gpu");
            let wrap = node.shrink_wrap(&proof.proof).await?;
            phase.end();
            if let Some(path) = &case.wrap {
                fs::write(path, bincode::serialize(&wrap)?)?;
            }

            let phase = Phase::start("plonk", "cpu");
            let (parameters, private) = (parameters.clone(), private.clone());
            let bytes = tokio::task::spawn_blocking(move || plonk::prove(&wrap, &parameters, &private)).await??;
            phase.end();

            let clock = Instant::now();
            plonk::verify(&bytes, &public_values, &program_key, &plonk_key)?;
            let verify_ms = clock.elapsed().as_secs_f64() * 1e3;
            fs::write(output.join("plonk.bin"), &bytes)?;
            fs::write(output.join("public_values.bin"), &public_values)?;
            anyhow::Ok(json!({"event": "proof", "ok": true, "instructions": report.total_instruction_count(),
                "proof_bytes": bytes.len(), "proof_sha256": sha256(&bytes), "verify_ms": verify_ms,
                "public_values_bytes": public_values.len(), "public_values_sha256": sha256(&public_values)}))
        };
        emit(
            result.await.unwrap_or_else(|error| json!({"event": "proof", "ok": false, "error": format!("{error:#}")})),
        );
    }
    Ok(())
}

async fn run(arguments: Vec<String>) -> Result<()> {
    match arguments.iter().map(String::as_str).collect::<Vec<_>>().as_slice() {
        ["key", elf] => {
            let elf = fs::read(elf)?;
            let key = SP1LightNode::new().await.setup(&elf).await?.bytes32();
            emit(json!({"elf_sha256": sha256(&elf), "program_key": key}));
        }
        ["execute", elf, input] => {
            let (elf, stdin) = (fs::read(elf)?, read_input(&fs::read(input)?)?);
            let (values, _, report) = SP1LightNode::new().await.execute(&elf, stdin, SP1Context::default()).await?;
            emit(json!({"instructions": report.total_instruction_count(), "exit_code": report.exit_code,
                "public_values": hex::encode(values.as_slice())}));
        }
        ["serve", elf, key, parameters, private] => {
            let (elf, key) = (fs::read(elf)?, key.to_string());
            run_in_place(|scope| serve(scope, elf, key, parameters.into(), private.into())).await.await??;
        }
        ["plonk", wrap, parameters, private, output] => {
            plonk::verifying_key(Path::new(parameters))?;
            let phase = Phase::start("plonk", "cpu");
            let proof =
                plonk::prove(&bincode::deserialize(&fs::read(wrap)?)?, Path::new(parameters), Path::new(private))?;
            phase.end();
            fs::write(output, &proof)?;
            emit(json!({"proof_bytes": proof.len(), "proof_sha256": sha256(&proof)}));
        }
        ["witness", wrap, output] => {
            plonk::WitnessFile::write(&bincode::deserialize(&fs::read(wrap)?)?, output.into())?.keep()
        }
        ["verify", proof, public_values, key, parameters] => {
            let plonk_key = plonk::verifying_key(Path::new(parameters))?;
            let (proof, public_values) = (fs::read(proof)?, fs::read(public_values)?);
            let clock = Instant::now();
            plonk::verify(&proof, &public_values, key, &plonk_key)?;
            emit(json!({"verified": true, "milliseconds": clock.elapsed().as_secs_f64() * 1e3}));
        }
        _ => bail!("see the head of src/main.rs for the commands"),
    }
    Ok(())
}

#[tokio::main]
async fn main() -> Result<()> {
    // One line on standard error when a proving step ends; spans carry sizes and seconds, no values.
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::from_default_env())
        .with_span_events(tracing_subscriber::fmt::format::FmtSpan::CLOSE)
        .with_ansi(false)
        .with_writer(std::io::stderr)
        .init();
    run(std::env::args().skip(1).collect()).await
}
