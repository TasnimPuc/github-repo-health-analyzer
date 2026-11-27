# github-repo-health-analyzer

`repohealth` scores the health of any GitHub repository from 0 to 100 using the GitHub REST API. It reports activity, community files, issue/PR responsiveness, CI, releases and bus factor, together with a list of concrete things to fix.

You can use it three ways: as a **CLI**, as a **GitHub Action** (job summary, badge, fail-under gate), or as a **library**.

```
$ repohealth acme/widget          # illustrative output
# Repo health: acme/widget
Score 80/100 · grade B
| Activity | 25/25 | ██████████ |
| Community files | 14/20 | ███████░░░ |
| Bus factor | 2/10 | ██░░░░░░░░ |
...
- 🟠 Backlog growing: 25 issues opened vs 6 closed in 90 days.
- 🟡 Missing contributing.
```

## Install
```bash
pip install git+https://github.com/<your-user>/github-repo-health-analyzer
export GITHUB_TOKEN=ghp_...     # optional, but 60 → 5000 requests/hour
```

## CLI
```bash
repohealth owner/repo                                   # Markdown to stdout
repohealth https://github.com/owner/repo --md r.md --json r.json --badge badge.json
repohealth -f examples/repos.txt --md compare.md        # comparison table for many repos
repohealth owner/repo --fail-under 60                   # exit 1 if score < 60 (CI gate)
python -m repohealth owner/repo --window 30
```
Exit codes: `0` ok, `1` score below `--fail-under`, `2` repo not found or rate limit too long.

## GitHub Action
```yaml
- uses: <your-user>/github-repo-health-analyzer@main
  with:
    repos: ""            # default: this repo; or "owner/a owner/b"
    fail-under: "50"     # optional gate
    output-dir: repo-health
```
- **Outputs:** `score` and `grade`.
- **Results:** the report is written to the job summary. `report.md`, `report.json` and `badge.json` go to `output-dir`.
- **Weekly example:** `examples/repo-health.yml` commits the badge JSON, so you can use a live README badge:
  `![repo health](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/<owner>/<repo>/main/.github/health/badge.json)`

## Score (100 points)
| Area | Pts | Signals |
|---|---:|---|
| Activity | 25 | Days since last push (≤14 days full, ≥365 days zero); commits on the default branch in the window (log scale, 30 = full) |
| Community files | 20 | README 4, licence 4, CONTRIBUTING 3, code of conduct 2, issue template 2, security policy 2, PR template 1, description 1, topics 1 |
| Responsiveness | 20 | Median days to close an issue (7 → 120) and to merge a PR (3 → 60), share of stale (>180 day) open issues; neutral if there is no tracker traffic |
| CI & deps | 15 | Has Actions workflows, success rate of the last 50 default-branch runs, Dependabot/Renovate config |
| Releases | 10 | Has releases; recency of the last one (≤90 days full, ≥540 days lowest) |
| Bus factor | 10 | Fewest committers making 50% of the last year's commits (1 → 2 pts, 2 → 6, ≥3 → 10); bots excluded |

Grades: A ≥ 85, B ≥ 70, C ≥ 55, D ≥ 40, otherwise F. Archived repos are capped at 20.

Each repo costs about 20 requests, 7 of them to the search API (limit 30/min with a token). Rate limits are waited out automatically, up to 15 minutes.

## Library
```python
from repohealth.github import GitHub
from repohealth.metrics import collect
from repohealth.score import score
m = collect(GitHub(), "psf/requests"); print(score(m)["score"])
```

## Development
```bash
pip install -e ".[test]" && python -m pytest -q      # API fully mocked, no network
```
Move `ci.yml` to `.github/workflows/`. It runs the tests on Python 3.10 and 3.12, then runs the action on this repo.

## Licence
MIT
