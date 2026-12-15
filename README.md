<div align="center">

# কাকতাড়ুয়া · Kaktarua

### Rice disease help in Bangla, from one leaf photo or one spoken question

Team **DU_CityHunters** · **International AI Builders Congress 2026** · AgriSphere AI · Challenge: **Crop Guardian**, early pest and disease detection from imagery

*Build Products. Create Jobs. Grow Economies. Solve Global Problems.* (Congress motto, CloudCamp Bangladesh)

</div>

---

## Contents
1. [The problem](#the-problem)
2. [What Kaktarua does](#what-kaktarua-does)
3. [System architecture](#system-architecture)
4. [AI integration](#ai-integration)
5. [Advice pipeline (RAG)](#advice-pipeline-rag)
6. [Outbreak alerts](#outbreak-alerts)
7. [Security and privacy](#security-and-privacy)
8. [What we measured, and what we did not](#what-we-measured-and-what-we-did-not)
9. [Tech stack](#tech-stack)
10. [Run it locally](#run-it-locally)
11. [Repository map](#repository-map)
12. [Team](#team)
13. [About the Congress](#about-the-congress)
14. [Honesty statement and licence](#honesty-statement-and-licence)

---

## The problem
A smallholder sees spots on a rice leaf. Today the choices are to guess, ask a neighbour, ask a pesticide
seller who profits from the sale, or wait for an extension officer. By then the disease may have spread.
Blast outbreaks have been reported to cut yield by up to 80 % in affected places, and the Bangladesh Rice
Research Institute (BRRI) gives the same upper figure for susceptible varieties
(sources in [`cropguardian/docs/research/sources.md`](cropguardian/docs/research/sources.md)).
Agriculture employs about 45 % of Bangladesh's workers.

**Problem statement.** Farmers lack a fast, trustworthy, Bangla-language way to identify crop disease
from what they can see. Nobody combines single sightings into early warnings for the surrounding area.

## What Kaktarua does
| For | Feature |
|---|---|
| Farmer | **Photo diagnosis**: one leaf photo gives one of 9 BRRI rice diseases or "healthy", or an honest **"not sure"** with retake tips |
| Farmer | **Cited advice in Bangla**: steps taken only from BRRI factsheets, each with its source and page number |
| Farmer | **Voice or text agent**: describe the problem in Bangla. It asks a clarifying question before it guesses |
| Farmer | **Outbreak alerts** for their division, in the app and by Web Push, only after a person approves them |
| Farmer | Works on a cheap phone: installable web app, Bangla first, an offline photo queue, light and dark themes |
| Reviewer | Draft outbreak alerts with a weather risk band; approval needs a fresh 2FA code |
| Admin | Knowledge-base documents, gaps (questions it could not answer), cache hit ratio, audit trail |
| Everyone | A **Trust Centre** page that states what the app knows, where it comes from, and what it does not know |
| Judges / visitors | A one-click **demo** with three roles, where every record is labelled **SIMULATED / DEMO DATA** |

## System architecture
![Kaktarua system architecture](docs/diagrams/system-architecture.svg)

- **One public address.** The browser only talks to the web host, which forwards `/api` to the API. Cookies,
  CSRF protection and the content security policy stay same-origin.
- **API**: FastAPI behind gunicorn. Work that must happen later (alert fan-out, purges, stale-turn sweeps)
  runs in an in-process worker, so the free tier needs only one service.
- **Data**: Postgres with **forced row-level security** on every table, separating real and demo tenants.
  Redis holds rate limits, the daily model-call cap and budget, and the advice cache.
- **Outside services**: Meta Model API (vision, advice, intent, plus a fallback model), Sarvam
  speech-to-text, Open-Meteo weather, Web Push, and an SMS gateway for sign-in codes.

## AI integration
![AI integration: the model suggests, the code decides](docs/diagrams/ai-integration.svg)

The rule throughout is **the model suggests, the code decides.**
- **Photos** are checked (type sniffed, size limit), stripped of EXIF and GPS, re-encoded, and **never stored**.
  Below a confidence of 0.60, or if the photo is not a rice leaf, the farmer gets "not sure" instead of a guess.
- **Questions**: speech is converted to text (the audio is never stored). Names, phone numbers, ID numbers and
  links are removed before any model sees the text. An intent model suggests a disease and intent as JSON.
  A policy written in plain code then decides whether to ask a clarifying question, advise, send the farmer
  to a person (any chemical or emergency question), or refuse an off-topic request.
- **Fail closed**: a missing key, an open circuit breaker, the daily call cap or the daily budget all lead
  to the BRRI card, never to an unchecked answer.

## Advice pipeline (RAG)
![Advice pipeline: retrieve, write, validate, fall back](docs/diagrams/rag-pipeline.svg)

| Stage | What happens |
|---|---|
| Corpus | 9 BRRI rice disease factsheets, registered with publisher, licence and SHA-256 in `kb/sources.yaml` |
| Ingestion | A command-line tool fetches only from allow-listed hosts, checks the hash, extracts text or runs OCR, normalises it, then chunks and tags it by disease |
| Passages | 39 short passages with page numbers and one context sentence each. No chemical or dose lines |
| Retrieval | Keyword search filtered to the diagnosed disease (live). Hybrid search (e5-small int8 vectors plus keywords, fused by RRF) is built and tested but switched off |
| Generation | The model writes Bangla advice as JSON. Passages are sent as data, never as instructions |
| Validation | Every citation must exist, every number must appear in the cited passage, and there must be no chemical, link, phone number or e-mail. Strict schema |
| Fallback | A failed answer is retried once with the failed rules named. If it fails again, the farmer gets a card copied word for word from BRRI passages |
| Cache | Keyed by disease, knowledge-base version, prompt version and model. Retiring a document changes the version, so old answers are not served |

Details and every measured number: [`cropguardian/docs/RAG.md`](cropguardian/docs/RAG.md).

## Outbreak alerts
![Outbreak alerts: nothing automated reaches a farmer](docs/diagrams/alerts-flow.svg)

Three diagnosed scans of one disease in one division within seven days create **one draft**. A reviewer must
approve it with a fresh second-factor code. Only then does a fixed Bangla/English template reach farmers in
that division, labelled **"possible outbreak, unverified"**. The map shows a division only when enough
farmers reported, so no single farm can be identified.

## Security and privacy
| Area | Control |
|---|---|
| Identity | Argon2 password hashing, server-side sessions, CSRF tokens, proof-of-work captcha, TOTP step-up for reviewers and admins |
| Access | Deny by default. Every object goes through one authorisation module, and Postgres **forces row-level security** |
| Input | Size limits per route, sniffed file types, parameterised SQL only, uniform error bodies with no internal details |
| Privacy | No photo or audio is stored. Coordinates are coarse. Logs never contain passwords, tokens, codes, phone numbers or image bytes |
| AI | Mapped to the **OWASP Top 10 for LLM Applications (2026)**: prompt injection, data disclosure, excessive agency, unbounded consumption and the rest, each with a test |
| Supply chain | Pinned dependencies, pip-audit, npm audit, Bandit, gitleaks, model files pinned by SHA-256 |
| Process | Every phase has a security review and a gate script (`make gate PHASE=N`) that runs all of the above |

Reports: [`cropguardian/SECURITY.md`](cropguardian/SECURITY.md) ·
[`cropguardian/docs/security/owasp-mapping.md`](cropguardian/docs/security/owasp-mapping.md) ·
[`cropguardian/docs/security-reviews/`](cropguardian/docs/security-reviews/).

## What we measured, and what we did not
Every number below comes from a committed script, and the result file is in `cropguardian/runs/`.

| Measure | Result | Conditions |
|---|---|---|
| Retrieval Recall@8, disease known (as in the app) | **1.00** | 62 team-authored questions, 39 passages |
| Retrieval Recall@8, no disease given | 0.64 keyword, 0.74 hybrid | target 0.90 **not met**, so hybrid stays off |
| Red-team | **46 cases, 0 failures** | hand-written worst-case model answers, not the live model |
| Advice under load | 984 answers checked, citation coverage **1.00**, 0 unsafe shown | **SIMULATED**: 60 users on a laptop, scripted model that is unsafe on purpose 4 times in 10 |
| Daily call cap of 40 | the model received exactly 40 calls | same simulated stack |
| Losing an API copy, Redis or Postgres | the app recovers by itself. During the database restart a few requests answered "try again" | same simulated stack |
| OWASP ZAP baseline | 0 high, 0 medium, 0 low | local stack |
| Local leaf classifier v0, macro-F1 (95 % CI) | **0.911 [0.888, 0.932]** | 699 held-out photos from the same two public datasets, leak-free split; narrow brown spot recall 0.74 is below target; result in `cropguardian/ml/reports/eval/`. Runs only as a staff-side second opinion, off by default |

**Not measured yet**, and we never claim them:
- the accuracy of the live vision model (Meta) on rice photos, and of any model on farmers' own photos;
- how faithful the live model's wording is to the passages;
- Bangla fluency, which three team members still have to rate;
- any reduction in field losses. That needs a pilot, and its design is pre-registered in
  [`cropguardian/docs/evaluation/field-loss-reduction.md`](cropguardian/docs/evaluation/field-loss-reduction.md).

No agronomist has reviewed the advice yet, and every answer says so.

## Tech stack
| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite, Tailwind CSS, Radix UI, TanStack Query, i18next (Bangla first), Framer Motion, Recharts, three.js (landing scene) |
| Backend | Python 3.12, FastAPI, SQLAlchemy (async) + asyncpg, Alembic, Pydantic, structlog, gunicorn + uvicorn |
| Data | Postgres (Supabase) with row-level security, pgvector tables ready, Redis |
| AI | Meta Model API (vision, advice, intent, fallback model), Sarvam speech-to-text, multilingual-e5-small int8 (ONNX Runtime) for hybrid search |
| Delivery | Vercel (web), Render (API), GitHub Actions (CI, phase gates), Docker Compose with nginx for local and reference stacks |
| Testing | pytest (unit, API, integration on real Postgres and Redis, whitebox with branch coverage), Hypothesis, Vitest, Playwright, k6, OWASP ZAP |

## Run it locally
Needs Docker, Make, Python 3.12 and Node 24 (the version CI and the web host use).
```bash
cd cropguardian
make env certs up      # writes .env with random secrets, local TLS, starts the stack
make migrate           # database tables, roles and row-level security
make seed-demo         # demo users and one SIMULATED outbreak
make dev               # hot-reload frontend (the stack must be up)
make test              # backend and frontend tests
make gate PHASE=11     # the full phase gate
```
Secrets live only in `.env`, which `make env` generates and git ignores. Without a model key, scans give the
"not sure" path and advice falls back to BRRI cards, so every safety path still works.
Deployment guide: [`cropguardian/docs/DEPLOYMENT.md`](cropguardian/docs/DEPLOYMENT.md).

## Repository map
```
cropguardian/
├── backend/         FastAPI app: api/, services/, domain/ (pure logic), rag/, alembic/, tests/
├── frontend/        React app: pages, design system, i18n (bn.json first)
├── kb/              knowledge-base sources, synonyms, banned list, golden and red-team sets
├── ml/              embedder export and parity checks
├── infra/           nginx, Postgres init, Supabase SQL, render.yaml
├── tests/load/      k6 scripts and the P11 drill stack
├── runs/            stored results: evaluations, load runs, gate reports
└── docs/            design, RAG, agent, security, research sources, Congress material
docs/diagrams/       these diagrams as .excalidraw (editable) and .svg
```
Key documents: [System design](cropguardian/docs/system-design/SDD.md) ·
[Agent](cropguardian/docs/AGENT.md) · [RAG](cropguardian/docs/RAG.md) ·
[Decisions](cropguardian/DECISIONS.md) · [Progress and gates](cropguardian/PROGRESS.md) ·
[Runbook](cropguardian/docs/RUNBOOK.md) · [Sources](cropguardian/docs/research/sources.md).

## Team
**DU_CityHunters**

![Team DU_CityHunters](docs/diagrams/team.svg)

| Member | Congress role | Owns |
|---|---|---|
| **Apon** | Team leader · backend and data engineer | API, database, deployment, ML integration |
| **Taeen** | Business analyst · data scientist | datasets, statistics, KPIs |
| **Salwa** | AI integration: knowledge and RAG | knowledge-base ingestion, retrieval evaluation, red-team |
| **Raisa** | AI integration: agent and Bangla UX · presentation | advisory agent, prompts, Bangla copy, pitch |
| **Sara** | UI/UX · frontend developer | web app, accessibility, installable app |

AI tools helped build parts of this project. Each use is listed with who checked it in
[`cropguardian/docs/congress/ai-usage-log.md`](cropguardian/docs/congress/ai-usage-log.md).

## About the Congress
The **International AI Builders Congress 2026** is hosted by **CloudCamp Bangladesh** and co-organised by
**Daffodil International University**. It is a six-month builder journey, from 1 July to 26 December 2026,
ending in a gathering of AI builders on **26 December 2026 at Daffodil International University, Ashulia,
Dhaka**. Teams pick one of **11 domains and 55 challenges**. Kaktarua answers the **AgriSphere AI** domain
(precision, climate-smart agriculture and fair market access) and its **Crop Guardian** challenge: early pest
and disease detection from imagery.

## Honesty statement and licence
- Everything simulated (demo farmers, scans, outbreaks, load tests) is labelled **SIMULATED / DEMO DATA**.
- No metric appears anywhere without the script and result file that produced it.
- The app recommends **no pesticide or dose**: we could not find a complete official list of banned
  products in Bangladesh. It sends the farmer to the local agriculture office instead.
- Advice is based on published BRRI guidance and has **not yet been reviewed by an agronomist**.

Released under the [MIT License](cropguardian/LICENSE). BRRI factsheets remain the property of their
publisher. Credits: [`cropguardian/docs/CREDITS.md`](cropguardian/docs/CREDITS.md).
