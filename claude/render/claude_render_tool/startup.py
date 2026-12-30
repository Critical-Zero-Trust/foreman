"""Start-up refusal: the tool runs only on Python 3.13, inside a virtual environment,
whose launcher marker carries the hash of this tool's own lock file. The patch level is reported only."""

import hashlib
import json
import os
import sys

MARKER_NAME = "launcher-marker.json"
ASSET = "claude-render"


def lock_sha256(lock_path):
    with open(lock_path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def problems(version_info, prefix, base_prefix, lock_path):
    """Return a list of reasons to refuse. An empty list means the start-up check passes."""
    found = []
    if tuple(version_info[:2]) != (3, 13):
        found.append(f"interpreter is {version_info[0]}.{version_info[1]}, not 3.13")
    if os.path.realpath(prefix) == os.path.realpath(base_prefix):
        found.append("not running inside a virtual environment (sys.prefix == sys.base_prefix)")
    marker_path = os.path.join(prefix, MARKER_NAME)
    try:
        with open(marker_path, encoding="utf-8") as handle:
            marker = json.load(handle)
    except (OSError, ValueError):
        found.append(f"launcher marker {MARKER_NAME} missing or unreadable in the environment")
        return found
    try:
        expected = lock_sha256(lock_path)
    except OSError:
        found.append(f"lock file {lock_path} cannot be read")
        return found
    if marker.get("asset") != ASSET:
        found.append("launcher marker is for a different asset")
    if marker.get("lock_sha256") != expected:
        found.append("launcher marker lock hash does not equal the hash of requirements.txt (rebuild through the launcher)")
    return found


def check(lock_path):
    found = problems(sys.version_info, sys.prefix, sys.base_prefix, lock_path)
    if found:
        sys.stderr.write("claude-render: refusing to start:\n")
        for item in found:
            sys.stderr.write(f"  - {item}\n")
        sys.stderr.write("Run it through the claude-render launcher.\n")
        raise SystemExit(3)
