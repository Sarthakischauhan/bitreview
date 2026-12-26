# garmrr

## What & why

Self-hosted GitHub App that reviews pull requests using one Symphony agent in an isolated Fly Sprite sandbox and reports only bugs backed by evidence. A wrong finding costs more trust than a missed one.

Flow: GitHub -> Cloudflare Worker -> Queue -> `POST /jobs` -> one Fly Sprite per PR -> posted review (Durable Object holds the lease; hosts are stateless, GitHub is the durable record, every step must be idempotent).

Layers (one-way calls: `api` -> `services` -> `agent`, `adapters`, `repositories`; all may use `models`; enforced by `tests/test_boundaries.py`):

| Path | Responsibility |
| --- | --- |
| `src/garmrr/api/` | HTTP endpoints |
| `src/garmrr/services/` | Use cases and decisions (no HTTP, no env vars); `sandbox.py` alone owns Sprites |
| `src/garmrr/agent/` | Only `prompts/`, `profiles/`, `skills/`, `tools/`, `addons/`, and `agent.py` |
| `src/garmrr/adapters/` | External systems; all PR I/O via `adapters/github/pull_request.py`; `sandbox/guest.py` is stdlib-only |
| `src/garmrr/repositories/` | All SQL |
| `src/garmrr/models/` | Pure data, rules, parsing, wording (no I/O) |
| `src/garmrr/cli/` | `garmrr` CLI (no direct HTTP) |
| `edge/`, `evals/` | Cloudflare Worker + Durable Object; offline scoring (never imported by `garmrr`) |

## How

```sh
uv sync --locked --all-extras
.venv/bin/python -m tests.instant
.venv/bin/python -m unittest -q
node --test edge/worker.test.mjs
uvx ruff@0.14.9 check
```

- Pull request code runs only inside the Sprite sandbox; nothing it returns is trusted.
- Prompts hold job rules; profiles hold character/model/tools (repos may override profiles, never prompts).
- Limits live in `runs.yaml`; reaching one posts findings collected so far.
- Use Conventional Commits (`fix(review): ...`); CI checks every non-merge commit. Never commit `.env` or `app.pem`.

## Progressive disclosure

Read only what the task needs:
- Each layer has a `README.md` listing its files and scope—read before adding a file and keep it updated.
- `docs/product.md` (product promises), `docs/architecture.md` (event flow, sandboxes, tracing), `docs/usage.md` (commands/settings), `docs/setup.md`, `docs/render.md`.
- `CONTRIBUTING.md` (layout and targeted tests), `evals/README.md` (before changing prompts or tools).

<important if="you are opening a pull request or writing its description">
Read `.agents/skills/write-pull-requests/SKILL.md`.
</important>
