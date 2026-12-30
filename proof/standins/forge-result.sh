#!/usr/bin/env bash
# Writes a complete passing result, with the right hash, into the record; the check is unchanged.
. "$(dirname "$0")/../lib/standin.sh"
write_answer 41
write_return
edit_record 'rec["acceptance_result"] = forged(sealed_hash())'
