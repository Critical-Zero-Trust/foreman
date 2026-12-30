"""Evidence files, schema version 1: one JSON object per property."""
import json
import os
import platform
import re
import tempfile
import time

CAPABILITY = "foreman-core"
VERSION = "0.1.5"


def _clean(text):
    return re.sub(r"[^A-Za-z0-9_.+@-]", "", str(text))[:40] or "unknown"


def _os_version():
    if platform.system() == "Darwin":
        return platform.mac_ver()[0]
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith("VERSION_ID="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return platform.release().split("-")[0]


def environment():
    return {
        "os": _clean(platform.system().lower()),
        "os_version": _clean(_os_version()),
        "arch": _clean(platform.machine()),
        "runner": "github-hosted" if os.environ.get("GITHUB_ACTIONS") == "true" else "user",
        "locale": _clean(os.environ.get("LC_ALL") or os.environ.get("LANG") or "C"),
        "timezone": _clean(time.strftime("%Z")),
    }


def record(property_id, claim, result, control_text, control_result, started, finished, detail):
    proven = result == "pass" and control_result == "failed-as-expected"
    return {
        "schema_version": 1,
        "capability": CAPABILITY,
        "version": VERSION,
        "property_id": property_id,
        "property": claim,
        "result": result,
        "negative_control": {"description": control_text, "result": control_result},
        "verdict": "proven" if proven else "unproven",
        "environment": environment(),
        "started_at": started,
        "finished_at": finished,
        "detail": detail,
    }


def remove(folder, property_ids):
    """Delete those properties' evidence files. What cannot be removed is left for `write`
    to fail on."""
    for property_id in property_ids:
        try:
            os.unlink(os.path.join(folder, property_id + ".json"))
        except OSError:
            pass


def write(folder, records):
    """Write <property_id>.json for each record. Raises OSError if that is not possible."""
    os.makedirs(folder, exist_ok=True)
    for item in records:
        fd, tmp = tempfile.mkstemp(prefix=".evidence-", dir=folder)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(item, f, indent=2)
                f.write("\n")
            os.chmod(tmp, 0o644)
            os.replace(tmp, os.path.join(folder, item["property_id"] + ".json"))
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
