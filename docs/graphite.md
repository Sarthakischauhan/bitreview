# Garmr against Graphite's reviewer

Graphite's AI reviewer (Graphite Agent, formerly Diamond) is the reference for now. Everything on the Graphite side comes from Graphite's own docs and its Braintrust case study; Graphite does not document its internal pipeline, so this compares behavior and evaluation, not code.

```mermaid
flowchart LR
    subgraph G["Graphite"]
        G1[New PR] --> G2["Codebase-aware review<br/>mechanism undocumented"] --> G3["Categorized comment<br/>with committable fix"] --> G4["Acceptance and<br/>downvote dashboard"]
    end
    subgraph B["Garmr"]
        B1[Webhook] --> B2["One agent reads, tests<br/>and reports through tools"] --> B3["Severity comment<br/>with suggestion"] --> B4["Reactions feed rejected<br/>findings; replay scores"]
    end
```

| Area | Graphite | Garmr |
| --- | --- | --- |
| Trigger | Automatically on new PRs in selected repos | Webhooks for opened, new commits, ready, commands and replies |
| Context | "Analyzes your entire codebase" | Pinned base and head snapshots with seven read-only tools |
| Verification | Not documented | Quoted evidence must match the source. Optional tests run on base and head, and garmrr judges the exit codes |
| Comment types | Logic, edge cases, security, performance, accidentally committed code | High or medium severity only |
| Fixes | Committable suggestion on every comment | Suggestion when the fix fits in the added lines, tested if the bug has a proof |
| Size limit | Skips PRs over 200,000 characters | Configurable batch target, no default batch count limit |
| Custom rules | UI prompts, file-based rules by glob, templates | `.garmrr.json` rules, path rules, guidance files |
| Exclusions | By category, path, pattern, `linguist-generated`, PR filters | By path glob and `min_severity` |
| Feedback | Accepted = led to a code change; upvote and downvote rates; per-rule metrics | Reactions and dismissal replies; rejected findings sent back to the model |
| Evaluation | Datasets of accepted and rejected production comments; line-range, similarity and thumbs scorers; 90%+ acceptance target | Labeled defect suite replayed offline; precision, recall, false positives, duplicates, latency, cost |

## Gaps to close, highest value first

1. **Acceptance tracking.** Mark a finding accepted when the next commit changes its lines, as Graphite does, and report acceptance rate per repository and rule.
2. **Comment categories.** Label findings as logic, edge case, security, performance or leftover code, and allow exclusions by category.
3. **Evals from production feedback.** Turn accepted and rejected comments into replay cases next to the handmade suite.
4. **Generated files and PR filters.** Skip `linguist-generated` files and filter reviews by author, label, title or base branch.
5. **Shadow pipeline.** Run the tools pipeline in dry run beside the published one and compare, like Graphite's experimental comments.
