# garmrr

garmrr is a self-hosted GitHub App that reviews pull requests. One Symphony agent reads the change,
tests its ideas in a sandbox and reports bugs it can back up. A wrong finding costs more trust than a missed one.

## How it runs

GitHub → Cloudflare Worker → Queue → `POST /jobs` on garmrr → one Fly Sprite per pull request → posted review.
A Durable Object holds the lease, so one process works on a pull request at a time.
Hosts restart and lose their disk. GitHub is the durable record, and every step must be safe to run twice.

## Where code goes

Calls go one way: `api` → `services` → `agent`, `adapters`, `repositories`. Everyone may use `models`.

- `services/`: use cases. They decide. No HTTP calls and no environment variables here.
- `adapters/`: one module per outside system. No decisions, no eval code.
  All reads and writes on a pull request go through `adapters/github/pull_request.py`.
- `settings.py`: every setting from the environment and `runs.yaml`. Only adapters read their own credentials.
- `repositories/`: all SQL.
- `models/`: data, rules, parsing and wording. No I/O.
- `agent/`: the prompt, its skills and its tools. It never sees GitHub or its credentials.
- `edge/`: the Worker and Durable Object. `evals/`: offline scoring, never imported by the package.

`tests/test_boundaries.py` enforces this. If it fails, move the code instead of loosening the test.

## Rules

- The agent runs in one loop. Put a limit or check inside a tool, not in steps around model calls.
- `services/sandbox.py` alone owns Sprites. The Sprite clones the repository itself.
- Pull request code runs only in the sandbox and nothing it returns is trusted.
- Limits live in `runs.yaml`. Reaching one posts what was found so far.
- `agent/tools/files.py` is copied into the sandbox, so it stays one file using only the standard library.
- Subtract before you add. No dead code, one-caller wrappers or second way to run the same thing.
- Fix the root cause, not the symptom.
- Validate outside data where it enters, then trust it inside.
- Prefer types that cannot hold an impossible state.
- Give shared state one owner.
- If a review comment comes up twice, turn it into a test or lint rule.
- Use Conventional Commits (`fix(memory): ...`); CI checks every non-merge commit.
- When opening a PR or writing its description, read `.agents/skills/write-pull-requests/SKILL.md`.

## Check your work

```sh
uv sync --locked --all-extras
.venv/bin/python -m unittest -q
node --test edge/worker.test.mjs
uvx ruff check
```

Tests need no keys. Never commit `.env` or `app.pem`. Commits carry only the person who asked for them as author.

## Read when you need it

- `SETUP.md`: run it, or test one part of it.
- `docs/architecture.md`: event lifecycle, commands and data boundaries.
- `docs/render.md`: hosting, failure behavior and limits.
- `evals/README.md`: before changing the prompt or a tool.
