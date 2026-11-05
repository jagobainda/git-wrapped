#!/usr/bin/env python3
"""build_dataset.py - turn raw git output into a deterministic, versioned dataset.json.

  python build_dataset.py --config wrapped.config.json [--raw out/2026/raw] [--out out/2026/dataset.json]
                          [--previous out/2025/dataset.json]

No network, no git calls: it only reads the files written by collect.py. The schema is
documented in references/dataset-schema.md. Same raw input -> byte-identical output.
"""
from __future__ import annotations

import argparse
import datetime as dt
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

CONVENTIONAL = re.compile(r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([^)]*\))?!?: \S", re.I)
CONV_PREFIX = re.compile(r"^\w+(\([^)]*\))?!?:\s*")
FIX = re.compile(r"\b(fix|fixes|fixed|fixing|hotfix|bugfix|arregl\w*|corrig\w*|correg\w*|solucion\w*)\b", re.I)
WORD = re.compile(r"[^\W\d_][\w'-]*", re.U)
BOT, COAUTHOR = C.BOT, C.COAUTHOR


def pct(a, b, nd=1):
    return round(100.0 * a / b, nd) if b else 0.0


def short(h):
    return h[:8]


# ----------------------------------------------------------------------------- lookups

class Languages:
    def __init__(self):
        ref = C.load_ref("languages.json")["languages"]
        self.ext, self.names, self.meta = {}, {}, {}
        for lang, info in ref.items():
            self.meta[lang] = {"type": info["type"], "color": info["color"]}
            for e in info.get("ext", []):
                self.ext[e.lower()] = lang
            for n in info.get("filenames", []):
                self.names[n] = lang
        self.meta["Other"] = {"type": "other", "color": "#8b949e"}

    def of(self, path: str) -> str:
        base = path.rsplit("/", 1)[-1]
        if base in self.names:
            return self.names[base]
        low = base.lower()
        for i, ch in enumerate(low):
            if ch == "." and low[i:] in self.ext:
                return self.ext[low[i:]]
        return "Other"


class AIDetector:
    def __init__(self, extra):
        tools = C.load_ref("ai-patterns.json")["tools"] + list(extra or [])
        self.tools = [(t["id"], t["label"], [(p["field"], re.compile(p["regex"])) for p in t["patterns"]]) for t in tools]
        self.labels = {t[0]: t[1] for t in self.tools}

    def detect(self, rec) -> list[str]:
        authors = [f"{rec['name']} <{rec['email']}>", f"{rec['raw_name']} <{rec['raw_email']}>"]
        hits = []
        for tid, _label, pats in self.tools:
            for field, rx in pats:
                src = rec["trailers"] if field == "trailer" else authors if field == "author" else [rec["message"]]
                if any(rx.search(s) for s in src):
                    hits.append(tid)
                    break
        return hits

    def is_ai_identity(self, name, email) -> bool:
        fake = {"name": name, "email": email, "raw_name": name, "raw_email": email, "message": "",
                "trailers": [f"Co-authored-by: {name} <{email}>"]}
        return bool(self.detect(fake))


# ----------------------------------------------------------------------------- parsing

def parse_numstat(path: Path, wanted: set[str], pfilter: C.PathFilter):
    """Return {hash: [(added, deleted, path, binary)]} for the wanted hashes (post-exclusion)."""
    out = {}
    if not path.exists():
        return out
    for rec in C.iter_file_records(path):
        lines = rec.decode("utf-8", "replace").replace("\r\n", "\n").split("\n")
        h = lines[0].strip()
        if h not in wanted:
            continue
        files = out.setdefault(h, [])
        for line in lines[1:]:
            parts = line.split("\t", 2)
            if len(parts) < 3:
                continue
            a, d, p = parts
            fpath = C.resolve_rename(C.unquote_path(p.strip()))
            if pfilter.excluded(fpath):
                continue
            binary = a == "-" or d == "-"
            files.append((0 if binary else int(a), 0 if binary else int(d), fpath, binary))
    return out


def iso_to_utc(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s).astimezone(dt.timezone.utc)


# ----------------------------------------------------------------------------- build

def build(cfg: dict, raw: Path, previous: dict | None) -> dict:
    manifest = C.read_json(raw / "manifest.json")
    period = cfg["period"]
    identity = C.Identity(cfg["identity"]["emails"] + manifest.get("identity_extra_emails", []), cfg["identity"]["names"])
    show_ai = bool(cfg.get("show_ai"))
    pfilter = C.PathFilter(cfg["exclude"]["paths"])
    langs = Languages()
    ai = AIDetector(cfg.get("ai_patterns_extra"))
    stop = set(C.load_ref("stopwords.json")["words"])
    enrich = C.read_json(raw / manifest["enrichment_file"]) if manifest.get("enrichment_file") and (raw / manifest["enrichment_file"]).exists() else {}
    people_path = raw / manifest["people_file"] if manifest.get("people_file") else None
    people = C.read_json(people_path) if people_path and people_path.exists() else {}
    vis_map = {}
    for plat in enrich.values():
        vis_map.update((plat or {}).get("visibility") or {})
    public_cfg = {p.lower() for p in cfg["privacy"].get("public_repos") or []}

    checkouts = sorted(manifest["checkouts"], key=lambda c: (c["project"], c["path"].lower()))
    projects: dict[str, dict] = {}
    for c in checkouts:
        if c["project"] in projects:
            projects[c["project"]]["checkouts"] += 1
            continue
        full = f"{c['owner']}/{c['name']}" if c.get("owner") else c["name"]
        if c["platform"] == "local":
            vis = "private"
        else:
            vis = vis_map.get(full.lower(), "unknown")
        if {c["name"].lower(), full.lower(), c["slug"].lower()} & public_cfg:
            vis = "public"
        projects[c["project"]] = {"id": c["slug"], "name": c["name"], "full_name": full, "platform": c["platform"],
                                  "host": c.get("host"), "visibility": vis, "checkouts": 1}

    # -- pass 1 records (dedup by hash, claim order = project, path)
    seen: set[str] = set()
    user: list[dict] = []
    merges: list[dict] = []
    others = defaultdict(lambda: defaultdict(int))          # person -> project -> commits
    other_names = defaultdict(Counter)
    coauthored_by_you = 0
    dup_user = 0
    numstat_files = {}
    for c in checkouts:
        proj = c["project"]
        numstat_files.setdefault(proj, []).append(raw / c["numstat_file"])
        mpath = raw / c["meta_file"]
        if not mpath.exists():
            continue
        for rec in C.iter_file_records(mpath):
            d = C.parse_meta_record(rec)
            if not d or not C.in_period(d["author_date"], period):
                continue
            mine = C.is_user_commit(d, identity)
            if d["hash"] in seen:
                dup_user += mine
                continue
            seen.add(d["hash"])
            if mine:
                d["project"] = proj
                d["remote"] = c.get("source") == "github-api"
                (merges if len(d["parents"]) > 1 else user).append(d)
                continue
            if len(d["parents"]) > 1:
                continue
            key = d["email"].lower() or d["name"].lower()
            if BOT.search(f"{d['name']} {d['email']}") or ai.is_ai_identity(d["name"], d["email"]):
                continue
            others[key][proj] += 1
            other_names[key][d["name"]] += 1
            for t in d["trailers"]:
                m = COAUTHOR.match(t)
                if m and identity.matches((m.group(1), m.group(2))):
                    coauthored_by_you += 1
                    break

    user_hashes = {u["hash"] for u in user}
    stats = {}
    for proj, files in numstat_files.items():
        want = {u["hash"] for u in user if u["project"] == proj}
        for f in files:
            stats.update(parse_numstat(f, want - stats.keys(), pfilter))
    assert stats.keys() <= user_hashes

    for u in user:
        files = stats.get(u["hash"], [])
        u["added"] = sum(f[0] for f in files)
        u["deleted"] = sum(f[1] for f in files)
        u["files"] = files
        u["subject"] = u["message"].split("\n", 1)[0].strip()
        u["date"] = u["author_date"][:10]
        u["hour"] = int(u["author_date"][11:13])
        u["weekday"] = dt.date.fromisoformat(u["date"]).weekday()
        u["utc"] = iso_to_utc(u["author_date"])
        u["ai"] = ai.detect(u)
    user.sort(key=lambda u: (u["utc"], u["hash"]))
    # With anonymize_private, nothing specific to a non-public repo (name, subjects, words, files,
    # per-repo stats) reaches the dataset; aggregate numbers still count every commit.
    hidden = {k for k, p in projects.items() if p["visibility"] != "public"} if cfg["privacy"]["anonymize_private"] else set()
    public = [u for u in user if u["project"] not in hidden]

    ds = {
        "schema_version": C.SCHEMA_VERSION,
        "generator": {"name": "git-wrapped", "version": C.GENERATOR_VERSION},
        "period": _period(period),
        "profile": _profile(cfg, user, merges, manifest.get("profile") or {}),
        "sources": _sources(manifest, projects, user, dup_user, cfg),
        "totals": _totals(user, merges),
        "calendar": _calendar(period, user),
        "time": _time(user),
        "repos": _repos(projects, user, langs, hidden),
        "languages": _languages(public, langs),
        "files": _files(public, projects),
        "highlights": _highlights(public, projects),
        "messages": _messages(user, public, stop),
        "collaboration": _collab(user, others, other_names, coauthored_by_you, identity, ai, projects, hidden, people),
        "ai": _ai(user, ai) | {"enabled": show_ai},
        "enrichment": _enrichment(enrich, period),
        "contributions": _contributions(enrich, period, cfg["privacy"]["anonymize_private"], public_cfg),
    }
    ds["yoy"] = _yoy(ds, previous, show_ai)
    ds["insights"] = _insights(ds, show_ai)
    ds["warnings"] = list(manifest.get("warnings", [])) + _automated_warnings(user, projects)
    return ds


def _automated_warnings(user, projects, min_commits=20, min_share=0.9):
    """Repos where almost every commit has the same subject once digits are masked ("bump: 78")."""
    by = defaultdict(Counter)
    for u in user:
        by[u["project"]][re.sub(r"\d+", "#", u["subject"].lower()).strip()] += 1
    out = []
    for key, subjects in sorted(by.items()):
        n = sum(subjects.values())
        pattern, top = sorted(subjects.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        if n >= min_commits and top / n >= min_share:
            out.append(f"looks automated: {projects[key]['full_name']} has {n} commits and {pct(top, n)}% share the subject "
                       f"'{pattern}'; add it to exclude.repos if it should not count")
    return out


def _period(p):
    s, e = dt.date.fromisoformat(p["start"]), dt.date.fromisoformat(p["end"])
    return {"start": p["start"], "end": p["end"], "label": p["label"], "days": (e - s).days + 1,
            "time_basis": "author local time (commit offset)"}


def _profile(cfg, user, merges, prof):
    names = Counter(u["name"] for u in user + merges)
    name = cfg.get("display_name") or (sorted(names.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if names else "")
    initials = "".join(w[0] for w in re.findall(r"[^\W\d_]+", name)[:2]).upper() or "?"
    return {"display_name": name, "initials": initials, "identities": len(cfg["identity"]["emails"]) + len(cfg["identity"]["names"]),
            "login": prof.get("login"), "avatar_file": prof.get("avatar_file"), "avatar_url": prof.get("avatar_url")}


def _sources(manifest, projects, user, dup_user, cfg):
    active = {u["project"] for u in user}
    plats = defaultdict(lambda: {"repos": 0, "active": 0})
    for key, p in projects.items():
        plats[p["platform"]]["repos"] += 1
        plats[p["platform"]]["active"] += key in active
    remote = [c for c in manifest["checkouts"] if c.get("source") == "github-api"]
    remote_projects = {c["project"] for c in remote}
    local_projects = {c["project"] for c in manifest["checkouts"] if c.get("source") != "github-api"}
    return {
        "checkouts_scanned": len(manifest["checkouts"]) - len(remote),
        "repos_scanned": len(projects),
        "duplicate_user_commits_skipped": dup_user,
        "remote_commits": sum(1 for u in user if u.get("remote")),
        "remote_only_repos": len(remote_projects - local_projects),
        "platforms": [{"id": k, "label": C.PLATFORM_LABELS.get(k, k), **v}
                      for k, v in sorted(plats.items(), key=lambda kv: (-kv[1]["active"], -kv[1]["repos"], kv[0]))],
        "exclusion_patterns": len(cfg["exclude"]["paths"]),
    }


def _totals(user, merges):
    files = {(u["project"], f[2]) for u in user for f in u["files"]}
    added = sum(u["added"] for u in user)
    deleted = sum(u["deleted"] for u in user)
    return {
        "commits": len(user), "merges": len(merges), "lines_added": added, "lines_deleted": deleted,
        "lines_net": added - deleted, "lines_changed": added + deleted, "files_touched": len(files),
        "repos_active": len({u["project"] for u in user}), "active_days": len({u["date"] for u in user}),
        "avg_commits_per_active_day": round(len(user) / len({u["date"] for u in user}), 2) if user else 0.0,
    }


def _calendar(period, user):
    out = _day_stats(period, Counter(u["date"] for u in user))
    months = []
    for key in _months(period):
        mu = [u for u in user if u["date"].startswith(key)]
        months.append({"month": key, "commits": len(mu), "active_days": len({u["date"] for u in mu}),
                       "lines_added": sum(u["added"] for u in mu), "lines_deleted": sum(u["deleted"] for u in mu)})
    bm = sorted(months, key=lambda x: (-x["commits"], x["month"]))[0] if months and user else None
    out["busiest_month"] = {"month": bm["month"], "commits": bm["commits"]} if bm else None
    out["months"] = months
    return out


GH_LEVELS = {"NONE": 0, "FIRST_QUARTILE": 1, "SECOND_QUARTILE": 2, "THIRD_QUARTILE": 3, "FOURTH_QUARTILE": 4}


def _day_stats(period, counts, levels=None):
    """GitHub-like calendar for {date: count} (days > 0 only): levels, streak, longest break, busiest day.
    `levels` ({date: 0-4}) are GitHub's own intensities; without them the level is linear on the max day."""
    s, e = dt.date.fromisoformat(period["start"]), dt.date.fromisoformat(period["end"])
    mx = max(counts.values()) if counts else 0
    days, d = [], s
    while d <= e:
        k = d.isoformat()
        c = counts.get(k, 0)
        lv = levels[k] if levels and k in levels else 0 if c == 0 else min(4, math.ceil(4 * c / mx))
        days.append({"date": k, "count": c, "level": lv})
        d += dt.timedelta(days=1)
    best = cur = None
    gap_best = None
    last_active = None
    run_start, run_len = None, 0
    for day in days:
        if day["count"]:
            if run_len == 0:
                run_start = day["date"]
            run_len += 1
            if best is None or run_len > best["days"]:
                best = {"days": run_len, "start": run_start, "end": day["date"]}
            if last_active:
                gap = (dt.date.fromisoformat(day["date"]) - dt.date.fromisoformat(last_active)).days - 1
                if gap > 0 and (gap_best is None or gap > gap_best["days"]):
                    gap_best = {"days": gap, "after": last_active, "before": day["date"]}
            last_active = day["date"]
        else:
            run_len = 0
    busiest = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0] if counts else None
    return {
        "days": days, "max_day_count": mx,
        "level_rule": "level = GitHub contributionLevel (quartiles)" if levels
                      else "level = ceil(4*count/max_day_count), 0 when count = 0",
        "longest_streak": best or {"days": 0, "start": None, "end": None},
        "longest_break": gap_best or {"days": 0, "after": None, "before": None},
        "busiest_day": {"date": busiest[0], "count": busiest[1], "weekday": dt.date.fromisoformat(busiest[0]).weekday()} if busiest else None,
        "active_days": len(counts), "active_days_pct": pct(len(counts), len(days)),
    }


def _time(user):
    by_hour, by_wd = [0] * 24, [0] * 7
    punch = [[0] * 24 for _ in range(7)]
    for u in user:
        by_hour[u["hour"]] += 1
        by_wd[u["weekday"]] += 1
        punch[u["weekday"]][u["hour"]] += 1
    n = len(user)
    night = sum(by_hour[0:6])
    early = sum(by_hour[6:9])
    weekend = by_wd[5] + by_wd[6]
    peak_h = max(range(24), key=lambda h: (by_hour[h], -h)) if n else None
    peak_wd = max(range(7), key=lambda w: (by_wd[w], -w)) if n else None
    offsets = Counter(u["author_date"][19:] for u in user)
    return {
        "by_hour": by_hour, "by_weekday": by_wd, "weekday_order": "monday-first (0=Mon … 6=Sun)",
        "punchcard": punch,
        "night_commits": night, "night_pct": pct(night, n), "night_rule": "00:00-05:59 local",
        "early_commits": early, "early_pct": pct(early, n), "early_rule": "06:00-08:59 local",
        "weekend_commits": weekend, "weekend_pct": pct(weekend, n),
        "peak_hour": peak_h, "peak_hour_commits": by_hour[peak_h] if n else 0,
        "peak_weekday": peak_wd, "peak_weekday_commits": by_wd[peak_wd] if n else 0,
        "utc_offsets": [{"offset": k, "commits": v} for k, v in sorted(offsets.items(), key=lambda kv: (-kv[1], kv[0]))],
    }


def _repos(projects, user, langs, hidden):
    rows = []
    by = defaultdict(list)
    for u in user:
        by[u["project"]].append(u)
    for key, us in by.items():
        if key in hidden:
            continue
        p = projects[key]
        lang = Counter()
        for u in us:
            for a, d, path, _b in u["files"]:
                l = langs.of(path)
                if langs.meta[l]["type"] in ("programming", "markup"):
                    lang[l] += a + d
        top_lang = sorted(lang.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if lang else None
        rows.append({"id": p["id"], "name": p["name"], "full_name": p["full_name"], "platform": p["platform"],
                     "visibility": p["visibility"], "commits": len(us),
                     "lines_added": sum(u["added"] for u in us), "lines_deleted": sum(u["deleted"] for u in us),
                     "active_days": len({u["date"] for u in us}), "first_commit": us[0]["date"], "last_commit": us[-1]["date"],
                     "top_language": top_lang, "ai_commits": sum(1 for u in us if u["ai"])})
    rows.sort(key=lambda r: (-r["commits"], -(r["lines_added"] + r["lines_deleted"]), r["full_name"].lower()))
    for r in rows:
        r["share_pct"] = pct(r["commits"], len(user))
    return {"count": len(by), "private_hidden": len(by) - len(rows), "top": rows}


def _languages(user, langs):
    agg = defaultdict(lambda: {"lines_added": 0, "lines_deleted": 0, "files": set(), "commits": set()})
    for u in user:
        for a, d, path, _b in u["files"]:
            l = langs.of(path)
            g = agg[l]
            g["lines_added"] += a
            g["lines_deleted"] += d
            g["files"].add((u["project"], path))
            g["commits"].add(u["hash"])
    rows = [{"name": l, "type": langs.meta[l]["type"], "color": langs.meta[l]["color"],
             "lines_added": g["lines_added"], "lines_deleted": g["lines_deleted"],
             "churn": g["lines_added"] + g["lines_deleted"], "files": len(g["files"]), "commits": len(g["commits"])}
            for l, g in agg.items()]
    rows.sort(key=lambda r: (-r["churn"], -r["commits"], r["name"]))
    code = [r for r in rows if r["type"] in ("programming", "markup")]
    tot = sum(r["churn"] for r in code)
    for r in code:
        r["share_pct"] = pct(r["churn"], tot)
    other = [r for r in rows if r["type"] not in ("programming", "markup")]
    return {"count": len(code), "top": code, "other_types": other,
            "rule": "ranked by churn (added+deleted) over programming+markup files"}


def _files(user, projects):
    agg = defaultdict(lambda: {"commits": 0, "churn": 0})
    for u in user:
        for a, d, path, _b in u["files"]:
            g = agg[(u["project"], path)]
            g["commits"] += 1
            g["churn"] += a + d
    rows = [{"repo": projects[k[0]]["name"], "repo_id": projects[k[0]]["id"], "path": k[1], **v} for k, v in agg.items()]
    rows.sort(key=lambda r: (-r["commits"], -r["churn"], r["repo"], r["path"]))
    return {"top": rows[:10]}


def _commit_ref(u, projects, extra=()):
    d = {"hash": short(u["hash"]), "repo": projects[u["project"]]["name"], "repo_id": projects[u["project"]]["id"],
         "date": u["date"], "time": u["author_date"][11:16], "weekday": u["weekday"], "subject": u["subject"],
         "lines_added": u["added"], "lines_deleted": u["deleted"], "files": len(u["files"])}
    for k in extra:
        d[k] = u[k]
    return d


def _highlights(user, projects):
    if not user:
        return {"first_commit": None, "last_commit": None, "biggest_commit": None, "biggest_cleanup": None}
    big = sorted(user, key=lambda u: (-(u["added"] + u["deleted"]), u["utc"], u["hash"]))
    clean = sorted([u for u in user if u["deleted"] > 0], key=lambda u: (-u["deleted"], u["utc"], u["hash"]))
    return {
        "first_commit": _commit_ref(user[0], projects),
        "last_commit": _commit_ref(user[-1], projects),
        "biggest_commit": _commit_ref(big[0], projects) | {"churn": big[0]["added"] + big[0]["deleted"]},
        "biggest_cleanup": (_commit_ref(clean[0], projects) | {"net": clean[0]["added"] - clean[0]["deleted"]}) if clean else None,
    }


def _messages(user, shown, stop):
    """Counts and percentages over every commit; anything that quotes text only over `shown` (public)."""
    n = len(user)
    words = Counter()
    conv_types = Counter()
    fixes = 0
    for u in user:
        s = u["subject"]
        m = CONVENTIONAL.match(s)
        if m:
            conv_types[m.group(1).lower()] += 1
        if FIX.search(s):
            fixes += 1
    for u in shown:
        s = u["subject"]
        body = CONV_PREFIX.sub("", s, count=1) if CONVENTIONAL.match(s) else s
        for w in WORD.findall(body.lower()):
            w = w.strip("'-")
            if len(w) >= 3 and w not in stop:
                words[w] += 1
    by_len = sorted(shown, key=lambda u: (len(u["subject"]), u["utc"], u["hash"]))
    pick = lambda u: {"subject": u["subject"], "length": len(u["subject"]), "hash": short(u["hash"]), "date": u["date"]}
    conv = sum(conv_types.values())
    return {
        "total": n,
        "top_words": [{"word": w, "count": c} for w, c in sorted(words.items(), key=lambda kv: (-kv[1], kv[0]))[:15]],
        "fix_commits": fixes, "fix_pct": pct(fixes, n),
        "conventional_commits": conv, "conventional_pct": pct(conv, n),
        "conventional_types": [{"type": t, "count": c} for t, c in sorted(conv_types.items(), key=lambda kv: (-kv[1], kv[0]))],
        "shortest": pick(by_len[0]) if shown else None,
        "longest": pick(sorted(shown, key=lambda u: (-len(u["subject"]), u["utc"], u["hash"]))[0]) if shown else None,
        "avg_subject_length": round(statistics.mean(len(u["subject"]) for u in user), 1) if n else 0.0,
        "with_body": sum(1 for u in user if "\n" in u["message"].strip()),
    }


def _collab(user, others, other_names, coauthored_by_you, identity, ai, projects, hidden, people):
    gh = lambda key: {f: (people.get(key) or {}).get(f) for f in ("login", "avatar_file", "avatar_url")}
    # one person per GitHub login: the same account often commits from several emails
    person = lambda key: "@" + login.lower() if (login := (people.get(key) or {}).get("login")) else key
    co = Counter()
    co_names = defaultdict(Counter)
    gh_key = {}
    for u in user:
        seen = set()
        for t in u["trailers"]:
            m = COAUTHOR.match(t)
            if not m:
                continue
            name, email = m.group(1).strip(), m.group(2).strip().lower()
            if identity.matches((name, email)) or ai.is_ai_identity(name, email) or BOT.search(f"{name} {email}"):
                continue
            raw_key = email or name.lower()
            key = person(raw_key)
            if key in seen:
                continue
            seen.add(key)
            co[key] += 1
            co_names[key][name] += 1
            gh_key.setdefault(key, raw_key)
    best_name = lambda cnt: sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    coauthors = [{"name": best_name(co_names[k]), "commits": c} | gh(gh_key[k]) for k, c in co.items()]
    coauthors.sort(key=lambda r: (-r["commits"], r["name"].lower()))
    mine = {u["project"] for u in user}
    merged, merged_names, gh_key = defaultdict(Counter), defaultdict(Counter), {}
    for raw_key, per in others.items():
        key = person(raw_key)
        merged[key].update(per)
        merged_names[key].update(other_names[raw_key])
        gh_key.setdefault(key, raw_key)
    shared = []
    for key, per in merged.items():
        common = [p for p in per if p in mine]
        if common:
            shared.append({"name": best_name(merged_names[key]), "shared_repos": len(common),
                           "their_commits": sum(per[p] for p in common),
                           "repos": sorted(projects[p]["name"] for p in common if p not in hidden)} | gh(gh_key[key]))
    shared.sort(key=lambda r: (-r["shared_repos"], -r["their_commits"], r["name"].lower()))
    co_commits = sum(1 for u in user if any(COAUTHOR.match(t) for t in u["trailers"]))
    return {"coauthors": coauthors[:10], "coauthor_count": len(coauthors),
            "commits_with_coauthors": co_commits, "coauthored_by_you": coauthored_by_you,
            "shared_repo_people": shared[:10], "people_count": len(shared),
            "solo_repos": sum(1 for p in mine if not any(p in per for per in others.values()))}


def _ai(user, ai):
    n = len(user)
    assisted = [u for u in user if u["ai"]]
    by_tool = Counter(t for u in assisted for t in u["ai"])
    churn_all = sum(u["added"] + u["deleted"] for u in user)
    churn_ai = sum(u["added"] + u["deleted"] for u in user if u["ai"])
    months = Counter(u["date"][:7] for u in assisted)
    return {
        "assisted_commits": len(assisted), "assisted_pct": pct(len(assisted), n),
        "assisted_lines": churn_ai, "assisted_lines_pct": pct(churn_ai, churn_all),
        "by_tool": [{"id": t, "label": ai.labels.get(t, t), "commits": c}
                    for t, c in sorted(by_tool.items(), key=lambda kv: (-kv[1], kv[0]))],
        "by_month": [{"month": k, "commits": v} for k, v in sorted(months.items())],
        "first_assisted": _first(assisted),
        "rule": "commit matches any pattern in references/ai-patterns.json (+ ai_patterns_extra)",
    }


def _first(us):
    return {"date": us[0]["date"], "hash": short(us[0]["hash"]), "tools": us[0]["ai"]} if us else None


def _enrichment(enrich, period):
    if not enrich:
        return None
    out = {}
    for plat, d in sorted(enrich.items()):
        if not d or not d.get("available"):
            out[plat] = {"available": False, "reason": (d or {}).get("reason")}
            continue
        inp = lambda s: bool(s) and period["start"] <= s[:10] <= period["end"]
        prs = [p for p in d.get("prs", []) if inp((p.get("pullRequest") or p).get("createdAt"))]
        prs = [(p.get("pullRequest") or p) for p in prs]
        merged = [p for p in prs if p.get("mergedAt")]
        hours = sorted((iso_to_utc(p["mergedAt"].replace("Z", "+00:00")) - iso_to_utc(p["createdAt"].replace("Z", "+00:00"))).total_seconds() / 3600 for p in merged)
        reviews = [r for r in d.get("reviews", []) if inp(r.get("occurredAt"))]
        issues = [i for i in d.get("issues", []) if inp((i.get("issue") or i).get("createdAt"))]
        row = {"available": True, "prs_opened": len(prs), "prs_merged": len(merged), "reviews": len(reviews),
               "issues_opened": len(issues),
               "avg_hours_to_merge": round(statistics.mean(hours), 1) if hours else None,
               "median_hours_to_merge": round(statistics.median(hours), 1) if hours else None}
        if d.get("totals"):
            row["restricted_contributions"] = sum(t.get("restrictedContributionsCount", 0) for t in d["totals"])
            row["commit_contributions"] = sum(t.get("totalCommitContributions", 0) for t in d["totals"])
            if all("totalContributions" in t for t in d["totals"]):
                row["contributions_total"] = sum(t["totalContributions"] for t in d["totals"])
        out[plat] = row
    return out


CONTRIB_PARTS = (("commits", "totalCommitContributions"), ("prs", "totalPullRequestContributions"),
                 ("reviews", "totalPullRequestReviewContributions"), ("issues", "totalIssueContributions"),
                 ("repos", "totalRepositoryContributions"))


def _contributions(enrich, period, anonymize, public_cfg):
    """Everything GitHub counts as a contribution. Totals and the breakdown come from GitHub's own
    counters (so they add up to the profile total); PR/review/issue details from the paginated lists.
    Titles and repo names of private repos only with anonymize off (aggregate counts always)."""
    g = (enrich or {}).get("github") or {}
    if not g.get("available") or not g.get("totals"):
        return {"available": False}
    inp = lambda s: bool(s) and period["start"] <= s[:10] <= period["end"]
    total = sum(t.get("totalContributions", 0) for t in g["totals"])
    parts = [(k, sum(t.get(f, 0) for t in g["totals"])) for k, f in CONTRIB_PARTS]
    parts.append(("private", max(0, total - sum(v for _, v in parts))))   # counted by the calendar, no detail
    base = sum(v for _, v in parts)
    breakdown = [{"id": k, "count": v, "share_pct": pct(v, base)} for k, v in parts if v]
    non_commit = sum(v for k, v in parts if k in ("prs", "reviews", "issues"))

    def repo(node):
        return (node.get("repository") or {}).get("nameWithOwner") or ""

    def shown(node):
        r = node.get("repository") or {}
        name = repo(node).lower()
        return not anonymize or r.get("isPrivate") is False or name in public_cfg or name.split("/")[-1] in public_cfg

    prs = [p for p in ((p.get("pullRequest") or p) for p in g.get("prs", [])) if inp(p.get("createdAt"))]
    merged = [p for p in prs if p.get("mergedAt")]
    for p in merged:
        p["hours"] = round((iso_to_utc(p["mergedAt"].replace("Z", "+00:00"))
                            - iso_to_utc(p["createdAt"].replace("Z", "+00:00"))).total_seconds() / 3600, 1)
    hours = sorted(p["hours"] for p in merged)
    by_month = [{"month": m, "opened": sum(1 for p in prs if p["createdAt"][:7] == m),
                 "merged": sum(1 for p in merged if p["mergedAt"][:7] == m)} for m in _months(period)]
    reviews = [r for r in g.get("reviews", []) if inp(r.get("occurredAt"))]
    issues = [(i.get("issue") or i) for i in g.get("issues", []) if inp((i.get("issue") or i).get("createdAt"))]

    per_repo = defaultdict(lambda: {"prs": 0, "merged": 0, "reviews": 0})
    for p in prs:
        per_repo[repo(p)]["prs"] += 1
        per_repo[repo(p)]["merged"] += bool(p.get("mergedAt"))
    for r in reviews:
        per_repo[repo(r)]["reviews"] += 1
    visible = {repo(n) for n in prs + reviews if shown(n)}
    top_repos = sorted(({"name": k} | v for k, v in per_repo.items() if k in visible),
                       key=lambda r: (-(r["prs"] + r["reviews"]), r["name"].lower()))
    ref = lambda p: {"repo": repo(p), "number": p.get("number"), "title": p.get("title"), "hours": p["hours"],
                     "date": p["createdAt"][:10]}
    public_merged = sorted((p for p in merged if shown(p)), key=lambda p: (p["hours"], p["createdAt"]))
    states = Counter(((r.get("pullRequestReview") or {}).get("state") or "COMMENTED").lower() for r in reviews)
    cal_counts = {d["date"]: d["count"] for d in g.get("calendar", []) if inp(d["date"]) and d["count"]}
    cal_levels = {d["date"]: GH_LEVELS[d["level"]] for d in g.get("calendar", []) if d.get("level") in GH_LEVELS}
    return {
        "available": True, "source": "github", "login": g.get("login"),
        "total": total, "breakdown": breakdown, "non_commit": non_commit, "non_commit_pct": pct(non_commit, total),
        "calendar": _day_stats(period, cal_counts, cal_levels) if g.get("calendar") else None,
        "prs": {"opened": len(prs), "merged": len(merged), "merge_rate_pct": pct(len(merged), len(prs)),
                "avg_hours_to_merge": round(statistics.mean(hours), 1) if hours else None,
                "median_hours_to_merge": round(statistics.median(hours), 1) if hours else None,
                "by_month": by_month, "fastest": ref(public_merged[0]) if public_merged else None,
                "slowest": ref(public_merged[-1]) if len(public_merged) > 1 else None},
        "reviews": {"total": len(reviews), "per_pr": round(len(reviews) / len(prs), 2) if prs else None,
                    "by_state": [{"state": s, "count": c} for s, c in sorted(states.items(), key=lambda kv: (-kv[1], kv[0]))],
                    "approved": states.get("approved", 0), "changes_requested": states.get("changes_requested", 0)},
        "issues": {"opened": len(issues), "closed": sum(1 for i in issues if i.get("closedAt"))},
        "repos": {"count": len(per_repo), "private_hidden": len(set(per_repo) - visible), "top": top_repos[:8]},
    }


def _months(period) -> list[str]:
    s, e = dt.date.fromisoformat(period["start"]), dt.date.fromisoformat(period["end"])
    m, out = dt.date(s.year, s.month, 1), []
    while m <= e:
        out.append(m.strftime("%Y-%m"))
        m = dt.date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    return out


YOY_KEYS = [("commits", "totals.commits"), ("lines_added", "totals.lines_added"), ("lines_deleted", "totals.lines_deleted"),
            ("active_days", "totals.active_days"), ("repos_active", "totals.repos_active"),
            ("longest_streak", "calendar.longest_streak.days"), ("night_pct", "time.night_pct"),
            ("weekend_pct", "time.weekend_pct"), ("ai_assisted_pct", "ai.assisted_pct"),
            ("conventional_pct", "messages.conventional_pct"), ("contributions", "contributions.total"),
            ("prs_opened", "contributions.prs.opened"), ("reviews", "contributions.reviews.total")]


def get_path(d, path):
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
        if part.startswith("["):
            idx = int(part[1:-1])
            if not isinstance(d, list) or idx >= len(d):
                return None
            d = d[idx]
        else:
            if not isinstance(d, dict) or part not in d:
                return None
            d = d[part]
    return d


def _yoy(ds, prev, show_ai):
    if not prev:
        return None
    deltas = {}
    for key, path in YOY_KEYS:
        if key == "ai_assisted_pct" and not show_ai:
            continue
        a, b = get_path(prev, path), get_path(ds, path)
        if a is None or b is None:
            continue
        deltas[key] = {"previous": a, "current": b, "delta": round(b - a, 1),
                       "pct": round(100.0 * (b - a) / a, 1) if a else None}
    pl = (get_path(prev, "languages.top[0].name"), get_path(ds, "languages.top[0].name"))
    return {"previous_label": prev["period"]["label"], "previous_schema": prev.get("schema_version"),
            "deltas": deltas, "top_language": {"previous": pl[0], "current": pl[1]}}


INSIGHTS = [
    # id, ref, baseline (value/baseline = score); heuristics documented in dataset-schema.md
    ("night_owl", "time.night_pct", 10), ("early_bird", "time.early_pct", 15),
    ("weekend_warrior", "time.weekend_pct", 15), ("streak", "calendar.longest_streak.days", 7),
    ("consistency", "calendar.active_days_pct", 40), ("ai_assisted", "ai.assisted_pct", 20),
    ("polyglot", "languages.count", 4), ("conventional", "messages.conventional_pct", 50),
    ("fixer", "messages.fix_pct", 25), ("focus", "repos.top[0].share_pct", 60),
    ("explorer", "totals.repos_active", 5), ("big_commit", "highlights.biggest_commit.churn", 1000),
    ("social", "collaboration.coauthor_count", 2), ("team_player", "collaboration.people_count", 5),
    ("long_break", "calendar.longest_break.days", 21),
    ("beyond_commits", "contributions.non_commit_pct", 30), ("pr_author", "contributions.prs.opened", 40),
    ("reviewer", "contributions.reviews.per_pr", 1),
]


def _insights(ds, show_ai):
    rows = []
    for iid, ref, base in INSIGHTS:
        if ref.startswith("ai.") and not show_ai:
            continue
        v = get_path(ds, ref)
        if isinstance(v, (int, float)) and v > 0:
            rows.append({"id": iid, "ref": ref, "value": v, "baseline": base, "score": round(v / base, 2)})
    busiest, avg = get_path(ds, "calendar.busiest_day.count"), ds["totals"]["avg_commits_per_active_day"]
    if busiest and avg:
        rows.append({"id": "marathon_day", "ref": "calendar.busiest_day.count", "value": busiest,
                     "baseline": round(avg * 3, 2), "score": round(busiest / (avg * 3), 2)})
    t = ds["totals"]
    if t["lines_added"]:
        r = round(100.0 * t["lines_deleted"] / t["lines_added"], 1)
        rows.append({"id": "cleaner", "ref": "totals.lines_deleted", "value": r, "baseline": 60, "score": round(r / 60, 2)})
    if ds.get("yoy"):
        for key in ("commits", "active_days", "ai_assisted_pct", "night_pct", "contributions"):  # ai only when shown (see _yoy)
            dd = ds["yoy"]["deltas"].get(key)
            if dd and dd.get("pct") is not None:
                rows.append({"id": f"yoy_{key}", "ref": f"yoy.deltas.{key}.pct", "value": dd["pct"],
                             "baseline": 25, "score": round(abs(dd["pct"]) / 25, 2)})
    rows.sort(key=lambda r: (-r["score"], r["id"]))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="wrapped.config.json")
    ap.add_argument("--raw")
    ap.add_argument("--out")
    ap.add_argument("--previous", help="previous dataset.json for year-over-year (default: <output_dir>/<year-1>/dataset.json)")
    a = ap.parse_args()
    cfg = C.load_config(a.config)
    base = Path(a.config).resolve().parent
    od = C.out_dir(cfg, base)
    raw = Path(a.raw) if a.raw else od / "raw"
    out = Path(a.out) if a.out else od / "dataset.json"
    prev = None
    prev_path = Path(a.previous) if a.previous else None
    label = cfg["period"]["label"]
    if not prev_path and re.fullmatch(r"\d{4}", label):
        cand = od.parent / str(int(label) - 1) / "dataset.json"
        prev_path = cand if cand.exists() else None
    if prev_path and prev_path.exists():
        prev = C.read_json(prev_path)
    ds = build(cfg, raw, prev)
    C.write_json(out, ds)
    print(f"dataset -> {out}  commits={ds['totals']['commits']} repos={ds['totals']['repos_active']} "
          f"days={ds['totals']['active_days']} schema={ds['schema_version']}")


if __name__ == "__main__":
    main()
