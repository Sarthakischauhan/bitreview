# Architecture

Bitreview is two services. The **worker** holds the GitHub App key, receives webhooks and publishes reviews. The **agent** holds the model key, runs the Symphony harness and reads repository snapshots. They talk over one private HTTP hop.

## System

```mermaid
flowchart LR
    GH[GitHub] -- "signed webhook" --> WH["github/webhook.py<br/>verify signature, route, queue"]
    WH --> PL["github/pipeline.py<br/>commands, config, batches"]
    PL -- "tarball, history" --> SN["github/snapshot.py"]
    SN --> VOL[("snapshots volume<br/>read-only for agent")]
    PL -- "POST /review" --> SV["agent/service.py"]
    SV --> RV["agent/review.py"]
    RV --> INV["agent/investigation.py"]
    INV --> SE["agent/session.py<br/>Symphony harness"]
    SE --> TL["tools/repository.py"]
    TL --> VOL
    SE --> LLM[(Model provider)]
    PL -- "COMMENT review" --> GH
```

## One pull request event

```mermaid
sequenceDiagram
    participant G as GitHub
    participant W as Webhook
    participant P as Pipeline
    participant A as Agent
    G->>W: pull_request synchronize
    W->>W: check X-Hub-Signature-256
    W-->>G: 202 Accepted
    W->>P: queued job, same PR coalesced
    P->>G: installation token, PR, comments, files
    P->>P: commands, .bitreview.json, incremental scope, batches
    P->>G: tarballs for base and head
    loop each batch
        P->>A: POST /review with patches, rules, guidance, snapshot ids
        A-->>P: summary, comments, rejected, coverage
    end
    P->>G: recheck head, then one COMMENT review
```

## Agent loop

```mermaid
flowchart TD
    IN[Patches, rules, guidance, rejected feedback] --> S{Snapshot usable?}
    S -- no --> D[Diff review: find, then challenge] --> PUB
    S -- yes --> PLAN["Plan: intent, changed symbols,<br/>invariants, risks"]
    PLAN -- invalid --> D
    PLAN --> INVg["Investigate with tools,<br/>one hypothesis at a time"]
    INVg --> G{Evidence from files<br/>actually read?}
    G -- no --> R1[Rejected: insufficient evidence]
    G -- yes --> VER["Verify in a fresh session:<br/>guards, intent, base behavior, duplicates"]
    VER --> V{Verdict}
    V -- supported --> M[Merge by root cause, rank by impact]
    V -- other --> R2[Rejected with reason]
    M --> PUB["Publish: added lines only, severity floor,<br/>suggestions, max 3 per batch"]
```

| Stage | Tools | Turns | Tool calls | Time |
| --- | --- | ---: | ---: | ---: |
| Plan | none | 2 | none | 40 s |
| Investigate | 7 repository tools | 16 | 40 | 120 s |
| Verify | 7 repository tools | 12 | 24 | 60 s |

## Repository tools

```mermaid
flowchart LR
    M[Model] --> T{Tool call}
    T --> RF[read_file]
    T --> SC[search_code]
    T --> FR[find_references]
    T --> FC[find_callers]
    T --> RB[read_base_version]
    T --> GHI[git_history]
    T --> RT[find_related_tests]
    RF & SC & FR & FC & RB & GHI & RT --> B["Guard: inside snapshot, not excluded,<br/>no symlinks or binaries, byte and call budget"]
    B --> O["Excerpt with path@head:line"]
    O --> M
```

## Package boundaries

```mermaid
flowchart TB
    subgraph WI["worker image"]
        GHP[bitreview.github] --> CFG[bitreview.config]
    end
    subgraph AI["agent image"]
        AG[bitreview.agent] --> TO[bitreview.tools]
    end
    GHP --> CT[bitreview.contract]
    AG --> CT
    TO --> CT
    EV[bitreview.eval] --> AG
    EV --> CFG
    GHP -. "HTTP only" .-> AG
```

`tests/test_boundaries.py` fails the build if the worker imports the agent, the agent imports GitHub code, tools reach beyond `contract`, anything imports `eval`, or any import cycle appears.

## Evaluation

```mermaid
flowchart LR
    C[eval/cases] --> R["bitreview.eval.replay"]
    R -- "diff or tools mode" --> RV[agent/review.py]
    RV --> CA[("cassettes:<br/>record or replay")]
    R --> GR["bitreview.eval.grade"] --> REP[report.json]
    REP --> CMP["bitreview.eval.compare<br/>A vs B"]
```

## Inside one harness session

Each stage is one fresh Symphony `CoreHarness` session built by `agent/session.py`. Nothing carries over between stages except the JSON the pipeline passes on, so the verifier never sees the investigator's reasoning.

```mermaid
flowchart TD
    START["session.complete(stage)"] --> K{Cassette mode}
    K -- replay --> REC[(Recorded result)]
    K -- "live or record" --> H["CoreHarness: system prompt + JSON input + tool schemas"]
    H --> MOD[Model turn]
    MOD --> Q{Tool calls?}
    Q -- yes --> EX["Run up to 3 tools in parallel,<br/>clip each result to 32k chars"]
    EX --> LIM{Turn, call or time<br/>budget left?}
    LIM -- yes --> MOD
    LIM -- no --> OUT
    Q -- "no, final text" --> OUT["output_text, tool_calls, usage, elapsed"]
    OUT --> SAVE[("Save cassette when recording")]
    OUT --> TR["trace: per-stage log for the eval runner"]
    REC --> TR
```
