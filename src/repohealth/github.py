"""Minimal GitHub REST client: auth, Link-header paging, rate-limit waits, 404 -> None."""
from __future__ import annotations

import os, re, sys, time

import requests

API = "https://api.github.com"


class RateLimited(RuntimeError):
    pass


class GitHub:
    def __init__(self, token: str | None = None, session=None, max_wait: int = 900, base: str = API):
        self.token = token if token is not None else (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "")
        self.s = session or requests.Session()
        self.max_wait, self.base, self.calls = max_wait, base.rstrip("/"), 0
        self.headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                        "User-Agent": "repohealth"}
        if self.token:
            self.headers["Authorization"] = f"Bearer {self.token}"

    def _req(self, url: str, params: dict | None = None):
        for attempt in range(4):
            r = self.s.get(url, params=params, headers=self.headers, timeout=30)
            self.calls += 1
            h = {k.lower(): v for k, v in r.headers.items()}
            if r.status_code in (403, 429) and (h.get("x-ratelimit-remaining") == "0" or "retry-after" in h):
                wait = int(h["retry-after"]) if "retry-after" in h else \
                    max(1, int(h.get("x-ratelimit-reset", time.time())) - int(time.time()) + 2)
                if wait > self.max_wait:
                    raise RateLimited(f"GitHub rate limit; resets in {wait}s (set GITHUB_TOKEN for 5000 req/h)")
                print(f"rate limited, sleeping {wait}s", file=sys.stderr)
                time.sleep(wait)
                continue
            if r.status_code >= 500 and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            return r
        return r

    def get(self, path: str, **params):
        """JSON or None for 404/409 (409 = empty repository)."""
        r = self._req(f"{self.base}{path}", params or None)
        if r.status_code in (404, 409):
            return None
        r.raise_for_status()
        return r.json()

    def paged(self, path: str, limit: int = 1000, **params) -> list:
        params.setdefault("per_page", 100)
        url, out, first = f"{self.base}{path}", [], True
        while url and len(out) < limit:
            r = self._req(url, params if first else None)
            first = False
            if r.status_code in (404, 409):
                break
            r.raise_for_status()
            js = r.json()
            out += js if isinstance(js, list) else js.get("items", js.get("workflow_runs", []))
            link = {k.lower(): v for k, v in r.headers.items()}.get("link", "")
            m = re.search(r'<([^>]+)>;\s*rel="next"', link)
            url = m.group(1) if m else None
        return out[:limit]

    def search_count(self, q: str) -> int | None:
        js = self.get("/search/issues", q=q, per_page=1)
        return None if js is None else int(js.get("total_count", 0))
