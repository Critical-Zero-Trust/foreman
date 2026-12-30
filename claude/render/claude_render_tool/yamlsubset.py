"""A strict YAML subset, read with the standard library only. It only reads.

Allowed: block mappings and block sequences (nested by indentation of spaces), scalars that are
plain, double-quoted (JSON string escapes), null, true, false, integers, and the empty `[]` and `{}`.
Full-line comments and blank lines are skipped when reading and are not kept when writing.
Refused, with the line number: tabs, anchors, aliases, tags, flow collections with content, block
scalars, multi-line scalars, single-quoted scalars, duplicate keys, a comment after a value,
a key with no value.
"""

import json
import re

KEY_RE = re.compile(r"^([A-Za-z0-9_.-]+):(?: (.*))?$")
INT_RE = re.compile(r"^-?[0-9]+$")


class YamlError(ValueError):
    def __init__(self, message, line=None):
        self.line = line
        super().__init__(f"line {line}: {message}" if line else message)


def _scalar(text, lineno):
    if text == "":
        raise YamlError("empty value; write null", lineno)
    if text[0] == '"':
        try:
            value = json.loads(text)
        except ValueError:
            raise YamlError("bad double-quoted string", lineno) from None
        if not isinstance(value, str):
            raise YamlError("bad double-quoted string", lineno)
        return value
    if text in ("null",):
        return None
    if text == "true":
        return True
    if text == "false":
        return False
    if text == "[]":
        return []
    if text == "{}":
        return {}
    if INT_RE.match(text):
        return int(text)
    if text[0] in "[{":
        raise YamlError("flow collection with content is not in the subset", lineno)
    if text[0] in "&*!|>'%@`":
        raise YamlError(f"'{text[0]}' (anchor, alias, tag, block scalar, single quote) is not in the subset", lineno)
    if " #" in text:
        raise YamlError("comment after a value is not in the subset", lineno)
    if ": " in text or text.endswith(":"):
        raise YamlError("a plain scalar may not contain ': '; quote it", lineno)
    if text in ("~", "Null", "NULL", "True", "False", "TRUE", "FALSE", "yes", "no", "on", "off"):
        raise YamlError("ambiguous scalar; use null, true, false or quote it", lineno)
    return text


class _Parser:
    def __init__(self, text):
        self.lines = []
        for number, raw in enumerate(text.split("\n"), 1):
            if "\t" in raw:
                raise YamlError("tab character is not in the subset", number)
            if raw.endswith("\r"):
                raise YamlError("carriage return is not in the subset", number)
            stripped = raw.strip(" ")
            if stripped == "" or stripped.startswith("#"):
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            self.lines.append([indent, raw[indent:], number])
        self.pos = 0

    def parse(self):
        if not self.lines:
            return None
        value = self.block(self.lines[0][0])
        if self.pos != len(self.lines):
            raise YamlError("unexpected indentation", self.lines[self.pos][2])
        return value

    def block(self, indent):
        text = self.lines[self.pos][1]
        if text == "-" or text.startswith("- "):
            return self.sequence(indent)
        return self.mapping(indent)

    def sequence(self, indent):
        out = []
        while self.pos < len(self.lines):
            line_indent, text, number = self.lines[self.pos]
            if line_indent != indent or not (text == "-" or text.startswith("- ")):
                break
            rest = text[1:].lstrip(" ") if text != "-" else ""
            if rest == "":
                self.pos += 1
                if self.pos < len(self.lines) and self.lines[self.pos][0] > indent:
                    out.append(self.block(self.lines[self.pos][0]))
                else:
                    raise YamlError("empty sequence item; write null", number)
            elif KEY_RE.match(rest):
                offset = len(text) - len(rest)
                self.lines[self.pos] = [indent + offset, rest, number]
                out.append(self.mapping(indent + offset))
            else:
                self.pos += 1
                out.append(_scalar(rest, number))
        return out

    def mapping(self, indent):
        out = {}
        while self.pos < len(self.lines):
            line_indent, text, number = self.lines[self.pos]
            if line_indent < indent:
                break
            if line_indent > indent:
                raise YamlError("unexpected indentation", number)
            if text == "-" or text.startswith("- "):
                break
            match = KEY_RE.match(text)
            if not match:
                raise YamlError("expected 'key: value'", number)
            key, rest = match.group(1), match.group(2)
            if key in out:
                raise YamlError(f"duplicate key '{key}'", number)
            self.pos += 1
            if rest is None or rest == "":
                if self.pos < len(self.lines) and self.lines[self.pos][0] > indent:
                    out[key] = self.block(self.lines[self.pos][0])
                else:
                    raise YamlError(f"key '{key}' has no value; write null", number)
            else:
                out[key] = _scalar(rest, number)
        return out


def loads(text):
    return _Parser(text).parse()
