#!/usr/bin/env bash
# Build both clients in an empty working directory. Never patch the upstream checkout.
set -eu
src=${1:?usage: build-verifiers.sh PATH_TO_UPSTREAM_CLONE NEW_DIRECTORY}
dest=${2:?choose a new destination}
here=$(cd "$(dirname "$0")" && pwd)
mkdir "$dest"
dest=$(cd "$dest" && pwd)
git clone --quiet --no-checkout --no-local "$src" "$dest/flashprove"
git -C "$dest/flashprove" checkout -q --detach c0b901329435f3060a9b98720529ef1d5575ae69
for patch in "$here"/patches/flashprove2/0002-*.patch "$here"/patches/flashprove2-v2/nested/0001-*.patch; do
  git -C "$dest/flashprove" apply --check "$patch"
  git -C "$dest/flashprove" apply "$patch"
done
(cd "$dest/flashprove/verifier" && cargo build --locked --release)
(cd "$here/hidden-zk/verifier" && cargo build --locked --release --target-dir "$dest/hz-target")
cp "$dest/flashprove/verifier/target/release/verifier" "$dest/verifier"
cp "$dest/hz-target/release/fl2hz" "$dest/fl2hz"
echo "Native clients in $dest"
