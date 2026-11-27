#!/usr/bin/env python3
"""render.py - fill the fixed templates with dataset.json + narrative.json.

  python render.py --config wrapped.config.json            # render every configured output
  python render.py --config wrapped.config.json --check    # only validate narrative.json
  python render.py --config wrapped.config.json --skeleton # print a narrative skeleton (no prose)
  options: --dataset P --narrative P --out DIR --no-png --strict

No creative logic here: texts come from narrative.json, numbers from dataset.json, layout
from templates/. Placeholder syntax is documented in references/templates.md.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from build_dataset import get_path  # noqa: E402

T = C.TEMPLATES_DIR
TOKEN = re.compile(r"\{\{\{\s*([^{}\s]+)\s*\}\}\}|\{\{>\s*([\w./-]+)\s*\}\}|\{\{\s*([^{}\s]+)\s*\}\}")
NPH = re.compile(r"\{([a-z_][\w.\[\]]*)(?:\|(\w+))?\}")
CARDS = {"card-vertical": (1080, 1920), "card-horizontal": (1200, 630), "card-square": (1080, 1080)}
STORY_LIMIT = {"card-vertical": 3, "card-square": 2, "card-horizontal": 1}
NARRATIVE_SECTIONS = ("calendar", "time", "repos", "languages", "highlights", "messages", "collaboration", "ai", "yoy", "enrichment", "prs")


# ============================================================================ formatting

class Fmt:
    def __init__(self, strings: dict):
        self.s, self.f = strings, strings["format"]
        self.seps = str.maketrans({",": self.f["thousands"], ".": self.f["decimal"]})
        first = 6 if self.f["week_start"] == "sunday" else 0
        self.week = [(first + i) % 7 for i in range(7)]   # display order; the dataset is Monday first
        self.h12 = self.f["clock"] == "12h"

    def int(self, v) -> str:
        return f"{int(round(v)):,}".translate(self.seps)

    def num1(self, v) -> str:
        if float(v).is_integer():
            return self.int(v)
        return f"{v:,.1f}".translate(self.seps)

    def pct(self, v) -> str:
        return self.f["percent"].replace("{n}", self.num1(v))

    def signed(self, v) -> str:
        return ("+" if v > 0 else "\u2212" if v < 0 else "\u00b1") + self.num1(abs(v))

    def signed_pct(self, v) -> str:
        return ("+" if v > 0 else "\u2212" if v < 0 else "\u00b1") + self.pct(abs(v))

    def date(self, iso) -> str:
        m, d = int(iso[5:7]), int(iso[8:10])
        return self.f["date"].replace("{d}", str(d)).replace("{month}", self.s["month_names"][m - 1])

    def date_short(self, iso) -> str:
        m, d = int(iso[5:7]), int(iso[8:10])
        return self.f["date_short"].replace("{d}", str(d)).replace("{mon}", self.s["month_short"][m - 1])

    def month(self, ym) -> str:
        return self.s["month_names"][int(ym[5:7]) - 1]

    def weekday(self, i) -> str:
        return self.s["weekday_names"][int(i)]

    def hour(self, h) -> str:
        h = int(h)
        return f"{h % 12 or 12}\u00a0{'AM' if h < 12 else 'PM'}" if self.h12 else f"{h:02d}:00"

    def hour_tick(self, h) -> str:
        """Short hour for chart axes: 03 or 3a."""
        return f"{h % 12 or 12}{'a' if h < 12 else 'p'}" if self.h12 else f"{h:02d}"

    def hours(self, v) -> str:
        return f"{self.num1(v)}\u00a0h"

    def auto(self, v, key: str = "") -> str:
        if v is None:
            return self.s["no_data"]
        if isinstance(v, bool):
            return str(v).lower()
        if isinstance(v, int):
            return self.int(v)
        if isinstance(v, float):
            return self.pct(v) if key.endswith("pct") else self.num1(v)
        if isinstance(v, (list, dict)):
            return f"{len(v)}"
        return str(v)

    def apply(self, v, fmt: str | None, key: str = "") -> str:
        if v is None:
            return self.s["no_data"]
        if not fmt or fmt == "auto":
            return self.auto(v, key)
        fn = getattr(self, fmt, None)
        if fmt == "raw":
            return str(v)
        if fn is None or fmt in ("apply", "auto"):
            raise ValueError(f"unknown format '{fmt}'")
        return fn(v)


SLOT = re.compile(r"\{\w+\}")
FORMAT_CHOICES = {"week_start": ("monday", "sunday"), "clock": ("24h", "12h"), "dir": ("ltr", "rtl")}


def _strings_diff(ref, got, path="") -> list[str]:
    """Differences between a translation and the English strings: keys, list lengths and {slots}."""
    if isinstance(ref, dict):
        if not isinstance(got, dict):
            return [f"{path or 'root'}: expected an object"]
        out = [f"{path}{k}: missing" for k in ref if k not in got]
        out += [f"{path}{k}: unknown key" for k in got if k not in ref]
        for k in ref.keys() & got.keys():
            out += _strings_diff(ref[k], got[k], f"{path}{k}.")
        return out
    where = path.rstrip(".")
    if isinstance(ref, list):
        if not isinstance(got, list) or len(got) != len(ref):
            return [f"{where}: expected a list of {len(ref)}"]
        return [e for i, (r, g) in enumerate(zip(ref, got)) for e in _strings_diff(r, g, f"{path}{i}.")]
    if not isinstance(got, str):
        return [f"{where}: expected a string"]
    if sorted(SLOT.findall(ref)) != sorted(SLOT.findall(got)):
        return [f"{where}: must keep {' '.join(SLOT.findall(ref)) or 'no {slots}'}"]
    return []


def load_strings(lang: str, config_dir: Path) -> dict:
    """Built-in strings for es/en; any other language comes from i18n.<lang>.json next to the config."""
    builtin = C.read_json(T / "i18n.json")
    if lang in builtin:
        return builtin[lang]
    path = config_dir / f"i18n.{lang}.json"
    if not path.exists():
        raise ValueError(f"no strings for lang '{lang}': translate templates/i18n.json[\"en\"] into {path}")
    strings = C.read_json(path)
    problems = _strings_diff(builtin["en"], strings)
    problems += [f"format.{k}: must be {' or '.join(v)}" for k, v in FORMAT_CHOICES.items()
                 if not problems and strings["format"][k] not in v]
    if problems:
        raise ValueError(f"{path.name}: " + "; ".join(problems))
    return strings


# ============================================================================ narrative

def render_text(text: str, ds: dict, fmt: Fmt) -> str:
    def sub(m):
        ok, v = resolve(ds, m.group(1))
        if not ok:
            raise KeyError(m.group(1))
        return fmt.apply(v, m.group(2), m.group(1))
    return NPH.sub(sub, text)


def resolve(ds, path):
    """(ok, value). ok=False only when a dict key is missing (typo); a null parent or an
    index past the end of a (possibly empty) list resolves to (True, None)."""
    d = ds
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
        if d is None:
            return True, None
        if part.startswith("["):
            if not isinstance(d, list):
                return False, None
            i = int(part[1:-1])
            if i >= len(d):
                return True, None
            d = d[i]
        else:
            if not isinstance(d, dict) or part not in d:
                return False, None
            d = d[part]
    return True, d


def _path_exists(ds, path) -> bool:
    return resolve(ds, path)[0]


def iter_blocks(narr: dict):
    for k in ("title", "tagline", "intro"):
        if k in narr:
            yield k, narr[k]
    for i, s in enumerate(narr.get("stories", [])):
        yield f"stories[{i}]", s
    for k, s in (narr.get("sections") or {}).items():
        yield f"sections.{k}", s


def _ai_hidden(ds: dict) -> bool:
    return not (ds.get("ai") or {}).get("enabled", True)


def _contrib(ds: dict) -> dict | None:
    """GitHub contributions block when gh was available, else None (the wrapped is about commits)."""
    c = ds.get("contributions") or {}
    return c if c.get("available") else None


def _calendar_source(ds: dict, strings: dict):
    """(calendar, unit): GitHub's contribution calendar when available, otherwise the commit one."""
    c = _contrib(ds)
    return (c["calendar"], strings["contributions_total"]) if c and c.get("calendar") else (ds["calendar"], strings["commits"])


def _enrichment_rows(ds: dict):
    """Platforms for the 'on the platform' summary; GitHub has its own section when contributions exist."""
    skip = {"github"} if _contrib(ds) else set()
    return [(p, d) for p, d in (ds.get("enrichment") or {}).items() if d.get("available") and p not in skip]


CONTRIB_COLORS = {"commits": "var(--success)", "prs": "var(--done)", "reviews": "var(--accent)",
                  "issues": "var(--attention)", "repos": "var(--severe)", "private": "var(--fg-subtle)"}


def _ai_paths(block: dict) -> list[str]:
    """Dataset paths under `ai.` used by a narrative block (refs, placeholders, stat)."""
    paths = list(block.get("refs") or []) + [(block.get("stat") or {}).get("ref") or ""]
    paths += [m.group(1) for k in ("text", "headline") for m in NPH.finditer(block.get(k) or "")]
    return sorted({p for p in paths if p.startswith("ai.")})


def check_narrative(narr: dict, ds: dict, fmt: Fmt, dataset_bytes: bytes):
    errors, warnings = [], []
    if not isinstance(narr, dict):
        return ["narrative.json must be an object"], []
    ai_off = _ai_hidden(ds)
    for req in ("title", "tagline", "intro", "stories"):
        if req not in narr:
            errors.append(f"missing '{req}'")
    sha = hashlib.sha256(dataset_bytes).hexdigest()
    if narr.get("dataset_sha256") and narr["dataset_sha256"] != sha:
        warnings.append("dataset_sha256 does not match dataset.json (dataset changed after the narrative was written)")
    n_st = len(narr.get("stories", []))
    if not 5 <= n_st <= 7:
        (errors if n_st < 3 else warnings).append(f"stories: expected 5-7, got {n_st}")
    ids = [s.get("id") for s in narr.get("stories", [])]
    if len(set(ids)) != len(ids):
        errors.append("stories: ids must be unique")
    for sec in (narr.get("sections") or {}):
        if sec not in NARRATIVE_SECTIONS:
            warnings.append(f"sections.{sec}: unknown section (ignored)")
        elif sec == "ai" and ai_off:
            warnings.append("sections.ai: the AI section is disabled (show_ai=false); this text is not shown")
    for cid in (narr.get("cards") or {}).get("stories", []):
        if cid not in ids:
            errors.append(f"cards.stories: unknown story id '{cid}'")
    for name, block in iter_blocks(narr):
        if not isinstance(block, dict):
            errors.append(f"{name}: must be an object with text/refs")
            continue
        if name == "sections.ai" and ai_off:
            continue
        for r in _ai_paths(block) if ai_off else []:
            errors.append(f"{name}: '{r}' is about AI, but the AI section is disabled (show_ai=false); do not mention AI")
        refs = block.get("refs") or []
        if not refs:
            errors.append(f"{name}: 'refs' must list the dataset fields the text is based on")
        for r in refs:
            ok, v = resolve(ds, r)
            if not ok:
                errors.append(f"{name}: ref '{r}' does not exist in dataset.json")
            elif v is None:
                errors.append(f"{name}: ref '{r}' is null/empty in this dataset; pick another story")
        texts = {k: block.get(k) for k in ("text", "headline") if block.get(k)}
        if name.startswith("stories") and not block.get("headline"):
            errors.append(f"{name}: missing headline")
        stat = block.get("stat")
        if stat:
            if get_path(ds, stat.get("ref", "")) is None:
                errors.append(f"{name}: stat.ref '{stat.get('ref')}' is missing or null")
            if stat.get("ref") and stat["ref"] not in refs:
                warnings.append(f"{name}: stat.ref should also be listed in refs")
        for k, txt in texts.items():
            for m in NPH.finditer(txt):
                ok, v = resolve(ds, m.group(1))
                if ok and v is None:
                    errors.append(f"{name}.{k}: placeholder {{{m.group(1)}}} is null in this dataset")
            try:
                out = render_text(txt, ds, fmt)
            except KeyError as e:
                errors.append(f"{name}.{k}: placeholder {{{e.args[0]}}} not found in dataset.json")
                continue
            except ValueError as e:
                errors.append(f"{name}.{k}: {e}")
                continue
            literal = NPH.sub("", txt)
            if re.search(r"\d", literal):
                warnings.append(f"{name}.{k}: contains literal digits; numbers must come from {{placeholders}}")
            lim = {"title": 60, "tagline": 110, "headline": 60}.get(k if k == "headline" else name, 320)
            if len(out) > lim:
                warnings.append(f"{name}.{k}: {len(out)} chars (recommended <= {lim})")
    return errors, warnings


def skeleton(ds: dict, lang: str, dataset_bytes: bytes) -> dict:
    """Structure only: suggests the top insights as stories, no prose."""
    stories = [{"id": i["id"], "icon": "star", "headline": "", "text": "", "stat": {"ref": i["ref"], "label": ""},
                "refs": [i["ref"]]} for i in ds.get("insights", [])[:7]]
    return {"schema_version": "1.0.0", "lang": lang, "dataset_sha256": hashlib.sha256(dataset_bytes).hexdigest(),
            "title": {"text": "", "refs": ["period.label"]}, "tagline": {"text": "", "refs": ["totals.commits"]},
            "intro": {"text": "", "refs": ["totals.commits"]}, "stories": stories,
            "sections": {k: {"headline": "", "text": "", "refs": []} for k in NARRATIVE_SECTIONS},
            "cards": {"stories": [s["id"] for s in stories[:3]]}}


# ============================================================================ fragments

def esc(s) -> str:
    return html.escape(str(s), quote=True)


def identicon(seed: str) -> str:
    """GitHub-style default avatar: 5x5 mirrored grid, one colour derived from the seed, on #f0f0f0."""
    h = hashlib.md5(seed.encode("utf-8")).digest()
    color = f"hsl({(h[13] << 8 | h[14]) % 360}, {45 + h[15] % 20}%, {48 + h[12] % 14}%)"
    cells = []
    for c in range(3):
        for r in range(5):
            if h[c * 5 + r] % 2 == 0:
                for x in {c, 4 - c}:
                    cells.append(f'<rect x="{1 + 2 * x}" y="{1 + 2 * r}" width="2" height="2"/>')
    return (f'<svg viewBox="0 0 12 12" shape-rendering="crispEdges" aria-hidden="true">'
            f'<rect width="12" height="12" fill="#f0f0f0"/><g fill="{color}">{"".join(cells)}</g></svg>')


class Frags:
    def __init__(self, ds, narr, fmt: Fmt, strings, icons, raw_dir: Path | None = None):
        self.ds, self.n, self.f, self.s, self.icons, self.raw = ds, narr, fmt, strings, icons, raw_dir

    # ---------------------------------------------------------------- profile
    def _avatar(self, file, seed):
        """Downloaded photo embedded as a data URI, or the GitHub-style identicon."""
        uri = data_uri(self.raw / file) if file and self.raw else None
        inner = f'<img src="{uri}" alt="">' if uri else identicon(seed)
        return f'<span class="avatar">{inner}</span>'

    def avatar(self):
        prof = self.ds["profile"]
        return self._avatar(prof.get("avatar_file"), prof.get("login") or prof["display_name"])

    def ai_tile(self, layout="stack", alt="repos_active"):
        """AI tile when the AI section is shown; otherwise the `alt` total (repos_active, files_touched)."""
        if not _ai_hidden(self.ds):
            return self._tile("tile ai", "sparkle", self.f.pct(self.ds["ai"]["assisted_pct"]), self.s["ai_assisted"], layout)
        icon = {"repos_active": "repo", "files_touched": "file"}[alt]
        return self._tile("tile", icon, self.f.int(self.ds["totals"][alt]), self.s[alt], layout)

    def _tile(self, cls, icon, value, label, layout="stack"):
        if layout == "stack":
            return f'<div class="{cls}">{self.icon(icon)}{self._num(value)}<span>{esc(label)}</span></div>'
        return f'<div class="{cls}"><span class="lab">{self.icon(icon)}{esc(label)}</span>{self._num(value)}</div>'

    def num(self, path, cls=""):
        """Tile figure. --len lets the CSS shrink long numbers to the tile width instead of overflowing."""
        ok, v = resolve(self.ds, path)
        if not ok:
            raise KeyError(path)
        return self._num(self.f.apply(v, None, path), cls)

    def _num(self, text, cls=""):
        return f'<b class="{cls}" style="--len:{len(text)}">{esc(text)}</b>'

    def icon(self, name, cls="ico"):
        body = self.icons.get(name) or self.icons["star"]
        return (f'<svg class="{cls}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" '
                f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{body}</svg>')

    # ---------------------------------------------------------------- heatmap
    def heatmap(self, cell=11, gap=3, labels=True, radius=2, font=10):
        cal, unit = _calendar_source(self.ds, self.s)
        days = cal["days"]
        import datetime as dt
        start = dt.date.fromisoformat(days[0]["date"])
        off = self.f.week.index(start.weekday())
        cols = (len(days) + off + 6) // 7
        lx = (font * 2.4) if labels else 0
        ty = (font + 6) if labels else 0
        step = cell + gap
        w = lx + cols * step - gap
        h = ty + 7 * step - gap
        out = [f'<svg class="hm" viewBox="0 0 {w:g} {h:g}" width="{w:g}" height="{h:g}" role="img" '
               f'aria-label="{esc(self.s["contributions"])}">']
        last_m = None
        for i, d in enumerate(days):
            idx = i + off
            c, r = idx // 7, idx % 7
            x, y = lx + c * step, ty + r * step
            month = d["date"][5:7]
            # label a month on the first column whose top day belongs to it (GitHub-like)
            if labels and r == 0 and d["date"][8:10] <= "07" and month != last_m and c < cols - 1:
                out.append(f'<text x="{x:g}" y="{font:g}" font-size="{font}">{esc(self.s["month_short"][int(month) - 1])}</text>')
                last_m = month
            title = f'{d["count"]} {unit} · {self.f.date(d["date"])}'
            out.append(f'<rect class="l{d["level"]}" x="{x:g}" y="{y:g}" width="{cell}" height="{cell}" rx="{radius}"><title>{esc(title)}</title></rect>')
        if labels:
            for r, wd in enumerate(self.f.week):
                if wd in (0, 2, 4):  # Mon, Wed, Fri
                    out.append(f'<text x="0" y="{ty + r * step + cell - 1:g}" font-size="{font}">{esc(self.s["weekday_short"][wd])}</text>')
        out.append("</svg>")
        return "".join(out)

    def heatmap_legend(self, cell=11):
        sq = "".join(f'<svg class="hm" width="{cell}" height="{cell}" viewBox="0 0 {cell} {cell}"><rect class="l{i}" width="{cell}" height="{cell}" rx="2"/></svg>' for i in range(5))
        return f'<span class="hm-legend">{esc(self.s["less"])} {sq} {esc(self.s["more"])}</span>'

    # ---------------------------------------------------------------- bar charts
    def bars(self, values, labels, w=640, h=160, label_every=1, highlight_max=True, fmt_vals=False):
        n = len(values)
        mx = max(values) or 1
        pad_b = 22
        bw = w / n
        out = [f'<svg class="chart" viewBox="0 0 {w} {h}" width="100%" role="img">']
        for y in (0.5, 1.0):
            gy = (h - pad_b) * (1 - y) + 4
            out.append(f'<line class="grid" x1="0" x2="{w}" y1="{gy:.1f}" y2="{gy:.1f}"/>')
        peak = values.index(mx) if any(values) else -1
        for i, v in enumerate(values):
            bh = (h - pad_b - 8) * v / mx
            x = i * bw + bw * 0.14
            cls = "bar peak" if (highlight_max and i == peak) else ("bar" if v else "bar dim")
            bh_draw = max(bh, 2 if v else 1.5)
            out.append(f'<rect class="{cls}" x="{x:.1f}" y="{h - pad_b - bh_draw:.1f}" width="{bw * 0.72:.1f}" height="{bh_draw:.1f}" rx="2">'
                       f'<title>{esc(labels[i])}: {v}</title></rect>')
            if i % label_every == 0:
                out.append(f'<text x="{i * bw + bw / 2:.1f}" y="{h - 6}" font-size="11" text-anchor="middle">{esc(labels[i])}</text>')
        out.append("</svg>")
        return "".join(out)

    def hours_chart(self, **kw):
        return self.bars(self.ds["time"]["by_hour"], [self.f.hour_tick(h) for h in range(24)], label_every=3, **kw)

    def weekday_chart(self, **kw):
        wd = self.ds["time"]["by_weekday"]
        return self.bars([wd[i] for i in self.f.week], [self.s["weekday_short"][i] for i in self.f.week], **kw)

    def months_chart(self, **kw):
        ms = self.ds["calendar"]["months"]
        return self.bars([m["commits"] for m in ms], [self.s["month_short"][int(m["month"][5:7]) - 1] for m in ms], **kw)

    def punchcard(self, w=720, h=230):
        p = self.ds["time"]["punchcard"]
        mx = max(max(r) for r in p) or 1
        lx, ty = 26, 18
        cw, ch = (w - lx) / 24, (h - ty) / 7
        out = [f'<svg class="chart" viewBox="0 0 {w} {h}" width="100%" role="img">']
        for hgt in range(0, 24, 3):
            out.append(f'<text x="{lx + hgt * cw + cw / 2:.1f}" y="11" font-size="11" text-anchor="middle">{esc(self.f.hour_tick(hgt))}</text>')
        for row, r in enumerate(self.f.week):
            out.append(f'<text x="0" y="{ty + row * ch + ch / 2 + 4:.1f}" font-size="11">{esc(self.s["weekday_short"][r])}</text>')
            for c in range(24):
                v = p[r][c]
                rad = (min(cw, ch) / 2 - 2) * math.sqrt(v / mx) if v else 1.2
                attr = 'class="dot"' if v else 'style="fill:var(--border)"'
                out.append(f'<circle {attr} cx="{lx + c * cw + cw / 2:.1f}" cy="{ty + row * ch + ch / 2:.1f}" r="{rad:.1f}">'
                           f'<title>{esc(self.s["weekday_names"][r])} {esc(self.f.hour(c))}: {v}</title></circle>')
        out.append("</svg>")
        return "".join(out)

    def donut(self, pct_value, size=140, stroke=16, label=None):
        r = (size - stroke) / 2
        circ = 2 * math.pi * r
        dash = circ * max(0.0, min(100.0, pct_value)) / 100
        lbl = esc(label if label is not None else self.f.pct(pct_value))
        return (f'<svg class="donut" viewBox="0 0 {size} {size}" width="{size}" height="{size}" role="img">'
                f'<circle cx="{size/2}" cy="{size/2}" r="{r}" fill="none" style="stroke:var(--bg-emphasis)" stroke-width="{stroke}"/>'
                f'<circle cx="{size/2}" cy="{size/2}" r="{r}" fill="none" style="stroke:var(--done)" stroke-width="{stroke}" '
                f'stroke-dasharray="{dash:.2f} {circ:.2f}" stroke-linecap="round" transform="rotate(-90 {size/2} {size/2})"/>'
                f'<text x="50%" y="50%" text-anchor="middle" dominant-baseline="central" font-size="{size/6.2:.0f}" font-weight="700" style="fill:var(--fg)">{lbl}</text></svg>')

    # ---------------------------------------------------------------- languages
    def _lang_rows(self, k=6):
        top = self.ds["languages"]["top"]
        rows = top[:k]
        rest = sum(l["share_pct"] for l in top[k:])
        if rest > 0:
            rows = rows + [{"name": f"Other ({len(top[k:])})", "color": "#8b949e", "share_pct": round(rest, 1), "churn": 0}]
        return rows

    def langbar(self, k=6):
        return '<div class="langbar">' + "".join(
            f'<span style="width:{l["share_pct"]}%;background:{l["color"]}" title="{esc(l["name"])} {self.f.pct(l["share_pct"])}"></span>'
            for l in self._lang_rows(k)) + "</div>"

    def lang_legend(self, k=6):
        return '<ul class="legend">' + "".join(
            f'<li><i style="background:{l["color"]}"></i><b>{esc(l["name"])}</b> <em>{self.f.pct(l["share_pct"])}</em></li>'
            for l in self._lang_rows(k)) + "</ul>"

    def lang_table(self):
        rows = "".join(f'<tr><td><i class="dot-c" style="background:{l["color"]}"></i>{esc(l["name"])}</td>'
                       f'<td class="num">{self.f.int(l["commits"])}</td><td class="num add">+{self.f.int(l["lines_added"])}</td>'
                       f'<td class="num del">\u2212{self.f.int(l["lines_deleted"])}</td><td class="num">{self.f.int(l["files"])}</td>'
                       f'<td class="num">{self.f.pct(l["share_pct"])}</td></tr>' for l in self.ds["languages"]["top"])
        return rows or self._empty_row(6)

    def _empty_row(self, n):
        return f'<tr><td colspan="{n}" class="muted">{esc(self.s["no_data"])}</td></tr>'

    # ---------------------------------------------------------------- repos / files
    def platform_badges(self):
        plats = [p for p in self.ds["sources"]["platforms"] if p["active"] or p["repos"]]
        icon = {"github": "branch", "gitlab": "branch", "bitbucket": "branch", "azure": "server", "gitea": "branch",
                "codeberg": "branch", "local": "server", "other": "globe"}
        return "".join(f'<span class="badge">{self.icon(icon.get(p["id"], "globe"))}{esc(p["label"])}</span>' for p in plats)

    def repos_table(self, k=10):
        out = []
        for r in self.ds["repos"]["top"][:k]:
            lock = self.icon("lock") if r["visibility"] != "public" else self.icon("repo")
            lang = esc(r["top_language"] or self.s["no_data"])
            out.append(f'<tr><td><span class="repo-name">{lock}{esc(r["full_name"])}</span></td>'
                       f'<td class="num">{self.f.int(r["commits"])}</td>'
                       f'<td class="num add">+{self.f.int(r["lines_added"])}</td><td class="num del">\u2212{self.f.int(r["lines_deleted"])}</td>'
                       f'<td>{lang}</td><td class="share"><span class="sharebar"><span style="width:{r["share_pct"]}%"></span></span>'
                       f'<span class="num">{self.f.pct(r["share_pct"])}</span></td></tr>')
        if self.ds["repos"]["private_hidden"]:
            note = self.s["private_hidden"].replace("{n}", self.f.int(self.ds["repos"]["private_hidden"]))
            out.append(f'<tr><td colspan="6" class="muted">{self.icon("lock")} {esc(note)}</td></tr>')
        return "".join(out) or self._empty_row(6)

    def files_table(self):
        out = [f'<tr><td class="mono">{esc(x["path"])}</td><td class="muted">{esc(x["repo"])}</td>'
               f'<td class="num">{self.f.int(x["commits"])}</td><td class="num">{self.f.int(x["churn"])}</td></tr>'
               for x in self.ds["files"]["top"]]
        return "".join(out) or self._empty_row(4)

    # ---------------------------------------------------------------- highlights / messages / collab
    def commit_box(self, key, title, icon):
        c = self.ds["highlights"].get(key)
        if not c:
            return f'<div class="moment"><h4>{self.icon(icon)}{esc(title)}</h4><p class="muted">{esc(self.s["no_data"])}</p></div>'
        return (f'<div class="moment"><h4>{self.icon(icon)}{esc(title)}</h4>'
                f'<p class="subject">{esc(c["subject"])}</p>'
                f'<p class="meta"><span class="mono">{esc(c["hash"])}</span> · {esc(c["repo"])} · {esc(self.f.date(c["date"]))} {esc(c["time"])}</p>'
                f'<p class="meta"><span class="add">+{self.f.int(c["lines_added"])}</span> <span class="del">\u2212{self.f.int(c["lines_deleted"])}</span>'
                f' · {self.f.int(c["files"])} {esc(self.s["file"].lower())}s</p></div>')

    def moments(self):
        return "".join([self.commit_box("first_commit", self.s["first_commit"], "rocket"),
                        self.commit_box("last_commit", self.s["last_commit"], "moon"),
                        self.commit_box("biggest_commit", self.s["biggest_commit"], "zap"),
                        self.commit_box("biggest_cleanup", self.s["biggest_cleanup"], "trash")])

    def words(self, k=15):
        ws = self.ds["messages"]["top_words"][:k]
        if not ws:
            return f'<p class="muted">{esc(self.s["no_data"])}</p>'
        mx = ws[0]["count"]
        return '<div class="words">' + "".join(
            f'<span class="word" style="font-size:{0.85 + 0.75 * w["count"] / mx:.2f}em">{esc(w["word"])}<em>{w["count"]}</em></span>' for w in ws) + "</div>"

    def conv_types(self):
        ts = self.ds["messages"]["conventional_types"]
        return '<div class="chips">' + "".join(f'<span class="chip mono">{esc(t["type"])}<em>{t["count"]}</em></span>' for t in ts) + "</div>"

    def people(self, rows, key):
        if not rows:
            return f'<p class="muted">{esc(self.s["none_yet"])}</p>'
        out = []
        for p in rows[:8]:
            cw = lambda n: self.s["commit" if n == 1 else "commits"]
            extra = (f'{p["commits"]} {cw(p["commits"])}' if key == "co" else
                     f'{p["shared_repos"]} repo{"s" if p["shared_repos"] != 1 else ""} · {p["their_commits"]} {cw(p["their_commits"])}')
            out.append(f'<li>{self._avatar(p.get("avatar_file"), p["name"])}<span><b>{esc(p["name"])}</b>'
                       f'<em>{esc(extra)}</em></span></li>')
        return '<ul class="people">' + "".join(out) + "</ul>"

    def coauthors(self):
        return self.people(self.ds["collaboration"]["coauthors"], "co")

    def shared_people(self):
        return self.people(self.ds["collaboration"]["shared_repo_people"], "sh")

    def ai_tools(self):
        ts = self.ds["ai"]["by_tool"]
        if not ts:
            return f'<p class="muted">{esc(self.s["no_data"])}</p>'
        mx = ts[0]["commits"]
        return '<ul class="tools">' + "".join(
            f'<li><span>{self.icon("sparkle")}{esc(t["label"])}</span><span class="toolbar"><span style="width:{100 * t["commits"] / mx:.0f}%"></span></span>'
            f'<b class="num">{self.f.int(t["commits"])}</b></li>' for t in ts) + "</ul>"

    def ai_donut(self, size=140):
        return self.donut(self.ds["ai"]["assisted_pct"], size=size)

    def yoy_rows(self):
        y = self.ds.get("yoy")
        if not y:
            return ""
        out = []
        for k, d in y["deltas"].items():
            is_pct = k.endswith("pct")
            fv = self.f.pct if is_pct else self.f.int
            ch = d["delta"]
            cls = "add" if ch > 0 else "del" if ch < 0 else "muted"
            change = (self.f.signed(ch) + (" pp" if is_pct else "")) + (f' ({self.f.signed_pct(d["pct"])})' if d.get("pct") is not None and not is_pct else "")
            out.append(f'<tr><td>{esc(self.s["yoy_metrics"].get(k, k))}</td><td class="num">{fv(d["previous"])}</td>'
                       f'<td class="num">{fv(d["current"])}</td><td class="num {cls}">{esc(change)}</td></tr>')
        return "".join(out)

    def enrichment(self):
        e = self.ds.get("enrichment") or {}
        out = []
        for plat, d in _enrichment_rows(self.ds):
            label = C.PLATFORM_LABELS.get(plat, plat)
            items = [("pulse", d["contributions_total"], self.s["contributions_total"])] if d.get("contributions_total") is not None else []
            items += [("pr", d["prs_opened"], self.s["prs_opened"]), ("merge", d["prs_merged"], self.s["prs_merged"]),
                     ("eye", d["reviews"], self.s["reviews"]), ("issue", d["issues_opened"], self.s["issues_opened"])]
            tiles = "".join(f'<div class="tile">{self.icon(i)}<b>{self.f.int(v)}</b><span>{esc(t)}</span></div>' for i, v, t in items)
            if d.get("avg_hours_to_merge") is not None:
                tiles += f'<div class="tile">{self.icon("clock")}<b>{self.f.hours(d["avg_hours_to_merge"])}</b><span>{esc(self.s["avg_merge"])}</span></div>'
            out.append(f'<h3 class="sub">{esc(label)}</h3><div class="tiles">{tiles}</div>')
        return "".join(out)

    # ---------------------------------------------------------------- contributions (GitHub)
    def contrib_tiles(self, layout="stack", k=4):
        """Headline tiles when GitHub contributions are available: total first, then what makes it up."""
        c = _contrib(self.ds)
        if not c:
            return ""
        parts = {b["id"]: b["count"] for b in c["breakdown"]}
        cal = c.get("calendar") or self.ds["calendar"]
        items = [("tile hl", "pulse", c["total"], self.s["contributions_total"]),
                 ("tile", "commit", self.ds["totals"]["commits"], self.s["commits"]),
                 ("tile", "pr", parts.get("prs", 0), self.s["contrib_types"]["prs"]),
                 ("tile", "eye", parts.get("reviews", 0), self.s["reviews"])]
        if not _ai_hidden(self.ds):
            items.append(("tile ai", "sparkle", self.f.pct(self.ds["ai"]["assisted_pct"]), self.s["ai_assisted"]))
        items += [("tile", "issue", parts.get("issues", 0), self.s["contrib_types"]["issues"]),
                  ("tile", "calendar", cal["active_days"], self.s["active_days"]),
                  ("tile", "flame", cal["longest_streak"]["days"], self.s["longest_streak"])]
        return "".join(self._tile(cls, icon, v if isinstance(v, str) else self.f.int(v), lab, layout)
                       for cls, icon, v, lab in items[:k])

    def contrib_bar(self):
        c = _contrib(self.ds)
        if not c:
            return ""
        return '<div class="langbar">' + "".join(
            f'<span style="width:{b["share_pct"]}%;background:{CONTRIB_COLORS[b["id"]]}" '
            f'title="{esc(self.s["contrib_types"][b["id"]])} {self.f.pct(b["share_pct"])}"></span>' for b in c["breakdown"]) + "</div>"

    def contrib_legend(self, counts=1):
        c = _contrib(self.ds)
        if not c:
            return ""
        return '<ul class="legend">' + "".join(
            f'<li><i style="background:{CONTRIB_COLORS[b["id"]]}"></i><b>{esc(self.s["contrib_types"][b["id"]])}</b> '
            f'<em>{(self.f.int(b["count"]) + " · ") if counts else ""}{self.f.pct(b["share_pct"])}</em></li>' for b in c["breakdown"]) + "</ul>"

    def calendar_facts(self):
        cal, unit = _calendar_source(self.ds, self.s)
        bd, streak, gap = cal["busiest_day"], cal["longest_streak"]["days"], cal["longest_break"]["days"]
        facts = [(f'{self.f.int(streak)} {self.s["days"]}', self.s["longest_streak"]),
                 (self.f.date(bd["date"]) if bd else self.s["no_data"], f'{self.s["busiest_day"]} · {self.f.int(bd["count"]) if bd else 0} {unit}')]
        if _contrib(self.ds) is None and self.ds["calendar"]["busiest_month"]:
            bm = self.ds["calendar"]["busiest_month"]
            facts.append((self.f.month(bm["month"]), f'{self.s["busiest_month"]} · {self.f.int(bm["commits"])} {self.s["commits"]}'))
        facts += [(f'{self.f.int(gap)} {self.s["days"]}', self.s["longest_break"]),
                  (self.f.pct(cal["active_days_pct"]), self.s["active_days"])]
        return "".join(f'<div class="fact"><b>{esc(v)}</b><span>{esc(lab)}</span></div>' for v, lab in facts)

    def pr_tiles(self):
        c = _contrib(self.ds)
        if not c:
            return ""
        p, r, i = c["prs"], c["reviews"], c["issues"]
        hours = lambda v: self.f.hours(v) if v is not None else self.s["no_data"]
        items = [("pr", self.f.int(p["opened"]), self.s["prs_opened"]), ("merge", self.f.int(p["merged"]), self.s["prs_merged"]),
                 ("chart", self.f.pct(p["merge_rate_pct"]), self.s["merge_rate"]),
                 ("clock", hours(p["median_hours_to_merge"]), self.s["median_merge"]),
                 ("eye", self.f.int(r["total"]), self.s["reviews"]),
                 ("people", self.f.num1(r["per_pr"]) if r["per_pr"] is not None else self.s["no_data"], self.s["per_pr"]),
                 ("issue", self.f.int(i["opened"]), self.s["issues_opened"]), ("issue", self.f.int(i["closed"]), self.s["issues_closed"])]
        return '<div class="tiles small four">' + "".join(self._tile("tile", ic, v, lab) for ic, v, lab in items) + "</div>"

    def prs_chart(self, **kw):
        c = _contrib(self.ds)
        if not c:
            return ""
        ms = c["prs"]["by_month"]
        return self.bars([m["opened"] for m in ms], [self.s["month_short"][int(m["month"][5:7]) - 1] for m in ms], **kw)

    def review_states(self):
        c = _contrib(self.ds)
        states = c["reviews"]["by_state"] if c else []
        if not states:
            return f'<p class="muted">{esc(self.s["no_data"])}</p>'
        mx = states[0]["count"]
        return '<ul class="tools">' + "".join(
            f'<li><span>{self.icon("eye")}{esc(self.s["review_states"].get(st["state"], st["state"]))}</span>'
            f'<span class="toolbar"><span style="width:{100 * st["count"] / mx:.0f}%"></span></span>'
            f'<b class="num">{self.f.int(st["count"])}</b></li>' for st in states) + "</ul>"

    def pr_moments(self):
        c = _contrib(self.ds)
        if not c:
            return ""
        out = []
        for key, icon in (("fastest", "zap"), ("slowest", "clock")):
            p = c["prs"][key]
            if p:
                out.append(f'<div class="moment"><h4>{self.icon(icon)}{esc(self.s[key + "_pr"])}</h4>'
                           f'<p class="subject">{esc(p["title"] or "")}</p>'
                           f'<p class="meta"><span class="mono">#{p["number"]}</span> · {esc(p["repo"])} · {esc(self.f.date(p["date"]))}</p>'
                           f'<p class="meta"><b>{esc(self.f.hours(p["hours"]))}</b> {esc(self.s["to_merge"])}</p></div>')
        return f'<div class="moments">{"".join(out)}</div>' if out else ""

    def contrib_repos(self):
        c = _contrib(self.ds)
        if not c:
            return ""
        out = [f'<tr><td><span class="repo-name">{self.icon("repo")}{esc(r["name"])}</span></td>'
               f'<td class="num">{self.f.int(r["prs"])}</td><td class="num">{self.f.int(r["merged"])}</td>'
               f'<td class="num">{self.f.int(r["reviews"])}</td></tr>' for r in c["repos"]["top"]]
        if c["repos"]["private_hidden"]:
            note = self.s["private_hidden"].replace("{n}", self.f.int(c["repos"]["private_hidden"]))
            out.append(f'<tr><td colspan="4" class="muted">{self.icon("lock")} {esc(note)}</td></tr>')
        return "".join(out) or self._empty_row(4)

    # ---------------------------------------------------------------- stories
    def _story_stat(self, st):
        stat = st.get("stat") or {}
        if not stat.get("ref"):
            return "", ""
        v = get_path(self.ds, stat["ref"])
        return self.f.apply(v, stat.get("format"), stat["ref"]), stat.get("label", "")

    def stories(self):
        out = []
        for st in self.n.get("stories", []):
            val, lab = self._story_stat(st)
            out.append(f'<article class="story">{self.icon(st.get("icon", "star"), "ico story-ico")}'
                       f'<div class="story-stat"><b>{esc(val)}</b><span>{esc(lab)}</span></div>'
                       f'<h3>{esc(render_text(st["headline"], self.ds, self.f))}</h3>'
                       f'<p>{esc(render_text(st.get("text", ""), self.ds, self.f))}</p></article>')
        return "".join(out)

    def card_stories(self, kind):
        want = (self.n.get("cards") or {}).get("stories") or [s["id"] for s in self.n.get("stories", [])]
        by_id = {s["id"]: s for s in self.n.get("stories", [])}
        out = []
        for sid in want[: STORY_LIMIT[kind]]:
            st = by_id[sid]
            val, lab = self._story_stat(st)
            out.append(f'<div class="cstory">{self.icon(st.get("icon", "star"), "ico cstory-ico")}'
                       f'<div class="cstory-body"><h3>{esc(render_text(st["headline"], self.ds, self.f))}</h3>'
                       f'<p>{esc(render_text(st.get("text", ""), self.ds, self.f))}</p></div>'
                       f'<div class="cstory-stat"><b>{esc(val)}</b><span>{esc(lab)}</span></div></div>')
        return "".join(out)


# ============================================================================ markdown fragments

class MdFrags:
    def __init__(self, ds, narr, fmt: Fmt, strings):
        self.ds, self.n, self.f, self.s = ds, narr, fmt, strings

    def heatmap(self):
        import datetime as dt
        days = _calendar_source(self.ds, self.s)[0]["days"]
        start = dt.date.fromisoformat(days[0]["date"])
        off = self.f.week.index(start.weekday())
        cols = (len(days) + off + 6) // 7
        grid =[[" "] * cols for _ in range(7)]
        chars = "·░▒▓█"
        header = [" "] * (cols + 4)
        last = None
        for i, d in enumerate(days):
            c, r = (i + off) // 7, (i + off) % 7
            grid[r][c] = chars[d["level"]]
            m = d["date"][5:7]
            if m != last and c + 3 <= cols:
                lab = self.s["month_short"][int(m) - 1][:3]
                if all(ch == " " for ch in header[c:c + 4]):
                    header[c:c + 3] = list(lab.ljust(3))
                last = m
        rows = ["    " + "".join(header).rstrip()]
        for r, wd in enumerate(self.f.week):
            rows.append(f'{self.s["weekday_short"][wd]:<3} ' + "".join(grid[r]))
        rows.append(f'\n{self.s["less"]} · ░ ▒ ▓ █ {self.s["more"]}')
        return "```text\n" + "\n".join(rows) + "\n```"

    def _q(self, s):
        return '"' + str(s).replace('"', "'") + '"'

    def months_chart(self):
        ms = self.ds["calendar"]["months"]
        mx = max([m["commits"] for m in ms] + [1])
        xs = ", ".join(self._q(self.s["month_short"][int(m["month"][5:7]) - 1]) for m in ms)
        return ("```mermaid\nxychart-beta\n"
                f"    x-axis [{xs}]\n    y-axis {self._q(self.s['commits'])} 0 --> {mx}\n"
                f"    bar [{', '.join(str(m['commits']) for m in ms)}]\n```")

    def hours_chart(self):
        hs = self.ds["time"]["by_hour"]
        return ("```mermaid\nxychart-beta\n"
                f"    x-axis [{', '.join(self._q(self.f.hour_tick(h)) for h in range(24))}]\n"
                f"    y-axis {self._q(self.s['commits'])} 0 --> {max(hs + [1])}\n    bar [{', '.join(map(str, hs))}]\n```")

    def weekday_table(self):
        wd = self.ds["time"]["by_weekday"]
        mx = max(wd + [1])
        rows = [f"| {self.s['weekday_names'][i].capitalize()} | {'█' * round(12 * v / mx) or ('▏' if v else '')} {v} |" for i, v in ((i, wd[i]) for i in self.f.week)]
        return f"| {self.s['by_weekday']} | {self.s['commits']} |\n|---|---|\n" + "\n".join(rows)

    def lang_pie(self):
        top = self.ds["languages"]["top"][:6]
        if not top:
            return "_" + self.s["no_data"] + "_"
        return "```mermaid\npie showData\n" + "\n".join(f"    {self._q(l['name'])} : {l['churn']}" for l in top) + "\n```"

    def lang_table(self):
        rows = [f"| {l['name']} | {self.f.int(l['commits'])} | +{self.f.int(l['lines_added'])} / −{self.f.int(l['lines_deleted'])} | {self.f.pct(l['share_pct'])} |"
                for l in self.ds["languages"]["top"]]
        return f"| {self.s['languages_title']} | {self.s['commits']} | {self.s['lines']} | {self.s['share']} |\n|---|--:|--:|--:|\n" + "\n".join(rows)

    def repos_table(self):
        rows = []
        for i, r in enumerate(self.ds["repos"]["top"][:10], 1):
            bar = "█" * max(1, round(r["share_pct"] / 10))
            rows.append(f"| {i} | {'🔒 ' if r['visibility'] != 'public' else ''}**{r['full_name']}** | {self.f.int(r['commits'])} | "
                        f"+{self.f.int(r['lines_added'])} / −{self.f.int(r['lines_deleted'])} | {r['top_language'] or '—'} | `{bar}` {self.f.pct(r['share_pct'])} |")
        hidden = self.ds["repos"]["private_hidden"]
        note = f"\n\n_🔒 {self.s['private_hidden'].replace('{n}', self.f.int(hidden))}_" if hidden else ""
        return (f"| # | {self.s['repo']} | {self.s['commits']} | {self.s['lines']} | {self.s['top_language']} | {self.s['share']} |\n"
                "|--:|---|--:|--:|---|---|\n" + "\n".join(rows) + note)

    def files_table(self):
        rows = [f"| `{x['path']}` | {x['repo']} | {self.f.int(x['commits'])} | {self.f.int(x['churn'])} |" for x in self.ds["files"]["top"]]
        return f"| {self.s['file']} | {self.s['repo']} | {self.s['commits']} | {self.s['churn']} |\n|---|---|--:|--:|\n" + "\n".join(rows)

    def moments(self):
        h = self.ds["highlights"]
        rows = []
        for key, lab, emo in (("first_commit", "first_commit", "🚀"), ("last_commit", "last_commit", "🌙"),
                              ("biggest_commit", "biggest_commit", "⚡"), ("biggest_cleanup", "biggest_cleanup", "🧹")):
            c = h.get(key)
            if c:
                rows.append(f"| {emo} {self.s[lab]} | `{c['hash']}` {c['subject'].replace('|', '/')} | {c['repo']} | "
                            f"{self.f.date(c['date'])} {c['time']} | +{self.f.int(c['lines_added'])} / −{self.f.int(c['lines_deleted'])} |")
        return "| | Commit | " + self.s["repo"] + " | | " + self.s["lines"] + " |\n|---|---|---|---|--:|\n" + "\n".join(rows)

    def words(self):
        return " ".join(f"`{w['word']}`<sup>{w['count']}</sup>" for w in self.ds["messages"]["top_words"]) or "—"

    def conv_types(self):
        return " ".join(f"`{t['type']}`×{t['count']}" for t in self.ds["messages"]["conventional_types"]) or "—"

    def people(self, rows, kind):
        if not rows:
            return "_" + self.s["none_yet"] + "_"
        cw = lambda n: self.s["commit" if n == 1 else "commits"]
        img = lambda p: f'<img src="{p["avatar_url"]}" width="20" height="20" alt=""> ' if p.get("avatar_url") else ""
        if kind == "co":
            return "\n".join(f"- {img(p)}**{p['name']}** · {p['commits']} {cw(p['commits'])}" for p in rows)
        return "\n".join(f"- {img(p)}**{p['name']}** · {p['shared_repos']} repo{'s' if p['shared_repos'] != 1 else ''} · "
                         f"{p['their_commits']} {cw(p['their_commits'])}" for p in rows)

    def avatar(self):
        url = self.ds["profile"].get("avatar_url")
        return f'<img src="{url}" width="88" height="88" alt="">' if url else ""

    def ai_section(self):
        if _ai_hidden(self.ds):
            return ""
        a = self.ds["ai"]
        return (f"## \U0001f916 {self.s['ai_title']}\n\n{self._sec('ai')}\n\n**{self.f.pct(a['assisted_pct'])}** {self.s['commits']} "
                f"{self.s['ai_assisted']} \u00b7 **{self.f.pct(a['assisted_lines_pct'])}** {self.s['ai_lines']}\n\n{self.ai_pie()}")

    def ai_pie(self):
        a = self.ds["ai"]
        if not a["assisted_commits"]:
            return "_" + self.s["no_data"] + "_"
        rest = self.ds["totals"]["commits"] - a["assisted_commits"]
        lines = [f"    {self._q(t['label'])} : {t['commits']}" for t in a["by_tool"]]
        lines.append(f"    {self._q(self.s['no_ai'])} : {rest}")
        return "```mermaid\npie showData\n" + "\n".join(lines) + "\n```"

    def yoy_table(self):
        y = self.ds.get("yoy")
        if not y:
            return ""
        rows = []
        for k, d in y["deltas"].items():
            is_pct = k.endswith("pct")
            fv = self.f.pct if is_pct else self.f.int
            arrow = "📈" if d["delta"] > 0 else "📉" if d["delta"] < 0 else "➖"
            ch = self.f.signed(d["delta"]) + (" pp" if is_pct else "") + (f" ({self.f.signed_pct(d['pct'])})" if d.get("pct") is not None and not is_pct else "")
            rows.append(f"| {self.s['yoy_metrics'].get(k, k)} | {fv(d['previous'])} | {fv(d['current'])} | {arrow} {ch} |")
        return (f"| {self.s['metric']} | {y['previous_label']} | {self.ds['period']['label']} | {self.s['change']} |\n"
                "|---|--:|--:|--:|\n" + "\n".join(rows))

    def enrichment(self):
        rows = []
        for plat, d in _enrichment_rows(self.ds):
            total = self.f.int(d["contributions_total"]) if d.get("contributions_total") is not None else "\u2014"
            rows.append(f"| {C.PLATFORM_LABELS.get(plat, plat)} | {total} | {d['prs_opened']} | {d['prs_merged']} | {d['reviews']} | {d['issues_opened']} | "
                        f"{self.f.hours(d['avg_hours_to_merge']) if d.get('avg_hours_to_merge') is not None else '—'} |")
        if not rows:
            return ""
        return (f"| | {self.s['contributions_total']} | {self.s['prs_opened']} | {self.s['prs_merged']} | {self.s['reviews']} | {self.s['issues_opened']} | {self.s['avg_merge']} |\n"
                "|---|--:|--:|--:|--:|--:|--:|\n" + "\n".join(rows))

    def stories(self):
        out = []
        emo = {"moon": "🌙", "sun": "☀️", "flame": "🔥", "sparkle": "✨", "trophy": "🏆", "calendar": "📅", "clock": "⏰",
               "repo": "📦", "code": "💻", "people": "👥", "trash": "🧹", "zap": "⚡", "rocket": "🚀", "coffee": "☕",
               "bug": "🐛", "chart": "📊", "star": "⭐", "message": "💬", "branch": "🌿", "commit": "🟢"}
        for st in self.n.get("stories", []):
            stat = st.get("stat") or {}
            v = self.f.apply(get_path(self.ds, stat["ref"]), stat.get("format"), stat["ref"]) if stat.get("ref") else ""
            head = render_text(st["headline"], self.ds, self.f)
            body = render_text(st.get("text", ""), self.ds, self.f)
            out.append(f"> {emo.get(st.get('icon'), '⭐')} **{head}**" + (f" — `{v}` {stat.get('label', '')}" if v else "") + f"  \n> {body}")
        return "\n>\n".join(out)

    def badges(self):
        return " · ".join(f"`{p['label']}`" for p in self.ds["sources"]["platforms"])

    def people_co(self):
        return self.people(self.ds["collaboration"]["coauthors"], "co")

    def people_shared(self):
        return self.people(self.ds["collaboration"]["shared_repo_people"], "sh")

    def _sec(self, key):
        b = (self.n.get("sections") or {}).get(key) or {}
        head = render_text(b.get("headline", ""), self.ds, self.f)
        text = render_text(b.get("text", ""), self.ds, self.f)
        return (f"**{head}** " if head else "") + text

    def yoy_section(self):
        y = self.ds.get("yoy")
        if not y:
            return ""
        title = self.s["yoy_title"].replace("{prev}", y["previous_label"])
        return f"## 📈 {title}\n\n{self._sec('yoy')}\n\n{self.yoy_table()}"

    def enrichment_section(self):
        table = self.enrichment()
        return f"## 🔀 {self.s['enrichment_title']}\n\n{self._sec('enrichment')}\n\n{table}" if table else ""

    def summary_table(self):
        """Headline numbers: total contributions and their parts with GitHub, otherwise the commit totals."""
        c, t = _contrib(self.ds), self.ds["totals"]
        if c:
            parts = {b["id"]: b["count"] for b in c["breakdown"]}
            cells = [("🌐", self.s["contributions_total"], c["total"]), ("🟢", self.s["commits"], t["commits"]),
                     ("🔀", self.s["contrib_types"]["prs"], parts.get("prs", 0)), ("👀", self.s["reviews"], parts.get("reviews", 0)),
                     ("🐛", self.s["contrib_types"]["issues"], parts.get("issues", 0)),
                     ("🔥", self.s["longest_streak"], f"{(c.get('calendar') or self.ds['calendar'])['longest_streak']['days']} {self.s['days']}")]
        else:
            cells = [("🟢", self.s["commits"], t["commits"]), ("➕", self.s["lines_added"], t["lines_added"]),
                     ("➖", self.s["lines_deleted"], t["lines_deleted"]), ("📁", self.s["repos_active"], t["repos_active"]),
                     ("📅", self.s["active_days"], t["active_days"]),
                     ("🔥", self.s["longest_streak"], f"{self.ds['calendar']['longest_streak']['days']} {self.s['days']}")]
        val = lambda v: v if isinstance(v, str) else self.f.int(v)
        return ("| " + " | ".join(f"{e} {lab}" for e, lab, _ in cells) + " |\n|" + ":-:|" * len(cells) + "\n| "
                + " | ".join(f"**{val(v)}**" for _, _, v in cells) + " |")

    def calendar_facts(self):
        cal, unit = _calendar_source(self.ds, self.s)
        bd = cal["busiest_day"]
        cells = [(self.s["busiest_day"], f"{self.f.date(bd['date'])} ({self.f.int(bd['count'])} {unit})" if bd else self.s["no_data"])]
        if not _contrib(self.ds) and self.ds["calendar"]["busiest_month"]:
            bm = self.ds["calendar"]["busiest_month"]
            cells.append((self.s["busiest_month"], f"{self.f.month(bm['month'])} ({self.f.int(bm['commits'])})"))
        cells += [(self.s["longest_streak"], f"{cal['longest_streak']['days']} {self.s['days']}"),
                  (self.s["longest_break"], f"{cal['longest_break']['days']} {self.s['days']}")]
        return ("| " + " | ".join(k for k, _ in cells) + " |\n|" + "---|" * len(cells) + "\n| "
                + " | ".join(v for _, v in cells) + " |")

    def contrib_breakdown(self):
        c = _contrib(self.ds)
        if not c:
            return ""
        return f"**{self.s['contrib_breakdown']}:** " + " · ".join(
            f"{self.s['contrib_types'][b['id']]} **{self.f.int(b['count'])}** ({self.f.pct(b['share_pct'])})" for b in c["breakdown"])

    def prs_section(self):
        c = _contrib(self.ds)
        if not c:
            return ""
        p, r, i = c["prs"], c["reviews"], c["issues"]
        hours = lambda v: self.f.hours(v) if v is not None else "—"
        lines = [f"## 🔀 {self.s['prs_title']}", self._sec("prs"),
                 f"| {self.s['prs_opened']} | {self.s['prs_merged']} | {self.s['merge_rate']} | {self.s['median_merge']} | "
                 f"{self.s['reviews']} | {self.s['issues_opened']} |\n|:-:|:-:|:-:|:-:|:-:|:-:|\n"
                 f"| **{self.f.int(p['opened'])}** | **{self.f.int(p['merged'])}** | **{self.f.pct(p['merge_rate_pct'])}** | "
                 f"**{hours(p['median_hours_to_merge'])}** | **{self.f.int(r['total'])}** | **{self.f.int(i['opened'])}** |"]
        if any(m["opened"] for m in p["by_month"]):
            xs = ", ".join(self._q(self.s["month_short"][int(m["month"][5:7]) - 1]) for m in p["by_month"])
            mx = max(m["opened"] for m in p["by_month"])
            lines.append("```mermaid\nxychart-beta\n" f"    x-axis [{xs}]\n    y-axis {self._q(self.s['prs_opened'])} 0 --> {mx}\n"
                         f"    bar [{', '.join(str(m['opened']) for m in p['by_month'])}]\n```")
        if r["by_state"]:
            lines.append(f"**{self.s['reviews_by_state']}:** " + " · ".join(
                f"{self.s['review_states'].get(s['state'], s['state'])} **{self.f.int(s['count'])}**" for s in r["by_state"]))
        for key, emo in (("fastest", "⚡"), ("slowest", "🐢")):
            if p[key]:
                x = p[key]
                lines.append(f"{emo} **{self.s[key + '_pr']}:** {(x['title'] or '').replace('|', '/')} · `{x['repo']}#{x['number']}` · "
                             f"{self.f.hours(x['hours'])} {self.s['to_merge']}")
        if c["repos"]["top"]:
            rows = "\n".join(f"| {x['name']} | {self.f.int(x['prs'])} | {self.f.int(x['merged'])} | {self.f.int(x['reviews'])} |"
                             for x in c["repos"]["top"])
            lines.append(f"<details>\n<summary>{self.s['contrib_repos']}</summary>\n\n| {self.s['repo']} | PRs | {self.s['prs_merged']} | "
                         f"{self.s['reviews']} |\n|---|--:|--:|--:|\n{rows}\n\n</details>")
        return "\n\n".join(l for l in lines if l)


# ============================================================================ template engine

class Context:
    def __init__(self, ds, narr, fmt, strings, icons, frags, meta, md=None):
        self.ds, self.n, self.f, self.s, self.icons, self.fr, self.meta, self.md = ds, narr, fmt, strings, icons, frags, meta, md

    def text(self, key: str) -> str:
        if key.startswith("t."):
            v = self.s.get(key[2:])
            if v is None:
                raise KeyError(key)
            return str(v)
        if key.startswith("d."):
            path, _, fmt = key[2:].partition("|")
            ok, v = resolve(self.ds, path)
            if not ok:
                raise KeyError(key)
            return self.f.apply(v, fmt or None, path)
        if key.startswith("n."):
            path, _, field = key[2:].rpartition(".")
            block = get_path(self.n, path) if path else None
            if block is None and key.count(".") == 1:
                block, field = self.n.get(key[2:]), "text"
            if not isinstance(block, dict):
                return ""
            return render_text(block.get(field, "") or "", self.ds, self.f)
        if key.startswith("meta."):
            v = get_path(self.meta, key[5:])
            if v is None:
                raise KeyError(key)
            return str(v)
        raise KeyError(key)

    def raw(self, key: str) -> str:
        if key.startswith("icon."):
            return self.fr.icon(key[5:])
        if key.startswith("frag.") or key.startswith("md."):
            name, _, arg = key.split(".", 1)[1].partition(":")
            obj = self.md if key.startswith("md.") else self.fr
            fn = getattr(obj, name, None)
            if fn is None or name.startswith("_"):
                raise KeyError(key)
            if not arg:
                return fn()
            kwargs = {}
            for kv in arg.split(","):
                k, _, v = kv.partition("=")
                kwargs[k] = float(v) if re.fullmatch(r"-?\d+\.\d+", v) else int(v) if re.fullmatch(r"-?\d+", v) else v
            return fn(**kwargs)
        return self.text(key)


def fill(template: str, ctx: Context, escape=True, depth=0) -> str:
    def sub(m):
        raw_key, partial, key = m.groups()
        if partial:
            if depth > 3:
                raise RecursionError("partials nested too deep")
            return fill((T / "partials" / partial).read_text(encoding="utf-8"), ctx, escape, depth + 1)
        if raw_key:
            return ctx.raw(raw_key)
        val = ctx.text(key)
        return esc(val) if escape else val
    return TOKEN.sub(sub, template)


# ============================================================================ PNG export

def find_browser() -> str | None:
    env = os.environ.get("CHROME_PATH")
    if env and Path(env).exists():
        return env
    cands = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for c in cands:
        if Path(c).exists():
            return c
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "chrome"):
        p = shutil.which(name)
        if p:
            return p
    return None


def data_uri(path: Path) -> str | None:
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}.get(path.suffix.lower())
    if not mime or not path.exists():
        return None
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def png_size(path: Path):
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24]) if head[:8] == b"\x89PNG\r\n\x1a\n" else None


def export_png(html_path: Path, png_path: Path, w: int, h: int) -> str:
    try:
        from playwright.sync_api import sync_playwright  # optional, only if already installed
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
            pg.goto(html_path.resolve().as_uri())
            pg.screenshot(path=str(png_path))
            b.close()
        return "playwright"
    except Exception:
        pass
    exe = find_browser()
    if not exe:
        return ""
    with tempfile.TemporaryDirectory() as prof:
        argv = [exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
                "--disable-extensions", f"--user-data-dir={prof}", "--force-device-scale-factor=1", "--mute-audio",
                f"--window-size={w},{h}", f"--screenshot={png_path.resolve()}", "--virtual-time-budget=3000",
                html_path.resolve().as_uri()]
        try:
            subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        except (subprocess.TimeoutExpired, OSError):
            return ""
    return Path(exe).stem if png_path.exists() else ""


# ============================================================================ main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="wrapped.config.json")
    ap.add_argument("--dataset")
    ap.add_argument("--narrative")
    ap.add_argument("--out")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--skeleton", action="store_true")
    ap.add_argument("--strict", action="store_true", help="treat narrative warnings as errors")
    ap.add_argument("--no-png", action="store_true")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = C.load_config(a.config)
    od = Path(a.out) if a.out else C.out_dir(cfg, Path(a.config).resolve().parent)
    ds_path = Path(a.dataset) if a.dataset else od / "dataset.json"
    ds_bytes = ds_path.read_bytes()
    ds = json.loads(ds_bytes)
    lang = cfg["lang"]
    try:
        strings = load_strings(lang, Path(a.config).resolve().parent)
    except ValueError as e:
        sys.exit(f"error: {e}")
    fmt = Fmt(strings)
    if a.skeleton:
        print(json.dumps(skeleton(ds, lang, ds_bytes), ensure_ascii=False, indent=2))
        return
    n_path = Path(a.narrative) if a.narrative else od / "narrative.json"
    narr = C.read_json(n_path)
    errors, warnings = check_narrative(narr, ds, fmt, ds_bytes)
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    if errors or (a.strict and warnings):
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        sys.exit(2)
    if a.check:
        print(f"narrative OK ({len(warnings)} warnings)")
        return

    icons = {k: v for k, v in C.read_json(T / "icons.json").items() if not k.startswith("_")}
    themes = ["dark", "light"] if cfg["theme"] == "both" else [cfg["theme"]]
    y = ds.get("yoy")
    meta = {
        "lang": lang, "dir": strings["format"]["dir"], "theme_default": {"both": "auto", "dark": "dark", "light": "light"}[cfg["theme"]],
        "label": ds["period"]["label"],
        "period_text": f'{fmt.date(ds["period"]["start"])} – {fmt.date(ds["period"]["end"])}',
        "yoy_title": strings["yoy_title"].replace("{prev}", y["previous_label"]) if y else "",
        "method_text": strings["method_text"].replace("{patterns}", str(ds["sources"]["exclusion_patterns"])),
        "hide": {"yoy": "" if y else "hidden",
                 "enrichment": "" if _enrichment_rows(ds) else "hidden",
                 "contrib": "" if _contrib(ds) else "hidden", "commits_only": "hidden" if _contrib(ds) else "",
                 "ai": "" if ds["ai"]["assisted_commits"] and not _ai_hidden(ds) else "hidden",
                 "collab": "" if (ds["collaboration"]["coauthors"] or ds["collaboration"]["shared_repo_people"]) else "hidden"},
        "busiest_month": fmt.month(ds["calendar"]["busiest_month"]["month"]) if ds["calendar"]["busiest_month"] else strings["no_data"],
        "busiest_day": fmt.date(ds["calendar"]["busiest_day"]["date"]) if ds["calendar"]["busiest_day"] else strings["no_data"],
        "peak_weekday": fmt.weekday(ds["time"]["peak_weekday"]) if ds["time"]["peak_weekday"] is not None else strings["no_data"],
        "peak_hour": fmt.hour(ds["time"]["peak_hour"]) if ds["time"]["peak_hour"] is not None else strings["no_data"],
        "top_repo": ds["repos"]["top"][0]["name"] if ds["repos"]["top"] else strings["no_data"],
        "top_language": ds["languages"]["top"][0]["name"] if ds["languages"]["top"] else strings["no_data"],
        "net_sign": "+" if ds["totals"]["lines_net"] >= 0 else "\u2212",
    }
    od.mkdir(parents=True, exist_ok=True)
    frags = lambda d: Frags(d, narr, fmt, strings, icons, od / "raw")
    written = []
    for kind, (w, h) in CARDS.items():
        if kind not in cfg["outputs"]:
            continue
        tpl = (T / f"{kind}.html").read_text(encoding="utf-8")
        for th in themes:
            ctx = Context(ds, narr, fmt, strings, icons, frags(ds), meta | {"theme": th, "kind": kind, "w": w, "h": h})
            html_out = od / f"{kind}-{th}.html"
            html_out.write_text(fill(tpl, ctx), encoding="utf-8", newline="\n")
            written.append(html_out)
            if not a.no_png:
                png = od / f"{kind}-{th}.png"
                how = export_png(html_out, png, w, h)
                if how:
                    sz = png_size(png)
                    written.append(png)
                    if sz and sz != (w, h):
                        print(f"warning: {png.name} is {sz[0]}x{sz[1]}, expected {w}x{h}", file=sys.stderr)
                else:
                    print(f"note: no headless browser found; open {html_out.name} at {w}x{h} to capture it", file=sys.stderr)
    if "report-html" in cfg["outputs"]:
        ctx = Context(ds, narr, fmt, strings, icons, frags(ds), meta | {"theme": meta["theme_default"]})
        p = od / "report.html"
        p.write_text(fill((T / "report.html").read_text(encoding="utf-8"), ctx), encoding="utf-8", newline="\n")
        written.append(p)
    if "report-md" in cfg["outputs"]:
        ctx = Context(ds, narr, fmt, strings, icons, frags(ds), meta, MdFrags(ds, narr, fmt, strings))
        p = od / "report.md"
        text = fill((T / "report.md").read_text(encoding="utf-8"), ctx, escape=False)
        p.write_text(re.sub(r"\n{3,}", "\n\n", text), encoding="utf-8", newline="\n")
        written.append(p)
    for p in written:
        print(p)


if __name__ == "__main__":
    main()
