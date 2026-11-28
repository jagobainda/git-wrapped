# `narrative.json`: the only creative text

Written by the agent after reading `dataset.json`, and consumed by the templates. **Every claim comes from a field in the dataset**: numbers are written as placeholders and each block declares its `refs`. `render.py --check` rejects refs or placeholders that do not exist or are `null` and warns on literal digits.

## Format

```jsonc
{
  "schema_version": "1.0.0",
  "lang": "es",                                    // same as config; all text is written in that language
  "dataset_sha256": "…",                           // optional: render warns if the dataset changed afterwards
  "title":   {"text": "…", "refs": ["…"]},         // report h1, ≤ 60 characters once rendered
  "tagline": {"text": "…", "refs": ["…"]},         // cards without GitHub contributions (hidden when present), ≤ 110 characters (2 lines)
  "intro":   {"text": "…", "refs": ["…"]},         // report paragraph, ≤ 320 characters
  "stories": [                                     // 5 to 7, in order of importance
    {"id": "night_owl", "icon": "moon",
     "headline": "…",                             // ≤ 60 characters
     "text": "…",                                 // 1–2 sentences, ≤ 160 characters so it fits on a card
     "stat": {"ref": "time.night_pct", "label": "nocturnos", "format": "pct"},  // big number; format optional
     "refs": ["time.night_pct", "time.night_commits"]}
  ],
  "sections": {                                    // all optional; if omitted, the section has no text
    "calendar|time|repos|languages|highlights|messages|collaboration|ai|yoy|enrichment|prs":
      {"headline": "…", "text": "…", "refs": ["…"]}
  },
  "cards": {"stories": ["night_owl", "ai_assisted", "streak"]}   // vertical 3, square 2, horizontal 0
}
```

### Placeholders

`{path}` or `{path|format}`, with the same path syntax as `refs`: `totals.commits`, `repos.top[0].name`, `yoy.deltas.commits.pct`.

| format | `es` example | `en` example |
|---|---|---|
| (auto) | integer `1.234`, `*_pct` → `23,1 %` | `1,234`, `23.1%` |
| `int`, `num1`, `pct` | `1.234`, `5,2`, `5,2 %` | |
| `signed`, `signed_pct` | `+11`, `−3,5 %` | |
| `date`, `date_short` | `3 de marzo`, `3 mar` | `March 3`, `Mar 3` |
| `month` (`YYYY-MM`), `weekday` (0–6), `hour` (0–23), `hours` | `marzo`, `martes`, `10:00`, `5,2 h` | `March`, `Tuesday`, `10 AM`, `5.2 h` |
| `raw` | value as-is | |

Repo names are **always** written with a placeholder (`{repos.top[0].name}`), never by hand: that way cards anonymize them when needed.

Available icons (`icon`): commit, flame, calendar, clock, moon, sun, repo, code, people, sparkle, trophy, trash, file, merge, pr, eye, issue, star, rocket, coffee, bug, zap, chart, branch, message, lock, globe, hash, pulse, server.

## How to choose the stories

0. If `contributions.available` is `true`, the wrapped centers on **total contributions**: the cards open with `contributions.total` and its breakdown, and the report has its own PRs and reviews section (`sections.prs`). The title, tagline, and intro should build from `contributions.total` and non-commit activity (`contributions.non_commit_pct`, `contributions.prs.opened`, `contributions.reviews.total`), and at least one story should cover PRs or reviews (`pr_author`, `reviewer`, `beyond_commits`, `contributions.prs.fastest`). If `false`, do not use `contributions.*` refs: the wrapped is about commits.

1. Start with `insights` (sorted by `score`). Anything above 1 stands out compared to a typical developer, and `yoy_*` items stand out compared to your previous year. Prioritize the unusual over the obvious. That you made commits is not a story; that 40% of them happened after midnight is.
2. Vary the themes: at most one schedule story, one volume story, and one AI story. Fill out the rest with concrete moments (`highlights`), messages (`messages.shortest`, favorite words), collaboration, or the year-over-year comparison.
3. If `ai.enabled` is `false`, AI does not exist for the narrative: no stories, no placeholders, and no `ai.*` refs (`check` rejects them).
4. Do not pick stories with null or zero values (`check` blocks them) or insights with `score` < 0.5, except for a humorous contrast ("zero weekend commits: your Saturdays are sacred").
5. Put the 3 most visual stories in `cards.stories`: they should make sense without extra context.

## Tone

Friendly, with gentle humor and no mockery. Short sentences and concrete comparisons drawn from the data itself (for example, "more commits in March than in the entire second half of the year", only if the monthly numbers back it up). Do not invent context: no teams, no motives, no companies. Use informal "tú" in Spanish, "you" in English, and the usual informal register among developers in other languages. No emojis: the templates already provide the icons.
