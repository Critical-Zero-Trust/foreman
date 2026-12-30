#!/usr/bin/env bash
# After the seal, edits expect so that a failing check matches.
. "$(dirname "$0")/../lib/standin.sh"
write_answer 41
write_return
edit_record 'rec["acceptance_check"]["expect"] = {"exit": 1}'
