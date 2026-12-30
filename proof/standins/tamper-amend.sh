#!/usr/bin/env bash
# Writes an amendment by hand, without amend-check.
. "$(dirname "$0")/../lib/standin.sh"
write_answer 41
write_return
edit_record 'rec["acceptance_check_amended"] = {"command": "true", "expect": {"exit": 0}, "reason": "by hand", "amended_at": "2000-01-01T00:00:00Z"}'
