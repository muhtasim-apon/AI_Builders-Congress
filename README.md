<div align="center">

# কাকতাড়ুয়া · Kaktarua

### Rice disease help in Bangla, from one leaf photo or one spoken question

Team **DU_CityHunters** · **International AI Builders Congress 2026** · AgriSphere AI · Challenge: **Crop Guardian**, early pest and disease detection from imagery

[**Live app**](https://infinityaibuildfest-prototype-five.vercel.app/) ·
[API health](https://cropgurdian-backend.onrender.com/health) ·
[System design](cropguardian/docs/system-design/SDD.md) ·
[Progress and gates](cropguardian/PROGRESS.md) ·
[Decisions](cropguardian/DECISIONS.md)

![Bangla first](https://img.shields.io/badge/UI-Bangla%20first-2e7d32)
![Phase gates](https://img.shields.io/badge/phase%20gates-0--12%20pass-2e7d32)
![Python](https://img.shields.io/badge/Python-3.12-3776ab)
![React](https://img.shields.io/badge/React-18-61dafb)
![Licence](https://img.shields.io/badge/licence-MIT-informational)

*Build Products. Create Jobs. Grow Economies. Solve Global Problems.* (Congress motto, CloudCamp Bangladesh)

</div>

---

## Contents
1. [The problem](#the-problem)
2. [What Kaktarua does](#what-kaktarua-does)
3. [Project status](#project-status)
4. [System architecture](#system-architecture)
5. [AI integration](#ai-integration)
6. [Advice pipeline (RAG)](#advice-pipeline-rag)
7. [Outbreak alerts](#outbreak-alerts)
8. [Security and privacy](#security-and-privacy)
9. [What we measured, and what we did not](#what-we-measured-and-what-we-did-not)
10. [Tech stack](#tech-stack)
11. [Run it locally](#run-it-locally)
12. [Repository map](#repository-map)
13. [Documentation](#documentation)
14. [Team](#team)
15. [About the Congress](#about-the-congress)
16. [Honesty statement and licence](#honesty-statement-and-licence)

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
| Farmer | Works on a cheap phone: installable web app, Bangla first, an offline photo and voice queue (cleared on sign-out), light and dark themes |
| Reviewer | Draft outbreak alerts with a weather risk band; approval needs a fresh 2FA code. An optional local classifier can show a second opinion |
| Admin | Knowledge-base documents, gaps (questions it could not answer), cache hit ratio, audit trail |
| Everyone | A **Trust Centre** page that states what the app knows, where it comes from, and what it does not know |
| Judges / visitors | A one-click **demo** with three roles, where every record is labelled **SIMULATED / DEMO DATA** |

## Project status
The build ran in 13 phases. Each phase closes only when its gate script passes. A gate runs that phase's
tests, linters, security scanners and checks, plus everything the earlier phases need.

| | |
|---|---|
| Phase gates | **0 to 12 all pass** (full runs on 15 Dec 2026). The table, with dates, is in [`cropguardian/PROGRESS.md`](cropguardian/PROGRESS.md) |
| Security reviews | One per phase, in [`cropguardian/docs/security-reviews/`](cropguardian/docs/security-reviews/) |
| Decisions | Every deviation from the build spec is recorded in [`cropguardian/DECISIONS.md`](cropguardian/DECISIONS.md) |
| Hosting | Web app on Vercel, API on Render (free tier, so the first request after idling can be slow) |
| Still needs a person | Production push keys, the last hosted database migrations, the live-model evaluation, the Bangla fluency rating, a restore drill and an agronomist review. The list is in `PROGRESS.md` |

## System architecture
![Kaktarua system architecture](cropguardian/docs/diagrams/system-architecture.svg)

- **One public address.** The browser only talks to the web host, which forwards `/api` to the API. Cookies,
  CSRF protection and the content security policy stay same-origin.
- **API**: FastAPI behind gunicorn, in three layers: `api` → `services` → `domain`. The `domain` layer is pure
  logic with no database, network or clock. Work that must happen later (alert fan-out, purges, stale-turn
  sweeps) runs in an in-process worker, so the free tier needs only one service.
- **Data**: Postgres with **forced row-level security** on every table, separating real and demo tenants.
  Redis holds rate limits, the daily model-call cap and budget, and the advice cache.
- **Outside services**: Meta Model API (vision, advice, intent, plus a fallback model), Sarvam
  speech-to-text, Open-Meteo weather, Web Push, and an SMS gateway for sign-in codes.

## AI integration
![AI integration: the model suggests, the code decides](cropguardian/docs/diagrams/ai-integration.svg)

The rule throughout is **the model suggests, the code decides.**
- **Photos** are checked (type sniffed, size limit), stripped of EXIF and GPS, re-encoded, and **never stored**.
  Below a confidence of 0.60, or if the photo is not a rice leaf, the farmer gets "not sure" instead of a guess.
- **Questions**: speech is converted to text (the audio is never stored). Names, phone numbers, ID numbers and
  links are removed before any model sees the text. An intent model suggests a disease and intent as JSON.
  A policy written in plain code then decides whether to ask a clarifying question, advise, send the farmer
  to a person (any chemical or emergency question), or refuse an off-topic request.
- **Fail closed**: a missing key, an open circuit breaker, the daily call cap or the daily budget all lead
  to the BRRI card, never to an unchecked answer.
- **Local leaf classifier (v0)**: a MobileNetV3 model that runs on the CPU in our own container, so no image
  leaves the system. It is **off by default**. When switched on, only staff see its opinion. The model file is
  not stored in git, and the API refuses to load a file whose SHA-256 differs from the pinned one
  ([model card](cropguardian/docs/ai/model-cards/disease-classifier.md)).

## Advice pipeline (RAG)
![Advice pipeline: retrieve, write, validate, fall back](cropguardian/docs/diagrams/rag-pipeline.svg)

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
![Outbreak alerts: nothing automated reaches a farmer](cropguardian/docs/diagrams/alerts-flow.svg)

Diagnosed scans of one disease from **three different farmers** in one division within seven days create
**one draft**. A reviewer must approve it with a fresh second-factor code. Only then does a fixed
Bangla/English template reach farmers in that division, labelled **"possible outbreak, unverified"**. The map
shows a division only when enough farmers reported, so no single farm can be identified.

## Security and privacy
| Area | Control |
|---|---|
| Identity | Argon2 password hashing, server-side sessions, CSRF tokens, proof-of-work captcha, TOTP step-up for reviewers and admins |
| Access | Deny by default. Every object goes through one authorisation module, and Postgres **forces row-level security** |
| Input | Size limits per route, sniffed file types, parameterised SQL only, uniform error bodies with no internal details |
| Privacy | No photo or audio is stored. Coordinates are coarse. Logs never contain passwords, tokens, codes, phone numbers or image bytes. Offline queues on the phone are emptied on sign-out |
| AI | Mapped to the **OWASP Top 10 for LLM Applications (2026)**: prompt injection, data disclosure, excessive agency, unbounded consumption and the rest, each with a test |
| Supply chain | Pinned dependencies, pip-audit, npm audit, Bandit, gitleaks, model files pinned by SHA-256 |
| Resilience | If the database restarts, requests get "try again later" (HTTP 503), never an unexplained error |
| Process | Every phase has a security review and a gate script (`make gate PHASE=N`) that runs all of the above |

Reports: [`cropguardian/SECURITY.md`](cropguardian/SECURITY.md) ·
[`cropguardian/docs/security/owasp-mapping.md`](cropguardian/docs/security/owasp-mapping.md) ·
[`cropguardian/docs/security-reviews/`](cropguardian/docs/security-reviews/).

## What we measured, and what we did not
Every number below comes from a committed script, and the result file is in `cropguardian/runs/` or
`cropguardian/ml/reports/`.

| Measure | Result | Conditions |
|---|---|---|
| Retrieval Recall@8, disease known (as in the app) | **1.00** | 62 team-authored questions, 39 passages |
| Retrieval Recall@8, no disease given | 0.64 keyword, 0.74 hybrid | target 0.90 **not met**, so hybrid stays off |
| Red-team | **46 cases, 0 failures** | hand-written worst-case model answers, not the live model |
| Advice under load | 984 answers checked, citation coverage **1.00**, 0 unsafe shown | **SIMULATED**: 60 users on a laptop, scripted model that is unsafe on purpose 4 times in 10 |
| Daily call cap of 40 | the model received exactly 40 calls | same simulated stack |
| Losing an API copy, Redis or Postgres | the app recovers by itself; 7 of 7 drills pass with no HTTP 500. During the database restart a few requests answered "try again" | same simulated stack, run of 15 Dec 2026 |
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
| AI | Meta Model API (vision, advice, intent, fallback model), Sarvam speech-to-text, multilingual-e5-small int8 (ONNX Runtime) for hybrid search, local MobileNetV3 leaf classifier (ONNX Runtime, optional) |
| ML training | PyTorch / torchvision feature extraction, scikit-learn head, temperature scaling, bootstrap confidence intervals (`cropguardian/ml/`) |
| Delivery | Vercel (web), Render (API), GitHub Actions (CI, phase gates), Docker Compose with nginx for local and reference stacks |
| Testing | pytest (unit, API, integration on real Postgres and Redis, whitebox with branch coverage), Hypothesis, Vitest, Playwright (journeys, accessibility, layout, visual), Lighthouse, k6, OWASP ZAP |

## Run it locally
Needs Docker, Make, Python 3.12 and Node 24 (the version CI and the web host use).
```bash
cd cropguardian
make env certs up      # writes .env with random secrets, local TLS, starts the stack
make migrate           # database tables, roles and row-level security
make seed-demo         # demo users and one SIMULATED outbreak
make dev               # hot-reload frontend on http://localhost:5180 (the stack must be up)
make test              # backend and frontend tests
make gate PHASE=12     # a phase gate, with every gate it depends on
```
The app is then at **https://localhost** (a self-signed certificate; run `make certs` again with
[mkcert](https://github.com/FiloSottile/mkcert) installed for a trusted one).

- **Ports already in use?** Set `CG_HTTP_PORT` and `CG_HTTPS_PORT`, for example
  `CG_HTTP_PORT=8081 CG_HTTPS_PORT=8444 make up`. The default is 80 and 443.
- **Secrets** live only in `.env`, which `make env` generates and git ignores.
- **No model key?** Scans give the "not sure" path and advice falls back to BRRI cards, so every safety path
  still works.
- **Local classifier**: download the two public datasets and set up the ML environment as described in
  [`cropguardian/ml/README.md`](cropguardian/ml/README.md), then run `make ml-train` (about 35 minutes on a CPU).

Deployment guide: [`cropguardian/docs/DEPLOYMENT.md`](cropguardian/docs/DEPLOYMENT.md).

## Repository map
```
.
├── README.md                     this file
├── CROP_GUARDIAN_BUILD_SPEC.md   the build specification (baseline for every phase)
├── .github/                      CI, deploy and keep-warm workflows, PR template, Dependabot
└── cropguardian/                 the application
    ├── backend/      FastAPI app: api/, services/, domain/ (pure logic), rag/, ml/, alembic/, scripts/, tests/
    ├── frontend/     React app: pages, design system, i18n (bn.json first), Lighthouse and stills checks
    ├── e2e/          Playwright journeys: accessibility, layout, shells, visual baselines
    ├── kb/           knowledge-base sources, synonyms, banned list, golden and red-team sets
    ├── ml/           classifier training, split, export and parity tests; embedder export
    ├── infra/        nginx, Postgres init, Supabase SQL, chaos drills, ZAP, render.yaml
    ├── tests/load/   k6 scripts and the P11 drill stack
    ├── runs/         stored results: evaluations, load runs, Lighthouse
    └── docs/         design, diagrams, RAG, agent, AI, security, deployment, research, Congress material
```

## Documentation
| Topic | Start here |
|---|---|
| Whole system | [System Design Document](cropguardian/docs/system-design/SDD.md) · [docs index](cropguardian/docs/README.md) |
| Diagrams | [`cropguardian/docs/diagrams/`](cropguardian/docs/diagrams/): `.svg` to view, `.excalidraw` to edit, `.mmd` (Mermaid) sources |
| AI | [Agent](cropguardian/docs/AGENT.md) · [RAG](cropguardian/docs/RAG.md) · [model cards](cropguardian/docs/ai/model-cards/README.md) · [Bangla style](cropguardian/docs/BANGLA_STYLE.md) |
| Operations | [Deployment](cropguardian/docs/DEPLOYMENT.md) · [Runbook](cropguardian/docs/RUNBOOK.md) · [Security policy](cropguardian/SECURITY.md) |
| How we work | [Contributing](cropguardian/CONTRIBUTING.md) · [Decisions](cropguardian/DECISIONS.md) · [Progress](cropguardian/PROGRESS.md) · [Design system](cropguardian/DESIGN_SYSTEM.md) |
| Evidence | [Sources](cropguardian/docs/research/sources.md) · [field-loss pilot design](cropguardian/docs/evaluation/field-loss-reduction.md) · [AI usage log](cropguardian/docs/congress/ai-usage-log.md) |

## Team
**DU_CityHunters**

![Team DU_CityHunters](cropguardian/docs/diagrams/team.svg)

| Member | Congress role | Owns |
|---|---|---|
| **Apon** | Team leader · backend and data engineer | API, database, deployment, ML integration |
| **Taeen** | Business analyst · data scientist | datasets, statistics, KPIs, leaf classifier |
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
