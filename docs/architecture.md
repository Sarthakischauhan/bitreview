# Operating Garmrr

## Python packages

Install `garmrr` and import `review` and `answer` from `garmrr.agent`. The service, the CLI and the evaluations all call these two functions directly.

`services` holds the use cases. They reach GitHub, Symphony, sandboxes and Cloudflare through `adapters`, and SQLite through `repositories`. The agent never imports the GitHub adapter, so it cannot reach GitHub credentials.

The [package map](../README.md#folder-structure) describes each directory. Garmrr installs Symphony as a dependency. All GitHub integration and review policy live in this repository.

## Event lifecycle

This is the path without Cloudflare. The [hosted path](render.md) replaces steps 1 and 2 with a Cloudflare Queue and a Durable Object lease.

1. GitHub calls `/webhook`. garmrr checks the signature and commits the delivery ID and job to SQLite before returning 202.
2. Two consumers run by default. Pending work coalesces by installation, repository, PR and kind. Only one job per PR runs at a time. A new push during a run can queue a follow-up. A 90-second lease renews every 30 seconds. Expired jobs are reclaimed, with three attempts per job.
3. The GitHub worker reads policy from the base branch, preferring `.garmrr.json` and falling back to `.bitreview.json`. It accepts legacy `/bitreview` commands and recognizes earlier bot review markers. It prepares pinned snapshots when `REPO_TOOLS=true`.
4. The agent reviews each batch in one loop. It reads any file in base or head, tests ideas with `prove` when a sandbox is configured, and calls `report` for each bug. `report` checks the changed line, the quoted evidence, the proof id and earlier comments. A refusal goes back to the agent, which can correct it. Refusals are stored in the run report.
5. The worker filters exact repeats, ranks high severity first and publishes every eligible finding across batches. It checks the head between batches and again before publication. A running model call can finish after a push. GitHub writes and SQLite commits are separate, so the bot checks for an existing review marker on retry.

## Commands

Run `uv sync --locked --all-extras` and activate the environment. See [Setup](../SETUP.md) for the local launcher.

| Command | Effect |
| --- | --- |
| `garmrr init` | Create a private .env without overwriting an existing file |
| `garmrr doctor` | Check local configuration, key signing and database access offline |
| `garmrr dev [--real]` | Launch the demo or real webhook flow from a checkout |
| `garmrr review <PR link>` | Review a pull request now, in this process. Dry run unless `--publish` |
| `garmrr send <PR link>` | Send a signed event to a local edge, as GitHub would |
| `garmrr trace-check` | Send a test trace to Langfuse |
| `garmrr review --local --base main` | Send tracked changes relative to main for a patch review without GitHub writes |
| `garmrr review --repo owner/name --pr 42` | Queue a review with one numeric INSTALLATION_ID for a running `garmrr serve` |
| `garmrr sandbox-check` | Try clone, network block and checkpoint restore on real Fly Sprites |
| `garmrr logs --follow` | Stream completed run summaries |
| `garmrr replay RUN_ID` | Inspect a stored report, including sessions and refused findings, without rerunning a model |
| `garmrr eval --help` | Replay labeled cases from a checkout |
| `garmrr serve` | Start garmrr on port 8080 |

`garmrr serve` reads process environment variables. With `COORDINATOR_URL` it serves only `/jobs`, for the Cloudflare Queue. Without it, it serves only `/webhook` and runs jobs from SQLite. Keep the SQLite WAL database on a single persistent host. Back up the database using SQLite backup tools. Monitor disk growth and archive old runs, deliveries and jobs as needed. There is no automatic journal retention.

## Symphony and data boundaries

- Add the `sprites` extra for Fly Sprites and `tracing` for Langfuse. The local launcher includes all extras.
- Use `REVIEW_MODEL_REVIEW` and `REVIEW_MODEL_ANSWER` to override `REVIEW_MODEL`. Model caching depends on the provider.
- Set `SESSION_DIR` to a private directory, such as `.garmrr/sessions` locally or `/data/sessions` in Compose. Symphony’s persistence addon writes new `*.checkpoints.jsonl` files through Garmrr’s store. Existing coding agent journals remain separate. Checkpoints can contain source, tool results and model output. Each stage gets a fresh session. Job recovery restarts the review.
- `EXECUTION_BACKEND` decides where the agent may run code. `snapshot` (default) reads files only and has no `prove` tool. `docker` runs proofs in a disposable local container with no network. `sprites` gives each pull request one Fly Sprite. `services/sandbox.py` owns the Sprite and the pull request service hands it to the agent. `adapters/sandbox/` only wraps Docker and Fly calls.
- Each of the four runs behind a proof has 20 seconds by default. Missing dependencies can make a proof inconclusive. Exclusions remove files from the sandbox, but repository contents can still contain secrets.
- For optional Langfuse Cloud tracing set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and the HTTPS `LANGFUSE_BASE_URL` for the project region. Each pull request is one trace, with an observation for every batch, session, model turn and tool call. They include IDs, model, timings, token counts and status, and are sent as they finish, so a stuck review shows its progress. Input and output stay empty unless you set `LANGFUSE_CAPTURE_CONTENT=true`, which sends prompts, code, tool calls and findings with recognizable credentials masked. Exception messages are never sent. The server log also gets one line per turn and tool call, without content. Check project quotas before enabling tracing on every PR.

## Verification

Run `python -m unittest -q`, `./local.sh` and `uv build`. CI also builds the Docker image and waits for `/readyz`. A replay of the recorded Terra output for Symphony PR 270 retained five seeded findings through verification and ranking, compared with the earlier three-finding cap. This used reconstructed anchors and recorded responses. It measures filtering only. The private trace is excluded from the repository.
