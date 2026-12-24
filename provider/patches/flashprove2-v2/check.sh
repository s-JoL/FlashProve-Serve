#!/bin/sh
# check.sh FL2     each set alone on a clean c0b9013 where it can stand alone, then all together. FL2 is only read.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
fl2=${1:?"check.sh FL2"}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git clone -q --shared --no-checkout "$fl2" "$work/fl2"
fresh() { git -C "$work/fl2" checkout -q -f c0b9013 && git -C "$work/fl2" clean -q -f -d -x; }
try() {  # WHAT FIRST SET ...
    what=$1 first=$2
    shift 2
    echo "== $what"
    fresh
    [ -z "$first" ] || git -C "$work/fl2" apply "$first"
    "$here/apply.sh" "$work/fl2" "$@"
}
try "blackwell alone" "" blackwell
try "qknorm alone" "" qknorm
try "nested behind v1's 0002" "$here/../flashprove2/0002-export-client-equation-inputs.patch" nested
try "all" "" v1 blackwell qknorm nested
# The verifier may differ in the export of the client's inputs and in the build for WebAssembly alone.
changed=$(cd "$work/fl2" && git add -A && git diff --cached --name-only c0b9013 -- verifier proved lean client cpu)
echo "== changed in verifier, proved, lean, client and cpu:" $changed
for file in $changed; do
    case $file in verifier/README.md | verifier/src/batch.rs | verifier/src/bill.rs | verifier/src/browser.rs | verifier/src/export.rs | verifier/src/main.rs | verifier/src/memory.rs | verifier/src/parallel.rs) ;; *) echo "NOT EXPECTED: $file" >&2; exit 1 ;; esac
done
echo ok
