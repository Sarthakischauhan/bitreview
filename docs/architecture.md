# Operating Garmrr

## Python packages

Install `garmrr[harness]` for direct use from Python. Import `review` and `answer` from `garmrr.harness`. The private HTTP service uses the existing `agent` extra and supplies a request-scoped runner for Symphony stage tracking and cancellation. The CLI and evaluations call the same harness without starting a server.

The job pipeline uses `client.github` to prepare snapshots and publish comments. It calls the reviewer through `client.reviewer`. The harness can read prepared snapshots and request a shell from `client.sandbox`. GitHub authentication stays outside the harness.


The [package map](../README.md#folder-structure) describes each directory. Garmrr installs Symphony as a dependency. All GitHub integration and review policy live in this repository.

## Event lifecycle

1. The optional edge Worker verifies the signature and forwards the original body. The backend checks it again and commits the delivery ID and job to SQLite before returning 202.
2. Two consumers run by default. Pending work coalesces by installation, repository, PR and kind. Only one job per PR runs at a time. A new push during a run can queue a follow-up. A 90-second lease renews every 30 seconds. Expired jobs are reclaimed, with three attempts per job.
3. The GitHub worker reads policy from the base branch, preferring `.garmrr.json` and falling back to `.bitreview.json`. It accepts legacy `/bitreview` commands and recognizes earlier bot review markers. It prepares pinned snapshots when `REPO_TOOLS=true`.
4. The agent plans risks and groups them by focus. Set `REVIEW_SPECIALISTS` to a positive integer. Each group receives its own read budget. The verifier challenges the combined candidates, including possible repeats at the same path and line. Patch-only reviews use two passes when there are candidates.
5. The worker filters exact repeats, ranks high severity first and publishes every eligible finding across batches. It checks the head between batches and again before publication. A running model call can finish after a push. GitHub writes and SQLite commits are separate, so the bot checks for an existing review marker on retry.

## Commands

Run `uv sync --locked --all-extras` and activate the environment. See [Setup](../SETUP.md) for the local launcher.

| Command | Effect |
| --- | --- |
| `garmrr init` | Create a private .env without overwriting an existing file |
| `garmrr doctor` | Check local configuration, key signing and database access offline |
| `garmrr dev [--real]` | Launch the demo or real webhook flow from a checkout |
| `garmrr review --local --base main` | Send tracked changes relative to main for a patch review without GitHub writes |
| `garmrr review --repo owner/name --pr 42` | Queue a review with one numeric INSTALLATION_ID for a running worker |
| `garmrr logs --follow` | Stream completed run summaries |
| `garmrr replay RUN_ID` | Inspect a stored report, including stages and suppression reasons, without rerunning a model |
| `garmrr eval --help` | Replay labeled cases with the separate evaluation runner |
| `garmrr serve` | Start webhook ingress on port 8080 with embedded workers |
| `garmrr worker` | Run separate consumers with the same STATE_DB and snapshot directory |
| `garmrr agent` | Start the private review service on port 8000 |

Service commands read process environment variables. For separate consumers set `EMBEDDED_WORKER=false` on ingress. For standalone local services set `AGENT_URL=http://127.0.0.1:8000` on the worker. Compose configures container networking. Keep the SQLite WAL database on a single persistent host. Back up the database using SQLite backup tools. Monitor disk growth and archive old runs, deliveries and jobs as needed. There is no automatic journal retention.

## Symphony Core Server

The private agent uses `core_server.create_app` on port 8000. Garmrr submits each live review stage and thread answer to the shared Symphony RunManager. Each stage supplies its own tools, model, prompt, limits and addons. Generic `POST /runs` submissions are disabled. The CLI and offline evaluations can still run directly.

The agent prints a run ID at stage start. Completed review reports also list stage IDs. For diagnostics set `GARMRR_RUN_TOKEN` to a random secret on the agent and use the same value in your terminal. Keep port 8000 private. This token protects run controls only. Review and answer requests still rely on the private network.

```sh
curl -H "Authorization: Bearer $GARMRR_RUN_TOKEN" "http://127.0.0.1:8000/runs/$RUN_ID"
curl -N -H "Authorization: Bearer $GARMRR_RUN_TOKEN" "http://127.0.0.1:8000/runs/$RUN_ID/events?after=0"
curl -X POST -H "Authorization: Bearer $GARMRR_RUN_TOKEN" "http://127.0.0.1:8000/runs/$RUN_ID/cancel"
```

With no token, run status, events and cancellation are unavailable. Event streams can include source and model output. By default each process keeps the last 16 finished runs in memory, with eight active and no default queue cap. Use one agent process per endpoint. Cancellation stops the current review without posting or automatically retrying it. Subsequent webhook deliveries can start a new review. SQLite job recovery and optional checkpoint journals remain separate.

## Symphony and data boundaries

- Install the `worker` extra for GitHub and `agent` for the reviewer. The agent includes skills and checkpoint journals. Add `sandbox` for E2B and `tracing` for Langfuse. The local launcher includes all extras.
- With `REVIEW_SKILLS=true`, Garmrr registers a Symphony harness addon that loads only packaged API, concurrency and regression skills. The selected instructions precede PR data. Use `REVIEW_MODEL_PLAN`, `REVIEW_MODEL_INVESTIGATE` and `REVIEW_MODEL_VERIFY` to override `REVIEW_MODEL`. Model caching depends on the provider.
- Set `SESSION_DIR` to a private directory, such as `.garmrr/sessions` locally or `/sessions` in Compose. Symphony’s persistence addon writes new `*.checkpoints.jsonl` files through Garmrr’s store. Existing coding agent journals remain separate. Checkpoints can contain source, tool results and model output. Each stage gets a fresh session. Job recovery restarts the review.
- Default verification reads snapshots only. Set `EXECUTION_BACKEND=e2b`, `E2B_API_KEY` and `REPO_TOOLS=true` to permit verifier commands. The first command uploads visible base and head files to E2B, capped at 100 MB combined. No GitHub token or model key is provisioned. Repository contents can still contain secrets. Use exclusions and obtain permission to send code to E2B. Public traffic and internet access are disabled. Commands default to eight seconds each, with a 120-second sandbox lifetime and cleanup on exit. Missing dependencies can make a reproduction inconclusive.
- For optional Langfuse Cloud tracing set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and the HTTPS `LANGFUSE_BASE_URL` for the project region. Review and stage spans include IDs, model, timings, token counts and tool counts. Prompts, responses, tool arguments and exception messages stay out of those spans. Check project quotas before enabling tracing on every PR.

## Verification

Run `python -m unittest -q`, `./local.sh` and `uv build`. CI also builds the worker, agent and combined Docker targets. A replay of the recorded Terra output for Symphony PR 270 retained five seeded findings through verification and ranking, compared with the earlier three-finding cap. This used reconstructed anchors and recorded responses. It measures filtering only. The private trace is excluded from the repository.
