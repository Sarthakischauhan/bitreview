# Using garmrr

What garmrr does on a pull request and how to control it. To run your own, see [Setup](setup.md).

## When it reviews

Open a pull request or push a commit. garmrr reviews it when it is opened, reopened, marked ready for review or gets new commits.

- Drafts wait until they are ready.
- "The team" below means people GitHub reports as OWNER, MEMBER or COLLABORATOR. A pull request from anyone else, including bots, is reviewed only after someone on the team comments `/garmrr`, once per command.

## Commands

Only the team can give commands. Start a pull request comment, or a reply to a finding, with one.

| Command | Also | What it does |
| --- | --- | --- |
| `/garmrr` or `/garmrr review` | `fetch` | Review now. If this commit was already reviewed, the whole pull request is reviewed again |
| `/garmrr full` | `sniff` | Review the whole pull request |
| `/garmrr pause` | `sit` | Stop automatic reviews here. Review commands still work |
| `/garmrr resume` | `walk` | Start them again |
| `/garmrr help` | `speak` | List the commands |

Add what to look at after a review command, such as `/garmrr focus on error handling`. That does not change what counts as a bug.

`@garmrr` works in place of `/garmrr`. Under a finding, `@garmrr` followed by anything but a command from the table is a question, so `@garmrr why?` gets an answer and starts no review.

garmrr reacts with 👀 when it picks up a command and swaps it for 🎉 when it is done. 🎉 only means finished, not that the code is fine: the overview says that. If new commits interrupt the review, 👀 stays until the next one is posted. For commands in the main conversation this needs the Issues write permission.

## New commits

Only files touched since the last reviewed commit are sent, and the details say `changed since <sha>`. After a force push, or if GitHub cannot compare the commits, the whole pull request is reviewed again. A finding that was already posted on a file is not repeated, even if the code has moved.

## Questions

Reply to a finding to ask about it. garmrr answers in the thread, and says so when its comment was wrong.

- It answers the team on open pull requests that are not drafts: each reply once, and at most three per event.
- A reply that only says "not an issue", "false positive", "won't fix" or "ignore" rejects the finding and gets no answer.
- An answer with a link, a mention or HTML is replaced by a fixed notice.

## Repository settings

Each repository can have an optional `.garmrr.json` on its base branch.

```json
{
  "automatic": true,
  "exclude": ["generated/*", "*.lock", "vendor/*"],
  "rules": [
    "Flag handlers that acknowledge a job before its database transaction commits.",
    "Flag changes to public event names without a compatibility alias."
  ],
  "path_rules": [
    {"path": "migrations/*", "rules": ["Flag migrations that lock large tables."]}
  ],
  "guidance": ["AGENTS.md", "CLAUDE.md"],
  "min_severity": "medium",
  "approve": true,
  "block": true,
  "labels": ["bug", "enhancement", "documentation"]
}
```

| Key | What it does |
| --- | --- |
| `automatic` | `false` reviews only on command |
| `exclude` | Files to leave out. Case-sensitive patterns on the path from the root, where `*` also matches `/` |
| `rules` | What to look for |
| `path_rules` | Up to 30 sets of rules that apply only when a matching file changed |
| `guidance` | Up to ten files from the base branch to review against, 8,000 characters in total. `AGENTS.md` and `CLAUDE.md` unless you set it. `[]` turns it off |
| `min_severity` | `high` drops medium findings |
| `approve`, `block`, `labels` | Off unless you set them. See [below](#verdicts-and-labels) |

The file can be up to 12 KB. A mistake in it stops the review.

## Product context

Write [docs/product.md](product.md) on the base branch. Describe who uses the product, what they
can do today and which limits are deliberate. Pair each exception with a nearby case that would
be a bug. For example, a trial account cannot export, but a subscriber on the same screen can.
Label future plans separately. Include relevant paths, flags and tests where useful.

The optional `product` helper reads that file when asked. To give the lead the same context on
every review, include it in `.garmrr.json` as this repository does. Keep any existing guidance
files in the list. The 8,000 character limit applies across all of them.

```json
{"guidance": ["docs/product.md", "AGENTS.md", "CLAUDE.md"]}
```

For another location, name it in the task or override `.agents/profiles/product.yaml` with a copy
of the [profile](../src/garmrr/agent/profiles/product.yaml) pointing at your file. Helpers receive
only their task and changed filenames, so pass relevant acceptance criteria and any excerpts they
cannot read. Only the lead reports findings. Missing context alone is never a finding.

## Profiles

A profile says who reviews. garmrr brings four: `reviewer` leads, `scout` reads large areas, `skeptic` tries to refute a finding and `product` checks whether behavior is intentional. Add your own in `.agents/profiles/` on the base branch, one YAML file each. A file with the name of a built-in one replaces it.

```yaml
# .agents/profiles/migrations.yaml
description: Knows our database. Use it when a migration or a query changes
effort: high
instructions: |
  You have run this database for years. Every table over a million rows needs an online migration.
  Look for locks, for code that runs before the migration has, and for a way back.
```

The reviewer sees the description of each profile and decides whether it needs help, so a small change may use none. To change how garmrr reviews everything, write a `reviewer.yaml`.

| Field | What it does |
| --- | --- |
| `instructions` | Who the agent is and what it cares about. Required |
| `description` | When to ask it. Without one, the first line of the instructions |
| `tools` | Only these, out of `bash`, `read_file`, `search_code`, `git_history`, `read_diff` and `spawn_agent`. `read_diff` is always there |
| `effort` | `minimal`, `low`, `medium`, `high` or `xhigh` |
| `model` | Such as `openai:gpt-5.4`. Used only if whoever runs garmrr lists it under `profile_models` in the [run policy](architecture.md#run-policy) |
| `name` | Optional. Must match the file name |

- A profile adds to the rules of a review and cannot remove them. What counts as a bug, the evidence and the verdict stay the same.
- The base branch decides, so a pull request that edits a profile is still reviewed by the old one.
- A file with a mistake is left out. So is a second file with the same name (`sql.yaml` and `sql.yml`) and any after the first 20. The details say why, and that review does not approve.
- A Symphony agent profile works here if its `tools` have the names above. Symphony does not know `description` and `effort` yet.

## Verdicts and labels

Every review says whether the pull request looks safe to merge. Fixed rules decide from the open findings, not the model.

| Verdict | When | GitHub review |
| --- | --- | --- |
| All clear, safe to merge | Every changed file was reviewed with repository tools and no finding is open | Approves with `"approve": true` |
| Open bugs, your call | Only medium findings are open | Comment |
| Open bugs to fix before merging | A high finding is open | Requests changes with `"block": true` |
| Some of this went unchecked | Files were excluded or skipped, a limit was hit or tools were unavailable. A changed binary other than an image counts as skipped | Comment |

**Open findings** count until they are closed. garmrr checks them again on every new commit and closes one as:

- **Fixed**, if code changed since and that stopped the bug. The reply shows the commit, the changed lines and the reason. If only the indentation changed, it leaves the finding to you.
- **Withdrawn**, if the finding was wrong. The reply says what convinced it, including your argument if that did it.

Either way it resolves the conversation, which needs the Contents write permission. The overview lists everything the review closed.

**To close one yourself**, resolve the conversation or reply "false positive". The overview and the approval follow within about a minute, without a new review. Reopening the conversation brings the finding back. A 👎 (needs write access) counts too, but GitHub does not announce reactions, so comment `/garmrr` after it.

**Approvals** go only to pull requests from the team and cover one commit. garmrr withdraws an approval when new commits arrive, and a block once no high finding is open. If GitHub refuses, the job fails and is tried again. To close that gap, turn on **Dismiss stale approvals** in branch protection. A model reads the pull request, so keep a human approval on sensitive branches.

After an incomplete review, `/garmrr full` checks everything again.

**Labels:** garmrr adds up to three labels that the repository already has, when it reviewed the whole pull request without skipping anything. Give a list of allowed names, or `true` for any. Use a list if a label starts automation.

## What a review looks like

- **One overview comment**, edited by every review: the verdict, a short text and every open finding. Commit, coverage and model are folded under **About this review**. GitHub does not notify anyone about edits.
- **One comment per finding**, posted while the review is still running, as soon as garmrr has checked its evidence and run its test. The overview lists the new ones so far, and the verdict follows at the end. It sits on the changed line, with its severity and the model that found it. **Reproduced** means a test passed on the old code and failed on the new.
- **A suggestion you can commit** when the fix fits in up to 20 added lines. If the bug was reproduced, the test is run again with the fix. **Fix tested** means it passed, and a suggestion that fails is not posted.
- **A new review** only for an approval, a block or a finding that GitHub refused during the review.

## Learning

Before each review garmrr reads how people responded to its findings on that pull request:

- 👎 or 😕 from anyone, or a reply such as "false positive" from the team: rejected.
- 👍, ❤️ or 🎉 from anyone: accepted. If there is both, rejected wins.

This only teaches garmrr what to stop repeating. Closing a finding with 👎 needs write access.

The 15 most recent rejected findings of the repository go to the model, so that it stops repeating them. If GitHub does not return this feedback, the review goes on without it.
