#!/usr/bin/env python3
"""enrich.py - optional, read-only platform enrichment (gh / glab / az).

Called by collect.py when `enrich.enabled` is true. Writes raw/enrich.json with the raw
items (PRs, reviews, issues, repo visibility); build_dataset.py aggregates them.
Every call is validated by common.validate_cli_args (GraphQL queries only, GETs only).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

GH_CONTRIB = """query($login:String!,$from:DateTime!,$to:DateTime!,$prCursor:String,$rvCursor:String,$isCursor:String){
 rateLimit{cost remaining}
 user(login:$login){contributionsCollection(from:$from,to:$to){
  totalCommitContributions totalPullRequestContributions totalPullRequestReviewContributions
  totalIssueContributions restrictedContributionsCount
  pullRequestContributions(first:100,after:$prCursor){pageInfo{hasNextPage endCursor}
   nodes{pullRequest{createdAt mergedAt state repository{nameWithOwner isPrivate}}}}
  pullRequestReviewContributions(first:100,after:$rvCursor){pageInfo{hasNextPage endCursor}
   nodes{occurredAt pullRequestReview{state} repository{nameWithOwner isPrivate}}}
  issueContributions(first:100,after:$isCursor){pageInfo{hasNextPage endCursor}
   nodes{issue{createdAt closedAt state repository{nameWithOwner isPrivate}}}}
 }}}"""
SAFE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _year_chunks(start: str, end: str):
    s = dt.date.fromisoformat(start)
    e = dt.date.fromisoformat(end)
    while s <= e:
        nxt = min(e, s + dt.timedelta(days=364))  # contributionsCollection spans at most one year
        yield s.isoformat() + "T00:00:00Z", nxt.isoformat() + "T23:59:59Z"
        s = nxt + dt.timedelta(days=1)


def github(runner: C.Runner, period, checkouts, warnings):
    rc, user, err = runner.cli_json("gh", ["api", "user"], "enrich:github")
    if rc != 0 or not isinstance(user, dict):
        return {"available": False, "reason": "gh not authenticated"}
    login = user.get("login")
    res = {"available": True, "login": login, "totals": [], "prs": [], "reviews": [], "issues": [], "visibility": {}}
    for frm, to in _year_chunks(period["start"], period["end"]):
        cursors = {"prCursor": None, "rvCursor": None, "isCursor": None}
        done = {"prCursor": False, "rvCursor": False, "isCursor": False}
        first = True
        while first or not all(done.values()):
            argv = ["api", "graphql", "-f", "query=" + GH_CONTRIB, "-f", f"login={login}", "-f", f"from={frm}", "-f", f"to={to}"]
            for k, v in cursors.items():
                if v:
                    argv += ["-f", f"{k}={v}"]
            rc, data, err = runner.cli_json("gh", argv, "enrich:github")
            if rc != 0 or not isinstance(data, dict) or not data.get("data"):
                warnings.append(f"github enrichment failed: {err.strip()[:200]}")
                return res | {"available": False, "reason": "graphql error"}
            cc = data["data"]["user"]["contributionsCollection"]
            if first:
                res["totals"].append({k: cc[k] for k in ("totalCommitContributions", "totalPullRequestContributions",
                                                          "totalPullRequestReviewContributions", "totalIssueContributions",
                                                          "restrictedContributionsCount")})
            for key, conn, bucket in (("prCursor", "pullRequestContributions", "prs"),
                                      ("rvCursor", "pullRequestReviewContributions", "reviews"),
                                      ("isCursor", "issueContributions", "issues")):
                if done[key] and not first:
                    continue
                page = cc[conn]
                res[bucket].extend(page["nodes"])
                if page["pageInfo"]["hasNextPage"]:
                    cursors[key] = page["pageInfo"]["endCursor"]
                else:
                    done[key] = True
                    cursors[key] = None
            first = False
            if all(done.values()):
                break
    # repo visibility (aliased batch query)
    gh_repos = sorted({(c["owner"], c["name"]) for c in checkouts if c["platform"] == "github" and c.get("owner")})
    gh_repos = [(o, n) for o, n in gh_repos if SAFE.match(o) and SAFE.match(n)]
    for i in range(0, len(gh_repos), 50):
        batch = gh_repos[i:i + 50]
        q = "query{" + " ".join(f'r{j}: repository(owner:"{o}",name:"{n}"){{nameWithOwner isPrivate}}' for j, (o, n) in enumerate(batch)) + "}"
        rc, data, _ = runner.cli_json("gh", ["api", "graphql", "-f", "query=" + q], "enrich:github-visibility")
        if isinstance(data, dict) and data.get("data"):
            for j, (o, n) in enumerate(batch):
                node = data["data"].get(f"r{j}")
                if node:
                    res["visibility"][f"{o}/{n}".lower()] = "private" if node["isPrivate"] else "public"
    return res


def _multi_json(text):
    if not isinstance(text, str):
        return text if isinstance(text, list) else []
    dec, i, out = json.JSONDecoder(), 0, []
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break
        obj, i = dec.raw_decode(text, i)
        out.extend(obj if isinstance(obj, list) else [obj])
    return out


def gitlab(runner: C.Runner, period, warnings):
    rc, user, _ = runner.cli_json("glab", ["api", "user"], "enrich:gitlab")
    if rc != 0 or not isinstance(user, dict):
        return {"available": False, "reason": "glab not authenticated"}
    u = user.get("username")
    a, b = period["start"] + "T00:00:00Z", period["end"] + "T23:59:59Z"
    def get(path):
        rc, data, err = runner.cli_json("glab", ["api", path, "--paginate"], "enrich:gitlab")
        if rc != 0:
            warnings.append(f"gitlab enrichment: {err.strip()[:200]}")
        return _multi_json(data)
    mrs = get(f"merge_requests?scope=created_by_me&state=all&created_after={a}&created_before={b}&per_page=100")
    rv = get(f"merge_requests?scope=all&reviewer_username={u}&state=all&updated_after={a}&per_page=100")
    iss = get(f"issues?scope=created_by_me&created_after={a}&created_before={b}&per_page=100")
    slim = lambda m: {"createdAt": m.get("created_at"), "mergedAt": m.get("merged_at"), "state": m.get("state")}
    return {"available": True, "login": u, "prs": [slim(m) for m in mrs],
            "reviews": [{"occurredAt": m.get("updated_at")} for m in rv],
            "issues": [{"createdAt": i.get("created_at")} for i in iss], "visibility": {}}


def azure(runner: C.Runner, period, checkouts, warnings):
    rc, acct, _ = runner.cli_json("az", ["account", "show"], "enrich:azure")
    if rc != 0 or not isinstance(acct, dict):
        return {"available": False, "reason": "az not logged in"}
    me = (acct.get("user") or {}).get("name")
    projects = sorted({(c["owner"].split("/")[0], c["owner"].split("/")[-1]) for c in checkouts
                       if c["platform"] == "azure" and c.get("owner") and "/" in c["owner"]})
    prs, reviews = [], []
    for org, proj in projects:
        base = ["repos", "pr", "list", "--org", f"https://dev.azure.com/{org}", "--project", proj, "--status", "all", "--top", "1000", "-o", "json"]
        _, created, _ = runner.cli_json("az", base + ["--creator", me], "enrich:azure")
        _, rev, _ = runner.cli_json("az", base + ["--reviewer", me], "enrich:azure")
        for p in created or []:
            if period["start"] <= (p.get("creationDate") or "")[:10] <= period["end"]:
                prs.append({"createdAt": p.get("creationDate"),
                            "mergedAt": p.get("closedDate") if p.get("status") == "completed" else None, "state": p.get("status")})
        for p in rev or []:
            if period["start"] <= (p.get("creationDate") or "")[:10] <= period["end"]:
                reviews.append({"occurredAt": p.get("creationDate")})
    return {"available": True, "login": me, "prs": prs, "reviews": reviews, "issues": [], "visibility": {}}


def run(cfg, manifest, runner: C.Runner, raw: Path, warnings) -> str:
    plats = {c["platform"] for c in manifest["checkouts"]}
    wanted = set(cfg["enrich"].get("platforms") or [])
    out = {}
    if "github" in plats and "github" in wanted:
        out["github"] = github(runner, cfg["period"], manifest["checkouts"], warnings)
    if "gitlab" in plats and "gitlab" in wanted:
        out["gitlab"] = gitlab(runner, cfg["period"], warnings)
    if "azure" in plats and "azure" in wanted:
        out["azure"] = azure(runner, cfg["period"], manifest["checkouts"], warnings)
    C.write_json(raw / "enrich.json", out)
    return "enrich.json"
