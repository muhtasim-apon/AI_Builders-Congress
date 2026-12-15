# Model cards

A model may not be referenced in code until it has a card here (CLAUDE.md).

| Card | Status | Risk tier | Owner |
|---|---|---|---|
| [disease-classifier](disease-classifier.md) | v0 trained 15 Dec (test macro-F1 0.911); shadow only, off by default | High (drives farmer action) | Taeen / Apon | <!-- honesty-ok: measured by `make ml-train`, ml/reports/eval/classifier-v0.json -->
| [outbreak-risk](outbreak-risk.md) | Rules v1 specified; ML later | High (public alerts) | Taeen / Apon |
| [advisory-llm](advisory-llm.md) | Specification | High (safety advice) | Raisa / Salwa |

Sections every card has: intended use · out-of-scope · data · method · evaluation (targets vs
measured) · per-group results · limitations · ethical considerations · versioning.
