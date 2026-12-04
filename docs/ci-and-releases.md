# CI and Releases

How the automation in `.github/workflows/` fits together: what each workflow runs, why
it is there, whether it blocks a merge, and how to run the same check locally before
you push.

## Contents

- [The big picture](#the-big-picture)
- [CLI, Action or GitHub service](#cli-action-or-github-service)
- [Required checks and CI result](#required-checks-and-ci-result)
- [ci.yml: does the code work](#ciyml-does-the-code-work)
- [security.yml: is anything dangerous coming in](#securityyml-is-anything-dangerous-coming-in)
- [codeql.yml: deeper static analysis](#codeqlyml-deeper-static-analysis)
- [pr-title.yml: Conventional Commit titles](#pr-titleyml-conventional-commit-titles)
- [Claude workflows](#claude-workflows)
- [release-please.yml: versions and published artifacts](#release-pleaseyml-versions-and-published-artifacts)
- [docs.yml: the documentation site](#docsyml-the-documentation-site)
- [Housekeeping: Scorecard, labels, Dependabot](#housekeeping-scorecard-labels-dependabot)
- [Conventions every workflow follows](#conventions-every-workflow-follows)
- [Cheat sheet](#cheat-sheet)

## The big picture

```
PR opened or updated ──► ci · security · codeql · pr-title · claude-review
                           required to merge: CI result, gitleaks, zizmor, pr-title
merge (squash; PR title = commit message) ──► main
                           └─► release-please opens or updates the release PR
merge the release PR ──► tag vX.Y.Z ──► signed image + signed Helm chart on GHCR
                                       └─► Python package on PyPI (with attestations)
weekly ──► security scans · CodeQL · Scorecard · Dependabot PRs
```

| When | What runs | Publishes |
|---|---|---|
| PR opened or updated | lint, tests (3 Python versions), helm, docker build + Trivy, package, gitleaks, zizmor, dependency-review, CodeQL, pr-title, Claude review | nothing |
| Merge to `main` | the same CI and security checks, CodeQL, Scorecard, release-please | nothing (the release PR is updated) |
| Release PR merged | release-please, then our publish jobs | tag, GitHub Release, image, chart, PyPI package |
| A PR or merge that touches `docs/` or `zensical.toml` | docs (strict site build) | on merge: the site at https://k8s-servant.dev |
| Weekly | security scans, CodeQL, Scorecard, Dependabot | Dependabot PRs |

## CLI, Action or GitHub service

Most of the tools are ordinary command-line programs. A workflow is a recipe that
installs a tool on a throwaway Linux VM, runs it against the code, and turns its exit
code into a green or red check. Three kinds appear here:

| Kind | Meaning | Examples |
|---|---|---|
| **Standalone CLI** | A program you can install and run locally; CI runs the same command | ruff, gitleaks, zizmor, trivy, helm, pytest, docker, cosign |
| **Action wrapping a CLI** | A packaged GitHub Action that installs and runs a CLI, adding annotations or uploads | trivy-action, zizmor-action, codeql-action, release-please-action, claude-code-action |
| **GitHub service** | Logic inside GitHub itself; nothing to run locally, the Action only calls GitHub's API | dependency-review, Dependabot, secret scanning, code scanning |

## Required checks and CI result

The `main` ruleset lists the check names that must be green before a PR can merge:
`CI result`, `gitleaks`, `zizmor` and `pr-title`. All review conversations must also be
resolved.

`ci.yml` produces six checks of its own: `lint`, `test (py3.12)`, `test (py3.13)`,
`test (py3.14)`, `helm` and `docker`. Requiring each of them would cause two problems:

- **Renames break merging.** Adding Python 3.15 creates a check nobody requires;
    dropping 3.12 leaves the ruleset waiting forever for `test (py3.12)`, and every PR is
    stuck.
- **Skipped counts as passed.** GitHub treats a skipped required job as success, so a
    job skipped after an earlier failure could make a PR look mergeable.

So `ci.yml` ends with a small job, `CI result`, that waits for the others and checks how
each one ended. The ruleset requires only that name:

```yaml
result:
  name: CI result
  if: always()                         # run even when a dependency failed
  needs: [lint, test, helm, docker]
  steps:
    - run: |
        for r in ${RESULTS}; do           # e.g. "success success failure success"
          [ "$r" = success ] || exit 1    # failure, cancelled or skipped -> red
        done
```

CI jobs can be added, renamed or split freely; only `needs:` changes, never the ruleset.

## ci.yml: does the code work

Runs on every PR and every push to `main`.

### The locked dependency set

CI does not install the newest versions of its dependencies. `uv.lock` holds the exact,
tested set with hashes, and the lint and test jobs install it with
`uv export --frozen` and `pip install --require-hashes`. A new upstream release therefore
cannot break every PR overnight: it arrives as a Dependabot PR that updates the lock and
is tested like any other change. The lint job first runs `uv lock --check`, which fails
when `pyproject.toml` changed without `uv lock` (recipe:
[Change a dependency](development.md#change-a-dependency)).

### lint: ruff

[ruff](https://docs.astral.sh/ruff/) is a single fast CLI that is both a **linter**
(likely bugs and bad patterns) and a **formatter** (code layout). It replaces flake8,
isort, black, pyupgrade and part of bandit. The rule set is in `pyproject.toml`
(`[tool.ruff]`).

```bash
ruff check .            # pycodestyle, pyflakes, isort, bugbear, pyupgrade, bandit, simplify, ruff
ruff format --check .   # fails if any file is not formatted
```

Locally: `ruff check --fix . && ruff format .`, or `pre-commit install` to run it on
every commit.

### test: pytest

The full test suite on Python 3.12, 3.13 and 3.14 in parallel (a matrix), with coverage.
Helm is installed first so the chart tests render the chart instead of being skipped.

### helm

`helm lint --strict` and `helm template` with the files in `examples/`, so a broken
template or value fails here instead of on a user's cluster.

### docker: buildx and Trivy

- Builds the image (amd64) and runs `k8s-servant --help` inside it. The image is thrown
    away; nothing is pushed.
- [Trivy](https://trivy.dev/) scans the image's Alpine packages, Python packages and Go
    binaries (kubectl) for known vulnerabilities.
- Fixable **CRITICAL** findings fail the check. **HIGH** findings are reported only,
    because upstream kubectl builds often lag behind Go security patches for weeks.

Locally:

```bash
docker build -t k8s-servant:dev .
trivy image --severity HIGH,CRITICAL --ignore-unfixed k8s-servant:dev
```

### package: the PyPI wheel

Builds the sdist and the wheel that a release publishes, runs `twine check --strict`
on them, installs the wheel into a clean virtual environment outside the checkout, and
checks that the built-in skills load from the installed package. The skills live in
the chart folder and are mapped into the wheel as `k8s_servant/_knowledge`
(`pyproject.toml`), so this is the check that catches a wheel without them.

It then builds the release's locked requirements file
(`scripts/release_requirements.py`, see
[Install the exact tested versions](verifying-releases.md#install-the-exact-tested-versions))
and installs it in a second clean environment with every hash checked. The
dependencies are downloaded first and the file is installed offline, because the
version on `main` is often already on PyPI with other hashes.

Locally:

```bash
pip install build twine && python -m build && twine check --strict dist/*
```

## security.yml: is anything dangerous coming in

Runs on every PR, every push to `main`, and weekly.

### gitleaks (required)

[gitleaks](https://github.com/gitleaks/gitleaks) is a CLI that finds secrets (cloud
keys, GitHub tokens, private keys, passwords in URLs) with regex rules and an entropy
check. CI scans **every commit in history**, because in a public repository a secret
removed in a later commit is still readable in the earlier one:

```bash
gitleaks git --redact --verbose --exit-code 1 .
```

`--redact` keeps the secret itself out of the CI log. The workflow downloads the release
binary and verifies its checksum instead of using `gitleaks-action`, which needs a paid
license for organization accounts.

gitleaks is one of three layers: GitHub **push protection** rejects a push that contains
a recognized token, the **pre-commit hook** catches secrets on your laptop, and gitleaks
in CI catches the rest.

Locally: `gitleaks git .` (history) or `gitleaks dir .` (files only).

### zizmor (required)

[zizmor](https://docs.zizmor.sh/) is a CLI that audits the workflow files themselves.
Workflows hold write tokens and secrets, so they get their own linter. It catches:

- **template injection**, e.g. `run: echo ${{ github.event.issue.title }}`, which lets
    anyone who opens an issue run shell commands in CI;
- **excessive permissions** on jobs;
- **unpinned actions** (`@v1` instead of a commit SHA);
- **leaked checkout credentials** (missing `persist-credentials: false`);
- **dangerous triggers** such as `pull_request_target` and `issue_comment`. The one use of
    `issue_comment`, in `claude.yml`, is gated to trusted authors and carries an inline
    ignore that explains why;
- **actions with known vulnerabilities** (online audit).

Locally: `uvx zizmor .`

### dependency-review (PRs only, reports)

A GitHub service, not a CLI:

1. GitHub's **dependency graph** parses the manifests: `pyproject.toml`, the `uses:` lines
      in workflows, and others.
2. On a PR, the Action asks GitHub's API for the **difference** between the graph of the
      base branch and the PR head: packages added, removed or changed.
3. Each added or changed package is checked against the **GitHub Advisory Database** and
      its declared license.
4. The check fails on a new dependency with a **HIGH or CRITICAL** advisory, or a license
      that cannot ship under Apache-2.0 (GPL-3.0, AGPL-3.0), and writes a summary on the PR.

Its limit: it sees only what the manifests declare. Without a lockfile it checks the
version ranges in `pyproject.toml`, not every transitive package; Trivy covers what
actually ends up in the image.

## codeql.yml: deeper static analysis

Runs on every PR, every push to `main`, and weekly, for **Python** (our code) and
**Actions** (our workflows), with the `security-and-quality` query suite. Results appear
in the Security tab and as PR annotations.

CodeQL and SonarQube are both static analysis, with a different focus:

| | CodeQL | SonarQube |
|---|---|---|
| Main focus | Security | Code quality |
| How | Builds a database of the code and runs queries over it | Rules plus dashboards |
| Strength | Data flow: does untrusted input reach a dangerous call? | Smells, duplication, complexity, coverage trends, quality gates |
| Running it | Built into GitHub, free for public repositories | A server or SonarCloud to host |

With ruff covering style and quick bugs, CodeQL covers the deeper flow analysis.

## pr-title.yml: Conventional Commit titles

`pr-title` is a validator that makes every PR follow
[Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/) before it can land
on `main`.

### Why the title, not the commits

- PRs are **squash-merged only**: the commits on a branch ("wip", "fix typo") are
    squashed away, so contributors never have to rewrite history.
- The repository is set so the squash commit message is the **PR title**: only the title
    reaches `main`, as one commit.
- **release-please** reads the commits on `main` to choose the next version and write the
    changelog.

### Where the rules come from

| Layer | Where | What it decides |
|---|---|---|
| Format | The [Conventional Commits spec](https://www.conventionalcommits.org/en/v1.0.0/) | The grammar `type(scope)!: subject` |
| Parser | `amannn/action-semantic-pull-request` | Splits a title into its parts |
| Our settings | `.github/workflows/pr-title.yml` | Allowed types, whether a scope is required, the subject pattern |
| Release meaning | `release-please-config.json` | Which types bump the version and which changelog section they go in |

Our settings:

```yaml
types: |              # allowed "type" values
  feat
  fix
  docs
  refactor
  perf
  test
  build
  ci
  chore
  revert
requireScope: false              # "(scope)" is optional, and any scope is accepted
subjectPattern: ^(?![A-Z]).+$    # the subject starts with a lowercase letter
```

When you add a type to `pr-title.yml`, add it to `changelog-sections` in
`release-please-config.json` too, or its commits will not show in the changelog.

### How the check works

1. It runs when a PR is opened, gets new commits, or **its title is edited**. Fixing the
      title re-runs the check by itself.
2. It reads the title from the event payload and never checks out code, so it is safe on
      fork PRs.
3. It parses `type(scope)!: subject`: a type from the list, an optional scope, `!` for a
      breaking change, and a lowercase subject.
4. The result is the required `pr-title` check.

You can **open** a PR with any title, but it cannot be **merged** until the check passes.
Organization admins can bypass the ruleset; do not, because a commit with a bad title
does not show in the changelog or count toward the version.

| Title | Result |
|---|---|
| `feat: add Slack notifier` | valid: minor bump, under "Features" |
| `fix(chart): drop nodes/proxy from ClusterRole` | valid: patch bump, under "Bug fixes" |
| `feat!: rename FOUNDRY_* settings to LLM_*` | valid: breaking change |
| `docs: explain Workload Identity setup` | valid: changelog entry, no release on its own |
| `Add Slack notifier` | invalid: no type |
| `feature: add Slack` | invalid: `feature` is not an allowed type |
| `fix: Fix typo` | invalid: the subject starts with a capital |

## Claude workflows

### claude-review.yml: automatic review

On every non-draft PR from a branch in this repository, Claude reads the diff and
[AGENTS.md](https://github.com/k8s-servant/k8s-servant/blob/main/AGENTS.md) and reviews in priority order: the read-only guarantee, then
correctness, security, tests and docs. Findings arrive as inline comments plus one
summary. The review is not a required check, but its inline comments are conversations
that must be resolved before merging.

Fork PRs are skipped: they get no secrets, and running a model with write access on code
from strangers invites prompt injection. Dependabot PRs are skipped too.

### claude.yml: @claude on demand

Write `@claude` in an issue, a PR comment or a review, and Claude answers, explains, or
pushes a fix to a branch. Only the owner, organization members and collaborators can
trigger it, because the job has write permissions and the Claude credential (the
`CLAUDE_CODE_OAUTH_TOKEN` secret and the Claude GitHub App).

**Maintainers need public organization membership.** The check uses GitHub's
`author_association`. For a member whose membership in the `k8s-servant` organization
is *private*, GitHub reports `CONTRIBUTOR` instead of `MEMBER` in workflow events, so
their `@claude` is skipped (and their comments count as untrusted for running tests).
Set your membership to **Public** at github.com/orgs/k8s-servant/people. Outside
collaborators are reported as `COLLABORATOR` either way.

Before Claude starts, the job installs Python, helm and the dev dependencies, and
allows Claude to run `.venv/bin/pytest`, `.venv/bin/ruff check|format` and
`helm lint charts/k8s-servant` (an exact command, because helm's `--post-renderer`
runs any binary). So Claude tests its change before it pushes, and CI then confirms.

**Running tests executes repository code**, including tests Claude itself writes. That
code runs inside the job, next to the Claude credential. So the tests are switched off
unless **both** of these are true:

- the issue or PR, and every comment in its thread (including PR review comments and
    review bodies), was written by the owner, a member or a collaborator. Only
    `claude[bot]` and `github-actions[bot]` are exempt; any other bot counts as an
    outsider, since it may repost someone else's text. Outsider-written text could try
    to steer Claude into writing and running hostile code;
- for a PR, its branch is in this repository, not a fork.

When they are off, Claude can still read, answer and push changes, but it runs nothing.
One outsider comment anywhere in the thread is enough to switch the tests off. What
remains is an accepted risk: the trust check runs when the job starts, so a comment
posted while Claude is working is not covered. Revoke the `CLAUDE_CODE_OAUTH_TOKEN`
(`claude setup-token` makes a new one) if you ever suspect misuse.

Known limitation: the dependencies are installed from the default branch before Claude
switches to a PR branch. If that PR changes dependencies in `pyproject.toml`, Claude's
test run can be stale; CI is the authority.

Typical flow on an issue: comment `@claude implement this`. Claude works on a branch
`claude/issue-N-…`, commits as `claude[bot]`, and replies with a **Create PR** link.
You open the PR (check that the title is a Conventional Commit), and the normal CI and
review run on it.

## release-please.yml: versions and published artifacts

Runs on every push to `main`. The work is split between Google's
[release-please](https://github.com/googleapis/release-please) bot and our own jobs:

1. **The bot** reads the commits since the last tag. After a normal merge it opens or
      updates one PR, `chore(main): release X.Y.Z`, which bumps the version in
      `pyproject.toml` and `charts/k8s-servant/Chart.yaml` and writes `CHANGELOG.md`.
2. **You** merge that release PR when you want to ship. The bot never merges anything.
3. On that merge the bot tags `vX.Y.Z`, creates the GitHub Release and sets
      `release_created=true`.
4. **Our jobs** run only when `release_created` is true:
      - `publish image` builds amd64 and arm64 images, pushes
          `ghcr.io/k8s-servant/k8s-servant:X.Y.Z`, `:X.Y` and `:latest` with an SBOM and a
          provenance attestation, and signs them with cosign (keyless, tied to this
          workflow's identity);
      - `publish chart` packages, pushes and signs the chart at
          `oci://ghcr.io/k8s-servant/charts/k8s-servant`;
      - `build python package` builds the sdist and the wheel from the tag, without
          `id-token`, and hands them to `publish to PyPI`, which uploads them to
          [PyPI](https://pypi.org/project/k8s-servant/) through trusted publishing (no
          API token is stored) with PEP 740 attestations. It runs in the `pypi`
          environment, which the PyPI trusted publisher is bound to;
      - `build python package` also writes `k8s-servant-X.Y.Z-requirements.txt` (the
          `uv.lock` set plus the package's own hashes), and after the PyPI upload
          `attach requirements to the release` attaches it to the GitHub Release with
          a build provenance attestation.

      How users check these signatures: [verifying-releases.md](verifying-releases.md).

The bot knows only about versions, changelogs, tags and releases. Anything else that
should happen on a release is another job with the same `if:` condition.

### The release App token

The bot runs with a token from the org's `k8s-servant-release` GitHub App, not the
built-in `GITHUB_TOKEN`. GitHub does not start workflows on its own for a PR that
`GITHUB_TOKEN` opens or updates; the checks wait until a maintainer approves them. With
the App token, CI and the required checks start on every release PR update, so the PR
merges like any other.

- The App has Contents, Pull requests and Issues (read and write) and is installed on
    this repository only. The workflow asks for the same three permissions when it
    mints the token, which lasts at most an hour and is revoked when the job ends.
- Its Client ID is the repository variable `RELEASE_APP_CLIENT_ID`, and its private
    key is the secret `RELEASE_APP_PRIVATE_KEY`. Only the `release-please` job reads
    them; the publish jobs keep `GITHUB_TOKEN`.
- The signing identity does not change: signatures still come from this workflow file
    on `main` ([verifying-releases.md](verifying-releases.md)).
- If the key leaks, generate a new one in the App settings, update the secret and
    delete the old key. Someone holding it could open PRs, push branches and edit
    releases in this repository, but not change workflow files, not merge to `main`
    past the ruleset, and not sign or publish a release.

### Version rules

| Commit type | Before 1.0 | After 1.0 |
|---|---|---|
| `fix:` | 0.1.0 → 0.1.1 | 1.2.3 → 1.2.4 |
| `feat:` | 0.1.0 → 0.2.0 | 1.2.3 → 1.3.0 |
| `feat!:` or a `BREAKING CHANGE:` footer | 0.1.0 → 0.2.0 | 1.2.3 → 2.0.0 |
| `docs:`, `chore:`, `ci:`, `test:`, `refactor:` | no release on their own | same |

Before 1.0, breaking changes bump the minor version (`bump-minor-pre-major` in
`release-please-config.json`).

### Files

| File | Role |
|---|---|
| `release-please-config.json` | Release type, changelog sections, extra files to bump |
| `.release-please-manifest.json` | The current version |
| `# x-release-please-version` comments | Mark the version lines the bot rewrites |
| `uv.lock` | The tested dependency set. The bot bumps only the `k8s-servant` version inside it (a `toml` extra-file); the dependency pins change through `uv lock` and Dependabot |
| `CHANGELOG.md` | Generated by the bot; do not edit it by hand |

Regular PRs and merges to `main` build the image but never push it. Only a release
publishes.

## docs.yml: the documentation site

The site at [k8s-servant.dev](https://k8s-servant.dev) is built from `docs/` with
[Zensical](https://zensical.org) (configuration: `zensical.toml`; design documents in
`docs/superpowers/` are left out).

- **On a PR** that touches `docs/`, `zensical.toml`, `pyproject.toml` or the workflow,
    the `docs` job builds the site with `--strict`: a link to a missing page or heading
    fails it. It is not a required check, because it does not run on every PR.
- **On a merge to `main`** the same build is uploaded and the `deploy` job publishes it
    to GitHub Pages. Only that job gets `pages: write` and `id-token: write`. The custom
    domain is set in the repository's Pages settings, so there is no `CNAME` file.
- **Locally:** `pip install -e '.[docs]'`, then `zensical serve` for a live preview, or
    `zensical build --strict` for the CI check. Zensical is pinned exactly while it is in
    alpha; Dependabot proposes updates.

## Housekeeping: Scorecard, labels, Dependabot

- **scorecard.yml**: [OpenSSF Scorecard](https://scorecard.dev/) grades the repository
    against supply-chain practices (branch protection, pinned actions, signed releases,
    security policy, code review) weekly and on push to `main`. It publishes the score
    shown in the README badge and puts findings in the Security tab.
- **labels.yml**: makes the repository's labels match `.github/labels.yml` whenever that
    file changes, so labels are reviewed in git instead of edited by hand.
- **Dependabot** (`.github/dependabot.yml`, a config file, not a workflow): weekly grouped
    PRs for Python packages (the `uv` ecosystem, which updates `uv.lock`), GitHub Actions
    SHAs and the Docker base image, with a 7-day cooldown so brand-new releases are not
    picked up at once. It does not update the kubectl version (a Dockerfile build
    argument) or the `uv==` pins in the workflows and the Dockerfile; bump those by hand,
    all at once (`tests/test_packaging.py` checks they agree).

## Conventions every workflow follows

| Rule | What it looks like | Why |
|---|---|---|
| Pin actions to a commit SHA | `uses: actions/checkout@3d3c42e… # v7.0.1` | A tag can be moved to malicious code; a SHA cannot. The organization enforces it, and Dependabot keeps SHAs current |
| No permissions by default | `permissions: {}` at the top, then per job | Each job gets only what it needs, usually `contents: read` |
| Do not leave the git token on disk | `persist-credentials: false` | Later steps cannot reuse the checkout token to push |
| Cancel stale runs | `concurrency: … cancel-in-progress` | A new push to a PR stops the previous run |
| Allow-listed actions only | Organization settings → Actions | Only GitHub, verified creators and a named list can run |
| Trusted triggers only | No `pull_request_target`; `@claude` gated by author | Code from forks never runs with secrets or write access |

## Cheat sheet

| Check | Kind | Blocks merge | Run locally |
|---|---|---|---|
| `CI result` (lint, test, helm, docker) | CLIs | yes | `ruff check . && pytest && helm lint charts/k8s-servant` |
| `gitleaks` | CLI | yes | `gitleaks git .` |
| `zizmor` | CLI | yes | `uvx zizmor .` |
| `pr-title` | Action | yes | check the title against `type: subject` |
| `dependency-review` | GitHub service | no (reports) | n/a |
| `CodeQL` | CLI + service | alerts show on the PR | possible with the CodeQL CLI; rarely needed |
| `review` (Claude) | Action | no, but its threads must be resolved | Claude Code in your terminal |
| `docs` | CLI | no (runs only when docs change) | `zensical build --strict` |
