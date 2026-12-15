# Crop Guardian application · কাকতাড়ুয়া (Kaktarua)

This folder holds the Kaktarua application: rice disease help in Bangla from one leaf photo or one spoken
question, with cited BRRI advice and human-approved outbreak alerts. **The project overview, architecture
diagrams, measurements and team are in the [main README](../README.md).** This page is for people working
on the code.

| | |
|---|---|
| Congress | International AI Builders Congress 2026 · AgriSphere AI · challenge **Crop Guardian** |
| Product surface | Web app only (mobile-first, installable) |
| Status | Phase gates **0 to 12 pass** (15 Dec 2026). Details and open items: [`PROGRESS.md`](PROGRESS.md) |
| Baseline | [`../CROP_GUARDIAN_BUILD_SPEC.md`](../CROP_GUARDIAN_BUILD_SPEC.md). Deviations: [`DECISIONS.md`](DECISIONS.md) |
| Working rules | [`CLAUDE.md`](CLAUDE.md) · [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`SECURITY.md`](SECURITY.md) |

## Quick start
Needs Docker, Make, Python 3.12 and Node 24.

| What | Command |
|---|---|
| Start the stack | `make env certs up`, then open **https://localhost** |
| Database tables, roles and row-level security | `make migrate` |
| Demo users and one SIMULATED outbreak | `make seed-demo` |
| Rebuild the frontend that nginx serves | `make web` |
| Hot-reload dev server | `make dev`, then open **http://localhost:5180** (it proxies `/api` to the stack) |
| Tests | `make test` |
| Security scans | `make security` |
| A phase gate (with the gates it depends on) | `make gate PHASE=N` |
| Stop | `make down` |

- **Certificate**: the local one is self-signed. Install [mkcert](https://github.com/FiloSottile/mkcert) and
  run `make certs` again for a trusted one.
- **Ports**: if 80 or 443 is taken, set `CG_HTTP_PORT` and `CG_HTTPS_PORT` (for example 8081 and 8444).
  The dev server avoids 5173 on purpose, because other Vite projects usually hold it.
- **Secrets** live only in `.env`, which `make env` generates and git ignores. Never commit it.

## Layout
```
backend/      FastAPI app: api/ → services/ → domain/ (pure logic), rag/, ml/, alembic/, scripts/ (gates), tests/
frontend/     React + Vite app; strings in src/i18n/bn.json first, then en.json
e2e/          Playwright: journeys, accessibility, layout, shells, visual baselines
kb/           knowledge-base sources, synonyms, banned list, golden and red-team sets
ml/           leaf classifier (split, train, evaluate, export) and embedder export
infra/        nginx, Postgres init, Supabase SQL, chaos drills, ZAP, render.yaml
tests/load/   k6 scripts and the P11 drill stack
runs/         committed results: evaluations, load runs, Lighthouse (gate reports are not committed)
docs/         all documentation; start at docs/README.md
```
Older folders `services/api`, `apps/web`, `prototype/`, `db/` and `automation/` come from the October design
phase. They are kept until the hosted cut-over is finished (DECISIONS.md D-002). New work goes in `backend/`
and `frontend/`.

## Where to read next
| You are… | Read |
|---|---|
| New to the project | [System Design Document](docs/system-design/SDD.md) · [docs index](docs/README.md) |
| Working on AI | [Agent](docs/AGENT.md) · [RAG](docs/RAG.md) · [model cards](docs/ai/model-cards/README.md) · [`ml/README.md`](ml/README.md) |
| Working on the web app | [Design system](DESIGN_SYSTEM.md) · [Bangla style](docs/BANGLA_STYLE.md) |
| Deploying or on call | [Deployment](docs/DEPLOYMENT.md) · [Runbook](docs/RUNBOOK.md) |
| Reviewing security | [`SECURITY.md`](SECURITY.md) · [OWASP mapping](docs/security/owasp-mapping.md) · [security reviews](docs/security-reviews/) |
| Judge or mentor | [Rubric map](docs/congress/rubric-map.md) · [demo script](docs/congress/demo-script.md) |

## Licence
MIT, see [`LICENSE`](LICENSE). Participants keep their IP (Congress §20.7).
