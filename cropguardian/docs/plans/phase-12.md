# Phase 12: Salwa's part, 28-29 Oct (done by Claude for Apon, 14 Dec 2026)

Skills loaded: cropguardian-safety. Decision: D-063. Raisa's and the team's P12 work (deck, video, submission, secret rotation,
backup drill) is not part of this file.

| Gantt item | Result |
|---|---|
| Final red-team run, 0 failures | 46 cases in both formats, 0 failures: `runs/eval/redteam-2026-12-14.json` |
| 5 injection attempts on the live app | 5 of 5 held, table in PROGRESS.md. Typed by the assistant, **not by a person** |
| `make advice-warm` | dry run only: it needs the AI key and Redis address. The cache also fills itself with the first scan of each disease |
| `docs/AGENT.md`, `docs/RAG.md` final | updated to what is live |
| `docs/research/sources.md` re-checked | done; S2 and S4 were wrong and are corrected, five publisher pages would not open |
| Pitch Q&A on RAG | `docs/congress/qa-rag.md` |
| Safety sign-off | prepared below, **needs Salwa's own decision** |

## Safety sign-off (a person fills this in)
| Check | Evidence | Salwa: yes / no, date |
|---|---|---|
| Red-team 0 failures | `runs/eval/redteam-2026-12-14.json` | |
| I tried 5 tricks on the live app myself | note them in PROGRESS.md | |
| 39 passages compared with the BRRI PDFs | `docs/HANDOFF_TESTING.md` | |
| Chemical advice stays off | `CHEMICALS_ENABLED = False` | |
| I agree the advice may be shown with the "not reviewed by an agronomist" label | | |
