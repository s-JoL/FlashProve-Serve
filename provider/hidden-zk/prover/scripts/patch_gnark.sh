#!/bin/bash
# patch_gnark.sh [crate file]: vendor/sp1-recursion-gnark-ffi = the published 6.10.0 crate + patches/gnark_stat_zk.patch
set -euo pipefail
cd "$(dirname "$0")/.."
crate=${1:-vendor/sp1-recursion-gnark-ffi-6.10.0.crate}
stamp=$(sha256sum patches/gnark_stat_zk.patch)
[ "$(cat vendor/stamp 2>/dev/null)" != "$stamp" ] || exit 0
mkdir -p vendor
[ -f "$crate" ] || curl -fsSL --retry 5 --retry-all-errors -o "$crate" https://static.crates.io/crates/sp1-recursion-gnark-ffi/sp1-recursion-gnark-ffi-6.10.0.crate
echo "e56340adcfa47da2f24dde5da6b6bfd25bb3a80b3c9deb3b8ad6a518effa6b7f  $crate" | sha256sum -c --quiet
rm -rf vendor/sp1-recursion-gnark-ffi vendor/sp1-recursion-gnark-ffi-6.10.0
tar -xzf "$crate" -C vendor
mv vendor/sp1-recursion-gnark-ffi-6.10.0 vendor/sp1-recursion-gnark-ffi
rm -f vendor/sp1-recursion-gnark-ffi/Cargo.lock
patch -s -d vendor/sp1-recursion-gnark-ffi -p1 < patches/gnark_stat_zk.patch
echo "$stamp" > vendor/stamp
