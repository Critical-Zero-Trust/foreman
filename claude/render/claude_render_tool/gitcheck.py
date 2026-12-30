"""--require-main: the sources must be what origin/main (as last fetched) holds."""

import os
import subprocess

from .source import Refused


def _git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    run = subprocess.run(["git", "--no-replace-objects", "-C", cwd, *args], capture_output=True, env=env)
    if run.returncode:
        raise Refused(f"--require-main: git {args[0]} failed: {run.stderr.decode('utf-8', 'replace').strip()}")
    return run.stdout


def _tool_files(tool_dir):
    """The launcher, the files it reads and the tool's own modules."""
    package = os.path.join(tool_dir, "claude_render_tool")
    found = [os.path.join(tool_dir, n) for n in ("claude-render", "requirements.txt")]
    found += [os.path.join(package, n) for n in os.listdir(package) if n.endswith(".py")]
    return sorted(path for path in found if os.path.isfile(path))


def require_main(profile_dir, sources, tool_dir):
    """Where the sources and the tool sit in the checkout is read from their own locations."""
    profile_dir, tool_dir = os.path.realpath(profile_dir), os.path.realpath(tool_dir)
    top = os.path.realpath(_git(profile_dir, "rev-parse", "--show-toplevel").decode().strip())
    profiles = os.path.dirname(profile_dir)
    if os.path.basename(profiles) != "profiles":
        raise Refused("--require-main: the profile is not in a 'profiles' folder")
    source_rel = os.path.relpath(os.path.dirname(profiles), top)
    if not tool_dir.startswith(top + os.sep) or \
            os.path.realpath(_git(tool_dir, "rev-parse", "--show-toplevel").decode().strip()) != top:
        raise Refused("--require-main: the running tool is not the one in the profile's checkout")
    tool_rel = os.path.relpath(tool_dir, top)
    if _git(top, "rev-parse", "HEAD") != _git(top, "rev-parse", "refs/remotes/origin/main"):
        raise Refused("--require-main: HEAD is not equal to origin/main")
    dirty = _git(top, "status", "--porcelain", "--untracked-files=all", "--", source_rel, tool_rel)
    if dirty.strip():
        raise Refused(f"--require-main: uncommitted changes under {source_rel}/ or {tool_rel}/:\n"
                      + dirty.decode("utf-8", "replace").rstrip())
    # status does not show ignored files or files marked assume-unchanged, so compare every file read or run.
    for path in [*sources, *_tool_files(tool_dir)]:
        rel = os.path.relpath(os.path.realpath(path), top)
        with open(path, "rb") as handle:
            if handle.read() != _git(top, "cat-file", "blob", "HEAD:" + rel):
                raise Refused(f"--require-main: {rel} differs from the commit")
