"""Gemini CLI probe.

Gemini writes one JSON document per session, rewritten as the session grows:

    ~/.gemini/tmp/<project>/chats/session-<start>-<id>.json

    {sessionId, projectHash, startTime, lastUpdated, summary,
     messages: [{id, timestamp, type: user|gemini|info|error, content,
                 thoughts?, tokens?, model?, toolCalls?: [{name, args, status, ...}]}]}

There is no lifecycle hook to hang capture on, so this is poll-and-diff: `push`
re-reads every file and the checksum in pushed.json says which changed. That is
the same mechanism the Claude probe relies on, so nothing else needed to change.

<project> is a short name for newer installs and a sha256 of the working
directory for older ones. ~/.gemini/projects.json maps cwd -> short name, which
resolves both; a directory that is in neither (a project Gemini has since
forgotten) gets no cwd rather than a guessed one.

Verified against Gemini CLI 0.60.0 on this machine; the format is the vendor's and
can change without notice, so a file that does not parse is skipped, not fatal.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, Iterable, List, Optional

from ..schema import Command, FileTouch, Session
from .base import Probe

DEFAULT_ROOT = os.path.expanduser("~/.gemini")

#: Gemini tool -> (action, path arg, content arg, replaced arg)
FILE_TOOLS = {
    "write_file": ("write", "file_path", "content", None),
    "replace": ("edit", "file_path", "new_string", "old_string"),
    "read_file": ("read", "file_path", None, None),
}

SHELL_TOOLS = {"run_shell_command"}


class GeminiProbe(Probe):
    provider = "gemini"

    def __init__(self, user_email: str = "", root: str = "") -> None:
        super().__init__(user_email)
        self.root = root or DEFAULT_ROOT

    # ------------------------------------------------------------------ #

    def discover(self) -> Iterable[str]:
        base = os.path.join(self.root, "tmp")
        if not os.path.isdir(base):
            return []
        found: List[str] = []
        for project in sorted(os.listdir(base)):
            chats = os.path.join(base, project, "chats")
            if not os.path.isdir(chats):
                continue
            for name in sorted(os.listdir(chats)):
                if name.startswith("session-") and name.endswith(".json"):
                    found.append(os.path.join(chats, name))
        return found

    def _projects(self) -> Dict[str, str]:
        """project dir name -> cwd, from both naming schemes."""
        try:
            with open(os.path.join(self.root, "projects.json"), "r", encoding="utf-8") as fh:
                mapping = (json.load(fh) or {}).get("projects") or {}
        except (OSError, ValueError):
            return {}
        out: Dict[str, str] = {}
        for cwd, short in mapping.items():
            out[hashlib.sha256(cwd.encode("utf-8")).hexdigest()] = cwd
            if isinstance(short, str):
                out[short] = cwd
        return out

    # ------------------------------------------------------------------ #

    def extract(self, handle: str) -> Optional[Session]:
        with open(handle, "r", encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
        try:
            doc = json.loads(raw)
        except ValueError:
            return None  # being rewritten right now, or not the format we know
        messages = doc.get("messages") if isinstance(doc, dict) else None
        if not isinstance(messages, list) or not messages:
            return None

        project_dir = os.path.basename(os.path.dirname(os.path.dirname(handle)))
        cwd = self._projects().get(project_dir, "")

        timestamps: List[str] = []
        commands: List[Command] = []
        files: List[FileTouch] = []
        message_count = 0
        preview = ""
        model = ""

        for msg in messages:
            if not isinstance(msg, dict):
                continue
            ts = msg.get("timestamp") or ""
            if ts:
                timestamps.append(ts)

            mtype = msg.get("type")
            if mtype in ("user", "gemini"):
                message_count += 1
            if mtype == "user" and not preview:
                preview = _text(msg.get("content"))[:280]
            model = model or msg.get("model") or ""

            for call in msg.get("toolCalls") or []:
                if isinstance(call, dict):
                    _collect_tool_call(call, ts, commands, files)

        timestamps.sort()
        started = doc.get("startTime") or (timestamps[0] if timestamps else "")
        ended = doc.get("lastUpdated") or (timestamps[-1] if timestamps else "")

        # The file name, not the sessionId inside it, is the identity: two files
        # here carry the same sessionId, and keying on it would overwrite one
        # with the other - the same collision subagent transcripts caused for Claude.
        file_id = os.path.splitext(os.path.basename(handle))[0]

        project = (cwd and self.project_from_cwd(cwd)) or _short(project_dir)
        days = sorted({t[:10] for t in timestamps if len(t) >= 10})

        return Session(
            provider=self.provider,
            session_id=file_id,
            parent_session_id=file_id,
            date=started[:10] if started else "",
            started=started,
            ended=ended,
            cwd=cwd,
            project=project,
            user_email=self.user_email,
            os_user=self.os_user(),
            host=self.host(),
            agent_version=model,
            message_count=message_count,
            preview=preview,
            active_days=days,
            commands=commands,
            files=files,
            transcript=raw,
        )


# ---------------------------------------------------------------------- #


def _short(project_dir: str) -> str:
    """A 64-hex directory name is a hash, not something worth showing in full."""
    if len(project_dir) == 64 and all(c in "0123456789abcdef" for c in project_dir):
        return "gemini-" + project_dir[:8]
    return project_dir


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                return part["text"].strip()
            if isinstance(part, str):
                return part.strip()
    return ""


def _collect_tool_call(call: Dict[str, Any], ts: str, commands: List[Command],
                       files: List[FileTouch]) -> None:
    name = call.get("name") or ""
    args = call.get("args")
    if not isinstance(args, dict):
        return
    when = call.get("timestamp") or ts
    status = call.get("status")
    # Same convention as the Claude probe: 1 = failed, 0 = ran, None = unknown.
    # A cancelled call never ran, so it is neither.
    exit_status = {"success": 0, "error": 1}.get(status)

    if name in SHELL_TOOLS:
        command = args.get("command")
        if command:
            commands.append(Command(
                ts=when, command=command,
                description=args.get("description") or "",
                tool_id=call.get("id") or "", exit_status=exit_status,
            ))
        return

    spec = FILE_TOOLS.get(name)
    if spec:
        action, path_key, content_key, replaced_key = spec
        path = args.get(path_key)
        if not path:
            return
        content = args.get(content_key) if content_key else ""
        replaced = args.get(replaced_key) if replaced_key else ""
        files.append(FileTouch(
            ts=when, path=path, action=action,
            content=content if isinstance(content, str) else "",
            replaced=replaced if isinstance(replaced, str) else "",
        ))
