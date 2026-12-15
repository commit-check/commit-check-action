<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/commit-check/.github/main/branding/banner-dark.png">
  <img src="https://raw.githubusercontent.com/commit-check/.github/main/branding/banner-light.png" alt="Commit Check">
</picture>

**Catch bad commits before they merge — on every pull request.**

[![Release](https://img.shields.io/github/v/release/commit-check/commit-check-action?labelColor=0b1620&color=2c9ccd&label=release)](https://github.com/commit-check/commit-check-action/releases)
[![Used by](https://img.shields.io/static/v1?label=Used%20by&message=219&color=2c9ccd&logo=github&logoColor=white&labelColor=0b1620)](https://github.com/commit-check/commit-check-action/network/dependents)<!-- used by badge -->
[![Marketplace](https://img.shields.io/badge/Marketplace-commit--check--action-2c9ccd?labelColor=0b1620&logo=githubactions&logoColor=white)](https://github.com/marketplace/actions/commit-check-action)
[![SLSA 3](https://slsa.dev/images/gh-badge-level3.svg)](https://github.com/commit-check/commit-check-action/blob/main/action.yml#L115-L121)
[![Coverage](https://img.shields.io/codecov/c/github/commit-check/commit-check-action?labelColor=0b1620&color=2c9ccd&label=coverage)](https://codecov.io/gh/commit-check/commit-check-action)

[Docs](https://commit-check.com/guides/github-actions/) ·
[Rules](https://commit-check.com/rules/) ·
[CLI](https://github.com/commit-check/commit-check) ·
[GitHub App](https://github.com/apps/commit-check) ·
[MCP server](https://github.com/commit-check/commit-check-mcp)

</div>

The GitHub Action for [Commit Check](https://github.com/commit-check/commit-check),
commit policy as code for teams and AI agents. It checks every commit of a pull
request — message, branch, author, and optionally the PR title and the AI
attribution in its description — against your `cchk.toml`, and reports the
result in the job summary, as annotations on the run and, if you want, as a PR
comment. It can also label the pull requests that AI tools wrote.

## Usage

Add a workflow, e.g. `.github/workflows/commit-check.yml`:

```yaml
name: Commit Check

on:
  pull_request:
    branches: 'main'

jobs:
  commit-check:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write  # needed for pr-comments
    steps:
      - uses: actions/checkout@v7
        with:
          # Recommended: the action then reads the PR's commits from the clone.
          # With the default fetch-depth: 1 it asks the GitHub API instead.
          fetch-depth: 0
      - uses: commit-check/commit-check-action@v2
        with:
          message: true
          branch: true
          pr-title: true
          job-summary: true
          pr-comments: true
```

> [!NOTE]
> `fetch-depth: 0` is recommended, not required. A shallow clone holds only
> GitHub's merge commit, so the action lists the pull request's commits
> through the API — up to 250, with `pull-requests: read` — and fetches the
> head commit for the author checks. If the commits cannot be listed, it warns
> and checks HEAD alone; if the head commit cannot be fetched, it warns and
> skips the author checks.

Runs on `ubuntu-latest`, `macos-latest` and `windows-latest`. Self-hosted
runners need a few tools — see [Good to know](#good-to-know).

## Inputs

| Input | Default | What it does |
|---|---|---|
| `message` | `true` | Check every commit message against [Conventional Commits](https://www.conventionalcommits.org/) |
| `branch` | `true` | Check the branch name against [Conventional Branch](https://conventionalbranch.org/) |
| `author-name` | `false` | Check each commit's author name |
| `author-email` | `false` | Check each commit's author email |
| `files` | `false` | Check the files each commit changes against the `[files]` rules of `cchk.toml` (size, prohibited paths, path length) and, when enabled, the `[agent]` rules. Needs `fetch-depth: 0`: a commit the clone holds without its parent is skipped |
| `pr-title` | `false` | Check the pull request title, the one that matters for squash merges, against the message rules a one-line title can meet: every `message` rule except a body (CC011), a sign-off (CC012) and an AI author (CC017). Pull request events only |
| `message-ai-attribution` | `false` | Check every commit against the AI rules of `cchk.toml` (`ai_attribution`) only, author included, without the format rules. Takes the place of `message` |
| `pr-body-ai-attribution` | `false` | Check the pull request description against the AI rules of `cchk.toml` (`ai_attribution`, and the AI declaration boxes of `[pull_request] ai_declaration_checkboxes`), and the issue and length rules below. Pull request events only |
| `ai-label` | `false` | Label the pull request when an AI tool wrote any of it (a commit, the description, or an agent's app that opened it): `true` for `ai-assisted`, or the label's name. Labels are only added, never removed. Needs `pull-requests: write`; skipped on fork pull requests under `pull_request` |
| `pr-comments` | `false` | Post the report as a pull request comment, edited in place on later runs. Needs `pull-requests: write`; skipped on fork pull requests |
| `job-summary` | `true` | Write the report to the job summary |
| `dry-run` | `false` | Report failures as warnings and always exit 0 |
| `config-source` | `head` | Where a pull request run reads the config: `head`, the checked-out files, or `base`, the base branch, so a pull request cannot loosen the rules it is checked against. See [Configuration](#configuration) |

> [!TIP]
> `pull_request` does not fire when a title or description is edited. With
> `pr-title`, `pr-body-ai-attribution` or a description rule, add `types: [opened, synchronize, reopened, edited]`
> to re-check an edited pull request.

## Configuration

The action reads the repository's `cchk.toml` or `commit-check.toml` — the same
file the CLI and the pre-commit hook use. Any setting can also come from a
`CCHK_*` environment variable, no config file needed:

```yaml
- uses: commit-check/commit-check-action@v2
  env:
    CCHK_SUBJECT_CAPITALIZED: "true"
    CCHK_REQUIRE_SIGNED_OFF_BY: "true"
    CCHK_AI_ATTRIBUTION: "forbid"
    CCHK_ALLOW_COMMIT_TYPES: "feat,fix,docs,chore"
```

Priority: inputs > environment variables > config file > defaults. A rule
listed under the config's top-level `warn` is reported in full but never fails
the run. Every key: [configuration reference](https://commit-check.com/configuration/).

To keep a pull request from loosening the rules it is checked against, use
`config-source: base` rather than copying the config into `CCHK_*` variables.
With it, a pull request is checked against the config on its
base branch, as CODEOWNERS is: a config change takes effect once it merges. If
the base branch cannot be read, the step fails rather than fall back to the pull
request's config. Under `pull_request` the workflow file itself comes from the
pull request, so protect `.github/` with a CODEOWNERS review as well.

Pick `ai_attribution` by what your policy allows in a commit message:

| Your policy | `ai_attribution` |
|---|---|
| AI may help, but never as the commit's author, co-author or sign-off; contributors say so with `Assisted-by:` | `disclose` |
| No AI credit in a commit, `Assisted-by: <tool>` included (`Assisted-by: none` passes) | `forbid` |
| Every commit says whether AI helped, `Assisted-by: none` when it did not (merge, revert and fixup commits git wrote are exempt) | `require` |

## What it looks like

A failing run says so in its heading, gives each group one line, and shows what
failed as a diff: red is what was found, green is what to write instead. Each
commit and rule is linked under it, and two folds hold the rest: how to fix it
(a prompt for an AI coding agent, and the git commands) and the full list.

> <img alt="✖" width="24" height="24" align="top" src="https://raw.githubusercontent.com/commit-check/.github/main/branding/status/failed.png"> **Commit Check failed**
>
> <img alt="✔" width="16" height="16" align="absmiddle" src="https://raw.githubusercontent.com/commit-check/.github/main/branding/status/line-passed.png"> Pull request: passed<br>
> <img alt="✖" width="16" height="16" align="absmiddle" src="https://raw.githubusercontent.com/commit-check/.github/main/branding/status/line-failed.png"> Commits: 1 of 2 failed<br>
> <img alt="✖" width="16" height="16" align="absmiddle" src="https://raw.githubusercontent.com/commit-check/.github/main/branding/status/line-failed.png"> Branch: failed
>
> ```diff
> @@ 5584f46 @@
> - bad msg
> # Use <type>(<scope>): <description>
> @@ Branch @@
> - Feature/Add-Login
> + feature/Add-Login
> ```
>
> <sub>Commits: [`5584f46`](https://github.com/acme/widgets/commit/5584f462cc3c947b2ba8d3d1a5735571803ee159) &nbsp;|&nbsp; Rules: [CC001](https://commit-check.com/rules/#cc001) · [CC201](https://commit-check.com/rules/#cc201)</sub>
>
> <details>
> <summary><b>How to fix</b></summary>
>
> **With an AI coding agent.** Paste this prompt:
>
> ```text
> Fix these Commit Check findings without changing any code:
> - Commit 5584f46 "bad msg": Use <type>(<scope>): <description>
> - Branch: change "Feature/Add-Login" to "feature/Add-Login"
> ```
>
> **Commit messages.** Reword it, then force-push:
>
> ```bash
> git commit --amend
> git push --force-with-lease
> ```
>
> **Branch name.** Rename the branch and push it. A pull request cannot change its branch, so open a new one from the renamed branch:
>
> ```bash
> git branch -m feature/Add-Login
> git push -u origin HEAD
> ```
>
> **Next time.** The [pre-commit hook](https://commit-check.com/guides/integrations/#as-a-pre-commit-hook) runs the same rules before you push.
>
> </details>
>
> <details>
> <summary>All 4 checks</summary>
>
> ```text
> Pull request
>   ✔ title        feat: add login page
> Commits
>   ✔ d87faca      feat: add login page
>   ✖ 5584f46      bad msg
>       CC001 message
>         value: bad msg
>         The commit message should follow Conventional Commits.
>         Suggest: Use <type>(<scope>): <description>
> Branch
>   ✖ branch       Feature/Add-Login
>       CC201 branch
>         value: Feature/Add-Login
>         The branch should follow Conventional Branch.
>         Suggest: Rename the branch to "feature/Add-Login" (git branch -m feature/Add-Login)
>         Fix: feature/Add-Login
> ```
>
> </details>
>
> <sub>Checked by [Commit Check](https://commit-check.com) &lt;version&gt; · [Rules](https://commit-check.com/rules/) · [Check before you push](https://commit-check.com/guides/integrations/#as-a-pre-commit-hook)</sub>

The rest follow the same layout:

- **Passed:** the heading reads "Commit Check passed", with the list folded away.
- **Warned:** a rule under `warn` gets its own diff under "Warnings", a ⚠ in
  the list, and counts as passed.
- **Skipped:** a run where nothing was validated — typically a bot listed in
  `ignore_authors` — reads "Commit Check skipped", never passed.

The step log prints the same list, each group folded under its own result, plus
one annotation per finding on the run page. With `pr-comments: true` the same
report is posted to the pull request, and later runs edit that one comment
instead of adding more.

With `pr-body-ai-attribution: true` and `ai_attribution = "forbid"`, a
description that credits an AI co-author fails the same way, and the diff is
the line to remove:

> ```diff
> @@ PR description @@
> - Co-Authored-By: Claude <noreply@anthropic.com>
> ```

If your pull request template asks the author to tick "No AI tools were used"
or "AI tools were used", name those boxes and the description must tick exactly
one of them (CC501). An empty description fails too:

```toml
[pull_request]
ai_declaration_checkboxes = ["No AI tools were used", "AI tools were used"]
```

> ```diff
> @@ PR description @@
> # Tick the box that applies: "No AI tools were used" or "AI tools were used"
> ```

The description can also be asked to name an issue (CC502) and to say enough
in the author's own words (CC503). These need no input: set them in
`cchk.toml` and every pull request run checks them.

```toml
[pull_request]
require_issue_reference = true
description_min_length = 50
```

> ```diff
> @@ PR description @@
> # Name the issue this change is for, e.g. "Fixes #123"
> # Say what the change does and why
> ```

A pull request can also be capped in size: the files (CC504) and the lines
(CC505) it changes, with a smaller cap when an AI tool helped. These need no
input either, only `fetch-depth: 0`, since both are counted from the merge
base. Lock files such as `package-lock.json` and `uv.lock` add no lines.

```toml
[pull_request]
max_changed_files = 100
max_changed_lines = 800
ai_max_changed_lines = 400
```

With `ai-label: true`, a pull request an AI tool wrote also gets the
`ai-assisted` label.

## Outputs

### `result`

Structured check results as JSON, available to downstream steps via
[`fromJSON`](https://docs.github.com/en/actions/writing-workflows/choosing-what-your-workflow-does/accessing-contextual-information-about-workflow-runs#fromjson):

```yaml
- uses: commit-check/commit-check-action@v2
  id: commit-check
  with:
    dry-run: true # (1)

- name: Inspect results
  run: |
    echo "Status: ${{ fromJSON(steps.commit-check.outputs.result).status }}"
    echo "Scopes: ${{ toJSON(fromJSON(steps.commit-check.outputs.result).scopes) }}"
```

1. Without `dry-run`, a failing check ends the job before any later step runs.
   Use `dry-run` (or `continue-on-error`) when a downstream step is meant to
   read the result and decide for itself.

The top-level `status` is one of:

| `status` | Meaning | Exit code |
|---|---|---|
| `pass` | every check passed | 0 |
| `warn` | nothing failed, but a rule listed under the config's `warn` found something | 0 |
| `skip` | every check declined to run (for example the author is in `ignore_authors`) | 0 |
| `fail` | at least one check failed | 1 (0 with `dry-run`) |

Only `fail` is ever non-zero; `warn` exists so a downstream step can react to a
bent-but-not-broken policy without the run turning red:

```yaml
- if: fromJSON(steps.commit-check.outputs.result).status == 'warn'
  run: echo "passed with warnings"
```

Each entry in `scopes` has a `label` (`PR title`, `Commit 2/3`, `Branch`, ...),
a `status` like the ones above, a `sha` (the full hash of the commit a
`Commit N/M` or `Commit message` scope checked; empty for the others) and the
check outcomes (`rule_id`, `check`, `status`, `value`, `error`, `suggest`,
`fix`, `docs_url`, `reason`) exactly as produced by `commit-check --format json`, so
downstream jobs can build their own reports or gate on individual rules.

## Action, pre-commit hook, or GitHub App?

All three run the same `commit-check` engine against the same
`commit-check.toml` / `cchk.toml`; they differ in where they run and what they
can see.

| | GitHub Action (this repo) | [pre-commit hook](https://commit-check.com/guides/pre-commit/) | [Commit Check GitHub App](https://github.com/apps/commit-check) |
|---|---|---|---|
| **Where it runs** | In your workflow, on the runner, after the push | On the contributor's machine, at `git commit` / `git push` | Hosted by commit-check; installed on the repository, no workflow file |
| **What it checks** | Every PR commit's message, plus the PR title, branch and author checks you enable; renders a job summary, annotations, a PR comment and the `result` output | Message (`commit-msg` stage), branch, author; tag, force-push and files (`pre-push`) — one commit at a time, before it exists | Every commit of a push or pull request: message, branch, author (the PR title only in squash mode); reported as one **Commit Check** check run per commit |
| **When to pick it** | You want enforcement in CI that a contributor cannot skip, per-rule outputs for later steps, or you run on GitHub Enterprise Server / need `CCHK_*` overrides | You want the fastest feedback and to stop bad commits before they are pushed; pair it with the Action, since hooks are opt-in | You want zero YAML and no Actions minutes, or feedback on [fork pull requests](docs/fork-pr-comments.md) without the Action's read-only-token limits |

Most teams pair the pre-commit hook (fast, local) with the Action (enforced):
the hook catches a bad message before it is pushed, and the Action is why CI
fails when a contributor did not install the hook.

## Used by

<p align="center">
  <a href="https://github.com/apache"><img src="https://avatars.githubusercontent.com/u/47359?s=200&v=4" alt="Apache" width="28"/></a>
  <strong>Apache</strong>&nbsp;&nbsp;
  <a href="https://github.com/discovery-unicamp"><img src="https://avatars.githubusercontent.com/u/112810766?s=200&v=4" alt="discovery-unicamp" width="28"/></a>
  <strong>discovery-unicamp</strong>&nbsp;&nbsp;
  <a href="https://github.com/TexasInstruments"><img src="https://avatars.githubusercontent.com/u/24322022?s=200&v=4" alt="Texas Instruments" width="28"/></a>
  <strong>Texas Instruments</strong>&nbsp;&nbsp;
  <a href="https://github.com/opencadc"><img src="https://avatars.githubusercontent.com/u/13909060?s=200&v=4" alt="OpenCADC" width="28"/></a>
  <strong>OpenCADC</strong><br>
  <a href="https://github.com/extrawest"><img src="https://avatars.githubusercontent.com/u/39154663?s=200&v=4" alt="Extrawest" width="28"/></a>
  <strong>Extrawest</strong>&nbsp;&nbsp;
  <a href="https://github.com/Chainlift"><img src="https://avatars.githubusercontent.com/u/204404276?s=200&v=4" alt="Chainlift" width="28"/></a>
  <strong>Chainlift</strong>&nbsp;&nbsp;
  <a href="https://github.com/mila-iqia"><img src="https://avatars.githubusercontent.com/u/11724251?s=200&v=4" alt="Mila" width="28"/></a>
  <strong>Mila</strong>&nbsp;&nbsp;
  <a href="https://github.com/RLinf/RLinf"><img src="https://avatars.githubusercontent.com/u/226440105?s=200&v=4" alt="RLinf" width="28"/></a>
  <strong>RLinf</strong>&nbsp;&nbsp;
  <a href="https://github.com/collective"><img src="https://avatars.githubusercontent.com/u/362867?s=200&v=4" alt="Collective" width="28"/></a>
  <strong>Collective</strong>&nbsp;&nbsp;
  <a href="https://github.com/cpp-linter"><img src="https://avatars.githubusercontent.com/cpp-linter?s=200&v=4" alt="cpp-linter" width="28"/></a>
  <strong>cpp-linter</strong><br>
  <a href="https://github.com/freebsd"><img src="https://avatars.githubusercontent.com/freebsd?s=200&v=4" alt="FreeBSD" width="28"/></a>
  <strong>FreeBSD</strong>&nbsp;&nbsp;
  <a href="https://github.com/junit-team"><img src="https://avatars.githubusercontent.com/junit-team?s=200&v=4" alt="JUnit" width="28"/></a>
  <strong>JUnit</strong>&nbsp;&nbsp;
  <a href="https://github.com/OpenVisualCloud"><img src="https://avatars.githubusercontent.com/u/46843401?s=200&v=4" alt="Open Visual Cloud" width="28"/></a>
  <strong>Open Visual Cloud</strong>&nbsp;&nbsp;
  <a href="https://github.com/cucumber"><img src="https://avatars.githubusercontent.com/u/320565?s=200&v=4" alt="Cucumber" width="28"/></a>
  <strong>Cucumber</strong>&nbsp;&nbsp;
  <strong> and <a href="https://github.com/commit-check/commit-check-action/network/dependents">many more</a>.</strong>
</p>

## Good to know

<details>
<summary><b>Runner requirements</b></summary>

The action is a composite step and uses what the runner already has:

- **Python 3.11 or newer** on `PATH` (`python3`, or `python` on Windows). The
  `*-latest` GitHub-hosted runners already have it. `ubuntu-22.04` ships 3.10,
  so add `actions/setup-python` with `python-version: "3.11"` (or newer) before
  this step there. Everything the action
  installs goes under `$RUNNER_TEMP`, never into your checkout.
- **`gh` CLI** — used to verify the build-provenance attestation of the
  `commit-check` wheel before installing it. Present on GitHub-hosted images;
  install it on self-hosted runners or the attestation step fails.
  Only the `commit-check` wheel is attested; PyGithub and the transitive
  dependencies are pinned by `requirements.txt` but not verified.
- **Network access to PyPI and `api.github.com`** — the pinned wheels are
  downloaded once per run and the attestation is fetched from GitHub.
- **`git`** on `PATH`.

There is currently no input to skip attestation verification.

</details>

<details>
<summary><b>Fork and Dependabot pull requests</b></summary>

A pull request from a fork gets a read-only `GITHUB_TOKEN`, so `pr-comments`
cannot post there. The action skips the comment with a `::warning::` and
notes it in the job summary; the check, the annotations and the summary still
work. For feedback on the pull request itself, use the
[Commit Check GitHub App](https://github.com/apps/commit-check) (free on public
repositories) or run the action on `pull_request_target` — both are covered in
[Fork pull requests](docs/fork-pr-comments.md).

Dependabot pull requests are not forks, but their `pull_request` runs also get
a read-only token by default. The `pull-requests: write` grant in the
[usage example](#usage) is honoured for them; without it the action logs a
`::warning::` on the 403 and leaves the report in the job summary. Adding
`dependabot[bot]` to `ignore_authors` skips those pull requests altogether.

</details>

<details>
<summary><b>Merge queue</b></summary>

If the check is required and the repository uses a merge queue, add
`merge_group:` to `on:`. The queue waits for every required check on the commit
it builds, and a workflow that runs only on `pull_request` never reports one,
so each entry times out.

```yaml
on:
  pull_request:
    branches: 'main'
  merge_group:
```

On a `merge_group` run the action checks the commit the queue built and its
`gh-readonly-queue/...` branch, which always passes the branch rule. With the
queue's merge method set to merge commits, that commit is a merge commit, which
`allow_merge_commits = false` rejects: use squash or rebase in the queue with
that setting. With squash, the commit's subject is usually the pull request
title: set `pr-title: true` so the pull request run catches a bad title first.
`config-source: base` applies to pull request runs only: a
`merge_group` run reads the config in the commit the queue built, so a config
change in the pull request already applies there.

</details>

## Show that you use it

[![commit-check](https://commit-check.com/badge.svg)](https://commit-check.com)

```text
[![commit-check](https://commit-check.com/badge.svg)](https://commit-check.com)
```

## Versioning and feedback

`@v2` follows the latest v2 release; pin a full version or a commit SHA if you
prefer. Releases follow [Semantic Versioning](https://semver.org/). Upgrading
from v1? See the [v2.0.0 release notes](https://github.com/commit-check/commit-check-action/releases/tag/v2.0.0).

Questions and ideas go to [Discussions](https://github.com/commit-check/commit-check/discussions),
bugs and feature requests to [Issues](https://github.com/commit-check/commit-check/issues).
