"""repohealth CLI.

    repohealth owner/repo                       # Markdown report to stdout
    repohealth owner/repo --json report.json --md report.md --badge badge.json --fail-under 60
    repohealth -f repos.txt --md compare.md     # many repos -> comparison table
"""
from __future__ import annotations

import argparse, json, os, re, sys
from pathlib import Path

from .github import GitHub, RateLimited, requests
from .metrics import collect
from .report import badge, compare, markdown
from .score import score

SLUG = re.compile(r"^(?:https?://github\.com/)?([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


def slug(s: str) -> str:
    m = SLUG.match(s.strip())
    if not m:
        raise argparse.ArgumentTypeError(f"not a repo: {s!r} (use owner/name or a github.com URL)")
    return m.group(1)


def analyze(gh: GitHub, repo: str, window: int = 90) -> tuple[dict, dict]:
    m = collect(gh, repo, window=window)
    return m, score(m)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="repohealth", description="GitHub repository health score")
    ap.add_argument("repos", nargs="*", type=slug, help="owner/name or https://github.com/owner/name")
    ap.add_argument("-f", "--file", help="text file with one repo per line (# comments allowed)")
    ap.add_argument("--window", type=int, default=90, help="activity window in days (default 90)")
    ap.add_argument("--md", help="write Markdown report here")
    ap.add_argument("--json", help="write raw metrics + score as JSON here")
    ap.add_argument("--badge", help="write shields.io endpoint JSON here (single repo)")
    ap.add_argument("--fail-under", type=int, default=None, help="exit 1 if any score is below this")
    ap.add_argument("--token", default=None, help="GitHub token (default: $GITHUB_TOKEN / $GH_TOKEN)")
    a = ap.parse_args(argv)

    repos = list(a.repos)
    if a.file:
        repos += [slug(l) for l in Path(a.file).read_text().splitlines() if l.strip() and not l.lstrip().startswith("#")]
    if not repos:
        ap.error("give at least one repo or -f FILE")
    gh = GitHub(a.token)
    if not gh.token:
        print("note: no token -> 60 requests/hour; set GITHUB_TOKEN for 5000/hour", file=sys.stderr)

    results, failed = [], []
    for r in dict.fromkeys(repos):
        try:
            results.append(analyze(gh, r, a.window))
            print(f"{r}: {results[-1][1]['score']}/100", file=sys.stderr)
        except (LookupError, RateLimited, requests.HTTPError) as e:
            failed.append(r); print(f"{r}: {e}", file=sys.stderr)
    if not results:
        return 2

    md = markdown(*results[0]) if len(results) == 1 else compare(results) + "\n" + "\n".join(markdown(m, s) for m, s in results)
    if a.md:
        Path(a.md).parent.mkdir(parents=True, exist_ok=True); Path(a.md).write_text(md, encoding="utf-8")
    else:
        print(md)
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        payload = [{"metrics": m, "health": s} for m, s in results]
        Path(a.json).write_text(json.dumps(payload[0] if len(payload) == 1 else payload, indent=2), encoding="utf-8")
    if a.badge:
        Path(a.badge).parent.mkdir(parents=True, exist_ok=True)
        Path(a.badge).write_text(json.dumps(badge(results[0][1])), encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md + "\n")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"score={min(s['score'] for _, s in results)}\ngrade={results[0][1]['grade']}\n")
    if failed:
        return 2
    if a.fail_under is not None and any(s["score"] < a.fail_under for _, s in results):
        print(f"score below --fail-under {a.fail_under}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
