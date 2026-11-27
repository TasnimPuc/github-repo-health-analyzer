"""Collect raw repository signals from the GitHub REST API (~20 requests per repo)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import median

from .github import GitHub


def ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def days(a: datetime | None, b: datetime) -> float | None:
    return None if a is None else round((b - a).total_seconds() / 86400, 2)


def bus_factor(counts: Counter, share: float = 0.5) -> int:
    """Fewest authors who together made >= `share` of the commits."""
    total, acc = sum(counts.values()), 0
    if not total:
        return 0
    for i, (_, c) in enumerate(counts.most_common(), 1):
        acc += c
        if acc >= share * total:
            return i
    return len(counts)


def _author(c: dict) -> str | None:
    a = c.get("author") or {}
    login = a.get("login")
    if login:
        return None if login.endswith("[bot]") else login.lower()
    em = ((c.get("commit") or {}).get("author") or {}).get("email") or ""
    return None if "[bot]" in em else (em.lower() or None)


def _exists(gh: GitHub, repo: str, paths: list[str]) -> str | None:
    for p in paths:
        if gh.get(f"/repos/{repo}/contents/{p}") is not None:
            return p
    return None


def collect(gh: GitHub, repo: str, now: datetime | None = None, window: int = 90) -> dict:
    now = now or datetime.now(timezone.utc)
    meta = gh.get(f"/repos/{repo}")
    if meta is None:
        raise LookupError(f"repository not found or not accessible: {repo}")
    repo = meta["full_name"]
    since = now - timedelta(days=window)
    d_since, d_180 = since.date().isoformat(), (now - timedelta(days=180)).date().isoformat()

    # --- activity & contributors (last 365 days of commits on the default branch)
    commits = gh.paged(f"/repos/{repo}/commits", limit=1000, since=(now - timedelta(days=365)).isoformat())
    authors_y, authors_w, n_w = Counter(), Counter(), 0
    for c in commits:
        a, t = _author(c), ts(((c.get("commit") or {}).get("committer") or {}).get("date"))
        if a:
            authors_y[a] += 1
        if t and t >= since:
            n_w += 1
            if a:
                authors_w[a] += 1

    # --- community files
    prof = gh.get(f"/repos/{repo}/community/profile") or {}
    files = prof.get("files") or {}
    has = {k: bool(files.get(k)) for k in ["readme", "license", "contributing", "code_of_conduct",
                                           "issue_template", "pull_request_template"]}
    has["security_policy"] = _exists(gh, repo, ["SECURITY.md", ".github/SECURITY.md", "docs/SECURITY.md"]) is not None
    dep = _exists(gh, repo, [".github/dependabot.yml", ".github/dependabot.yaml", "renovate.json", ".github/renovate.json"])

    # --- issues & PRs (search API)
    q = f"repo:{repo}"
    cnt = {
        "open_issues": gh.search_count(f"{q} is:issue is:open"),
        "open_prs": gh.search_count(f"{q} is:pr is:open"),
        "stale_issues": gh.search_count(f"{q} is:issue is:open updated:<{d_180}"),
        "new_issues": gh.search_count(f"{q} is:issue created:>={d_since}"),
        "closed_issues": gh.search_count(f"{q} is:issue is:closed closed:>={d_since}"),
        "merged_prs": gh.search_count(f"{q} is:pr is:merged merged:>={d_since}"),
    }
    closed = gh.paged("/search/issues", limit=100, q=f"{q} is:issue is:closed reason:completed closed:>={d_180}",
                      sort="updated", order="desc")
    merged = gh.paged("/search/issues", limit=100, q=f"{q} is:pr is:merged merged:>={d_180}", sort="updated", order="desc")
    close_days = [days(ts(i["created_at"]), ts(i["closed_at"])) for i in closed if i.get("closed_at")]
    merge_days = [days(ts(p["created_at"]), ts((p.get("pull_request") or {}).get("merged_at") or p.get("closed_at")))
                  for p in merged]

    # --- CI
    wf = gh.get(f"/repos/{repo}/actions/workflows", per_page=100) or {}
    runs = gh.paged(f"/repos/{repo}/actions/runs", limit=50, branch=meta.get("default_branch"), status="completed")
    concl = Counter(r.get("conclusion") for r in runs)
    decided = concl["success"] + concl["failure"] + concl["timed_out"]

    # --- releases
    rel = [r for r in gh.paged(f"/repos/{repo}/releases", limit=100) if not r.get("draft")]
    rdates = sorted((ts(r.get("published_at") or r.get("created_at")) for r in rel), reverse=True)
    gaps = [(a - b).days for a, b in zip(rdates, rdates[1:])]

    return {
        "repo": repo, "url": meta.get("html_url"), "generated": now.strftime("%Y-%m-%dT%H:%MZ"), "window_days": window,
        "description": meta.get("description"), "topics": meta.get("topics") or [], "archived": meta.get("archived", False),
        "fork": meta.get("fork", False), "language": meta.get("language"),
        "license": (meta.get("license") or {}).get("spdx_id"),
        "stars": meta.get("stargazers_count", 0), "forks": meta.get("forks_count", 0),
        "created": meta.get("created_at"), "pushed": meta.get("pushed_at"),
        "days_since_push": days(ts(meta.get("pushed_at")), now),
        "commits_window": n_w, "commits_year": len(commits), "commits_capped": len(commits) >= 1000,
        "authors_window": len(authors_w), "authors_year": len(authors_y),
        "bus_factor": bus_factor(authors_y), "top_authors": authors_y.most_common(5),
        "community": has, "community_health_pct": prof.get("health_percentage"), "dependency_bot": dep,
        **cnt,
        "median_issue_close_days": round(median(close_days), 1) if close_days else None,
        "median_pr_merge_days": round(median(merge_days), 1) if merge_days else None,
        "workflows": wf.get("total_count", 0), "ci_runs": len(runs),
        "ci_success_rate": round(concl["success"] / decided, 3) if decided else None,
        "releases": len(rel), "last_release": rdates[0].date().isoformat() if rdates else None,
        "days_since_release": days(rdates[0], now) if rdates else None,
        "median_release_gap_days": median(gaps) if gaps else None,
        "api_calls": gh.calls,
    }
