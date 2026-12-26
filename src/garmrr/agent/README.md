# agent

Everything a review needs and nothing about GitHub. Give it a title and a list of patches, and it returns findings:

```python
from garmrr.agent import review_files

report = await review_files({"title": "Speed up the cart"}, [{"filename": "cart.py", "patch": "@@ -1 +1 @@\n-a\n+b"}])
```

`garmrr review --local` does exactly that. The [server](../server/README.md) calls the same function.

What it is told, what it can do, and the file that puts those together:

| | |
| --- | --- |
| `agent.py` | Builds Symphony's `CoreHarness` from a model, a prompt, tools and addons, and runs it. `review` reviews the changed files, `answer` replies in a thread |
| `prompts/` | `review.md` and `answer.md`, one for each, and `helper.md` for whoever the reviewer asks for help |
| `profiles/` | Who does the work, one YAML file each. `reviewer` leads, the others help when it asks. A repository can add or replace them in `.agents/profiles/` |
| `skills/` | Longer instructions for one part of the job, each a `SKILL.md`. The prompt includes them, `settle-findings` only when there are any |
| `tools/` | What the agent can call. A file has the name of its tool. `bash.py` is how the agent explores. `files.py` holds the read-only tools it gets instead when there is no sandbox |
| `addons/` | What garmrr adds to a Symphony session: `trace` for Langfuse and the log, `refusals` to stop a stuck agent, `watchdog` for model calls that never end, `journal` for private checkpoints, `subagents` for the helpers that the reviewer may ask |

What it stands on:

| | |
| --- | --- |
| `session.py` | The way in: chooses the files, opens the code and runs one review |
| `codebase.py` | The code that the agent may read and run: a sandbox it is given, a local copy or only the diff |
| `sandbox/` | `docker.py` runs commands in a local container, `shell.py` is the command every sandbox uses |
| `models/` | Data and rules with no I/O |
| `settings.py`, `runs.yaml` | The model and the limits |
| `tracing.py` | Langfuse |
| `version.py` | Which agent this is |

**Versions.** Every report, trace and eval names its agent, such as `1.0.0+3fa9c1d2`. Raise `VERSION` in `version.py` when a change should make reviews different: a prompt, profile, skill, tool, limit or addon. The part after the plus is a hash of the files, so a forgotten bump still shows. [Compare two versions](../../../evals/README.md#compare-two-agents).

**Use Symphony first.** It already runs the loop, the tools, the time and token limits, retries and persistence. Write an addon only for what it lacks.

**What belongs elsewhere:** anything that knows a pull request, a repository host or a queue. The agent never sees GitHub or its credentials. It gets the code it may read as an argument.

**To change what it does:** put advice in a prompt or skill, and anything that must hold in the tool that enforces it. Read [evals/README.md](../../../evals/README.md) first.
