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
- **One comment per finding** on the changed line, with its severity and the model that found it. **Reproduced** means a test passed on the old code and failed on the new.
- **A suggestion you can commit** when the fix fits in up to 20 added lines. If the bug was reproduced, the test is run again with the fix. **Fix tested** means it passed, and a suggestion that fails is not posted.
- **A new review** only for new findings, an approval or a block.

## Learning

Before each review garmrr reads how people responded to its findings on that pull request:

- 👎 or 😕 from anyone, or a reply such as "false positive" from the team: rejected.
- 👍, ❤️ or 🎉 from anyone: accepted. If there is both, rejected wins.

This only teaches garmrr what to stop repeating. Closing a finding with 👎 needs write access.

The 15 most recent rejected findings of the repository go to the model, so that it stops repeating them. If GitHub does not return this feedback, the review goes on without it.
