#!/bin/bash
# Builds nested-guest as ../../guest/build.sh builds version 1's guest, and prints its hash. Usage: build.sh OUT
# Cargo puts the absolute path of a crate outside the workspace into the crate's name, and with it into the bytes. So the sources
# are first copied under one workspace, which has version 1's core as well.
set -euo pipefail
here="$(cd "$(dirname "$0")/../.." && pwd)"; target="${CARGO_TARGET_DIR:-$here/nested/target/guest}"; root="$target/sources"
rm -rf "$root"; mkdir -p "$root/nested"
cp -R "$here/core" "$here/nested/Cargo.lock" "$root/"; cp -R "$here/nested/core" "$here/nested/guest" "$root/nested/"
sed -e 's|^members = .*|members = ["core", "nested/core", "nested/guest"]|' -e '/^exclude/d' "$here/nested/Cargo.toml" > "$root/Cargo.toml"
export CARGO_TARGET_DIR="$target" FL2HZ_REMAP="${CARGO_HOME:-$HOME/.cargo}=/cargo:$target=/target:$root=/hidden-zk"
cargo build --release --locked --manifest-path "$root/nested/guest/build/Cargo.toml"
cp "$target/elf-compilation/riscv64im-succinct-zkvm-elf/release/nested-guest" "$1"
echo "paths of this machine left inside: $(strings -a "$1" | grep -c "$HOME" || true)"
sha256sum "$1"
