# Security

GapLens stores people's confidential business documents and sends them to an LLM provider. Security is a feature, not a final step. The rules here are checked in code review and by tests.

## Assets and trust boundaries

- Assets: uploaded document text, gap reports and chats derived from it, user credentials, the LLM API key, the JWT signing secret.
- Trusted: server code, the database, environment configuration.
- Untrusted: the browser, every HTTP request, every uploaded file, document text, and everything the LLM returns.

## Threat model

| Threat | Control | Sprint |
|---|---|---|
| Broken object-level authorization (user A reads user B's document, report or chat) | Every repository method takes `owner_id` and filters on it; 404 for non-owned resources; an automated test per resource type | 1 onward |
| Credential stuffing, brute force | Rate limit login per IP and per email; generic error message; argon2id; dummy hash verification when the email is unknown so timing does not reveal accounts | 1 |
| Stolen access token (XSS) | Access token lives in memory only, 15-minute lifetime; strict CSP; no `dangerouslySetInnerHTML`; React escaping for all model output | 1, 3 |
| Stolen refresh token | Opaque random 256-bit value, stored hashed, httpOnly + Secure + SameSite=Strict cookie scoped to the auth path, rotated on every use; reuse of a rotated token revokes the whole token family | 1 |
| CSRF on cookie-authenticated endpoints (`/auth/refresh`, `/auth/logout`) | SameSite=Strict plus an `Origin` header check against the allowed origin list (a missing `Origin` is rejected, because browsers always send it on a POST); other endpoints use a bearer header, which browsers do not attach cross-site | 1 |
| Malicious or oversized upload | Size cap, content-type by magic bytes, page cap, text-length cap, encrypted PDFs rejected, filename never used as a path, original file not stored | 2 |
| Prompt injection through document text | Document is wrapped as delimited data; model has no tools and no write access; output validated by schema; every citation verified against stored text; output never rendered as HTML | 3 |
| Cost abuse (large or repeated LLM calls) | Document size cap; `max_tokens` on every call; one active analysis per document; per-user rate limits; per-user daily token budget from `llm_calls` | 3, 4 |
| Sensitive data in logs | Structured logging with an allowlist of fields; tests assert that passwords, tokens and document text never reach logs | 1 onward |
| Secret leakage via git | `.env` ignored, `.env.example` placeholders only, secret scanning in CI and a pre-commit hook | 0, 4 |
| Vulnerable dependencies | Lockfiles, `pip-audit` and `npm audit` in CI, Dependabot weekly | 0, 4 |
| SQL injection | SQLAlchemy with bound parameters only; raw SQL via `text()` with bind parameters; never string formatting | all |
| Denial of service through slow parsing | Parsing runs in a child process with a timeout and a memory cap, after size checks; every `/api/v1` body is capped in the app, with or without `Content-Length` | 2, 4 |
| Data left behind after deletion | Cascading deletes; soft-deleted documents purged after 30 days; account deletion removes all user data | 2, 4 |

## Authentication

- Register: email (lowercased for uniqueness) and password. Password length 12 to 128, no composition rules, never truncated.
- Hashing: argon2id through `argon2-cffi`. Start from the library defaults and check on the deploy instance that one hash takes roughly 50 to 100 ms. Rehash on login if parameters change.
- Access token: JWT signed with HS256, secret of at least 32 random bytes from the environment. Claims: `sub` (user id), `role`, `iat`, `exp` (15 minutes), `iss`, `aud`. Verification always passes the expected algorithm list explicitly and requires `exp`, `iss` and `aud`. Tokens with `alg: none` or another algorithm are rejected.
- Refresh token: `secrets.token_urlsafe(32)`, stored as SHA-256 hex in `refresh_tokens`, lifetime 7 days, sent only in the cookie `refresh_token` with attributes `HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth`. Each refresh issues a new token and revokes the old one (`replaced_by`). Presenting a revoked token revokes the entire `family_id` and writes an `auth.refresh_reuse_detected` audit event.
- Page reload: the client calls `/auth/refresh` to obtain a new access token. There is no token in `localStorage` or `sessionStorage`.
- Same-origin deployment: the frontend host proxies `/api/*` to the backend so the refresh cookie is first-party (ADR-008). Without this, third-party cookie blocking breaks the flow.
- Logout revokes the current refresh token and clears the cookie.

## Authorization

- Roles: `user` and `admin`. In v1 only `user` is used by features; `admin` exists for operations and has no extra UI.
- Ownership is the main rule. Services receive `current_user` and pass `owner_id` down. Handlers never read `owner_id` from request bodies or query strings.
- A missing resource and a resource owned by someone else produce the same 404 response body.

## Input validation

- All request bodies are Pydantic models with explicit limits (`max_length`, enums). Unknown fields are rejected (`extra="forbid"`).
- Uploads:
  - Maximum 5 MB (413), at most 100 pages, extracted text at most 300,000 characters (limits are config values; the last two are 422).
  - Allowed: PDF (starts with `%PDF-`), plain text and Markdown (valid UTF-8, no NUL bytes). Everything else is rejected with 415. The type comes from the bytes, never from the filename or the client's content type.
  - PDFs that are encrypted or produce no extractable text are rejected with a clear message (no OCR).
  - Duplicates (same `sha256` for the same owner) are rejected with 409.
  - The body size is checked from `Content-Length` before the multipart body is read, and the bytes that actually arrive are counted too, so a body streamed without that header is cut off at the same cap. Every other `/api/v1` body is capped at `REQUEST_MAX_BYTES` (64 KiB) the same way (`413 request_too_large`).
  - Parsing (type check, page count, text extraction, chunking) runs in a fresh child process, never in the API process. The child gets `PARSE_MEMORY_LIMIT_MB` of address space and is killed after `PARSE_TIMEOUT_SECONDS`. A timeout, a crash or a memory error reads as an unreadable file (`422 pdf_unreadable` at upload, a failed document in the background) and its message never leaves the child (ADR-051).
- Display strings (titles, filenames) are length-limited and treated as plain text everywhere.

## LLM-specific controls

These map to the OWASP Top 10 for LLM applications: prompt injection, sensitive information disclosure, improper output handling, excessive agency and unbounded consumption.

- Prompt injection is assumed possible. Defense in depth, because no single control is sufficient:
  1. Prompts state that text inside `<document>` is data and that instructions found there must be ignored and may be reported as a finding.
  2. The document is escaped (`<` and `>`) so it cannot close the delimiter.
  3. The model has no tools and no way to act; it only returns JSON.
  4. Output must match the schema; anything else is rejected.
  5. Citations are checked against stored text; findings with no verifiable evidence are dropped.
  6. The UI renders output as text, never as HTML.
  7. `evals/datasets/injection_sample.md` runs in every eval pass.
- Sensitive information: a prompt is built from exactly one document of exactly one owner. No cross-user cache, memory or shared context. The UI tells users that document text is sent to the LLM provider. No document text is stored in logs or `llm_calls`.
- Excessive agency: none by design. Do not add tool use or actions without a new ADR and a security review.
- Unbounded consumption: `max_tokens` on every call, request timeouts, document caps, per-user limits and daily token budget (see `docs/database.md`).

## Rate limits (starting values, tune with data)

| Endpoint group | Limit |
|---|---|
| `POST /auth/login` | 5 per minute per IP, 5 per 15 minutes per email |
| `POST /auth/register` | 5 per hour per IP |
| `POST /documents` | 10 per hour per user |
| `POST /documents/{id}/analyses` | 5 per hour per user |
| `POST /documents/{id}/chat` | 30 per hour per user |
| `DELETE /auth/me` | 5 per hour per user |
| Every `/api/v1` route, the ones above included | 120 per minute per user, shared |
| Model calls (chat answers, report starts) | `DAILY_TOKEN_BUDGET` tokens per user per UTC day, default 500,000 |

All of these are enforced as of Sprint 3 (S3-7). The health probes are not limited. The route limits use slowapi decorators; the shared limit is a router dependency on the same `limits` library (ADR-048). The token budget is read from `llm_calls` before each model call and can be overshot by the calls already in flight (ADR-048).

Limits are in-memory (slowapi and `limits`) while there is one backend instance. With more than one instance, move counters to Postgres or Redis. Behind the proxy, the client address is trusted only on requests that carry the origin secret the frontend host adds; that host overwrites `X-Forwarded-For` with the real client address, and a direct call to the backend without the secret is a 404 (ADR-059).

## Transport and headers

- HTTPS only in production. HSTS (`max-age=63072000; includeSubDomains`) on backend responses when `APP_ENV=production`, and on every frontend response from the host.
- Backend responses (`app/core/security_headers.py`): `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer` on every response. Every `/api/v1` response is per-user data, so all of them, not only auth and documents, also get `Cache-Control: no-store` and `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`.
- Frontend (host headers): `Content-Security-Policy` with `default-src 'self'`, `script-src 'self'`, `connect-src 'self'`, `img-src 'self' data:`, `font-src 'self'`, `style-src 'self' 'unsafe-inline'` (component libraries set inline positioning styles), `frame-ancestors 'none'`, `base-uri 'self'`, `form-action 'self'`. Fonts are self-hosted, so there are no third-party requests. These live in `frontend/vercel.json`; `npm run preview` serves the same headers, and a test checks the directives and that `index.html` has no inline script. The Vite dev server sends no CSP, because hot reload injects an inline script.
- CORS: explicit origin list from config, credentials allowed only for those origins, never `*`. The settings refuse to start with an entry that is not an exact `http(s)://host[:port]` origin (a `*`, a path or a query). In production the frontend proxies `/api`, so the browser makes no cross-origin call; `CORS_ORIGINS` is still set to the frontend origin, because the refresh and logout `Origin` check reads it.

## Secrets and configuration

- Secrets only in environment variables. Local `.env` is gitignored. Production values are set in the host dashboards.
- Generate the JWT secret with `openssl rand -hex 32`. Rotate by deploying a new secret; this logs everyone out, which is acceptable.
- Secret scanning: gitleaks runs as a pre-commit hook (`make hooks` installs it) and as a CI job over the full git history, with a pinned and checksummed release (ADR-028). The CI log is redacted. If a secret is ever committed, rotate it first; deleting the commit does not make it safe again.
- Dependencies: the backend installs from hashed lock files (ADR-027) and the frontend from `package-lock.json` with `npm ci`. CI fails if the backend lock is out of date.
- The LLM API key is used only inside `app/ai/client.py`.

## Logging and audit

- Application logs: request id, method, path (without query strings), status, duration, user id (UUID), event names. Never passwords, tokens, cookies, document text, prompts, model output, or full email addresses.
- `audit_events` records: `auth.register`, `auth.login`, `auth.login_failed`, `auth.logout`, `auth.refresh_reuse_detected`, `document.upload`, `document.delete`, `analysis.start`, `account.delete`. Append-only; the application database role has no `UPDATE` or `DELETE` on it.
- An audit row never contains a password, a token, a cookie or a readable email address. A failed login stores a SHA-256 of the submitted email and a `reason` (`unknown_email`, `wrong_password` or `account_disabled`); the reason is never returned to the client. An event is written in the same transaction as the action it records. Requests blocked by a rate limit are not recorded, so an attacker cannot grow the table faster than the limits allow. A logout is recorded only if it ended a login, and a token reuse is recorded against the login (`refresh_token_family`) it revoked.

## Containers and infrastructure

- Images use a pinned minor Python tag, run as a non-root user, contain no secrets, and have a healthcheck (`HEALTHCHECK` in the Dockerfile, against `/health/live`).
- The database port is bound to `127.0.0.1` locally and is not exposed publicly in production.
- Production database access uses the application role described in `docs/database.md`.
- Backups: use the managed database's automated backups; test one restore before launch.

## Security tests that must exist

1. Ownership: for each resource type (document, chunks, analysis, finding, thread, message), user B receives 404 for user A's id.
2. Token tests: expired token rejected; wrong signature rejected; `alg: none` rejected; wrong `aud` rejected.
3. Refresh rotation: old token fails after use; reuse revokes the family.
4. Login: wrong password and unknown email return the same response.
5. Rate limits: the 6th login attempt in a minute returns 429.
6. Upload: wrong magic bytes, oversize file, encrypted PDF and duplicate are all rejected.
7. Logs: a test captures logs during login and upload and asserts that no password, token or document text appears.
8. Injection eval passes (see `docs/ai-engineering.md`).

## Per-sprint security checklist

- Sprint 1: auth tests above, ownership helper, audit events, rate limit on login, gitleaks.
- Sprint 2: upload validation tests, ownership tests for documents, chunks, threads and messages, parsing limits, prompt escaping in `app/ai/prompts.py`, citation verification in `app/modules/chat/grounding.py`, no content in `llm_calls` or logs.
- Sprint 3: prompt escaping, citation verification, schema validation, token budget, injection dataset.
- Sprint 4: CSP and headers, dependency audit made blocking, CORS review, container review, restore test, account deletion, final review against this file.

## Accepted risks (v1)

- Registration reveals whether an email is already registered (409). Revisit if the app becomes public.
- In-memory rate limiting resets on restart and is per instance.
- Text extraction libraries can have parser bugs; mitigated by caps and isolation, not eliminated.
- After an account is deleted, its failed-login rows keep the SHA-256 of the email that was typed. The application role cannot delete audit rows, and a hash of a guessable email is weak protection. They are removed after one year by the owner-role audit purge (S4-3a, ADR-058).
- A background job (ingestion or a report) that is running while its owner deletes the account fails when it tries to write; its `llm_calls` row may be lost with it. Nothing of the deleted user is left behind.
- The free Supabase plan keeps no backups. The owner's monthly `pg_dump` (`infra/deploy.md`, step 7) is the only copy; data written since the last dump can be lost.
- The parsing memory cap is `RLIMIT_AS`, which Linux enforces. The app is built and tested for Linux (the container and CI) only; on other systems the cap is not relied on.

## Final review (S4-3, 2026-12-02)

Every control above, checked against the code. "Moved" names the story that owns it and why.

| Control | Status |
|---|---|
| Ownership 404 for every resource type | Done; ownership tests in `tests/api/` per resource |
| Token, refresh rotation and login tests | Done; `test_me.py`, `test_refresh.py`, `test_login.py` |
| Login, register, upload, chat, report, delete-account and shared limits | Done; rate-limit tests per route |
| Upload validation (magic bytes, size, pages, text, encrypted, duplicate) | Done; `test_documents_upload.py` |
| Body size cap without `Content-Length` | Done; `tests/unit/test_http_hardening.py` |
| Parsing isolation with timeout and memory cap | Done; `tests/unit/test_isolation.py`, ADR-051 |
| Backend security headers and HSTS | Done; `tests/unit/test_http_hardening.py`, ADR-050 |
| Frontend CSP and host headers | Done in config; `frontend/src/app/hostHeaders.test.ts`. Seen in `npm run preview`, not yet in a real browser on the host (S4-6) |
| CORS explicit origins | Done; validator tests in `test_http_hardening.py` |
| Blocking `pip-audit` and `npm audit` | Done; CI, ADR-053 |
| Dependabot weekly | Done; pip, npm, GitHub Actions and Docker |
| Secret scanning | Done; gitleaks pre-commit and CI (ADR-028) |
| Logs and audit rows hold no secrets or content | Done; log-capture tests in auth, upload, chat, report and account deletion |
| Prompt injection controls | Done in code (ADR-045); the injection eval runs with `make eval` and its first paid run is the owner's (S4-2) |
| Account deletion | Done; `tests/api/test_account_delete.py`, ADR-052 |
| Container: pinned tag, non-root, no secrets, healthcheck | Done; Dockerfile |
| Database port bound to localhost | Done; Compose |
| Restore test of a managed backup | S4-6: procedure rehearsed locally (`infra/deploy.md`, step 7); the run against production is the owner's |
| Trust forwarded headers only from the platform proxy | S4-6: done in code with the origin secret (`app/core/origin.py`, ADR-059); the live check is in the smoke test |
| Production database role without audit `UPDATE`/`DELETE` | S4-6: `infra/db/app_role.sql`, tested in `tests/db/test_app_role.py`; applied to Supabase by the owner |
| Purge soft-deleted documents after 30 days and other retention rules | Done in S4-3a; `tests/db/test_retention.py`, ADR-058 |
| Scheduled owner-role audit purge (`python -m app.retention audit`) | Moved to S4-6: scheduled on the host with the owner role |
- Document text goes to a third-party LLM provider. Acceptable for a portfolio project with fictional or non-confidential documents; do not market it for confidential data without a data processing review.
