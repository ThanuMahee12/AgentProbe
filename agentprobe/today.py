"""Today.jsonl: a running record of the day, and the end-of-day note made from it.

    /mnt/s3-thanudev12/agents/probe/today/YYYY/MM/DD/Today.jsonl

One JSON object per line, one line per thing that happened: a session (its
link, project, agent and the first thing asked of it), a merge request or
ticket a session touched, a meeting link that came up, a document or review
published, a task recorded, or a note added by hand. The day is this machine's
local day, so an evening's work is not filed under tomorrow.

Built, never appended blindly: every line has a deterministic id, and a
rebuild merges by id and rewrites the file, so running it twice - or every 15
minutes - changes nothing that has not changed. Lines added by hand
(`agentprobe today add`) are kept across rebuilds.

Deterministic, like everything else in the capture path. A session's
"summary" is the user's own first message to it plus counts, not a model's
paraphrase; a meeting appears only because a meeting link appeared.

At 17:00 the day is published as one `eod` document in Firestore for Daily
Catchup, and a SessionStart hook tells the next Claude Code session about it.
Files older than three days are deleted; the Firestore note is the record.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from .config import Config

RETENTION_DAYS = 3
#: Local hour after which a Claude Code session is told about the day's note.
NOTICE_HOUR = 17
COLLECTION = "eod"
#: Cap per type in the published note - a day of 200 sessions should still be
#: one readable document, and well under Firestore's 1 MiB.
PUBLISH_CAP = 60

MEETING = re.compile(
    r"https?://(?:[\w-]+\.)?(?:zoom\.us/(?:j|my|w)/|meet\.google\.com/[a-z]{3}-|"
    r"teams\.microsoft\.com/l/meetup-join/)", re.I)

TYPES = ("session", "meeting", "ref", "doc", "task", "note")


# --------------------------------------------------------------------------- #
# paths and days
# --------------------------------------------------------------------------- #


def root(config: Config) -> str:
    # A sibling of the content tree, on the same mount, so the same guard applies.
    return os.path.join(os.path.dirname(config.content_root.rstrip("/")), "today")


def path_for(config: Config, day: date) -> str:
    return os.path.join(root(config), day.strftime("%Y/%m/%d"), "Today.jsonl")


def local_day(ts: str) -> Optional[date]:
    """An ISO timestamp, in whatever zone it was written, as a local date."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().date()


def session_days(session: Any) -> set:
    """Every local day a session did something on. Resumed sessions span days."""
    stamps = [session.started, session.ended]
    stamps += [c.ts for c in session.commands]
    stamps += [f.ts for f in session.files]
    return {d for d in (local_day(t) for t in stamps) if d}


def _id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# collecting
# --------------------------------------------------------------------------- #


def _site(config: Config) -> str:
    return "https://%s.web.app" % config.project_id


def _said(preview: str) -> str:
    """The first thing asked of a session, as plain text.

    Slash commands arrive wrapped in Claude Code's own markup
    (`<command-name>/model</command-name>...`); a reader wants `/model`.
    """
    text = re.sub(r"<command-name>\s*(.*?)\s*</command-name>", r"\1 ", preview or "", flags=re.S)
    text = re.sub(r"<command-(?:message|args)>.*?</command-(?:message|args)>", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:280]


def session_entries(config: Config, sessions: Iterable[Any], day: date) -> List[Dict[str, Any]]:
    from .context import extract_from_session
    from .graph import ref_of

    out: List[Dict[str, Any]] = []
    for s in sessions:
        # Subagent transcripts are runs inside a session, reachable from it;
        # listed separately they outnumber the sessions a person actually ran.
        if s.is_sidechain or s.session_id.startswith("agent-") or day not in session_days(s):
            continue
        on_day = [c for c in s.commands if local_day(c.ts) == day]
        failed = sum(1 for c in on_day if c.exit_status not in (None, 0))
        changed = sorted({f.path for f in s.files
                          if f.action in ("write", "edit") and local_day(f.ts) == day})
        link = "%s/admin?session=%s" % (_site(config), s.session_id)
        out.append({
            "id": _id("session", s.session_id),
            "type": "session",
            "ts": s.started,
            "title": "%s · %s" % (s.project, s.provider),
            # The user's own words. Nothing here is generated.
            "summary": _said(s.preview),
            "url": link,
            "project": s.project,
            "provider": s.provider,
            "branch": s.git_branch,
            "session_id": s.session_id,
            "commands": len(on_day),
            "failed": failed,
            "files": changed[:20],
        })

        seen = set()
        for item in extract_from_session(s):
            if local_day(item.last_seen or item.first_seen) not in (day, None):
                continue
            url = item.url
            if url in seen:
                continue
            seen.add(url)
            if MEETING.match(url):
                out.append({
                    "id": _id("meeting", url, day.isoformat()),
                    "type": "meeting",
                    "ts": item.first_seen or s.started,
                    "title": "Meeting link in %s" % s.project,
                    "summary": (item.body or "").strip()[:280],
                    "url": url,
                    "session_id": s.session_id,
                })
                continue
            ref = ref_of(url)
            if ref:
                system, kind, external = ref
                out.append({
                    "id": _id("ref", system, kind, external),
                    "type": "ref",
                    "ts": item.first_seen or s.started,
                    "title": "%s %s %s" % (system, kind.upper() if kind in ("mr", "pr") else kind, external),
                    "summary": "touched in %s" % s.project,
                    "url": url,
                    "session_id": s.session_id,
                })
    return out


def doc_entries(config: Config, day: date) -> List[Dict[str, Any]]:
    """Documents and reviews dated today in the content tree."""
    from .content.kinds import BY_FOLDER
    from .content.sync import check_mount, load

    try:
        check_mount(config.content_root)
        docs = load(config.content_root)["docs"]
    except Exception:
        return []
    out = []
    iso = day.isoformat()
    for path, rec in docs.items():
        if str(rec.get("date", ""))[:10] != iso:
            continue
        kind = BY_FOLDER[rec["kind"]]
        page = "%s/%s/%s" % (_site(config), rec["kind"], rec["path"].split("/")[-1])
        out.append({
            "id": _id("doc", path),
            "type": "doc",
            "ts": iso,
            "title": rec["title"],
            "summary": rec.get("description", "")[:280],
            "url": page,
            "kind": kind.folder,
            "severity": rec.get("severity", ""),
            "status": rec.get("status", ""),
        })
    return out


def task_entries(config: Config, day: date) -> List[Dict[str, Any]]:
    """Tasks recorded today in Supabase, if Supabase is configured."""
    if not config.supabase_url:
        return []
    try:
        from .relations import Relations

        start = datetime.combine(day, datetime.min.time()).astimezone()
        end = start + timedelta(days=1)
        rows = Relations(config).select("tasks", {
            "select": "id,title,status,created_at",
            "and": "(created_at.gte.%s,created_at.lt.%s)" % (start.isoformat(), end.isoformat()),
        })
    except Exception:
        return []
    return [{
        "id": _id("task", str(r["id"])),
        "type": "task",
        "ts": r.get("created_at", ""),
        "title": r.get("title", ""),
        "summary": "status: %s" % r.get("status", ""),
        "url": "",
    } for r in rows]


# --------------------------------------------------------------------------- #
# the file
# --------------------------------------------------------------------------- #


def read(path: str) -> List[Dict[str, Any]]:
    if not os.path.isfile(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue  # a torn line from an interrupted write loses one entry, not the day
    return out


def write(path: str, entries: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps(e, sort_keys=True, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def build(config: Config, day: Optional[date] = None, sessions: Optional[List[Any]] = None) -> Dict[str, Any]:
    """Rebuild a day's file. Returns {"path", "entries", "changed"}."""
    from .content.sync import check_mount

    day = day or datetime.now().astimezone().date()
    check_mount(root(config))
    if sessions is None:
        from .cli import _collect
        sessions = _collect(config)

    fresh = (session_entries(config, sessions, day) + doc_entries(config, day)
             + task_entries(config, day))
    path = path_for(config, day)
    old = read(path)
    # Hand-written lines are not derivable from anything, so they survive a
    # rebuild; derived lines are replaced by what the sources say now.
    merged: Dict[str, Dict[str, Any]] = {e["id"]: e for e in old if e.get("manual")}
    for e in fresh:
        merged.setdefault(e["id"], e)
    entries = sorted(merged.values(), key=lambda e: (TYPES.index(e.get("type", "note"))
                                                       if e.get("type") in TYPES else 99,
                                                       e.get("ts", ""), e["id"]))
    changed = [json.dumps(e, sort_keys=True) for e in entries] != \
              [json.dumps(e, sort_keys=True) for e in old]
    if changed:
        write(path, entries)
    return {"path": path, "entries": entries, "changed": changed}


def add(config: Config, kind: str, text: str, url: str = "", day: Optional[date] = None) -> Dict[str, Any]:
    """A meeting, task or note the sources cannot see, added by hand."""
    from .content.sync import check_mount

    day = day or datetime.now().astimezone().date()
    check_mount(root(config))
    path = path_for(config, day)
    entries = read(path)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    entry = {"id": _id("manual", kind, text, url), "type": kind, "ts": now, "title": text,
             "summary": "", "url": url, "manual": True}
    entry["added"] = entry["id"] not in {e["id"] for e in entries}
    if entry["added"]:
        entries.append({k: v for k, v in entry.items() if k != "added"})
        write(path, entries)
    return entry


def prune(config: Config, keep_days: int = RETENTION_DAYS) -> List[str]:
    """Delete day folders older than `keep_days`. Firestore keeps the note."""
    from .content.sync import check_mount

    base = root(config)
    check_mount(base)
    cutoff = datetime.now().astimezone().date() - timedelta(days=keep_days)
    removed = []
    for dirpath, dirs, _files in os.walk(base):
        rel = os.path.relpath(dirpath, base).split(os.sep)
        if len(rel) != 3:
            continue
        try:
            d = date(int(rel[0]), int(rel[1]), int(rel[2]))
        except ValueError:
            continue
        if d < cutoff:
            shutil.rmtree(dirpath)
            removed.append(dirpath)
    # Empty month and year folders left behind.
    for dirpath, dirs, files in sorted(os.walk(base, topdown=False), reverse=False):
        if dirpath != base and not os.listdir(dirpath):
            os.rmdir(dirpath)
    return removed


# --------------------------------------------------------------------------- #
# the end-of-day note
# --------------------------------------------------------------------------- #


def note(config: Config, day: date, entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    by: Dict[str, List[Dict[str, Any]]] = {t: [] for t in TYPES}
    for e in entries:
        by.setdefault(e.get("type", "note"), []).append(e)
    sessions = by["session"]
    projects: Dict[str, Dict[str, Any]] = {}
    for s in sessions:
        p = projects.setdefault(s.get("project", ""), {"project": s.get("project", ""),
                                                        "sessions": 0, "commands": 0, "failed": 0})
        p["sessions"] += 1
        p["commands"] += int(s.get("commands", 0))
        p["failed"] += int(s.get("failed", 0))
    return {
        "date": day.isoformat(),
        "user_email": config.user_email,
        "os_user": _user(),
        "host": socket.gethostname(),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "counts": {t: len(by.get(t, [])) for t in TYPES},
        "commands": sum(int(s.get("commands", 0)) for s in sessions),
        "failed": sum(int(s.get("failed", 0)) for s in sessions),
        "projects": sorted(projects.values(), key=lambda p: -p["sessions"]),
        "items": {t: by.get(t, [])[:PUBLISH_CAP] for t in TYPES},
    }


def _user() -> str:
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except Exception:
        return os.environ.get("USER", "")


def publish(config: Config, day: date, entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Write the day's note to Firestore, keyed by day, account and host so two
    machines never overwrite each other's day."""
    from .store import Firestore

    doc = note(config, day, entries)
    key = "%s__%s@%s" % (doc["date"], doc["os_user"], doc["host"].split(".")[0])
    store = Firestore(config)
    store.commit([store.write("%s/%s" % (COLLECTION, key), doc)])
    _save_state(config, {"date": doc["date"], "key": key, "counts": doc["counts"],
                         "commands": doc["commands"], "failed": doc["failed"],
                         "digest": _digest(entries), "published_at": doc["generated_at"],
                         "noticed": ""})
    return doc


def _digest(entries: List[Dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()


# --------------------------------------------------------------------------- #
# telling the user
# --------------------------------------------------------------------------- #


def _state_path(config: Config) -> str:
    return os.path.join(config.state_dir, "today.json")


def _load_state(config: Config) -> Dict[str, Any]:
    try:
        with open(_state_path(config), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _save_state(config: Config, state: Dict[str, Any]) -> None:
    os.makedirs(config.state_dir, exist_ok=True)
    tmp = _state_path(config) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, _state_path(config))


def notice(config: Config) -> Optional[str]:
    """One line for a Claude Code session started after 17:00, once per note.

    Reads only local state - this runs in a SessionStart hook, where a network
    call would delay every session the user opens.
    """
    now = datetime.now().astimezone()
    if now.hour < NOTICE_HOUR:
        return None
    state = _load_state(config)
    if state.get("date") != now.date().isoformat() or not state.get("published_at"):
        return None
    if state.get("noticed") == state.get("digest"):
        return None
    c = state.get("counts", {})
    parts = ["%d session%s" % (c.get("session", 0), "" if c.get("session") == 1 else "s")]
    for t, label in (("meeting", "meeting"), ("ref", "MR/ticket"), ("doc", "doc"), ("task", "task")):
        if c.get(t):
            parts.append("%d %s%s" % (c[t], label, "" if c[t] == 1 else "s"))
    if state.get("failed"):
        parts.append("%d failed command%s" % (state["failed"], "" if state["failed"] == 1 else "s"))
    state["noticed"] = state.get("digest")
    _save_state(config, state)
    return "Today's end-of-day note is in Daily Catchup: %s. %s/catchup" % (
        ", ".join(parts), _site(config))
