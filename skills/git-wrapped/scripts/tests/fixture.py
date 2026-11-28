"""Synthetic fixture repos for the tests (created ONLY inside a temporary directory).

Commits are written with `git fast-import`, so dates, offsets, authors, trailers and file
contents are exact and hashes are reproducible. This helper is test scaffolding: it is the
only code in the skill that creates repositories, and it never touches a path outside the
temp root it is given. Expected values derived from this spec live in test_pipeline.py.
"""
from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

ANA = ("Ana Dev", "ana@example.com")
ANA_WORK = ("Ana Dev", "ana@work.example")      # mapped to ANA by alpha/.mailmap
ALICE = ("Alice Smith", "alice@example.com")
BOB = ("Bob Builder", "bob@example.com")
CAROL = ("Carol Jones", "carol@example.com")
DEPENDABOT = ("dependabot[bot]", "49699333+dependabot[bot]@users.noreply.github.com")

CLAUDE_TRAILER = "Co-Authored-By: Claude <noreply@anthropic.com>"
COPILOT_TRAILER = "Co-authored-by: Copilot <175728472+Copilot@users.noreply.github.com>"


def L(prefix: str, n: int, start: int = 0) -> list[str]:
    return [f"{prefix} line {i}" for i in range(start, start + n)]


def remove_tree(path: Path) -> None:
    """rmtree that also removes git's read-only pack files on Windows."""
    import shutil
    import stat

    def retry(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if Path(path).exists():
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=retry)
        else:
            shutil.rmtree(path, onerror=retry)


def isolated_env(root: Path) -> dict:
    """Environment that ignores the developer's global/system git config."""
    cfg = root / "empty.gitconfig"
    cfg.write_text("[user]\n\tname = Fixture\n\temail = fixture@example.invalid\n", encoding="utf-8")
    return dict(os.environ, GIT_CONFIG_GLOBAL=str(cfg), GIT_CONFIG_NOSYSTEM="1",
                GIT_TERMINAL_PROMPT="0", LANG="C", LC_ALL="C")


def _ts(iso: str) -> str:
    d = dt.datetime.fromisoformat(iso)
    off = d.utcoffset()
    mins = int(off.total_seconds() // 60)
    sign = "+" if mins >= 0 else "-"
    mins = abs(mins)
    return f"{int(d.timestamp())} {sign}{mins // 60:02d}{mins % 60:02d}"


class Repo:
    def __init__(self, path: Path, env: dict):
        self.path, self.env = path, env
        self.files: dict[str, bytes] = {}
        self.stream: list[bytes] = []
        self.mark = 0

    def git(self, *args, input=None):
        subprocess.run(["git", "-C", str(self.path), *args], check=True, env=self.env, input=input,
                       stdout=subprocess.DEVNULL)

    def commit(self, who, date, msg, ops=(), branch="main", parents=None, committer_date=None, trailers=()):
        """ops: ('w', path, lines|bytes) write/replace, ('a', path, lines) append, ('t', path, n) truncate n
        lines from the end, ('d', path) delete, ('r', old, new) rename."""
        self.mark += 1
        body = msg.strip("\n") + "\n"
        if trailers:
            body += "\n" + "\n".join(trailers) + "\n"
        data = body.encode()
        out = [f"commit refs/heads/{branch}", f"mark :{self.mark}",
               f"author {who[0]} <{who[1]}> {_ts(date)}",
               f"committer {who[0]} <{who[1]}> {_ts(committer_date or date)}",
               f"data {len(data)}"]
        chunks = [("\n".join(out) + "\n").encode() + data]
        if parents:
            chunks.append(f"from {parents[0]}\n".encode())
            for p in parents[1:]:
                chunks.append(f"merge {p}\n".encode())
        for op in ops:
            kind, path = op[0], op[1]
            if kind == "d":
                self.files.pop(path)
                chunks.append(f"D {path}\n".encode())
                continue
            if kind == "r":
                self.files[op[2]] = self.files.pop(path)
                chunks.append(f"R {path} {op[2]}\n".encode())
                continue
            if kind == "w":
                content = op[2] if isinstance(op[2], bytes) else ("\n".join(op[2]) + "\n").encode()
            elif kind == "a":
                content = self.files[path] + ("\n".join(op[2]) + "\n").encode()
            elif kind == "t":
                lines = self.files[path].decode().splitlines()
                content = ("\n".join(lines[: len(lines) - op[2]]) + "\n").encode()
            else:
                raise ValueError(kind)
            self.files[path] = content
            chunks.append(f"M 100644 inline {path}\ndata {len(content)}\n".encode() + content + b"\n")
        self.stream.append(b"".join(chunks) + b"\n")
        return f":{self.mark}"

    def flush(self):
        self.git("fast-import", "--quiet", input=b"".join(self.stream))
        self.stream = []


def build_fixture(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    env = isolated_env(root)
    repos = root / "repos"
    repos.mkdir(exist_ok=True)

    def init(name):
        p = repos / name
        subprocess.run(["git", "init", "-q", "--initial-branch=main", str(p)], check=True, env=env)
        return Repo(p, env)

    # ---------------------------------------------------------------- alpha (GitHub)
    a = init("alpha")
    a.commit(ANA, "2025-12-31T23:30:00+01:00", "chore: init project",
             [("w", "README.md", L("readme", 10)), ("w", ".mailmap", ["Ana Dev <ana@example.com> <ana@work.example>"])])
    a.commit(ANA_WORK, "2026-01-01T00:30:00+02:00", "feat: add parser", [("w", "src/parser.py", L("parser", 120))])
    a.commit(ANA, "2026-01-02T10:00:00+01:00", "fix: handle empty input",
             [("t", "src/parser.py", 2), ("a", "src/parser.py", L("fix", 5))], trailers=[f"Co-authored-by: {BOB[0]} <{BOB[1]}>"])
    a.commit(ANA, "2026-01-03T23:15:00+01:00", "feat(ui): add dashboard component\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)",
             [("w", "web/app.ts", L("app", 80)), ("w", "web/app.test.ts", L("test", 40)),
              ("w", "package-lock.json", L("lock", 3000)), ("w", "node_modules/x/index.js", L("nm", 50)),
              ("w", "assets/logo.png", b"\x89PNG\r\n\x1a\n\x00\x00binary\x00data")],
             trailers=[CLAUDE_TRAILER])
    main_tip = a.commit(ANA, "2026-01-04T11:00:00+01:00", "refactor: rename parser module", [("r", "src/parser.py", "src/core/parser.py")])
    feat = a.commit(ALICE, "2026-01-05T08:00:00+01:00", "add docs", [("w", "docs/guide.md", L("guide", 30))],
                    branch="feature", parents=[main_tip])
    a.commit(ANA, "2026-01-05T09:00:00+01:00", "Merge branch 'feature'", [("w", "docs/guide.md", L("guide", 30))],
             parents=[main_tip, feat])
    a.commit(ANA, "2026-02-10T14:00:00+01:00", "vendor: import big dataset", [("w", "src/generated_tables.py", L("tbl", 6000))])
    a.commit(ALICE, "2026-02-11T15:30:00+01:00", "feat: alice work", [("w", "src/alice.py", L("alice", 20))],
             trailers=[f"Co-authored-by: {ANA[0]} <{ANA[1]}>"])
    a.commit(ANA, "2026-03-01T03:00:00+01:00", "cleanup: remove legacy",
             [("t", "src/core/parser.py", 50), ("a", "src/core/parser.py", L("new", 10)), ("d", "web/app.test.ts")])
    a.commit(ANA, "2026-03-02T10:00:00+01:00", "docs: update readme", [("a", "README.md", L("more", 5))])
    a.flush()
    a.git("remote", "add", "origin", "https://github.com/acme/alpha.git")
    a.git("reset", "-q", "--hard", "main")

    # ---------------------------------------------------------------- beta (GitLab)
    b = init("beta")
    b.commit(ANA, "2026-03-07T22:00:00-05:00", "feat: initial go service", [("w", "main.go", L("go", 200))])
    b.commit(ANA, "2026-03-08T02:30:00-05:00", "fix: typo", [("t", "main.go", 1), ("a", "main.go", ["typo fixed"])])
    b.commit(BOB, "2026-03-09T10:00:00+01:00", "feat: bob", [("w", "bob.go", L("bob", 15))])
    b.commit(CAROL, "2026-03-09T12:00:00+01:00", "docs: carol", [("w", "README.md", L("carol", 3))])
    b.commit(ANA, "2026-03-10T09:00:00+01:00", "wip", [("a", "main.go", L("wip", 30))], trailers=[COPILOT_TRAILER])
    b.commit(DEPENDABOT, "2026-03-11T09:30:00+01:00", "chore(deps): bump module", [("w", "go.mod", ["module beta", "go 1.22"])])
    b.flush()
    b.git("remote", "add", "origin", "git@gitlab.com:team/beta.git")
    b.git("reset", "-q", "--hard", "main")

    # ---------------------------------------------------------------- alpha clone (same remote, extra branch)
    clone = repos / "alpha-clone"
    subprocess.run(["git", "clone", "-q", str(repos / "alpha"), str(clone)], check=True, env=env)
    c = Repo(clone, env)
    c.git("remote", "set-url", "origin", "https://github.com/acme/alpha.git")
    c.commit(ANA, "2026-03-10T20:00:00+01:00",
             "feat: experiment in clone with a very long subject line that goes on and on to be the longest message",
             [("w", "exp.py", L("exp", 7))], branch="local-exp", parents=["refs/heads/main^0"])
    c.flush()

    # ---------------------------------------------------------------- gamma (local only, nested one level deeper)
    g = Repo(repos / "nested" / "gamma", env)
    (repos / "nested").mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q", "--initial-branch=main", str(g.path)], check=True, env=env)
    g.commit(ANA, "2025-06-01T12:00:00+02:00", "init", [("w", "Cargo.toml", ["[package]", "name = \"gamma\""])])
    g.commit(ANA, "2026-06-15T12:00:00+02:00", "fix: rebased later", [("w", "src/lib.rs", L("lib", 12))],
             committer_date="2027-01-02T10:00:00+01:00")
    g.commit(ANA, "2026-12-31T23:59:00+01:00", "feat: rust tool", [("w", "src/main.rs", L("main", 50))],
             committer_date="2027-01-02T10:05:00+01:00")
    g.commit(ANA, "2027-01-01T00:10:00+01:00", "chore: next year", [("w", "NOTES.txt", ["2027"])],
             committer_date="2027-01-02T10:10:00+01:00")
    g.flush()
    g.git("reset", "-q", "--hard", "main")

    return {"root": root, "repos": repos, "env": env}
