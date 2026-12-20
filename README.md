# Bitreview

Self-hosted GitHub PR reviews powered by [Symphony Harness](https://github.com/Sarthakischauhan/symphony). The GitHub worker calls a private Symphony service. Each review describes the change, reports coverage and places severity-ranked comments on added lines, up to five by default. It never approves, requests changes, merges or executes PR code.

See the [review roadmap](PLAN.md) for planned features, evaluation criteria and the next two pull requests.

## Local webhook demo

On macOS or Linux with npm and uv installed, run `./local.sh` from the repository root. The first run downloads workerd and Python dependencies. No Docker, cloud account, app credentials or API keys are required for the demo.

The command starts the Worker on 127.0.0.1:8787, the Python webhook backend on port 8080 and the reviewer on port 8000. It sends a tampered request and a signed sample PR, checks the captured GitHub COMMENT payload, then shuts down. GitHub and the model are simulated. All three HTTP services are real.

## Receive real GitHub events locally

1. Follow steps 1 and 2 in [SETUP.md](SETUP.md). Copy .env.example to .env and set APP_ID, BOT_LOGIN, WEBHOOK_SECRET and the matching model key. Use a random webhook secret of at least 20 characters. Save the private key as app.pem. Start with PUBLISH=false.
2. Run `./local.sh --real`. Keep it running. This starts all three processes without Docker. Only use this on a trusted machine. These processes share a local user account.
3. Separately run `cloudflared tunnel --url http://127.0.0.1:8787`. Use the generated HTTPS URL with /webhook appended as the GitHub App webhook URL. Choose JSON. Expose only port 8787.
4. Open a non-draft PR in an installed repository. Expect a queued log line and a review count. Dry runs use the model and can incur charges. To post reviews set PUBLISH=true, restart and request a review with `/bitreview`.

The Worker checks the signature and forwards the original signed event. The backend validates it again, fetches the current PR and publishes against the reviewed SHA. HTTP 202 acknowledges the in-memory queue. Redeliver interrupted events after a restart. SQLite tracks completed reviews. Stop with Ctrl+C.

## How it works

```mermaid
flowchart LR
    GH[GitHub] -- "signed webhook" --> W["Worker<br/>queue, config, snapshots"]
    W -- "POST /review" --> A["Agent<br/>plan, investigate, verify"]
    A -- "read-only tools" --> S[("Base and head snapshots")]
    A --> L[(Model)]
    W -- "COMMENT review" --> GH
```

The worker holds the GitHub key and the agent holds the model key. See [architecture](docs/architecture.md) for the event sequence, the agent loop, the tools and the package boundaries.

## Use it

Open a PR or push a commit. Bitreview runs on GitHub webhooks for every repository of every app installation. A PR that is opened, reopened, marked ready for review or gets new commits is reviewed, as is a `/bitreview` command or a reply to a Bitreview comment. Every delivery must carry a valid `X-Hub-Signature-256` signature. Drafts wait until they are ready. Control it with a top-level PR comment containing only a command. GitHub must report the commenter as OWNER, MEMBER or COLLABORATOR. Events for a PR that arrive while it is already queued coalesce.

- `/bitreview` or `/bitreview review` reviews now. On an already reviewed commit it reviews the whole PR again.
- `/bitreview full` reviews the whole PR diff now.
- `/bitreview pause` and `/bitreview resume` turn automatic reviews off and on for that PR. The latest one wins. Review commands still work while paused.
- `/bitreview help` gets one reply listing the commands when PUBLISH=true.

After the first review, new commits are reviewed incrementally: only PR files touched since the last reviewed commit are sent, and the coverage line says `incremental since <sha>`. A force-push or a failed comparison falls back to the whole PR. Bitreview does not repeat an identical inline comment on the same line.

**Ask questions** — Reply to any Bitreview review comment to ask about it. The reviewer answers in the same thread, using the comment, the thread, the diff hunk and the PR title, and says plainly when its comment was wrong. Only OWNER, MEMBER or COLLABORATOR replies on open, non-draft PRs are answered, each reply once and at most three per PR per event. Replies that are only "not an issue", "false positive", "won't fix" or "ignore" get no answer. Answers with links, mentions or HTML are replaced by a fixed notice. Dry runs skip posting.

Configure each repository with an optional `.bitreview.json` on its base branch.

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
  "max_comments": 5
}
```

Set automatic to false for command-only reviews. Exclusions use case-sensitive Python fnmatch patterns against repository-relative paths. A star also matches slashes. Configuration is limited to 12 KB. A malformed policy stops the review.

- path_rules adds up to 30 rule sets that apply only to batches containing a matching file.
- guidance lists up to ten base-branch files sent as review criteria, 8,000 characters in total. Missing files are skipped. It defaults to AGENTS.md and CLAUDE.md. Use an empty list to disable it.
- min_severity set to high drops medium findings after verification.
- max_comments limits comments per review from 1 to 10.

## Learning

Before each review Bitreview reads feedback on its own inline comments in that PR. A 👎 or 😕 reaction from anyone but the bot marks a finding rejected. A 👍, ❤️ or 🎉 marks it accepted. A reply from an OWNER, MEMBER or COLLABORATOR saying "not an issue", "false positive", "won't fix" or "ignore" also rejects it. Rejection wins. The 15 most recent rejected findings for the repository go to the model so it stops repeating them. The worker logs accepted and rejected totals per repository with each review. Feedback errors never block a review.

## Repository tools

Set `REPO_TOOLS=true` to let the reviewer look beyond the patch. For each review the worker downloads the base and head commits as tarballs into the `snapshots` volume, plus recent commit history for up to ten changed files. The agent mounts that volume read-only and never sees GitHub credentials.

The model can call `read_file`, `search_code`, `find_references`, `find_callers`, `read_base_version`, `git_history` and `find_related_tests`. Every result is a bounded excerpt prefixed with `path@head:LINE` or `path@base:LINE`, and every call is logged with the paths it touched.

- Paths stay inside the snapshot: absolute paths, `..` and symlinks are refused, and the tarball extraction skips links, devices, traversing names and files over 1 MB.
- Files matching `exclude` are never extracted and are invisible to every tool, including search results. Binary files are skipped.
- By default a tool set allows 40 calls and 120,000 bytes of output, then answers that the budget is exhausted. Snapshots are capped at 20,000 files and 300 MB, and the worker keeps the 30 most recent per repository.
- If a snapshot cannot be prepared, the review falls back to patch-only and the coverage line says `repository tools unavailable`.

## Run it

Follow [SETUP.md](SETUP.md): register the GitHub App, add a model key, then deploy to Fly.io with one command or run `docker compose up` behind a tunnel. Start with `PUBLISH=false` and switch to `true` once the logs look right.

**Data and cost** — Dry runs suppress GitHub writes but still send titles, descriptions, patches, rules, guidance files and nearby base code to the model provider. Check data policies before installation. External contributors can trigger model charges by opening and updating PRs. Monitor spending. The worker holds the GitHub key. Only the agent receives the model key. Keep the unauthenticated agent endpoint on the private Compose network.

## Review limits

- Each batch includes up to 42,000 patch characters and nearby base code around the first hunk of up to five files. Missing and oversized patches are skipped. At most four batches run per review.
- A separate Symphony session challenges candidates using the same model. Findings must point to proposed added lines. This is model verification without test execution or full repository indexing.
- SQLite tracks completed heads and limits review attempts to three per head, mode and command. A new command allows another attempt. SQLite also stores the last reviewed commit per PR and answered help comments. Base-only changes do not trigger review.
- Small, certain fixes come as GitHub suggestion blocks you can commit in one click, on one added line or a run of up to 20.
- The worker checks the head again before posting. A clean report only describes the reviewed scope. Excluded-only changes are silent.

## Evaluation

`eval/` replays labeled pull requests through the reviewer and scores the findings. A handmade suite of eleven Python and TypeScript cases covers cross-file contract breaks, guarded callers, intentional changes, concurrency and clean changes. See [eval/README.md](eval/README.md) for the case format, grading and importing CR-Bench, SWE-PRBench or Symphony PRs.

```sh
python -m bitreview.eval.replay --mode diff --cassettes eval/cassettes/diff --cassette-mode record --out eval/results/diff.json
python -m bitreview.eval.replay --mode diff --cassettes eval/cassettes/diff --out eval/results/diff.json
python -m bitreview.eval.replay --mode tools --cassettes eval/cassettes/tools --cassette-mode record --out eval/results/tools.json
python -m bitreview.eval.compare eval/results/diff.json eval/results/tools.json
```

Recording needs the model key. Replay reads only the recorded responses, so CI needs no keys. Each run prints precision, known defect recall, false positives per PR, duplicate rate, median latency and cost per dataset.

## Development

In a Python 3.12 virtual environment, from the repository root:

```sh
pip install -e '.[agent,worker]'
python -m unittest discover -s tests -t .
```

Tests use mocked GitHub and model responses. No keys required.
