"""The kinds of content, and where each is filed on disk and in Firestore."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional


@dataclass(frozen=True)
class Kind:
    folder: str
    collection: str
    #: Dated kinds are filed under YYYY/MM/DD/. Topics and projects are
    #: long-lived things that get edited for months, so a date in their path
    #: would say when they were started, which is not how anyone looks them up.
    dated: bool = True
    #: A catchup is one file per day, named by the day itself.
    daily: bool = False
    #: Reviews are structured records an agent writes and rewrites, not prose,
    #: so they are JSON rather than markdown with frontmatter.
    ext: str = ".md"


KINDS = (
    Kind("plans", "plans"),
    Kind("discussions", "discussions"),
    Kind("decisions", "decisions"),
    Kind("ideas", "ideas"),
    Kind("brainstorms", "brainstorms"),
    Kind("workflows", "workflows"),
    Kind("catchups", "catchups", daily=True),
    Kind("reviews", "reviews", ext=".json"),
    Kind("topics", "topics", dated=False),
    # Not `projects`: that top-level collection already holds the session
    # archive (projects/{project}/days/...), and a content document written at
    # projects/data-alchemy would land on the same path as that project's
    # archive root.
    Kind("projects", "project_docs", dated=False),
)

BY_FOLDER: Dict[str, Kind] = {k.folder: k for k in KINDS}
BY_COLLECTION: Dict[str, Kind] = {k.collection: k for k in KINDS}
COLLECTIONS = tuple(k.collection for k in KINDS)


def resolve(ref: str) -> Optional[str]:
    """`ideas/foo` or `projects/bar` -> the Firestore path it names.

    Authors write folder names because those are what they see on disk; the
    collection name is an implementation detail they should not need to know.
    """
    folder, sep, slug = ref.strip().strip("/").partition("/")
    if not sep or not slug:
        return None
    kind = BY_FOLDER.get(folder) or BY_COLLECTION.get(folder)
    if not kind:
        return None
    return "%s/%s" % (kind.collection, slug.rsplit("/", 1)[-1])
