"""Frontmatter, headings and diagrams out of one markdown file."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List

FRONTMATTER = re.compile(r"^---\n(.*?)\n---\n?", re.S)
HEADING = re.compile(r"^(#{2,3})\s+(.+)$", re.M)
FENCE = re.compile(r"^```[ \t]*([A-Za-z0-9_-]+)[^\n]*\n(.*?)^```[ \t]*$", re.M | re.S)

#: Fenced languages that are diagrams rather than code. Mermaid is text, so it
#: diffs and upserts like any other prose; anything drawn free-hand is a
#: separate .excalidraw file, because those run to megabytes.
DIAGRAM_LANGS = ("mermaid",)


def frontmatter(raw: str) -> Dict[str, Any]:
    """-> {"meta": ..., "body": ...}

    Two shapes are accepted. The block may be one JSON object, which is what
    agents naturally write, or one `key: <json value>` per line, the original
    format. Either way the values are JSON, so punctuation in a title cannot
    break the parse. A line value that is not valid JSON is kept as text rather
    than dropped.
    """
    m = FRONTMATTER.match(raw)
    if not m:
        return {"meta": {}, "body": raw.strip()}
    block, body = m.group(1).strip(), raw[m.end():].strip()

    if block.startswith("{"):
        try:
            meta = json.loads(block)
            if isinstance(meta, dict):
                return {"meta": meta, "body": body}
        except ValueError:
            pass  # fall through: salvage what the line parser can

    meta: Dict[str, Any] = {}
    for line in block.splitlines():
        line = line.strip().rstrip(",")
        if ":" not in line or line in ("{", "}"):
            continue
        key, _, rest = line.partition(":")
        key = key.strip().strip("\"'")
        rest = rest.strip()
        try:
            meta[key] = json.loads(rest)
        except ValueError:
            meta[key] = rest.strip("\"'")
    return {"meta": meta, "body": body}


def headings(body: str) -> List[Dict[str, Any]]:
    # Headings inside a fenced block are code, not structure - a bash comment
    # line starting "## " would otherwise show up in the navigation.
    prose = FENCE.sub("", body)
    return [{"depth": len(h[0]), "text": h[1].strip()} for h in HEADING.findall(prose)]


def diagrams(body: str) -> List[Dict[str, Any]]:
    out = []
    for m in FENCE.finditer(body):
        lang = m.group(1).lower()
        if lang in DIAGRAM_LANGS:
            out.append({"index": len(out), "type": lang, "source": m.group(2).rstrip()})
    return out
