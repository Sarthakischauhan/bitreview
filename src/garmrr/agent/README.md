# agent

The agent and nothing else: what it is told, what it can do, and the file that puts those together and runs it.

| | |
| --- | --- |
| `agent.py` | Builds Symphony's `CoreHarness` from a model, a prompt, tools and addons, and runs it. `review` reviews the changed files, `answer` replies in a thread |
| `prompts/` | `review.md` and `answer.md`, one for each, and `helper.md` for whoever the reviewer asks for help |
| `profiles/` | Who does the work, one YAML file each. `reviewer` leads, `scout` explores, `skeptic` challenges findings and `product` checks behavior against base-branch product promises when asked. A repository can add or replace them in `.agents/profiles/` |
| `skills/` | Longer instructions for one part of the job, each a `SKILL.md`. The prompt includes them, `settle-findings` only when there are any |
| `tools/` | What the agent can call. A file has the name of its tool. `bash.py` is how the agent explores. `files.py` holds the read-only tools it gets instead when there is no sandbox |
| `addons/` | What garmrr adds to a Symphony session: `trace` for Langfuse and the log, `refusals` to stop a stuck agent, `watchdog` for model calls that never end, `journal` for private checkpoints, `subagents` for the helpers that the reviewer may ask |

**Use Symphony first.** It already runs the loop, the tools, the time and token limits, retries and persistence. Write an addon only for what it lacks.

**What belongs elsewhere:** opening the code or a sandbox (`services/codebase.py`) and rules that need no agent (`models/`). The agent never sees GitHub or a key. It gets the code it may read as an argument.

**To change what it does:** put advice in a prompt or skill, and anything that must hold in the tool that enforces it. Read [evals/README.md](../../../evals/README.md) first.
