<p align="center"><img src="assets/garmrr-256.png" width="128" alt="Garmr, a white pixel wolf-dog on purple"></p>

# Garmr

## Folder structure

| Path | Responsibility |
| --- | --- |
| `edge/` | Cloudflare Worker and local workerd launcher |
| `src/garmrr/harness/` | Review and answer entry points, investigation, verification and Symphony sessions |
| `src/garmrr/harness/prompts/` | Stage instructions and inline review guidance |
| `src/garmrr/harness/skills/` | Trusted review skills loaded by focus |
| `src/garmrr/harness/tools/` | Read-only repository tools and the optional verification shell addon |
| `src/garmrr/service/` | Signed webhook, private core_server reviewer, run tracking and cancellation |
| `src/garmrr/client/github/` | GitHub App tokens, snapshots, feedback and threads |
| `src/garmrr/client/sandbox/` | Docker, Fly Sprites, E2B and expiry cleanup |
| `src/garmrr/client/reviewer.py` | HTTP or in-process ASGI transport to the reviewer |
| `src/garmrr/jobs/` | SQLite queue, hosted PR leases, retries, incremental reviews and publishing |
| `src/garmrr/review/` | Shared payloads, diff validation, output sanitizing and ranking |
| `src/garmrr/storage/` and `observability/` | Run history and opt-in Langfuse traces |
| `src/garmrr/eval/` and `eval/` | Offline runner and labeled cases |
| `tests/` and `deploy/` | Regression checks and process supervision |

Garmr reviews GitHub PRs using [Symphony](https://github.com/Sarthakischauhan/symphony). It posts COMMENT reviews with all eligible findings, highest severity first. It never approves, requests changes or merges.

Run `./local.sh` with Python 3.12+, uv and npm for a signed demo without keys. Follow [Setup](SETUP.md) for your GitHub App. See [Architecture](docs/architecture.md) for the CLI, operating limits and data flow.

Choose a provider, model and reasoning effort globally or per stage in [runs.yaml](src/garmrr/runs.yaml). See [local setup and examples](SETUP.md).

## Hosted trial

[Deploy on Render Free with a Cloudflare Worker, Queue and Fly Sprites](docs/render.md). One Render process runs the signed job receiver and Symphony. A Durable Object coordinates each PR. Fly runs all seven repository tools for each hosted batch and Bash in a second Sprite. The direct webhook path below remains available for local and always-on deployments.

## How it works

```mermaid
flowchart TD
    GH[GitHub] --> Edge[Cloudflare Worker]
    Edge --> API[Webhook receiver]
    API --> Queue[(SQLite)]
    Queue --> W[GitHub worker]
    W --> A[Private Symphony service]
    A --> S[Read-only snapshots]
    A --> E[Optional E2B verifier]
    A --> W
    W --> GH
```

## Use it

Open a PR or push a commit. Garmr runs on GitHub webhooks for every repository of every app installation. A PR that is opened, reopened, marked ready for review or gets new commits is reviewed, as is a `/garmrr` command or a reply to a Garmr comment. Every delivery must carry a valid `X-Hub-Signature-256` signature. Drafts wait until they are ready. Control it with a top-level PR comment containing only a command. GitHub must report the commenter as OWNER, MEMBER or COLLABORATOR. Events for a PR that arrive while it is already queued coalesce.

- `/garmrr` or `/garmrr review` reviews now. On an already reviewed commit it reviews the whole PR again.
- `/garmrr full` reviews the whole PR diff now.
- `/garmrr pause` and `/garmrr resume` turn automatic reviews off and on for that PR. The latest one wins. Review commands still work while paused.
- `/garmrr help` gets one reply listing the commands when PUBLISH=true.

After the first review, new commits are reviewed incrementally: only PR files touched since the last reviewed commit are sent, and the coverage line says `incremental since <sha>`. A force-push or a failed comparison falls back to the whole PR. Garmr does not repeat an identical inline comment on the same line.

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
  "min_severity": "medium"
}
```

Set automatic to false for command-only reviews. Exclusions use case-sensitive Python fnmatch patterns against repository-relative paths. A star also matches slashes. Configuration is limited to 12 KB. A malformed policy stops the review.

- path_rules adds up to 30 rule sets that apply only to batches containing a matching file.
- guidance lists up to ten base-branch files sent as review criteria, 8,000 characters in total. Missing files are skipped. It defaults to AGENTS.md and CLAUDE.md. Use an empty list to disable it.
- min_severity set to high drops medium findings after verification.
- Existing `max_comments` settings are ignored. Reviews have no finding count limit.

## Learning

Before each review Garmr reads feedback on its own inline comments in that PR. A 👎 or 😕 reaction from anyone but the bot marks a finding rejected. A 👍, ❤️ or 🎉 marks it accepted. A reply from an OWNER, MEMBER or COLLABORATOR saying "not an issue", "false positive", "won't fix" or "ignore" also rejects it. Rejection wins. The 15 most recent rejected findings for the repository go to the model so it stops repeating them. The worker logs accepted and rejected totals per repository with each review. Feedback errors never block a review.

## Repository tools

Set `REPO_TOOLS=true` to let the reviewer look beyond the patch. For each review the worker downloads the base and head commits as tarballs into the `snapshots` volume, plus recent commit history for up to ten changed files. The agent mounts that volume read-only and never sees GitHub credentials.

The model can call `read_file`, `search_code`, `find_references`, `find_callers`, `read_base_version`, `git_history` and `find_related_tests`. Every result is a bounded excerpt prefixed with `path@head:LINE` or `path@base:LINE`, and every call is logged with the paths it touched.

- Paths stay inside the snapshot: absolute paths, `..` and symlinks are refused, and the tarball extraction skips links, devices, traversing names and files over 1 MB.
- Files matching `exclude` are never extracted and are invisible to every tool, including search results. Binary files are skipped.
- Each repository tool response defaults to 32,000 bytes. Snapshots are capped at 20,000 files and 300 MB. The worker retains up to 30 snapshots per repository.
- If a snapshot cannot be prepared, the review falls back to patch-only and the coverage line says `repository tools unavailable`.

## Run it

Follow [SETUP.md](SETUP.md): register the GitHub App, add a model key, then deploy to Fly.io with one command or run `docker compose up` behind a tunnel. Start with `PUBLISH=false` and switch to `true` once the logs look right.

**Data and cost**. Dry runs suppress GitHub writes but still send titles, descriptions, patches, rules, guidance files and nearby base code to the model provider. Check data policies before installation. External contributors can trigger model charges by opening and updating PRs. Monitor spending. The worker holds the GitHub key. Only the agent receives the model key. Keep the unauthenticated agent endpoint on the private Compose network.

## Run configuration

[Three-hour deployment checklist](docs/tonight.md) · [Operator YAML](src/garmrr/runs.yaml)

Set `GARMRR_RUN_CONFIG` to a trusted YAML file for both processes or edit the bundled file before building. Restart to apply. A PR cannot supply this policy. The default leaves turns, tokens, calls, total repository output, stage runtime and agent response time uncapped. Provider costs can accumulate until a run ends or you cancel it.

## Review limits

- The worker targets 42,000 patch characters per batch. A larger patch gets a separate batch. Missing patches are skipped. Model context limits still apply.
- A separate Symphony session challenges candidates using the configured verification model. Findings must point to proposed added lines. The default is read-only. Optional E2B commands run only during verification.
- SQLite tracks completed heads and limits each queue job to three attempts. A new command allows another attempt. SQLite also stores the last reviewed commit per PR and answered help comments. Base-only changes do not trigger review.
- Small, certain fixes come as GitHub suggestion blocks you can commit in one click, on one added line or a run of up to 20.
- The worker checks the head again before posting. A clean report only describes the reviewed scope. Excluded-only changes are silent.

## Evaluation

`eval/` replays labeled pull requests through the reviewer and scores the findings. A handmade suite of eleven Python and TypeScript cases covers cross-file contract breaks, guarded callers, intentional changes, concurrency and clean changes. See [eval/README.md](eval/README.md) for the case format, grading and importing CR-Bench, SWE-PRBench or Symphony PRs.

```sh
python -m garmrr.eval.replay --mode diff --cassettes eval/cassettes/diff --cassette-mode record --out eval/results/diff.json
python -m garmrr.eval.replay --mode diff --cassettes eval/cassettes/diff --out eval/results/diff.json
python -m garmrr.eval.replay --mode tools --cassettes eval/cassettes/tools --cassette-mode record --out eval/results/tools.json
python -m garmrr.eval.compare eval/results/diff.json eval/results/tools.json
```

Recording needs the model key. Replay reads only the recorded responses, so CI needs no keys. Each run prints precision, known defect recall, false positives per PR, duplicate rate, median latency and cost per dataset.

## Development

In a Python 3.12 virtual environment, from the repository root:

```sh
pip install -e '.[agent,worker]'
python -m unittest discover -s tests -t .
```

Tests use mocked GitHub and model responses. No keys required.
