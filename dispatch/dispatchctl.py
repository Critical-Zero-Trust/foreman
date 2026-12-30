#!/usr/bin/env python3
"""dispatchctl -- a record of each delegated task (a "dispatch"), as a command line tool.
Standard library only. See README.md.

Subcommands: init, config, dispatch, seal, amend-check, list, confirm, validate, audit, lint.

Two properties the tool keeps:

* No stored verdicts. DISPATCH.json holds facts (paths, hashes, timestamps, a role name)
  only. Every state word ("drafted", "running", "confirmed", "accepted", ...) is derived
  from those facts each time it is asked for, and is never written into the record.
* Confirmation is re-derivation. `confirm --run` executes the declared acceptance check
  itself; it never trusts a worker's own claim of success.
"""
import argparse
import errno
import glob
import hashlib
import io
import json
import math
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone, timedelta

HOME = os.path.expanduser("~")

SCHEMA_VERSION = 1
CONFIG_NAME = "dispatch.json"
CONFIG_DEFAULTS = {"abandoned_after_h": 24, "check_timeout_s": 600}
CONFIG_KEYS = {"schema_version", "effort_roots", "abandoned_after_h", "check_timeout_s"}
STARTER_CONFIG = {
    "schema_version": SCHEMA_VERSION,
    "effort_roots": ["~/foreman-efforts"],
    "abandoned_after_h": 24,
    "check_timeout_s": 600,
}

WELL_FORMED_STATUSES = {"done", "partial", "blocked"}


class Extension:
    """What a script that imports this file may add: pass a subclass to main(extension=...)."""

    # Options of the check command, besides `cd`, whose value is a folder that the paths under
    # "## Evidence" may be relative to.
    folder_options = ()

    def add_arguments(self, command, parser):
        """Add options to the parser of one subcommand."""

    def record_fields(self, args):
        """Extra keys for a new record. Called before `dispatch` writes anything."""
        return {}

    def seal_fields(self, record):
        """Extra keys that `seal` sets on the record."""
        return {}

    def lint(self, record):
        """Extra `lint` findings for one record, as (code, text) pairs."""
        return []

    def audit_lines(self):
        """Extra lines that `audit` prints at its end."""
        return []


EXTENSION = Extension()


# --------------------------------------------------------------------------- utilities --

def now_dt():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        when = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    # a time with no zone is read as UTC: it cannot be compared with one that has a zone
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def sha256_bytes(b):
    return "sha256:" + hashlib.sha256(b).hexdigest()


class NotRegularFile(OSError):
    """A folder, a named pipe or a device where a file was expected."""


def open_regular(path, mode="rb", follow=True, **kwargs):
    """The one way to open a file that a worker can replace. It never waits for the other end
    of a named pipe, and the type is that of the file that was opened, so a swap between a
    test and the open cannot happen. With follow=False a symbolic link is refused."""
    flags = os.O_NONBLOCK | (os.O_RDWR if "+" in mode else os.O_RDONLY)
    if not follow:
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotRegularFile(errno.EINVAL, "not a regular file", path)
        return os.fdopen(fd, mode, **kwargs)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass   # the file object may have closed it, and the first exception must stand
        raise


def read_bytes(path):
    with open_regular(path) as f:
        return f.read()


def sha256_file(path):
    return sha256_bytes(read_bytes(path))


def sha256_json(obj):
    """Canonical hash of a JSON-serializable value; null (not a hash) when it is empty."""
    if not obj:
        return None
    canon = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(canon)


def norm_hash(h):
    """Strip an optional 'sha256:' prefix and lowercase, for tolerant comparison: records
    and returns write a hash both with and without the prefix."""
    if h is None:
        return None
    h = str(h).strip()
    if h.startswith("sha256:"):
        h = h[len("sha256:"):]
    return h.lower()


NOT_VERIFIED = "check not verified against a seal"


def check_to_run(rec):
    """(command, expect, using_amendment): what `confirm --run` executes. An amendment is a
    path correction to the same check, so its `expect` (copied from the sealed check by
    `amend-check`) goes with it."""
    check = rec.get("acceptance_check")
    if not isinstance(check, dict):
        check = {}
    amended = rec.get("acceptance_check_amended")
    if isinstance(amended, dict) and amended.get("command"):
        return amended["command"], amended.get("expect", check.get("expect", {})), True
    return check.get("command", ""), check.get("expect", {}), False


def check_hash(command, expect):
    """The hash `seal` and `amend-check` print: the command and `expect`, nothing else."""
    return sha256_json({"command": command, "expect": expect})


def stage_file(path, text):
    """Write `text` to a temporary file beside `path`, with the mode `path` has or would get.
    An existing file that cannot be written is left alone."""
    try:
        old = os.lstat(path)
    except FileNotFoundError:
        old = None
    if old is not None and stat.S_ISREG(old.st_mode):
        if not os.access(path, os.W_OK):
            raise PermissionError(f"not writable: {path}")
        mode = stat.S_IMODE(old.st_mode)
    else:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(prefix=".write-", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, mode)
    except BaseException:
        os.unlink(tmp)
        raise
    return tmp


class WriteFailed(OSError):
    """A file of a write could not be written. The other files are as before."""


class NotPutBack(WriteFailed):
    """A second file could not be written, and a first one could not be put back."""


def write_error_line(did, e):
    """The line that reports a failed write of the files of a dispatch."""
    what = f"{os.path.basename(e.filename)} could not be written ({e.strerror})"
    if isinstance(e, NotPutBack):
        return (f"error: {did}: {what}, and {os.path.basename(e.filename2)} could not be put "
                f"back. Check it by hand: {e.filename2}")
    return f"refused: {did}: {what}: {e.filename}; nothing was changed"


def say_once(error, line):
    """Print the line that reports `error` and mark the error as reported, so that `main` does
    not print it again. Ctrl-C is held back between the two."""
    mask = getattr(signal, "pthread_sigmask", None)
    before = None if mask is None else mask(signal.SIG_BLOCK, ())
    try:
        if mask is not None:
            mask(signal.SIG_BLOCK, [signal.SIGINT])
        print(line, file=sys.stderr)
        error.reported = True
    finally:
        if mask is not None:
            mask(signal.SIG_SETMASK, before)


def keep_copy(path):
    """A temporary copy of the file at `path`, with its mode and times, or None if there is no
    file."""
    try:
        with open_regular(path, follow=False) as f:
            data, old = f.read(), os.fstat(f.fileno())
    except FileNotFoundError:
        return None
    fd, tmp = tempfile.mkstemp(prefix=".write-", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, stat.S_IMODE(old.st_mode))
        os.utime(tmp, ns=(old.st_atime_ns, old.st_mtime_ns))
    except BaseException:
        os.unlink(tmp)
        raise
    return tmp


# The signals that stop the tool. A write is not interrupted by them.
HELD_SIGNALS = ("SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT")


def write_files(*pairs):
    """Every write into a dispatch folder, as (path, text) pairs. INT, TERM, HUP and QUIT are
    held back for the whole write, so it leaves every file new, or every file as before, and no
    temporary file. A held signal is delivered when the write has ended. `kill -9` cannot be
    held. On a system without signal.pthread_sigmask (not macOS or Linux) nothing is held,
    and an interrupt can leave what a kill can leave."""
    mask = getattr(signal, "pthread_sigmask", None)
    if mask is None:
        _write_files(pairs)
        return
    before = mask(signal.SIG_BLOCK, ())   # reads the mask and changes nothing
    try:
        # A signal that arrived just before is raised by this call, before anything is written.
        mask(signal.SIG_BLOCK, [getattr(signal, name) for name in HELD_SIGNALS])
        _write_files(pairs)
    finally:
        mask(signal.SIG_SETMASK, before)


def _write_files(pairs):
    """Each file is written in full to a temporary file first, then each is moved over its
    target. If a step fails, the targets already moved are put back as they were, and the
    error names the target that failed. A symbolic link at a single or last target is
    replaced, never followed."""
    staged, copies, moved = [], {}, []
    path = None
    try:
        for path, text in pairs:
            staged.append((stage_file(path, text), path))
        for _tmp, path in staged[:-1]:
            copies[path] = keep_copy(path)
        for tmp, path in staged:
            os.replace(tmp, path)
            moved.append(path)
    except OSError as error:
        left = []
        for done in reversed(moved):
            try:
                if copies[done] is None:
                    os.unlink(done)
                else:
                    os.replace(copies[done], done)
            except OSError:
                left.append(done)
        if left:
            raise NotPutBack(error.errno, error.strerror, path, None, left[0]) from None
        raise WriteFailed(error.errno, error.strerror or str(error), path) from None
    finally:
        for tmp in [t for t, _path in staged] + list(copies.values()):
            if tmp is not None and os.path.lexists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass   # it must not hide the reason for a refusal


def write_file(path, text):
    write_files((path, text))


def record_text(record):
    return json.dumps(record, indent=1, sort_keys=True) + "\n"


def write_record(dpath, record):
    write_file(dpath, record_text(record))


def record_is_writable(dpath):
    try:
        with open_regular(dpath, "r+b"):
            pass
        # write_file also needs to create a file beside the record
        if not os.access(os.path.dirname(dpath) or ".", os.W_OK | os.X_OK):
            raise PermissionError
        return True
    except OSError:
        print(f"refused: the record cannot be written: {dpath}", file=sys.stderr)
        return False


def age_str(delta):
    total_s = int(delta.total_seconds())
    neg = total_s < 0
    total_s = abs(total_s)
    d, rem = divmod(total_s, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    if d:
        out = f"{d}d{h}h"
    elif h:
        out = f"{h}h{m}m"
    else:
        out = f"{m}m"
    return ("-" + out) if neg else out


def mkid(prefix="d"):
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


# ------------------------------------------------------------------------- configuration --
#
# One JSON file. The first source that applies wins and files are never merged:
#   1. --config PATH
#   2. DISPATCHCTL_CONFIG
#   3. $FOREMAN_CONFIG_DIR/dispatch.json
#   4. $XDG_CONFIG_HOME/foreman/dispatch.json, or ~/.config/foreman/dispatch.json
# A file named by 1 or 2 is used or the tool stops; only 3 and 4 are searched. Nothing is
# read from the current folder or its parents, and only `init` and `config migrate` write.


class ConfigError(Exception):
    """A configuration refusal. The text names the file and the key, never a value."""


def _named_source(flag):
    """(path, source) when a file is named outright, else None. A variable that is set but
    empty still counts as naming a file: it must not fall through to another one."""
    if flag is not None:
        return flag, "--config"
    if "DISPATCHCTL_CONFIG" in os.environ:
        return os.environ["DISPATCHCTL_CONFIG"], "DISPATCHCTL_CONFIG"
    return None


def _folder_sources():
    """The two searched places, in order, as (path, source)."""
    out = []
    if "FOREMAN_CONFIG_DIR" in os.environ:
        folder = os.environ["FOREMAN_CONFIG_DIR"]
        if not folder:
            raise ConfigError("E-CONFIG-UNREADABLE FOREMAN_CONFIG_DIR (set but empty)")
        out.append((os.path.join(os.path.expanduser(folder), CONFIG_NAME), "FOREMAN_CONFIG_DIR"))
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    if os.path.isabs(xdg):
        out.append((os.path.join(xdg, "foreman", CONFIG_NAME), "XDG_CONFIG_HOME"))
    else:
        out.append((os.path.join(HOME, ".config", "foreman", CONFIG_NAME), "the user config folder"))
    return out


def find_config(flag=None):
    """Return (path, source) of the configuration file to use."""
    named = _named_source(flag)
    if named:
        path, source = named
        path = os.path.expanduser(path)
        if not os.path.isfile(path):
            raise ConfigError(f"E-CONFIG-UNREADABLE {source}: {path or '(empty)'}")
        return path, source
    for path, source in _folder_sources():
        if os.path.lexists(path):
            if not os.path.isfile(path):
                raise ConfigError(f"E-CONFIG-UNREADABLE {source}: {path}")
            return path, source
    raise ConfigError("E-CONFIG-NONE no configuration file found; run 'dispatchctl init' to "
                      "write a starter file, or name one with --config or DISPATCHCTL_CONFIG")


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def check_config(data, path):
    """Strict check of a parsed configuration; raises ConfigError on the first problem."""
    if not isinstance(data, dict):
        raise ConfigError(f"E-CONFIG-TYPE (top level) in {path}")
    version = data.get("schema_version", SCHEMA_VERSION)
    if not _is_int(version):
        raise ConfigError(f"E-CONFIG-TYPE schema_version in {path}")
    if version != SCHEMA_VERSION:
        raise ConfigError(f"E-CONFIG-VERSION schema_version in {path} (only {SCHEMA_VERSION} is accepted)")
    for key in sorted(data):
        if key not in CONFIG_KEYS:
            raise ConfigError(f"E-CONFIG-UNKNOWN-KEY {key} in {path}")
    roots = data.get("effort_roots")
    if not isinstance(roots, list) or not roots or not all(
            isinstance(r, str) and r.strip() and "\0" not in r for r in roots):
        raise ConfigError(f"E-CONFIG-TYPE effort_roots in {path} (a list of at least one folder is required)")
    hours = data.get("abandoned_after_h", CONFIG_DEFAULTS["abandoned_after_h"])
    finite = not isinstance(hours, float) or math.isfinite(hours)
    if not _is_number(hours) or not finite or not hours > 0:
        raise ConfigError(f"E-CONFIG-TYPE abandoned_after_h in {path} (a number above 0)")
    timeout = data.get("check_timeout_s", CONFIG_DEFAULTS["check_timeout_s"])
    if not _is_int(timeout) or not 1 <= timeout <= 86400:
        raise ConfigError(f"E-CONFIG-TYPE check_timeout_s in {path} (a whole number from 1 to 86400)")


def read_config_file(path):
    """Return (text, parsed and checked data) for one configuration file."""
    try:
        with open_regular(path, "r", encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        raise ConfigError(f"E-CONFIG-UNREADABLE {path}") from None
    def unique_keys(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ConfigError(f"E-CONFIG-JSON duplicate key {key!r} in {path}")
            out[key] = value
        return out

    def no_constants(_name):
        raise ConfigError(f"E-CONFIG-JSON {path} (NaN and Infinity are not JSON)")

    try:
        data = json.loads(text, object_pairs_hook=unique_keys, parse_constant=no_constants)
    except ValueError as e:
        raise ConfigError(f"E-CONFIG-JSON {path} (line {getattr(e, 'lineno', '?')})") from None
    except RecursionError:
        raise ConfigError(f"E-CONFIG-JSON {path} (nested too deeply)") from None
    check_config(data, path)
    return text, data


def load_config(flag=None):
    """The effective configuration: defaults filled in, relative effort roots taken from the
    configuration file's own folder. `_path`, `_source` and `_has_version` describe it."""
    path, source = find_config(flag)
    _text, data = read_config_file(path)
    base = os.path.dirname(os.path.abspath(path))
    roots = []
    for root in data["effort_roots"]:
        root = os.path.expanduser(root)
        roots.append(root if os.path.isabs(root) else os.path.normpath(os.path.join(base, root)))
    cfg = dict(CONFIG_DEFAULTS)
    cfg.update(data)
    cfg["effort_roots"] = roots
    cfg["schema_version"] = SCHEMA_VERSION
    cfg["_path"] = path
    cfg["_source"] = source
    cfg["_has_version"] = "schema_version" in data
    return cfg


def missing_version_line(cfg):
    return (f"L-D7 {cfg['_path']}: no schema_version key, read as {SCHEMA_VERSION}; "
            "'dispatchctl config migrate' writes it [info]")


def cmd_init(args):
    flag = args.path if args.path is not None else getattr(args, "config", None)
    named = _named_source(flag)
    if named:
        path, source = named
        if not path:
            raise ConfigError(f"E-CONFIG-UNREADABLE {source}: (empty)")
        path = os.path.expanduser(path)
    else:
        path = _folder_sources()[0][0]
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    except (OSError, ValueError):
        raise ConfigError(f"E-CONFIG-UNWRITABLE {path}: cannot make its folder") from None
    try:
        with open(path, "x", encoding="utf-8") as f:
            json.dump(STARTER_CONFIG, f, indent=2)
            f.write("\n")
    except FileExistsError:
        print(f"refused: {path} already exists; init never overwrites a file", file=sys.stderr)
        return 2
    except (OSError, ValueError):
        raise ConfigError(f"E-CONFIG-UNWRITABLE {path}") from None
    print(f"wrote {path}")
    print("  next: edit effort_roots, the folders that hold the dispatch folders")
    return 0


def cmd_config(args):
    if args.action == "migrate":
        return migrate_config(getattr(args, "config", None))
    if not args.show:
        print("usage: dispatchctl config --show | dispatchctl config migrate", file=sys.stderr)
        return 2
    cfg = load_config(getattr(args, "config", None))
    print(f"config file: {cfg['_path']}")
    print(f"chosen by: {cfg['_source']}")
    for key in ("schema_version", "effort_roots", "abandoned_after_h", "check_timeout_s"):
        print(f"{key}: {json.dumps(cfg[key])}")
    if not cfg["_has_version"]:
        print(missing_version_line(cfg))
    return 0


def migrate_config(flag):
    """Write schema_version into an existing file and change nothing else."""
    path, _source = find_config(flag)
    path = os.path.realpath(path)   # keep a symlink a symlink: replace what it points at
    raw = read_bytes(path)
    _text, data = read_config_file(path)
    if "schema_version" in data:
        print(f"nothing to do: {path} already has schema_version")
        return 0
    # Insert the key as text after the opening brace, so layout and order stay as they were.
    head, brace, rest = raw.partition(b"{")
    space = rest[:len(rest) - len(rest.lstrip())]
    key = b'"schema_version": %d,' % SCHEMA_VERSION
    if b"\n" in space:
        new = head + brace + space + key + rest
    else:
        new = head + brace + key + b" " + rest
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".dispatch-", dir=os.path.dirname(path))
        with os.fdopen(fd, "wb") as f:
            f.write(new)
        os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
        os.replace(tmp, path)
    except OSError:
        raise ConfigError(f"E-CONFIG-UNWRITABLE {path}") from None
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
    print(f"migrated {path}: added schema_version {SCHEMA_VERSION}")
    return 0


def is_gitdir_file(path):
    """True for the `.git` file of a worktree or submodule; a stray file is not one."""
    try:
        with open_regular(path) as f:
            return f.read(7) == b"gitdir:"
    except OSError:
        return False


def find_git_root(start):
    d = os.path.abspath(start)
    while True:
        # A folder in a checkout, a file in a git worktree: each worktree is its own root.
        git = os.path.join(d, ".git")
        if os.path.isdir(git) or is_gitdir_file(git):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def find_effort_root(folder):
    """The repository of an effort folder, or None. The search starts at the folder's parent: the
    worker writes in its effort folder, so a `.git` there never makes it the repository."""
    return find_git_root(os.path.dirname(os.path.abspath(folder)))


# ----------------------------------------------------------------------------- one record --

TEXT_FIELDS = ("kind", "mode", "agent_type", "brief_sha256", "dispatched_at", "expected_by",
               "validation", "successor_of")
MINUTE_FIELDS = ("heartbeat_max_age_min", "expected_after_min")
MAX_MINUTES = 500_000_000   # about 950 years: a later time cannot be computed


def _is_text(value):
    """True for a string that can also be printed (no half of a surrogate pair)."""
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def record_type_error(rec):
    """The first field of a record that the tool reads and that has the wrong type, as a line
    that names it, or None. `dispatch_id` is required. The others may be absent, and all but
    the minute counts may be null."""
    if not _is_text(rec.get("dispatch_id")):
        return "field dispatch_id has the wrong type (text is required)"
    for key in TEXT_FIELDS:
        if rec.get(key) is not None and not _is_text(rec[key]):
            return f"field {key} has the wrong type (text or null)"
    for key in MINUTE_FIELDS:
        if key in rec and not (_is_number(rec[key]) and abs(rec[key]) <= MAX_MINUTES):
            return f"field {key} has the wrong type (a number of minutes)"
    result = rec.get("acceptance_result")
    if result is not None and not isinstance(result, dict):
        return "field acceptance_result has the wrong type (an object or null)"
    for key in ("acceptance_check", "acceptance_check_amended"):
        check = rec.get(key)
        if check is None:
            continue
        if not isinstance(check, dict):
            return f"field {key} has the wrong type (an object or null)"
        if "command" in check and not _is_text(check["command"]):
            return f"field {key}.command has the wrong type (text)"
        for name in ("reason", "amended_at"):
            if check.get(name) is not None and not _is_text(check[name]):
                return f"field {key}.{name} has the wrong type (text or null)"
        expect = check.get("expect")
        if isinstance(expect, dict) and "stdout_contains" in expect \
                and not _is_text(expect["stdout_contains"]):
            return f"field {key}.expect.stdout_contains has the wrong type (text)"
    return None


class BadField(str):
    """The error text of a record with a wrong field, with the id the record claims."""

    dispatch_id = None


def read_record(dpath):
    """(record, None), or (None, why it cannot be used). The only place a record is read."""
    try:
        with open_regular(dpath, "r") as f:
            rec = json.load(f)
    except NotRegularFile:
        return None, "DISPATCH.json is not a regular file"
    except Exception as e:  # noqa: BLE001 - tolerant scan, never crash list/confirm
        return None, str(e)
    if not isinstance(rec, dict):
        return None, "DISPATCH.json is not a JSON object"
    problem = record_type_error(rec)
    if problem:
        err = BadField(problem)
        err.dispatch_id = rec.get("dispatch_id")
        return None, err
    return rec, None


def scan_records(cfg):
    """Yield (folder, path, record_dict_or_None, parse_error_or_None) for every
    <root>/*/DISPATCH.json under the configured effort roots. Tolerant of malformed JSON."""
    out = []
    seen_folders = set()
    for root in cfg.get("effort_roots", []):
        root = os.path.expanduser(root)
        pattern = os.path.join(root, "*", "DISPATCH.json")
        for path in sorted(glob.glob(pattern)):
            folder = os.path.dirname(path)
            if folder in seen_folders:
                continue
            seen_folders.add(folder)
            rec, err = read_record(path)
            out.append((folder, path, rec, err))
    return out


# ----------------------------------------------------------- frontmatter (RETURN/VALIDATION) --

def parse_frontmatter(data):
    """Very small '---\\nkey: value\\n---' frontmatter parser -- exactly the shape used by
    RETURN.md and VALIDATION.md. `data` is the file's bytes. Returns {} if unparsable."""
    try:
        text = io.TextIOWrapper(io.BytesIO(data), errors="replace").read()
    except Exception:
        return {}
    if not text.startswith("---"):
        return {}
    lines = text.split("\n")
    fm = {}
    i = 1
    while i < len(lines) and lines[i].strip() != "---":
        line = lines[i]
        if ":" in line:
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip()
        i += 1
    return fm


def read_frontmatter(path, follow=True):
    """The frontmatter of a file, {} if it is absent, unreadable or not a regular file (never
    raises -- confirm/list must tolerate a hand-edited file)."""
    try:
        with open_regular(path, follow=follow) as f:
            data = f.read()
    except Exception:
        return {}
    return parse_frontmatter(data)


def extract_section(text, heading_prefix):
    """Return the body of the first '## <heading_prefix>...' markdown section (up to the
    next '## ' heading or EOF). Tolerant of heading variants
    ('## Evidence', '## Deviations (recorded per ...)', etc.) via a prefix match."""
    lines = text.split("\n")
    start = None
    for i, line in enumerate(lines):
        if line.startswith("## ") and line[3:].strip().lower().startswith(heading_prefix.lower()):
            start = i + 1
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    return "\n".join(lines[start:end])


PATH_RE = re.compile(r"[`\"']((?:/|~/|\./)?(?:[\w.-]+/)+[\w.\-]+\.[A-Za-z0-9]{1,6})[`\"']")


def cd_targets(command, repo_root):
    """Directories the acceptance command `cd`s into, resolved against the repo root --
    RETURN.md evidence is usually pasted from a shell sitting in one of them."""
    out = []
    patterns = [r"(?:^|&&|;|\|\|)\s*cd\s+([^\s;&|]+)"]
    patterns += [re.escape(o) + r"\s+([^\s;&|]+)" for o in EXTENSION.folder_options]
    for pattern in patterns:
        for m in re.finditer(pattern, command or ""):
            t = os.path.expanduser(m.group(1))
            out.append(t if os.path.isabs(t) else os.path.join(repo_root or "", t))
    return out


def evidence_paths_resolve(evidence_text, folder, repo_root, extra_roots=()):
    """Extract path-like tokens from the Evidence section and check each resolves against
    (in order) the dispatch folder, the repo root, or as given (absolute/~). This is a
    heuristic scan -- the real Evidence sections are prose plus pasted command output, not
    a clean manifest -- so: no candidate paths found => vacuously true (nothing asserted);
    any candidate found => every one of them must resolve."""
    if evidence_text is None:
        return False, ["no Evidence section found"]
    candidates = set(PATH_RE.findall(evidence_text))
    if not candidates:
        return True, []
    missing = []
    for p in candidates:
        pe = os.path.expanduser(p)
        tried = [pe] if os.path.isabs(pe) else [
            os.path.join(folder, pe),
            os.path.join(repo_root or folder, pe),
        ] + [os.path.join(r, pe) for r in extra_roots]
        if not any(os.path.exists(t) for t in tried):
            missing.append(p)
    return (len(missing) == 0), missing


# --------------------------------------------------------------------- dead-path refusal --
#
# A check that names another dispatch's effort folder (for example a folder name with the
# wrong date) can never match: `confirm --run` executes the command exactly as sealed, and
# that path never exists under this dispatch's own folder. Such a command is refused at the
# two points where it can enter a record, `dispatch` (first write) and `seal` (last
# checkpoint before the record is treated as live). `lint` warns about records that were
# sealed with one before this refusal existed.


def _effort_root_markers(cfg, repo_root):
    """Both the absolute configured effort roots and, where a repo root is known, their
    path relative to it (the form acceptance_check.command usually uses, since `confirm --run`
    executes with cwd=repo_root). Longest first so a more specific marker matches before a shorter one nested inside it."""
    markers = []
    for r in cfg.get("effort_roots", []):
        r = os.path.expanduser(r).rstrip("/")
        markers.append(r)
        if repo_root:
            rel = os.path.relpath(r, repo_root)
            if not rel.startswith(".."):
                markers.append(rel.rstrip("/"))
    return sorted(set(markers), key=len, reverse=True)


def dead_effort_path_tokens(command, folder, cfg):
    """Tokenize `command` on whitespace; for every token containing a configured effort root
    (absolute or repo-relative), extract the `<root>/<folder>` prefix. Return a list of
    (token, offending_folder_name) for every token whose extracted folder name is NOT this
    dispatch's own folder. A token naming a file that does not exist yet, but INSIDE the right
    folder, is not returned here -- existence is deliberately not checked; only the folder name
    is. Vacuous (empty list) when `command` names no effort-root path at all."""
    if not command:
        return []
    repo_root = find_effort_root(folder)
    own_folder_name = os.path.basename(os.path.normpath(folder))
    markers = _effort_root_markers(cfg, repo_root)
    offenders = []
    for tok in command.split():
        tok_clean = tok.strip("'\";,()")
        for marker in markers:
            prefix = marker + "/"
            idx = tok_clean.find(prefix)
            if idx == -1:
                continue
            rest = tok_clean[idx + len(prefix):]
            sub = rest.split("/", 1)[0]
            if sub and sub != own_folder_name:
                offenders.append((tok, sub))
            break  # matched the most specific marker for this token; don't double-report
    return offenders


def dead_path_refusal_lines(command, folder, cfg, code="E-SEAL-DEAD-PATH"):
    """The refusal lines for `dispatch`/`seal` to print and act on (empty list = fine)."""
    own_folder_name = os.path.basename(os.path.normpath(folder))
    return [f"{code} {tok} (this dispatch's folder is {own_folder_name})"
            for tok, _sub in dead_effort_path_tokens(command, folder, cfg)]


# ----------------------------------------------------------------------------- amend-check --
#
# A record sealed with a dead effort path can never be confirmed: the path is baked into the
# sealed `acceptance_check.command`. `amend-check` is the narrow, audited correction. It
# records a separate fact, `acceptance_check_amended`, beside the untouched original (facts
# only, no verdicts). The one thing an amendment may change is the effort-folder segment of a
# path token; every other token must be byte-identical to the sealed command, and `expect` is
# always copied from the sealed check, never supplied by the caller. An amendment corrects
# where the check looks, never what passing means.


def _token_folder_only_diff(old_tok, new_tok, markers):
    """True iff old_tok and new_tok are identical except for the <folder> segment of a
    <root>/<folder>/<rest> effort-path reference (root = one of `markers`, longest-first).
    Everything before the marker, the marker itself, and everything after the folder segment
    (the <rest>) must match exactly."""
    for marker in markers:
        prefix = marker + "/"
        oi = old_tok.find(prefix)
        ni = new_tok.find(prefix)
        if oi == -1 or ni == -1:
            continue
        if old_tok[:oi + len(prefix)] != new_tok[:ni + len(prefix)]:
            continue
        o_rest = old_tok[oi + len(prefix):]
        n_rest = new_tok[ni + len(prefix):]
        o_folder, _, o_suffix = o_rest.partition("/")
        n_folder, _, n_suffix = n_rest.partition("/")
        if o_suffix == n_suffix:
            return True
    return False


def amend_diff_is_path_only(old_command, new_command, folder, cfg):
    """Return (ok, diff_lines). ok is True iff every token that differs between the sealed
    command and the proposed amendment differs ONLY in an effort-path folder segment (per
    `_token_folder_only_diff`); a token-count mismatch is always a refusal. `diff_lines`
    is printable evidence for an E-AMEND-CHANGES-MORE-THAN-PATH refusal (or, when ok, a
    record of what changed and why it was allowed)."""
    old_toks = (old_command or "").split()
    new_toks = (new_command or "").split()
    diff_lines = []
    if len(old_toks) != len(new_toks):
        diff_lines.append(f"token count differs: {len(old_toks)} (sealed) vs {len(new_toks)} (amendment)")
        return False, diff_lines
    repo_root = find_effort_root(folder)
    markers = _effort_root_markers(cfg, repo_root)
    ok = True
    for i, (o, n) in enumerate(zip(old_toks, new_toks)):
        if o == n:
            continue
        if _token_folder_only_diff(o, n, markers):
            diff_lines.append(f"token[{i}]: '{o}' -> '{n}' (effort-folder only, allowed)")
            continue
        diff_lines.append(f"token[{i}]: '{o}' -> '{n}' (NOT a folder-only change, refused)")
        ok = False
    return ok, diff_lines


# --------------------------------------------------------------------------- state derivation --

def derive_state(folder, rec, cfg, successor_ids, err=None):
    if err is not None:
        return "unparsable"

    if rec.get("brief_sha256") is None or rec.get("dispatched_at") is None:
        base = "drafted"
    else:
        base = _derive_sealed_state(folder, rec)

    # abandoned overrides any non-terminal state past the age threshold (it is what
    # `audit` counts), but never overrides 'drafted' (nothing was dispatched yet)
    # or the two judgement-bearing terminals 'accepted'/'gap'.
    if base not in ("drafted", "accepted", "gap"):
        dispatched_at = parse_iso(rec.get("dispatched_at"))
        if dispatched_at is not None:
            age_h = (now_dt() - dispatched_at).total_seconds() / 3600.0
            if age_h > cfg.get("abandoned_after_h", 24) and rec.get("dispatch_id") not in successor_ids:
                return "abandoned"
    return base


def _derive_sealed_state(folder, rec):
    validation = rec.get("validation")
    if validation:
        vpath = validation if os.path.isabs(validation) else os.path.join(folder, validation)
        vfm = read_frontmatter(vpath, follow=False)   # validate refuses a symbolic link too
        if vfm:
            reviewed_by = (vfm.get("reviewed_by") or "").strip()
            agent_type = (rec.get("agent_type") or "").strip()
            # The reviewer must not be the worker. A reviewed_by text often mentions the
            # worker's agent_type in passing ("... the critic reviewed ..."), so excluding
            # on a substring would misfire. What distinguishes an orchestrator reviewer from
            # a worker reviewing itself is that the identity starts with "orchestrator" and
            # is not verbatim-equal to agent_type.
            reviewer_is_orchestrator = reviewed_by.lower().startswith("orchestrator")
            reviewer_is_not_worker = reviewed_by.lower() != agent_type.lower()
            if vfm.get("author_role") == "orchestrator" and reviewed_by and \
                    reviewer_is_orchestrator and reviewer_is_not_worker:
                verdict = vfm.get("verdict", "")
                if verdict == "accepted":
                    return "accepted"
                if verdict:
                    return "gap"
    ar = rec.get("acceptance_result")
    if ar is not None:
        matched = ar.get("matched") if isinstance(ar, dict) else None
        if matched is True and ar.get("wellformed", True):
            return "confirmed"   # "manual" is NOT confirmed: the orchestrator must --accept-manual; well-formedness is required too
        # recorded but not matching -- still has a return, just not a passing confirmation
    return_path = os.path.join(folder, "RETURN.md")
    if os.path.exists(return_path):
        return "returned"

    hb_path = os.path.join(folder, "work", "HEARTBEAT")
    hb_age_min = None
    if os.path.exists(hb_path):
        hb_age_min = (time.time() - os.path.getmtime(hb_path)) / 60.0
    max_age = rec.get("heartbeat_max_age_min", 15)
    expected_by = parse_iso(rec.get("expected_by"))
    overdue = expected_by is not None and now_dt() > expected_by

    if hb_age_min is not None and hb_age_min > max_age:
        return "dead"
    if overdue:
        return "overdue"
    if hb_age_min is not None and hb_age_min <= max_age:
        return "running"
    return "dispatched"


def build_successor_ids(records):
    ids = set()
    for _folder, _path, rec, err in records:
        if err is not None or rec is None:
            continue
        succ = rec.get("successor_of")
        if succ:
            ids.add(succ)
    return ids


# --------------------------------------------------------------------------------- commands --

BRIEF_SKELETON = """# BRIEF -- {dispatch_id} ({kind}, mode {mode})

## 1. Objective
(one measurable outcome)

## 2. Context
(pointers to files and paths to read, not pasted content)

## 3. Guardrails
(project guardrails that apply, restated, plus task-specific ones)

## 4. Out of scope
(explicit non-goals; files and systems not to touch)

## 5. Success criteria
```
{check_cmd}
```

## 6. Workspace
`{folder}` -- checkpoint to `work/` as you go (`work/HEARTBEAT`, `work/STATUS.json`).

## 7. Return protocol
`RETURN.md` frontmatter `dispatch_id: {dispatch_id}`, `brief_sha256` (the SHA-256 of
`BRIEF.md` as sealed: compute it with `shasum -a 256 BRIEF.md` or `sha256sum BRIEF.md`),
`status`. Then these `##` headings: `## Status`,
`## What was done`, `## Evidence`, `## Deviations`, `## Blockers` (only if status is not done).
`confirm` reads `## Evidence`. Final message: one line, status + this folder's path.
"""


def is_one_name(value):
    """True for a value that can be one part of a path and one line of a record."""
    separators = {"/", os.sep, "\0", "\n", "\r"}
    return value not in ("", ".", "..") and not any(c in value for c in separators)


def cmd_dispatch(args):
    for option, value in (("--slug", args.slug), ("--dispatch-id", args.dispatch_id)):
        if value is not None and not is_one_name(value):
            print(f"refused: E-BAD-NAME {option}: it must be one name: not empty, not '.' or "
                  "'..', with no '/', newline or NUL", file=sys.stderr)
            return 2
    cfg = load_config(getattr(args, "config", None))
    root = os.path.expanduser(args.root) if args.root else cfg["effort_roots"][0]
    date_prefix = datetime.now().strftime("%Y%m%d")
    folder = os.path.join(root, f"{date_prefix}-{args.slug}")

    if os.path.exists(folder):
        print(f"refused: folder already exists: {folder}", file=sys.stderr)
        return 2
    if not args.check_cmd or not args.check_cmd.strip():
        print("refused: --check-cmd is empty (a dispatch needs a declared acceptance check "
              "that the orchestrator will run itself)", file=sys.stderr)
        return 2
    dead_lines = dead_path_refusal_lines(args.check_cmd, folder, cfg)
    if dead_lines:
        for line in dead_lines:
            print(f"refused: {line}", file=sys.stderr)
        return 2
    try:
        expect = json.loads(args.expect) if args.expect else {}
    except json.JSONDecodeError as e:
        print(f"refused: --expect is not valid JSON: {e}", file=sys.stderr)
        return 2

    extra = EXTENSION.record_fields(args)

    dispatch_id = args.dispatch_id or mkid()
    record = {
        "dispatch_id": dispatch_id,
        "issue": {"project": args.issue.split("#")[0].split(":")[0] if args.issue else "?",
                   "ref": args.issue or "(none)"},
        "kind": args.kind,
        "mode": args.mode,
        "model": args.model,
        "agent_type": args.agent,
        "brief_sha256": None,
        "acceptance_check": {"command": args.check_cmd, "expect": expect},
        "dispatched_at": None,
        "expected_after_min": 60 if args.expected_min is None else args.expected_min,
        "expected_by": None,
        "heartbeat_max_age_min": 15 if args.heartbeat_max_min is None else args.heartbeat_max_min,
        "confirmed_at": None,
        "return_sha256": None,
        "acceptance_result": None,
        "validation": None,
        "successor_of": args.successor_of,
    }
    problem = record_type_error(record)
    if problem:
        print(f"refused: {problem}; nothing was written", file=sys.stderr)
        return 2

    os.makedirs(os.path.join(folder, "work"), exist_ok=True)
    os.makedirs(os.path.join(folder, "artifacts"), exist_ok=True)

    brief_path = os.path.join(folder, "BRIEF.md")
    write_file(brief_path, BRIEF_SKELETON.format(
        dispatch_id=dispatch_id, kind=args.kind, mode=args.mode,
        check_cmd=args.check_cmd, folder=folder,
    ))

    record.update(extra)
    dpath = os.path.join(folder, "DISPATCH.json")
    write_record(dpath, record)

    print(f"drafted {dispatch_id} {folder}")
    print(f"  next: edit {brief_path}, then: dispatchctl seal {dispatch_id}")
    return 0


def cmd_seal(args):
    cfg = load_config(getattr(args, "config", None))
    folder, dpath, rec, err = _lookup(args.id, cfg)
    if rec is None:
        print(f"not found or unparsable: {args.id} ({err})", file=sys.stderr)
        return 2
    if rec.get("brief_sha256") is not None:
        print(f"already sealed: {args.id} at {rec.get('dispatched_at')}", file=sys.stderr)
        return 2

    brief_path = os.path.join(folder, "BRIEF.md")
    try:
        brief_hash = sha256_file(brief_path)
    except (FileNotFoundError, NotRegularFile) as e:
        what = "is not a regular file" if isinstance(e, NotRegularFile) else "does not exist"
        print(f"refused: {brief_path} {what}", file=sys.stderr)
        return 2

    acc = rec.get("acceptance_check") or {}
    acc_cmd = acc.get("command", "") if isinstance(acc, dict) else ""
    dead_lines = dead_path_refusal_lines(acc_cmd, folder, cfg)
    if dead_lines:
        # Refuse to seal and record nothing (dpath is not rewritten). A token naming a
        # file that does not yet exist, but INSIDE this dispatch's own folder, is fine; only a
        # token whose extracted folder name is some OTHER dispatch's folder is refused.
        for line in dead_lines:
            print(f"refused: {line}", file=sys.stderr)
        return 2

    rec["brief_sha256"] = brief_hash
    rec.update(EXTENSION.seal_fields(rec))
    dispatched_at = now_dt()
    rec["dispatched_at"] = iso(dispatched_at)
    expected_after_min = rec.pop("expected_after_min", 60)
    rec["expected_by"] = iso(dispatched_at + timedelta(minutes=expected_after_min))

    write_record(dpath, rec)
    print(f"sealed {rec['dispatch_id']} brief_sha256={rec['brief_sha256']} "
          f"expected_by={rec['expected_by']}")
    print(f"check_sha256={check_hash(acc_cmd, acc.get('expect', {}) if isinstance(acc, dict) else {})}")
    return 0


def cmd_amend_check(args):
    """Record acceptance_check_amended -- a path-only correction to a SEALED
    acceptance_check.command that names a dead effort folder, so `confirm --run` can execute
    something that will ever exist. Refuses: not sealed yet (nothing to amend); the sealed
    command names no dead path (E-AMEND-NOT-NEEDED -- there is nothing to correct); the
    proposed command still names a dead path (E-SEAL-DEAD-PATH, same code/logic `seal` uses --
    an amendment that doesn't fix the problem is not an amendment); or the proposed command
    differs from the sealed one in anything beyond the effort-folder token
    (E-AMEND-CHANGES-MORE-THAN-PATH, diff shown). `expect` is never taken from the caller --
    always copied from the sealed check, unchanged, so an amendment can never redefine what
    passing means."""
    cfg = load_config(getattr(args, "config", None))
    folder, dpath, rec, err = _lookup(args.id, cfg)
    if rec is None:
        print(f"not found or unparsable: {args.id} ({err})", file=sys.stderr)
        return 2
    if rec.get("brief_sha256") is None:
        print(f"refused: {args.id} is not sealed yet -- nothing to amend", file=sys.stderr)
        return 2

    check = rec.get("acceptance_check") or {}
    old_command = check.get("command", "") if isinstance(check, dict) else ""

    before = check_hash(old_command, check.get("expect", {}) if isinstance(check, dict) else {})
    if args.sealed is not None and norm_hash(args.sealed) != norm_hash(before):
        print(f"refused: E-CHECK-CHANGED {args.id}: the check to amend is not the one that "
              "was hashed; no amendment was written", file=sys.stderr)
        return 2
    print(f"amended_from_check_sha256={before}")

    old_dead = dead_effort_path_tokens(old_command, folder, cfg)
    if not old_dead:
        print(f"refused: E-AMEND-NOT-NEEDED {args.id}: sealed acceptance_check.command names "
              "no dead effort path -- nothing to correct", file=sys.stderr)
        return 2

    new_dead_lines = dead_path_refusal_lines(args.command, folder, cfg)
    if new_dead_lines:
        for line in new_dead_lines:
            print(f"refused: {line}", file=sys.stderr)
        print("refused: the proposed amendment still names a dead effort path -- an amendment "
              "must FIX the path, not merely restate it", file=sys.stderr)
        return 2

    diff_ok, diff_lines = amend_diff_is_path_only(old_command, args.command, folder, cfg)
    if not diff_ok:
        print(f"refused: E-AMEND-CHANGES-MORE-THAN-PATH {args.id}: an amendment may change "
              "only the effort-folder token; every other token must match the sealed command",
              file=sys.stderr)
        for line in diff_lines:
            print(f"  {line}", file=sys.stderr)
        return 2

    rec["acceptance_check_amended"] = {
        "command": args.command,
        "expect": check.get("expect", {}) if isinstance(check, dict) else {},
        "reason": args.reason,
        "amended_at": iso(now_dt()),
        "amended_by": "orchestrator",
    }
    amended = rec["acceptance_check_amended"]
    amended["check_sha256"] = check_hash(amended["command"], amended["expect"])
    write_record(dpath, rec)
    print(f"amended {rec['dispatch_id']}: acceptance_check_amended.command set")
    print(f"  reason: {args.reason}")
    for line in diff_lines:
        print(f"  {line}")
    if args.sealed is None:
        print(f"  expect: {json.dumps(amended['expect'], sort_keys=True)}")
        print(NOT_VERIFIED)
    print(f"check_sha256={amended['check_sha256']}")
    return 0


def _lookup(id_or_path, cfg):
    """Resolve a dispatch id (scan) or, as a convenience for testing, a folder path that
    directly contains DISPATCH.json."""
    if os.path.isdir(id_or_path):
        dpath = os.path.join(id_or_path, "DISPATCH.json")
        if os.path.exists(dpath):
            rec, err = read_record(dpath)
            return id_or_path, dpath, rec, err
    bad = None
    for folder, path, rec, err in scan_records(cfg):
        if rec is not None and rec.get("dispatch_id") == id_or_path:
            return folder, path, rec, err
        if bad is None and getattr(err, "dispatch_id", None) == id_or_path:
            bad = (folder, path, None, err)
    return bad or (None, None, None, "no matching dispatch_id in configured effort_roots")


def cmd_list(args):
    cfg = load_config(getattr(args, "config", None))
    records = scan_records(cfg)
    successor_ids = build_successor_ids(records)
    lines = []
    json_out = []
    for folder, path, rec, err in records:
        if rec is None:
            state = "unparsable"
            did = "?"
            kind = "?"
            mode = "?"
            age = "?"
        else:
            state = derive_state(folder, rec, cfg, successor_ids, err)
            did = rec.get("dispatch_id", "?")
            kind = rec.get("kind", "?")
            mode = rec.get("mode", "?")
            anchor = parse_iso(rec.get("dispatched_at")) or _folder_ctime(folder)
            age = age_str(now_dt() - anchor) if anchor else "?"
        if args.open and state == "abandoned":
            continue
        why = f" ({err})" if isinstance(err, BadField) else ""
        lines.append(f"{state} {did} {kind} {mode} {folder} {age}{why}")
        json_out.append({"state": state, "dispatch_id": did, "kind": kind, "mode": mode,
                          "folder": folder, "age": age, "error": err})
    if args.json:
        print(json.dumps(json_out, indent=2))
    else:
        for line in lines:
            print(line)
    return 0


def _folder_ctime(folder):
    try:
        return datetime.fromtimestamp(os.path.getctime(folder), tz=timezone.utc)
    except OSError:
        return None


def bad_log_dir(log_dir, dispatch_id):
    """True, with the refusal printed, when the folder for check logs is a symbolic link or is
    something other than a folder."""
    if os.path.islink(log_dir):
        print(f"refused: E-SYMLINK {dispatch_id}: artifacts is a symbolic link", file=sys.stderr)
        return True
    if os.path.exists(log_dir) and not os.path.isdir(log_dir):
        print(f"refused: {dispatch_id}: artifacts is not a folder", file=sys.stderr)
        return True
    return False


def cmd_confirm(args):
    cfg = load_config(getattr(args, "config", None))
    folder, dpath, rec, err = _lookup(args.id, cfg)
    if rec is None:
        print(f"not found or unparsable: {args.id} ({err})", file=sys.stderr)
        return 2
    if not args.run and (args.sealed is not None or args.strict):
        print("refused: --sealed and --strict need --run", file=sys.stderr)
        return 2

    amended = rec.get("acceptance_check_amended")
    command, expect, using_amendment = check_to_run(rec)
    digest = check_hash(command, expect)
    if args.sealed is not None:
        # Before anything that can return or fail, the old result goes: no path out of this
        # run leaves a stale or forged one behind.
        if not record_is_writable(dpath):
            return 2
        changed = norm_hash(args.sealed) != norm_hash(digest)
        rec["acceptance_result"] = ({"matched": False, "check_changed": True,
                                     "check_sha256": digest} if changed else None)
        write_record(dpath, rec)
        if changed:
            print(f"refused: E-CHECK-CHANGED {args.id}: the check to run is not the one that "
                  "was hashed; it was not run", file=sys.stderr)
            return 2
        if not isinstance(command, str):
            print(f"refused: {args.id}: the check command is not text", file=sys.stderr)
            return 2

    results = {}
    ok = True

    return_path = os.path.join(folder, "RETURN.md")
    return_data = None
    try:
        return_data = read_bytes(return_path)   # read once: what is judged is what is hashed
    except FileNotFoundError:
        pass
    except NotRegularFile:
        print(f"refused: {args.id}: RETURN.md is not a regular file", file=sys.stderr)
    r1 = return_data is not None
    results["1_return_exists"] = r1
    ok &= r1

    fm = parse_frontmatter(return_data) if r1 else {}
    r2 = r1 and fm.get("dispatch_id") == rec.get("dispatch_id")
    results["2_dispatch_id_matches"] = r2
    ok &= r2

    current_brief_hash = None
    brief_path = os.path.join(folder, "BRIEF.md")
    try:
        current_brief_hash = sha256_file(brief_path)
    except (FileNotFoundError, NotRegularFile):
        pass
    r3 = (r1 and norm_hash(fm.get("brief_sha256")) == norm_hash(rec.get("brief_sha256"))
          and norm_hash(fm.get("brief_sha256")) == norm_hash(current_brief_hash))
    results["3_brief_hash_matches"] = r3
    ok &= r3

    r4 = r1 and fm.get("status") in WELL_FORMED_STATUSES
    results["4_status_valid"] = r4
    ok &= r4

    return_text = return_data.decode("utf-8", "replace").replace("\r\n", "\n") if r1 else ""
    evidence_text = extract_section(return_text, "Evidence") if r1 else None
    _root = find_effort_root(folder)
    _cmd = (rec.get("acceptance_check") or {}).get("command", "") if isinstance(rec.get("acceptance_check"), dict) else ""
    if args.sealed is not None and not isinstance(_cmd, str):
        _cmd = ""   # an amendment is what runs; the sealed text only hints at evidence roots
    r5, missing = evidence_paths_resolve(evidence_text, folder, _root, extra_roots=cd_targets(_cmd, _root))
    results["5_evidence_paths_resolve"] = r5
    if missing:
        results["5_missing_paths"] = missing
    ok &= r5

    for k, v in results.items():
        print(f"  {k}: {v}")
    print(f"well-formed: {ok}")

    if fm.get("status") == "blocked":
        print("status=blocked: the acceptance check is not run; well-formedness only, never "
              "confirmed")
        if args.strict:
            return 3 if ok else 1
        return 0 if ok else 1

    if not args.run:
        print("(pass --run to execute the acceptance check and record acceptance_result)")
        return 0 if ok else 1

    repo_root = find_effort_root(folder) or folder
    ts = now_dt().strftime("%Y%m%dT%H%M%SZ")
    log_dir = os.path.join(folder, "artifacts")
    if bad_log_dir(log_dir, args.id):
        return 2
    os.makedirs(log_dir, exist_ok=True)

    try:
        proc = run_check(command, repo_root, cfg["check_timeout_s"])
        exit_code = proc.returncode
        out = proc.stdout.decode(errors="replace")
        timed_out = False
    except subprocess.TimeoutExpired as e:
        exit_code = None
        out = (e.stdout or b"").decode(errors="replace") if e.stdout else ""
        timed_out = True

    if bad_log_dir(log_dir, args.id):   # again: the check itself can put a link or a file there
        return 2
    log_path = write_new_log(log_dir, ts, out)

    # A check that did not finish never matches, whatever it printed before the limit.
    matched = False if timed_out else _compute_matched(expect, exit_code, out)
    manual_reason = None
    if matched == "manual" and getattr(args, "accept_manual", None):
        # The expect shape is not machine-comparable; the orchestrator states, in words, what it
        # compared and why it matches. Recorded as a fact beside the log, never silently.
        manual_reason = args.accept_manual
        matched = True
    wellformed_ok = ok
    waiver = getattr(args, "waive_evidence", None)
    if not wellformed_ok and waiver and results.get("5_evidence_paths_resolve") is False \
            and all(results.get(k) for k in ("1_return_exists", "2_dispatch_id_matches", "3_brief_hash_matches", "4_status_valid")):
        # Only item 5 (heuristic path scan) may be waived, and only with a recorded reason.
        wellformed_ok = True
    acceptance_result = {
        "wellformed": wellformed_ok,
        "wellformed_waiver": waiver if (waiver and wellformed_ok and not ok) else None,
        "manual_reason": manual_reason,
        "rerun_by": "orchestrator",
        "at": iso(now_dt()),
        "exit": exit_code,
        "timed_out": timed_out,
        "stdout_tail": "\n".join(out.splitlines()[-40:]),
        "log": os.path.relpath(log_path, folder),
        "matched": matched,
        "check_sha256": digest,
        "amended": using_amendment,
        "amended_reason": amended.get("reason") if using_amendment else None,
    }
    rec["acceptance_result"] = acceptance_result
    rec["confirmed_at"] = iso(now_dt())
    rec["return_sha256"] = sha256_bytes(return_data) if r1 else None
    write_record(dpath, rec)

    amend_suffix = " (amended)" if using_amendment else ""
    print(f"acceptance_check exit={exit_code} matched={matched} wellformed={wellformed_ok} "
          f"log={log_path}{amend_suffix}")
    if using_amendment:
        print(f"  ran the amended command (reason: {amended.get('reason')})")
    if matched is True and wellformed_ok:
        print(f"confirmed {rec['dispatch_id']}{amend_suffix}")
    else:
        print(f"not confirmed (matched={matched}, wellformed={wellformed_ok}) "
              f"{rec['dispatch_id']}{amend_suffix}")
    if args.sealed is None:
        print(NOT_VERIFIED)
    if args.strict:
        if not wellformed_ok:
            return 1
        return 0 if matched is True and args.sealed is not None else 3
    return 0 if ok else 1


def session_members(sid):
    """The running processes of session `sid`, without those that only wait to be collected.
    It starts no other program: inside a macOS sandbox `ps` is refused."""
    found = []
    if not os.path.isdir("/proc/self"):
        for pid in range(1, 100000):   # macOS gives no higher number; this takes about 0.1 s
            try:
                if os.getsid(pid) == sid:   # a process that has ended gives an error here
                    found.append(pid)
            except OSError:
                pass
        return found
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", errors="replace") as f:
                state, _, _, session = f.read().rpartition(")")[2].split()[:4]
            # An ended main thread shows as Z while the program's other threads run on.
            if int(session) == sid and (state not in "ZX"
                                        or len(os.listdir(f"/proc/{name}/task")) > 1):
                found.append(int(name))
        except OSError:
            continue   # it ended meanwhile
    return found


def stop_session(proc, give_up_s=5):
    """Kill every process in the session that `proc` leads, again and again until two looks
    find none: a program that is just being started can miss one round. `proc` is collected
    only at the end, so its number cannot pass to another program meanwhile."""
    end = time.monotonic() + give_up_s
    quiet = 0
    left = []
    while quiet < 2 and time.monotonic() < end:
        left = session_members(proc.pid)
        quiet = 0 if left else quiet + 1
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass   # it ended, or it runs as another user
        time.sleep(0.02)
    proc.stdout.close()
    try:
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        pass
    if left:
        print("warning: could not stop what the check started: "
              + " ".join(map(str, left)), file=sys.stderr)


def run_check(command, cwd, limit_s):
    """Run the check in a session of its own. At the limit, or when this tool gets one of the
    signals below, the session is stopped; then subprocess.TimeoutExpired is raised, or the
    signal takes its usual effect. A signal is only noted when it arrives and acted on between
    two waits, so it cannot interrupt the start of the check or the stopping of it."""
    noted = []
    before = {}
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
        handler = signal.getsignal(s)
        if handler in (signal.SIG_DFL, signal.default_int_handler):   # nohup's stays ignored
            before[s] = handler
            signal.signal(s, lambda signum, _frame: noted.append(signum))
    try:
        proc = subprocess.Popen(["bash", "-c", command], cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, start_new_session=True)
        end = time.monotonic() + limit_s
        while True:
            left = end - time.monotonic()
            try:
                out, _ = proc.communicate(timeout=max(0, min(0.2, left)))
                return subprocess.CompletedProcess(proc.args, proc.returncode, out)
            except subprocess.TimeoutExpired as e:
                if noted or left <= 0.2:
                    stop_session(proc)
                    raise subprocess.TimeoutExpired(proc.args, limit_s, output=e.output) from None
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)
        if noted:
            os.kill(os.getpid(), noted[0])


def write_new_log(log_dir, ts, text):
    """Write acceptance.<utc>.log, adding a counter instead of overwriting an earlier log."""
    n = 1
    while True:
        suffix = "" if n == 1 else f".{n}"
        path = os.path.join(log_dir, f"acceptance.{ts}{suffix}.log")
        try:
            with open(path, "x") as f:
                f.write(text)
            return path
        except FileExistsError:
            n += 1


def _compute_matched(expect, exit_code, stdout_text):
    if not isinstance(expect, dict):
        return "manual"
    known_keys = {"exit", "stdout_contains"}
    if not expect or not set(expect.keys()).issubset(known_keys):
        return "manual"
    if expect.get("stdout_contains") == "":
        return "manual"   # every output contains the empty string: it compares nothing
    ok = True
    if "exit" in expect:
        ok = ok and (exit_code == expect["exit"])
    if "stdout_contains" in expect:
        ok = ok and (expect["stdout_contains"] in stdout_text)
    return bool(ok)


def why_not_confirmed(dispatch_id, result):
    """The refusal of `validate`, from what the last `confirm --run` recorded."""
    run = f"'dispatchctl confirm {dispatch_id} --run'"
    if not isinstance(result, dict):
        return f"{dispatch_id} is not confirmed yet (run {run} first)"
    start = f"{dispatch_id} is not confirmed: the last confirm --run"
    if result.get("check_changed") is True:
        return (f"{start} did not run the check, because it was not the one that was hashed. "
                "Find out why it changed.")
    if result.get("matched") == "manual":
        return (f"{start} could not compare the result. Read the log, and if it is right run "
                f"{run} again with --accept-manual <reason>.")
    if result.get("timed_out") is True:
        why = "the check did not finish in time"
    else:
        why = f"check exit {result.get('exit')!r}"
    return (f"{start} failed ({why}, matched={result.get('matched')!r}, "
            f"wellformed={result.get('wellformed', True)!r}). Fix the work and run {run} again.")


def cmd_validate(args):
    cfg = load_config(getattr(args, "config", None))
    folder, dpath, rec, err = _lookup(args.id, cfg)
    if rec is None:
        print(f"not found or unparsable: {args.id} ({err})", file=sys.stderr)
        return 2

    ar = rec.get("acceptance_result")
    matched = ar.get("matched") if isinstance(ar, dict) else None
    # A record can hold a match for a check that did not finish in time.
    is_confirmed = (matched is True and ar.get("wellformed", True) is True
                    and ar.get("timed_out") is not True)
    if not is_confirmed:
        print(f"refused: {why_not_confirmed(args.id, ar)}", file=sys.stderr)
        return 2
    vpath = os.path.join(folder, "VALIDATION.md")
    if os.path.islink(vpath):
        print(f"refused: E-SYMLINK {args.id}: VALIDATION.md is a symbolic link; nothing was "
              "written", file=sys.stderr)
        return 2
    try:
        # opened for writing, so that "refused" comes before either file is changed
        with open_regular(vpath, "r+b", follow=False):
            pass
    except FileNotFoundError:
        pass
    except (NotRegularFile, IsADirectoryError):
        print(f"refused: {args.id}: VALIDATION.md is not a regular file; nothing was written",
              file=sys.stderr)
        return 2
    except OSError:
        print(f"refused: {args.id}: VALIDATION.md cannot be written: {vpath}; nothing was "
              "written", file=sys.stderr)
        return 2
    if args.sealed is None:
        print(NOT_VERIFIED)
        if args.strict:
            return 3
    elif norm_hash(args.sealed) != norm_hash(ar.get("check_sha256")):
        print(f"refused: E-CHECK-CHANGED {args.id}: the recorded result is not for the check "
              "that was hashed", file=sys.stderr)
        return 2
    if not record_is_writable(dpath):
        return 2

    note_text = args.note
    if args.note_file is not None:
        try:
            with open_regular(args.note_file, "r", follow=False, errors="replace") as f:
                note_text = f.read()
        except OSError:
            print(f"refused: {args.id}: --note-file must name a readable regular file, not a "
                  f"link: {args.note_file}; nothing was written", file=sys.stderr)
            return 2

    content = (
        f"---\n"
        f"dispatch_id: {rec['dispatch_id']}\n"
        f"author_role: orchestrator\n"
        f"reviewed_by: {args.reviewed_by}\n"
        f"verdict: {args.verdict}\n"
        f"---\n\n"
        f"# VALIDATION -- {rec['dispatch_id']}\n\n"
        f"**Well-formedness:** re-derived by `dispatchctl confirm {rec['dispatch_id']}` "
        f"(items 1 to 5).\n\n"
        f"**Acceptance check re-derived:** exit={ar.get('exit')} matched={matched} "
        f"at={ar.get('at')}.\n\n"
        f"## Note\n\n{note_text}\n"
    )
    rec["validation"] = "VALIDATION.md"
    try:
        write_files((vpath, content), (dpath, record_text(rec)))
    except OSError as e:
        say_once(e, write_error_line(args.id, e))
        return 2
    print(f"wrote {vpath} verdict={args.verdict}")
    return 0


def cmd_audit(args):
    cfg = load_config(getattr(args, "config", None))
    records = scan_records(cfg)
    successor_ids = build_successor_ids(records)
    n_abandoned = 0
    for folder, path, rec, err in records:
        if rec is None:
            continue
        state = derive_state(folder, rec, cfg, successor_ids, err)
        if state == "abandoned":
            n_abandoned += 1
            print(f"abandoned {rec.get('dispatch_id')} {folder}")
    print(f"audit 2 (abandoned): {n_abandoned} incident(s)")
    for line in EXTENSION.audit_lines():
        print(line)
    return 0


def cmd_lint(args):
    cfg = load_config(getattr(args, "config", None))
    records = scan_records(cfg)
    findings = 0
    warnings = 0
    infos = 0
    for folder, path, rec, err in records:
        if rec is None:
            what = "record" if isinstance(err, BadField) else "JSON"
            print(f"L-D1 {path}: unparsable {what} ({err})")
            findings += 1
            continue
        for code, text in EXTENSION.lint(rec):
            print(f"{code} {rec.get('dispatch_id', path)}: {text}")
            findings += 1
        if not rec.get("acceptance_check") or not rec["acceptance_check"].get("command"):
            print(f"L-D3 {rec.get('dispatch_id', path)}: missing acceptance_check.command")
            findings += 1
        if rec.get("brief_sha256") is None:
            ctime = _folder_ctime(folder)
            if ctime and (now_dt() - ctime) > timedelta(hours=1):
                print(f"L-D4 {rec.get('dispatch_id', path)}: unsealed for over 1h ({folder})")
                findings += 1
        # L-D8: an amendment block that `amend-check` did not write as it now stands. It does
        # not prove the reverse: whoever can write the record can write the hash too.
        amendment = rec.get("acceptance_check_amended")
        if isinstance(amendment, dict) and (amendment.get("command") or amendment.get("amended_at")):
            command, expect, _ = check_to_run(rec)
            if amendment.get("check_sha256") != check_hash(command, expect):
                print(f"L-D8 {rec.get('dispatch_id', path)}: acceptance_check_amended "
                      f"(amended_at {amendment.get('amended_at')}) has no matching "
                      "check_sha256 [warning]")
                warnings += 1
        # L-D5: an already-sealed record whose acceptance_check.command names a dead
        # effort path -- a folder other than its own. WARNING, not a finding: the record is
        # history (dispatch/seal now refuse this at write time, so no new record can carry it),
        # and confirm --run already reports it as a failed acceptance check on its own terms.
        #
        # Downgraded to L-D5-info when a VALID `acceptance_check_amended` exists (its
        # own command names no dead path) -- the record already carries its own recorded fix,
        # so flagging it at warning severity would be noise. If an amendment exists but its
        # OWN command still names a dead path, that is a real, unfixed problem and gets a new
        # code, L-D6, at warning severity (the amendment did not do its one job).
        if rec.get("brief_sha256") is not None:
            acc = rec.get("acceptance_check") or {}
            acc_cmd = acc.get("command", "") if isinstance(acc, dict) else ""
            offenders = dead_effort_path_tokens(acc_cmd, folder, cfg)
            if offenders:
                own = os.path.basename(os.path.normpath(folder))
                amended = rec.get("acceptance_check_amended")
                amended_cmd = amended.get("command", "") if isinstance(amended, dict) else ""
                amended_offenders = dead_effort_path_tokens(amended_cmd, folder, cfg) if amended_cmd else None
                if amended_cmd and not amended_offenders:
                    for tok, sub in offenders:
                        print(f"L-D5 {rec.get('dispatch_id', path)}: acceptance_check named a "
                              f"dead effort path '{tok}' (folder '{sub}') -- AMENDED, see "
                              f"acceptance_check_amended (reason: {amended.get('reason')}) "
                              "[info]")
                        infos += 1
                elif amended_cmd and amended_offenders:
                    for tok, sub in amended_offenders:
                        print(f"L-D6 {rec.get('dispatch_id', path)}: acceptance_check_amended "
                              f"STILL names a dead effort path '{tok}' (folder '{sub}', this "
                              f"dispatch's folder is '{own}') -- amendment did not fix it "
                              "[warning]")
                        warnings += 1
                else:
                    for tok, sub in offenders:
                        print(f"L-D5 {rec.get('dispatch_id', path)}: acceptance_check names a "
                              f"dead effort path '{tok}' (folder '{sub}', this dispatch's "
                              f"folder is '{own}') [warning, sealed history]")
                        warnings += 1
    if not cfg["_has_version"]:
        print(missing_version_line(cfg))
        infos += 1
    print(f"lint: {findings} finding(s), {warnings} warning(s), {infos} info(s)")
    return 0 if findings == 0 else 1


# ------------------------------------------------------------------------------------- main --

def build_parser():
    # --config is accepted before or after the subcommand.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", metavar="PATH", default=argparse.SUPPRESS,
                        help="use this configuration file and no other")
    p = argparse.ArgumentParser(prog="dispatchctl", parents=[common])
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name):
        return sub.add_parser(name, parents=[common])

    i = add("init")
    i.add_argument("--path", default=None, help="where to write the starter configuration")
    i.set_defaults(func=cmd_init)

    cf = add("config")
    cf.add_argument("action", nargs="?", choices=["migrate"])
    cf.add_argument("--show", action="store_true")
    cf.set_defaults(func=cmd_config)

    d = add("dispatch")
    d.add_argument("--slug", required=True)
    d.add_argument("--kind", required=True)
    d.add_argument("--mode", required=True, choices=["A", "B"])
    d.add_argument("--model", required=True)
    d.add_argument("--agent", required=True)
    d.add_argument("--issue", default=None)
    d.add_argument("--check-cmd", required=True)
    d.add_argument("--expect", default="{}")
    d.add_argument("--expected-min", type=int, default=None)
    d.add_argument("--heartbeat-max-min", type=int, default=None)
    d.add_argument("--root", default=None)
    d.add_argument("--dispatch-id", default=None)
    d.add_argument("--successor-of", default=None)
    EXTENSION.add_arguments("dispatch", d)
    d.set_defaults(func=cmd_dispatch)

    s = add("seal")
    s.add_argument("id")
    s.set_defaults(func=cmd_seal)

    ac = add("amend-check")
    ac.add_argument("id")
    ac.add_argument("--command", required=True)
    ac.add_argument("--reason", required=True)
    ac.add_argument("--sealed", metavar="HASH", default=None,
                    help="refuse (E-CHECK-CHANGED) unless the check to amend has this hash")
    ac.set_defaults(func=cmd_amend_check)

    l = add("list")
    l.add_argument("--open", action="store_true")
    l.add_argument("--json", action="store_true")
    l.set_defaults(func=cmd_list)

    c = add("confirm")
    c.add_argument("id")
    c.add_argument("--run", action="store_true")
    c.add_argument("--waive-evidence", metavar="REASON", default=None,
                   help="waive ONLY well-formedness item 5 (heuristic evidence-path scan) with a recorded reason")
    c.add_argument("--accept-manual", metavar="REASON", default=None,
                   help="when expect is not machine-comparable, record the orchestrator's stated reason and count it as matched")
    c.add_argument("--sealed", metavar="HASH", default=None,
                   help="refuse (E-CHECK-CHANGED) unless the check to run has this hash")
    c.add_argument("--strict", action="store_true",
                   help="exit 0 confirmed, 3 not confirmed, 1 return malformed, 2 usage")
    c.set_defaults(func=cmd_confirm)

    v = add("validate")
    v.add_argument("id")
    v.add_argument("--verdict", required=True, choices=["accepted", "gap"])
    v.add_argument("--reviewed-by", required=True)
    note = v.add_mutually_exclusive_group(required=True)
    note.add_argument("--note", metavar="TEXT", help="the text of the note")
    note.add_argument("--note-file", metavar="PATH", help="read the note from this regular file")
    v.add_argument("--sealed", metavar="HASH", default=None,
                   help="refuse unless the recorded result is for the check with this hash")
    v.add_argument("--strict", action="store_true", help="refuse (exit 3) without --sealed")
    v.set_defaults(func=cmd_validate)

    a = add("audit")
    a.set_defaults(func=cmd_audit)

    lint = add("lint")
    lint.set_defaults(func=cmd_lint)

    return p


def main(argv=None, extension=None):
    global EXTENSION
    if extension is not None:
        EXTENSION = extension
    # A stream that was closed at the start is None. Python 3.9's argparse fails on that. This is
    # here so that a script of an extension, which calls main, gets it too.
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8", errors="replace"))
    parser = build_parser()
    args = None
    # The outer try also catches a Ctrl-C that arrives inside one of the inner handlers.
    try:
        args = parser.parse_args(argv)
        try:
            return args.func(args)
        except ConfigError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 2
        except BrokenPipeError:
            raise
        except OSError as e:
            # A file or folder of a dispatch that cannot be read or written, for example after
            # a worker changed its mode.
            where = f": {e.filename}" if e.filename else ""
            say_once(e, f"refused: {e.strerror or e}{where}")
            return 2
    except KeyboardInterrupt as stop:
        return end_by_ctrl_c(getattr(args, "id", None), stop)


def flush_streams():
    for stream in (sys.stdout, sys.stderr):
        if stream is None:   # the tool was started with this stream closed
            continue
        try:
            stream.flush()
        except OSError:
            pass   # reported again when the interpreter ends


def end_by_ctrl_c(did, stop):
    """Report a Ctrl-C, then end by SIGINT itself. A script that waits for this process stops
    only when the process died of the signal. A shell shows status 130."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)   # a second Ctrl-C must not cut the report
    # A Ctrl-C that was held back during a write is raised while that write's error is being
    # raised. That error is reported first, unless a command has reported it already.
    error = stop.__context__
    while error is not None and not isinstance(error, WriteFailed):
        error = error.__context__
    if error is not None and not getattr(error, "reported", False):
        print(write_error_line(did, error), file=sys.stderr)
    print("interrupted: stopped by Ctrl-C", file=sys.stderr)
    flush_streams()   # a death by signal does not flush them
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGINT)
    return 130   # reached only if SIGINT is blocked


if __name__ == "__main__":
    try:
        try:
            status = main()
        except SystemExit as leave:   # argparse: --help or a bad argument
            status = leave.code
        # A Ctrl-C from here on ends the tool by the signal with no message, not with a
        # traceback. All output goes out first: a death by signal does not flush it. A tool
        # that was started with Ctrl-C ignored keeps ignoring it.
        flush_streams()
        if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
            signal.signal(signal.SIGINT, signal.SIG_DFL)
    except KeyboardInterrupt as stop:   # outside main's own try, for example while it sets up
        status = end_by_ctrl_c(None, stop)
    sys.exit(status)
