# docs/ — index

All Kaktarua / Crop Guardian documentation lives here. Start with the
**[System Design Document](system-design/SDD.md)**. The project overview is in the [main README](../../README.md).
The build specification ([`CROP_GUARDIAN_BUILD_SPEC.md`](../../CROP_GUARDIAN_BUILD_SPEC.md)) is the baseline.
Where older documents here disagree with it, the spec wins ([DECISIONS.md](../DECISIONS.md) D-001).

## As built (current)
| Area | Documents |
|---|---|
| System design | [SDD](system-design/SDD.md), which includes the as-built table |
| Diagrams | [`diagrams/`](diagrams/): system architecture, AI integration, RAG pipeline, alerts flow and team as `.svg` (to view) and `.excalidraw` (to edit); system architecture, data flow, deployment and ERD as Mermaid `.mmd` |
| Advisory agent and voice | [AGENT](AGENT.md) · [Bangla style guide](BANGLA_STYLE.md) |
| Retrieval and advice | [RAG](RAG.md) |
| Models | [model cards](ai/model-cards/README.md): [disease classifier](ai/model-cards/disease-classifier.md) · [advisory LLM](ai/model-cards/advisory-llm.md) · [outbreak risk](ai/model-cards/outbreak-risk.md) |
| Deployment and operations | [DEPLOYMENT](DEPLOYMENT.md) · [RUNBOOK](RUNBOOK.md) · [zero to deployment](deployment/00-zero-to-deploy.md) · [other platforms](deployment/03-other-platforms-guide.md) |
| KPIs | [definitions, formulas, owners and the report script](kpis.md) |
| Phase plans | [`plans/`](plans/): one plan per phase, written before the work |
| Security reviews | [`security-reviews/`](security-reviews/): one review per phase |
| Hand-overs | [RAG (Salwa)](HANDOFF_RAG_SALWA.md) · [testing](HANDOFF_TESTING.md) |
| Credits | [CREDITS](CREDITS.md) |

## Design references
| Area | Documents |
|---|---|
| Architecture | [overview](architecture/system-overview.md) · [data flow](architecture/data-flow.md) · [sequences](architecture/sequence-diagrams.md) · [deployment](architecture/deployment.md) · [ADRs](architecture/adr/README.md) |
| Data | [ERD and dictionary](data/erd.md) · [datasets](data/datasets.md) · [governance](data/data-governance.md) · [sovereignty](data/data-sovereignty.md) · [datasheets](datasheets/) |
| AI / ML | [vision model](ai/vision-model.md) · [statistics](ai/statistics.md) · [RAG design](ai/rag-design.md) · [agent design](ai/agent-design.md) · [eval plan](ai/eval-plan.md) · [responsible AI](ai/responsible-ai.md) |
| Security | **[checklist](security/security-checklist.md)** · [threat model](security/threat-model.md) · [OWASP mapping](security/owasp-mapping.md) · [privacy](security/privacy.md) · [audit readiness](security/audit-readiness.md) |
| Testing | [strategy](testing/test-strategy.md) · [security testing guide](testing/security-testing-guide.md) · [manual checklist P0–P2](testing/MANUAL_CHECKLIST_P0-P2.md) · [links](testing/test-links.md) · [voice agent cases](testing/voice-agent/) · [case tables](../tests/README.md) |
| Product | [PRD](product/prd.md) · [personas](product/personas.md) · [journeys](product/user-journeys.md) · [pilot protocol](product/pilot-protocol.md) |
| Research | [sources](research/sources.md) · [external resources: free datasets, knowledge, data services, models](research/external-resources.md) |
| Evaluation | [field-level loss reduction: evidence, impact model, pilot sample size](evaluation/field-loss-reduction.md) |
| Schedule | [Gantt 17–29 Oct (PDF)](plan/CropGuardian-Gantt-17-29Oct.pdf) · [Gantt 10–13 Nov (PDF)](plan/CropGuardian-Gantt-10-13Nov.pdf) |
| Congress | [rubric map](congress/rubric-map.md) · [submission checklist](congress/submission-checklist.md) · [video script](congress/video-pitch-script.md) · [demo script](congress/demo-script.md) · [RAG Q&A](congress/qa-rag.md) · [NRB log](congress/nrb-log.md) · [AI usage log](congress/ai-usage-log.md) |
| Legacy build specs | [API](../services/api/SPEC.md) · [web](../apps/web/SPEC.md) · [database](../db/SCHEMA-SPEC.md) · [CI/CD](../.github/README.md) · [vision training](../ml/vision/README.md) |
