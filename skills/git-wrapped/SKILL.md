---
name: git-wrapped
description: Generates a yearly (or date-range) "Wrapped" of a developer's activity from their local Git repositories and, if authorized, from commits GitHub attributes to them in uncloned repos, with a GitHub look. Produces PNG cards for social media (1080×1920, 1200×630, 1080×1080), a self-contained HTML report, and a README-ready Markdown report. Use when asked for a "wrapped", "git wrapped", "GitHub wrapped", "my year in code", "coding year in review", "yearly commit stats", or shareable coding activity cards, as well as in Spanish or other languages ("resumen del año en código", "mi año en GitHub", "mi año en GitLab", "estadísticas anuales de commits", "tarjetas para compartir").
---

# git-wrapped

Computes metrics deterministically with Python scripts (no dependencies) and fills fixed templates. **Your only creative work is writing `narrative.json`.** Never generate HTML or CSS by hand or recalculate metrics: if something is missing, change the scripts or the templates.

## Non-negotiable rules

- **Read-only Git.** The scripts validate every command against a whitelist (`<skill>/scripts/common.py`). Do not run write commands on the user's repos either: no `commit`, `checkout`, `fetch`, `gc`, `config` without `--get`, `safe.directory`…
- **No invented figures.** Every number in the narrative is written as a placeholder (`{totals.commits}`) and each block lists its `refs`. `render.py` validates this.
- **Privacy.** Do not publish or upload the outputs: they are local files in `out/<period>/`. With `privacy.anonymize_private`, only aggregate figures from non-public repos reach the dataset: neither their name, nor their per-repo stats, nor their commits, words, or files. Do not look them up in `raw/` for the narrative.

## Workflow

`<skill>` is the directory that contains this `SKILL.md` (the base directory Claude receives when the skill loads). Run every script as `python <skill>/scripts/<name>.py ...` from the folder where `wrapped.config.json` lives (or will live).

Write everything you say to the user (questions, warnings, option labels and the final summary) in the user's language (or the language they choose), and write the narrative (`narrative.json`) in the user's language or the language they choose in `lang` (consistent with [references/config.md](references/config.md) and [references/narrative.md](references/narrative.md)).

0. **Initial check.** Before asking any questions, run `python <skill>/scripts/collect.py preflight` and follow [references/setup.md](references/setup.md): without Git you cannot continue; if the GitHub CLI is missing (or not signed in), warn about what will be lost and offer to install it and guide the sign-in. The GitLab and Azure CLIs are only offered later, if repos from those platforms appear.
1. **Configuration.** If `wrapped.config.json` exists, show it in one line and ask whether to reuse it (in that case skip to step 2). Otherwise, ask the questions from [references/config.md](references/config.md) with `AskUserQuestion` (in three rounds of up to 4 questions; if there is no question tool, in text and grouped):
   - Round 1: period, repo source (all disks or a specific folder), outputs (multi-select), and language (first the language the user writes to you in, then English, and then another language of their choice).
   - Between rounds run `python <skill>/scripts/collect.py candidates --all-disks --since <start>` or `python <skill>/scripts/collect.py candidates --scan <dir> [--scan <dir2>] --since <start>`, which returns found repos, candidate identities, and CLI status. If there are GitLab or Azure DevOps repos and their CLI is not ready, offer it here ([setup.md](references/setup.md#after-finding-the-repos-gitlab-and-azure-devops)).
   - Round 2: identity (multi-select with the candidates and `git config user.email`), enrichment (only if its CLI is authenticated), privacy and exclusions, and whether to show the AI section (first option: no).
   - Round 3: theme (dark and light, dark only, or light only).
   Write `wrapped.config.json` following the schema in `references/config.md`. If the language is neither `es` nor `en`, also write `i18n.<lang>.json` with the translated template texts (see [Other languages](references/config.md#other-languages)).
2. **Collection.** `python <skill>/scripts/collect.py run --config wrapped.config.json` writes `out/<period>/raw/` (auditable raw output and `commands.jsonl`). With GitHub enrichment enabled, it also adds commits GitHub attributes to you in repos you do not have cloned (or up to date), your avatar, your collaborators' photos, and your profile's total contributions.
3. **Dataset.** `python <skill>/scripts/build_dataset.py --config wrapped.config.json` generates `out/<period>/dataset.json` (schema in [references/dataset-schema.md](references/dataset-schema.md)). If the previous year's dataset exists, it automatically adds the year-over-year comparison. If `warnings` includes `looks automated: …` (repos where almost all commits have the same message, such as `bump: 78`), ask the user whether to exclude them; if they say yes, add them to `exclude.repos` and repeat steps 2 and 3.
4. **Narrative.** Read `dataset.json`, starting with `insights`, which ranks what stands out most from the norm. Optionally, start from `python <skill>/scripts/render.py --config wrapped.config.json --skeleton`. Write `out/<period>/narrative.json` in the chosen `lang` following [references/narrative.md](references/narrative.md): 5 to 7 stories, with a friendly and humorous tone, and every figure as a placeholder. If `ai.enabled` is `false`, do not mention AI in any block. If `contributions.available` is `true`, the main thread is total contributions (PRs, reviews, and issues in addition to commits), not just commits.
5. **Validate.** `python <skill>/scripts/render.py --config wrapped.config.json --check`. Fix all errors and, unless there is a good reason not to, warnings as well.
6. **Render.** `python <skill>/scripts/render.py --config wrapped.config.json`. Exports PNGs using headless Chrome, Edge, or Chromium, or with Playwright if already installed. If no browser is available, it leaves the HTML files ready to capture.
7. **Delivery.** Show the generated paths, open or describe a card, and summarize the highlights in 3–4 lines using figures from the dataset.

## References

- [references/setup.md](references/setup.md): initial check and guided installation of `gh`, `glab`, and `az`.
- [references/config.md](references/config.md): questions and `wrapped.config.json` schema.
- [references/git-queries.md](references/git-queries.md): why Git is queried this way (phase 0 measurements).
- [references/dataset-schema.md](references/dataset-schema.md): `dataset.json` fields (`schema_version` 2.0.0).
- [references/narrative.md](references/narrative.md): `narrative.json` format and style guide.
- [references/templates.md](references/templates.md): template placeholders, for maintaining them.
- `<skill>/references/languages.json`, `<skill>/references/ai-patterns.json`, `<skill>/references/exclusions.json`, `<skill>/references/stopwords.json`: editable tables.
- Tests: `python -m unittest discover -s <skill>/scripts/tests -v`. They use only synthetic repos in a temporary folder.
