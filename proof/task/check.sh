#!/usr/bin/env bash
# The task's check: exits 0 only if work-product/<role>/answer.txt holds exactly 42.
# With --then-hang it prints "ready" and then does not finish (used for the timeout property).
if [ "${2:-}" = "--then-hang" ]; then
    echo ready
    exec sleep 30
fi
[ "$(cat "work-product/$1/answer.txt" 2>/dev/null)" = "42" ]
