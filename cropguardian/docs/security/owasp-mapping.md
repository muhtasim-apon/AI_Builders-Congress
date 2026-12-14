# OWASP mapping (Gantt P11; DECISIONS D-056)

Each row names the control **as built** and the test or tool that checks it. Paths are relative to
`cropguardian/backend` unless they start with `cropguardian/`. "Not run yet" means the tool is
configured but no report exists in `runs/`; nothing here claims a result that was not produced.

## OWASP Top 10 (web, 2021) — https://owasp.org/Top10
| Category | Control | Verified by |
|---|---|---|
| A01 Broken Access Control | `authorize()` + `POLICIES` on every route (deny by default, 404 to hide); Postgres FORCE RLS on every table via `app_uid()/app_role()/app_tenant()`; tenant split `real`/`demo`; simulation refuses the real tenant | `tests/security/test_authz_matrix.py` (every route × 7 principals; fails if a route has no entry), `scripts/check_rls.py`, `tests/api/test_alerts_p8_api.py`, `tests/api/test_feedback_api.py` |
| A02 Cryptographic Failures | TLS everywhere + HSTS (`core/middleware.py`); Argon2id passwords; AES-GCM with per-purpose keys for transcripts and push subscriptions; HMAC lookups instead of plaintext (`core/security.py`) | `tests/unit/test_pure_security.py`, gitleaks in CI |
| A03 Injection | SQLAlchemy bound parameters only (fixed SQL text, no f-string SQL); Pydantic `extra="forbid"` bodies; CSP header; alert text from fixed templates only | bandit (`make security`), `tests/api/test_schemathesis.py`, `tests/unit/test_alert_weather.py` (template validator) |
| A04 Insecure Design | threat model; human approval + step-up before any alert reaches a farmer; abstain / static card on low confidence; rate limits fail closed | `docs/security/threat-model.md`, `tests/api/test_alerts_p8_api.py` (no notification before approval; 10 parallel decisions → one wins) |
| A05 Security Misconfiguration | production settings validator refuses unsafe config (VAPID half-set, same fallback model, missing Redis…); `/docs` off in production; strict CORS/Origin; security headers | `tests/unit/test_config.py`, `tests/api/test_health_and_headers.py`, OWASP ZAP baseline (`runs/load/p11-*.json`, step `zap`) |
| A06 Vulnerable Components | pinned and hashed dependencies; `pip-audit`, `npm audit`; Dependabot | `make security`, CI |
| A07 Identification & Auth Failures | server-side sessions (Redis), CSRF tokens, captcha, login/OTP/step-up/TOTP limits that fail closed | `tests/api/test_identity_flows.py`, `tests/security/test_identity_security.py`, `tests/unit/test_authz_captcha.py` |
| A08 Software & Data Integrity | hash-chained `audit_log` (`audit_verify_chain()`); idempotency keys on scans; lockfiles; protected `main` | `tests/unit/test_audit_and_settings.py`, `tests/api/test_scans_api.py` |
| A09 Logging & Monitoring Failures | JSON logs with request id and central redaction of secrets/PII (`core/logging.py`); audit rows for every decision, simulation run and clear | `tests/unit/test_logging_redaction.py`, `tests/unit/test_worker_logging.py` |
| A10 SSRF | outbound calls only through `AllowListedClient` (host allow-list + circuit breaker); push endpoints must be on a fixed push-service list, https, port 443, no user-info | `tests/unit/test_http_client.py`, `tests/api/test_alerts_p8_api.py::test_push_is_off_without_vapid_and_refuses_foreign_endpoints_when_on` |

## OWASP Top 10 for LLM Applications (2026) — https://genai.owasp.org/top-10-for-llm-applications-2026/
Order and names of the 2026 edition (read 2026-12-14); the 2025 number is in brackets. Reviewed by the assistant that wrote
much of the code, not independently. "Red-team" = `python -m app.rag.redteam`: 46 cases, hand-written worst-case answers.

| Risk | Control | Verified by |
|---|---|---|
| LLM01 Prompt Injection (01) | farmer text and passages are sent as data; the model only suggests an intent, code picks the action; every answer is checked before it is shown; two refusals lead to a card copied from the passages | red-team; `tests/unit/test_llm_intent.py`; 5 attempts on the live app, 2026-12-14 (PROGRESS.md) |
| LLM02 Sensitive Information Disclosure (02) | names, phones, ID numbers, e-mails and links are removed from the farmer's words (`voice_policy.scrub`). **The leaf photo does go to the vision model** (D-031), re-encoded, without EXIF or GPS and with no name or place. Logs hold ids, model, usage and cost only | `tests/unit/test_voice_policy.py`, `test_llm_advice_v3.py` (outgoing request body), `test_logging_redaction.py` |
| LLM03 Excessive Agency (06) | the model has no tools; it cannot send alerts or write data; alerts need a person with a second sign-in step | `tests/api/test_alerts_p8_api.py` |
| LLM04 Supply Chain (03) | one allowed provider host; model ids from settings; changing the provider without the allow-list gives cards, not calls; embedder files pinned by SHA-256 | `tests/unit/test_degradation_ladder.py`, `test_config.py`, `test_embedder.py` |
| LLM05 Data and Model Poisoning (04) | passages come only from a reviewed file or the command-line tool, never from a web form; retiring a document removes it from advice and from the cache; cards are checked as well as model answers; feedback never trains anything | red-team (poisoned passages); `tests/unit/test_advice_cache.py`, `tests/api/test_admin_kb_api.py` |
| LLM06 Unbounded Consumption (10) | limits per user; daily call cap and daily budget that stop calls when Redis is down; retries count against the cap; the budget can be passed by the calls already running when it is reached | `tests/unit/test_llm_fallback.py`; load drills `cap` and `budget` (`runs/load/p11-*.json`) |
| LLM07 Misinformation (09) | citations required; numbers must be in the cited passage; "not sure" below the threshold; "not reviewed by an agronomist" on every answer. **Faithfulness of the live model is not measured yet** | `tests/unit/test_eval_golden.py`, `scripts/eval_golden.py` |
| LLM08 Hidden Context Exposure (07, System Prompt Leakage) | prompts hold no secrets or personal data and are public in this repository; prompt-like text in an answer is refused | red-team; code review |
| LLM09 Vector and Embedding Weaknesses (08) | database search reads active documents only, under row-level security, filtered by disease; it is not live yet (keyword search is) | `tests/integration/test_retriever.py`, `test_kb_store.py` |
| LLM10 Improper Output Handling (05) | strict JSON; links, markup, phone numbers and e-mails refused; shown as plain text, never as HTML | red-team; `tests/unit/test_scan_service.py` |
