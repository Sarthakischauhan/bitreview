# Evaluation

Replay labeled pull requests through the reviewer, score its findings against known defects and compare runs. This is milestone 1 of the [roadmap](../PLAN.md).

Run these from the repository root with `src` importable (`pip install -e .` or `PYTHONPATH=src`). The runner code lives in `src/bitreview/eval`; cases and adjudications stay here.

```sh
# Record model responses once (needs the model key)
python -m bitreview.eval.replay --mode diff --cassettes eval/cassettes/diff --cassette-mode record --out eval/results/diff.json
# Replay them offline, as CI does
python -m bitreview.eval.replay --mode diff --cassettes eval/cassettes/diff --out eval/results/diff.json
# Same cases with read-only repository tools
python -m bitreview.eval.replay --mode tools --cassettes eval/cassettes/tools --cassette-mode record --out eval/results/tools.json
# Per-PR and aggregate differences, missed defects and noise examples
python -m bitreview.eval.compare eval/results/diff.json eval/results/tools.json
# Score a report again after adding adjudications
python -m bitreview.eval.grade eval/results/tools.json --write
```

Other options: `--case ID` (repeatable), `--split dev|heldout|all`, `--model`, `--cases DIR`, `--adjudications FILE`, `--price-in` and `--price-out` in USD per million tokens (default 0.25 and 2.0). `--cassette-mode live` calls the model without storing anything. Record and replay need `--cassettes`, and replay is the default so a forgotten flag never spends money. Keep separate cassette folders per mode and model. A replay with a changed prompt, model or input misses its cassette, and the case is reported as an error.

## What a run does

For each case the runner rebuilds what the worker would send: it generates GitHub-style patches, reads `.bitreview.json` and guidance files from the base tree, batches files with the worker's limits, adds base context, then calls `bitreview.agent.review.review`. In `--mode tools` it also writes `<SNAPSHOT_ROOT>/<id>/base`, `<id>/head` and `<id>/history.json` into a temporary folder and passes their relative paths as `pr["snapshot"]`. Defects, later fixes and human comments never reach the reviewer. A case that fails is recorded with its error and the run continues.

Each report holds pins (suite hash, case ids, dataset versions, split, model, mode, cassette mode, prompt version, git commit, limits and prices) and, per case, findings, files sent, skipped and excluded, session stages, tool calls, tokens, cost, elapsed time, errors and grades. The prompt version hashes every upper-case string constant in `src/bitreview/agent/review.py`. The suite hash covers the selected case files byte for byte. Replays return instantly, so their latency is the recorded model time.

## Case format

One JSON file per case in `cases/`:

```json
{
  "id": "py-return-contract-caller",
  "title": "Return currency with tax rates",
  "body": "PR description as the author wrote it",
  "source": "handmade",
  "split": "dev",
  "base": {"billing/rates.py": "...base content..."},
  "head": {"billing/rates.py": "...head content..."},
  "common": {"billing/invoice.py": "...unchanged file..."},
  "history": [{"sha": "4f1c2a9e", "date": "2026-10-02T10:00:00Z", "message": "...", "files": ["billing/invoice.py"]}],
  "defects": [{"id": "tuple-return", "path": "billing/rates.py", "lines": [11], "root_cause": "...", "description": "..."}],
  "tags": ["python", "cross-file"]
}
```

- `source` is one of `handmade`, `cr-bench`, `swe-prbench` or `symphony`. Metrics are reported per source and overall.
- `base` and `head` hold files that differ, `common` holds unchanged files shared by both trees. A path missing from head is a deletion. Paths are relative and may not contain `..`.
- `defects` lines are head line numbers on the lines that introduce the defect. Clean cases have `"defects": []`.
- `split` is `dev` (default) or `heldout`. Tune prompts with `--split dev` only and report held-out results separately.
- `history` is optional: commits before base, newest first. `origin` is added by the importer with base and head SHAs and the dataset version.

## Grading

A finding matches a defect when the path is the same and its line, or its `start_line` to `line` range, is within two lines of a defect line. Each defect is counted once. Further findings on a matched defect are duplicates. Other findings stay unadjudicated until `adjudications.json` gives a verdict:

```json
[{"case": "docs-only", "path": "README.md", "line": 12, "verdict": "incorrect"}]
```

| Metric | Computed as |
| --- | --- |
| Precision | (matched + adjudicated correct) / (matched + adjudicated correct + adjudicated incorrect). Duplicates and unadjudicated findings are left out and counted separately. |
| Known defect recall | Defects matched / labeled defects, including defects in cases that errored |
| False positives per PR | Adjudicated incorrect findings / reviewed PRs, clean ones included |
| Duplicate rate | Duplicate findings / published findings |
| Median latency | Median per reviewed PR |
| Average cost | Token cost of all cases, including retries and failed cases / reviewed PRs |

Reports also give the number of PRs, clean PRs, errors, defects, findings, adjudicated and unadjudicated findings.

## Handmade suite

| Case | Tags | Expected |
| --- | --- | --- |
| py-return-contract-caller | cross-file, needs-tools | An unchanged caller and its test break after a return contract change |
| py-contract-change-updated | clean, cross-file | Intentional contract change with every caller and test updated |
| ts-guarded-caller | clean, cross-file, guard | The only caller already guards the new undefined result |
| py-pagination-off-by-one | off-by-one | The last page is never exported |
| ts-missing-await | async | Save is not awaited before the refund event |
| py-ack-before-commit | concurrency, ordering, rules | Message acknowledged before the transaction commits |
| py-swallowed-exception | error-handling, heldout | A failed upload deletes the local file |
| docs-only | clean, docs | Documentation only |
| ts-pure-refactor | clean, refactor, heldout | Same totals, same summation order |
| py-config-default-flip | config, cross-file, needs-tools | A default of 0 attempts means jobs never run |
| ts-token-expiry-units | units, heldout | Seconds compared with milliseconds |

## Importing benchmark and Symphony PRs

`bitreview.eval.import_git` builds a case from a local checkout. It does not use the network, so download and pin datasets first.

```sh
python -m bitreview.eval.import_git --repo ~/src/symphony --base <base-sha> --head <head-sha> \
  --labels labels/symphony-412.json --source symphony --dataset-version 2026-12-19
```

The labels file is `{"id", "title", "body", "defects": [...], "tags", "split"}`. Only those keys and each defect's `id`, `path`, `lines`, `root_cause` and `description` are copied, so fix commits and review comments in a downloaded label are dropped. Unchanged text files go into `common` (use `--context changed` to keep only changed files for diff-only runs). Binary files and files over `--max-bytes` are left out of both trees. History contains only commits reachable from base.

To pin a dataset, record its release tag or commit as `--dataset-version`, keep the labels file and the importer command next to it, and commit the generated cases. Reports list every `source@version` and the suite hash, so two reports are only comparable when both match. Never change a case in place: add a new id instead.
