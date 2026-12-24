---
name: write-pull-requests
description: Write or improve pull request descriptions that explain what, why, how, and evidence for reviewers.
---

# Write an effective pull request description

Use this skill when creating a pull request or writing or revising its description. Give reviewers the context and proof they need to understand the change without reconstructing it from the diff. Match the repository's PR template and the user's instructions; retain required sections. Do not add code comments or docstrings while preparing the change.

## Plan and gather evidence

1. Identify the base branch and inspect the full PR diff, commit history, and relevant code. Include staged and unstaged changes only when they are actually intended for the PR. Do not describe unrelated local work.
2. Identify the problem, affected users or systems, and the observable change. Find the motivation in the issue, request, or code; do not invent one.
3. Trace the important implementation and design decisions, including compatibility, migrations, operational impact, and trade-offs where relevant. Link the issue and relevant code or documentation when useful.
4. Run appropriate focused checks. Record the exact commands, results, environment and limitations; distinguish checks you ran from CI results and work you did not verify.
5. Choose evidence that fits the change: benchmarks for performance, before-and-after screenshots for UI changes, a working demo video for interactive flows, or a diagram when concrete visual or performance evidence does not apply. Use more than one when useful. Never fabricate results, screenshots, or videos.
6. Review the full diff yourself for accidental changes, weakened tests or CI, and unrelated work. If the PR combines independent concerns, recommend splitting it; do not split or rewrite history without considering the user's intent and repository policy. For dependent PRs, explain the stack and review order.
7. Draft in the order below, then compare every claim and link against the actual diff and evidence. Keep it concise enough to review, but include details needed to assess risk and reproduce the results.

## Description structure

### What

Lead with the user-visible or system-level change in plain language. State scope and, when useful, what does not change. Link the issue or request if available.

### Why

Explain the problem, prior behavior, or motivation and who or what is affected. Separate a reported problem from one you reproduced; avoid unsupported claims about impact.

### How

Explain the important implementation choices, architecture or data flow, and why the design fits. Call out non-obvious trade-offs, compatibility changes, rollout or migration steps, and risks only when they matter. Do not narrate every changed file.

### Evidence

- **Tests:** List commands and actual outcomes; note skipped or failed checks and why. Link relevant CI when available, without presenting pending CI as passed.
- **Performance:** For a performance claim, show before and after measurements, units, workload, environment, sample size or method, and the command or benchmark source. Explain variability or limitations. If not measured, say so instead of guessing.
- **UI:** Include actual before-and-after screenshots captured from the running UI, labelled with scenario and relevant viewport or platform. For a new UI, show the new state and explain that there is no previous screen. Do not substitute a mockup for a live screenshot without labelling it.
- **Working demo:** For an interactive or end-to-end workflow, attach or link a real MP4 recording of the working flow when practical; describe setup and what it demonstrates. If unavailable, say so and provide reproducible steps or another honest form of evidence. Never imply a recording was made if it was not.
- **Fallback diagram:** If benchmarks, screenshots, and a working demo are not applicable or unavailable, include a small Mermaid diagram showing what happens when the changed code runs after merge. Label it as an intended flow, not proof that the code worked. A diagram does not replace relevant tests or justify invented behavior.

For substantive changes, connect important behavior claims to the specific test, measurement, recording, or diff that supports them; a short claim/evidence/limitation table can help. Identify the regression test that would fail on the old behavior when applicable. A passing suite alone is not proof of every claim.

Prefer evidence collected on the final PR head. Record the tested commit or link to the corresponding CI run when evidence could become stale; identify checks that ran before later changes. GitHub PR artifacts may associate evidence with a commit when available, but do not assume the feature is enabled.

For visual evidence, use comparable before/after conditions, give the scenario and reproduction steps, and note viewport, platform, or terminal size when relevant. Add captions and relevant accessibility checks, such as keyboard navigation or reduced motion. Video supplements, not replaces, a text explanation and reproducible steps.

Use repository-supported attachment links or stable accessible URLs for media. Check that links resolve and do not expose secrets, personal data, or private environments. If media cannot be captured or published, state the limitation instead of leaving a broken or placeholder link.

### Review guide, risks, and open questions

For a nontrivial PR, give a short suggested review order, link the most important files or decisions, and state the feedback or critical path that needs attention. Do not list every file. For stacked PRs, show dependencies and base branches.

When relevant, call out compatibility, configuration, migrations, rollout order or flags, rollback and data recovery, security and trust boundaries, and untested edge cases. State assumptions and decisions needing reviewer input. Omit these sections when they add no value; small changes should stay small.

### Final accuracy check

Compare the description against the final diff sentence by sentence. Separate intended from observed behavior; remove unsupported motivation, guarantees, metrics, and evidence. Check whether tests or CI were removed, skipped, or weakened and explain any intentional change. Follow the repository's AI disclosure and ownership policy if there is one; do not invent a policy. After review changes, update stale claims and evidence, and respond to outstanding feedback. Confirm the base, scope, links, sensitive-data handling, and remaining uncertainty before publishing.

## Suggested template

```markdown
## What
[Change and scope.]

## Why
[Problem and motivation, with issue link if available.]

## How
[Key design and implementation decisions; risks or migration if relevant.]

## Evidence
- Tests: `command` — [actual result].
- [Benchmark, labelled live before/after screenshots, or working MP4 demo, as appropriate.]
- [Limitations or checks not run.]

## Review guide
[Important files, suggested order, and feedback requested; when useful.]

## Risks and rollout
[Compatibility, migration, security, rollout, or rollback; when relevant.]

## Open questions
[Unresolved decisions or uncertainty; when relevant.]
```

When no benchmark, screenshot, or demo applies, append an accurate, small `mermaid` flowchart under **Evidence** showing the intended post-merge runtime flow. Replace all template text; omit inapplicable items rather than writing empty sections. Before publishing, review the final rendered description and confirm the base branch and PR scope.
