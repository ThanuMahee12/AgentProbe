"""Machine-global configuration.

Everything lives under /etc/agentcontext so a single root-owned setup serves
every user on the box - the same shape as /opt/shellrc. Nothing is per-user
except the state file, which tracks what each account has already pushed.

Resolution order for every value: environment variable, then the global config
file, then a default. The environment wins so a one-off run can point at a
different project without editing anything.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

CONFIG_DIR = "/etc/agentcontext"
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

#: Preferred credential: a Firebase service-account key. Root-owned, readable by
#: whichever accounts run probes. Not tied to any person's login.
SERVICE_ACCOUNT_PATH = os.path.join(CONFIG_DIR, "sa.json")

#: Fallback: the refresh token the firebase CLI stores after `firebase login`.
#: Works immediately but is one user's personal credential, and the CLI warns
#: the mechanism is deprecated - hence the service account above.
FIREBASE_TOOLS_TOKEN = os.path.expanduser(
    "~/.config/configstore/firebase-tools.json"
)
FIREBASE_TOOLS_FALLBACKS = [
    "/home/thanumahee/.config/configstore/firebase-tools.json",
    "/root/.config/configstore/firebase-tools.json",
]

#: The Supabase service key. Kept out of config.json, which is world-readable,
#: and in KEY=VALUE form so a shell can source the same file.
SUPABASE_ENV_PATH = os.path.join(CONFIG_DIR, "supabase.env")

DEFAULT_PROJECT = "agentcontext-sessions"

#: Where the markdown content tree lives. Under agents/probe/ so everything
#: AgentProbe owns in the bucket sits under one prefix, apart from pipeline data.
DEFAULT_CONTENT_ROOT = "/mnt/s3-thanudev12/agents/probe/content"


class Config:
    def __init__(self, data: Optional[Dict[str, Any]] = None) -> None:
        self._data = data or {}

    # -- loading --------------------------------------------------------- #

    @classmethod
    def load(cls) -> "Config":
        data: Dict[str, Any] = {}
        if os.path.isfile(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (ValueError, OSError):
                pass
        return cls(data)

    def _get(self, key: str, env: str, default: Any = None) -> Any:
        val = os.environ.get(env)
        if val:
            return val
        if key in self._data and self._data[key]:
            return self._data[key]
        return default

    # -- values ---------------------------------------------------------- #

    @property
    def project_id(self) -> str:
        return self._get("project_id", "AGENTPROBE_PROJECT", DEFAULT_PROJECT)

    @property
    def content_root(self) -> str:
        return self._get("content_root", "AGENTPROBE_CONTENT", DEFAULT_CONTENT_ROOT)

    @property
    def user_email(self) -> str:
        return self._get("user_email", "AGENTPROBE_EMAIL", "")

    @property
    def enabled(self) -> bool:
        if os.environ.get("AGENTPROBE_DISABLE"):
            return False
        return bool(self._data.get("enabled", True))

    @property
    def state_dir(self) -> str:
        """Per-user, because each account pushes its own sessions."""
        return self._get(
            "state_dir",
            "AGENTPROBE_STATE",
            os.path.expanduser("~/.local/state/agentprobe"),
        )

    @property
    def supabase_url(self) -> str:
        return self._get("supabase_url", "SUPABASE_URL",
                         _env_file(SUPABASE_ENV_PATH).get("SUPABASE_URL", "")).rstrip("/")

    def supabase_key(self) -> str:
        """Environment first, then the env file. Empty when neither is readable."""
        return (os.environ.get("SUPABASE_SERVICE_KEY")
                or _env_file(SUPABASE_ENV_PATH).get("SUPABASE_SERVICE_KEY", ""))

    def service_account_path(self) -> Optional[str]:
        for candidate in (
            os.environ.get("AGENTPROBE_CREDENTIALS"),
            self._data.get("service_account"),
            SERVICE_ACCOUNT_PATH,
            os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"),
        ):
            if candidate and os.path.isfile(candidate):
                return candidate
        return None

    def refresh_token_path(self) -> Optional[str]:
        """First configstore that actually holds a refresh token.

        Existence is not enough: the firebase CLI creates a configstore the
        moment it runs, so a machine where someone only ever used
        FIREBASE_TOKEN has an empty one. Picking it by filename alone shadows a
        working credential further down the list.
        """
        candidates = [self._data.get("firebase_tools_token"), FIREBASE_TOOLS_TOKEN]
        candidates.extend(FIREBASE_TOOLS_FALLBACKS)
        for candidate in candidates:
            if not candidate or not os.path.isfile(candidate):
                continue
            try:
                with open(candidate, "r", encoding="utf-8") as fh:
                    store = json.load(fh)
            except (ValueError, OSError):
                continue
            if (store.get("tokens") or {}).get("refresh_token"):
                return candidate
        return None

    def describe(self) -> Dict[str, Any]:
        sa = self.service_account_path()
        rt = self.refresh_token_path()
        return {
            "config_file": CONFIG_PATH if os.path.isfile(CONFIG_PATH) else None,
            "project_id": self.project_id,
            "user_email": self.user_email or "(unset)",
            "enabled": self.enabled,
            "state_dir": self.state_dir,
            "content_root": self.content_root,
            "credential": "service-account" if sa else ("refresh-token" if rt else None),
            "credential_path": sa or rt,
            "supabase_url": self.supabase_url or None,
            "supabase_key": bool(self.supabase_key()),
        }


def _env_file(path: str) -> Dict[str, str]:
    """KEY=VALUE lines. An unreadable file is empty, not an error: on a shared box
    most accounts are not meant to read it."""
    out: Dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                out[key.strip()] = value.strip().strip("'\"")
    except OSError:
        pass
    return out
