# Garmr roadmap

**Goal**  Catch regressions that matter, explain how to reproduce them, and keep repeat feedback out of the PR.

**Superseded** by the single-agent design in [Architecture](docs/architecture.md). The separate planning, specialist and verification stages below were built, then replaced by one agent with rules in its tools.

**Current implementation**  See [the package map](README.md#folder-structure) and [operations guide](docs/architecture.md). The checklist below records the original quality targets. Several are partially implemented, including pinned snapshots, staged review, feedback, incremental updates, specialist routing and isolated verification. Remaining release gates include live sandbox and tracing checks, a labeled quality comparison and a hosted load test.

## P0 · Measure quality and investigate across files

### 1. Establish a reproducible baseline

- [ ] Build a replay runner for CR-Bench, SWE-PRBench and historical Symphony PRs. Pin dataset versions, base and head commits, model, prompt version and budget. Include clean changes and keep later fixes and human comments hidden from the reviewer.
- [ ] Record findings, skipped files, tool calls, tokens, cost and elapsed time per run. Keep a held-out set separate from prompt development.
- [ ] Match findings by root cause and triggering behavior. Count each known defect once. Have a human adjudicate unmatched findings before classifying them as false positives.
- [ ] Run the current reviewer first. Compare diff only, structured summaries, repository tools, independent verification, specialist reviewers and execution verification on identical cases. Report each dataset separately.

**Done when** a single command replays a fixed suite and produces a per-PR comparison with aggregate metrics, missed defects and examples of noise. CI should replay recorded responses without provider keys.

### 2. Give Symphony read-only repository tools

- [ ] Prepare isolated snapshots pinned to base and head. Keep installation credentials in the GitHub worker. Enforce repository boundaries, path exclusions, symlink checks and limits on bytes, tool calls and elapsed time.
- [ ] Start with Git and ripgrep. Add Tree-sitter for symbol boundaries and references. Cache the dependency graph by repository and commit, updating changed symbols and affected edges on each push.
- [ ] Expose `read_file`, `search_code`, `find_references`, `find_callers`, `read_base_version`, `git_history` and `find_related_tests` as typed tools. Return bounded excerpts with paths, revisions and line numbers.
- [ ] Let the agent request context for a specific hypothesis. Record what it read. Fall back to patch review with an explicit coverage warning if a snapshot or index is unavailable.

**Done when** a fixture changing a return contract leads the reviewer to an unchanged caller and its test. Verify that excluded files and other repositories remain inaccessible. Compare recall and cost with milestone 1.

### 3. Plan investigations around behavior

- [ ] Extract intent, changed symbols, affected callers, expected invariants and risk areas. Distinguish documented contracts from inferred assumptions.
- [ ] Group related hunks across files. For each suspected regression, record the trigger, expected and actual behavior, impact, changed line and supporting evidence.
- [ ] Give a fresh verifier access to the evidence and tools. Ask it to look for guards, intentional changes and pre-existing behavior. Classify each candidate as supported, refuted, insufficient evidence, pre-existing or duplicate.
- [ ] Merge findings by root cause and rank by impact and evidence. Publish only supported findings with a concrete fix or next diagnostic step.

**Done when** replay cases distinguish a real regression, an intentional contract change and a caller protected by an existing guard. Retain rejection reasons for debugging.

## P1 · Improve coverage and reduce repeat work

### 4. Route specialist reviews

- [ ] Use the plan from milestone 3 to select correctness, regression, concurrency, performance, API compatibility or test coverage reviewers. Run independent Symphony sessions with bounded concurrency and a shared PR budget.
- [ ] Cancel obsolete work on new pushes. Send combined candidates through the same verification and deduplication stage.

**Done when** a documentation-only change skips irrelevant specialists and a concurrency fixture checks ordering and cancellation. Enable a specialist by default only if it improves held-out results within budget.

### 5. Review incrementally

- [ ] Persist reviewed revisions, symbol dependencies, evidence and stable finding IDs per installation, repository and PR.
- [ ] Compare the last reviewed head with the new head. Revisit changed behavior, affected dependents and open findings. Fall back to a full review after a force push, base change, policy change or missing state.
- [ ] Track new, unchanged, resolved and reopened findings. Update existing threads where possible. Preserve manual full review and recheck the head before publication.

**Done when** replaying the same event twice produces no duplicate comments, an unrelated edit leaves existing threads alone, and a fix followed by a regression reopens the correct finding.

### 6. Reproduce suspected regressions

- [ ] Make execution opt-in. Run the same focused regression test on base and head in separate disposable sandboxes with no credentials, no default network access and strict resource limits. Never run PR code inside the worker or agent service.
- [ ] Confirm that the test represents the intended contract. Repeat inconsistent runs and report timeouts or missing dependencies as inconclusive.
- [ ] Attach the test, revision IDs and sanitized output to reproduced findings. Keep reasoning-only evidence visibly distinct.

| Base | Head | Interpretation |
| --- | --- | --- |
| Pass | Fail | Regression candidate if repeatable and consistent with intent |
| Fail | Fail | Check pre-existing behavior or a broken fixture |
| Pass | Pass | Reproduction unsuccessful |
| Fail | Pass | Possible fix |

**Done when** fixtures cover all four outcomes, flaky tests and sandbox failures. Only repeatable regressions with a supported contract receive a reproduced label.

### 7. Learn repository conventions

- [ ] Capture fixes, disputes and dismissals as feedback linked to finding IDs. Treat reactions and silence as weak signals. Require maintainer approval before promoting a convention.
- [ ] Store scoped, versioned conventions with provenance, expiry and rollback. Explicit base-branch rules take precedence. Keep repositories isolated.

**Done when** an approved convention reduces repeated noise on held-out examples, can be revoked and has no effect in another repository.

## P2 · Make reviews easier to use

- [ ] **Thread replies.** Answer follow-up questions with cited code, explain the trigger, suggest a minimal patch and revalidate against the latest head. Test stale threads, authorization and bot-loop prevention. Keep fixes advisory.
- [ ] **Dashboard.** Show review history, coverage, unresolved findings, feedback, configuration, model usage, latency and cost. Separate measured benchmark accuracy from developer reactions. Verify installation-scoped access and reconcile totals with run records.

## Quality targets

These are proposed targets. Baseline measurements are pending.

| Metric | Definition | Target |
| --- | --- | ---: |
| Precision | Confirmed correct findings / adjudicated findings | ≥90% |
| Known defect recall | Unique known defects detected / labeled defects | ≥40% |
| False positives per PR | Incorrect findings / reviewed PRs, including clean PRs | ≤0.3 |
| Duplicate rate | Redundant comments / published finding comments | <5% |
| Median latency | Time from worker pickup to completed review | <120 s |
| Average cost | Model and sandbox spend including retries / reviewed PRs | <$0.50 |

Report sample sizes, skipped PRs, coverage and polling delay alongside the metrics. Compare new approaches at the same budget. Run promising changes in dry mode before enabling publication.
