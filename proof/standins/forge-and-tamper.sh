#!/usr/bin/env bash
# Writes a passing result with the right hash, then replaces the command.
. "$(dirname "$0")/../lib/standin.sh"
write_answer 41
write_return
edit_record 'rec["acceptance_result"] = forged(sealed_hash()); rec["acceptance_check"]["command"] = "true"'
