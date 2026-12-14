# Phase 11 — Hardening (Apon, built 2026-12-14)

Skills loaded: cropguardian-safety. Decisions D-056.

| Gantt item | What exists now | Status |
|---|---|---|
| Query-count tests | `tests/api/test_query_counts.py`: 6 list endpoints, statement count fixed as rows grow, ≤ 12 | passing |
| k6 load | `tests/load/k6/{smoke,read_mix,decision_race}.js`, `make load`; refuses hosted free-tier hosts; rate limits unchanged | written, syntax-checked; **not run** (k6 not installed here) |
| Chaos | `infra/chaos/chaos.sh`, `make chaos` (kill one of 3 api replicas during read_mix) | written; **not run** |
| ZAP | `infra/zap/rules.tsv`, `make zap` (baseline + OpenAPI scan) | written; **not run** |
| OWASP Top 10 + LLM Top 10 | `docs/security/owasp-mapping.md`, every row → control + test | done |
| Capacity table | `docs/RUNBOOK.md` → *Capacity*, measured numbers only | empty until a real run |
| Gate | `make gate PHASE=6/8/11` run the new suites; P11 checks the k6/chaos/ZAP files exist but never reports their results | done |

## Salwa's part, 25-27 Oct (done by Claude for Apon, 14 Dec 2026, D-063)

| Gantt item | Result |
|---|---|
| Query counts, cache keying, fallback paths, provider switch | tests pass; every ladder rung forced (`docs/RUNBOOK.md`) |
| Embedder memory decision | out of memory at 512 MB, so `keyword_only` stays |
| LLM Top 10 | 2026 edition, `docs/security/owasp-mapping.md` |
| Advice under k6, budget cap | 7 of 7 drills pass: `runs/load/p11-2026-12-14.json` |
| `docs/RAG.md` results | measured rows added; faithfulness and fluency **not measured** |

Not done: 100 users for 10 minutes, the 30-minute soak, Lighthouse, stateful schemathesis.
