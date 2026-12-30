"""Read a profile and the sources it selects, and render them in memory. Nothing here writes.

The profile folder is <root>/profiles/<name>/; modules/, agents/, agent-parts/ and project-rules/ are read from <root>.
An agent or module body may hold a line {{part:NAME}}. The line is replaced by the body of agent-parts/NAME.md when
the profile lists NAME, and dropped otherwise, without looking for the file: a tree may ship without its parts.
Every problem is collected and raised together, so one run shows all of them.
"""

import os
import re
import stat

from . import yamlsubset

PLACEHOLDER_RE = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
PART_LINE_RE = re.compile(r"^\{\{part:([A-Za-z0-9][A-Za-z0-9._-]*)\}\}\n", re.M)
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
PROFILE_KEYS = ("schema_version", "modules", "agents", "agent_parts", "project_rules", "values")
PART_KEYS = ("name", "version", "placeholders")
MODULE_KEYS = ("name", "version", "placeholders", "requires")


class Refused(Exception):
    """One or more reasons to do nothing."""

    def __init__(self, reasons):
        self.reasons = [reasons] if isinstance(reasons, str) else list(reasons)
        super().__init__("; ".join(self.reasons))


def read_source(path, used):
    """Return the text of a regular, non-symlink UTF-8 file, byte for byte, and record it in `used`."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise Refused(f"source is not a regular file (symlinks are refused): {path}")
        with open(path, "rb") as handle:
            text = handle.read().decode("utf-8")
    except FileNotFoundError:
        raise Refused(f"source file not found: {path}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(f"source cannot be read: {path}: {exc}") from None
    used.append(path)
    return text


def split_front(text, path):
    """Split '---\\n<front>\\n---\\n<body>'."""
    if not text.startswith("---\n"):
        raise Refused(f"no front matter: {path}")
    end = text.find("\n---\n", 3)
    if end < 0:
        raise Refused(f"front matter is not closed: {path}")
    return text[4:end + 1], text[end + 5:]


def substitute(template, values, label, seen, errors):
    """Single pass: a value is never expanded again."""
    if "{{" in PLACEHOLDER_RE.sub("", template):
        errors.append(f"{label}: unresolved placeholder: '{{{{' that is not a {{{{NAME}}}} placeholder")

    def one(match):
        name = match.group(1)
        seen.add(name)
        if name not in values:
            errors.append(f"{label}: unresolved placeholder {{{{{name}}}}}: the profile has no value for it")
            return match.group(0)
        return values[name]

    return PLACEHOLDER_RE.sub(one, template)


def parse_yaml(text, path):
    try:
        return yamlsubset.loads(text)
    except (ValueError, RecursionError) as exc:
        raise Refused(f"{path}: {exc}") from None


def bad_value(value):
    """Why a value cannot go into a file, or None."""
    if not isinstance(value, str):
        return "is not text"
    if not value.strip():
        return "is empty or blank"
    if value.splitlines() != [value] or "\0" in value:
        return "holds a line break or NUL"
    if any("\ud800" <= char <= "\udfff" for char in value):
        return "holds a surrogate"
    if "{{" in value or "}}" in value:
        return "must be given without '{{' and '}}'"
    return None


def load_profile(profile_dir, used):
    path = os.path.join(profile_dir, "profile.yaml")
    data = parse_yaml(read_source(path, used), path)
    if not isinstance(data, dict) or set(data) != set(PROFILE_KEYS) or data["schema_version"] != 1:
        raise Refused(f"{path}: needs exactly the keys {', '.join(PROFILE_KEYS)}, with schema_version 1")
    errors = []
    for key in ("modules", "agents", "agent_parts", "project_rules"):
        items = data[key]
        if not isinstance(items, list) or not all(isinstance(i, str) and NAME_RE.fullmatch(i) for i in items):
            errors.append(f"{path}: {key} must be a list of plain file names (no '/', no leading '.')")
        elif len({i.casefold() for i in items}) != len(items):
            errors.append(f"{path}: duplicate entry in {key}")
    values = data["values"]
    if not isinstance(values, dict) or not all(PLACEHOLDER_RE.fullmatch("{{%s}}" % k) for k in values):
        errors.append(f"{path}: values must map NAME to a text value")
    else:
        errors += [f"{path}: value {name} {bad_value(value)}" for name, value in values.items() if bad_value(value)]
    if errors:
        raise Refused(errors)
    return data


def load_module(root, name, used):
    """Return (front matter, body) of modules/<name>.md."""
    path = os.path.join(root, "modules", name + ".md")
    if not os.path.lexists(path):
        raise Refused(f"unknown or missing module: {name}")
    front, body = split_front(read_source(path, used), path)
    meta = parse_yaml(front, path)
    if (not isinstance(meta, dict) or set(meta) != set(MODULE_KEYS) or meta["name"] != name
            or not isinstance(meta["placeholders"], list) or not isinstance(meta["requires"], list)):
        raise Refused(f"{path}: bad module header")
    if sorted(map(str, meta["placeholders"])) != sorted(set(PLACEHOLDER_RE.findall(body))):
        raise Refused(f"{path}: the header's placeholders differ from those in the body")
    return meta, body


def load_part(root, name, used):
    """Return (header, body) of agent-parts/<name>.md."""
    path = os.path.join(root, "agent-parts", name + ".md")
    if not os.path.lexists(path):
        raise Refused(f"unknown or missing part: {name}")
    front, body = split_front(read_source(path, used), path)
    meta = parse_yaml(front, path)
    if (not isinstance(meta, dict) or set(meta) != set(PART_KEYS) or meta["name"] != name
            or not isinstance(meta["placeholders"], list)):
        raise Refused(f"{path}: bad part header")
    if sorted(map(str, meta["placeholders"])) != sorted(set(PLACEHOLDER_RE.findall(body))):
        raise Refused(f"{path}: the header's placeholders differ from those in the body")
    return meta, body


def body_with_parts(root, label, body, profile, seen, used_parts, used, errors):
    """Substitute an agent or module body and put the selected parts at their marker lines."""
    values = profile["values"]
    pieces = PART_LINE_RE.split(body)
    names = pieces[1::2]
    if len(set(names)) != len(names):
        errors.append(f"{label}: a part is named twice")
    out = [substitute(pieces[0], values, label, seen, errors)]
    for name, after in zip(names, pieces[2::2]):
        if name in profile["agent_parts"]:
            used_parts.add(name)
            _, part = load_part(root, name, used)
            out.append(substitute(part, values, "part " + name, seen, errors))
        out.append(substitute(after, values, label, seen, errors))
    return "".join(out)


def render(profile_dir):
    """Return ({relative output path: bytes}, [source files read])."""
    profile_dir = os.path.abspath(profile_dir)
    root = os.path.dirname(os.path.dirname(profile_dir))
    for folder in (root, os.path.join(root, "profiles"), profile_dir,
                   *(os.path.join(root, n) for n in ("modules", "agents", "agent-parts", "project-rules"))):
        if os.path.islink(folder):
            raise Refused(f"source folder is a symlink: {folder}")
    used, errors, seen, outputs, used_parts = [], [], set(), {}, set()
    profile = load_profile(profile_dir, used)
    values = profile["values"]

    modules = []
    for name in profile["modules"]:
        try:
            modules.append(load_module(root, name, used))
        except Refused as exc:
            errors.extend(exc.reasons)
    for meta, _ in modules:
        for need in meta["requires"]:
            if need not in profile["modules"]:
                errors.append(f"module {meta['name']} requires {need}, which the profile does not select")
    if modules:
        texts = []
        for meta, body in modules:
            try:
                label = "module " + meta["name"]
                texts.append(body_with_parts(root, label, body, profile, seen, used_parts, used, errors))
            except Refused as exc:
                errors.extend(exc.reasons)
        outputs["CLAUDE.md"] = "".join(texts)

    for name in profile["agents"]:
        try:
            path = os.path.join(root, "agents", name + ".md")
            text = read_source(path, used)
            front, body = split_front(text, path)
            if "{{" in front:
                errors.append(f"agent {name}: front matter must be literal (no placeholders)")
            body = body_with_parts(root, "agent " + name, body, profile, seen, used_parts, used, errors)
            outputs[f"agents/{name}.md"] = "---\n" + front + "---\n" + body
        except Refused as exc:
            errors.extend(exc.reasons)
    for name in profile["project_rules"]:
        try:
            text = read_source(os.path.join(root, "project-rules", name), used)
            outputs["templates/project-rules/" + name] = substitute(text, values, "project rule " + name, seen, errors)
        except Refused as exc:
            errors.extend(exc.reasons)

    # A selected part must exist and be named by a selected module or agent.
    for name in profile["agent_parts"]:
        if name not in used_parts:
            try:
                load_part(root, name, used)
                errors.append(f"unused part: {name}: no selected module or agent has a {{{{part:{name}}}}} line")
            except Refused as exc:
                errors.extend(exc.reasons)
    # Only meaningful when every selected file was read.
    if not errors:
        errors += [f"unused or unknown value: {name}" for name in sorted(set(values) - seen)]
    if errors:
        raise Refused(errors)
    return {rel: text.encode("utf-8") for rel, text in outputs.items()}, used
