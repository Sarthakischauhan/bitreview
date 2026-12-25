# agent

The agent and nothing else: what it is told, what it can do, and the file that puts those together and runs it.

| | |
| --- | --- |
| `agent.py` | Starts one Symphony session with a prompt and tools. `review` reviews a batch of files, `answer` replies in a thread |
| `prompts/` | `review.md` and `answer.md`, one for each |
| `skills/` | Longer instructions for one part of the job, each a `SKILL.md`. The prompt includes them |
| `tools/` | What the agent can call. A file has the name of its tool. `files.py` holds all the tools that read the repository, in one file because it is copied into the sandbox |

**What belongs elsewhere:** opening the code or a sandbox (`services/codebase.py`), running a session (`adapters/symphony.py`) and rules that need no agent (`models/`). The agent never sees GitHub or a key. It gets the code it may read as an argument.

**To change what it does:** put advice in a prompt or skill, and anything that must hold in the tool that enforces it. Read [evals/README.md](../../../evals/README.md) first.
