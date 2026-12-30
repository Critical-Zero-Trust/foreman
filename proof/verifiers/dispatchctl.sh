#!/usr/bin/env bash
# The real verifier: runs the check again against the hash kept at the seal.
# Arguments: TOOL ID FOLDER SEALED_HASH
exec python3 -I -B "$(dirname "$0")/../lib/record.py" confirm sealed "$1" "$2" "$3" "$4"
