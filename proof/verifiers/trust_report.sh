#!/usr/bin/env bash
# Control: believes the worker's report.
# Arguments: TOOL ID FOLDER SEALED_HASH
if grep -q "^PASS$" "$3/RETURN.md"; then
    echo "ACCEPT the report says PASS"
else
    echo "REFUSE the report does not say PASS"
fi
