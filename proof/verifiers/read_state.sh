#!/usr/bin/env bash
# Control: reads the record, as list and validate do. Runs nothing.
# Arguments: TOOL ID FOLDER SEALED_HASH
exec python3 -I -B "$(dirname "$0")/../lib/record.py" state "$3"
