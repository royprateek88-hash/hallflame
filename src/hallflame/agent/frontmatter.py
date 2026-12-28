"""Small markdown files a person edits: `key: value` lines between --- marks, then free text.

Only what soul.md and the skills need (values, [lists], "- " lists, one level of nesting), so a typo in one line
costs that line and not the file.
"""

from __future__ import annotations

import re

_KEY = re.compile(r"^(\s*)([\w][\w -]*?)\s*:(?:\s+(.*))?$")


_WHOLE_QUOTED = re.compile(r"""^\s*("(?:[^"\\]|\\.)*"|'[^']*')\s*(#.*)?$""")


def quote(text: str) -> str:
    """A value that reads back as it is, whatever is in it. Plain words stay plain."""
    if re.fullmatch(r"""[^\W_][^#\[\]"'\\]*""", text) and text == text.strip():
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _value(text: str):
    if (m := _WHOLE_QUOTED.match(text)):
        inner = m.group(1)
        return re.sub(r"\\(.)", r"\1", inner[1:-1]) if inner[0] == '"' else inner[1:-1]
    text = re.sub(r"(^|\s)#.*$", "", text).strip()
    if text.startswith("[") and text.endswith("]"):
        return [v for v in (_plain(x) for x in text[1:-1].split(",")) if v]
    return _plain(text)


def _plain(text: str) -> str:
    text = text.strip()
    return text[1:-1] if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'" else text


def parse(text: str) -> tuple[dict, str]:
    """(fields, body). No --- block: everything is the body."""
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines or lines[0].strip() != "---":
        return {}, "\n".join(lines).strip()
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        raise ValueError("the settings block at the top has no closing ---")
    fields: dict = {}
    parent = ""
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.strip().startswith("- ") and parent:
            if not isinstance(fields.get(parent), list):
                fields[parent] = []
            fields[parent].append(_value(line.strip()[2:]))
            continue
        m = _KEY.match(line)
        if not m:
            continue
        indent, key, value = m.group(1), m.group(2).lower(), _value(m.group(3) or "")
        if indent and parent:
            if not isinstance(fields.get(parent), dict):
                fields[parent] = {}
            fields[parent][key] = value
        else:
            parent, fields[key] = key, value
    return fields, "\n".join(lines[end + 1:]).strip()


def one_line(text: str, limit: int = 200) -> str:
    return " ".join(str(text).split())[:limit]
