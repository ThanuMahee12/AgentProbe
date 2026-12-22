"""Remove local copies that the cloud already holds, once they are old.

Local transcripts pile up forever and every one is rescanned on each push, so
they are worth pruning. The only safe rule is that **nothing is deleted unless it
is known to be safe elsewhere**:

* a transcript goes only if its checksum in pushed.json matches the file now,
  which is recorded only after a successful push - a session that was never
  pushed, or grew since, stays;
* a staged topic file goes only if the published tree holds the same bytes;
* anything that cannot be read or parsed is kept. Not understanding a file is not
  a reason to delete it.

Age is the file's mtime, so a session resumed yesterday is not "old" however long
ago it started.
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, Optional

from .config import Config
from .probes.claude import ClaudeProbe

STAGING = os.path.expanduser("~/.local/share/agentprobe/staging")


def _old(path: str, cutoff: float) -> bool:
    try:
        return os.path.getmtime(path) < cutoff
    except OSError:
        return False


def clean(config: Config, state: Any, days: int = 7, dry_run: bool = False,
          now: Optional[float] = None, staging: str = STAGING,
          root: str = "") -> Dict[str, int]:
    cutoff = (now if now is not None else time.time()) - days * 86400
    stats = {"transcripts_old": 0, "transcripts_removed": 0, "transcripts_kept_unpushed": 0,
             "transcripts_kept_unreadable": 0, "staged_removed": 0, "staged_kept": 0, "bytes": 0}

    probe = ClaudeProbe(user_email=config.user_email, root=root)
    for handle in probe.discover():
        if not _old(handle, cutoff):
            continue
        stats["transcripts_old"] += 1
        try:
            session = probe.extract(handle)
        except Exception:
            session = None
        if session is None:
            stats["transcripts_kept_unreadable"] += 1
            continue
        if not state.is_current(session):
            stats["transcripts_kept_unpushed"] += 1
            continue
        size = os.path.getsize(handle)
        if not dry_run:
            try:
                os.remove(handle)
            except OSError:
                continue
        stats["transcripts_removed"] += 1
        stats["bytes"] += size

    if os.path.isdir(staging):
        for dirpath, _dirs, files in os.walk(staging):
            for name in files:
                path = os.path.join(dirpath, name)
                if not _old(path, cutoff):
                    continue
                published = os.path.join(config.content_root, os.path.relpath(path, staging))
                try:
                    same = os.path.isfile(published) and open(path, "rb").read() == open(published, "rb").read()
                except OSError:
                    same = False
                if not same:
                    stats["staged_kept"] += 1
                    continue
                if not dry_run:
                    try:
                        os.remove(path)
                    except OSError:
                        continue
                stats["staged_removed"] += 1
    return stats
