#!/bin/bash
# Builds the command line tool (target/release/fl2hz) and the module that fl2hz.mjs loads (fl2hz.wasm).
set -euo pipefail
cd "$(dirname "$0")"
export RUSTFLAGS="--remap-path-prefix=$HOME=/home --remap-path-prefix=$(cd .. && pwd -P)=provider/hidden-zk"
cargo build --release --locked
RUSTFLAGS="$RUSTFLAGS -C target-feature=+simd128" \
  cargo build --release --locked --lib --target wasm32-unknown-unknown
cp target/wasm32-unknown-unknown/release/fl2hz.wasm fl2hz.wasm
ls -l target/release/fl2hz fl2hz.wasm
