# Initial check and installation of `gh`, `glab`, and `az`

Before the first question, run `python <skill>/scripts/collect.py preflight`. It scans nothing and takes less than a second. It returns `os`, `git.installed`, `cli.<github|gitlab|azure>.{installed,authenticated}`, `cli.azure.devops_extension`, and the available package managers.

## Before the first question: Git and GitHub

1. **No Git** (`git.installed = false`): stop. Git is the foundation for everything. Offer to install it (table below) and re-run `preflight`.
2. **GitHub CLI ready** (`cli.github` both `installed` and `authenticated`): proceed without saying anything.
3. **`gh` missing, or installed without being signed in:** warn before the first question:

   > You do not have the GitHub CLI (`gh`) installed (or signed in). I can continue with Git alone, but:
   > - I will not know which repos are public and which are private, so I will treat all of them as private: they will count toward the totals, but their names, commits, messages, and files will not appear (unless you list them manually).
   > - Some commits will be missing: those in repos you do not have cloned, commits made on the web or by automations that you have not pulled, and in general anything not in your local clones.
   > - There will be no PRs, reviews, or issues, no profile photo, and no GitHub profile contribution total.
   >
   > Would you like me to help you install it and sign in?

   Ask with `AskUserQuestion`: "Install the GitHub CLI (recommended if you use GitHub)" · "Continue with Git only".

Do not mention GitLab or Azure here: you do not yet know whether the user has repos there.

## After finding the repos: GitLab and Azure DevOps

`python <skill>/scripts/collect.py candidates` also returns `cli.<platform>.repos`, the number of repos found on each platform. Only if `cli.gitlab.repos` or `cli.azure.repos` is greater than 0 and its CLI is not ready (`installed` and `authenticated`; for Azure, also `devops_extension`), warn before round 2, adapting the text to what is missing:

> You have N repos on GitLab (or Azure DevOps). Their commits already come from your local clones; with the GitLab CLI (`glab`) or the Azure CLI (`az`) I would also add your merge requests or PRs, reviews, and, on GitLab, issues.

Ask with `AskUserQuestion`, offering only what is missing: "Install the GitLab CLI" · "Install the Azure CLI" · "Continue without them". If there are no repos from those platforms, say nothing.

## Guided setup

The user's answer is their permission to install. Run the installation yourself and leave the sign-in to the user: it is interactive and opens the browser.

| | Windows | macOS | Linux |
|---|---|---|---|
| Git | `winget install --id Git.Git -e --source winget` | `xcode-select --install` or `brew install git` | `sudo apt install git` / `sudo dnf install git` |
| GitHub CLI | `winget install --id GitHub.cli -e --source winget` (or `scoop install gh`) | `brew install gh` | official instructions: https://github.com/cli/cli/blob/trunk/docs/install_linux.md |
| GitLab CLI | `winget install --id GLab.GLab -e --source winget` (or `scoop install glab`) | `brew install glab` | official instructions: https://gitlab.com/gitlab-org/cli#installation |
| Azure CLI | `winget install --id Microsoft.AzureCLI -e --source winget` | `brew install azure-cli` | official instructions: https://learn.microsoft.com/cli/azure/install-azure-cli-linux |

Use whichever package manager appears in `package_managers`. If none is available, give the official link and wait for the user to confirm they have installed it. `winget` may prompt for administrator permissions in a separate window: warn beforehand.

Next:
1. **Sign-in (done by the user):** ask them to run `gh auth login --web -h github.com -p https`, `glab auth login`, or `az login`, in a separate terminal or in this chat prefixed with `!`. `gh` and `az` open the browser, and `gh` first shows a one-time code to paste on the web page. `glab` asks for the instance (`gitlab.com` or self-hosted) and whether to sign in via browser or token. Default permissions are enough: only read operations are performed.
2. **Azure only:** `az extension add --name azure-devops` (you can run this one yourself), because `az repos` lives in that extension.
3. Re-run `preflight` (or `candidates`, if repos were already scanned) to confirm. On Windows, a terminal opened before the installation does not see the new program; the scripts also check its default installation path, but if the user is going to run the command manually, they may need to open a new terminal.

If anything fails or the user prefers not to install, continue without that CLI: the skill still works, with the limitations noted in the warning.
