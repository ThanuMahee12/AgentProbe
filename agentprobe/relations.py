"""Supabase client for the relational half: people, refs, tasks, tags, links.

Documents stay in Firestore; this holds what connects them. The schema is in
supabase/migrations/.

Spoken over PostgREST with `requests`, for the same reason store.py avoids
google-cloud-firestore: supabase-py would drag in httpx and a dozen packages
for what is a handful of HTTP calls.

Every table has row level security on and no policies, so only the service key
reaches anything. A publishable key gets HTTP 200 and an empty list rather than
an error, which is why `ping` hits an endpoint that refuses it outright.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import requests

from .config import Config

TIMEOUT = 30


class RelationsError(RuntimeError):
    pass


class Relations:
    def __init__(self, config: Optional[Config] = None) -> None:
        config = config or Config.load()
        self.url = config.supabase_url
        self.key = config.supabase_key()
        if not self.url:
            raise RelationsError("no supabase_url in config.json")
        if not self.key:
            raise RelationsError("no SUPABASE_SERVICE_KEY readable by this account")
        self.timeout = TIMEOUT
        self._session = requests.Session()
        self._session.headers.update({
            "apikey": self.key,
            "Authorization": "Bearer %s" % self.key,
        })

    def _check(self, resp: requests.Response) -> requests.Response:
        if resp.status_code >= 400:
            # PostgREST errors are JSON with a message; never echo request headers.
            raise RelationsError("HTTP %d: %s" % (resp.status_code, resp.text[:300]))
        return resp

    def ping(self) -> None:
        """Raises unless the key is a secret key for this project."""
        self._check(self._session.get(
            "%s/auth/v1/admin/users" % self.url,
            params={"per_page": 1}, timeout=self.timeout,
        ))

    def select(self, table: str, params: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
        """`params` is PostgREST filter syntax, e.g. {"status": "eq.todo", "limit": "10"}."""
        return self._check(self._session.get(
            "%s/rest/v1/%s" % (self.url, table),
            params=params or {}, timeout=self.timeout,
        )).json()

    def insert(self, table: str, rows: Sequence[Dict[str, Any]],
               on_conflict: Optional[str] = None) -> List[Dict[str, Any]]:
        """With `on_conflict`, a row that hits that unique key is merged, not
        duplicated - which is what keeps a replayed write idempotent."""
        headers = {"Prefer": "return=representation"}
        params = {}
        if on_conflict:
            headers["Prefer"] += ",resolution=merge-duplicates"
            params["on_conflict"] = on_conflict
        return self._check(self._session.post(
            "%s/rest/v1/%s" % (self.url, table),
            json=list(rows), params=params, headers=headers, timeout=self.timeout,
        )).json()

    def delete(self, table: str, match: Dict[str, str]) -> None:
        if not match:
            # An empty filter deletes every row.
            raise RelationsError("delete needs a filter")
        self._check(self._session.delete(
            "%s/rest/v1/%s" % (self.url, table), params=match, timeout=self.timeout,
        ))

    def update(self, table: str, match: Dict[str, str],
               fields: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not match:
            # An empty filter is an update of every row.
            raise RelationsError("update needs a filter")
        return self._check(self._session.patch(
            "%s/rest/v1/%s" % (self.url, table),
            json=fields, params=match,
            headers={"Prefer": "return=representation"}, timeout=self.timeout,
        )).json()
