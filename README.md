# Git Wrapped

Turn a year of coding into a personal, GitHub-styled Wrapped that you can explore and share. Visit the [website](https://git-wrapped.jagoba.dev) or open a [sample report](https://cdn.jagoba.dev/static/report.html).

## Install

```
/plugin marketplace add jagobainda/git-wrapped
/plugin install git-wrapped@jagobainda
```

Then ask Claude: *make my git wrapped for 2026*.

**Requirements:** Claude Code, Git and Python 3.9 or newer, plus Chrome, Edge or Chromium to save the cards as images; optionally, the GitHub CLI (`gh`) to include your GitHub contributions.

Prefer not to use a plugin? Copy `skills/git-wrapped` to `~/.claude/skills/` instead.

## Examples

### Your year, ready to share

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/card-vertical-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/card-vertical-light.png">
  <img src="docs/screenshots/card-vertical-light.png" alt="Vertical Git Wrapped card with contribution totals, a coding calendar, languages and personal highlights" width="440">
</picture>

### A wide view for social posts

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/card-horizontal-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/card-horizontal-light.png">
  <img src="docs/screenshots/card-horizontal-light.png" alt="Wide Git Wrapped card with annual contribution totals, a coding calendar and language breakdown" width="960">
</picture>

### A square card for your feed

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/card-square-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/card-square-light.png">
  <img src="docs/screenshots/card-square-light.png" alt="Square Git Wrapped card with annual totals, a coding calendar and standout moments" width="640">
</picture>

### The full story

Explore the charts, milestones and stories behind your year in the [sample HTML report](https://cdn.jagoba.dev/static/report.html).

<a href="https://cdn.jagoba.dev/static/report.html">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/report-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/report-light.png">
    <img src="docs/screenshots/report-light.png" alt="Git Wrapped HTML report showing annual highlights, a contribution calendar and monthly coding activity" width="960">
  </picture>
</a>

## What you get

- Shareable cards in three formats — story, wide and square — with dark and light themes.
- A self-contained HTML report to explore your year.
- A Markdown summary ready for your profile README.
- Reports in any language you choose.
- A comparison with the previous year, if you also made last year's Wrapped.

## Privacy

Git Wrapped only reads your Git history; it never changes your repositories. Your cards and reports are created on your machine and never uploaded, and Claude works from the resulting statistics, not your source code. Private repositories can be anonymized so that only their combined totals are included. If you allow it, extra data is read from GitHub, GitLab or Azure DevOps through your own CLI login.

---

[Visit git-wrapped.jagoba.dev](https://git-wrapped.jagoba.dev)
