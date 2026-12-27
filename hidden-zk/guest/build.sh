#!/bin/bash
# Builds hidden-guest from Cargo.lock with SP1's own toolchain ("succinct", x86-64 Linux) and prints its hash.
# The bytes do not depend on where the sources, cargo's home or the target directory lie. Usage: build.sh OUT
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"; target="${CARGO_TARGET_DIR:-$here/target/guest}"
export CARGO_TARGET_DIR="$target" FL2HZ_REMAP="$here=/hidden-zk:${CARGO_HOME:-$HOME/.cargo}=/cargo:$target=/target"
cargo build --release --locked --manifest-path "$here/guest/build/Cargo.toml"
cp "$target/elf-compilation/riscv64im-succinct-zkvm-elf/release/hidden-guest" "$1"
echo "paths of this machine left inside: $(strings -a "$1" | grep -c "$HOME" || true)"
sha256sum "$1"
