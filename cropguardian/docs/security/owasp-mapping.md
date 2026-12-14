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
| A05 Security Misconfiguration | production settings validator refuses unsafe config (VAPID half-set, same fallback model, missing Redis…); `/docs` off in production; strict CORS/Origin; security headers | `tests/unit/test_config.py`, `tests/api/test_health_and_headers.py`, OWASP ZAP baseline `make zap` (**not run yet**) |
| A06 Vulnerable Components | pinned and hashed dependencies; `pip-audit`, `npm audit`; Dependabot | `make security`, CI |
| A07 Identification & Auth Failures | server-side sessions (Redis), CSRF tokens, captcha, login/OTP/step-up/TOTP limits that fail closed | `tests/api/test_identity_flows.py`, `tests/security/test_identity_security.py`, `tests/unit/test_authz_captcha.py` |
| A08 Software & Data Integrity | hash-chained `audit_log` (`audit_verify_chain()`); idempotency keys on scans; lockfiles; protected `main` | `tests/unit/test_audit_and_settings.py`, `tests/api/test_scans_api.py` |
| A09 Logging & Monitoring Failures | JSON logs with request id and central redaction of secrets/PII (`core/logging.py`); audit rows for every decision, simulation run and clear | `tests/unit/test_logging_redaction.py`, `tests/unit/test_worker_logging.py` |
| A10 SSRF | outbound calls only through `AllowListedClient` (host allow-list + circuit breaker); push endpoints must be on a fixed push-service list, https, port 443, no user-info | `tests/unit/test_http_client.py`, `tests/api/test_alerts_p8_api.py::test_push_is_off_without_vapid_and_refuses_foreign_endpoints_when_on` |

## OWASP Top 10 for LLM Applications (2025) — https://genai.owasp.org
| Risk | Control | Verified by |
|---|---|---|
| LLM01 Prompt Injection | user text and KB chunks passed as data; JSON-only replies; every answer checked by `advice_validator` against the retrieved chunks; refusals fall back to the static card | `tests/unit/test_llm_intent.py`, `tests/unit/test_scan_service.py`, `scripts/eval_golden.py` |
| LLM02 Sensitive Information Disclosure | no personal data or images in prompts (`voice_policy.scrub`); logs carry ids, model, tokens and cost only | `tests/unit/test_voice_policy.py`, `tests/unit/test_logging_redaction.py` |
| LLM03 Supply Chain | provider host on the outbound allow-list; model ids from config; fallback model must differ from the primary | `tests/unit/test_config.py`, `tests/unit/test_llm_fallback.py` |
| LLM04 Data & Model Poisoning | KB is a versioned file in the repo (no user-writable KB or vectors); feedback is stored, never trained on | `tests/unit/test_kb_sources.py` |
| LLM05 Improper Output Handling | strict JSON parsing; banned-chemical and citation checks; text rendered as text (React escaping), never executed | `tests/unit/test_scan_service.py`, `scripts/eval_golden.py` (0 validator failures, 0 banned terms offline) |
| LLM06 Excessive Agency | the model has no tools: it cannot send alerts, messages or write data; alerts need a human reviewer + step-up | `tests/api/test_alerts_p8_api.py` |
| LLM07 System Prompt Leakage | no secrets in prompts, so a leak exposes nothing sensitive | code review |
| LLM08 Vector & Embedding Weaknesses | retrieval is a fixed per-disease chunk list from the KB file, filtered by version | `tests/unit/test_kb_sources.py` |
| LLM09 Misinformation | citations required; static card fallback; "not yet reviewed by an agronomist" label; golden set marked team-authored | `tests/unit/test_eval_golden.py` |
| LLM10 Unbounded Consumption | per-user rate limits; Redis daily call cap and daily USD budget, both fail closed; one fallback attempt only; SSE streams capped at 3 per user | `tests/unit/test_llm_fallback.py`, `tests/unit/test_sse.py`, `tests/unit/test_voice_limits.py` |
