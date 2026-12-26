# Proposal: a stronger agent, sandbox and memory

Status: for discussion, nothing here is built. Written on 26 December 2026 against `a3ba003` and Symphony `86e313fa`.

It answers three questions: should the sandbox leave `agent/`, can garmrr use Symphony's tools, and what can it learn from always-on agents?

## The short version

| Question | Answer |
| --- | --- |
| Move the sandbox out of `agent/`? | **Yes.** One `garmrr/sandbox` package. The agent gets a machine handed to it and does not know which kind. |
| Should the sandbox receive the agent's events? | **No.** A command needs an answer, so it is a call. Pull request code runs in there and could read or fake the events. |
| Use Symphony's tools? | **Yes, after a change in Symphony.** Today they run on the host, next to the keys. A spike shows that the change is small. |
| Is garmrr missing something first? | **Yes.** 10 of 38 "safe" reviews hid a finding that was refused and never settled. Fix that before anything else. |

Build in this order. Each row is one pull request that is useful alone.

| # | Change | Where | Size | Why now |
| --- | --- | --- | --- | --- |
| 1 | [No finding disappears](#1-no-finding-disappears) | garmrr | small | "Safe" can be wrong today |
| 2 | [Only maintainers can teach garmrr](#2-memory) | garmrr | small | A stranger's 👎 counts today |
| 3 | [Sandbox package](#3-the-sandbox-gets-its-own-package) | garmrr | medium | Everything below builds on it |
| 4 | [Open the sandbox while the model reads](#open-it-while-the-model-reads) | garmrr | small | Saves up to 12 seconds per review |
| 5 | [Tools that run anywhere](#4-symphonys-tools) | Symphony, then garmrr | medium | One set of tools to maintain |
| 6 | [A prepared sandbox per repository](#a-prepared-sandbox-per-repository) | garmrr | large | Tests can run, so more bugs are proven |
| 7 | [Better memory](#2-memory) | garmrr | medium | Lessons survive a restart and carry their reason |
| 8 | [More features](#5-features-this-makes-possible) | garmrr | one by one | Pick what you like |

## What our own reviews show

From the local server: 66 recorded sessions, of which 38 ended "safe", and five days of Langfuse traces. This includes test runs, and most sessions are from garmrr and Symphony, so read the numbers as a direction.

**Refused findings.** 24 of 66 sessions had at least one, 78 in total.

| Why `report` refused | Times | Same file never got a finding |
| --- | ---: | ---: |
| Not a changed line | 24 | 21 |
| The test did not settle it, often because something was missing in the sandbox | 22 | 16 |
| `test` was filled in wrongly | 15 | 15 |
| The test passed, so the bug was disproved | 8 | 8 |
| Quoted code did not match | 5 | 3 |
| Reported before, or other | 4 | 2 |

A refusal is often right. I counted a finding as never settled if it was refused for its line, quote or test, and nothing was accepted in that file. The problem is what comes after: the agent gives up, and nobody is told.

**Time.** 214 reviews opened a sandbox.

| | Typical | Slowest 10% |
| --- | ---: | ---: |
| Wait for the sandbox, before the model starts | 12.0 s | over 18.5 s |
| Whole review | 43 s | over 162 s |
| One `bash` call | 0.3 s | over 0.4 s |
| One `report` call, with its test | 1.0 s | over 5.9 s |

In the typical review, 30% of the time is that first wait. Commands and proofs are already fast, so making those parallel would gain little.

## 1. No finding disappears

**What happens now.** The model has no test, but fills in the field anyway: `{"command": "", "path": "", "content": ""}`. `report` takes that for a test and crashes on it. The model tries again two or three times, gives up and calls `finish`. The verdict only counts posted findings, so it says "All clear, safe to merge".

The 15 cases were 6 different problems. I replayed them without a model, with a blank test treated as no test: **5 of 6 were accepted**. The sixth got a refusal the agent can act on ("a rare bug is medium unless a test reproduces it"). Accepted means that the line and the quote are right, not that the bug is real.

This also hit our own work. On #62, garmrr noted that a review can still go out without its **Checked** list if the model stops after a refused `finish`. That is correct, it was never posted, and #62 is merged.

**The change**

1. A test without a command is no test.
2. Every refused finding stays **unsettled** until the agent reports it successfully or withdraws it with a reason. A finding that a test disproved is settled.
3. `finish` is refused once while something is unsettled, and names it. The limit sits in the tool, as `AGENTS.md` asks.
4. If something is still unsettled at the end, the verdict is not "safe". The overview shows the title under **Could not confirm**, without a comment on the line.
5. A review without a valid **Checked** list counts as incomplete.

**The catch.** Rule 4 can bring noise back. Show at most two, only the title and the reason, and count how often people find them useful. None of the reviewers I read about says what it does with findings it could not confirm. Claude Code Review [filters them out](https://code.claude.com/docs/en/code-review).

**Done when** the six recorded cases are a test, and no review with an unsettled finding says "safe".

## 2. Memory

garmrr already has some. The 15 most recent rejected findings of a repository go into the next review. Four things are wrong with it:

- **Anyone can teach it.** `feedback.judged` counts every 👎 or 😕, whoever gave it. On a public repository a stranger can make garmrr stop mentioning a kind of bug. Replies are already limited to members, and so is closing a finding. Reactions are not.
- **It hears late.** Reactions are only read when the same pull request is reviewed again. A 👎 after the last review is never seen.
- **It forgets.** Lessons are in SQLite, which is lost with the disk.
- **It keeps the claim, not the reason.** "GitHub never changes this" is the useful part, and it is dropped. The newest 15 are sent, not the ones about the files at hand.

**What others do**

| | Learns from | Keeps it safe and fresh |
| --- | --- | --- |
| [CodeRabbit](https://docs.coderabbit.ai/knowledge-base/learnings) | Replies in chat | Optional waiting time before a lesson applies. Admins can edit and delete |
| [Cursor Bugbot](https://cursor.com/blog/bugbot-learning) | Reactions, replies, and bugs that people found and it missed | A rule starts as a candidate and is switched off if people keep disagreeing |
| [Copilot](https://docs.github.com/en/copilot/concepts/agents/copilot-memory) | What it finds while working | Each fact cites code and is checked against the branch. Expires after 90 days unless used |
| [Greptile](https://www.greptile.com/blog/make-llms-shut-up) | Whether the author fixed it | Blocks a comment that resembles three rejected ones. Says 19% of comments were acted on before, over 55% after |

These are the vendors' own numbers.

**The change**

- **First, and alone:** count a reaction only from someone who can write to the repository. `still_open` has the check already.
- **GitHub stays the record.** One call lists all review comments of a repository, so lessons can be rebuilt after a restart. No new database, and nothing to back up.
- **A lesson is** the claim, the maintainer's reason, the file, a link to the comment and its date. Lessons about the changed files go first. They expire after 90 days unless the same thing is rejected again.
- **People can see it.** *About this review* says which lessons were used, with links. Removing the reaction removes the lesson.
- **Missed bugs become rules, with your approval.** When a maintainer points out a bug that garmrr missed, it suggests a line for `.garmrr.json`. A person merges it.

**The catch.** A lesson can hide a real bug. So a lesson never hides a `high` finding that a test reproduced, and a rejection applies to its file and claim, not to a whole kind of bug.

## 3. The sandbox gets its own package

Most of the move has happened: the agent loop runs on the server, and Sprites are in `server/`. Left in `agent/` are `sandbox/docker.py`, `sandbox/shell.py` and the code that chooses between them.

```mermaid
flowchart LR
    S[server or cli] -->|picks and opens| M[sandbox]
    S -->|hands over the machine| A[agent]
    A -->|run a command| M
    M -->|output| A
    A -->|events| T[Langfuse, progress on GitHub]
```

```text
src/garmrr/
  agent/     decides. Never imports sandbox or server
  sandbox/   machine.py  sprites.py  docker.py  guest.py  shell.py
  server/    GitHub, queue, posting
  cli/       can use all three
```

What the agent sees:

```python
class Machine(Protocol):
    async def run(self, command, *, cwd, timeout, max_output_bytes, live=None) -> Exit: ...
    async def read(self, path) -> bytes: ...
    async def reset(self) -> None: ...
```

**Why calls and not events.** Anthropic separates the same three parts. The sandbox is reached through `execute(name, input) → string`, and events go to a [session log outside it](https://www.anthropic.com/engineering/managed-agents). The [Pi coding agent](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/src/core/tools/bash.ts) does it too, with one `exec` function per tool that can be replaced.

**What stays as it is**

- Quotes are checked against GitHub, never against the sandbox.
- No credentials in the sandbox while pull request code runs, and no network.
- One owner creates and deletes Sprites.

**Done when** `test_boundaries.py` has the new layer, `garmrr review --local` still works without the server, and `sandbox-check` passes on a real Sprite.

### Open it while the model reads

`open_codebase` waits for the clone before the first model call. The first message already holds the diff, so the model could be reading it. Start the sandbox in the background and let the first `bash` call wait for it.

This saves up to the full 12 seconds, less if the model asks for a command at once. Anthropic reports that its typical time to the first token [fell by about 60%](https://www.anthropic.com/engineering/managed-agents) after it stopped waiting for containers.

**The catch.** If the sandbox fails to open, the agent has already been told that it has a shell. The tool must say so plainly, and the review must count as patches only.

### A prepared sandbox per repository

This is the biggest gain in quality. A Sprite has the code but not the project's dependencies, and no network to install them. Many tests cannot run, and 22 findings were refused because a test did not settle them.

Sprites can now [fork from a checkpoint](https://docs.fly.io/sprites/concepts/checkpoints):

1. For each repository, keep one base Sprite with the default branch and its dependencies, then take a checkpoint.
2. For each review, fork it, fetch the two commits, block the network and start.
3. Rebuild the base when a lockfile on the default branch changes.

[Ramp](https://builders.ramp.com/post/why-we-built-our-background-agent) does this with images that it rebuilds every 30 minutes.

| Rule | Reason |
| --- | --- |
| Build the base only from the default branch | Install scripts are code. Those of a pull request never run with a network |
| Setup commands come from `.garmrr.json` on the base branch, or from a known lockfile | A pull request cannot change them |
| Block the network on the base before taking a fork | A fork copies the network rules, and they cannot be set while forking |
| Never share a base between repositories | Private code would leak |
| Give the base its own name prefix | The cleanup deletes `garmrr-<expiry>-…` |

**Cost.** Storage while asleep is about [$0.02 per GB a month](https://fly.io/sprites.md), so a 5 GB base costs about 10 cents. Sleeping Sprites are not billed for compute.

**Not tested yet**

- Forking needs Sprites 2. Your token and account answer like Sprites 2, but I did not create a Sprite to try it.
- The Python SDK (0.9.0, which we use) does not document forking. It would be one HTTP call.
- A pull request that adds a dependency still cannot install it.

If forking does not work out, a plain base image with common tools (`uv`, `node`, `rg`) gives part of the benefit.

## 4. Symphony's tools

**You are right that we maintain things twice.** But we cannot import the tools as they are:

- They start processes on the machine that runs the agent. For garmrr that is the server with the GitHub key and the model sign-in.
- `read_file` accepts any absolute path. I gave it a folder and asked for a fake `app.pem` elsewhere, and it returned the content.
- They are in `symphony-code`, which also installs Textual, Playwright, Pillow and more.
- Every call must carry an `activity` text for the terminal interface. garmrr would pay for those tokens and never show them.

**The change in Symphony.** A new package, `symphony-tools`, with `bash`, `read_file` for text, and `search`. It cannot go into `core_harness`, because Symphony's `AGENTS.md` keeps files and shells out of there. Each tool takes the `Machine` from above. The default is this computer, so nothing changes for `symphony`. Images, video and background jobs stay in `coding_agent`.

**I tried the hardest part** in a scratch copy, by giving `BashTool` a replaceable machine:

| Check | Result |
| --- | --- |
| Size of the change | 1 file, 42 lines added, 28 removed |
| Symphony's bash and tool tests | all 45 pass |
| Same tool in a Docker container without network | ran there, as another user, without seeing this Mac |
| Exit codes, timeouts, output limit | work the same in the container |

`read_file` and `search` are not tried. `search` starts `rg` itself, so it has to go through `Machine.run`, with a fallback where `rg` is missing. Pi shows what to avoid: its `grep` tool has a replaceable part, but the search itself always runs locally.

**What garmrr needs from the tools**

| Need | Today in Symphony |
| --- | --- |
| `activity` can be turned off | always required |
| Reading limited to given folders | no limit |
| Keep the start and the end of long output | keeps only the end, so the first error can be lost |

**What garmrr can delete then:** its `bash` and most of the 14 KB `files.py`. Code that checks quotes and packs files for Docker stays.

**An open question.** With a sandbox, the agent has only `bash` today and explores with `grep` and `sed`. Whether `read_file` and `search` make reviews better there is unknown. It needs a comparison with a real model, so I would keep only `bash` until you agree to one.

## 5. Features this makes possible

Sorted by how much I expect them to help for the effort.

| Feature | What you would see | Needs |
| --- | --- | --- |
| **Read the CI result** | "The failing test is caused by this line", instead of a review that ignores a red check | perhaps the GitHub permission to read checks |
| **Second look at doubtful findings** | A helper tries to disprove an unsettled finding before you see it. Runs only then, so most reviews cost the same | 1 |
| **Proof you can run** | A reproduced bug comes with its test, ready to commit | nothing |
| **Follow up on its own** | "CI is green now and both bugs are fixed, safe to merge", without a new command | 1, and the CI result |
| **Learn from missed bugs** | A bug someone else found becomes a suggested rule | 2 |
| **Helpers with their own copy** | Two profiles can edit and run code without disturbing each other | 6 |
| **Try the app** | For a web change: start it, open the page, attach a screenshot | 6 |

## What I would not build

- **Continuing a review after a crash.** Symphony saves each step and can continue from it, and always-on agents rely on that. But our typical review takes 43 seconds, and findings are on GitHub as soon as they are found. Starting again is cheaper than storing sessions safely. Look at this again if reviews take over ten minutes.
- **Several full reviews with a vote.** Bugbot ran [eight passes](https://cursor.com/blog/building-bugbot) at one point. That is about eight times the usage. The second look above gets part of it for much less.
- **The agent inside the sandbox.** Simpler, but the model key would sit next to pull request code.
- **One Sprite kept for each pull request.** Code from the last push has run in it. A fork of a clean base can be trusted.
- **A workflow engine such as Temporal.** The queue, the lease and three attempts already cover what a one-minute job needs.

## What you need to decide

1. **Show findings that could not be confirmed?** I suggest yes, at most two, below the verdict.
2. **May garmrr install dependencies of the default branch with a network?** I suggest yes, only from package registries. Without it, the prepared sandbox is of little use.
3. **Is a new `symphony-tools` package fine?** It is a fifth package to release. The alternative is optional extras in `symphony-code`.

## How sure this is

- **Measured here:** the refusals, times, replay and Bash spike. No model was called and no Sprite was created.
- **From documentation:** Sprites, prices and what other reviewers do. Vendors' own results are not independent.
- **Not found:** nothing published on what happens to a half-finished tool call when an agent resumes, or on how to show unconfirmed findings.

More reading: [Building always-on agents](https://claude.com/blog/building-always-on-agents), [Cursor on cloud agents](https://cursor.com/blog/cloud-agent-lessons), [Sprites 2](https://docs.fly.io/sprites/sprites-2/overview), [OpenAI sandbox agents](https://openai.github.io/openai-agents-python/sandbox_agents/), [Pi extensions](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/extensions.md).
