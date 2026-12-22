"""Write the links between records into Supabase's `links` table.

Firestore holds the documents; this records what connects them, so the
dashboard can walk topic -> review -> merge request -> the sessions that worked
on it, a join Firestore cannot do.

Every edge is derived from what was captured or published - a URL a session
touched, a `topics` list a document declared. Nothing is inferred, in keeping
with the rule that no model runs in the capture path.

Each writer owns its edges by `created_by` and replaces them per source record:
the edges of a document are deleted and rewritten whenever it is published, so
an edge that is no longer true does not linger, and a replay writes the same
rows again.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .relations import Relations

#: (system, kind, external_id). External ids name the thing within its system:
#: `group/project!1914` for a GitLab MR, `owner/repo#45` for a GitHub PR, the
#: ticket key for Jira and ClickUp - the same spelling a person would type.
Ref = Tuple[str, str, str]

GITLAB_MR = re.compile(r"https?://[^/\s]*git[^/\s]*/([\w.-]+(?:/[\w.-]+)+)/-/merge_requests/(\d+)")
GITHUB_PR = re.compile(r"https?://github\.com/([^/\s]+/[^/\s]+)/pull/(\d+)")
JIRA = re.compile(r"https?://[^/\s]+\.atlassian\.net/browse/([A-Z][A-Z0-9]+-\d+)")
CLICKUP = re.compile(r"https?://app\.clickup\.com/(?:\d+/)?t/(?:\d+/)?([a-z0-9]+)", re.I)


def ref_of(url: str) -> Optional[Ref]:
    """The merge request, pull request or ticket a URL points at, if any.

    Separate from `context.classify`, which files a merge request URL under its
    repo: that is right for grouping links, and loses the one number this table
    needs. Anything that is not one of these four is not a ref.
    """
    m = GITLAB_MR.match(url)
    if m:
        return ("gitlab", "mr", "%s!%s" % (m.group(1), m.group(2)))
    m = GITHUB_PR.match(url)
    if m:
        return ("github", "pr", "%s#%s" % (m.group(1), m.group(2)))
    m = JIRA.match(url)
    if m:
        return ("jira", "ticket", m.group(1))
    m = CLICKUP.match(url)
    if m:
        return ("clickup", "ticket", m.group(1))
    return None


class Edge:
    """One `links` row before it is written. `to` is either a record path
    (`topics/alerting`) or a Ref, resolved to `refs/<id>` at write time."""

    __slots__ = ("from_kind", "from_id", "rel", "to", "url")

    def __init__(self, from_kind: str, from_id: str, rel: str, to: Any, url: str = "") -> None:
        self.from_kind, self.from_id, self.rel, self.to, self.url = from_kind, from_id, rel, to, url


# --------------------------------------------------------------------------- #
# deriving edges
# --------------------------------------------------------------------------- #


def doc_edges(collection: str, rec: Dict[str, Any]) -> List[Edge]:
    """A published document's edges: the documents it names, and the merge
    requests and tickets it links to."""
    doc_id = rec["id"]
    out = []
    for path in rec.get("refs") or []:
        kind, _, target = path.partition("/")
        if target:
            rel = "about" if kind == "topics" else "in" if kind == "project_docs" else "related"
            out.append(Edge(collection, doc_id, rel, "%s/%s" % (kind, target)))
    review = rec.get("review") or {}
    seen = set()
    for link in rec.get("links") or []:
        ref = ref_of(link.get("url", ""))
        if ref and ref not in seen:
            seen.add(ref)
            # A review is *of* its own merge request; everything else mentions.
            rel = "reviews" if link.get("url") == review.get("link") else "mentions"
            out.append(Edge(collection, doc_id, rel, ref, link["url"]))
    return out


def session_edges(items: Iterable[Any]) -> Dict[str, List[Edge]]:
    """Session id -> edges to every ref its transcript touched, from the
    context items `push` already extracts."""
    out: Dict[str, List[Edge]] = {}
    for item in items:
        ref = ref_of(item.url)
        if not ref:
            continue
        for sid in item.sessions:
            out.setdefault(sid, []).append(Edge("sessions", sid, "mentions", ref, item.url))
    return out


# --------------------------------------------------------------------------- #
# writing
# --------------------------------------------------------------------------- #


def _ref_ids(rel: Relations, edges: Sequence[Edge]) -> Dict[Ref, int]:
    urls: Dict[Ref, str] = {}
    for e in edges:
        if isinstance(e.to, tuple):
            urls.setdefault(e.to, e.url)
    if not urls:
        return {}
    rows = rel.insert(
        "refs",
        [{"system": s, "kind": k, "external_id": x, "url": u or None}
         for (s, k, x), u in urls.items()],
        on_conflict="system,kind,external_id",
    )
    return {(r["system"], r["kind"], r["external_id"]): r["id"] for r in rows}


def replace(rel: Relations, created_by: str, sources: Sequence[Tuple[str, str]],
            edges: Sequence[Edge]) -> int:
    """Make `sources` own exactly `edges`. Returns the number of rows written.

    Deleting first and inserting after is not atomic, so a reader may briefly
    see a document with no links. Acceptable for a dashboard, and it keeps each
    call to two requests per source kind rather than a diff against the table.
    """
    by_kind: Dict[str, List[str]] = {}
    for kind, sid in sources:
        by_kind.setdefault(kind, []).append(sid)
    for kind, ids in by_kind.items():
        rel.delete("links", {
            "created_by": "eq.%s" % created_by,
            "from_kind": "eq.%s" % kind,
            "from_id": "in.(%s)" % ",".join('"%s"' % i.replace('"', "") for i in ids),
        })

    ref_ids = _ref_ids(rel, edges)
    rows, seen = [], set()
    for e in edges:
        if isinstance(e.to, tuple):
            if e.to not in ref_ids:
                continue
            to_kind, to_id = "refs", str(ref_ids[e.to])
        else:
            to_kind, _, to_id = e.to.partition("/")
        key = (e.from_kind, e.from_id, e.rel, to_kind, to_id)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"from_kind": e.from_kind, "from_id": e.from_id, "rel": e.rel,
                     "to_kind": to_kind, "to_id": to_id, "created_by": created_by})
    if rows:
        rel.insert("links", rows, on_conflict="from_kind,from_id,rel,to_kind,to_id")
    return len(rows)
