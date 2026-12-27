#!/bin/bash
# build.sh <work dir>: on x86-64 Linux with network access, no root and no GPU. Installs the pinned toolchain of
# scripts/toolchain.lock into the work dir and leaves the prover and the libraries it needs in <work dir>/dist.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd); mkdir -p "$1"; work=$(cd "$1" && pwd); env=$work/env
if [ ! -x "$env/bin/nvcc" ]; then
  mkdir -p "$work/mamba"
  curl -fsSL --retry 5 --retry-all-errors -o "$work/mamba/mm.tar.bz2" https://micro.mamba.pm/api/micromamba/linux-64/2.10.0
  echo "ac4e93e4e20c41525042e7c789efc6a3a615a954dfed52afebe83ddafe4199ad  $work/mamba/mm.tar.bz2" | sha256sum -c --quiet
  tar -xjf "$work/mamba/mm.tar.bz2" -C "$work/mamba" bin/micromamba
  "$work/mamba/bin/micromamba" create -y -q -r "$work/mamba" -p "$env" -f "$here/scripts/toolchain.lock"
fi
"$here/scripts/patch_gnark.sh"

cc=$env/bin/x86_64-conda-linux-gnu
mkdir -p "$work"/{tmp,home,dist/bin,dist/lib}
clean() {
  env -i HOME="$work/home" TMPDIR="$work/tmp" LC_ALL=C PATH="$env/bin:/usr/bin:/bin" \
    CARGO_HOME="$work/cargo" CARGO_TARGET_DIR="$work/target" CARGO_BUILD_JOBS="${JOBS:-16}" CMAKE_BUILD_PARALLEL_LEVEL="${JOBS:-16}" \
    GOPATH="$work/gopath" GOCACHE="$work/gocache" GOTOOLCHAIN=local GOFLAGS="-trimpath -mod=readonly" CGO_ENABLED=1 \
    CC="$cc-gcc" CXX="$cc-g++" AR="$cc-ar" CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER="$cc-gcc" \
    LIBCLANG_PATH="$env/lib" BINDGEN_EXTRA_CLANG_ARGS="--sysroot=$env/x86_64-conda-linux-gnu/sysroot -I$("$cc-gcc" -print-file-name=include)" \
    PROTOC="$env/bin/protoc" PROTOC_INCLUDE="$env/include" \
    CUDA_PATH="$env" CUDACXX="$env/bin/nvcc" CUDAHOSTCXX="$cc-g++" NVCC_PREPEND_FLAGS="-ccbin $cc-g++" CUDA_ARCHS="${CUDA_ARCHS:-120}" SP1_CUDA_ENABLED=1 \
    "$@"
}
# An explicit --target keeps the CPU flags away from build scripts.
target=x86_64-unknown-linux-gnu
clean RUSTFLAGS="-C target-cpu=x86-64-v3 -C link-arg=-Wl,-rpath,\$ORIGIN/../lib" \
  cargo build --release --locked --target $target --manifest-path "$here/Cargo.toml"
clean go -C "$here/zkcheck" test -tags=debug .
clean go -C "$here/zkcheck" build -tags=debug -o "$work/dist/bin/zkcheck" .

cp "$work/target/$target/release/hidden-prover" "$work/dist/bin/"
for lib in libcudart.so.12 libstdc++.so.6 libgcc_s.so.1 libgomp.so.1; do cp -L "$env/lib/$lib" "$work/dist/lib/"; done
(cd "$work/dist" && sha256sum bin/* lib/* | tee SHA256SUMS)
