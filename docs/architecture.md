# Operating Garmrr

## Python packages

Install `garmrr` and import `review` and `answer` from `garmrr.agent`. The service, the CLI and the evaluations all call these two functions directly.

`services` holds the use cases. They reach GitHub, Symphony, sandboxes and Cloudflare through `adapters`, and SQLite through `repositories`. The agent never imports the GitHub adapter, so it cannot reach GitHub credentials.

The [package map](../README.md#folder-structure) describes each directory. Garmrr installs Symphony as a dependency. All GitHub integration and review policy live in this repository.

## Event lifecycle

1. GitHub calls the Cloudflare Worker, which checks the signature and puts the event on a Queue. The Queue delivers it to `/jobs` on garmrr with a second signature.
2. garmrr claims a 90-second lease for the pull request from a Durable Object and renews it while it works. Only one job per PR runs at a time. A job gets three attempts, or one if the model account is out of quota. Then garmrr says so in a comment on the pull request. See [failure behavior](render.md#failure-behavior-and-limits).
3. The pull request service reads policy from the base branch, preferring `.garmrr.json` and falling back to `.bitreview.json`. It accepts legacy `/bitreview` commands and recognizes earlier bot review markers. It prepares pinned snapshots when `REPO_TOOLS=true`.
4. The agent reviews each batch in one loop. It reads any file in base or head, tests ideas with `prove` when a sandbox is configured, and calls `report` for each bug. `report` checks the changed line, the quoted evidence, the proof id and earlier comments. A refusal goes back to the agent, which can correct it. Refusals are stored in the run report.
5. The worker filters exact repeats, ranks high severity first and publishes every eligible finding across batches. It checks the head between batches and again before publication. A running model call can finish after a push. GitHub writes and SQLite commits are separate, so the bot checks for an existing review marker on retry.

## Commands

Run `uv sync --locked --all-extras` and activate the environment.

| Command | Effect |
| --- | --- |
| `garmrr init` | Create a private .env without overwriting an existing file |
| `garmrr doctor` | Check local configuration and key signing offline |
| `garmrr review <PR link>` | Review a pull request now, in this process. Dry run unless `--publish` |
| `garmrr send <PR link>` | Send a signed event to a local edge, as GitHub would |
| `garmrr trace-check` | Send a test trace to Langfuse |
| `garmrr review --local --base main` | Send tracked changes relative to main for a patch review without GitHub writes |
| `garmrr sandbox-check` | Try clone, network block and checkpoint restore on real Fly Sprites |
| `garmrr replay RUN_ID` | Inspect a stored report, including sessions and refused findings, without rerunning a model |
| `garmrr eval --help` | Replay labeled cases from a checkout |
| `garmrr serve` | Start garmrr on port 8080 |

`garmrr serve` reads process environment variables and serves only `/jobs` and `/readyz`. SQLite holds review history, which GitHub can rebuild if the disk is lost. Run reports and learned rejections cannot be rebuilt, so keep the volume if you want them.

## Symphony and data boundaries

- Add the `sprites` extra for Fly Sprites and `tracing` for Langfuse. The Docker image includes both.
- Use `REVIEW_MODEL_REVIEW` and `REVIEW_MODEL_ANSWER` to override `REVIEW_MODEL`. Model caching depends on the provider.
- Set `SESSION_DIR` to a private directory, such as `.garmrr/sessions` locally or `/data/sessions` in Compose. Symphony’s persistence addon writes new `*.checkpoints.jsonl` files through Garmrr’s store. Existing coding agent journals remain separate. Checkpoints can contain source, tool results and model output. Each stage gets a fresh session. Job recovery restarts the review.
- `EXECUTION_BACKEND` decides where the agent may run code. `snapshot` (default) reads files only and has no `prove` tool. `docker` runs proofs in a disposable local container with no network. `sprites` gives each pull request one Fly Sprite. `services/sandbox.py` owns the Sprite and the pull request service hands it to the agent. `adapters/sandbox/` only wraps Docker and Fly calls.
- Each of the four runs behind a proof has 20 seconds by default. Missing dependencies can make a proof inconclusive. Exclusions remove files from the sandbox, but repository contents can still contain secrets.
- For optional Langfuse Cloud tracing set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and the HTTPS `LANGFUSE_BASE_URL` for the project region. Each pull request is one trace, with an observation for every batch, session, model turn and tool call. Each reply in a thread is its own trace in the same session. Every observation carries the trace name, the pull request as session, its author as user and the tags `dry_run` or `published` and `repo:owner/name`. Runs without a pull request are tagged `debug`. They include IDs, model, timings, token counts and status, and are sent as they finish, so a stuck review shows its progress. Input and output stay empty unless you set `LANGFUSE_CAPTURE_CONTENT=true`, which sends prompts, code, tool calls, findings and exception text with recognizable credentials masked. Without it, session and user are hashes and the repository tag is left out. On SIGTERM garmrr cancels running reviews and sends their traces before it exits. A process that is killed outright still loses its unfinished observations. The server log also gets one line per turn and tool call, without content. Check project quotas before enabling tracing on every PR.

## Verification

See [AGENTS.md](../AGENTS.md) for the commands. CI also builds both Docker images and sends a signed event through the running Compose setup. A replay of the recorded Terra output for Symphony PR 270 retained five seeded findings through verification and ranking, compared with the earlier three-finding cap. This used reconstructed anchors and recorded responses. It measures filtering only. The private trace is excluded from the repository.
