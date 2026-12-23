# API

Base path `/api/v1`. JSON unless stated. Authenticated endpoints require `Authorization: Bearer <access token>`. Health endpoints are at the root, outside `/api/v1`, because platforms probe them directly.

This file is the contract. Change it in the same commit as the code. Fields not listed here must not be returned.

## Conventions

- IDs are UUID strings. Timestamps are ISO 8601 in UTC.
- Request bodies reject unknown fields (422).
- Lists use keyset pagination: `?limit=20&cursor=<opaque>`; default limit 20, maximum 100. Response: `{ "items": [...], "next_cursor": "..." | null }`.
- Long-running work returns `202 Accepted` with a resource the client polls. Polling interval 2 seconds, with the status field as the source of truth.
- Rate-limited responses are `429` with a `Retry-After` header.

## Error format

Every error response uses this shape (modeled on RFC 9457 problem details):

```json
{
  "type": "about:blank",
  "title": "Document not found",
  "status": 404,
  "code": "document_not_found",
  "detail": "No document with this id.",
  "request_id": "8f3c2a9e-..."
}
```

`code` is a stable machine-readable value. `detail` is safe for display. Validation errors (422) add `errors: [{ "field": "email", "message": "..." }]`. Stack traces and internal messages never appear.

Error codes in use: `validation_error` (422), `email_already_registered` (409), `invalid_credentials` (401), `invalid_access_token` (401), `invalid_refresh_token` (401), `origin_not_allowed` (403), `invalid_password` (403), `rate_limited` (429), `internal_error` (500), `not_found` (404, an `/api/v1` request that did not come through the frontend host, production only), `service_unavailable` (503), `file_too_large` (413), `request_too_large` (413), `unsupported_file_type` (415), `document_not_ready` (409), `thread_not_found` (404), `invalid_cursor` (422), `llm_unavailable`, `llm_timeout` and `llm_invalid_output` (all 503), `encrypted_pdf`, `pdf_unreadable`, `too_many_pages`, `text_too_long` and `no_extractable_text` (all 422), `duplicate_document` (409), `document_not_found` (404), `analysis_already_running` (409), `analysis_not_found` (404), `finding_not_found` (404), `daily_budget_exceeded` (429). Add a code to this list in the same commit as the code that returns it.

Status codes: 400 malformed input, 401 missing or invalid token, 403 request from an origin that is not allowed or a wrong password on account deletion, 404 not found or not yours, 409 conflict (duplicate upload, analysis already running, email in use), 413 file or body too large, 415 unsupported file type, 422 validation, 429 rate limit, 500 unexpected, 503 dependency down (`service_unavailable` with `Retry-After` when the database cannot be reached; the `llm_*` codes when the model cannot answer).

## Operations (no auth)

| Method | Path | Result |
|---|---|---|
| GET | `/health/live` | `200 { "status": "ok" }` while the process runs |
| GET | `/health/ready` | `200 { "status": "ok", "database": "up" }` or `503 { "status": "unavailable", "database": "down" }` |

## Auth (Sprint 1)

| Method | Path | Body | Success |
|---|---|---|---|
| POST | `/auth/register` | `{ email, password }` | `201 { user }` |
| POST | `/auth/login` | `{ email, password }` | `200 { access_token, expires_in, user }` and sets the refresh cookie |
| POST | `/auth/refresh` | none (cookie) | `200 { access_token, expires_in, user }`, rotates the cookie |
| POST | `/auth/logout` | none (cookie) | `204`, revokes the token, clears the cookie |
| GET | `/auth/me` | none | `200 { user }` |

Register: the email is trimmed and lowercased, at most 254 characters. The password is 12 to 128 characters and is never trimmed or truncated. A duplicate email (compared ignoring case) is `409 email_already_registered`. Unknown fields are `422`.

Login: the email is trimmed and lowercased; the password is 1 to 128 characters. A wrong password, an unknown email and a disabled account all return the same `401 invalid_credentials`. No cookie is set on failure. `expires_in` is the access token lifetime in seconds (900). The refresh token is only ever in the cookie, never in the body.

Refresh: the request must carry an `Origin` header that exactly matches an entry in `CORS_ORIGINS`, otherwise `403 origin_not_allowed`, and the refresh token is not touched. The old refresh token is revoked and a new one in the same login (family) is set in the cookie. A missing, unknown, expired or already-used token all return the same `401 invalid_refresh_token` and clear the cookie. Presenting an already-used token also revokes every token of that login. A disabled account gets the same `401` and loses the login.

Me: needs `Authorization: Bearer <access token>`. A missing header, another scheme, and an expired, forged, unsigned or wrong-audience token all return the same `401 invalid_access_token` with `WWW-Authenticate: Bearer`, as does a valid token for a deleted or disabled user. The role is read from the database, not from the token.

Logout: needs the same allowed `Origin` as refresh (`403 origin_not_allowed` otherwise). It revokes every active token of the login that the cookie's token belongs to, even if the cookie holds an older, already-rotated token, and clears the cookie. It always returns `204`, including when the cookie is missing, unknown or already revoked, so logging out twice is harmless. An access token already issued keeps working until it expires, at most 15 minutes, so the client should drop it from memory on logout.

Rate limits: login is 5 requests per minute per IP, and an email address is blocked for up to 15 minutes after 5 failed logins, from any IP. Register is 5 per hour per IP. A limited request gets `429 rate_limited` with a `Retry-After` header in seconds. For the IP limits it is the window length, an upper bound on the wait.

Body size: an upload is capped at `UPLOAD_MAX_BYTES` plus multipart framing (`413 file_too_large`); every other `/api/v1` body at `REQUEST_MAX_BYTES` (default 64 KiB, `413 request_too_large`). A declared `Content-Length` over the cap is refused before reading; a body without one is counted as it arrives and cut off at the cap.

On top of the limits of each route, every `/api/v1` request counts against one shared limit of 120 per minute per user (per IP without a valid token); its `Retry-After` is the seconds until the oldest counted request leaves the window. The health probes are outside `/api/v1` and never limited.

Daily token budget: before a model call for a user (a chat answer, a report start) the server adds up that user's input and output tokens in `llm_calls` since 00:00 UTC. At `DAILY_TOKEN_BUDGET` (default 500,000) or above, the request is refused with `429 daily_budget_exceeded` and a `Retry-After` of the seconds until the next 00:00 UTC; nothing is stored and no model call is made. A question that retrieves no sources makes no model call, so it is still answered "not found".

`user`: `{ id, email, role, created_at }`. Cookie: `refresh_token; HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth`.

## Documents (Sprint 2)

| Method | Path | Notes |
|---|---|---|
| POST | `/documents` | `multipart/form-data` with `file` and optional `title`. `202 { document }` |
| GET | `/documents` | Paginated list of `{ id, title, status, page_count, chunk_count, created_at }`, newest first |
| GET | `/documents/{id}` | Full document metadata including `status` and `error_message` |
| GET | `/documents/{id}/chunks` | Ordered chunks `{ id, chunk_index, section_label, heading, content, page_start }` for the source pane (document must be `ready`), all in one response |
| DELETE | `/documents/{id}` | `204`; soft delete |

`document`: `{ id, title, filename, mime_type, size_bytes, status, error_message, page_count, chunk_count, created_at }`.

All five document endpoints are built.

Upload (`POST /documents`): needs `Authorization: Bearer <access token>`. The body is `multipart/form-data` with `file` (required) and `title` (optional, trimmed, at most 200 characters, default is the filename without its extension). Unknown form fields are ignored; a missing `file` or an over-long `title` is `422 validation_error`. The response is `202 { document }` with `status: "uploaded"`, built before processing starts. Processing then runs in the background (see Status below). The original file is not kept, only its metadata and SHA-256.

What the file is is decided from its bytes, never its name or the content type the client sends. A file starting with `%PDF-` is a PDF. Anything else must be valid UTF-8 with no NUL bytes and is stored as text; `.md` and `.markdown` names get the label `text/markdown`, everything else `text/plain`. The filename is stored as a display string only: directory parts and control characters are removed and it is cut to 255 characters.

Rejections, checked in this order:

| Status | `code` | When |
|---|---|---|
| 401 | `invalid_access_token` | missing or invalid token |
| 413 | `file_too_large` | file over 5 MiB (`UPLOAD_MAX_BYTES`), or a declared body clearly larger than that, which is refused before it is read |
| 415 | `unsupported_file_type` | not a PDF and not UTF-8 text without NUL bytes |
| 422 | `pdf_unreadable` | the PDF cannot be parsed |
| 422 | `encrypted_pdf` | the PDF is encrypted, with any password |
| 422 | `too_many_pages` | more than 100 pages (`UPLOAD_MAX_PAGES`) |
| 422 | `text_too_long` | more than 300,000 extracted characters (`UPLOAD_MAX_TEXT_CHARS`) |
| 422 | `no_extractable_text` | no text after trimming (a scan, or an empty file) |
| 409 | `duplicate_document` | the same bytes were already uploaded by this user and not deleted |
| 429 | `rate_limited` | more than 10 uploads per hour per user |

A rejected upload creates nothing and writes no audit event. A successful one writes `document.upload` in the same transaction.

Get (`GET /documents/{id}`): needs the same token. A document that does not exist, belongs to someone else, or is deleted gets the same `404 document_not_found`.

Delete (`DELETE /documents/{id}`): needs the same token. `204` with no body when the owner's document was deleted. It is a soft delete: the document row (title, hash and other metadata, no document text) is kept for 30 days and then purged, and the stored chunks are removed at once. The document then reads as `404`, and the same file can be uploaded again straight away. A document that does not exist, belongs to someone else, or is already deleted gets the same `404 document_not_found`, so a second delete is a `404`. It works in every status, including `processing`: the background task then stores nothing. A `document.delete` audit event is written in the same transaction.

List (`GET /documents`): needs the same token. The caller's documents that are not deleted, newest first, as `{ items, next_cursor }`. `?limit` is 1 to 100 (default 20) and `?cursor` is the opaque `next_cursor` of the previous page (a bad one is `422 invalid_cursor`, a limit outside the range is `422 validation_error`). `next_cursor` is `null` on the last page. An item is `{ id, title, status, page_count, chunk_count, created_at }`; the client polls this list every 2 seconds while any item is `uploaded` or `processing`. Documents of other users and deleted documents never appear.

Chunks (`GET /documents/{id}/chunks`): needs the same token. `{ items }` with every chunk of the document in reading order. It is deliberately not paginated: the source pane needs the whole text, and a document cannot have more than 1000 chunks (`MAX_CHUNKS_PER_DOCUMENT`). A document that is not `ready` is `409 document_not_ready`. A document that does not exist, belongs to someone else, or is deleted is the same `404 document_not_found`.

Status. `status` moves `uploaded`, `processing`, `ready` or `failed`, and the client polls `GET /documents/{id}` every 2 seconds until it is `ready` or `failed`. `ready` means the document has been split into `chunk_count` chunks and each has a stored embedding. `failed` always has one of these fixed `error_message` texts, never text from the document or from an exception:

| `error_message` | Cause |
|---|---|
| `This document could not be processed. Upload it again.` | any unexpected failure while extracting, embedding or storing |
| `This document has too many sections to process. Split it into smaller documents.` | more than 1000 chunks (`MAX_CHUNKS_PER_DOCUMENT`) |
| `No text could be read from this document.` | extraction produced no chunks |
| `Processing did not finish. Upload the document again.` | the document sat in `uploaded` or `processing` for over 15 minutes, for example because the server restarted; a sweep at start and every 5 minutes marks it |

A failed document stays failed, and the original file is not kept. While it exists, uploading the same bytes again is rejected as `duplicate_document`; deleting it frees the file for a new upload.

## Chat (Sprint 2 backend, Sprint 3 UI)

| Method | Path | Notes |
|---|---|---|
| POST | `/documents/{id}/chat` | Body `{ question, thread_id? }`. Creates a thread if none is given. `200 { thread_id, message }` |
| GET | `/documents/{id}/threads` | Paginated threads, most recently used first |
| GET | `/threads/{id}/messages` | Messages in order |

`message`: `{ id, role, content, grounded, citations: [{ chunk_id, section_label, quote }], created_at }`. `question` is 1 to 1000 characters (trimmed).

All three chat endpoints are built.

Chat (`POST /documents/{id}/chat`): needs `Authorization: Bearer <access token>`. Body `{ "question": "...", "thread_id": "..." }`, unknown fields are `422`. The document must be the user's, not deleted, and `ready`: a missing, foreign or deleted document is `404 document_not_found`, one that is still processing or failed is `409 document_not_ready`. `thread_id` is optional; a thread that is missing, someone else's, or belongs to another document is `404 thread_not_found`. Without `thread_id` a new thread is created, titled with the start of the question. At most 30 questions per hour per user (`429 rate_limited`). The model call, its retries included, has one deadline of `CHAT_DEADLINE_SECONDS` (default 75); past it the answer is `503 llm_timeout` and nothing is stored.

The reply is `200 { thread_id, message }` where `message` is the assistant message. Either the answer is grounded (`grounded: true`, at least one citation, each citation a real chunk of this document with its section label and a quote that is the start of the stored chunk text), or the document does not answer and the content is exactly `This is not found in the document.` with `grounded: false` and no citations. The model's own wording is only ever shown for a grounded answer. Questions are answered from the best matching chunks of the document only. When the optional score cutoff leaves no chunk, the model is not called.

If the model cannot be used the answer is `503`: `llm_unavailable` (no key configured, provider errors, rate limits after retries), `llm_timeout`, or `llm_invalid_output` (a reply that still did not match the format after one repair attempt, a refusal, or a cut-off reply). Nothing is stored in the conversation when this happens, and the attempt is recorded in `llm_calls`.

Threads (`GET /documents/{id}/threads`): needs the same token. The caller's conversations about one document, most recently used first (a new answer moves a thread to the top), as `{ items, next_cursor }` with `?limit` and `?cursor` as for the documents list. An item is `{ id, title, created_at, updated_at }`; the title is the start of the first question. A document that does not exist, belongs to someone else, or is deleted is the same `404 document_not_found`.

Messages (`GET /threads/{id}/messages`): needs the same token. Messages oldest first as `{ items, next_cursor }`, `?limit` (default 20, at most 100) and `?cursor` (opaque, from the previous page; a bad one is `422 invalid_cursor`). Another user's or a missing thread is `404 thread_not_found`.

## Analyses and findings (Sprint 3)

| Method | Path | Notes |
|---|---|---|
| POST | `/documents/{id}/analyses` | Starts a gap report in the background. `202 { analysis }` with status `queued` and no findings. `503 llm_unavailable` at once when no model API key is configured, with no row and no audit event. `409 analysis_already_running` if one is queued or running, `409 document_not_ready` unless the document is `ready`, `404 document_not_found` for a missing, deleted or foreign document. At most 5 per hour per user (`429 rate_limited`); `429 daily_budget_exceeded` over the daily token budget, with no row and no audit event. Writes an `analysis.start` audit event |
| GET | `/documents/{id}/analyses/latest` | `{ analysis }`: the newest analysis of the document in any status (so the client can show queued, running and failed), with findings and citations. `404 analysis_not_found` if there is none, `404 document_not_found` for a missing, deleted or foreign document |
| GET | `/analyses/{id}` | `{ analysis }` with findings. `404 analysis_not_found` for a missing or foreign one |
| PATCH | `/findings/{id}` | Body `{ review_status }` with `open`, `confirmed` or `dismissed` (other fields are a 422). `200 { finding }`. `404 finding_not_found` for a missing or foreign one |

`analysis`: `{ id, document_id, status, summary, findings_count, dropped_findings_count, error_message, created_at, completed_at, findings: [finding] }`. Status moves `queued -> running -> succeeded` or `failed`. `findings` is in display order: severity, then where the evidence is in the document. `dropped_findings_count` is the number of findings removed because their evidence could not be verified; a succeeded report with zero findings and a non-zero count must say so, not look clean. `error_message` is a fixed, safe text on `failed` and `null` otherwise.
`finding`: `{ id, kind, severity, title, description, suggested_question, review_status, citations: [{ chunk_id, section_label, quote }] }`.

## Account (Sprint 4)

| Method | Path | Notes |
|---|---|---|
| DELETE | `/auth/me` | Body `{ password }`. Deletes the user and all their data. `204` |

Delete account: needs `Authorization: Bearer <access token>`. Body `{ "password": "..." }`, 1 to 128 characters; unknown fields are `422`. A wrong password is `403 invalid_password`, not `401`, so a client never mistakes it for an expired session; nothing changes and no cookie is set. On success it returns `204` and clears the refresh cookie. The user row is deleted in one transaction, and the database removes everything the user owns with it: refresh tokens, documents, chunks, chat threads and messages, analyses and findings. Rows in `llm_calls` and `audit_events` stay with their user id set to null, so usage counts and the audit trail survive without a link to the person. An `account.delete` audit event is written in the same transaction. The old access token gets `401` from then on, and the old refresh token is refused. At most 5 attempts per hour per user (`429 rate_limited`).

## Versioning

Breaking changes get a new prefix (`/api/v2`). Additive changes (new optional fields) stay in `v1`.
