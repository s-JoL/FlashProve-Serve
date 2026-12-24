//! fl2hz-exec key ELF            the program key and hash of a guest
//! fl2hz-exec run ELF X.hzin...  runs the guest on each input without a proof; one JSON line each
//! fl2hz-exec run --nested ELF X.hzin...  the same for version 2's guest: "native" is then version 2's own check

use fl2hz_core::input;
use serde_json::json;
use sp1_sdk::blocking::{Elf, LightProver, Prover, SP1Stdin};
use sp1_sdk::{HashableKey, ProvingKey};
use std::time::Instant;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args: Vec<_> = std::env::args().skip(1).collect();
    let nested = args.get(1).is_some_and(|x| x == "--nested");
    if nested {
        args.remove(1);
    }
    let [command, elf, files @ ..] = &args[..] else { return Err("usage: fl2hz-exec key|run [--nested] ELF [X.hzin ...]".into()) };
    let (prover, elf) = (LightProver::new(), Elf::from(std::fs::read(elf)?));
    if command == "key" {
        println!("{}", prover.setup(elf)?.verifying_key().bytes32());
        return Ok(());
    }
    for file in files {
        let strings = input::split(&std::fs::read(file)?)?;
        let native = if nested { fl2hz_nested_core::run(&strings) } else { input::run(&strings) };
        let mut stdin = SP1Stdin::new();
        strings.iter().for_each(|string| stdin.write_slice(string));
        let start = Instant::now();
        let (committed, report) = prover.execute(elf.clone(), stdin).calculate_gas(true).run()?;
        println!(
            "{}",
            json!({
                "input": file, "exit_code": report.exit_code, "instructions": report.total_instruction_count(),
                "gas": report.gas(), "execute_s": start.elapsed().as_secs_f64(),
                "committed": hex(committed.as_slice()), "native": native.map(|x| hex(&x)).map_err(|x| x.to_string()),
            })
        );
    }
    Ok(())
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|x| format!("{x:02x}")).collect()
}
