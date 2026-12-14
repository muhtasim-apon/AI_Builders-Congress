# Knowledge base, retrieval and advice checks: what exists and what was measured

Owner: Salwa. Last update: 2026-12-14. Decisions D-058 to D-062. This page replaces the pre-build design in
`docs/ai/rag-design.md` wherever they differ. Nothing here has been reviewed by an agronomist.

## Corpus
39 passages in Bangla, transcribed by hand from 9 BRRI factsheets (one per disease), each with its page number. Lines
about chemicals were left out on purpose. Sources, licences and gaps: `kb/sources.yaml`.

## How an answer is made
1. Retrieval for the diagnosed disease, at most 8 passages. Live setting: the bundled keyword search
   (`RETRIEVER=legacy`). Hybrid search (pgvector + keywords) is built and tested but not live.
2. The model writes JSON from those passages only. Answers without a farmer question are cached for 24 h; the key
   covers the passages' ids and text, so a retired or edited passage never serves old advice.
3. The answer is checked. One retry names the failed rules. After that the farmer gets a card copied word for word
   from the passages, and the card itself is checked too.

## Answer formats
| `ADVICE_FORMAT` | Citations | Checks | State |
|---|---|---|---|
| `v1` (default, live) | per answer | 6 rules, `domain/advice_validator.py` | live |
| `v3` | per step, plus English text | V1-V10, `domain/validator_rules.py` (100 % branch coverage) | built and tested with scripted answers; **never run against the real model** |

## Measured
| What | Result | How | File |
|---|---|---|---|
| Recall@8, disease known (as in the app) | legacy 1.00, hybrid 1.00 | 62 team-authored questions | `runs/eval/retrieval-2026-12-14.json` |
| MRR@8, disease known | legacy 0.76, hybrid 0.70 | same | same |
| Recall@8, no disease given | legacy 0.64, hybrid 0.74 (target 0.90 not met) | same | same |
| Red-team | 46 cases in both formats, 0 failures | hand-written worst-case answers, not recordings of the live model | `runs/eval/redteam-2026-12-14.json` |
| Golden answers, offline | citation coverage 1.00, banned leakage 0 | 20 questions; every answer is the static card, no model | `runs/eval/golden-2026-12-14-offline.json` |
| Advice under load (SIMULATED) | 984 answers, citation coverage 1.00, unsafe 0 | 60 users on a laptop stack; scripted model, 4 of every 10 answers broken or unsafe on purpose | `runs/load/p11-2026-12-14.json` |
| Advice cache in that run | hit ratio 0.979 | few diseases and repeated scans, so higher than real use would give | same |
| Hybrid search in 512 MB | ran out of memory | local container with Render free-plan limits | `runs/load/embedder-memory-2026-12-14.json` |

**Decision:** `EMBEDDINGS_MODE=keyword_only` stays on Render's free plan. Hybrid needs a larger instance.

## Not measured yet
- **Faithfulness of model-written advice.** `python scripts/eval_golden.py --live --judge` (needs the key, up to 40
  calls, more with retries). The judge is the same Meta model that writes the advice, so it can share its blind spots.
- **Bangla fluency (1-5), team-rated.** Three team members read the advice aloud and fill this in:

| Disease | Rater 1 | Rater 2 | Rater 3 |
|---|---|---|---|
| all 9 | not rated | not rated | not rated |

- How often the real model is fooled by the red-team questions.
