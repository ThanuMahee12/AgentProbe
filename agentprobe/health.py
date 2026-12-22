"""What the last push did, and a lock so two pushes do not run at once.

`push` exits 0 whatever happens, by design - a hook that fails loudly would make
every session end in an error nobody can act on. The cost is that a broken
credential or a dead network looks exactly like success. This file is where the
failure goes instead: `status` reads it, and a streak of failures is visible
without anyone having to watch stderr.

Everything here is best effort. Recording the outcome must never be the reason a
push fails.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from typing import Any, Dict, Optional

from .config import Config


def _path(config: Config) -> str:
    return os.path.join(config.state_dir, "push-status.json")


def load(config: Config) -> Optional[Dict[str, Any]]:
    try:
        with open(_path(config), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def record(config: Config, ok: bool, pushed: int = 0, remaining: int = 0, error: str = "") -> None:
    previous = load(config) or {}
    data = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ok": ok,
        "pushed": pushed,
        "remaining": remaining,
        "error": error[:500],
        # A single failure is noise; a streak is a broken setup.
        "consecutive_failures": 0 if ok else int(previous.get("consecutive_failures", 0)) + 1,
    }
    try:
        os.makedirs(config.state_dir, exist_ok=True)
        tmp = _path(config) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, _path(config))
    except OSError:
        pass


class PushLock:
    """Non-blocking per-user lock. Two sessions ending together would otherwise
    both push the same transcripts and race on pushed.json."""

    def __init__(self, config: Config) -> None:
        self.path = os.path.join(config.state_dir, "push.lock")
        self._fh = None

    def acquire(self) -> bool:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self._fh = open(self.path, "w")
            fcntl.flock(self._fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if self._fh:
                self._fh.close()
                self._fh = None
            return False

    def release(self) -> None:
        if self._fh:
            try:
                fcntl.flock(self._fh, fcntl.LOCK_UN)
            finally:
                self._fh.close()
                self._fh = None
