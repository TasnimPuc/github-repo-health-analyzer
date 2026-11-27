import json
from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from repohealth import cli, github, metrics, report, score

NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)
iso = lambda d: (NOW - timedelta(days=d)).isoformat().replace("+00:00", "Z")


class Resp:
    def __init__(self, js=None, code=200, headers=None):
        self.js, self.status_code, self.headers = js, code, headers or {}
    def json(self):
        return self.js
    def raise_for_status(self):
        if self.status_code >= 400:
            raise github.requests.HTTPError(str(self.status_code))


def commit(login, d):
    return {"author": {"login": login} if login else None,
            "commit": {"author": {"email": f"{login or 'anon'}@x.org"}, "committer": {"date": iso(d)}}}


class FakeGH:
    def __init__(self, ratelimit_first=False):
        self.log, self.rl = [], ratelimit_first

    def get(self, url, params=None, headers=None, timeout=None):
        self.log.append((url, dict(params or {}), headers))
        if self.rl:
            self.rl = False
            return Resp({}, 403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(NOW.timestamp()))})
        path = url.replace(github.API, "")
        p = params or {}
        R = "/repos/acme/widget"
        if path == "/repos/acme/nope":
            return Resp({"message": "Not Found"}, 404)
        if path == R:
            return Resp({"full_name": "acme/widget", "html_url": "https://github.com/acme/widget", "default_branch": "main",
                         "description": "Widgets", "topics": ["widgets"], "archived": False, "language": "Python",
                         "license": {"spdx_id": "MIT"}, "stargazers_count": 1234, "forks_count": 56,
                         "pushed_at": iso(3), "created_at": iso(900)})
        if path == R + "/commits":
            page1 = [commit("alice", d) for d in range(1, 41)] + [commit("dependabot[bot]", 2)]
            return Resp(page1, headers={"Link": f'<{github.API}{R}/commits?page=2>; rel="next"'})
        if path == R + "/commits?page=2":
            return Resp([commit("bob", 100 + d) for d in range(30)] + [commit("carol", 200)])
        if path == R + "/community/profile":
            return Resp({"health_percentage": 71, "files": {"readme": {"url": "x"}, "license": {"key": "mit"},
                         "contributing": None, "code_of_conduct": None, "issue_template": {"url": "x"},
                         "pull_request_template": None}})
        if path in (R + "/contents/.github/SECURITY.md", R + "/contents/.github/dependabot.yml"):
            return Resp({"type": "file"})
        if path.startswith(R + "/contents/"):
            return Resp({"message": "Not Found"}, 404)
        if path == "/search/issues":
            q = p["q"]
            if "sort" in p and "is:pr" in q:
                return Resp({"total_count": 3, "items": [
                    {"created_at": iso(10), "pull_request": {"merged_at": iso(8)}},
                    {"created_at": iso(20), "pull_request": {"merged_at": iso(16)}},
                    {"created_at": iso(30), "pull_request": {"merged_at": iso(29)}}]})
            if "sort" in p:
                return Resp({"total_count": 2, "items": [{"created_at": iso(40), "closed_at": iso(30)},
                                                         {"created_at": iso(15), "closed_at": iso(5)}]})
            n = {"is:issue is:open updated": 30, "is:issue is:open": 40, "is:pr is:open": 4, "created:": 25,
                 "is:issue is:closed": 6, "is:pr is:merged": 12}
            for k, v in n.items():
                if all(t in q for t in k.split()):
                    return Resp({"total_count": v})
            raise AssertionError(q)
        if path == R + "/actions/workflows":
            return Resp({"total_count": 2})
        if path == R + "/actions/runs":
            assert p["branch"] == "main"
            return Resp({"workflow_runs": [{"conclusion": c} for c in ["success"] * 8 + ["failure", "cancelled"]]})
        if path == R + "/releases":
            return Resp([{"published_at": iso(20)}, {"published_at": iso(80)}, {"draft": True, "created_at": iso(1)},
                         {"published_at": iso(200)}])
        raise AssertionError(f"unexpected {path} {p}")


def gh(**kw):
    return github.GitHub(token="T", session=FakeGH(**kw))


def test_bus_factor():
    assert metrics.bus_factor(Counter()) == 0
    assert metrics.bus_factor(Counter(a=60, b=30, c=10)) == 1
    assert metrics.bus_factor(Counter(a=40, b=35, c=25)) == 2


def test_collect_paging_bots_and_signals():
    g = gh()
    m = metrics.collect(g, "acme/widget", now=NOW)
    assert m["commits_year"] == 72 and m["commits_window"] == 41          # bot commit counted as commit, not author
    assert m["authors_year"] == 3 and m["authors_window"] == 1 and m["bus_factor"] == 1
    assert m["community"]["security_policy"] and m["dependency_bot"] == ".github/dependabot.yml"
    assert not m["community"]["contributing"]
    assert m["median_issue_close_days"] == 10 and m["median_pr_merge_days"] == 2
    assert m["ci_success_rate"] == round(8 / 9, 3) and m["workflows"] == 2
    assert m["releases"] == 3 and m["median_release_gap_days"] == 90
    assert m["days_since_push"] == 3
    assert all(h["Authorization"] == "Bearer T" for _, _, h in g.s.log)


def test_rate_limit_wait(monkeypatch):
    slept = []
    monkeypatch.setattr(github.time, "sleep", slept.append)
    monkeypatch.setattr(github.time, "time", lambda: NOW.timestamp())
    m = metrics.collect(gh(ratelimit_first=True), "acme/widget", now=NOW)
    assert slept == [2] and m["repo"] == "acme/widget"


def test_rate_limit_too_long(monkeypatch):
    g = github.GitHub(token="", session=FakeGH(ratelimit_first=True), max_wait=0)
    monkeypatch.setattr(github.time, "time", lambda: NOW.timestamp() - 100)
    with pytest.raises(github.RateLimited):
        g.get("/repos/acme/widget")


def test_score_and_findings():
    m = metrics.collect(gh(), "acme/widget", now=NOW)
    s = score.score(m)
    assert 0 <= s["score"] <= 100 and s["grade"] in "ABCDF"
    assert set(s["parts"]) == set(score.WEIGHTS)
    texts = " ".join(f["text"] for f in s["findings"])
    assert "Missing contributing" in texts and "Bus factor 1" in texts
    assert s["parts"]["community"]["score"] == pytest.approx(14)   # readme4 licence4 issue-tpl2 security2 description1 topics1
    archived = score.score(dict(m, archived=True))
    assert archived["score"] <= 20 and archived["findings"][0]["text"].startswith("Repository is archived")


def test_score_edges():
    empty = {"window_days": 90, "community": {}, "commits_window": 0, "days_since_push": 900, "bus_factor": 0}
    s = score.score(empty)
    assert s["grade"] == "F" and s["parts"]["responsiveness"]["score"] == 10      # no traffic -> neutral
    assert score.lin(None, 1, 2) == 0 and score.lin(5, 7, 120) == 1 and score.lin(200, 7, 120) == 0


def test_report_outputs():
    m = metrics.collect(gh(), "acme/widget", now=NOW)
    s = score.score(m)
    md = report.markdown(m, s)
    assert "# Repo health: [acme/widget]" in md and "img.shields.io/badge/health-" in md and "| Bus factor |" in md
    b = report.badge(s)
    assert b["schemaVersion"] == 1 and b["message"].startswith(str(s["score"]))
    cmp_ = report.compare([(m, s), (dict(m, repo="acme/other"), dict(s, score=10))])
    assert cmp_.index("acme/widget") < cmp_.index("acme/other")


def test_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "GitHub", lambda token=None: gh())
    monkeypatch.setattr(metrics, "datetime", type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: NOW)}))
    out, summ = tmp_path / "out.txt", tmp_path / "sum.md"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out)); monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summ))
    rc = cli.main(["https://github.com/acme/widget.git", "--md", str(tmp_path / "r.md"), "--json", str(tmp_path / "r.json"),
                   "--badge", str(tmp_path / "b.json"), "--fail-under", "101"])
    assert rc == 1
    assert json.loads((tmp_path / "r.json").read_text())["metrics"]["repo"] == "acme/widget"
    assert "score=" in out.read_text() and "Repo health" in summ.read_text()
    assert cli.main(["acme/nope"]) == 2
    assert cli.slug("acme/widget") == "acme/widget"
    with pytest.raises(Exception):
        cli.slug("not a repo")
