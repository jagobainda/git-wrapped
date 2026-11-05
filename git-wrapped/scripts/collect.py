#!/usr/bin/env python3
"""collect.py - discover Git repos and run the read-only queries decided in references/git-queries.md.

  python collect.py candidates --scan DIR [--scan DIR2] [--depth 3] [--repo PATH] [--since YYYY-MM-DD]
      -> JSON on stdout: repos found, identity candidates, authenticated platform CLIs.
  python collect.py run --config wrapped.config.json
      -> out/<label>/raw/: <slug>.meta.log, <slug>.numstat.log, manifest.json, commands.jsonl
         (+ enrich.json, avatar.<ext>, people.json + avatars/ and gh-*.log for GitHub commits not present locally)

Never modifies any repository: every git call is checked against common.validate_git_args.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import fnmatch
import json
import os
import shutil
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

SKIP_DIRS = {"node_modules", ".venv", "venv", "vendor", "dist", "build", "target", "__pycache__",
             ".cache", ".idea", ".vs", ".gradle", "bin", "obj", ".next", ".terraform", "AppData",
             "$RECYCLE.BIN", "Library", ".Trash", "site-packages"}
# Whole-disk scan only: operating-system folders at the top of a disk, and tool caches full of
# third-party clones (scoop buckets, cargo/go module checkouts...).
DISK_ROOT_SKIP = {"windows", "windows.old", "program files", "program files (x86)", "programdata", "$recycle.bin",
                  "system volume information", "recovery", "perflogs", "msocache", "$windows.~bt", "$windows.~ws",
                  "$winreagent", "proc", "sys", "dev", "run", "tmp", "snap", "boot", "bin", "sbin", "lib", "lib32",
                  "lib64", "usr", "etc", "var", "private", "system", "library", "cores", "nix", "applications"}
CACHE_SKIP = {".cargo", ".rustup", ".npm", ".nuget", ".m2", ".pnpm-store", ".yarn", ".gem", ".pyenv", ".nvm",
              ".conda", "scoop", ".vscode", ".vscode-server", ".cursor", ".local"}
REFS = ["--branches", "--remotes", "--tags"]


def default_workers(cfg_workers=None) -> int:
    return cfg_workers or min(8, os.cpu_count() or 4)


# ----------------------------------------------------------------------------- discovery

def _walk(path: Path, level: int, depth: int | None, found: list[Path], skip=frozenset(), stop_at_repo=False):
    """depth=None: unlimited. stop_at_repo: do not look for nested repos inside a repo."""
    try:
        if (path / ".git").exists():
            found.append(path)
            if stop_at_repo:
                return
        if depth is not None and level >= depth:
            return
        with os.scandir(path) as it:
            children = sorted((e for e in it if e.is_dir(follow_symlinks=False)
                               and not getattr(e, "is_junction", lambda: False)()), key=lambda e: e.name)
        for e in children:
            if e.name == ".git" or e.name in SKIP_DIRS or e.name.lower() in skip:
                continue
            _walk(Path(e.path), level + 1, depth, found, skip, stop_at_repo)
    except (PermissionError, OSError):
        return


def disk_roots() -> list[Path]:
    """Local disks: fixed and removable drives on Windows, `/` elsewhere (includes /Volumes, /mnt...)."""
    if os.name != "nt":
        return [Path("/")]
    import ctypes
    k32, mask = ctypes.windll.kernel32, ctypes.windll.kernel32.GetLogicalDrives()
    drives = [f"{chr(65 + i)}:\\" for i in range(26) if mask >> i & 1]
    return [Path(d) for d in drives if k32.GetDriveTypeW(d) in (2, 3)]  # 2 removable, 3 fixed; skips network/CD


def scan_all_disks(workers: int) -> list[Path]:
    """Every repo on every local disk. Parallel per top-level folder; does not enter repos."""
    tops, found = [], []
    for root in disk_roots():
        if (root / ".git").exists():
            found.append(root)
        try:
            with os.scandir(root) as it:
                tops += [Path(e.path) for e in it if e.is_dir(follow_symlinks=False)
                         and e.name.lower() not in DISK_ROOT_SKIP and e.name not in SKIP_DIRS]
        except OSError:
            continue

    def walk(top):
        out: list[Path] = []
        _walk(top, 0, None, out, CACHE_SKIP, stop_at_repo=True)
        return out
    with cf.ThreadPoolExecutor(max(workers, 8)) as ex:
        for part in ex.map(walk, sorted(tops)):
            found += part
    return found


def _excluded_repo(info: dict, patterns: list[str]) -> bool:
    keys = [info["name"], info["slug"], info["path"].replace("\\", "/")]
    if info.get("remote"):
        keys.append(info["remote"])
    return any(fnmatch.fnmatch(k.lower(), p.lower()) for p in patterns for k in keys if k)


def discover(scan: list[str], depth: int, explicit: list[str], runner: C.Runner, workers: int,
             exclude: list[str], warnings: list[str], all_disks: bool = False) -> list[dict]:
    found: list[Path] = scan_all_disks(workers) if all_disks else []
    for root in scan:
        root_p = Path(os.path.expanduser(root))
        if not root_p.is_dir():
            warnings.append(f"scan path not found: {root}")
            continue
        _walk(root_p.resolve(), 0, depth, found)
    for r in explicit:
        p = Path(os.path.expanduser(r))
        if p.is_dir():
            found.append(p.resolve())
        else:
            warnings.append(f"repo path not found: {r}")

    def inspect(p: Path):
        rc, out, err = runner.git_text(str(p), ["rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"], "discover")
        if rc != 0:
            reason = "dubious ownership (skipped; safe.directory is never modified)" if "dubious ownership" in err else err.strip().splitlines()[-1:] or ["?"]
            return p, None, reason if isinstance(reason, str) else reason[0]
        lines = out.strip().splitlines()
        if len(lines) < 2:
            return p, None, "bare or unreadable repository"
        rc, url, _ = runner.git_text(lines[0], ["config", "--get", "remote.origin.url"], "remote")
        url = url.strip()
        if rc != 0 or not url:
            rc, rem, _ = runner.git_text(lines[0], ["config", "--get-regexp", r"^remote\..*\.url$"], "remote")
            cand = sorted(l.split(" ", 1)[1] for l in rem.strip().splitlines() if " " in l)
            url = cand[0] if cand else ""
        rc, _, _ = runner.git_text(lines[0], ["rev-parse", "-q", "--verify", "HEAD"], "head")
        return p, {"toplevel": lines[0], "common_dir": lines[1], "remote_url": url or None, "has_head": rc == 0}, None

    uniq = sorted({os.path.normcase(str(p)): p for p in found}.values(), key=lambda p: str(p).lower())
    with cf.ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(inspect, uniq))
    repos, seen_common = [], set()
    for p, info, err in results:
        if info is None:
            warnings.append(f"skipped {p.name}: {err}")
            continue
        key = os.path.normcase(os.path.normpath(info["common_dir"]))
        if key in seen_common:  # worktree of an already-listed repo
            continue
        seen_common.add(key)
        remote = C.parse_remote(info["remote_url"])
        top = Path(info["toplevel"])
        name = remote["name"] or top.name
        project = (f"{remote['host']}/{remote['owner']}/{remote['name']}".lower()
                   if remote["platform"] != "local" and remote["name"] else "local:" + key)
        base_slug = C.slugify(f"{remote['owner']}-{remote['name']}" if remote["owner"] and remote["platform"] != "local" else name)
        repos.append({"path": str(top), "name": name, "slug": base_slug, "project": project,
                      "remote": remote["url"], "platform": remote["platform"], "host": remote["host"],
                      "owner": remote["owner"], "has_head": info["has_head"]})
    # stable unique slugs
    repos.sort(key=lambda r: (r["slug"], r["path"].lower()))
    counts: Counter = Counter()
    for r in repos:
        counts[r["slug"]] += 1
        if counts[r["slug"]] > 1:
            r["slug"] = f"{r['slug']}-{counts[r['slug']]}"
    kept = []
    for r in repos:
        if _excluded_repo(r, exclude):
            warnings.append(f"excluded by config: {r['name']}")
        else:
            kept.append(r)
    return kept


def revs(repo: dict) -> list[str]:
    return REFS + (["HEAD"] if repo["has_head"] else [])


# ----------------------------------------------------------------------------- candidates

def cmd_candidates(args):
    runner = C.Runner()
    warnings: list[str] = []
    cfg = C.load_config(args.config) if args.config and Path(args.config).exists() and _cfg_has_identity(args.config) else None
    scan = args.scan or (cfg["sources"]["scan"] if cfg else [])
    depth = args.depth if args.depth is not None else (cfg["sources"]["depth"] if cfg else 3)
    explicit = args.repo or (cfg["sources"]["repos"] if cfg else [])
    workers = default_workers()
    all_disks = args.all_disks or bool(cfg and cfg["sources"].get("all_disks"))
    started = time.perf_counter()
    repos = discover(scan, depth, explicit, runner, workers, [], warnings, all_disks)
    scan_seconds = round(time.perf_counter() - started, 1)
    since = args.since or (C.since_arg(cfg["period"]) if cfg else f"{dt.date.today().year}-01-01")

    def shortlog(r):
        rc, out, _ = runner.git_text(r["path"], ["shortlog", "-sne", f"--since={since}"] + revs(r), "candidates")
        return r, out if rc == 0 else ""

    ids: dict = defaultdict(lambda: {"commits": 0, "repos": set()})
    with cf.ThreadPoolExecutor(workers) as ex:
        for r, out in ex.map(shortlog, repos):
            for line in out.splitlines():
                line = line.strip()
                if not line or "\t" not in line:
                    continue
                n, who = line.split("\t", 1)
                name, _, email = who.rpartition(" <")
                key = (name.strip(), email.rstrip(">").strip().lower())
                ids[key]["commits"] += int(n)
                ids[key]["repos"].add(r["name"])
    _, gmail, _ = runner.git_text(None, ["config", "--get", "user.email"], "candidates")
    _, gname, _ = runner.git_text(None, ["config", "--get", "user.name"], "candidates")
    local_emails = Counter()
    for r in repos:
        rc, e, _ = runner.git_text(r["path"], ["config", "--local", "--get", "user.email"], "candidates")
        if rc == 0 and e.strip():
            local_emails[e.strip().lower()] += 1
    ranked = sorted(ids.items(), key=lambda kv: (-kv[1]["commits"], kv[0]))
    platforms = Counter(r["platform"] for r in repos)
    out = {
        "repos_found": len(repos),
        "scan_seconds": scan_seconds,
        "repos": [{"name": r["name"], "path": r["path"], "platform": r["platform"]} for r in repos],
        "platforms": dict(sorted(platforms.items())),
        "git_config": {"email": gmail.strip() or None, "name": gname.strip() or None,
                       "repo_local_emails": dict(local_emails.most_common())},
        "identity_candidates": [{"name": k[0], "email": k[1], "commits": v["commits"], "repos": len(v["repos"])}
                                for k, v in ranked[: args.limit]],
        "cli": cli_status(runner, platforms),
        "warnings": warnings,
    }
    json.dump(out, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def _cfg_has_identity(path):
    try:
        d = C.read_json(Path(path))
        return bool(d.get("identity", {}).get("emails") or d.get("identity", {}).get("names"))
    except Exception:
        return False


def cli_status(runner: C.Runner, platforms=None) -> dict:
    status = {}
    checks = {"github": ("gh", ["auth", "status"]), "gitlab": ("glab", ["auth", "status"]),
              "azure": ("az", ["account", "show"])}
    for plat, (prog, argv) in checks.items():
        installed = C.find_cli(prog) is not None
        rc = runner.cli_json(prog, argv, "cli-status")[0] if installed else 127
        status[plat] = {"cli": prog, "installed": installed, "authenticated": rc == 0}
        if platforms is not None:
            status[plat]["repos"] = platforms.get(plat, 0)
    if status["azure"]["authenticated"]:  # `az repos` lives in the azure-devops extension
        rc = runner.cli_json("az", ["extension", "show", "--name", "azure-devops"], "cli-status")[0]
        status["azure"]["devops_extension"] = rc == 0
    return status


def cmd_preflight(_args):
    """Fast check before any question: git, platform CLIs and package managers. No scanning."""
    runner = C.Runner()
    try:
        rc, out, _ = runner.git_text(None, ["version"], "preflight")
        git = {"installed": rc == 0, "version": out.strip().removeprefix("git version ") or None}
    except FileNotFoundError:
        git = {"installed": False, "version": None}
    os_id = {"nt": "windows"}.get(os.name) or ("macos" if sys.platform == "darwin" else "linux")
    managers = [m for m in ("winget", "scoop", "choco", "brew", "apt", "dnf", "pacman", "zypper") if shutil.which(m)]
    json.dump({"os": os_id, "git": git, "cli": cli_status(runner), "package_managers": managers},
              sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


# ----------------------------------------------------------------------------- run

class MetaScanner:
    """Incrementally parses pass-1 output to pick the user's non-merge commits in the period."""

    def __init__(self, identity: C.Identity, period: dict):
        self.identity, self.period = identity, period
        self.buf = b""
        self.user_hashes: list[str] = []
        self.all_hashes: set[str] = set()
        self.records = 0

    def feed(self, chunk: bytes):
        self.buf += chunk
        parts = self.buf.split(b"\x1e")
        self.buf = parts.pop()
        for p in parts:
            self._handle(p)

    def close(self):
        if self.buf.strip():
            self._handle(self.buf)
        self.buf = b""

    def _handle(self, rec: bytes):
        if not rec.strip():
            return
        d = C.parse_meta_record(rec)
        if not d:
            return
        self.records += 1
        self.all_hashes.add(d["hash"])
        if len(d["parents"]) <= 1 and C.in_period(d["author_date"], self.period) and C.is_user_commit(d, self.identity):
            self.user_hashes.append(d["hash"])


def cmd_run(args):
    cfg = C.load_config(args.config)
    base = Path(args.config).resolve().parent
    out = Path(args.out) if args.out else C.out_dir(cfg, base)
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    runner = C.Runner()
    warnings: list[str] = []
    workers = default_workers(cfg.get("workers"))
    period = cfg["period"]
    src = cfg["sources"]
    repos = discover(src["scan"], src.get("depth", 3), src.get("repos", []), runner, workers,
                     cfg["exclude"]["repos"], warnings, src.get("all_disks", False))
    since = C.since_arg(period)

    # GitHub: profile and commits it attributes to the user, before pass 1 so that every email
    # GitHub links to the account also counts as the user's in the local repos.
    import enrich
    github_on = cfg["enrich"]["enabled"] and "github" in (cfg["enrich"].get("platforms") or [])
    viewer = enrich.github_viewer(runner) if github_on else None
    remote, extra_emails = None, []
    if github_on and viewer:
        if cfg["enrich"].get("remote_commits", True):
            def excluded(owner, name):
                info = {"name": name, "slug": C.slugify(f"{owner}-{name}"), "path": f"~github/{owner}/{name}",
                        "remote": f"https://github.com/{owner}/{name}"}
                return _excluded_repo(info, cfg["exclude"]["repos"])
            remote = enrich.github_remote_commits(runner, viewer, period, excluded, warnings)
        extra_emails = [e for e in enrich.remote_identity_emails(viewer, remote)
                        if e not in {x.lower() for x in cfg["identity"]["emails"]}]
    elif github_on:
        warnings.append("github enrichment skipped: gh is not authenticated")
    identity = C.Identity(cfg["identity"]["emails"] + extra_emails, cfg["identity"]["names"])
    if not repos and not remote:
        print("No repositories found.", file=sys.stderr)

    # Pass 1: metadata for every author (streamed to raw + scanned for user hashes)
    def pass1(r):
        scanner = MetaScanner(identity, period)
        path = raw / f"{r['slug']}.meta.log"
        with open(path, "wb") as f:
            rc, err = runner.git_stream(r["path"], ["log"] + revs(r) + [f"--since={since}", "--use-mailmap", "--date=iso-strict", C.META_FORMAT],
                                        f, on_chunk=scanner.feed, label=f"pass1:{r['slug']}")
        scanner.close()
        return r, rc, err, scanner

    with cf.ThreadPoolExecutor(workers) as ex:
        p1 = list(ex.map(pass1, repos))

    # Deterministic claim of user hashes: order by (project, path)
    order = sorted(p1, key=lambda t: (t[0]["project"], t[0]["path"].lower()))
    claimed: set[str] = set()
    plan = []
    for r, rc, err, sc in order:
        if rc != 0:
            msg = (err.strip().splitlines() or ["git log failed"])[-1]
            if "does not have any commits" not in msg:
                warnings.append(f"{r['name']}: {msg}")
        mine = [h for h in sc.user_hashes if h not in claimed]
        claimed.update(mine)
        r["meta_records"] = sc.records
        r["user_commits_seen"] = len(sc.user_hashes)
        r["user_commits_claimed"] = len(mine)
        plan.append((r, mine))
    local_hashes = set().union(*(sc.all_hashes for *_, sc in order)) if order else set()

    pathspecs = C.PathFilter(cfg["exclude"]["paths"]).pathspecs()

    def pass2(item):
        r, mine = item
        path = raw / f"{r['slug']}.numstat.log"
        with open(path, "wb") as f:
            if not mine:
                return r, 0, ""
            rc, err = runner.git_stream(r["path"], ["log", "--no-walk=unsorted", "--stdin", "-M", "--numstat", "--no-textconv",
                                                    "--no-ext-diff", "--format=%x1e%H", "--", "."] + pathspecs,
                                        f, stdin_text="\n".join(mine) + "\n", label=f"pass2:{r['slug']}")
        return r, rc, err

    with cf.ThreadPoolExecutor(workers) as ex:
        for r, rc, err in ex.map(pass2, plan):
            if rc != 0:
                warnings.append(f"{r['name']}: numstat failed: {(err.strip().splitlines() or ['?'])[-1]}")

    remote_checkouts = []
    if remote:
        remote_checkouts = enrich.write_remote_checkouts(runner, remote, local_hashes, raw, {r["slug"] for r, _ in plan},
                                                         workers, warnings)
    manifest = {
        "schema_version": C.SCHEMA_VERSION,
        "period": period,
        "since_arg": since,
        "identity": cfg["identity"],
        "identity_extra_emails": extra_emails,
        "profile": {"login": viewer["login"] if viewer else None}
                   | enrich.fetch_avatar(cfg.get("avatar"), viewer, raw, base, warnings),
        "exclude": cfg["exclude"],
        "pathspecs": pathspecs,
        "claim_order": "project, path",
        "checkouts": [{k: r[k] for k in ("slug", "name", "project", "path", "remote", "platform", "host", "owner",
                                          "meta_records", "user_commits_seen", "user_commits_claimed")}
                      | {"meta_file": f"{r['slug']}.meta.log", "numstat_file": f"{r['slug']}.numstat.log"}
                      for r, _ in plan] + remote_checkouts,
        "remote": {"repos_listed": len(remote["repos"]), "commits_listed": len(remote["commits"]),
                   "commits_added": sum(c["user_commits_claimed"] for c in remote_checkouts)} if remote else None,
        "warnings": warnings,
    }
    if github_on and viewer:
        manifest["people_file"] = enrich.github_people(runner, raw, manifest["checkouts"], identity, period, workers, warnings)
    if cfg["enrich"]["enabled"]:
        manifest["enrichment_file"] = enrich.run(cfg, manifest, runner, raw, warnings, viewer)
    C.write_json(raw / "manifest.json", manifest)
    runner.write_audit(raw / "commands.jsonl")
    bad = [a for a in runner.audit if a["program"] == "git" and not _audit_ok(a["argv"])]
    if bad:
        raise SystemExit(f"internal error: non-whitelisted git command recorded: {bad[0]}")
    total_seen = sum(r["user_commits_seen"] for r, _ in plan)
    print(json.dumps({"out": str(out), "checkouts": len(plan), "user_commits": len(claimed),
                      "duplicates_skipped": total_seen - len(claimed), "remote": manifest["remote"],
                      "identity_extra_emails": extra_emails, "avatar": bool(manifest["profile"].get("avatar_file")),
                      "commands": len(runner.audit), "warnings": warnings}, ensure_ascii=False, indent=2))


def _audit_ok(argv):
    try:
        C.validate_git_args(argv)
        return True
    except C.UnsafeCommand:
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("candidates", help="list repos and identity candidates (for the interactive setup)")
    sub.add_parser("preflight", help="check git, gh/az/glab (installed, logged in) and package managers")
    c.add_argument("--scan", action="append")
    c.add_argument("--all-disks", action="store_true", help="scan every local disk (can take a while)")
    c.add_argument("--depth", type=int)
    c.add_argument("--repo", action="append")
    c.add_argument("--since")
    c.add_argument("--config")
    c.add_argument("--limit", type=int, default=15)
    r = sub.add_parser("run", help="collect raw data for the configured period")
    r.add_argument("--config", default="wrapped.config.json")
    r.add_argument("--out", help="override output dir (default: <output_dir>/<label>)")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    {"candidates": cmd_candidates, "run": cmd_run, "preflight": cmd_preflight}[a.cmd](a)


if __name__ == "__main__":
    main()
