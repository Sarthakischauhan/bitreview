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

## Instant E2E and regression check

Run the full-stack end-to-end, regression, architecture boundary, and Cloudflare Worker checks in one command (no API keys or network required):

```sh
.venv/bin/python -m tests.instant
```

## Layout

| Path | What it holds |
| --- | --- |
| `src/garmrr/app.py` | Starts the server: settings check, routes, health and Sprite cleanup |
| `src/garmrr/settings.py` | Every setting from the environment and `runs.yaml` |
| [`src/garmrr/api/`](src/garmrr/api/README.md) | The one route, `/jobs` |
| [`src/garmrr/cli/`](src/garmrr/cli/README.md) | The `garmrr` command |
| [`src/garmrr/services/`](src/garmrr/services/README.md) | What garmrr does: decide on a review, run it, post it, answer replies |
| [`src/garmrr/agent/`](src/garmrr/agent/README.md) | The agent: prompts, profiles, skills, tools, addons and the file that runs them |
| [`src/garmrr/adapters/`](src/garmrr/adapters/README.md) | Outside systems: GitHub, sandboxes, Cloudflare, Langfuse |
| [`src/garmrr/repositories/`](src/garmrr/repositories/README.md) | Everything stored in SQLite |
| [`src/garmrr/models/`](src/garmrr/models/README.md) | Data and rules with no I/O, and all wording |
| `edge/` | `worker.mjs` receives webhooks and drives the Queue. `owner.mjs` leases pull requests, `health.mjs` checks garmrr and sends alerts, `chips.mjs` draws model names |
| `evals/` | Labeled cases, recorded sessions and the offline runner. Not shipped in the package |
| `tests/`, `deploy/`, `site/` | Tests, deployment helpers and the website |

[AGENTS.md](AGENTS.md) has the rules for where code goes and how files are named. `tests/test_boundaries.py` enforces them.

## Pull requests

- Use [Conventional Commits](https://www.conventionalcommits.org/), such as `fix(review): ...`. CI checks every commit.
- Say what changed, why, how and what you checked.
- Contributions are under the [MIT license](LICENSE).
- garmrr reviews every pull request here. Reply to a finding if you think it is wrong.
