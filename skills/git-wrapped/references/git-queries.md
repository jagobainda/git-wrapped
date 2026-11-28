# Git queries: research and decision (phase 0)

Measurement environment: Windows 11, Git 2.45.1, Python 3.13, 24 logical threads, SSD.
Each figure is the median of 3 warm-cache runs. Measured repos:

| Repo | Commits | Pack | Profile |
|---|---:|---:|---|
| `synthetic-20k` (fast-import, 40 authors, user ≈ 10% with 1 identity, 15% with 3) | 20,000 | 22 MiB | large, team |
| `real-L` | 1,857 | 29 MiB | third-party fork, user 0% |
| `real-M` | 758 | 17 MiB | team, user 4% |
| `real-S` | 62 | 185 MiB | personal, user 98%, many binaries |
| 55 local repos from the author | 9,530 (4,899 unique) | — | mixed, with duplicate clones |

Real names are omitted: only timings and sizes were recorded.

## 1. Single pass vs multiple calls

| Variant (full history) | 20k | real-L | real-M | real-S |
|---|---:|---:|---:|---:|
| A. Single pass `log --numstat` with `%x1e/%x1f` format | 4,376 ms | 2,832 ms | 795 ms | 879 ms |
| B. Five calls (`rev-list --count`, `log` meta, `log --numstat`, `shortlog`, `log` trailers) | 4,704 ms | 2,923 ms | 921 ms | 954 ms |
| I. Metadata only (no numstat) | 217 ms | 36 ms | 37 ms | 20 ms |
| H. Metadata for all + numstat only for user commits | 859 ms | 59 ms | 151 ms | 904 ms |

- A single pass beats multiple calls (3% to 16% faster), but the difference is small because **`--numstat` accounts for ~95% of the cost**: blobs have to be read and diffed.
- What truly changes runtime is **not computing numstat for other people's commits**. Collaboration metrics (who you share repos with) need metadata for all authors, but no metric needs other people's line counts.

### `--author` vs filtering in the parser

| user numstat | 20k (3 identities, 3,033 commits) | real-M (32) | real-S (61) |
|---|---:|---:|---:|
| `--author=<email>` (repeated per identity) | 865 ms | 123 ms | 893 ms |
| `--no-walk=unsorted --stdin` with hashes chosen by the parser | 773 ms | 109 ms | 892 ms |

**Decision: the parser decides identity and git receives hashes via `--stdin`.** It is as fast or faster and also:
- avoids `--author` regexes (escaping, partial name matches) and uncertainty over whether `--author` respects `.mailmap` across git versions;
- lets us **avoid requesting the same commit twice** when it appears in multiple clones or forks (see §5);
- applies the exact same period filter (author date) that `build_dataset.py` uses afterwards.

## 2. Evaluated options

| Option | Measured cost | Decision |
|---|---|---|
| `--no-merges` | 0% (20k: −3%, real-L: 0%) | **Not used.** Merges appear in pass 1 (`%P` with more than one parent) and are counted separately. Without `-m`/`--cc`, git does not emit numstat for merges, so they do not double-count lines. |
| `--use-mailmap` (`%aN/%aE`) | 0% (±1%) | **Used.** Unifies identities at no cost. Raw `%an/%ae` are also recorded so matching works against either. |
| `--no-renames` vs `-M` | `-M`: 0% to +11% (real-M 795→883, real-S 879→949) | **`-M` in pass 2.** Without rename detection, renaming a 1,000-line file counts as +1000/−1000. Since pass 2 only processes user commits, the extra cost is minimal. The parser resolves `dir/{old => new}/f`. |
| `--since` in git vs filtering later | 20k: 4,376 → 637 ms (×6.9); real-L: 2,832 → 298 ms (×9.5) | **Use `--since` = start − 2 days** (time-zone margin) and do exact author-date filtering in the parser. **Do not use `--until`**: it filters by committer date and would drop December commits rebased in January. Trimming the upper bound saves no traversal because traversal starts at the tips. |
| Message body (`%B`) | +0–1% time, +10–15% size | **Included.** Needed for AI signatures that are not in trailers (`🤖 Generated with Claude Code`). |
| Trailers `%(trailers:unfold,separator=%x1d)` | included in A | **Used** (all trailers, not just `Co-authored-by`), because AI patterns inspect several keys. |
| `--all` vs `--branches --remotes --tags` | 0% | **`--branches --remotes --tags` (+ `HEAD` if present).** `--all` includes `refs/stash` and `refs/notes`, which would create false user commits. |
| existing commit-graph | numstat 4,367 → 4,318 ms (−1%), metadata 219 → 218 ms, `rev-list --count` 68 → 16 ms | **Used if present** (git uses it by default) and **never written**. Not worth suggesting: the bottleneck is blob diffing, not graph traversal. Measured only on the synthetic repo, because writing a commit-graph in real repos is forbidden. |
| `core.bigFileThreshold` | 0% | Not used. |
| Excluding binaries and generated folders via pathspec `:(exclude,glob,icase)` | real-S: 925 → 577 ms (−38%) | **Used in pass 2.** Binaries contribute no lines (`-\t-`), yet git still decompresses the blob to detect that. User exclusions are also applied in the parser, so the result is the same with or without pathspec. |

## 3. Final commands

Global options on every call:
`git -C <repo> -c core.quotepath=false -c log.showSignature=false -c color.ui=never --no-pager`
and environment `GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 GIT_PAGER=cat LANG=C`, with stdin closed (except in pass 2).

**Pass 1, metadata for all authors (one per repo):**
```
git log --branches --remotes --tags [HEAD] --since=<start-2d> --use-mailmap --date=iso-strict \
  --pretty=format:%x1e%H%x1f%P%x1f%aN%x1f%aE%x1f%an%x1f%ae%x1f%aI%x1f%cI%x1f%(trailers:unfold,separator=%x1d)%x1f%B
```
Record = `\x1e` … ; fields = `\x1f`; trailers = `\x1d`. `%B` goes last because it is the only multiline field.

**Pass 2, numstat only for own non-merge commits, already deduplicated:**
```
git log --no-walk=unsorted --stdin -M --numstat --no-textconv --no-ext-diff --format=%x1e%H \
  -- . ':(exclude,glob,icase)**/node_modules/**' ':(exclude,glob,icase)**/*.png' …
```
Hashes are written to stdin from a separate thread to avoid deadlock between stdin and stdout.

**Discovery and identity:**
`rev-parse --path-format=absolute --show-toplevel --git-common-dir` (deduplicates worktrees),
`config --get remote.origin.url` / `config --get-regexp ^remote\..*\.url$` (platform),
`config --get user.email`, `shortlog -sne --branches --remotes --tags --since=…` (candidates).

## 4. Streaming and memory

`subprocess.Popen` reading in 64 KiB chunks: each chunk is written verbatim to `out/<year>/raw/<repo>.meta.log`, which stays auditable, while simultaneously splitting on `\x1e` to identify user hashes. The full output of a repo is never loaded into memory. `build_dataset.py` streams the `.log` files again and only keeps the user's commits and aggregate counters for the rest in memory.

## 5. Deduplication across branches, clones, and forks

- **Across branches of the same repo:** `git log` already emits each commit once even if reachable from multiple refs.
- **Across clones, forks, and worktrees:** measured across the 55 local repos, the sum is 9,530 commits but only 4,899 unique hashes (**49% duplicates**). There are three deduplication layers:
  1. worktrees are collapsed by `--git-common-dir` before running any `log`;
  2. repos are sorted deterministically (by slug and then by path) and each user hash is **assigned to the first repo that contains it**. Pass 2 only requests from each repo the hashes assigned to it, so numstat is never computed twice;
  3. `build_dataset.py` applies the same rule when reading metadata, so commits, days, hours, etc. are counted only once. Other people's commits are also deduplicated by hash in collaboration metrics.

## 6. Parallelization

**Thread** pool (not processes): the heavy lifting is done by the `git` process and the Python thread only reads the pipe, which releases the GIL.

| Workers | 55 repos (`--since` 2025, numstat for all) |
|---:|---:|
| 1 | 10,947 ms |
| 4 | 3,189 ms |
| 8 | 1,991 ms |
| 16 | 1,754 ms |

**By default `min(8, cpu_count)` workers are used.** Beyond 8 the gain is marginal (−12%) and saturates disk I/O on modest machines. This can be changed via `workers` in the configuration. Both passes are parallelized separately, because pass 2 depends on the global hash assignment.

## 7. Optional enrichment (read-only)

Runs only if the user enables it **and** the CLI is authenticated (`gh auth status`, `glab auth status`, `az account show`). Only read queries are allowed: `gh api graphql` (any text containing `mutation` is rejected) and GETs.

### GitHub: `gh api graphql`

A single query per page (validated: **cost 1 point** out of 5,000/h, ~0.7 s):
```graphql
query($login:String!,$from:DateTime!,$to:DateTime!,$prCursor:String,$rvCursor:String,$isCursor:String){
  rateLimit{cost remaining}
  user(login:$login){ contributionsCollection(from:$from,to:$to){
    totalCommitContributions totalPullRequestContributions totalPullRequestReviewContributions
    totalIssueContributions totalRepositoryContributions restrictedContributionsCount
    contributionCalendar{totalContributions weeks{contributionDays{date contributionCount contributionLevel}}}
    pullRequestContributions(first:100,after:$prCursor){pageInfo{hasNextPage endCursor}
      nodes{pullRequest{number title createdAt mergedAt state repository{nameWithOwner isPrivate}}}}
    pullRequestReviewContributions(first:100,after:$rvCursor){pageInfo{hasNextPage endCursor}
      nodes{occurredAt pullRequestReview{state} repository{nameWithOwner isPrivate}}}
    issueContributions(first:100,after:$isCursor){pageInfo{hasNextPage endCursor}
      nodes{issue{createdAt closedAt state repository{nameWithOwner isPrivate}}}}
}}}
```
- `contributionCalendar` gives the profile total and daily contributions: it is the activity heatmap on the cards when GitHub is available.
- `contributionsCollection` accepts **at most one year** between `from` and `to`. Longer ranges are split into chunks.
- Pagination: all three connections advance with their own cursor. When one is exhausted, its cursor stops changing and the query repeats until all three have `hasNextPage=false`. Each page costs 1 point.
- Repo visibility (`isPrivate`) is queried in a single aliased query (`r0: repository(owner:…,name:…){isPrivate}`), in batches of 50.
- Time to merge = `mergedAt − createdAt` for merged PRs. Both mean and median are stored.

### GitHub: collaborator photos

For co-authors and people who share repos with you (the top 40 by commits in the period, excluding bots), in an aliased query:
- Email `[<id>+]<login>@users.noreply.github.com`: `user(login:…){login avatarUrl(size:64)}`.
- Any other email, if the person has a commit in a GitHub repo: `repository(…){object(oid:…){...on Commit{authors(first:10){nodes{email user{login avatarUrl(size:64)}}}}}}`. `authors` applies the same attribution as GitHub and includes co-authors, so for a co-author your own commit is enough.

Photos are downloaded only from `avatars.githubusercontent.com` to `raw/avatars/<login>.<ext>`; the email → `{login, avatar_url, avatar_file}` map is stored in `raw/people.json`. Anyone not resolved keeps their identicon.

### GitHub: commits missing locally

Measured in a real case: 634 commits in local repos vs 1,383 contributions on the profile. The difference is not in Git: it is repos that were not cloned (including private ones), commits made on the web or by automations and not pulled locally, and non-commit contributions (PRs, reviews, issues). `contributionsCollection` cannot recover them: commits in private repos appear as `restrictedContributionsCount`, without breakdown, even with the user's own token.

What does work, still read-only:
1. `viewer{id login name avatarUrl}` and the list of readable repos (`viewer.repositories` with all three affiliations, ordered by `PUSHED_AT`, and `repositoriesContributedTo`), stopping at the first repo whose `pushedAt` precedes the period.
2. `repository{defaultBranchRef{target{...on Commit{history(since,until,author:{id})}}}}`, 25 repos per aliased query and 100 commits per page. `author:{id}` uses the same attribution as GitHub (any verified email on the account). Cost: 1 point per query.
3. Only for hashes that no local checkout contains (and that are not merges): `gh api repos/<o>/<r>/commits/<sha> --paginate` (GET), which returns every file with its line counts. This applies the same exclusions and the same language detection.

Everything is written to `raw/gh-<owner>-<repo>.meta.log` / `.numstat.log` in `git log` format, as one more checkout whose path (`~github/…`) sorts after any local path: if the repo is cloned, the local clone keeps priority. Limitations: default branch only (the same as what GitHub counts), no rename detection, and the machine's time zone, because the API returns timestamps in UTC. In the measured case: 44 repos listed, 556 commits added, and roughly 520 calls in total (≈ 75 s with 8 workers).

### GitLab: `glab api` (REST, GET)
```
glab api user
glab api "merge_requests?scope=created_by_me&state=all&created_after=…&created_before=…&per_page=100" --paginate
glab api "merge_requests?reviewer_username=<u>&state=all&updated_after=…&per_page=100" --paginate
glab api "issues?scope=created_by_me&created_after=…&created_before=…&per_page=100" --paginate
```
Rate limit on gitlab.com: roughly 2,000 requests/min authenticated. `--paginate` follows `Link` headers. No CLI was installed in the measurement environment, so this **has not been validated live**.

### Azure DevOps: `az repos`
```
az account show
az repos pr list --org https://dev.azure.com/<org> --project <p> --creator <me> --status all --top 1000 -o json
az repos pr list --org … --project … --reviewer <me> --status all --top 1000 -o json
```
Organization and project are extracted from `dev.azure.com/<org>/<project>/_git/<repo>` remote URLs. Pagination via `--skip`. Rate limit is TSTU-based (roughly 200 per user every 5 min). **Not validated live.**

## 8. Known errors and how they are handled

- `detected dubious ownership`: the repo is skipped with a warning. `safe.directory` is **never** added, because that writes configuration.
- Empty repos or unborn `HEAD`: `rev-parse -q --verify HEAD` is checked first.
- `shortlog` without revisions reads from stdin: that is why stdin is always closed (`DEVNULL`).
- Skewed clocks: `--since` stops traversal with a 5-commit margin (git's internal heuristic). Commits whose committer date is much earlier than their author date could be missed. This is rare and documented.
