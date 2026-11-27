"""Turn raw signals into a 0-100 health score with per-area breakdown and actionable findings."""
from __future__ import annotations

import math

WEIGHTS = {"activity": 25, "community": 20, "responsiveness": 20, "ci": 15, "releases": 10, "bus_factor": 10}
COMMUNITY_ITEMS = {  # item -> points out of 20
    "readme": 4, "license": 4, "contributing": 3, "code_of_conduct": 2, "issue_template": 2,
    "pull_request_template": 1, "security_policy": 2, "description": 1, "topics": 1,
}


def lin(x: float | None, good: float, bad: float) -> float:
    """1 at `good`, 0 at `bad`, linear between (works for either direction)."""
    if x is None:
        return 0.0
    t = (x - bad) / (good - bad)
    return max(0.0, min(1.0, t))


def score(m: dict) -> dict:
    parts, find = {}, []

    # activity: recency of last push + commit volume in window (log scale, 30 commits = full)
    rec = lin(m.get("days_since_push"), 14, 365)
    vol = min(1.0, math.log1p(m.get("commits_window", 0)) / math.log1p(30))
    parts["activity"] = 0.5 * rec + 0.5 * vol
    if (m.get("days_since_push") or 0) > 180:
        find.append(("high", f"No push for {m['days_since_push']:.0f} days."))
    if m.get("commits_window", 0) == 0:
        find.append(("medium", f"No commits on the default branch in the last {m['window_days']} days."))

    # community files
    c = dict(m.get("community") or {})
    c["description"], c["topics"] = bool(m.get("description")), bool(m.get("topics"))
    got = sum(p for k, p in COMMUNITY_ITEMS.items() if c.get(k))
    parts["community"] = got / sum(COMMUNITY_ITEMS.values())
    missing = [k for k in COMMUNITY_ITEMS if not c.get(k)]
    for k in missing:
        sev = "high" if k in ("readme", "license") else "low"
        find.append((sev, f"Missing {k.replace('_', ' ')}."))

    # responsiveness: median close / merge time + stale share + backlog trend
    has_issues = (m.get("new_issues") or 0) + (m.get("closed_issues") or 0) + (m.get("open_issues") or 0) > 0
    has_prs = (m.get("merged_prs") or 0) + (m.get("open_prs") or 0) > 0
    sub = []
    if has_issues:
        sub.append(lin(m.get("median_issue_close_days"), 7, 120) if m.get("median_issue_close_days") is not None else 0.3)
        stale = (m.get("stale_issues") or 0) / max(1, m.get("open_issues") or 0)
        sub.append(1 - min(1.0, stale))
        if stale > 0.5 and (m.get("open_issues") or 0) >= 10:
            find.append(("medium", f"{stale:.0%} of open issues untouched for 180+ days - triage or close."))
        new, closed = m.get("new_issues") or 0, m.get("closed_issues") or 0
        if new >= 10 and closed < 0.5 * new:
            find.append(("medium", f"Backlog growing: {new} issues opened vs {closed} closed in {m['window_days']} days."))
    if has_prs:
        sub.append(lin(m.get("median_pr_merge_days"), 3, 60) if m.get("median_pr_merge_days") is not None else 0.3)
        if (m.get("median_pr_merge_days") or 0) > 30:
            find.append(("medium", f"PRs take a median {m['median_pr_merge_days']:.0f} days to merge."))
    parts["responsiveness"] = sum(sub) / len(sub) if sub else 0.5   # no tracker traffic -> neutral

    # CI & dependency hygiene
    ci = 0.0
    if m.get("workflows", 0) > 0:
        ci += 0.4
        sr = m.get("ci_success_rate")
        ci += 0.4 * (sr if sr is not None else 0.5)
        if sr is not None and sr < 0.7:
            find.append(("medium", f"CI success rate on default branch only {sr:.0%}."))
    else:
        find.append(("medium", "No GitHub Actions workflows (tests/lint on push)."))
    if m.get("dependency_bot"):
        ci += 0.2
    else:
        find.append(("low", "No Dependabot/Renovate config for dependency updates."))
    parts["ci"] = ci

    # releases
    if m.get("releases", 0):
        parts["releases"] = 0.4 + 0.6 * lin(m.get("days_since_release"), 90, 540)
    else:
        parts["releases"] = 0.0
        find.append(("low", "No GitHub releases - tag versions so users can pin."))

    # bus factor
    bf = m.get("bus_factor", 0)
    parts["bus_factor"] = {0: 0.0, 1: 0.2, 2: 0.6}.get(bf, 1.0)
    if bf <= 1 and m.get("commits_year", 0) >= 10:
        find.append(("medium", "Bus factor 1: one person made most commits this year."))

    total = sum(WEIGHTS[k] * v for k, v in parts.items())
    if m.get("archived"):
        total = min(total, 20)
        find.insert(0, ("high", "Repository is archived (read-only)."))
    order = {"high": 0, "medium": 1, "low": 2}
    find.sort(key=lambda f: order[f[0]])
    return {"score": round(total), "grade": grade(total),
            "parts": {k: {"score": round(v * WEIGHTS[k], 1), "max": WEIGHTS[k]} for k, v in parts.items()},
            "findings": [{"severity": s, "text": t} for s, t in find]}


def grade(x: float) -> str:
    return "A" if x >= 85 else "B" if x >= 70 else "C" if x >= 55 else "D" if x >= 40 else "F"


def color(x: float) -> str:
    return "brightgreen" if x >= 85 else "green" if x >= 70 else "yellow" if x >= 55 else "orange" if x >= 40 else "red"
