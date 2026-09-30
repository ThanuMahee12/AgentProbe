"""External links out of a document, each with the sentence that explains it.

Authors write links as prose - "tracked in [SPLC onboarding](https://app.clickup.com/t/868kavmc1)"
- and the structured list is derived here rather than filled in by hand, so
there is one place a link is written and nothing to keep in step with it.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from ..context import URL_RE, classify, is_template_url, normalize_url
from .parse import FENCE

MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
SENTENCE_CHARS = 300

#: Frontmatter keys that hold a link (or, for ClickUp, a bare task id).
META_LINKS = {
    "url": "{}",
    "gist": "{}",
    "notion": "{}",
    "clickup": "https://app.clickup.com/t/{}",
    "slack": "{}",
}


def _plain(line: str) -> str:
    """A line of markdown as the sentence a reader sees."""
    line = MD_LINK.sub(lambda m: m.group(1), line)
    # Emphasis markers only - a bare underscore is as likely to be inside an
    # identifier or a URL (merge_requests) as it is to be markdown.
    line = re.sub(r"\*\*|__|`", "", line)
    line = re.sub(r"^\s*(?:#+|>+|[-+*]|\d+\.)\s+", "", line)
    return re.sub(r"\s+", " ", line).strip()[:SENTENCE_CHARS]


def extract(body: str, meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    # Links inside fenced code are commands and examples - a curl against a
    # test endpoint is not something the document is about.
    prose = FENCE.sub("", body)
    labels = {normalize_url(u): label.strip() for label, u in MD_LINK.findall(prose)}

    found: Dict[str, Dict[str, Any]] = {}
    for line in prose.splitlines():
        if "http" not in line:
            continue
        for raw in URL_RE.findall(line):
            url = normalize_url(raw)
            if len(url) < 12 or is_template_url(url) or url in found:
                continue
            source, itype, external_id = classify(url)
            found[url] = {
                "url": url, "source": source, "type": itype, "external_id": external_id,
                "label": labels.get(url, ""), "sentence": _plain(line), "origin": "body",
            }

    for key, template in META_LINKS.items():
        values = meta.get(key)
        for value in values if isinstance(values, list) else [values]:
            if not isinstance(value, str) or not value.strip():
                continue
            url = normalize_url(template.format(value.strip()))
            if not url.startswith("http") or url in found:
                continue
            source, itype, external_id = classify(url)
            found[url] = {
                "url": url, "source": source, "type": itype, "external_id": external_id,
                "label": "", "sentence": "", "origin": "frontmatter:%s" % key,
            }
    return list(found.values())
