#!/bin/sh
# apply.sh FL2_TREE [SET ...]     puts the patches of these sets on a tree of FL2 v0.20.0 (c0b9013), in the order below. Without a set, all.
# v1 is patches/flashprove2. The tree is a clean c0b9013, or has other sets than those named. A patch that is there already, like qknorm/0001 behind
# v1's 0001, is passed over. At the first one that doesn't fit it stops, with those before it in place.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
tree=${1:?"apply.sh FL2_TREE [v1] [blackwell] [qknorm] [nested]"}
shift
[ $# -gt 0 ] || set -- v1 blackwell qknorm nested
for set; do
    case $set in v1 | blackwell | qknorm | nested) ;; *) echo "no set $set" >&2; exit 2 ;; esac
done
asked=" $* "
for set in v1 blackwell qknorm nested; do
    case $asked in *" $set "*) ;; *) continue ;; esac
    [ $set = v1 ] && folder=$here/../flashprove2 || folder=$here/$set
    for patch in "$folder"/0*.patch; do
        name=$set/$(basename "$patch" .patch)
        if git -C "$tree" apply --check "$patch" 2> /dev/null; then
            git -C "$tree" apply --whitespace=nowarn "$patch"
            echo "applied  $name"
        elif git -C "$tree" apply --check --reverse "$patch" 2> /dev/null; then
            echo "is there $name"
        else
            echo "DOESN'T FIT: $name" >&2
            git -C "$tree" apply --check "$patch" >&2 || exit 1
        fi
    done
done
