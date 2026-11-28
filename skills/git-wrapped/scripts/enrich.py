#!/usr/bin/env python3
"""enrich.py - optional, read-only platform enrichment (gh / glab / az).

Called by collect.py when `enrich.enabled` is true:
  - github_viewer / github_remote_commits / write_remote_checkouts: commits that GitHub
    attributes to the user in repos that are not cloned locally (or not up to date), written
    as synthetic raw logs with the same format as `git log`, so build_dataset.py treats them
    like any other checkout.
  - fetch_avatar: profile picture for the cards (raw/avatar.<ext>).
  - github_people: login and avatar of collaborators (raw/people.json, raw/avatars/).
  - run: PRs, reviews, issues, contribution totals and repo visibility -> raw/enrich.json.
Every call is validated by common.validate_cli_args (GraphQL queries only, GETs only).
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import re
import shutil
import sys
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

GH_VIEWER = "query{viewer{id login name avatarUrl(size:256)}}"
GH_CONTRIB = """query($login:String!,$from:DateTime!,$to:DateTime!,$prCursor:String,$rvCursor:String,$isCursor:String){
 rateLimit{cost remaining}
 user(login:$login){contributionsCollection(from:$from,to:$to){
  totalCommitContributions totalPullRequestContributions totalPullRequestReviewContributions
  totalIssueContributions totalRepositoryContributions restrictedContributionsCount
  contributionCalendar{totalContributions weeks{contributionDays{date contributionCount contributionLevel}}}
  pullRequestContributions(first:100,after:$prCursor){pageInfo{hasNextPage endCursor}
   nodes{pullRequest{number title createdAt mergedAt state repository{nameWithOwner isPrivate}}}}
  pullRequestReviewContributions(first:100,after:$rvCursor){pageInfo{hasNextPage endCursor}
   nodes{occurredAt pullRequestReview{state} repository{nameWithOwner isPrivate}}}
  issueContributions(first:100,after:$isCursor){pageInfo{hasNextPage endCursor}
   nodes{issue{createdAt closedAt state repository{nameWithOwner isPrivate}}}}
 }}}"""
GH_REPOS = """query($c:String){viewer{repositories(first:100,after:$c,
 affiliations:[OWNER,COLLABORATOR,ORGANIZATION_MEMBER],ownerAffiliations:[OWNER,COLLABORATOR,ORGANIZATION_MEMBER],
 orderBy:{field:PUSHED_AT,direction:DESC}){pageInfo{hasNextPage endCursor} nodes{nameWithOwner pushedAt}}}}"""
GH_CONTRIBUTED = """query{viewer{repositoriesContributedTo(first:100,contributionTypes:[COMMIT,PULL_REQUEST],
 includeUserRepositories:false){nodes{nameWithOwner pushedAt}}}}"""
HISTORY_FIELDS = ("pageInfo{hasNextPage endCursor} nodes{oid authoredDate committedDate message "
                  "parents(first:2){nodes{oid}} author{name email}}")
HISTORY_BATCH = 25
SAFE = re.compile(r"^[A-Za-z0-9_.-]+$")
TRAILER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*:\s+\S")
REMOTE_SOURCE = "github-api"
AVATAR_MAX_BYTES = 2 * 1024 * 1024
AVATAR_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
AVATAR_HOST = "https://avatars.githubusercontent.com/"
NOREPLY = re.compile(r"^(?:\d+\+)?([a-z0-9][a-z0-9-]*)@users\.noreply\.github\.com$")
SHA1 = re.compile(r"^[0-9a-f]{40}$")
PEOPLE_MAX = 40       # collaborators resolved, by commit count (the report shows 8 per list)
PEOPLE_BATCH = 40


def _year_chunks(start: str, end: str):
    s = dt.date.fromisoformat(start)
    e = dt.date.fromisoformat(end)
    while s <= e:
        nxt = min(e, s + dt.timedelta(days=364))  # contributionsCollection spans at most one year
        yield s.isoformat() + "T00:00:00Z", nxt.isoformat() + "T23:59:59Z"
        s = nxt + dt.timedelta(days=1)


def _graphql(runner: C.Runner, query: str, label: str, **variables):
    argv = ["api", "graphql", "-f", "query=" + query]
    for k, v in variables.items():
        if v is not None:
            argv += ["-f", f"{k}={v}"]
    rc, data, err = runner.cli_json("gh", argv, label)
    # gh exits non-zero when the response has `errors`, but partial `data` is still usable
    return (data.get("data") if isinstance(data, dict) else None), err


# ----------------------------------------------------------------------------- GitHub profile

def github_viewer(runner: C.Runner) -> dict | None:
    data, _ = _graphql(runner, GH_VIEWER, "enrich:github-viewer")
    v = (data or {}).get("viewer")
    return v if v and v.get("login") else None


# ----------------------------------------------------------------------------- remote commits

def _utc_bounds(period: dict) -> tuple[str, str]:
    """One-day margin on both sides: the exact filter (author's local date) is applied later."""
    s = dt.date.fromisoformat(period["start"]) - dt.timedelta(days=1)
    e = dt.date.fromisoformat(period["end"]) + dt.timedelta(days=1)
    return s.isoformat() + "T00:00:00Z", e.isoformat() + "T23:59:59Z"


def _active_repos(runner: C.Runner, since: str, warnings) -> list[str]:
    """owner/name of every repo the user can read that was pushed to after `since`."""
    found, cursor = set(), None
    while True:
        data, err = _graphql(runner, GH_REPOS, "remote:repos", c=cursor)
        conn = ((data or {}).get("viewer") or {}).get("repositories")
        if not conn:
            warnings.append(f"github remote commits: repository listing failed: {err.strip()[:200]}")
            break
        recent = [n for n in conn["nodes"] if (n.get("pushedAt") or "") >= since]
        found.update(n["nameWithOwner"] for n in recent)
        if len(recent) < len(conn["nodes"]) or not conn["pageInfo"]["hasNextPage"]:
            break  # ordered by push date: everything after this is older
        cursor = conn["pageInfo"]["endCursor"]
    data, _ = _graphql(runner, GH_CONTRIBUTED, "remote:contributed")
    for n in (((data or {}).get("viewer") or {}).get("repositoriesContributedTo") or {}).get("nodes") or []:
        if (n.get("pushedAt") or "") >= since:
            found.add(n["nameWithOwner"])
    return sorted(r for r in found if all(SAFE.match(p) for p in r.split("/")))


def _history_query(batch) -> str:
    parts = []
    for i, (repo, cursor) in enumerate(batch):
        owner, name = repo.split("/")
        after = f",after:{json.dumps(cursor)}" if cursor else ""
        parts.append(f"r{i}:repository(owner:{json.dumps(owner)},name:{json.dumps(name)}){{defaultBranchRef{{target{{"
                     f"...on Commit{{history(first:100{after},since:$since,until:$until,author:{{id:$id}}){{{HISTORY_FIELDS}}}}}}}}}}}")
    return "query($id:ID!,$since:GitTimestamp!,$until:GitTimestamp!){" + " ".join(parts) + "}"


def github_remote_commits(runner: C.Runner, viewer: dict, period: dict, excluded, warnings) -> dict:
    """Commits on the default branch that GitHub attributes to the user (any of their verified
    emails), in every repo they can read. `excluded(owner, name)` applies exclude.repos."""
    since, until = _utc_bounds(period)
    repos = [r for r in _active_repos(runner, since, warnings) if not excluded(*r.split("/"))]
    pending = [(r, None) for r in repos]
    commits = []
    while pending:
        batch, pending = pending[:HISTORY_BATCH], pending[HISTORY_BATCH:]
        data, err = _graphql(runner, _history_query(batch), "remote:history", id=viewer["id"], since=since, until=until)
        if data is None:
            warnings.append(f"github remote commits: history query failed: {err.strip()[:200]}")
            continue
        for i, (repo, _) in enumerate(batch):
            hist = (((data.get(f"r{i}") or {}).get("defaultBranchRef") or {}).get("target") or {}).get("history")
            if not hist:
                continue
            for n in hist["nodes"]:
                commits.append({"repo": repo, "oid": n["oid"], "authored": n["authoredDate"], "committed": n["committedDate"],
                                "message": n["message"] or "", "parents": [p["oid"] for p in n["parents"]["nodes"]],
                                "name": (n.get("author") or {}).get("name") or viewer["login"],
                                "email": ((n.get("author") or {}).get("email") or "").lower()})
            if hist["pageInfo"]["hasNextPage"]:
                pending.append((repo, hist["pageInfo"]["endCursor"]))
    return {"repos": repos, "commits": commits}


def remote_identity_emails(viewer: dict, remote: dict | None) -> list[str]:
    """Emails GitHub attributes to the user: its noreply aliases plus every author email seen."""
    login = viewer["login"].lower()
    emails = {f"{login}@users.noreply.github.com"}
    m = re.search(r"/u/(\d+)", viewer.get("avatarUrl") or "")
    if m:
        emails.add(f"{m.group(1)}+{login}@users.noreply.github.com")
    emails.update(c["email"] for c in (remote or {}).get("commits", []) if c["email"])
    return sorted(emails)


def _local_iso(utc: str) -> str:
    """The API drops the commit's own UTC offset; use this machine's time zone (DST-aware)."""
    return dt.datetime.fromisoformat(utc.replace("Z", "+00:00")).astimezone().isoformat(timespec="seconds")


def _trailers(message: str) -> list[str]:
    paras = [p for p in re.split(r"\n\s*\n", message.strip()) if p.strip()]
    if len(paras) < 2:
        return []
    lines = [l for l in paras[-1].splitlines() if l.strip()]
    return lines if all(TRAILER.match(l) for l in lines) else []


def _clean(s: str) -> str:
    return re.sub(r"[\x1d\x1e\x1f]", " ", s)


def _meta_record(c: dict) -> bytes:
    msg = _clean(c["message"].replace("\r\n", "\n"))
    fields = [c["oid"], " ".join(c["parents"]), _clean(c["name"]), c["email"], _clean(c["name"]), c["email"],
              _local_iso(c["authored"]), _local_iso(c["committed"]), "\x1d".join(_trailers(msg)), msg + "\n"]
    return ("\x1e" + "\x1f".join(fields)).encode("utf-8")


def _numstat_record(oid: str, files: list[dict]) -> bytes:
    rows = [f"{int(f.get('additions') or 0)}\t{int(f.get('deletions') or 0)}\t{f['filename']}\n"
            for f in files if f.get("filename") and not re.search(r"[\t\n]", f["filename"])]
    return ("\x1e" + oid + "\n" + "".join(rows)).encode("utf-8")


def _commit_files(runner: C.Runner, repo: str, oid: str):
    rc, data, err = runner.cli_json("gh", ["api", f"repos/{repo}/commits/{oid}", "--paginate"], "remote:commit")
    pages = _multi_json(data)
    if rc != 0 or not pages:
        return None, err
    return [f for p in pages for f in (p.get("files") or [])], ""


def write_remote_checkouts(runner: C.Runner, remote: dict, local_hashes: set[str], raw: Path, used_slugs: set[str],
                           workers: int, warnings) -> list[dict]:
    """Write <slug>.meta.log / .numstat.log for the commits no local checkout has. Returns
    pseudo-checkouts for the manifest; their path sorts after any real path, so a local clone
    of the same project keeps priority in the claim order."""
    by_repo, seen = defaultdict(list), set()
    for c in sorted(remote["commits"], key=lambda c: (c["repo"].lower(), c["oid"])):
        if c["oid"] in local_hashes or c["oid"] in seen:
            continue
        seen.add(c["oid"])
        by_repo[c["repo"]].append(c)
    todo = [(r, c["oid"]) for r, cs in by_repo.items() for c in cs if len(c["parents"]) <= 1]
    with cf.ThreadPoolExecutor(workers) as ex:
        details = dict(zip(todo, ex.map(lambda t: _commit_files(runner, *t), todo)))
    checkouts = []
    for repo in sorted(by_repo, key=str.lower):
        owner, name = repo.split("/")
        slug = base = "gh-" + C.slugify(f"{owner}-{name}")
        n = 1
        while slug in used_slugs:
            n += 1
            slug = f"{base}-{n}"
        used_slugs.add(slug)
        meta, numstat = raw / f"{slug}.meta.log", raw / f"{slug}.numstat.log"
        with open(meta, "wb") as fm, open(numstat, "wb") as fn:
            for c in by_repo[repo]:
                fm.write(_meta_record(c))
                if (repo, c["oid"]) in details:
                    files, err = details[(repo, c["oid"])]
                    if files is None:
                        warnings.append(f"{repo}: could not read files of {c['oid'][:8]}: {err.strip()[:120]}")
                        files = []
                    fn.write(_numstat_record(c["oid"], files))
        url = f"https://github.com/{repo}"
        checkouts.append({"slug": slug, "name": name, "project": f"github.com/{repo}".lower(), "path": f"~github/{repo}",
                          "remote": url, "platform": "github", "host": "github.com", "owner": owner,
                          "meta_records": len(by_repo[repo]), "user_commits_seen": len(by_repo[repo]),
                          "user_commits_claimed": len(by_repo[repo]), "meta_file": meta.name, "numstat_file": numstat.name,
                          "source": REMOTE_SOURCE})
    return checkouts


# ----------------------------------------------------------------------------- avatar

def fetch_avatar(source, viewer: dict | None, raw: Path, base: Path, warnings) -> dict:
    """source: None/"auto" = GitHub avatar when available, false = none, a path or an https URL."""
    if source is False:
        return {}
    if source in (None, "auto"):
        source = (viewer or {}).get("avatarUrl")
        if not source:
            return {}
    try:
        if re.match(r"^https://", str(source)):
            return {"avatar_file": _download_image(source, raw / "avatar"), "avatar_url": source}
        p = Path(str(source)).expanduser()
        p = p if p.is_absolute() else base / p
        ext = p.suffix.lower().lstrip(".").replace("jpeg", "jpg")
        if ext not in AVATAR_TYPES.values() or p.stat().st_size > AVATAR_MAX_BYTES:
            raise ValueError("not a supported image (png, jpg, gif, webp; max 2 MiB)")
        shutil.copyfile(p, raw / f"avatar.{ext}")
        return {"avatar_file": f"avatar.{ext}", "avatar_url": None}
    except Exception as e:  # the avatar is cosmetic: fall back to initials
        warnings.append(f"avatar not available ({e}); using initials")
        return {}


def _download_image(url: str, dest: Path) -> str:
    """Write `dest`.<ext> from an https image URL; returns the file name."""
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "git-wrapped"}), timeout=20) as r:
        ext = AVATAR_TYPES.get(r.headers.get_content_type())
        body = r.read(AVATAR_MAX_BYTES + 1)
    if not ext or len(body) > AVATAR_MAX_BYTES:
        raise ValueError("not a supported image (png, jpg, gif, webp; max 2 MiB)")
    out = dest.with_name(f"{dest.name}.{ext}")
    out.write_bytes(body)
    return out.name


# ----------------------------------------------------------------------------- collaborators' avatars

def _people_candidates(raw: Path, checkouts, identity: C.Identity, period: dict):
    """Other authors and co-authors in the period, keyed by (mailmapped) email like the dataset.
    Returns (commit counts, {email: (owner/name, oid, email as GitHub sees it)}) for GitHub repos."""
    count, sample = Counter(), {}
    for c in checkouts:
        path = raw / c["meta_file"]
        repo = f"{c['owner']}/{c['name']}" if c["platform"] == "github" and c.get("owner") else None
        if not path.exists():
            continue
        for rec in C.iter_file_records(path):
            d = C.parse_meta_record(rec)
            if not d or not C.in_period(d["author_date"], period):
                continue
            if C.is_user_commit(d, identity):
                people = [(m.group(1).strip(), m.group(2).strip().lower()) for t in d["trailers"] if (m := C.COAUTHOR.match(t))]
                people = [(n, e, e) for n, e in people]
            elif len(d["parents"]) <= 1:
                people = [(d["name"], d["email"].lower(), d["raw_email"].lower())]
            else:
                continue
            for name, key, gh_email in people:
                if not key or identity.matches((name, key)) or C.BOT.search(f"{name} {key}"):
                    continue
                count[key] += 1
                if repo and key not in sample and SHA1.match(d["hash"]):
                    sample[key] = (repo, d["hash"], gh_email)
    return count, sample


def _people_query(jobs) -> str:
    parts = []
    for i, (kind, a, b) in enumerate(jobs):
        if kind == "user":
            parts.append(f"p{i}:user(login:{json.dumps(a)}){{login avatarUrl(size:64)}}")
        else:
            owner, name = a.split("/")
            parts.append(f"p{i}:repository(owner:{json.dumps(owner)},name:{json.dumps(name)}){{object(oid:{json.dumps(b)})"
                         "{...on Commit{authors(first:10){nodes{email user{login avatarUrl(size:64)}}}}}}")
    return "query{" + " ".join(parts) + "}"


def github_people(runner: C.Runner, raw: Path, checkouts, identity: C.Identity, period: dict, workers: int, warnings) -> str:
    """GitHub login and avatar of the most active collaborators -> raw/people.json and raw/avatars/.
    noreply emails name the login; any other email is resolved through one of its commits, using
    the same attribution GitHub applies (Commit.authors also lists co-authors)."""
    count, sample = _people_candidates(raw, checkouts, identity, period)
    jobs, keys = [], []
    for key in sorted(count, key=lambda k: (-count[k], k))[:PEOPLE_MAX]:
        m = NOREPLY.match(key)
        if m:
            jobs.append(("user", m.group(1), None))
        elif key in sample and all(SAFE.match(p) for p in sample[key][0].split("/")):
            jobs.append(("commit", sample[key][0], sample[key][1]))
        else:
            continue
        keys.append(key)
    found = {}
    for i in range(0, len(jobs), PEOPLE_BATCH):
        data, err = _graphql(runner, _people_query(jobs[i:i + PEOPLE_BATCH]), "enrich:github-people")
        if data is None:
            warnings.append(f"collaborator avatars: query failed: {err.strip()[:200]}")
            continue
        for j, (kind, _, _) in enumerate(jobs[i:i + PEOPLE_BATCH]):
            node, key = data.get(f"p{j}") or {}, keys[i + j]
            if kind == "commit":
                authors = ((node.get("object") or {}).get("authors") or {}).get("nodes") or []
                node = next((a["user"] for a in authors if a.get("user") and (a.get("email") or "").lower() == sample[key][2]), {})
            if node.get("login") and SAFE.match(node["login"]) and (node.get("avatarUrl") or "").startswith(AVATAR_HOST):
                found[key] = {"login": node["login"], "avatar_url": node["avatarUrl"]}
    urls = {p["login"].lower(): p["avatar_url"] for p in found.values()}
    (raw / "avatars").mkdir(exist_ok=True)

    def download(item):
        try:
            return item[0], "avatars/" + _download_image(item[1], raw / "avatars" / item[0])
        except Exception:
            return item[0], None

    with cf.ThreadPoolExecutor(workers) as ex:
        files = dict(ex.map(download, sorted(urls.items())))
    if None in files.values():
        warnings.append(f"collaborator avatars: {sum(v is None for v in files.values())} could not be downloaded; using identicons")
    C.write_json(raw / "people.json", {k: v | {"avatar_file": files.get(v["login"].lower())} for k, v in sorted(found.items())})
    return "people.json"


# ----------------------------------------------------------------------------- PRs, reviews, issues

def github(runner: C.Runner, period, checkouts, warnings, viewer=None):
    viewer = viewer or github_viewer(runner)
    if not viewer:
        return {"available": False, "reason": "gh not authenticated"}
    login = viewer["login"]
    res = {"available": True, "login": login, "totals": [], "calendar": [], "prs": [], "reviews": [], "issues": [], "visibility": {}}
    for frm, to in _year_chunks(period["start"], period["end"]):
        cursors = {"prCursor": None, "rvCursor": None, "isCursor": None}
        done = {"prCursor": False, "rvCursor": False, "isCursor": False}
        first = True
        while first or not all(done.values()):
            data, err = _graphql(runner, GH_CONTRIB, "enrich:github", login=login, **{"from": frm, "to": to}, **cursors)
            if not data or not data.get("user"):
                warnings.append(f"github enrichment failed: {err.strip()[:200]}")
                return res | {"available": False, "reason": "graphql error"}
            cc = data["user"]["contributionsCollection"]
            if first:
                res["totals"].append({k: cc[k] for k in ("totalCommitContributions", "totalPullRequestContributions",
                                                          "totalPullRequestReviewContributions", "totalIssueContributions",
                                                          "totalRepositoryContributions", "restrictedContributionsCount")}
                                     | {"totalContributions": cc["contributionCalendar"]["totalContributions"]})
                res["calendar"].extend({"date": d["date"], "count": d["contributionCount"], "level": d.get("contributionLevel")}
                                       for w in cc["contributionCalendar"]["weeks"] for d in w["contributionDays"])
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
        data, _ = _graphql(runner, q, "enrich:github-visibility")
        if data:
            for j, (o, n) in enumerate(batch):
                node = data.get(f"r{j}")
                if node:
                    res["visibility"][f"{o}/{n}".lower()] = "private" if node["isPrivate"] else "public"
    return res


def _multi_json(text):
    if isinstance(text, dict):
        return [text]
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


def run(cfg, manifest, runner: C.Runner, raw: Path, warnings, viewer=None) -> str:
    plats = {c["platform"] for c in manifest["checkouts"]}
    wanted = set(cfg["enrich"].get("platforms") or [])
    out = {}
    if "github" in wanted and ("github" in plats or viewer):
        out["github"] = github(runner, cfg["period"], manifest["checkouts"], warnings, viewer)
    if "gitlab" in plats and "gitlab" in wanted:
        out["gitlab"] = gitlab(runner, cfg["period"], warnings)
    if "azure" in plats and "azure" in wanted:
        out["azure"] = azure(runner, cfg["period"], manifest["checkouts"], warnings)
    C.write_json(raw / "enrich.json", out)
    return "enrich.json"
