"""Shared helpers for git-wrapped: read-only git runner, config, identity, exclusions.

Python stdlib only. Every external command goes through `validate_git_args` /
`validate_cli_args` before it is executed; anything outside the allow-list raises.
"""
from __future__ import annotations

import datetime as dt
import fnmatch
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
REFS_DIR = SKILL_DIR / "references"
TEMPLATES_DIR = SKILL_DIR / "templates"
SCHEMA_VERSION = "2.0.0"
GENERATOR_VERSION = "1.2.0"

# --------------------------------------------------------------------------------------
# Read-only allow-list
# --------------------------------------------------------------------------------------

ALLOWED_GIT_SUBCOMMANDS = frozenset({
    "log", "rev-list", "shortlog", "for-each-ref", "show", "cat-file", "ls-files",
    "ls-tree", "diff", "rev-parse", "config", "count-objects", "version",
})
# `-c key=value` overrides only for these keys (lower-case). They change output format,
# never on-disk state.
ALLOWED_GIT_C_KEYS = frozenset({
    "core.quotepath", "log.showsignature", "color.ui", "core.commitgraph", "log.mailmap",
    "i18n.logoutputencoding", "core.pager",
})
CONFIG_READ_FLAGS = frozenset({"--get", "--get-all", "--get-regexp"})
CONFIG_WRITE_FLAGS = frozenset({
    "--add", "--unset", "--unset-all", "--replace-all", "--edit", "-e", "--rename-section",
    "--remove-section", "--global", "--system", "--worktree", "--file", "-f", "--blob",
})
# Options that would write files or run external programs.
FORBIDDEN_ARG_PREFIXES = ("--output", "--ext-diff", "--textconv", "--exec", "--upload-pack")
DIFF_REQUIRED_FLAGS = frozenset({"--stat", "--numstat", "--shortstat", "--name-only", "--name-status"})


class UnsafeCommand(ValueError):
    """Raised when a command is not on the read-only allow-list."""


def validate_git_args(args: list[str]) -> str:
    """Validate a git argv (without the leading 'git'). Returns the subcommand."""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-C":
            if i + 1 >= len(args):
                raise UnsafeCommand("-C without path")
            i += 2
            continue
        if a == "-c":
            if i + 1 >= len(args):
                raise UnsafeCommand("-c without key=value")
            key = args[i + 1].split("=", 1)[0].lower()
            if key not in ALLOWED_GIT_C_KEYS:
                raise UnsafeCommand(f"-c {key} is not allowed")
            i += 2
            continue
        if a in ("--no-pager", "--literal-pathspecs", "--no-optional-locks"):
            i += 1
            continue
        if a.startswith("-"):
            raise UnsafeCommand(f"global option {a} is not allowed")
        break
    if i >= len(args):
        raise UnsafeCommand("missing git subcommand")
    sub, rest = args[i], args[i + 1:]
    if sub not in ALLOWED_GIT_SUBCOMMANDS:
        raise UnsafeCommand(f"git {sub} is not on the read-only allow-list")
    opts = rest[: rest.index("--")] if "--" in rest else rest
    for a in opts:
        low = a.lower()
        if any(low.startswith(p) for p in FORBIDDEN_ARG_PREFIXES) and not low.startswith("--no-"):
            raise UnsafeCommand(f"option {a} is not allowed")
    if sub == "config":
        if not CONFIG_READ_FLAGS.intersection(opts):
            raise UnsafeCommand("git config requires --get, --get-all or --get-regexp")
        bad = CONFIG_WRITE_FLAGS.intersection(opts)
        if bad:
            raise UnsafeCommand(f"git config {sorted(bad)[0]} is not allowed")
        positional = [o for o in opts if not o.startswith("-")]
        if positional and positional[0] in ("set", "unset", "edit", "rename-section", "remove-section"):
            raise UnsafeCommand("git config subcommand writes configuration")
    if sub == "diff" and not DIFF_REQUIRED_FLAGS.intersection(opts):
        raise UnsafeCommand("git diff only allowed with --stat/--numstat/--shortstat/--name-only")
    return sub


ALLOWED_CLI = {
    # program: list of allowed argv prefixes
    "gh": [["auth", "status"], ["api", "graphql"], ["api", "user"]],
    "glab": [["auth", "status"], ["api"]],
    "az": [["account", "show"], ["repos", "pr", "list"], ["extension", "show"]],
}
# Default install locations, for a CLI installed during this session (the PATH of an already
# open terminal is not refreshed). `shutil.which` also resolves az.cmd on Windows.
KNOWN_CLI_PATHS = {
    "gh": [r"C:\Program Files\GitHub CLI\gh.exe", "/opt/homebrew/bin/gh", "/usr/local/bin/gh", "/usr/bin/gh"],
    "glab": [r"C:\Program Files\glab\glab.exe", r"C:\Program Files (x86)\glab\glab.exe",
             "/opt/homebrew/bin/glab", "/usr/local/bin/glab", "/usr/bin/glab"],
    "az": [r"C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd",
           r"C:\Program Files (x86)\Microsoft SDKs\Azure\CLI2\wbin\az.cmd",
           "/opt/homebrew/bin/az", "/usr/local/bin/az", "/usr/bin/az"],
}


def find_cli(program: str) -> str | None:
    return shutil.which(program) or next((p for p in KNOWN_CLI_PATHS.get(program, []) if Path(p).exists()), None)
# `gh api repos/<owner>/<name>/commits/<sha> [--paginate]`: GET of one commit (files + line counts).
GH_COMMIT_DETAIL = re.compile(r"^repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/commits/[0-9a-f]{40}$")


def validate_cli_args(program: str, args: list[str]) -> None:
    is_commit_get = len(args) >= 2 and args[0] == "api" and GH_COMMIT_DETAIL.match(args[1])
    if program == "gh" and is_commit_get and all(a == "--paginate" for a in args[2:]):
        return
    prefixes = ALLOWED_CLI.get(program)
    if prefixes is None:
        raise UnsafeCommand(f"{program} is not allowed")
    if not any(args[: len(p)] == p for p in prefixes):
        raise UnsafeCommand(f"{program} {' '.join(args[:3])} is not allowed")
    joined = " ".join(args).lower()
    if program in ("gh", "glab"):
        for i, a in enumerate(args):
            if a in ("-X", "--method") and i + 1 < len(args) and args[i + 1].upper() != "GET":
                raise UnsafeCommand("only GET / GraphQL queries are allowed")
        if re.search(r"\bmutation\b", joined):
            raise UnsafeCommand("GraphQL mutations are not allowed")
        if program == "gh" and args[:2] == ["api", "graphql"]:
            pass
        elif program == "gh" and any(a.startswith(("-f", "-F", "--field", "--raw-field", "--input")) for a in args[2:]):
            raise UnsafeCommand("gh api with fields implies POST; only graphql may use fields")
        if program == "glab" and any(a.startswith(("-f", "-F", "--field", "--raw-field", "--input")) for a in args[1:]):
            raise UnsafeCommand("glab api with fields implies POST")


# --------------------------------------------------------------------------------------
# Runner with audit log
# --------------------------------------------------------------------------------------

GIT_GLOBAL = ["-c", "core.quotepath=false", "-c", "log.showSignature=false", "-c", "color.ui=never", "--no-pager"]
GIT_ENV = {
    "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "PAGER": "cat",
    "LANG": "C", "LC_ALL": "C", "GIT_ASKPASS": "", "SSH_ASKPASS": "",
}


class Runner:
    """Runs validated commands and keeps an audit trail of every invocation."""

    def __init__(self, git: str = "git"):
        self.git = git
        self.audit: list[dict] = []
        self._lock = threading.Lock()
        self.env = dict(os.environ, **GIT_ENV)

    def _record(self, program, argv, rc, started, label):
        with self._lock:
            self.audit.append({"program": program, "argv": argv, "rc": rc, "label": label,
                               "ms": round((time.perf_counter() - started) * 1000)})

    def git_argv(self, repo: str | None, args: list[str]) -> list[str]:
        argv = (["-C", repo] if repo else []) + GIT_GLOBAL + args
        validate_git_args(argv)
        return argv

    def git_text(self, repo: str | None, args: list[str], label: str = "") -> tuple[int, str, str]:
        argv = self.git_argv(repo, args)
        t = time.perf_counter()
        p = subprocess.run([self.git] + argv, stdin=subprocess.DEVNULL, capture_output=True, env=self.env)
        self._record("git", argv, p.returncode, t, label)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")

    def git_stream(self, repo: str, args: list[str], sink, stdin_text: str | None = None,
                   on_chunk=None, label: str = "") -> tuple[int, str]:
        """Stream stdout to `sink` (binary file) in 64 KiB chunks; optional per-chunk callback."""
        argv = self.git_argv(repo, args)
        t = time.perf_counter()
        p = subprocess.Popen([self.git] + argv, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env)
        err_buf: list[bytes] = []
        te = threading.Thread(target=lambda: err_buf.append(p.stderr.read()), daemon=True)
        te.start()
        if stdin_text is not None:
            def feed():
                try:
                    p.stdin.write(stdin_text.encode())
                finally:
                    p.stdin.close()
            threading.Thread(target=feed, daemon=True).start()
        for chunk in iter(lambda: p.stdout.read(1 << 16), b""):
            sink.write(chunk)
            if on_chunk:
                on_chunk(chunk)
        rc = p.wait()
        te.join()
        self._record("git", argv, rc, t, label)
        return rc, b"".join(err_buf).decode("utf-8", "replace")

    def cli_json(self, program: str, args: list[str], label: str = ""):
        validate_cli_args(program, args)
        t = time.perf_counter()
        exe = find_cli(program)
        try:
            if not exe:
                raise FileNotFoundError(program)
            p = subprocess.run([exe] + args, stdin=subprocess.DEVNULL, capture_output=True, env=self.env)
        except FileNotFoundError:
            self._record(program, args, 127, t, label)
            return 127, None, f"{program} not found"
        self._record(program, args, p.returncode, t, label)
        out = p.stdout.decode("utf-8", "replace")
        try:
            data = json.loads(out) if out.strip() else None
        except json.JSONDecodeError:
            data = out
        return p.returncode, data, p.stderr.decode("utf-8", "replace")

    def write_audit(self, path: Path):
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            for rec in self.audit:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------------------

def load_ref(name: str):
    with open(REFS_DIR / name, encoding="utf-8") as f:
        return json.load(f)


DEFAULT_CONFIG = {
    "config_version": 1,
    "period": None,  # {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD", "label": "2026"}
    "identity": {"emails": [], "names": []},
    "sources": {"scan": [], "depth": 3, "repos": [], "all_disks": False},
    "enrich": {"enabled": False, "platforms": ["github", "gitlab", "azure"], "remote_commits": True},
    "outputs": ["card-vertical", "card-horizontal", "card-square", "report-html", "report-md"],
    "theme": "both",
    "lang": "es",
    "privacy": {"anonymize_private": True, "public_repos": []},
    "exclude": {"repos": [], "paths": None, "extra_paths": []},
    "ai_patterns_extra": [],
    "show_ai": False,
    "display_name": None,
    "avatar": None,
    "workers": None,
    "output_dir": "out",
}


def _merge(base, override):
    if isinstance(base, dict) and isinstance(override, dict):
        out = dict(base)
        for k, v in override.items():
            out[k] = _merge(base.get(k), v) if k in base else v
        return out
    return override if override is not None else base


def year_period(year: int) -> dict:
    return {"start": f"{year}-01-01", "end": f"{year}-12-31", "label": str(year)}


def load_config(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        user = json.load(f)
    cfg = _merge(DEFAULT_CONFIG, user)
    if not cfg["period"]:
        cfg["period"] = year_period(dt.date.today().year)
    p = cfg["period"]
    dt.date.fromisoformat(p["start"]); dt.date.fromisoformat(p["end"])
    if p["start"] > p["end"]:
        raise ValueError("period.start must be <= period.end")
    p.setdefault("label", p["start"][:4] if p["start"][:4] == p["end"][:4] else f"{p['start']}_{p['end']}")
    if not cfg["identity"]["emails"] and not cfg["identity"]["names"]:
        raise ValueError("identity.emails or identity.names must not be empty")
    if cfg["exclude"]["paths"] is None:
        cfg["exclude"]["paths"] = load_ref("exclusions.json")["paths"]
    cfg["exclude"]["paths"] = list(cfg["exclude"]["paths"]) + list(cfg["exclude"].get("extra_paths") or [])
    if cfg["theme"] not in ("dark", "light", "both"):
        raise ValueError("theme must be dark, light or both")
    if not isinstance(cfg["lang"], str) or not re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*", cfg["lang"]):
        raise ValueError("lang must be a language code such as es, en, fr or pt-BR")
    return cfg


def out_dir(cfg: dict, base: Path | None = None) -> Path:
    root = Path(cfg.get("output_dir") or "out")
    if base and not root.is_absolute():
        root = base / root
    return root / cfg["period"]["label"]


# --------------------------------------------------------------------------------------
# Period / identity / parsing helpers
# --------------------------------------------------------------------------------------

def since_arg(period: dict) -> str:
    d = dt.date.fromisoformat(period["start"]) - dt.timedelta(days=2)
    return d.isoformat()


def in_period(author_iso: str, period: dict) -> bool:
    """`author_iso` is %aI (author local time + offset); compare its local calendar date."""
    day = author_iso[:10]
    return period["start"] <= day <= period["end"]


class Identity:
    def __init__(self, emails, names):
        self.emails = {e.strip().lower() for e in emails if e.strip()}
        self.names = {n.strip().lower() for n in names if n.strip()}

    def matches(self, *pairs) -> bool:
        """pairs: (name, email) tuples, e.g. mailmapped and raw."""
        for name, email in pairs:
            if email and email.strip().lower() in self.emails:
                return True
            if name and name.strip().lower() in self.names:
                return True
        return False


META_FORMAT = ("--pretty=format:%x1e%H%x1f%P%x1f%aN%x1f%aE%x1f%an%x1f%ae%x1f%aI%x1f%cI"
               "%x1f%(trailers:unfold,separator=%x1d)%x1f%B")
META_FIELDS = ("hash", "parents", "name", "email", "raw_name", "raw_email", "author_date",
               "commit_date", "trailers", "message")


def iter_records(chunks, sep=b"\x1e"):
    """Yield complete records (bytes) split on `sep` from an iterable of byte chunks."""
    buf = b""
    for chunk in chunks:
        buf += chunk
        parts = buf.split(sep)
        buf = parts.pop()
        for part in parts:
            if part.strip():
                yield part
    if buf.strip():
        yield buf


def iter_file_records(path: Path):
    with open(path, "rb") as f:
        yield from iter_records(iter(lambda: f.read(1 << 16), b""))


def parse_meta_record(rec: bytes) -> dict | None:
    fields = rec.decode("utf-8", "replace").split("\x1f", len(META_FIELDS) - 1)
    if len(fields) < len(META_FIELDS):
        return None
    d = dict(zip(META_FIELDS, fields))
    d["hash"] = d["hash"].strip()
    d["parents"] = d["parents"].split()
    d["trailers"] = [t.strip() for t in d["trailers"].split("\x1d") if t.strip()]
    d["message"] = d["message"].strip("\n").replace("\r\n", "\n")
    return d


BOT = re.compile(r"\[bot\]|\bbot@|dependabot|renovate|github-actions|gitlab-bot|snyk-bot|semantic-release|greenkeeper", re.I)
COAUTHOR = re.compile(r"^co-authored-by:\s*(.*?)\s*<([^>]*)>", re.I)


def is_user_commit(rec: dict, identity: Identity) -> bool:
    return identity.matches((rec["name"], rec["email"]), (rec["raw_name"], rec["raw_email"]))


# --------------------------------------------------------------------------------------
# Exclusions
# --------------------------------------------------------------------------------------

class PathFilter:
    """Gitignore-like subset: `dir/` = directory anywhere; pattern with '/' = full path glob
    (supports **); otherwise basename glob. Case-insensitive."""

    def __init__(self, patterns):
        self.patterns = list(patterns)
        self.dirs, self.paths, self.names = set(), [], []
        for p in self.patterns:
            p = p.strip()
            if not p:
                continue
            if p.endswith("/"):
                self.dirs.add(p.rstrip("/").lower())
            elif "/" in p:
                self.paths.append(_glob_to_re(p.lower()))
            else:
                self.names.append(p.lower())

    def excluded(self, path: str) -> bool:
        low = path.lower()
        parts = low.split("/")
        if self.dirs and any(seg in self.dirs for seg in parts[:-1]):
            return True
        base = parts[-1]
        if any(fnmatch.fnmatchcase(base, n) for n in self.names):
            return True
        return any(r.match(low) for r in self.paths)

    def pathspecs(self) -> list[str]:
        specs = [f":(exclude,glob,icase)**/{d}/**" for d in sorted(self.dirs)]
        for p in self.patterns:
            p = p.strip()
            if p and not p.endswith("/"):
                specs.append(f":(exclude,glob,icase){p}" if "/" in p else f":(exclude,glob,icase)**/{p}")
        return specs


def _glob_to_re(pat: str):
    out, i = "", 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out += "(?:.*/)?"; i += 3
        elif pat.startswith("**", i):
            out += ".*"; i += 2
        elif pat[i] == "*":
            out += "[^/]*"; i += 1
        elif pat[i] == "?":
            out += "[^/]"; i += 1
        else:
            out += re.escape(pat[i]); i += 1
    return re.compile(out + r"\Z")


_BRACE_RENAME = re.compile(r"^(.*)\{(.*) => (.*)\}(.*)$")


def unquote_path(p: str) -> str:
    if len(p) >= 2 and p[0] == '"' and p[-1] == '"':
        raw = p[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
        try:
            return raw.encode("latin-1").decode("utf-8")
        except (UnicodeDecodeError, UnicodeEncodeError):
            return raw
    return p


def resolve_rename(path: str) -> str:
    """'src/{old => new}/f.py' -> 'src/new/f.py'; 'a.py => b.py' -> 'b.py'."""
    m = _BRACE_RENAME.match(path)
    if m:
        pre, _old, new, post = m.groups()
        return re.sub(r"/{2,}", "/", pre + new + post).lstrip("/")
    if " => " in path:
        return path.split(" => ", 1)[1]
    return path


# --------------------------------------------------------------------------------------
# Remotes / platforms / slugs
# --------------------------------------------------------------------------------------

PLATFORM_LABELS = {"github": "GitHub", "gitlab": "GitLab", "bitbucket": "Bitbucket",
                   "azure": "Azure DevOps", "gitea": "Gitea", "codeberg": "Codeberg",
                   "other": "Git", "local": "Local"}


def sanitize_remote(url: str) -> str:
    """Strip credentials from https remotes."""
    return re.sub(r"^(\w+://)[^/@]+@", r"\1", url.strip())


def parse_remote(url: str | None) -> dict:
    if not url:
        return {"platform": "local", "host": None, "owner": None, "name": None, "url": None}
    url = sanitize_remote(url)
    m = re.match(r"^(?:[\w+]+://)?(?:[^@/]+@)?([^/:]+)(?::\d+)?[:/](.+?)(?:\.git)?/?$", url)
    looks_local = re.match(r"^([A-Za-z]:[\\/]|\\\\|/|\.{1,2}[\\/]|file://)", url) is not None
    if not m or looks_local or os.path.exists(url):
        return {"platform": "local", "host": None, "owner": None, "name": Path(url).name.removesuffix(".git") or None, "url": url}
    host, path = m.group(1).lower(), m.group(2)
    parts = [p for p in path.split("/") if p]
    if "dev.azure.com" in host or host.endswith("visualstudio.com"):
        platform = "azure"
        parts = [p for p in parts if p not in ("_git", "v3")]
    elif "github" in host:
        platform = "github"
    elif "gitlab" in host:
        platform = "gitlab"
    elif "bitbucket" in host:
        platform = "bitbucket"
    elif "codeberg" in host:
        platform = "codeberg"
    elif "gitea" in host or "forgejo" in host:
        platform = "gitea"
    else:
        platform = "other"
    name = parts[-1] if parts else None
    owner = "/".join(parts[:-1]) or None
    return {"platform": platform, "host": host, "owner": owner, "name": name, "url": url}


def slugify(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-._").lower()
    return s or "repo"


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=False)
        f.write("\n")


def read_json(path: Path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)
