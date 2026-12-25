<p align="center"><img src="assets/garmrr-256.png" width="128" alt="Garmr, a white pixel wolf-dog on purple"></p>

# Garmr

## Folder structure

| Path | What it holds |
| --- | --- |
| `src/garmrr/app.py` | Starts the one garmrr process: settings check, routes, health and Sprite cleanup |
| `src/garmrr/cli.py` | The `garmrr` command. `local.py` runs reviews from a laptop and `checks.py` tests the setup |
| `src/garmrr/api/` | `/jobs`, the one route. It checks the signature and picks the job |
| `src/garmrr/services/` | What garmrr does: decide on a review, run it, answer a thread, learn from feedback, run a job under its lease, own the sandbox |
| `src/garmrr/agent/` | The review agent, its prompts, its skills and its tools (`files`, `prove`, `report`, `write`, `label`, `settle`) |
| `src/garmrr/adapters/` | One module per outside system: GitHub, Symphony, sandboxes, the Cloudflare coordinator, tracing |
| `src/garmrr/repositories/` | Everything stored in SQLite. No other package runs SQL |
| `src/garmrr/models/` | Data and rules with no I/O: diffs, comments, commands, verdicts, and all wording and emoji |
| `evals/` | Labeled cases, recorded sessions and the offline runner. Not shipped in the package |
| `edge/` | `worker.mjs` receives webhooks and drives the Queue. `owner.mjs` is the Durable Object that leases pull requests. `health.mjs` checks garmrr on a schedule and sends alerts. `chips.mjs` draws model names |
| `tests/` and `deploy/` | Tests and deployment helpers |

Calls go one way: `api` to `services`, then to `agent`, `adapters` and `repositories`. Only `models` is shared by all. `tests/test_boundaries.py` enforces this.

Garmr reviews GitHub PRs using [Symphony](https://github.com/Sarthakischauhan/symphony). It posts COMMENT reviews with all eligible findings, highest severity first. It approves or requests changes only where you turn that on, and never merges.

Follow [Setup](SETUP.md) to run it with your GitHub App. See [Architecture](docs/architecture.md) for the CLI, operating limits and data flow. Working on the code? Start with [AGENTS.md](AGENTS.md).

Choose a provider, model and reasoning effort globally or per stage (`review`, `answer`) in [runs.yaml](src/garmrr/runs.yaml). See [local setup and examples](SETUP.md).

## Hosting

[Deploy on Render Free with a Cloudflare Worker, Queue and Fly Sprites](docs/render.md). One Render process receives signed jobs and runs the agent. A Durable Object coordinates each PR. Each pull request gets one Fly Sprite that clones the code, serves the file tools and runs tests.

## How it works

```mermaid
flowchart TD
    GH[GitHub] --> W[Cloudflare Worker]
    W --> Q[Cloudflare Queue]
    Q --> J["garmrr process: /jobs"]
    J <-->|lease, done receipts| DO[Durable Object]
    J --> A[Review agent]
    A <-->|read, test| S[One Fly Sprite per PR]
    A --> P[Posted review]
    P --> GH
```

`docker compose up` runs the same pieces on one machine.

## Use it

Open a PR or push a commit. Garmr runs on GitHub webhooks for every repository of every app installation. A PR that is opened, reopened, marked ready for review or gets new commits is reviewed, as is a `/garmrr` command or a reply to a Garmr comment. Every delivery must carry a valid `X-Hub-Signature-256` signature. Drafts wait until they are ready. A PR from anyone who is not an OWNER, MEMBER or COLLABORATOR, including bots, is only reviewed after a collaborator comments `/garmrr`, once per command. Control it with a top-level PR comment that starts with a command. GitHub must report the commenter as OWNER, MEMBER or COLLABORATOR. Events for a PR that arrive while it is already queued coalesce.

- `/garmrr` or `/garmrr review` reviews now. On an already reviewed commit it reviews the whole PR again.
- `/garmrr full` reviews the whole PR diff now.
- `/garmrr pause` and `/garmrr resume` turn automatic reviews off and on for that PR. The latest one wins. Review commands still work while paused.
- Commands work at the start of a PR comment or of a reply to a finding. Words after a review command tell Garmr what to look at, such as `/garmrr focus on error handling`. They do not change what counts as a bug.
- `/garmrr help` gets one reply listing the commands when PUBLISH=true.
- Garmr reacts with 👀 when it picks up a command, before the work starts. For commands in the PR conversation this needs the Issues write permission.
- Garmr also answers to `fetch` (review), `sniff` (full), `sit` (pause), `walk` (resume) and `speak` (help).

After the first review, new commits are reviewed incrementally: only PR files touched since the last reviewed commit are sent, and the details say `changed since <sha>`. A force-push or a failed comparison falls back to the whole PR. Garmr does not repeat a finding it already posted on the same file, even if the code has moved.

**Ask questions**. Reply to any Garmr review comment to ask about it. The reviewer answers in the same thread, using the comment, the thread, the diff hunk and the PR title, and says plainly when its comment was wrong. Only OWNER, MEMBER or COLLABORATOR replies on open, non-draft PRs are answered, each reply once and at most three per PR per event. Replies that are only "not an issue", "false positive", "won't fix" or "ignore" get no answer. Answers with links, mentions or HTML are replaced by a fixed notice. Dry runs skip posting.

Configure each repository with an optional `.garmrr.json` on its base branch.

```json
{
  "automatic": true,
  "exclude": ["generated/*", "*.lock", "vendor/*"],
  "rules": [
    "Flag handlers that acknowledge a job before its database transaction commits.",
    "Flag changes to public event names without a compatibility alias."
  ],
  "path_rules": [
    {"path": "migrations/*", "rules": ["Flag migrations that lock large tables."]}
  ],
  "guidance": ["AGENTS.md", "CLAUDE.md"],
  "min_severity": "medium",
  "approve": true,
  "block": true,
  "labels": ["bug", "enhancement", "documentation"]
}
```

Set automatic to false for command-only reviews. Exclusions use case-sensitive Python fnmatch patterns against repository-relative paths. A star also matches slashes. Configuration is limited to 12 KB. A malformed policy stops the review.

- path_rules adds up to 30 rule sets that apply only to batches containing a matching file.
- guidance lists up to ten base-branch files sent as review criteria, 8,000 characters in total. Missing files are skipped. It defaults to AGENTS.md and CLAUDE.md. Use an empty list to disable it.
- min_severity set to high drops medium findings after verification.
- approve, block and labels are off by default. See [Verdicts and labels](#verdicts-and-labels).

## Verdicts and labels

Every review says whether the pull request looks safe to merge. Fixed rules decide from the open findings, not the model.

| Verdict | When | GitHub review |
| --- | --- | --- |
| All clear, safe to merge | Every changed file was reviewed with repository tools and no finding is open | Approves with `"approve": true` |
| Open bugs, your call | Only medium findings are open | Comment |
| Open bugs to fix before merging | A high finding is open | Requests changes with `"block": true` |
| Some of this went unchecked | Files were excluded or skipped, a limit was hit or tools were unavailable. A changed binary other than an image counts as skipped | Comment |

- Findings from earlier reviews count until they are fixed or settled. On every new commit the agent checks the open ones again. It closes one as "Fixed" only if code changed since (a fix that only changes indentation is left for you to settle), or as "Withdrawn" if the finding was wrong. Either way it quotes the code, says in the thread what convinced it, including your reply if that did it, and resolves the thread. A fix also shows the changed lines and the commit that made them. The overview lists every finding the review closed. Resolving needs the Contents write permission, and without it the reply says so.
- People settle a finding by resolving its thread, by reacting 👎 with write access, or by replying as a collaborator with a dismissal such as "false positive". Then comment `/garmrr`, because GitHub does not tell Garmr about those.
- Only pull requests from an OWNER, MEMBER or COLLABORATOR can be approved.
- An approval covers one commit. Garmr withdraws it when new commits arrive, and withdraws a block once no high finding is open. If GitHub refuses, the job fails and retries. To close the gap, also turn on **Dismiss stale approvals** in branch protection.
- After an incomplete review, `/garmrr full` checks everything again.
- Findings still come from a model that reads the pull request, so an approval is not a security review. Keep a human approval on sensitive branches.

`labels` lets Garmr add up to three existing labels when it reviews the whole pull request without skipping anything. Use a list to limit it to those names, or `true` for any label. Prefer a list if a label starts automation. It never creates or removes labels.

## Learning

Before each review Garmr reads feedback on its own inline comments in that PR. A 👎 or 😕 reaction from anyone but the bot marks a finding rejected. A 👍, ❤️ or 🎉 marks it accepted. A reply from an OWNER, MEMBER or COLLABORATOR saying "not an issue", "false positive", "won't fix" or "ignore" also rejects it. Rejection wins. The 15 most recent rejected findings for the repository go to the model so it stops repeating them. Garmr logs accepted and rejected totals per repository with each review. Feedback errors never block a review.

## Repository tools

Set `REPO_TOOLS=true` to let the reviewer look beyond the patch. For each review garmrr downloads the base and head commits as tarballs, plus recent commit history for up to ten changed files. The agent only reads them and is never given GitHub credentials. With Sprites, the Sprite clones the code itself and nothing is downloaded here.

The agent runs in one loop and decides what to read, when to test and when to stop. It can call `read_file`, `search_code`, `find_references`, `find_callers`, `read_base_version`, `git_history` and `find_related_tests`. Every result is a bounded excerpt prefixed with `path@head:LINE` or `path@base:LINE`, and every call is logged with the paths it touched.

- Paths stay inside the snapshot: absolute paths, `..` and symlinks are refused, and the tarball extraction skips links, devices, traversing names and files over 1 MB.
- Files matching `exclude` are never extracted and are invisible to every tool, including search results. Binary files are skipped.
- Each repository tool response defaults to 32,000 bytes. Snapshots are capped at 20,000 files and 300 MB. Garmr retains up to 30 snapshots per repository.
- If a snapshot cannot be prepared, the review falls back to patch-only and the details say so.

## Run it

Follow [SETUP.md](SETUP.md): register the GitHub App, add a model key, then run everything with `docker compose up` or deploy to Render. Start with `PUBLISH=false` and switch to `true` once the logs look right.

**Data and cost**. Dry runs suppress GitHub writes but still send titles, descriptions, patches, rules, guidance files and nearby base code to the model provider. Check data policies before installation. PRs from outside contributors cost nothing until a collaborator asks for a review. Set a spending limit at the provider. One process holds the GitHub key and the model key. The agent only gets read, test and report tools, and code from a pull request runs only inside the sandbox.

## Run configuration

Set `GARMRR_RUN_CONFIG` to a trusted YAML file or edit [runs.yaml](src/garmrr/runs.yaml) before building. Restart to apply. A PR cannot supply this policy. The default leaves turns, tokens, calls, total repository output and stage runtime uncapped, but stops the whole PR after `worker.review_seconds` (30 minutes) and posts what was found so far. One model call may take `model_call_seconds` (2 minutes) and is then tried twice more, so a stuck call cannot use up the review. Raise it for slow, high-effort models. Any other limit you set also keeps the findings made before it. Files it did not reach count as skipped and are not picked up by the next incremental review.

## Review limits

- Garmr targets 42,000 patch characters per batch. A larger patch gets a separate batch. Every batch updates the review and labels of the ones before it, so a review shows one of each. A renamed file without changes counts as reviewed. Other files without a patch are skipped. Model context limits still apply.
- One Symphony session reviews each batch. Rules live in its tools. `report` refuses a finding unless it sits on a changed line and its quoted evidence matches the source, and tells the agent why. Bugs caused by deleted code are posted on the removed line.
- With a sandbox configured, `prove` runs a test twice on fresh copies of base and the pull request. Garmrr decides the result from exit codes. A finding is marked reproduced only when the test passes on base and fails on the pull request.
- Each event gets three attempts, then Garmr comments that it gave up. If the model account is out of quota, it gives up after one. A new command allows another. SQLite keeps finished commits, the last reviewed commit per PR and answered comments. Base-only changes do not trigger review.
- Fixes that fit in the commented lines (up to 20 added lines) come as GitHub suggestions you can commit in one click. If the bug has a proof, garmrr applies the suggestion in the sandbox and reruns the test first. A suggestion that still fails is refused, and one that passes gets the Fix tested chip.
- Garmr keeps one overview comment per PR. When a review starts it says so there, above any earlier result, and the new result replaces both. It holds one line with the verdict, what the agent wrote and every open finding. Commit, coverage, model and how to settle a finding are folded under **About this review**. A new review appears only for new findings, an approval or a block. GitHub does not notify anyone about the edit, so the details name the commit it covers.
- The agent chooses the form of the review: a sentence, a table, an example, steps, questions. `src/garmrr/agent/skills/write-review/SKILL.md` tells it how to choose. `models/markdown.py` keeps the result from linking, mentioning or embedding anything.
- Each finding shows its severity as a chip from `assets/chips` and the model that found it. The Worker draws the model's chip when GitHub asks for it, so new models need no image. Without a public Worker the model shows as text.
- All wording and emoji live in `models/presentation.py`.
- Garmr checks the head again before posting. A clean report only describes the reviewed scope. Excluded-only changes are silent.

## Evaluation

`evals/` replays labeled pull requests through the reviewer and scores the findings. A handmade suite of eleven Python and TypeScript cases covers cross-file contract breaks, guarded callers, intentional changes, concurrency and clean changes. See [evals/README.md](evals/README.md) for the case format, grading and importing CR-Bench, SWE-PRBench or Symphony PRs.

```sh
python -m evals.replay --mode diff --cassettes evals/cassettes/diff --cassette-mode record --out evals/results/diff.json
python -m evals.replay --mode diff --cassettes evals/cassettes/diff --out evals/results/diff.json
python -m evals.replay --mode tools --cassettes evals/cassettes/tools --cassette-mode record --out evals/results/tools.json
python -m evals.compare evals/results/diff.json evals/results/tools.json
```

Recording needs the model key. Replay reads only the recorded responses. No recordings are committed yet, so record a baseline first. Each run prints precision, known defect recall, false positives per PR, duplicate rate, median latency and cost per dataset.

## Development

In a Python 3.12 virtual environment, from the repository root:

```sh
pip install -e '.[sprites,tracing]'
python -m unittest discover -s tests -t .
```

Tests use mocked GitHub and model responses. No keys required.
