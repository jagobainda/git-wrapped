# Interactive configuration and `wrapped.config.json`

## Questions (AskUserQuestion)

`AskUserQuestion` accepts up to 4 questions per call and 2 to 4 options per question; the user can always answer "Other" with free text. Put the recommended option first.

**Round 1**

| Question | Options | Field |
|---|---|---|
| Period | Current year (recommended) · Previous year · Custom range (Other: `YYYY-MM-DD..YYYY-MM-DD`) | `period` |
| Repo source | All disks on the computer (may take a while) · A specific folder (paste the path in Other; supports multiple separated by `;`) | `sources.all_disks`, `sources.scan` |
| Outputs (multi-select) | Vertical card · Horizontal card · HTML report · Markdown report (the square card is added if any card is chosen, unless they say otherwise) | `outputs` |
| Language | The language the user writes to you in, named in that language (recommended) · English · Another language (type it in Other) | `lang` |

If the user already writes in English, the language question has only two options: English (recommended) and "Another language". If they choose "Another language" without typing it, ask for it in text. Store the language code in `lang` (`es`, `en`, `fr`, `pt-BR`…) and, if it is neither `es` nor `en`, prepare the translation before rendering (see [Other languages](#other-languages)).

If they choose "A specific folder" without typing the path, ask for it in text. Then run `python <skill>/scripts/collect.py candidates` (with `--all-disks` or `--scan`) and check that repos were found. If none are found, ask for another folder or greater depth (default 3).

All disks: traverses local disks (fixed and removable; on Windows it does not enter network drives), with no depth limit. It skips system folders (`Windows`, `Program Files`, `/usr`, `/System`…), dependency and cache folders (`node_modules`, `AppData`, `.cargo`, `scoop`…), and once a repo is found, it does not search inside it for others. Measured on an SSD laptop: 5.6 s and 66 repos, compared to 47 in `~/Documents` alone. On large or slow disks it can take several minutes.

**Round 2**

| Question | Options | Field |
|---|---|---|
| Which of these identities are you? (multi-select) | Up to 4 candidates from `identity_candidates`, starting with `git config user.email` · Other: more emails or names separated by commas | `identity.emails`, `identity.names` |
| Platform enrichment | Yes, with `gh`/`glab`/`az` (recommended if `cli.<platform>.authenticated`) · No | `enrich.enabled`, `enrich.platforms` |
| Privacy and exclusions | Hide private repos (they only count toward totals) and default exclusions (recommended) · Also show private repos and default exclusions · Other: repos, paths, or patterns to exclude | `privacy.anonymize_private`, `exclude.*` |
| Show the AI-assisted code section? | No · Yes (in this order and without marking either as recommended) | `show_ai` |

When explaining GitHub enrichment, mention that in addition to PRs, reviews, and issues, it fetches commits GitHub attributes to you in repos you do not have cloned or up to date (default branch only, which is what GitHub counts), your profile photo, and your profile's total contributions. The default exclusions are lockfiles, dependencies, build output, minified files, and binaries.

Pass to `identity.names` only names that the user confirms. A common name can match other people's commits, so emails are better.

**Round 3**

| Question | Options | Field |
|---|---|---|
| Theme | Dark and light (recommended) · Dark only · Light only | `theme` |

## Other languages

`<skill>/templates/i18n.json` includes the fixed template texts in `es` and `en`. For any other `lang`, `render.py` reads `i18n.<lang>.json` next to `wrapped.config.json` (for example `i18n.fr.json`). If it does not exist, write it yourself before the validation step by translating `<skill>/templates/i18n.json["en"]`:

- The same keys and lists of the same length (`weekday_short`, `weekday_names`, `month_short`, `month_names`).
- The placeholders `{prev}`, `{n}`, and `{patterns}` stay as-is.
- `format` follows the language's conventions: `thousands` and `decimal` are the separators; `percent` contains `{n}`; `date` contains `{d}` and `{month}`; `date_short` contains `{d}` and `{mon}`; `week_start` is `monday` or `sunday` (first day of the week in calendars and charts); `clock` is `24h` or `12h` (`10:00` or `10 AM`); `dir` is `ltr` or `rtl` (`rtl` for Arabic, Hebrew, Persian, or Urdu: text runs right to left and charts remain left to right). In French, for example: `" "`, `","`, `"{n} %"`, `"{d} {month}"`, `"{d} {mon}"`, `"monday"`, `"24h"`, `"ltr"`.
- If it already exists from another year, reuse it.

`render.py` rejects the translation if any key is missing or extra, if any list has a different length, if any placeholder was lost, or if `week_start`, `clock`, or `dir` has another value. The narrative is written in that same language.

## Schema

```jsonc
{
  "config_version": 1,
  "period": {"start": "2026-01-01", "end": "2026-12-31", "label": "2026"},  // label = output folder name
  "identity": {"emails": ["yo@example.com", "123+yo@users.noreply.github.com"], "names": []},
  "sources": {"all_disks": false,   // true = all local disks (ignores depth; combined with scan/repos)
              "scan": ["C:/Users/yo/Documents/Proyectos"], "depth": 3, "repos": []},
  "enrich": {"enabled": false, "platforms": ["github", "gitlab", "azure"],
             "remote_commits": true},  // GitHub: adds attributed commits in repos missing locally
  "outputs": ["card-vertical", "card-horizontal", "card-square", "report-html", "report-md"],
  "theme": "both",            // dark | light | both
  "lang": "es",               // es | en | any other code with its i18n.<lang>.json
  "privacy": {
    "anonymize_private": true,     // non-public repos only count in totals; nothing specific to them is emitted
    "public_repos": []             // "owner/name" or name: treated as public without needing the API
  },
  "exclude": {
    "repos": [],                    // globs against name, slug, path, or remote URL
    "paths": null,                  // null = <skill>/references/exclusions.json; a list replaces it
    "extra_paths": []               // appended to the defaults
  },
  "ai_patterns_extra": [],          // same shape as a tool in <skill>/references/ai-patterns.json
  "show_ai": false,                 // AI-assisted code section and tile (and its stories)
  "display_name": null,             // default: the most frequently used name in your commits
  "avatar": null,                   // null = GitHub photo if GitHub enrichment is enabled;
                                    // path or https URL of an image (png/jpg/gif/webp, ≤ 2 MiB); false = initials
  "workers": null,                  // default: min(8, CPUs)
  "output_dir": "out"
}
```

Emails that GitHub links to your account (`noreply` aliases and authors of commits it attributes to you) are added to your identity automatically and listed in `raw/manifest.json` (`identity_extra_emails`).

Visibility of each repo: `public` if it comes from the API (enrichment) or `public_repos`; `private` if it has no remote; `unknown` in all other cases. For anonymization, `unknown` is treated as private.

With `anonymize_private`, private repos still count in aggregate figures (commits, lines, calendar, hours, % of fixes or conventional commits), but nothing specific to them appears: neither their name, nor their per-repo stats (`repos.top` contains only public repos; `repos.private_hidden` states how many are hidden), nor their code in `languages` (languages and percentages come only from public repos), nor their commits in `highlights` (first and last commit, biggest commit, and biggest cleanup come from public repos), nor their words in `messages.top_words`, nor their commits in `messages.shortest/longest`, nor their files in `files.top`, nor their name in `collaboration.shared_repo_people[].repos`.
