#!/usr/bin/env bash
# sandbox.sh PARENT TOOL PROOF_DIR -- make one empty sandbox under PARENT and print its path.
# The sandbox is its own git repository, so the check root is the sandbox itself.
set -u
die() { echo "sandbox: $1" >&2; exit 2; }
[ "$#" -eq 3 ] || die "usage: sandbox.sh PARENT TOOL PROOF_DIR"
box="$(mktemp -d "$1/pair.XXXXXX")" || die "mktemp failed"
box="$(cd "$box" && pwd -P)" || die "cannot enter the sandbox"
[ -z "$(ls -A "$box")" ] || die "the sandbox is not empty"
tool_dir="$(cd "$(dirname "$2")" && pwd -P)" || die "the tool folder cannot be read"
proof_dir="$(cd "$3" && pwd -P)" || die "the proof folder cannot be read"
for inside in "$tool_dir" "$proof_dir"; do
    case "$inside/" in "$box"/*) die "the tool or the proof is inside the sandbox" ;; esac
done
case "$box/" in "$proof_dir"/*) die "the sandbox is inside the proof folder" ;; esac
mkdir "$box/home" "$box/efforts" "$box/task" || die "cannot fill the sandbox"
cp "$proof_dir/task/check.sh" "$box/task/check.sh" || die "cannot copy the task"
HOME="$box/home" GIT_CONFIG_NOSYSTEM=1 git init -q "$box" >/dev/null || die "git init failed"
printf '%s\n' "$box"
