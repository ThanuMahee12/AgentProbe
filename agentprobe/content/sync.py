"""Publish the content tree to Firestore, one collection per kind.

Runs every 30 minutes from a systemd timer, so the normal case is that nothing
changed and the run should cost nothing. A content hash per document, kept in
local state, decides what is written; Firestore is read only for documents
that did change, and only to learn whether they already exist.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ..config import Config
from ..context import tokenize
from ..store import Firestore
from . import links, parse
from .kinds import BY_FOLDER, COLLECTIONS, KINDS, Kind, resolve

#: Visibility is deliberately NOT `status`. `status` is a workflow state the
#: author chooses - open, implementing, done - and overloading it to also mean
#: "the world can read this" makes every workflow rename a security change.
DEFAULT_VISIBILITY = "draft"
PUBLIC_VISIBILITY = "published"

#: Firestore rejects a document over 1 MiB. Leave room for the encoding.
MAX_DOC_BYTES = 900 * 1024

DATE_PATH = re.compile(r"(\d{4})/(\d{2})/(\d{2})")

#: Frontmatter keys that become first-class fields. Anything else is kept under
#: `extra`, so an author's field is never silently lost.
KNOWN = {
    "title", "description", "date", "status", "visibility", "project", "topics",
    "related", "tags", "agent", "tools", "model", "session", "os_user", "host",
} | set(links.META_LINKS)


class NotMounted(RuntimeError):
    pass


def check_mount(root: str) -> None:
    """Refuse a content root under /mnt whose mount is missing.

    An unmounted /mnt/s3-* is a bare directory on the root disk. Publishing it
    is worse than useless: whatever it holds is not what is in S3, and a
    reconcile against it deletes every document it does not happen to contain.
    """
    real = os.path.realpath(root)
    parts = real.split(os.sep)
    if len(parts) > 2 and parts[1] == "mnt":
        top = os.sep.join(parts[:3])
        if not os.path.ismount(top):
            raise NotMounted("%s is not mounted - refusing to publish %s" % (top, root))


# --------------------------------------------------------------------------- #
# loading
# --------------------------------------------------------------------------- #


def _files(path: str, ext: str = ".md") -> List[str]:
    out = []
    for dirpath, dirs, files in os.walk(path):
        # _templates and dot-directories (a stray .git) are not content
        dirs[:] = sorted(d for d in dirs if not d.startswith((".", "_")))
        for name in sorted(files):
            if name.endswith(ext) and not name.startswith(("_", ".")) and name != "README.md":
                out.append(os.path.relpath(os.path.join(dirpath, name), path))
    return out


def _as_list(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    return []


def _record(kind: Kind, rel: str, raw: str) -> Dict[str, Any]:
    parsed = parse.frontmatter(raw)
    meta, body = parsed["meta"], parsed["body"]
    rel = rel.replace(os.sep, "/")
    stem = rel[:-3]

    dated = DATE_PATH.search(stem)
    path_date = "-".join(dated.groups()) if dated else ""
    # A catchup is named by its day; the file is DD.md, so the id comes from
    # the whole path rather than a stem that repeats every month.
    slug = path_date if kind.daily and path_date else stem.rsplit("/", 1)[-1]

    tags = _as_list(meta.get("tags"))
    title = meta.get("title") or ("Catchup %s" % slug if kind.daily else slug)
    description = meta.get("description", "")

    refs = []
    project = meta.get("project") if isinstance(meta.get("project"), str) else ""
    if project:
        refs.append("project_docs/%s" % project)
    topics = _as_list(meta.get("topics"))
    refs.extend("topics/%s" % t for t in topics)
    related = _as_list(meta.get("related"))
    refs.extend(r for r in (resolve(x) for x in related) if r)

    return {
        "kind": kind.folder,
        "id": slug,
        "title": title,
        "description": description,
        "date": meta.get("date") or path_date,
        "status": meta.get("status", ""),
        "visibility": meta.get("visibility") or "",
        "project": project,
        "topics": topics,
        "related": related,
        "refs": sorted(set(refs)),
        "backlinks": [],
        "tags": tags,
        "links": links.extract(body, meta),
        "diagrams": parse.diagrams(body),
        "headings": parse.headings(body),
        "body": body,
        "keywords": tokenize(title, description, " ".join(tags), body),
        # Kept for the search renderer, which files every content hit by these.
        "section": kind.folder,
        "path": stem,
        "source": "content/%s/%s" % (kind.folder, rel),
        "bytes": len(body.encode("utf-8")),
        # Provenance. When something published here turns out wrong, the
        # question is always which agent wrote it and how.
        "agent": meta.get("agent", ""),
        "tools": _as_list(meta.get("tools")),
        "model": meta.get("model", ""),
        "session": meta.get("session", ""),
        "os_user": meta.get("os_user", ""),
        "host": meta.get("host", ""),
        "extra": {k: v for k, v in meta.items() if k not in KNOWN},
    }


def _review_body(review: Dict[str, Any]) -> str:
    """A review record rendered as the markdown every other kind carries.

    The JSON is kept whole under `review` for the dashboard; this body is what
    headings, link extraction and keyword search run over, so a review is found
    and navigated exactly like a discussion is.
    """
    out = []
    if review.get("link"):
        out.append("Reviewed [%s](%s) in %s." % (review.get("title") or "the change",
                                                  review["link"], review.get("repo", "")))
    for doc in review.get("docs") or []:
        if isinstance(doc, dict) and doc.get("link"):
            out.append("- [%s](%s)" % (doc.get("note") or doc["link"], doc["link"]))
    for heading, key in (("Summary", "desc"), ("Problem", "problem_statement"),
                         ("Solution", "solution_summary"), ("Production impact", "production_impact")):
        if review.get(key):
            out.append("\n## %s\n\n%s" % (heading, review[key]))
    comments = [c for c in review.get("comments") or [] if isinstance(c, dict)]
    if comments:
        out.append("\n## Comments\n")
        for c in comments:
            where = "%s:%s" % (c.get("file", ""), c.get("line", "")) if c.get("file") else "summary"
            tags = ", ".join(str(c[k]) for k in ("author", "severity", "status") if c.get(k))
            line = "- `%s` (%s): %s" % (where, tags, c.get("body", ""))
            if c.get("unmet"):
                line += " Still unmet: %s" % c["unmet"]
            out.append(line)
    return "\n".join(out).strip() + "\n"


def _review_record(kind: Kind, rel: str, raw: str) -> Dict[str, Any]:
    review = json.loads(raw)
    if not isinstance(review, dict):
        raise ValueError("not a JSON object")
    prov = review.get("provenance") if isinstance(review.get("provenance"), dict) else {}
    num = review.get("num", "")
    rtype = review.get("type") or "MR"
    label = "%s %s%s" % (review.get("repo", ""), "!" if rtype == "MR" else "#", num)

    # Built as a markdown document so every field the dashboard and search rely
    # on is derived the same way, then the structured record rides alongside.
    meta = {
        "title": "%s: %s" % (label.strip(), review.get("title", "")),
        "description": review.get("desc", ""),
        "status": review.get("my_status", ""),
        "tags": [t for t in ("review", rtype.lower(), review.get("severity")) if t],
        "url": review.get("link", ""),
        # So a review shows on its topic's dashboard and its project's page,
        # through the same backlinks every other kind gets.
        "project": review.get("project", ""),
        "topics": review.get("topics") or [],
        "related": review.get("related") or [],
    }
    for key in ("agent", "tools", "model", "session", "os_user", "host"):
        if prov.get(key):
            meta[key] = prov[key]
    raw_md = "---\n%s\n---\n\n%s" % (json.dumps(meta), _review_body(review))
    rec = _record(kind, rel[: -len(kind.ext)] + ".md", raw_md)
    rec["source"] = "content/%s/%s" % (kind.folder, rel.replace(os.sep, "/"))
    rec["review"] = review
    rec["severity"] = review.get("severity", "")
    rec["repo"] = review.get("repo", "")
    return rec


def load(root: str) -> Dict[str, Any]:
    """-> {"docs": {firestore_path: record}, "errors": [...], "dangling": [...]}"""
    docs: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []

    for kind in KINDS:
        base = os.path.join(root, kind.folder)
        if not os.path.isdir(base):
            continue
        for rel in _files(base, kind.ext):
            with open(os.path.join(base, rel), "r", encoding="utf-8") as fh:
                raw = fh.read()
            if kind.ext == ".json":
                # An agent may be mid-edit or have written a bad record; one
                # broken file must not stop the rest of the tree publishing.
                try:
                    rec = _review_record(kind, rel, raw)
                except ValueError as exc:
                    errors.append("content/%s/%s: %s" % (kind.folder, rel, exc))
                    continue
            else:
                rec = _record(kind, rel, raw)
            key = "%s/%s" % (kind.collection, rec["id"])
            if key in docs:
                # Ids are slugs so that links between documents stay readable.
                # The price is that two files may not share one; first wins,
                # deterministically, and the clash is reported rather than
                # letting one silently overwrite the other every run.
                errors.append("duplicate id %s: %s and %s" % (key, docs[key]["source"], rec["source"]))
                continue
            if rec["bytes"] > MAX_DOC_BYTES:
                errors.append("%s is %d bytes, over the Firestore document limit" % (rec["source"], rec["bytes"]))
                continue
            docs[key] = rec

    # Backlinks are derived here so a topic lists what points at it without
    # anyone maintaining the list by hand. They are part of the record, so a
    # new link changes the target's hash and the target is rewritten too.
    dangling = []
    for key, rec in docs.items():
        for ref in rec["refs"]:
            if ref in docs:
                docs[ref]["backlinks"].append(key)
            else:
                dangling.append("%s -> %s" % (rec["source"], ref))
    for rec in docs.values():
        rec["backlinks"].sort()

    return {"docs": docs, "errors": errors, "dangling": dangling}


def digest(rec: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(rec, sort_keys=True).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# state
# --------------------------------------------------------------------------- #


class State:
    """Firestore path -> hash last published, per project."""

    def __init__(self, config: Config) -> None:
        self.path = os.path.join(config.state_dir, "content-%s.json" % config.project_id)
        self.data: Dict[str, str] = {}
        if os.path.isfile(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as fh:
                    self.data = json.load(fh)
            except (ValueError, OSError):
                self.data = {}

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, sort_keys=True)
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------- #
# publishing
# --------------------------------------------------------------------------- #


def _write(store: Firestore, path: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    """An update masked to the fields we own.

    The mask is what keeps an admin's promotion: `visibility` is only in it
    when the author declared one or the document is new, so a republish never
    reverts a decision made in the panel.
    """
    w = store.write(path, fields)
    w["updateMask"] = {"fieldPaths": sorted(fields)}
    return w


def publish(store: Firestore, root: str, dry_run: bool = False,
            reconcile: bool = False, force: bool = False) -> Dict[str, Any]:
    check_mount(root)
    loaded = load(root)
    docs = loaded["docs"]
    state = State(store.config)

    stats: Dict[str, Any] = {
        "found": len(docs), "kinds": {}, "changed": 0, "written": 0, "removed": 0,
        "errors": loaded["errors"], "dangling": loaded["dangling"],
    }
    for rec in docs.values():
        stats["kinds"][rec["kind"]] = stats["kinds"].get(rec["kind"], 0) + 1

    hashes = {path: digest(rec) for path, rec in docs.items()}
    changed = [p for p in docs if force or state.data.get(p) != hashes[p]]
    stale = [p for p in state.data if p not in docs]
    if reconcile:
        for collection in COLLECTIONS:
            for row in store.list_documents(collection, page_size=300):
                path = "%s/%s" % (collection, row["_id"])
                if path not in docs and path not in stale:
                    stale.append(path)

    # An empty tree with a populated state is a missing directory, not a
    # decision to delete everything. Deleting on that evidence is the one
    # mistake this command cannot undo.
    if not docs and stale:
        raise RuntimeError("found no documents under %s but %d are published - "
                           "refusing to delete them all" % (root, len(stale)))

    stats["changed"] = len(changed)
    stats["stale"] = len(stale)
    if dry_run:
        return stats

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    writes = []
    for path in changed:
        rec = dict(docs[path])
        declared = rec.pop("visibility")
        if declared:
            rec["visibility"] = declared
        elif store.get(path) is None:
            # Absent means draft, never public. Promotion is a decision
            # somebody makes, not a side effect of a file appearing.
            rec["visibility"] = DEFAULT_VISIBILITY
        rec["published_at"] = now
        writes.append(_write(store, path, rec))
    writes.extend({"delete": "%s/%s" % (store.name_base, p)} for p in stale)

    if writes:
        store.commit(writes)
    stats["written"] = len(changed)
    stats["removed"] = len(stale)

    for p in changed:
        state.data[p] = hashes[p]
    for p in stale:
        state.data.pop(p, None)
    state.save()
    stats["linked"] = _link(store.config, docs, changed, stale, stats)
    return stats


def _link(config: Any, docs: Dict[str, Dict[str, Any]], changed: List[str],
          stale: List[str], stats: Dict[str, Any]) -> int:
    """Mirror the changed documents' edges into Supabase.

    After the Firestore commit and never instead of it: Supabase is the index,
    Firestore the record, so a link failure is reported and the publish stands.
    A machine with no Supabase configured simply skips this.
    """
    if not (changed or stale) or not getattr(config, "supabase_url", ""):
        return 0
    try:
        from .. import graph
        from ..relations import Relations

        edges = []
        for path in changed:
            edges.extend(graph.doc_edges(path.split("/", 1)[0], docs[path]))
        sources = [tuple(p.split("/", 1)) for p in changed + stale]
        return graph.replace(Relations(config), "publish-docs", sources, edges)
    except Exception as exc:
        stats["errors"].append("supabase links: %s" % exc)
        return 0
