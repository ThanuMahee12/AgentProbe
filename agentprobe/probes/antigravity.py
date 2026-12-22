"""Antigravity CLI probe.

    ~/.gemini/antigravity-cli/
        conversations/<uuid>.db     one SQLite database per conversation
        history.jsonl               what the user typed: {display, timestamp(ms),
                                    workspace, conversationId?, type?}

Inside a conversation database the content is in `steps.step_payload`, which is
**protobuf with no published schema**. What this probe does and does not claim:

* It stores every readable string found in each step, tagged with the raw
  `step_type` number, as a JSONL transcript. That is the whole conversation text,
  searchable, and nothing in it was invented.
* It does NOT say which step types are the user, the model or a tool call. The
  numbers are Antigravity's and nobody here has the table, so inferring them would
  be a guess presented as data. Hence no commands and no files: those need the
  schema.
* Project, timestamps and the preview come from history.jsonl, which is plain JSON.
  A conversation with no history entry gets no cwd and file times instead.

The protobuf reader is deliberately small. A length-delimited field that is
mostly printable UTF-8 is taken as text; any other one is parsed as a nested
message, to a bounded depth, and a message that stops parsing keeps what it had
read so far. That can let a little noise through (an id, a base64 run) but it
never fails on a shape it has not seen.

Read-only: the databases are opened with mode=ro and never written.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..schema import Session
from .base import Probe

DEFAULT_ROOT = os.path.expanduser("~/.gemini/antigravity-cli")

#: Shorter than this is a tag byte or an id fragment, not content.
MIN_STRING = 3
MAX_DEPTH = 6


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _varint(buf: bytes, i: int) -> Tuple[int, int]:
    shift = result = 0
    while True:
        if i >= len(buf):
            raise ValueError("truncated varint")
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def _printable(text: str) -> bool:
    if not text:
        return False
    good = sum(1 for c in text if c.isprintable() or c in "\n\r\t")
    return good / len(text) >= 0.95


def strings_in(buf: bytes, depth: int = 0) -> List[str]:
    """Readable strings in a protobuf message, best effort, in field order."""
    out: List[str] = []
    i = 0
    try:
        while i < len(buf):
            key, i = _varint(buf, i)
            wire = key & 7
            if wire == 0:
                _, i = _varint(buf, i)
            elif wire == 1:
                i += 8
            elif wire == 5:
                i += 4
            elif wire == 2:
                length, i = _varint(buf, i)
                chunk = buf[i:i + length]
                if len(chunk) != length:
                    raise ValueError("field overruns the message")
                i += length
                try:
                    text = chunk.decode("utf-8")
                except UnicodeDecodeError:
                    text = ""
                if len(text) >= MIN_STRING and _printable(text):
                    out.append(text)
                elif depth < MAX_DEPTH and chunk:
                    out.extend(strings_in(chunk, depth + 1))
            else:
                raise ValueError("unknown wire type")
    except ValueError:
        pass  # not a message after all - keep whatever was read before it broke
    return out


class AntigravityProbe(Probe):
    provider = "antigravity"

    def __init__(self, user_email: str = "", root: str = "") -> None:
        super().__init__(user_email)
        self.root = root or DEFAULT_ROOT

    def discover(self) -> Iterable[str]:
        base = os.path.join(self.root, "conversations")
        if not os.path.isdir(base):
            return []
        return sorted(os.path.join(base, n) for n in os.listdir(base) if n.endswith(".db"))

    def _history(self) -> Dict[str, List[Dict[str, Any]]]:
        by_conv: Dict[str, List[Dict[str, Any]]] = {}
        try:
            with open(os.path.join(self.root, "history.jsonl"), "r", encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except OSError:
            return by_conv
        for line in lines:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("conversationId"):
                by_conv.setdefault(rec["conversationId"], []).append(rec)
        return by_conv

    def extract(self, handle: str) -> Optional[Session]:
        conv_id = os.path.splitext(os.path.basename(handle))[0]
        db = sqlite3.connect("file:%s?mode=ro" % handle, uri=True)
        try:
            rows = db.execute(
                "select idx, step_type, status, step_payload from steps order by idx"
            ).fetchall()
        except sqlite3.DatabaseError:
            return None  # not a conversation database, or one being created right now
        finally:
            db.close()
        if not rows:
            return None

        lines = []
        for idx, step_type, status, payload in rows:
            lines.append(json.dumps(
                {"idx": idx, "step_type": step_type, "status": status,
                 "strings": strings_in(payload or b"")},
                ensure_ascii=False, sort_keys=True))
        transcript = "\n".join(lines) + "\n"

        prompts = self._history().get(conv_id, [])
        typed = [p for p in prompts if p.get("type") != "slash_command" and p.get("display")]
        stamps = sorted(p["timestamp"] / 1000.0 for p in prompts
                        if isinstance(p.get("timestamp"), (int, float)))
        mtime = os.path.getmtime(handle)

        started = _iso(stamps[0]) if stamps else _iso(mtime)
        ended = _iso(max(stamps[-1], mtime) if stamps else mtime)
        cwd = next((p["workspace"] for p in prompts if p.get("workspace")), "")
        days = sorted({_iso(t)[:10] for t in stamps} | {_iso(mtime)[:10]})

        return Session(
            provider=self.provider,
            session_id=conv_id,
            parent_session_id=conv_id,
            date=started[:10],
            started=started,
            ended=ended,
            cwd=cwd,
            project=self.project_from_cwd(cwd) if cwd else "antigravity",
            user_email=self.user_email,
            os_user=self.os_user(),
            host=self.host(),
            # What the user typed, from history.jsonl. The step count would be
            # larger but would count model and tool steps as messages.
            message_count=len(typed),
            preview=(typed[0]["display"][:280] if typed else ""),
            active_days=days,
            transcript=transcript,
        )
