# Contributing

garmrr is a Python package with a small Cloudflare Worker in front. You need Python 3.12 or newer, [uv](https://docs.astral.sh/uv/) and Node 22. The tests also use `rg`, `bash` and `timeout` (on macOS: `brew install ripgrep coreutils`).

## Check your work

```sh
uv sync --locked --all-extras
.venv/bin/python -m unittest -q
node --test edge/worker.test.mjs
uvx ruff check
```

Tests use fake GitHub and model responses, so they need no keys. Before you change a prompt or a tool, read [evals/README.md](evals/README.md).

## Test each part

Install the command once, then run it from the folder that holds `.env` and `app.pem`.

```sh
uv tool install '.[sprites,tracing]'
garmrr review https://github.com/owner/name/pull/7
```

That reviews the pull request in one process, with no server or queue, and prints the findings. Add `--publish` to post them, `--sandbox docker` or `--sandbox sprites` to choose where tests run, or `--model openai:gpt-5.4-mini`. The app must be installed on the repository. Do not use `--publish` while a running garmrr is reviewing the same pull request, or both may post.

| Part | Command |
| --- | --- |
| Settings | `garmrr doctor` |
| Review and harness | `garmrr review <PR link>` |
| A local diff, patches only | `garmrr review --local --base origin/main` |
| Fly Sprites | `garmrr sandbox-check` |
| Langfuse | `garmrr trace-check` |
| Worker and queue logic | `node --test edge/worker.test.mjs` |
| Edge, queue, garmrr and Sprites together | `docker compose up -d --build --wait edge garmrr`, then `garmrr send <PR link>` |

`send` signs the event GitHub would send, so it needs no tunnel and no change to the app. A commit that was already reviewed is skipped.

## Layout

| Path | What it holds |
| --- | --- |
| `src/garmrr/app.py` | Starts the server: settings check, routes, health and Sprite cleanup |
| `src/garmrr/settings.py` | Every setting from the environment and `runs.yaml` |
| `src/garmrr/api/` | `/jobs`, the one route. It checks the signature and picks the job |
| `src/garmrr/cli/` | The `garmrr` command. `local.py` runs reviews from a laptop and `checks.py` tests the setup |
| `src/garmrr/services/` | What garmrr does: decide on a review, run it, answer a thread, learn from feedback, run a job under its lease, own the sandbox |
| `src/garmrr/agent/` | The agent. `sessions.py` holds what it can be asked: `review` and `answer`. Beside it are its prompts, skills and tools, the code it can read (`codebase.py`) and the check on what it quotes (`evidence.py`) |
| `src/garmrr/adapters/` | Outside systems: GitHub, Symphony, sandboxes, the Cloudflare coordinator, tracing |
| `src/garmrr/repositories/` | Everything stored in SQLite |
| `src/garmrr/models/` | Data and rules with no I/O: diffs, comments, commands, `.garmrr.json`, verdicts, and all wording and emoji |
| `edge/` | `worker.mjs` receives webhooks and drives the Queue. `owner.mjs` leases pull requests, `health.mjs` checks garmrr and sends alerts, `chips.mjs` draws model names |
| `evals/` | Labeled cases, recorded sessions and the offline runner. Not shipped in the package |
| `tests/`, `deploy/`, `site/` | Tests, deployment helpers and the website |

[AGENTS.md](AGENTS.md) has the rules for where code goes and how files are named. `tests/test_boundaries.py` enforces them.

## Pull requests

- Use [Conventional Commits](https://www.conventionalcommits.org/), such as `fix(review): ...`. CI checks every commit.
- Say what changed, why, how and what you checked.
- garmrr reviews every pull request here. Reply to a finding if you think it is wrong.
