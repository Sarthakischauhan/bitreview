# garmrr

garmrr is a self-hosted GitHub App that reviews pull requests. One Symphony agent reads the change,
tests its ideas in a sandbox and reports bugs it can back up. A wrong finding costs more trust than a missed one.

Maintainers can run `symphony --profile product` from a trusted checkout for product direction
and compatibility checks. See [product decisions](docs/product.md) and [research](docs/product-research.md).

## How it runs

GitHub → Cloudflare Worker → Queue → `POST /jobs` on garmrr → one Fly Sprite per pull request → posted review.
A Durable Object holds the lease, so one process works on a pull request at a time.
Hosts restart and lose their disk. GitHub is the durable record, and every step must be safe to run twice.

## Where code goes

Calls go one way: `api` → `services` → `agent`, `adapters`, `repositories`. Everyone may use `models`.

- `services/`: use cases. They decide. No HTTP calls and no environment variables here.
- `cli/`: the `garmrr` command. It makes no HTTP calls itself.
- `adapters/`: one module or package per outside system. No decisions, no eval code.
  All reads and writes on a pull request go through `adapters/github/pull_request.py`.
- `settings.py`: every setting from the environment and `runs.yaml`. Only adapters read their own credentials.
- `repositories/`: all SQL.
- `models/`: data, rules, parsing and wording. No I/O.
- `agent/`: the agent and nothing else. See below.
- `edge/`: the Worker and Durable Object. `evals/`: offline scoring, never imported by the package.

Only `app.py` and `settings.py` sit outside a layer.

Each layer has a README that says what belongs there and names its files. Read it before you add a file, and update it
in the same change.

## What an agent is

An agent is its `prompts/`, `profiles/`, `skills/`, `tools/`, `addons/` and one file, `agent.py`, that gives them to Symphony's
`CoreHarness` with a model and runs it. `src/garmrr/agent/` holds only those six.

- A prompt holds the rules of the job. A profile says who does it: its character, model and tools. A repository can
  replace a profile, never a prompt, so nothing that must hold goes in a profile.
- Advice goes in a profile, a prompt or a skill. A rule that must hold goes in the tool that enforces it.
- Whatever the agent needs is handed to it. `services/codebase.py` opens the code and the sandbox.
- Use what Symphony has before writing your own. What it lacks is an addon, a subclass of its `Addon`, in `addons/`.
- It imports `models`, `settings` and `adapters/tracing.py`. No GitHub, sandbox or credentials.
- Anything else goes elsewhere: decisions in `services/`, rules that need no agent in `models/`.

## File names

- Name a file after what it holds or does, in the words the code uses: `verdict.py`, `feedback.py`.
  Not after a role (`responder.py`, `helpers.py`, `manager.py`). If no plain name fits, the code belongs somewhere else.
- A tool file has the name of its tool: `agent/tools/finish.py` holds `finish`.
- An addon file has the name of its addon: `agent/addons/trace.py` holds `Trace`.
- Python files use snake_case. Guides go in `docs/`. The root holds only what GitHub or a tool looks for there.

`tests/test_boundaries.py` enforces this and where code goes. If it fails, move the code instead of loosening the test.

## Rules

- The agent runs in one loop and decides what to do in it. Put a limit or check inside a tool, not in steps around model
  calls. That goes for helpers too: offer a profile, never run one on every review.
- `services/sandbox.py` alone owns Sprites. The Sprite clones the repository itself.
- Pull request code runs only in the sandbox and nothing it returns is trusted.
- Limits live in `runs.yaml`. Reaching one posts what was found so far.
- `adapters/sandbox/guest.py` is copied into the Sprite, so it uses only the standard library.
- With a sandbox the agent explores through `bash`. Do not add a tool for something a command can do.
- Subtract before you add. No dead code, one-caller wrappers or second way to run the same thing.
- Fix the root cause, not the symptom.
- Validate outside data where it enters, then trust it inside.
- Prefer types that cannot hold an impossible state.
- Give shared state one owner.
- Only top-of-file comments or module docstrings are allowed in code; no mid-file or inline comments.
- If a review comment comes up twice, turn it into a test or lint rule.
- Use Conventional Commits (`fix(review): ...`); CI checks every non-merge commit.
- When opening a PR or writing its description, read `.agents/skills/write-pull-requests/SKILL.md`.

## Check your work

```sh
uv sync --locked --all-extras
.venv/bin/python -m tests.instant
.venv/bin/python -m unittest -q
node --test edge/worker.test.mjs
uvx ruff@0.14.9 check
```

Tests need no keys. Never commit `.env` or `app.pem`. Commits carry only the person who asked for them as author.

## Read when you need it

- `CONTRIBUTING.md`: the package layout, and how to test one part.
- `docs/setup.md`: run it. `docs/usage.md`: commands, settings and verdicts.
- `docs/architecture.md`: what happens to an event, limits, sandboxes and tracing.
- `docs/render.md`: hosting, failure behavior and limits.
- `evals/README.md`: before changing the prompt or a tool.
