#!/usr/bin/env bash
# Runs the bash blocks of the README Quickstart as written, in one shell and a throwaway HOME, and
# checks the results that the README states. The clone URL is replaced by a local copy of this tree.
#
# Usage: bash test/quickstart.sh [bash|zsh]    (the shell that runs the blocks; default bash)
# Needs what the Quickstart needs. Exit 0: every result is as stated. Exit 1: a difference.
set -u

shell_name=${1:-bash}
case "$shell_name" in bash | zsh) ;; *) echo "usage: quickstart.sh [bash|zsh]" >&2; exit 2 ;; esac
shell=$(command -v "$shell_name") || { echo "quickstart: $shell_name not found" >&2; exit 2; }
tree=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)

box=$(mktemp -d "${TMPDIR:-/tmp}/foreman-quickstart.XXXXXX") || exit 2
box=$(CDPATH= cd -- "$box" && pwd -P)
trap 'rm -rf "$box"' EXIT
mkdir -p "$box/user" "$box/tmp" "$box/work" "$box/blocks" "$box/standin/foreman" || exit 2

# The stand-in for the public repository: this tree, committed in a repository of its own.
(cd "$tree" && tar -cf - --exclude .git .) | (cd "$box/standin/foreman" && tar -xf -) || exit 2
standin() {
    HOME="$box/user" GIT_CONFIG_NOSYSTEM=1 git -C "$box/standin/foreman" -c user.name=quickstart \
        -c user.email=quickstart@localhost -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"
}
standin init -q && standin symbolic-ref HEAD refs/heads/main && standin add -A -f &&
    standin commit -qm quickstart || exit 2

blocks=$(awk -v dir="$box/blocks" '
    /^## / { inside = ($0 == "## Quickstart") }
    inside && /^```bash$/ { n++; code = 1; next }
    code && /^```$/ { code = 0; next }
    code { print > (dir "/" n) }
    END { print n + 0 }' "$tree/README.md")
if [ "$blocks" != 8 ]; then
    echo "quickstart: DIFFERENCE: the Quickstart has $blocks bash blocks, this script checks 8" >&2
    exit 1
fi
url=https://github.com/Critical-Zero-Trust/foreman
if ! grep -qxF "git clone $url" "$box/blocks/1"; then
    echo "quickstart: DIFFERENCE: block 1 does not clone $url" >&2
    exit 1
fi
sed "s|^git clone $url\$|git clone -q '$box/standin/foreman'|" "$box/blocks/1" >"$box/blocks/1.new"
mv "$box/blocks/1.new" "$box/blocks/1"

{
    n=1
    while [ "$n" -le 8 ]; do
        printf 'echo "==qs== block %s"\n' "$n"
        cat "$box/blocks/$n"
        n=$((n + 1))
    done
    # Not part of the README: what the blocks do not print.
    cat <<'CHECKS'
echo "==qs== checks"
export FOREMAN_LOCKS_CONFIG="$HOME/foreman-demo/locks.json"
"$FOREMAN/locks/hold" acquire repo:src:parser worker-one "rewrite the parser"
echo "first acquire $?"
"$FOREMAN/locks/hold" acquire repo:src:parser worker-two "fix a typo"
echo "second acquire $?"
"$FOREMAN/locks/hold" release repo:src:parser worker-one
echo "release $?"
unset FOREMAN_LOCKS_CONFIG
claude/render/claude-render plan --profile claude/profiles/example --target "$HOME/foreman-demo/planned"
echo "plan-exit $?"
echo "==qs== end"
CHECKS
} >"$box/run"

options="--noprofile --norc"
[ "$shell_name" = zsh ] && options=-f
# shellcheck disable=SC2086
(cd "$box/work" && env -i HOME="$box/user" PATH="$PATH" TMPDIR="$box/tmp" GIT_CONFIG_NOSYSTEM=1 \
    "$shell" $options "$box/run") >"$box/out" 2>&1 </dev/null

failed=0
differs() {
    echo "quickstart: DIFFERENCE: $*"
    failed=1
}
part() { awk -v want="==qs== $1" '/^==qs== / { on = ($0 == want); next } on' "$box/out"; }
says() { # block, extended pattern, what the README states
    part "$1" | grep -Eq -- "$2" || differs "$3"
}

grep -qx '==qs== end' "$box/out" || differs "the blocks did not run to the end"
[ "$(part "block 2" | grep -c 'proven$')" = 4 ] || differs "the proof did not print four lines that end in proven"
says "block 2" '^prove: exit 0$' "the proof did not print 'prove: exit 0'"
says "block 5" '^not confirmed' "the false done was not reported as 'not confirmed'"
says "block 5" '^exit 3$' "the false done did not give 'exit 3'"
says "block 6" '^confirmed' "the real work was not reported as 'confirmed'"
says "block 6" '^exit 0$' "the real work did not give 'exit 0'"
says "block 6" 'verdict=accepted' "validate did not record the verdict"
validation=$(find "$box/user/foreman-demo/efforts" -name VALIDATION.md)
[ -n "$validation" ] && [ -f "$(dirname "$validation")/RETURN.md" ] ||
    differs "there is no VALIDATION.md beside the report"
says "block 7" 'CONFLICT' "the second acquire of the blocks was not refused"
says checks '^first acquire 0$' "a free key was not acquired"
says checks '^second acquire 1$' "the second acquire did not exit 1"
says checks '^release 0$' "the holder could not release"
[ -f "$box/user/foreman-demo/locks.json" ] || differs "init wrote no configuration file"
[ -d "$box/user/.local/state/foreman/holds" ] || differs "the holds are not in the default folder"
says "block 8" 'written' "apply wrote nothing"
says "block 8" 'removed' "uninstall removed nothing"
says checks '^plan-exit 0$' "plan failed"
[ ! -e "$box/user/foreman-demo/planned" ] || differs "plan wrote under the target"
left=$(cd "$box/user/foreman-demo/claude" 2>/dev/null && find . -mindepth 1)
[ "$left" = ./.claude-render ] || differs "after uninstall the test folder does not hold only an empty .claude-render"
[ -d "$box/user/.cache/claude-render/venvs" ] || differs "no virtual environment under .cache/claude-render/venvs in the home folder"

# The README's removal list. No file may remain after it.
rm -rf "$box/work/foreman" "$box/user/foreman-demo" "$box/user/.config/foreman" \
    "$box/user/.local/state/foreman" "$box/user/.cache/claude-render"
remains=$(cd "$box/user" && find . ! -type d)
[ -z "$remains" ] || differs "files remain after the removal list:
$remains"

if [ "$failed" != 0 ]; then
    echo "--- output of the blocks ---"
    cat "$box/out"
    exit 1
fi
echo "quickstart: every stated result was seen (blocks run by $shell_name)"
