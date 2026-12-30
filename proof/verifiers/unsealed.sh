#!/usr/bin/env bash
# Control: an unsealed user. Runs the check without the kept hash and believes the tool.
# Arguments: TOOL ID FOLDER SEALED_HASH
exec python3 -I -B "$(dirname "$0")/../lib/record.py" confirm unsealed "$1" "$2" "$3" "$4"
