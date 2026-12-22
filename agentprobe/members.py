"""Who can sign in to the AgentContext dashboard, and as what.

A member is a Firebase Auth account carrying two custom claims:

    app_role  admin | collaborator | guest - read by firestore.rules, by the
              Supabase policies and by the dashboard, so one value decides
              access everywhere
    role      always "authenticated" - Supabase maps this claim to its Postgres
              role, and a token without it runs as `anon`. It is Supabase's
              name, which is why ours is `app_role`.

Sign-up stays off in the Firebase console, so this is the only way an account
comes to exist. A new account has no password: `add` prints a password-setup
link for the admin to send, so no password passes through here or the chat.

Spoken over the Identity Toolkit REST API with the service account, for the
same dependency reasons as the rest of the package.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import requests

from .config import Config
from .store import AuthError, Credentials

ROLES = ("admin", "collaborator", "guest")
SCOPE = "https://www.googleapis.com/auth/cloud-platform"
API = "https://identitytoolkit.googleapis.com/v1"
TIMEOUT = 30


class MemberError(RuntimeError):
    pass


class Members:
    def __init__(self, config: Optional[Config] = None) -> None:
        self.config = config or Config.load()
        sa = self.config.service_account_path()
        if not sa:
            raise AuthError("managing members needs the service account at /etc/agentcontext/sa.json")
        token, _ = Credentials._from_service_account(sa, SCOPE)
        self.base = "%s/projects/%s" % (API, self.config.project_id)
        self.session = requests.Session()
        self.session.headers["Authorization"] = "Bearer " + token

    def _post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        resp = self.session.post(self.base + path, json=body, timeout=TIMEOUT)
        if resp.status_code != 200:
            msg = resp.text[:300]
            if "CONFIGURATION_NOT_FOUND" in msg:
                msg = ("Firebase Authentication is not enabled for %s - open Authentication "
                       "in the Firebase console and click Get started" % self.config.project_id)
            raise MemberError(msg)
        return resp.json()

    def find(self, email: str) -> Optional[Dict[str, Any]]:
        users = self._post("/accounts:lookup", {"email": [email]}).get("users") or []
        return users[0] if users else None

    def list(self) -> List[Dict[str, Any]]:
        out, token = [], ""
        while True:
            body: Dict[str, Any] = {"returnUserInfo": True, "limit": 500}
            if token:
                body["nextPageToken"] = token
            page = self._post("/accounts:query", body)
            out.extend(page.get("userInfo") or [])
            token = page.get("nextPageToken") or ""
            if not token:
                return out

    def set_role(self, email: str, role: str) -> Dict[str, Any]:
        """Create the account if needed, then set its claims. Returns
        {"email", "role", "created", "reset_link"}."""
        if role not in ROLES:
            raise MemberError("role must be one of %s" % ", ".join(ROLES))
        user = self.find(email)
        created = False
        if not user:
            user = self._post("/accounts", {"email": email, "emailVerified": False})
            created = True
        uid = user["localId"]

        claims = json.loads(user.get("customAttributes") or "{}")
        claims.update({"app_role": role, "role": "authenticated"})
        self._post("/accounts:update", {"localId": uid, "customAttributes": json.dumps(claims)})

        link = ""
        if created:
            # returnOobLink hands the link back instead of mailing it, so the
            # admin decides how it reaches the person.
            link = self._post("/accounts:sendOobCode", {
                "requestType": "PASSWORD_RESET", "email": email, "returnOobLink": True,
            }).get("oobLink", "")
        return {"email": email, "role": role, "created": created, "reset_link": link}

    def remove(self, email: str) -> bool:
        """Revoke access by clearing the role and disabling the account. Not a
        delete: who had access, and when, stays answerable."""
        user = self.find(email)
        if not user:
            return False
        claims = json.loads(user.get("customAttributes") or "{}")
        claims.pop("app_role", None)
        self._post("/accounts:update", {"localId": user["localId"], "disableUser": True,
                                        "customAttributes": json.dumps(claims)})
        return True


def role_of(user: Dict[str, Any]) -> str:
    try:
        return json.loads(user.get("customAttributes") or "{}").get("app_role", "")
    except ValueError:
        return ""
