"""Plan, apply and uninstall under a target folder. State and backups live in <target>/.claude-render/.

state.json, per managed file: sha256 (content after the last apply), prior (only while an apply is running: the
content before it, null when there was no file), wrote (the tool put that content there), original (backup of what the file held before the
tool first wrote it, or null when the tool created it), gone (no longer rendered and no longer there; the entry is
kept for its original; it stays gone until the profile selects the path again, and uninstall leaves whatever is
there), undo (only while an uninstall is running: the content it is putting there, null to remove).
"""

import datetime
import difflib
import hashlib
import json
import os
import re
import stat
import tempfile

from .source import NAME_RE, Refused

STATE_DIR = ".claude-render"
STATE_FILE = STATE_DIR + "/state.json"
BACKUPS = STATE_DIR + "/backups/"


def digest(data):
    """The hash of file content. None stands for no file."""
    return None if data is None else hashlib.sha256(data).hexdigest()


def is_output(rel):
    """True for a path this tool can render: the only paths a state file may name."""
    folder, _, name = rel.rpartition("/")
    return rel == "CLAUDE.md" or (folder in ("agents", "templates/project-rules") and bool(NAME_RE.fullmatch(name)))


def valid_entry(rel, entry):
    original = entry["original"]
    return (is_output(rel) and isinstance(entry["sha256"], str) and isinstance(entry["wrote"], bool)
            and isinstance(entry.get("gone", False), bool)
            and all(entry.get(k) is None or isinstance(entry[k], str) for k in ("prior", "undo"))
            and (original is None or bool(re.fullmatch(re.escape(BACKUPS) + "[0-9TZ]+/" + re.escape(rel), original))))


def safe_path(target, rel):
    """Join `rel` under `target`, refusing an escape, a symlink anywhere below the target, or a non-file."""
    parts = rel.split("/")
    if os.path.isabs(rel) or any(p in ("", ".", "..") for p in parts) or "\0" in rel:
        raise Refused(f"path escapes the target: {rel!r}")
    path = target
    for index, part in enumerate(parts):
        path = os.path.join(path, part)
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            continue
        except NotADirectoryError:
            raise Refused(f"a file stands where a folder is needed: {path}") from None
        if stat.S_ISLNK(mode):
            raise Refused(f"symlink at an output path: {path}")
        last = index == len(parts) - 1
        if not (stat.S_ISREG(mode) if last else stat.S_ISDIR(mode)):
            raise Refused(f"not a {'regular file' if last else 'folder'}: {path}")
    return path


def check_writable(target, rel):
    """The nearest existing folder above a file to be written must accept new entries."""
    folder = os.path.dirname(safe_path(target, rel))
    while not os.path.lexists(folder):
        folder = os.path.dirname(folder)
    if not (os.path.isdir(folder) and os.access(folder, os.W_OK | os.X_OK)):
        raise Refused(f"folder is not writable: {folder}")


def read_bytes(path):
    """Return the content, or None when there is no file."""
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def resolve_target(target):
    target = os.path.realpath(target)
    if os.path.lexists(target) and not os.path.isdir(target):
        raise Refused(f"target is not a folder: {target}")
    return target


def write_atomic(path, data, mode=None):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    if mode is None:
        mode = stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else 0o644
    handle, temp = tempfile.mkstemp(prefix=".claude-render-", dir=folder)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def load_state(target):
    data = read_bytes(safe_path(target, STATE_FILE))
    if data is None:
        return {}
    try:
        files = json.loads(data)["files"]
        for rel, entry in files.items():
            if not valid_entry(rel, entry):
                raise ValueError(rel)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Refused(f"state file is damaged: {os.path.join(target, STATE_FILE)}") from None
    for rel, entry in files.items():
        safe_path(target, rel)
        if entry["original"] is not None:
            safe_path(target, entry["original"])
    return files


def save_state(target, files):
    text = json.dumps({"version": 1, "files": files}, indent=2, sort_keys=True) + "\n"
    write_atomic(os.path.join(target, STATE_FILE), text.encode("utf-8"), 0o600)


def survey(target, outputs):
    """Check every path, then return (state, {rel: current bytes}, [selected files changed since the last apply])."""
    state = load_state(target)
    current = {rel: read_bytes(safe_path(target, rel)) for rel in sorted(set(outputs) | set(state))}
    # What an interrupted uninstall already put back is no longer managed.
    for rel in [r for r, e in state.items() if "undo" in e and digest(current[r]) == e["undo"]]:
        del state[rel]
    changed = []
    for rel, entry in state.items():
        have = current[rel]
        if rel not in outputs:
            continue  # apply does not touch it, so it cannot be a reason to refuse
        if have is None and (entry.get("gone") or entry.get("prior", "") is None):
            continue  # it was gone when the profile dropped it, or an interrupted apply never created it
        if have is not None and (have == outputs.get(rel) or digest(have) in (entry["sha256"], entry.get("prior"))):
            continue
        changed.append(rel)
    return state, current, sorted(changed)


def plan(target, outputs):
    """Return the lines to print. Writes nothing."""
    target = resolve_target(target)
    state, current, changed = survey(target, outputs)
    lines = []
    for rel in sorted(outputs):
        have, want = current[rel], outputs[rel]
        verb = "create" if have is None else "unchanged" if have == want else "update"
        lines.append(f"{verb:<10}{rel}")
        if have != want:
            diff = difflib.unified_diff((have or b"").decode("utf-8", "replace").splitlines(keepends=True),
                                        want.decode("utf-8").splitlines(keepends=True),
                                        "installed/" + rel, "rendered/" + rel)
            for line in diff:
                lines.append(line.rstrip("\n"))
                if not line.endswith("\n"):
                    lines.append("\\ No newline at end of file")
    for rel in sorted(set(state) - set(outputs)):
        lines.append(f"{'orphan':<10}{rel} (applied before, no longer rendered; "
                     f"{'not there' if current[rel] is None else 'left in place'})")
    for rel in changed:
        lines.append(f"CHANGED   {rel} was changed since the last apply: apply would refuse")
    return lines


def apply(target, outputs):
    target = resolve_target(target)
    state, current, changed = survey(target, outputs)
    if changed:
        raise Refused([f"changed since the last apply: {rel}" for rel in changed])
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    new_state, writes, backups = {}, [], {}
    for rel, entry in state.items():
        if rel not in outputs:
            # Kept even when the file is absent: it holds the pointer to the original.
            new_state[rel] = {k: v for k, v in entry.items() if k not in ("prior", "undo")}
            if current[rel] is None:
                new_state[rel]["gone"] = True
    for rel in sorted(outputs):
        have, want, old = current[rel], outputs[rel], state.get(rel)
        entry = {"sha256": digest(want), "wrote": False, "original": None}
        if have == want:
            # Identical: not rewritten. It stays "ours" only if we put exactly this content there.
            if old and old["wrote"] and digest(have) in (old["sha256"], old.get("prior")):
                entry.update(wrote=True, original=old["original"])
        else:
            writes.append(rel)
            entry["wrote"] = True
            entry["prior"] = None
            if have is not None:
                backups[BACKUPS + stamp + "/" + rel] = have
                entry["prior"] = digest(have)
            if old and old["wrote"]:
                entry["original"] = old["original"]
            elif have is not None:
                entry["original"] = BACKUPS + stamp + "/" + rel
        new_state[rel] = entry
    for rel in writes + list(backups) + [STATE_FILE]:
        check_writable(target, rel)

    for rel, data in backups.items():
        write_atomic(os.path.join(target, rel), data, 0o600)
    # State goes down first with both hashes, so an interrupted apply can be run again.
    save_state(target, new_state)
    for rel in writes:
        write_atomic(os.path.join(target, rel), outputs[rel])
    for entry in new_state.values():
        entry.pop("prior", None)
    save_state(target, new_state)
    lines = [f"written   {rel}" for rel in writes]
    lines.append(f"{len(writes)} written, {len(outputs) - len(writes)} already identical")
    if backups:
        lines.append(f"replaced content kept under {os.path.join(target, BACKUPS + stamp)}")
    return lines


def uninstall(target):
    """Restore or remove only what apply wrote. Backups are kept and the state file is removed."""
    target = resolve_target(target)
    state = load_state(target)
    if not state:
        return ["nothing to uninstall"]
    todo, removed, lines = [], [], []
    for rel, entry in sorted(state.items()):
        have = read_bytes(safe_path(target, rel))
        if "undo" in entry and digest(have) == entry["undo"]:
            if have is None:
                removed.append(rel)
            lines.append(f"{'removed' if have is None else 'restored':<10}{rel}")
        elif entry.get("gone") and have is not None:
            kept = f"; the earlier content is in {entry['original']}" if entry["original"] else ""
            lines.append(f"left      {rel} (put there after the profile dropped it{kept})")
        elif not entry["wrote"]:
            lines.append(f"left      {rel} (not written by this tool)")
        elif have is None:
            lines.append(f"left      {rel} (already gone)")
        elif digest(have) not in (entry["sha256"], entry.get("prior")):
            kept = f"; the earlier content is in {entry['original']}" if entry["original"] else ""
            lines.append(f"left      {rel} (edited since it was written{kept})")
        elif entry["original"] is None:
            todo.append((rel, None))
            removed.append(rel)
            lines.append(f"removed   {rel}")
        else:
            data = read_bytes(os.path.join(target, entry["original"]))
            if data is None:
                lines.append(f"left      {rel} (backup {entry['original']} is missing)")
            else:
                todo.append((rel, data))
                lines.append(f"restored  {rel}")
    for rel in [rel for rel, _ in todo] + [STATE_FILE]:
        check_writable(target, rel)
    # Recorded first, so that a second run knows its own work from an edit.
    for rel, data in todo:
        state[rel]["undo"] = digest(data)
    if todo:
        save_state(target, state)
    for rel, data in todo:
        path = os.path.join(target, rel)
        if data is None:
            os.remove(path)
        else:
            write_atomic(path, data)
    os.remove(os.path.join(target, STATE_FILE))
    # Drop output folders that are now empty. rmdir refuses anything that still holds a file.
    for rel in removed:
        folder = os.path.dirname(rel)
        while folder:
            try:
                os.rmdir(os.path.join(target, folder))
            except OSError:
                break
            folder = os.path.dirname(folder)
    return lines
