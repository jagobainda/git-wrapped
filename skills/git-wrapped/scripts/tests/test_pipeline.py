"""End-to-end tests on synthetic repos (temp dir only).

  python -m unittest discover -s skills/git-wrapped/scripts/tests -v
  KEEP_FIXTURE=1 ...   keeps the temp dir (outputs under <tmp>/work/out/2026/) for visual review.

Expected values are derived by hand from the commit list in fixture.py.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402
from fixture import build_fixture, remove_tree  # noqa: E402


def run_script(env, *args):
    p = subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, env=env, encoding="utf-8")
    if p.returncode != 0:
        raise AssertionError(f"{args[0]} failed:\n{p.stdout}\n{p.stderr}")
    return p.stdout


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="git-wrapped-test-"))
        fx = build_fixture(cls.tmp / "fixture")
        cls.env = dict(fx["env"], PYTHONIOENCODING="utf-8")
        cls.work = cls.tmp / "work"
        cls.work.mkdir()
        base = {
            "identity": {"emails": ["ana@example.com"], "names": []},
            "sources": {"scan": [str(fx["repos"])], "depth": 2, "repos": []},
            "privacy": {"anonymize_private": True, "public_repos": ["acme/alpha"]},
            "outputs": ["card-vertical", "card-horizontal", "card-square", "report-html", "report-md"],
            "theme": "both", "lang": "es", "output_dir": "out", "show_ai": True,
        }
        for year in (2025, 2026):
            cfg = dict(base, period={"start": f"{year}-01-01", "end": f"{year}-12-31", "label": str(year)})
            path = cls.work / f"wrapped.{year}.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            run_script(cls.env, SCRIPTS / "collect.py", "run", "--config", path)
            run_script(cls.env, SCRIPTS / "build_dataset.py", "--config", path)
        cls.cfg2026 = cls.work / "wrapped.2026.json"
        cls.out = cls.work / "out" / "2026"
        cls.ds = json.loads((cls.out / "dataset.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        if os.environ.get("KEEP_FIXTURE"):
            print(f"\n[fixture kept at {cls.tmp}]")
        else:
            remove_tree(cls.tmp)

    # ------------------------------------------------------------------ dataset exactness
    def test_totals(self):
        t = self.ds["totals"]
        self.assertEqual(t["commits"], 13)
        self.assertEqual(t["merges"], 1)
        self.assertEqual(t["lines_added"], 6560)          # the 6000-line commit counts like any other
        self.assertEqual(t["lines_deleted"], 93)
        self.assertEqual(t["files_touched"], 10)
        self.assertEqual(t["repos_active"], 3)
        self.assertEqual(t["active_days"], 12)

    def test_sources_and_dedup(self):
        s = self.ds["sources"]
        self.assertEqual(s["checkouts_scanned"], 4)
        self.assertEqual(s["repos_scanned"], 3)
        self.assertEqual(s["duplicate_user_commits_skipped"], 8)
        self.assertEqual({p["id"] for p in s["platforms"]}, {"github", "gitlab", "local"})

    def test_calendar(self):
        c = self.ds["calendar"]
        self.assertEqual(len(c["days"]), 365)
        self.assertEqual(c["longest_streak"], {"days": 4, "start": "2026-01-01", "end": "2026-01-04"})
        self.assertEqual(c["busiest_day"]["date"], "2026-03-10")
        self.assertEqual(c["busiest_day"]["count"], 2)
        self.assertEqual(c["busiest_month"], {"month": "2026-03", "commits": 6})
        self.assertEqual(c["longest_break"], {"days": 198, "after": "2026-06-15", "before": "2026-12-31"})
        day = {d["date"]: d for d in c["days"]}
        self.assertEqual(day["2026-01-01"]["count"], 1)   # 00:30+02:00 -> local date counts, not UTC
        self.assertEqual(day["2026-03-10"]["level"], 4)
        self.assertEqual(day["2026-01-02"]["level"], 2)

    def test_time(self):
        t = self.ds["time"]
        self.assertEqual(t["by_weekday"], [2, 3, 0, 2, 1, 2, 3])
        self.assertEqual(t["night_commits"], 3)
        self.assertEqual(t["night_pct"], 23.1)
        self.assertEqual(t["weekend_commits"], 5)
        self.assertEqual(t["weekend_pct"], 38.5)
        self.assertEqual(t["peak_hour"], 10)
        self.assertEqual(t["peak_weekday"], 1)
        self.assertEqual(t["by_hour"][22], 1)            # 22:00-05:00 stays 22h local
        self.assertEqual(t["by_hour"][23], 2)

    def test_repos(self):
        repos = self.ds["repos"]
        self.assertEqual((repos["count"], repos["private_hidden"]), (3, 2))   # beta (unknown) and gamma (local) hidden
        self.assertEqual([r["name"] for r in repos["top"]], ["alpha"])
        alpha = repos["top"][0]
        self.assertEqual((alpha["commits"], alpha["lines_added"], alpha["lines_deleted"]), (8, 6267, 92))
        self.assertEqual((alpha["platform"], alpha["visibility"], alpha["share_pct"]), ("github", "public", 61.5))

    def test_languages(self):
        lg = self.ds["languages"]
        self.assertEqual([(l["name"], l["churn"]) for l in lg["top"]],
                         [("Python", 6194), ("TypeScript", 160)])          # Go (beta) and Rust (gamma) are private
        self.assertEqual([l["share_pct"] for l in lg["top"]], [97.5, 2.5])
        self.assertEqual(lg["count"], 2)
        self.assertEqual([(l["name"], l["churn"]) for l in lg["other_types"]], [("Markdown", 5)])

    def test_highlights(self):
        h = self.ds["highlights"]
        self.assertEqual(h["first_commit"]["subject"], "feat: add parser")
        self.assertTrue(h["last_commit"]["subject"].startswith("feat: experiment in clone"))   # gamma's later one is private
        self.assertEqual((h["biggest_commit"]["subject"], h["biggest_commit"]["churn"]), ("vendor: import big dataset", 6000))
        self.assertEqual((h["biggest_cleanup"]["subject"], h["biggest_cleanup"]["lines_deleted"]), ("cleanup: remove legacy", 90))
        self.assertEqual({h[k]["repo"] for k in h}, {"alpha"})
        files = [(f["path"], f["commits"]) for f in self.ds["files"]["top"]]
        self.assertEqual({f["repo"] for f in self.ds["files"]["top"]}, {"alpha"})   # private repos' files are left out
        self.assertIn(("src/core/parser.py", 2), files)   # rename '{ => core}' resolved to the new path
        self.assertNotIn("package-lock.json", [f[0] for f in files])

    def test_messages(self):
        m = self.ds["messages"]
        self.assertEqual(m["conventional_commits"], 10)
        self.assertEqual(m["conventional_pct"], 76.9)
        self.assertEqual(m["conventional_types"][0], {"type": "feat", "count": 5})
        self.assertEqual(m["fix_commits"], 3)
        self.assertEqual(m["shortest"]["subject"], "feat: add parser")   # "wip" is in a private repo
        self.assertTrue(m["longest"]["subject"].startswith("feat: experiment in clone"))
        self.assertEqual(m["top_words"][:2], [{"word": "add", "count": 2}, {"word": "parser", "count": 2}])
        self.assertNotIn("service", [w["word"] for w in m["top_words"]])

    def test_privacy_off_keeps_private_content(self):
        cfg = json.loads(self.cfg2026.read_text(encoding="utf-8"))
        cfg["privacy"]["anonymize_private"] = False
        cpath = self.tmp / "wrapped.public.json"
        cpath.write_text(json.dumps(cfg), encoding="utf-8")
        out = self.tmp / "public-dataset.json"
        run_script(self.env, SCRIPTS / "build_dataset.py", "--config", cpath, "--raw", self.out / "raw", "--out", out)
        ds = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(ds["messages"]["shortest"]["subject"], "wip")
        self.assertEqual(ds["highlights"]["last_commit"]["subject"], "feat: rust tool")
        self.assertEqual([r["name"] for r in ds["repos"]["top"]], ["alpha", "beta", "gamma"])
        self.assertEqual([l["name"] for l in ds["languages"]["top"]], ["Python", "Go", "TypeScript", "Rust"])
        self.assertEqual((ds["files"]["top"][0]["path"], ds["files"]["top"][0]["commits"]), ("main.go", 3))
        self.assertEqual(ds["totals"], self.ds["totals"])   # privacy never changes the aggregates

    def test_collaboration(self):
        c = self.ds["collaboration"]
        self.assertEqual(c["coauthors"], [{"name": "Bob Builder", "commits": 1, "login": None, "avatar_file": None, "avatar_url": None}])
        self.assertEqual(c["commits_with_coauthors"], 3)
        self.assertEqual(c["coauthored_by_you"], 1)
        self.assertEqual([(p["name"], p["their_commits"]) for p in c["shared_repo_people"]],
                         [("Alice Smith", 2), ("Bob Builder", 1), ("Carol Jones", 1)])
        self.assertEqual(c["solo_repos"], 1)

    def test_ai(self):
        a = self.ds["ai"]
        self.assertEqual(a["assisted_commits"], 2)
        self.assertEqual(a["assisted_pct"], 15.4)
        self.assertEqual(a["assisted_lines"], 150)
        self.assertEqual(a["assisted_lines_pct"], 2.3)
        self.assertEqual([t["id"] for t in a["by_tool"]], ["claude", "copilot"])
        self.assertEqual(a["first_assisted"]["date"], "2026-01-03")

    def test_yoy(self):
        y = self.ds["yoy"]
        self.assertEqual(y["previous_label"], "2025")
        self.assertEqual(y["deltas"]["commits"], {"previous": 2, "current": 13, "delta": 11, "pct": 550.0})

    def test_deterministic(self):
        first = (self.out / "dataset.json").read_bytes()
        run_script(self.env, SCRIPTS / "build_dataset.py", "--config", self.cfg2026, "--out", self.tmp / "again.json")
        self.assertEqual(first, (self.tmp / "again.json").read_bytes())

    def test_no_absolute_paths_in_dataset(self):
        text = (self.out / "dataset.json").read_text(encoding="utf-8")
        self.assertNotIn(str(self.tmp), text)
        self.assertNotIn(str(self.tmp).replace("\\", "/"), text)

    # ------------------------------------------------------------------ read-only guarantees
    def test_every_recorded_command_is_whitelisted(self):
        lines = (self.out / "raw" / "commands.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertGreater(len(lines), 10)
        subs = set()
        for line in lines:
            rec = json.loads(line)
            if rec["program"] == "git":
                subs.add(C.validate_git_args(rec["argv"]))
            else:
                C.validate_cli_args(rec["program"], rec["argv"])
        self.assertTrue(subs <= C.ALLOWED_GIT_SUBCOMMANDS)
        self.assertIn("log", subs)

    def test_repos_unchanged(self):
        repos = self.tmp / "fixture" / "repos"
        before = {p: p.stat().st_mtime_ns for p in repos.rglob("*") if p.is_file() and ".git" in p.parts}
        run_script(self.env, SCRIPTS / "collect.py", "run", "--config", self.cfg2026, "--out", self.tmp / "out-ro")
        after = {p: p.stat().st_mtime_ns for p in repos.rglob("*") if p.is_file() and ".git" in p.parts}
        self.assertEqual(before, after, "collect.py must not write anything inside .git")


    def test_unlimited_walk(self):
        import collect
        found = []
        collect._walk(self.tmp / "fixture", 0, None, found, collect.CACHE_SKIP, stop_at_repo=True)
        self.assertEqual(len(found), 4)

    def test_candidates(self):
        out = json.loads(run_script(self.env, SCRIPTS / "collect.py", "candidates", "--scan", self.tmp / "fixture" / "repos",
                                    "--depth", "2", "--since", "2026-01-01"))
        self.assertEqual(out["repos_found"], 4)
        self.assertEqual(out["identity_candidates"][0]["email"], "ana@example.com")
        self.assertIn("github", out["cli"])

    # ------------------------------------------------------------------ render
    def _render(self, *extra, cfg=None, expect_rc=0):
        args = [sys.executable, str(SCRIPTS / "render.py"), "--config", str(cfg or self.cfg2026), *map(str, extra)]
        p = subprocess.run(args, capture_output=True, text=True, env=self.env, encoding="utf-8")
        self.assertEqual(p.returncode, expect_rc, p.stdout + p.stderr)
        return p

    def _narrative(self):
        return json.loads((HERE / "fixture_narrative.json").read_text(encoding="utf-8"))

    def test_render_all_outputs(self):
        shutil.copy(HERE / "fixture_narrative.json", self.out / "narrative.json")
        p = self._render("--no-png")
        self.assertNotIn("warning", p.stderr)
        names = {Path(l).name for l in p.stdout.split()}
        expected = {f"{k}-{t}.html" for k in ("card-vertical", "card-horizontal", "card-square") for t in ("dark", "light")}
        self.assertTrue(expected | {"report.html", "report.md"} <= names, names)
        for name in names:
            text = (self.out / name).read_text(encoding="utf-8")
            self.assertNotIn("{{", text, name)
            self.assertIsNone(re.search(r"\{[a-z_]+(\.[\w\[\]]+)+(\|\w+)?\}", text), name)
        html_report = (self.out / "report.html").read_text(encoding="utf-8")
        self.assertIn("acme/alpha", html_report)
        self.assertNotIn("<script src", html_report)          # self-contained
        self.assertNotIn("<link", html_report)
        self.assertIn("13 commits en 3 repos", html_report)    # narrative placeholder resolved with dataset values
        md = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("```mermaid\nxychart-beta", md)
        self.assertIn("```mermaid\npie showData", md)
        self.assertIn("<details>", md)
        for name in ("card-vertical-dark.html", "report.html", "report.md"):
            text = (self.out / name).read_text(encoding="utf-8")
            for leak in ("gamma", "team/beta", "main.go", "feat: rust tool", "initial go service"):
                self.assertNotIn(leak, text, f"{name} leaks '{leak}'")
        self.assertIn("2 repos privados no se muestran", html_report)
        self.assertIn('class="add" style="--len:5">6.560</b>', html_report)

    def test_narrative_validation(self):
        bad_cases = {
            "unknown ref": lambda n: n["stories"][0]["refs"].append("totals.nope"),
            "unknown placeholder": lambda n: n.__setitem__("tagline", {"text": "{totals.typo} commits", "refs": ["totals.commits"]}),
            "missing refs": lambda n: n["intro"].__setitem__("refs", []),
            "too few stories": lambda n: n.__setitem__("stories", n["stories"][:2]),
            "unknown card story": lambda n: n["cards"].__setitem__("stories", ["nope"]),
        }
        for label, mutate in bad_cases.items():
            with self.subTest(label):
                n = self._narrative()
                mutate(n)
                path = self.tmp / "bad-narrative.json"
                path.write_text(json.dumps(n), encoding="utf-8")
                self._render("--check", "--narrative", path, expect_rc=2)
        n = self._narrative()
        n["tagline"]["text"] = "Hiciste 13 commits"                    # literal number: warning, error with --strict
        path = self.tmp / "warn-narrative.json"
        path.write_text(json.dumps(n), encoding="utf-8")
        self.assertIn("literal digits", self._render("--check", "--narrative", path).stderr)
        self._render("--check", "--strict", "--narrative", path, expect_rc=2)

    def test_ai_hidden(self):
        cfg = json.loads(self.cfg2026.read_text(encoding="utf-8"))
        cfg.update(show_ai=False, outputs=["card-vertical", "card-square", "report-md", "report-html"], theme="dark")
        cpath = self.tmp / "wrapped.noai.json"
        cpath.write_text(json.dumps(cfg), encoding="utf-8")
        ds_path = self.tmp / "noai-dataset.json"
        run_script(self.env, SCRIPTS / "build_dataset.py", "--config", cpath, "--raw", self.out / "raw", "--out", ds_path,
                   "--previous", self.work / "out" / "2025" / "dataset.json")
        ds = json.loads(ds_path.read_text(encoding="utf-8"))
        self.assertFalse(ds["ai"]["enabled"])
        self.assertNotIn("ai_assisted", [i["id"] for i in ds["insights"]])
        self.assertNotIn("ai_assisted_pct", ds["yoy"]["deltas"])
        outdir = self.tmp / "out-noai"
        npath = self.tmp / "narrative.noai.json"
        npath.write_text(json.dumps(self._narrative()), encoding="utf-8")
        p = self._render("--check", "--dataset", ds_path, "--narrative", npath, "--out", outdir, cfg=cpath, expect_rc=2)
        self.assertIn("AI section is disabled", p.stderr)
        n = self._narrative()
        n["tagline"] = {"text": "{totals.commits} commits y {totals.active_days} días de teclado.",
                        "refs": ["totals.commits", "totals.active_days"]}
        n["stories"] = [st for st in n["stories"] if st["id"] != "ai_assisted"]
        n["cards"]["stories"] = ["night_owl", "streak"]
        del n["sections"]["ai"]
        npath.write_text(json.dumps(n), encoding="utf-8")
        self._render("--no-png", "--dataset", ds_path, "--narrative", npath, "--out", outdir, cfg=cpath)
        card = (outdir / "card-vertical-dark.html").read_text(encoding="utf-8")
        self.assertNotIn("asistidos por IA", card)
        self.assertIn("líneas borradas", card)
        self.assertIn("repos activos", card)
        self.assertIn("repos activos", (outdir / "card-square-dark.html").read_text(encoding="utf-8"))
        self.assertNotIn("\U0001f916", (outdir / "report.md").read_text(encoding="utf-8"))

    def test_github_contributions(self):
        """With gh data the wrapped leads with total contributions; private PR details stay out."""
        raw = self.tmp / "gh-raw"
        shutil.copytree(self.out / "raw", raw)
        repo = lambda name, private: {"nameWithOwner": name, "isPrivate": private}
        pr = lambda n, title, created, merged, r: {"pullRequest": {"number": n, "title": title, "createdAt": created, "mergedAt": merged,
                                                                    "state": "MERGED" if merged else "OPEN", "repository": r}}
        alpha, beta = repo("acme/alpha", False), repo("team/beta", True)
        gh = {"available": True, "login": "ana", "visibility": {},
              "totals": [{"totalCommitContributions": 20, "totalPullRequestContributions": 3, "totalPullRequestReviewContributions": 4,
                          "totalIssueContributions": 1, "totalRepositoryContributions": 0, "restrictedContributionsCount": 5,
                          "totalContributions": 33}],
              "calendar": [{"date": "2025-12-31", "count": 9}, {"date": "2026-03-01", "count": 2},
                           {"date": "2026-03-02", "count": 5}, {"date": "2026-03-03", "count": 1, "level": "THIRD_QUARTILE"}],
              "prs": [pr(7, "Add login", "2026-03-01T10:00:00Z", "2026-03-01T12:00:00Z", alpha),
                      pr(9, "Secret feature", "2026-04-01T10:00:00Z", "2026-04-03T10:00:00Z", beta),
                      pr(8, "WIP", "2026-05-01T10:00:00Z", None, alpha)],
              "reviews": [{"occurredAt": "2026-03-05T10:00:00Z", "pullRequestReview": {"state": "APPROVED"}, "repository": alpha}] * 3
                         + [{"occurredAt": "2026-03-06T10:00:00Z", "pullRequestReview": {"state": "CHANGES_REQUESTED"}, "repository": beta}],
              "issues": [{"issue": {"createdAt": "2026-06-01T00:00:00Z", "closedAt": "2026-06-02T00:00:00Z", "repository": alpha}}]}
        C.write_json(raw / "enrich.json", {"github": gh})
        manifest = C.read_json(raw / "manifest.json")
        C.write_json(raw / "manifest.json", manifest | {"enrichment_file": "enrich.json"})
        ds_path = self.tmp / "gh-dataset.json"
        run_script(self.env, SCRIPTS / "build_dataset.py", "--config", self.cfg2026, "--raw", raw, "--out", ds_path)
        c = json.loads(ds_path.read_text(encoding="utf-8"))["contributions"]
        self.assertEqual((c["total"], c["non_commit"], c["non_commit_pct"]), (33, 8, 24.2))
        self.assertEqual([(b["id"], b["count"]) for b in c["breakdown"]],
                         [("commits", 20), ("prs", 3), ("reviews", 4), ("issues", 1), ("private", 5)])
        self.assertEqual((c["calendar"]["active_days"], c["calendar"]["longest_streak"]["days"], c["calendar"]["busiest_day"]["count"]), (3, 3, 5))
        levels = {d["date"]: d["level"] for d in c["calendar"]["days"]}
        self.assertEqual((levels["2026-03-03"], levels["2026-03-01"]), (3, 2))   # GitHub's level wins; linear rule without it
        p = c["prs"]
        self.assertEqual((p["opened"], p["merged"], p["merge_rate_pct"], p["median_hours_to_merge"]), (3, 2, 66.7, 25.0))
        self.assertEqual((p["fastest"]["number"], p["fastest"]["hours"], p["slowest"]), (7, 2.0, None))   # private PR #9 not quoted
        self.assertEqual((c["reviews"]["total"], c["reviews"]["per_pr"], c["reviews"]["approved"]), (4, 1.33, 3))
        self.assertEqual((c["repos"]["top"], c["repos"]["private_hidden"]),
                         ([{"name": "acme/alpha", "prs": 2, "merged": 1, "reviews": 3}], 1))

        n = self._narrative()
        n["sections"]["prs"] = {"headline": "PRs", "text": "{contributions.prs.opened} PRs abiertas.", "refs": ["contributions.prs.opened"]}
        npath, outdir = self.tmp / "narrative.gh.json", self.tmp / "out-gh"
        npath.write_text(json.dumps(n), encoding="utf-8")
        self._render("--no-png", "--dataset", ds_path, "--narrative", npath, "--out", outdir)
        report = (outdir / "report.html").read_text(encoding="utf-8")
        self.assertIn("Pull requests y reviews", report)
        self.assertIn("Add login", report)
        self.assertIn("3 PRs abiertas.", report)
        self.assertIn("5 contribuciones · 2 de marzo", report)                 # heatmap follows GitHub's calendar
        card = (outdir / "card-vertical-dark.html").read_text(encoding="utf-8")
        self.assertIn('<div class="tile hl"><svg', card)
        self.assertIn('style="--len:2">33</b><span>contribuciones</span>', card)
        md = (outdir / "report.md").read_text(encoding="utf-8")
        self.assertIn("| **33** |", md)
        self.assertIn("## 🔀 Pull requests y reviews", md)
        self.assertNotIn("En la plataforma", md)                                 # GitHub already has its own section
        for name in ("report.html", "report.md", "card-vertical-dark.html"):
            text = (outdir / name).read_text(encoding="utf-8")
            for leak in ("Secret feature", "team/beta"):
                self.assertNotIn(leak, text, f"{name} leaks '{leak}'")

    def test_render_english_and_png(self):
        import render
        cfg = json.loads(self.cfg2026.read_text(encoding="utf-8"))
        cfg.update(lang="en", theme="dark", outputs=["card-horizontal", "report-md"])
        cpath = self.tmp / "wrapped.en.json"
        cpath.write_text(json.dumps(cfg), encoding="utf-8")
        outdir = self.tmp / "out-en"
        n = self._narrative()
        n["lang"] = "en"
        npath = self.tmp / "narrative.en.json"
        npath.write_text(json.dumps(n), encoding="utf-8")
        extra = [] if render.find_browser() else ["--no-png"]
        self._render("--dataset", self.out / "dataset.json", "--narrative", npath, "--out", outdir, *extra, cfg=cpath)
        md = (outdir / "report.md").read_text(encoding="utf-8")
        self.assertIn("Contribution calendar", md)
        self.assertIn("**6,560**", md)
        self.assertLess(md.index("| Sunday |"), md.index("| Monday |"))        # US week starts on Sunday
        self.assertIn('"12a", "1a"', md)                                         # 12-hour clock on the axis
        png = outdir / "card-horizontal-dark.png"
        if not extra:
            self.assertEqual(render.png_size(png), (1200, 630))

    def test_render_custom_language(self):
        import render
        cdir = self.tmp / "custom-lang"
        cdir.mkdir(exist_ok=True)
        cfg = json.loads(self.cfg2026.read_text(encoding="utf-8"))
        cfg.update(lang="fr", theme="light", outputs=["report-md", "report-html"])
        cpath = cdir / "wrapped.config.json"
        cpath.write_text(json.dumps(cfg), encoding="utf-8")
        n = self._narrative()
        n["lang"] = "fr"
        npath = cdir / "narrative.json"
        npath.write_text(json.dumps(n), encoding="utf-8")
        args = ("--dataset", self.out / "dataset.json", "--narrative", npath, "--out", cdir / "out", "--no-png")
        with self.assertRaises(ValueError):
            render.load_strings("fr", cdir)                                    # no translation yet

        fr = json.loads((C.TEMPLATES_DIR / "i18n.json").read_text(encoding="utf-8"))["en"]
        fr["format"] = {"thousands": " ", "decimal": ",", "percent": "{n} %",
                        "date": "{d} {month}", "date_short": "{d} {mon}",
                        "week_start": "monday", "clock": "13h", "dir": "ltr"}
        fr["contributions"] = "Calendrier des contributions"
        fr["yoy_title"] = "Comparé à l'année"                                  # drops {prev}
        (cdir / "i18n.fr.json").write_text(json.dumps(fr), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, r"yoy_title: must keep \{prev\}"):
            render.load_strings("fr", cdir)

        fr["yoy_title"] = "Comparé à {prev}"
        (cdir / "i18n.fr.json").write_text(json.dumps(fr), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, r"format.clock: must be 24h or 12h"):
            render.load_strings("fr", cdir)

        fr["format"]["clock"] = "24h"
        (cdir / "i18n.fr.json").write_text(json.dumps(fr), encoding="utf-8")
        self._render(*args, cfg=cpath)
        md = (cdir / "out" / "report.md").read_text(encoding="utf-8")
        self.assertIn("Calendrier des contributions", md)
        self.assertIn("**6 560**", md)
        self.assertIn('<html lang="fr" dir="ltr"', (cdir / "out" / "report.html").read_text(encoding="utf-8"))

        fr["format"]["dir"] = "rtl"                                            # what an Arabic or Hebrew file sets
        (cdir / "i18n.fr.json").write_text(json.dumps(fr), encoding="utf-8")
        self._render(*args, cfg=cpath)
        self.assertIn('dir="rtl"', (cdir / "out" / "report.html").read_text(encoding="utf-8"))


class Remote(unittest.TestCase):
    """GitHub commits missing locally are written as synthetic raw logs (no network: fake gh)."""

    class FakeRunner(C.Runner):
        def __init__(self, files):
            super().__init__()
            self.files = files

        def cli_json(self, program, args, label=""):
            C.validate_cli_args(program, args)        # must stay on the read-only allow-list
            self._record(program, args, 0, 0, label)
            return 0, {"files": self.files[args[1].rsplit("/", 1)[1]]}, ""

    def test_synthetic_logs_round_trip(self):
        import enrich
        from build_dataset import parse_numstat
        local, new, merge = "a" * 40, "b" * 40, "c" * 40
        msg = "feat: from the web UI\n\nBody text.\n\nCo-authored-by: Bob Builder <bob@example.com>"
        base = {"repo": "acme/web", "name": "Ana Dev", "email": "ana@example.com"}
        commits = [
            base | {"oid": local, "authored": "2026-03-01T10:00:00Z", "committed": "2026-03-01T10:00:00Z",
                    "message": "already cloned", "parents": ["0" * 40]},
            base | {"oid": new, "authored": "2026-03-02T10:00:00Z", "committed": "2026-03-02T11:00:00Z",
                    "message": msg, "parents": ["0" * 40]},
            base | {"oid": merge, "authored": "2026-03-03T10:00:00Z", "committed": "2026-03-03T10:00:00Z",
                    "message": "Merge pull request #1", "parents": [local, new]},
        ]
        runner = self.FakeRunner({new: [{"filename": "src/app.ts", "additions": 10, "deletions": 2},
                                        {"filename": "package-lock.json", "additions": 900, "deletions": 0}]})
        raw = Path(tempfile.mkdtemp(prefix="git-wrapped-remote-"))
        try:
            cos = enrich.write_remote_checkouts(runner, {"repos": ["acme/web"], "commits": commits}, {local}, raw,
                                                {"acme-web"}, 2, [])
            self.assertEqual(len(cos), 1)
            co = cos[0]
            self.assertEqual((co["project"], co["source"], co["user_commits_claimed"]), ("github.com/acme/web", "github-api", 2))
            self.assertGreater(co["path"], "c:/users")                      # local clones keep claim priority
            recs = [C.parse_meta_record(r) for r in C.iter_file_records(raw / co["meta_file"])]
            self.assertEqual([r["hash"] for r in recs], [new, merge])
            self.assertEqual(recs[0]["trailers"], ["Co-authored-by: Bob Builder <bob@example.com>"])
            self.assertEqual(recs[0]["message"], msg)
            self.assertRegex(recs[0]["author_date"], r"^2026-03-02T\d\d:00:00[+-]\d\d:\d\d$")
            self.assertEqual(len(recs[1]["parents"]), 2)
            stats = parse_numstat(raw / co["numstat_file"], {new}, C.PathFilter(["package-lock.json"]))
            self.assertEqual(stats[new], [(10, 2, "src/app.ts", False)])
            self.assertEqual([a["argv"][1] for a in runner.audit], [f"repos/acme/web/commits/{new}"])   # merges need no files
        finally:
            remove_tree(raw)

    def test_identity_emails(self):
        import enrich
        viewer = {"login": "Ana", "avatarUrl": "https://avatars.githubusercontent.com/u/42?v=4"}
        self.assertEqual(enrich.remote_identity_emails(viewer, {"commits": [{"email": "ana@work.example"}]}),
                         ["42+ana@users.noreply.github.com", "ana@users.noreply.github.com", "ana@work.example"])

    def test_people_avatars(self):
        import enrich
        ana, carol, ci = "a" * 40, "b" * 40, "c" * 40
        base = {"repo": "acme/web", "committed": "2026-03-01T10:00:00Z", "parents": ["0" * 40], "authored": "2026-03-01T10:00:00Z"}
        commits = [base | {"oid": ana, "name": "Ana Dev", "email": "ana@example.com",
                           "message": "feat: x\n\nCo-authored-by: Bob Builder <bob@example.com>"},
                   base | {"oid": carol, "name": "Carol", "email": "7+carol@users.noreply.github.com", "message": "fix: y"},
                   base | {"oid": ci, "name": "dependabot[bot]", "email": "bot@example.com", "message": "chore: bump"}]
        avatar = "https://avatars.githubusercontent.com/u/{}?s=64&v=4"

        class Gh(C.Runner):
            def cli_json(self, program, args, label=""):
                C.validate_cli_args(program, args)
                self._record(program, args, 0, 0, label)
                q = args[3]
                self.query = q
                return 0, {"data": {
                    "p1": {"object": {"authors": {"nodes": [{"email": "ana@example.com", "user": {"login": "ana", "avatarUrl": avatar.format(1)}},
                                                            {"email": "bob@example.com", "user": {"login": "bob", "avatarUrl": avatar.format(2)}}]}}},
                    "p0": {"login": "Carol", "avatarUrl": avatar.format(7)}}}, ""

        raw = Path(tempfile.mkdtemp(prefix="git-wrapped-people-"))
        fake_download = lambda url, dest: (dest.with_name(dest.name + ".png").write_bytes(b"png"), dest.name + ".png")[1]
        try:
            (raw / "web.meta.log").write_bytes(b"".join(enrich._meta_record(c) for c in commits))
            cos = [{"meta_file": "web.meta.log", "platform": "github", "owner": "acme", "name": "web"}]
            runner = Gh()
            with mock.patch.object(enrich, "_download_image", fake_download):
                name = enrich.github_people(runner, raw, cos, C.Identity(["ana@example.com"], []),
                                            {"start": "2026-01-01", "end": "2026-12-31"}, 2, [])
            people = C.read_json(raw / name)
            self.assertEqual(people, {
                "7+carol@users.noreply.github.com": {"login": "Carol", "avatar_url": avatar.format(7), "avatar_file": "avatars/carol.png"},
                "bob@example.com": {"login": "bob", "avatar_url": avatar.format(2), "avatar_file": "avatars/bob.png"}})
            self.assertIn(f'object(oid:"{ana}")', runner.query)          # co-author resolved through the user's commit
            self.assertIn('user(login:"carol")', runner.query)           # noreply: no commit lookup needed
            self.assertNotIn(ci, runner.query)                             # bots are never looked up
        finally:
            remove_tree(raw)

    def test_avatar_from_path(self):
        import enrich
        tmp = Path(tempfile.mkdtemp(prefix="git-wrapped-avatar-"))
        try:
            (tmp / "me.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
            self.assertEqual(enrich.fetch_avatar("me.png", None, tmp, tmp, []), {"avatar_file": "avatar.png", "avatar_url": None})
            warnings = []
            self.assertEqual(enrich.fetch_avatar("nope.png", None, tmp, tmp, warnings), {})
            self.assertTrue(warnings)
            self.assertEqual(enrich.fetch_avatar(None, None, tmp, tmp, []), {})
        finally:
            remove_tree(tmp)

    def test_gitlab_enrichment(self):
        """Merge requests, reviews and issues from `glab api` (fake glab), counted within the period."""
        import build_dataset
        import enrich
        mr = lambda created, merged: {"created_at": created, "merged_at": merged, "state": "merged" if merged else "opened"}
        pages = {"merge_requests?scope=created_by_me":                     # --paginate concatenates JSON arrays
                     json.dumps([mr("2026-03-01T10:00:00Z", "2026-03-01T14:00:00Z")]) + json.dumps([mr("2026-05-01T10:00:00Z", None)]),
                 "merge_requests?scope=all": [{"updated_at": "2026-04-02T09:00:00Z"}, {"updated_at": "2027-01-03T09:00:00Z"}],
                 "issues?": [{"created_at": "2026-06-01T00:00:00Z"}]}

        class Glab(C.Runner):
            def cli_json(self, program, args, label=""):
                C.validate_cli_args(program, args)
                self._record(program, args, 0, 0, label)
                if args[1] == "user":
                    return 0, {"username": "ana"}, ""
                return 0, next(v for k, v in pages.items() if args[1].startswith(k)), ""

        period = {"start": "2026-01-01", "end": "2026-12-31"}
        runner = Glab()
        raw = enrich.gitlab(runner, period, [])
        self.assertTrue(all(r["argv"][-1] == "--paginate" for r in runner.audit[1:]))
        self.assertIn("reviewer_username=ana", runner.audit[2]["argv"][1])
        row = build_dataset._enrichment({"gitlab": raw}, period)["gitlab"]
        self.assertEqual({k: row[k] for k in ("prs_opened", "prs_merged", "reviews", "issues_opened", "median_hours_to_merge")},
                         {"prs_opened": 2, "prs_merged": 1, "reviews": 1, "issues_opened": 1, "median_hours_to_merge": 4.0})
        self.assertEqual(enrich.gitlab(type("NoAuth", (Glab,), {"cli_json": lambda *a, **k: (1, None, "")})(), period, []),
                         {"available": False, "reason": "glab not authenticated"})


class Whitelist(unittest.TestCase):
    FORBIDDEN = [
        ["commit", "-m", "x"], ["checkout", "main"], ["switch", "main"], ["reset", "--hard"], ["fetch"],
        ["pull"], ["push"], ["gc"], ["commit-graph", "write"], ["config", "user.name", "x"],
        ["config", "--unset", "user.name"], ["config", "--get", "--global", "user.name"], ["config", "set", "a.b", "c"],
        ["tag", "v1"], ["branch", "x"], ["stash"], ["remote", "add", "o", "u"], ["maintenance", "run"],
        ["log", "--output=x.txt"], ["diff"], ["diff", "--ext-diff", "--stat"], ["-c", "core.hooksPath=x", "log"],
        ["--git-dir=x", "log"], ["update-ref", "HEAD", "x"], ["notes", "add"], ["worktree", "add", "x"], ["repack"],
        ["prune"], ["clean", "-fd"], ["rm", "x"], ["mv", "a", "b"], ["apply", "x"], ["am"], ["rebase", "main"],
        ["merge", "x"], ["cherry-pick", "x"], ["revert", "x"], ["restore", "."], ["init"], ["clone", "x"],
        ["fast-import"], ["replace", "a", "b"], ["submodule", "update"], ["lfs", "pull"],
    ]
    ALLOWED = [
        ["-C", "r", "log", "--branches", "--numstat"], ["rev-list", "--count", "HEAD"], ["shortlog", "-sne"],
        ["for-each-ref"], ["show", "HEAD"], ["cat-file", "-p", "HEAD"], ["ls-files"], ["ls-tree", "HEAD"],
        ["diff", "--numstat", "a", "b"], ["rev-parse", "HEAD"], ["config", "--get", "user.email"],
        ["config", "--get-regexp", "^remote"], ["count-objects", "-v"], ["-c", "core.quotepath=false", "--no-pager", "log"],
    ]

    def test_forbidden(self):
        for argv in self.FORBIDDEN:
            with self.subTest(argv=argv), self.assertRaises(C.UnsafeCommand):
                C.validate_git_args(argv)

    def test_allowed(self):
        for argv in self.ALLOWED:
            with self.subTest(argv=argv):
                C.validate_git_args(argv)

    def test_cli(self):
        C.validate_cli_args("gh", ["api", "graphql", "-f", "query=query{viewer{login}}"])
        C.validate_cli_args("glab", ["api", "user"])
        C.validate_cli_args("az", ["extension", "show", "--name", "azure-devops"])
        C.validate_cli_args("gh", ["api", "repos/acme/web/commits/" + "a" * 40, "--paginate"])
        for prog, argv in [("gh", ["api", "graphql", "-f", "query=mutation{x}"]), ("gh", ["repo", "delete", "x"]),
                           ("gh", ["api", "repos/a/b", "-X", "DELETE"]), ("gh", ["api", "repos/a/b/issues", "-f", "title=x"]),
                           ("glab", ["api", "projects", "-X", "POST"]), ("az", ["repos", "pr", "create"]), ("curl", ["x"]),
                           ("gh", ["api", "repos/a/b/commits/" + "a" * 40, "-X", "DELETE"]), ("gh", ["api", "repos/a/b/commits"])]:
            with self.subTest(argv=argv), self.assertRaises(C.UnsafeCommand):
                C.validate_cli_args(prog, argv)

    def test_runner_refuses(self):
        r = C.Runner()
        with self.assertRaises(C.UnsafeCommand):
            r.git_text(".", ["commit", "-m", "nope"])
        self.assertEqual(r.audit, [])


class Helpers(unittest.TestCase):
    def test_automated_warning(self):
        from build_dataset import _automated_warnings
        projects = {"p": {"full_name": "me/counter"}, "q": {"full_name": "me/app"}}
        user = [{"project": "p", "subject": f"bump: {i}"} for i in range(25)] + \
               [{"project": "q", "subject": f"feat: {w}"} for w in ["login", "cache", "docs", "api", "ui"] * 5]
        warnings = _automated_warnings(user, projects)
        self.assertEqual(len(warnings), 1)
        self.assertIn("me/counter", warnings[0])

    def test_collab_merges_emails_of_one_github_login(self):
        from collections import Counter
        from build_dataset import _collab, AIDetector
        people = {"elia@ponz.io": {"login": "Schemen", "avatar_file": "avatars/schemen.png", "avatar_url": "u"},
                  "schemen@users.noreply.github.com": {"login": "schemen", "avatar_file": "avatars/schemen.png", "avatar_url": "u"}}
        others = {"elia@ponz.io": Counter(p=5), "schemen@users.noreply.github.com": Counter(p=5), "ann@x.io": Counter(p=1)}
        names = {"elia@ponz.io": Counter(Schemen=5), "schemen@users.noreply.github.com": Counter(Schemen=5), "ann@x.io": Counter(Ann=1)}
        trailers = ["Co-authored-by: Schemen <elia@ponz.io>", "Co-authored-by: Schemen <schemen@users.noreply.github.com>"]
        user = [{"project": "p", "trailers": trailers}, {"project": "p", "trailers": trailers[1:]}]
        c = _collab(user, others, names, 0, C.Identity(["me@x.io"], []), AIDetector([]), {"p": {"name": "p"}}, set(), people)
        self.assertEqual([(s["name"], s["their_commits"], s["login"]) for s in c["shared_repo_people"]],
                         [("Schemen", 10, "Schemen"), ("Ann", 1, None)])
        self.assertEqual((c["people_count"], c["coauthor_count"], c["coauthors"][0]["commits"]), (2, 1, 2))


    def test_rename(self):
        self.assertEqual(C.resolve_rename("src/{ => core}/parser.py"), "src/core/parser.py")
        self.assertEqual(C.resolve_rename("{old => new}/a.py"), "new/a.py")
        self.assertEqual(C.resolve_rename("a.py => b.py"), "b.py")

    def test_filter(self):
        f = C.PathFilter(["node_modules/", "*.min.js", "package-lock.json", "docs/**/*.pdf"])
        self.assertTrue(f.excluded("web/node_modules/x/y.js"))
        self.assertTrue(f.excluded("a/b/app.MIN.js"))
        self.assertTrue(f.excluded("package-lock.json"))
        self.assertTrue(f.excluded("docs/a/b/c.pdf"))
        self.assertFalse(f.excluded("src/node_modules.py"))

    def test_remote(self):
        self.assertEqual(C.parse_remote("git@github.com:acme/x.git")["platform"], "github")
        self.assertEqual(C.parse_remote("https://tok:abc@gitlab.example.com/g/sub/x")["owner"], "g/sub")
        self.assertNotIn("tok", C.parse_remote("https://tok:abc@gitlab.example.com/g/x")["url"])
        self.assertEqual(C.parse_remote("https://dev.azure.com/org/proj/_git/repo")["platform"], "azure")
        self.assertEqual(C.parse_remote("C:/repos/x")["platform"], "local")
        self.assertEqual(C.parse_remote(None)["platform"], "local")


if __name__ == "__main__":
    unittest.main()
