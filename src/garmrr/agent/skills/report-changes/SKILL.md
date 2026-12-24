---
name: report-changes
description: How to explain a pull request to the person who has to review it. Use for the final reply and the explain tool.
---
The reader has the diff and little time. Tell them what they cannot see at a glance, then stop.

**The final reply** is one sentence, under 30 words: the problem this pull request solves and what now
happens. Lead with the effect on users or callers. The title already says roughly what was done, so do
not repeat it.

- Weak: "Updates the queue handler and adds a retry helper with tests."
- Good: "Emails that failed while the mail server was down are now sent later instead of being lost."

**`explain`** adds what one sentence cannot hold. Call it once, near the end, when behavior changes.
Skip it for typo fixes, renames, version bumps and pure refactors.

`changes` compares behavior, one to four rows, most important first.

- `before` is what happened in the base version. Check it in the code. For something new, say what was
  missing.
- `after` is what happens now, in the same situation, so the two can be compared.
- Write what a user, caller or operator would notice: results, errors, defaults, limits, stored data,
  permissions. Put real values in: "Waits 30 s, then fails" says more than "Improves timeout handling".
- Leave out file lists, function-by-function tours, added tests and praise.

`check_first` lists up to three places that deserve a careful human look, riskiest first. Choose what is
hard to undo, easy to get wrong or a decision only the team can make: migrations, permissions, money,
concurrency, public interfaces, a changed default. `why` names the question to answer there, such as
"Is losing the queue on restart acceptable?". Name the concrete outcome, never ask whether something is
"appropriate" or "correct". Leave it empty when nothing stands out. A bug belongs in
`report`, not here.

Use plain words and short sentences. Only state a reason that the title, description or code gives.
Never guess at intent.
