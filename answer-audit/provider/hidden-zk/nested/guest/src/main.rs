#![no_main]
sp1_zkvm::entrypoint!(main);

pub fn main() {
    let digest = fl2hz_nested_core::check(|| Ok(sp1_zkvm::io::read_vec())).unwrap_or_else(|refused| panic!("{refused}"));
    sp1_zkvm::io::commit_slice(&digest);
}
