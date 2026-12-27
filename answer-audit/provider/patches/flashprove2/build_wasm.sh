#!/bin/sh
# Builds FL2's direct verifier for browsers and node from a tree with patches 0002 and 0003: sh build_wasm.sh TREE OUT.wasm [CRATES]
# On Linux, after FL2's ./build.sh fetch, whose crates (TREE/proved/out/crates, or CRATES) and pinned Rust it uses. FL2's proved/web/run.mjs runs it.
# The programs count above 2^32, so it is built for 64-bit WebAssembly and then narrowed to 32-bit memory, as FL2 does with its own fv.wasm.
set -eu
tree=$(cd "$1" && pwd) out=$(realpath -m "$2") crates=$(realpath "${3:-$1/proved/out/crates}")
pin=$(sed -n 's/^channel = "\(.*\)"$/\1/p' "$tree/rust-toolchain.toml")
root=$(cd / && rustup run "$pin" rustc --print sysroot)
work=$(mktemp -d); trap 'rm -r "$work"' EXIT
unset LD_LIBRARY_PATH
cd "$tree/proved"
sh build.sh library "$root" "$crates" "$work/root" 2> "$work/log" || { cat "$work/log" >&2; exit 1; }
"$root/bin/rustc" web/narrow.rs --edition 2024 -o "$work/narrow"
cd ../verifier
# FL2's flags for its page, but for -combiner-disabled, with which LLVM can't select an instruction of this program.
CARGO_PKG_VERSION=$(cat ../VERSION) "$root/bin/rustc" src/main.rs --crate-name verifier --sysroot "$work/root" $(cat ../proved/web/flags) \
    --edition 2024 -C opt-level=3 -C overflow-checks=on -C panic=abort -C codegen-units=1 -C strip=debuginfo -C linker=rust-lld -C no-vectorize-slp \
    -C llvm-args=-disable-lsr --cfg 'feature="chain"' -A warnings -o "$work/verifier.wasm"
"$work/narrow" "$work/verifier.wasm"
mkdir -p "$(dirname "$out")"
mv "$work/verifier.wasm" "$out"
