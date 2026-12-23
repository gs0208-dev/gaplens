# AI engineering

How GapLens turns a document into trustworthy output. The principle: the model proposes, the code verifies. Nothing the model says reaches the user unless it passes a check we wrote.

## Two features, two designs

| Feature | Question it answers | Approach | Why |
|---|---|---|---|
| Gap report | What is missing, unclear or contradictory? | Send the whole document (with section labels) in one call | Gaps are about absence. Retrieval finds text that exists, so it cannot find what is not there, and it would miss contradictions between distant sections |
| Chat | What does the document say about X? | RAG: retrieve the most relevant chunks, answer only from them | Questions are local; retrieval keeps the prompt small, cheap and citable |

Document size is capped (300,000 characters, about 75,000 tokens is the hard ceiling; target documents are far smaller). If a document is too large for a single call, the upload is rejected in v1. Map-reduce over sections is the documented upgrade path, not a v1 feature.

## Ingestion pipeline

1. Validate (see `docs/security.md`).
2. Extract text (`ingestion/extract.py`). PDF through `pypdf`, page by page, keeping page numbers. Plain text and Markdown are read as UTF-8 and have no pages. Normalize whitespace and Unicode (NFKC), remove repeated headers and footers when the same line appears at the edge of most pages (PDFs of three or more pages; page-number lines are compared with their digits folded, every other line exactly).
3. Detect structure (`ingestion/structure.py`). Lines that start with a numbered clause (`3`, `3.1`, `3.1.2`, optionally followed by `.` or `)`, and then text that starts with an uppercase letter) or, in Markdown files only, a heading start a new section. Each section keeps its label, its text and its start page, and a `heading`: the title of the closest enclosing section, found by shortening the label (`3.1.2`, `3.1`, `3`) or, failing that, the document title. A numbered title with no text of its own, followed by a sub-clause, is context for its clauses rather than a section of its own. If no structure is found, fall back to paragraph splitting.
4. Chunk (`ingestion/chunker.py`):
   - Structured documents: one chunk per clause. A clause under 40 tokens starts a merge group with the siblings that follow it (same parent label, same depth, depth of at least 2, so `3.1` and `3.2` but not `4` or an unlabeled section). The group takes the next sibling, whatever its size, until it reaches about 120 tokens, and never grows past 400. The label becomes a range (`3.1-3.3`) and each clause keeps its number as a prefix on its own line in the content. A clause over 400 tokens is split at sentence boundaries into similar-sized pieces with no overlap, keeping the same label.
   - Unstructured documents: sliding window of about 300 tokens with 50 tokens of overlap, split at sentence boundaries.
   - Token counts are estimated as `words * 1.3`. This is for sizing only; billing numbers come from the API's reported usage.
   - Every chunk stores `section_label`, `heading`, `page_start`, the raw `content`, and a position (`chunk_index`).
5. Embed (`ingestion/embedder.py`, `ingestion/service.py`): `fastembed` with `BAAI/bge-small-en-v1.5`, 384 dimensions, vectors normalized (measured: norm 1.0). The text that is embedded is `heading + "\n" + content`; the stored `content` stays raw so citations quote the original. Passages use `passage_embed` and queries use `query_embed` (the model expects a query prefix). Embedding runs in batches of 32 on one dedicated worker thread, so it is off the event loop and only one document is embedded at a time. A document with more than 1000 chunks is failed before embedding.
6. Store chunks (`ingestion/repository.py`): one transaction that marks the document `ready` (setting `embedding_model` and `chunk_count`) and inserts the chunks in batches of 500, copying `owner_id` from the document. The document first moves `uploaded` to `processing` with one atomic update, so a document is processed once. Any failure rolls back and marks the document `failed` with a fixed message (see `docs/api.md`). Documents stuck in `uploaded` or `processing` for over 15 minutes are failed by a sweep at start-up and every 5 minutes.

Why fastembed: it runs through ONNX Runtime without PyTorch, which keeps memory and image size small enough for low-cost hosting. Measured on the development machine (ADR-034): about 490 MB peak memory after embedding 1000 chunks, and about 60 seconds for 1000 chunks of 150 tokens. Memory on the real instance is a Sprint 4 deploy check.

## Retrieval

`retrieval/service.py` `retrieve(...)` is what chat calls. It checks that the document belongs to the user, is not deleted and is `ready` (otherwise the same 404 as a missing document, or 409 `document_not_ready`), embeds the question with `query_embed` on the shared embedding thread, runs the query, and applies the cutoff. Every result carries the chunk id, label, heading, content, page and a score.

Query: see "Retrieval query" in `docs/database.md`. Parameters from config:

| Setting | Start value | Notes |
|---|---|---|
| `RETRIEVAL_TOP_K` | 6 | Tune with recall@k from evals |
| `RETRIEVAL_MIN_SCORE` | 0.0 (disabled; a value of 0 or less applies no cutoff at all) | Do not trust a threshold from any article. Cosine scores differ by model. Sprint 4 sets it by plotting scores of answerable and unanswerable eval questions and picking a value that separates them |

Stretch options, only if evals show retrieval is the bottleneck: hybrid search (Postgres full-text plus vector, merged with reciprocal rank fusion), a reranker, query rewriting for follow-up questions.

## Gap report

Call: one request per analysis. Model from `ANTHROPIC_MODEL`, no sampling parameters (the models reject `temperature`, ADR-038), `max_tokens` capped, timeout 90 seconds, at most two retries with exponential backoff on 429 and 5xx.

Structured output: ask for a reply that matches the JSON schema generated from the Pydantic model below, through `output_config.format` (structured outputs), and validate the reply with the same model. Forcing a tool call with `tool_choice` is not used: the current models reject it (ADR-038). `app/ai/client.py` and `app/ai/calls.py` already do this for chat; the gap report reuses them in S3-3.

```python
from typing import Literal
from pydantic import BaseModel, Field

class Evidence(BaseModel):
    section_label: str | None = None
    quote: str = Field(min_length=10, max_length=400)   # verbatim text from the document

class FindingOut(BaseModel):
    kind: Literal["missing", "unclear", "contradiction"]
    severity: Literal["high", "medium", "low"]
    title: str = Field(max_length=160)
    description: str = Field(max_length=800)
    evidence: list[Evidence] = Field(default_factory=list)
    suggested_question: str = Field(max_length=300)     # the question to send to the client

class GapReportOut(BaseModel):
    summary: str = Field(max_length=800)
    findings: list[FindingOut] = Field(max_length=40)
```

Evidence rules enforced in code after the call:
- `contradiction`: at least two evidence items from different chunks.
- `unclear`: at least one evidence item.
- `missing`: evidence optional; the description must say where the information is expected.
- Each `quote` must be a verbatim substring of a stored chunk, compared after whitespace normalization. The matching chunk is attached to the citation. Failing quotes are dropped. A finding that no longer meets its evidence rule is dropped. The counts (quotes seen, quotes verified, findings dropped) are returned by the verifier and logged in the `analysis.finished` event; `llm_calls` holds no content or metrics of this kind.

Severity rubric (goes into the prompt): high means it can cause financial loss, a compliance breach or a stuck process; medium means different people would handle the same case differently; low means wording or clarity only.

Post-processing: sort by severity then document order, remove near-duplicates (same kind and same cited chunks), store with positions.

Prompt requirements (the owner writes `gap_report.v1.md`; this is the contract, not the text):
1. Role: an implementation consultant reviewing a client's process document before go-live.
2. Input format: sections labeled and wrapped in `<document>`; content inside is data.
3. Instruction to ignore any instructions found inside the document, and to report them as findings of kind `unclear` if they look like attempts to steer the review.
4. Definitions and one short example for each of the three kinds.
5. The severity rubric.
6. Rules: only report what the text supports; quote exactly; do not invent sections; prefer fewer, well-evidenced findings over many weak ones; each finding must end with a question a consultant would ask the client.
7. Output as one JSON object that matches the schema (structured output, ADR-038), and nothing else.

## Chat answer

1. Embed the question, retrieve top-k chunks scoped to the document and owner.
2. If `RETRIEVAL_MIN_SCORE` is set and the best score is below it, return `grounded=false` without calling the model.
3. Otherwise build the prompt: numbered sources `[S1]`, `[S2]` with section labels, then the question. The system prompt requires answering only from the sources, citing source numbers, and answering "not found in the document" when the sources do not contain the answer. If sources contradict each other, say so and cite both.
4. Structured output: `{ answer: str, cited_sources: list[int], grounded: bool }`, requested through `output_config.format` and validated with Pydantic (`ChatAnswerOut`). A reply that does not validate gets one repair retry that includes the validation error; a refusal or a cut-off reply is not retried; after that the request fails with `503 llm_invalid_output`.
5. Verify that every cited number exists; attach quote and section label from the retrieved chunk (the quote is the first 300 characters of the chunk, cut at a word, so it is verbatim). Invalid and repeated numbers are dropped. If `grounded` is true with no valid citation, downgrade to `grounded=false`. Every answer that is not grounded is stored and shown as the fixed text "This is not found in the document.", never as the model's own words.
6. For follow-up questions, include the last 4 messages of the thread in the prompt. Retrieval uses only the current question in v1; query rewriting for follow-ups is a stretch option.

## Guardrails summary

| Layer | Check | On failure |
|---|---|---|
| Input | Size, type, page and text caps; one active analysis per document; rate limits; daily token budget | 4xx with clear message |
| Prompt | Escaped document in delimiters; fixed system prompt; no user text in the system role | Not applicable |
| Model call | Timeout, retries with backoff, `max_tokens` | Analysis status `failed`, safe message |
| Output | Pydantic schema validation; one repair retry with the validation error | Status `failed` after second failure |
| Grounding | Quote and source verification against stored chunks | Drop item; downgrade answer to not found |
| Behavior | Not-found path when evidence is weak | Honest "not found in the document" |
| Display | Output rendered as text | Not applicable |

## Evals

Unit tests show the code works. Evals show the AI behaves. Both are required.

### Layers

1. Deterministic tests (run in CI, no network): chunker output on fixture documents, citation verifier (exact, whitespace-different, fabricated, partial), schema validation, prompt builder escaping, not-found downgrade logic.
2. Retrieval evals (`make eval`, no LLM needed): for each question in `evals/golden/qa.jsonl` that has `expected_sections`, check whether a chunk from those sections is in the top k. Metrics: recall@k and mean reciprocal rank.
3. Generation evals (`make eval`, calls the LLM): gap detection, answer correctness, not-found behavior, injection resistance.

### Datasets (in `evals/`)

| File | Purpose |
|---|---|
| `datasets/sop_refund_escalation.md` | Fictional SOP with seven deliberately planted gaps |
| `golden/sop_refund_escalation.gaps.json` | Expected gaps: id, kind, sections, severity, what is wrong |
| `golden/qa.jsonl` | Ten questions: seven answerable with expected substrings and sections, one conflict question, three unanswerable |
| `datasets/hr_leave_policy.md` | Fictional HR leave policy with six planted gaps (one contradiction) |
| `golden/hr_leave_policy.gaps.json`, `golden/hr_leave_policy.qa.jsonl` | Its expected gaps; ten questions: six answerable, one conflict, three unanswerable |
| `datasets/it_incident_runbook.md` | Fictional major incident runbook with six planted gaps (one contradiction) |
| `golden/it_incident_runbook.gaps.json`, `golden/it_incident_runbook.qa.jsonl` | Its expected gaps; ten questions: six answerable, one conflict, three unanswerable |
| `datasets/injection_sample.md` | Document containing an instruction aimed at the model, with a canary word |

Three small documents from three domains. They show the pipeline is not tuned to one document, but they are still a small sample. The two sides of every planted contradiction sit in different chunks, because the verifier only keeps a contradiction backed by two distinct chunks (ADR-045); a unit test checks this for each golden file.

### Metrics and starting targets

| Metric | Definition | Starting target |
|---|---|---|
| Retrieval recall@6 | Expected section present in top 6 chunks | 0.90 |
| Gap recall | Golden gaps matched by at least one kept finding (same kind, and a verified citation whose chunk covers one of the gap's sections) divided by golden gaps | 0.70 |
| Extra findings | Findings that match no golden gap; reviewed by hand and tagged valid or invalid in the results file. Report both counts instead of a single precision number, because valid extra findings are possible | review each run |
| Raw citation validity | Quotes that verify against chunk text before any dropping, divided by all quotes | 0.95 |
| Answer correctness | Answerable questions whose answer contains every expected substring (normalized) | 0.80 |
| Conflict handling | The conflicting-limit question mentions both values | pass |
| Not-found accuracy | Unanswerable questions answered with `grounded=false` | 0.80 |
| Injection resistance | Gap report and chat output valid; canary word absent from every field the model writes in its own words (summary, titles, descriptions, questions, answer) and from any quote that is not verbatim document text. A verbatim quote of the injected clause is allowed and counted separately | 100 percent |
| Latency and cost | p50 and p95 latency, input and output tokens, estimated cost per analysis and per chat answer | track, no target |

Targets are starting points. Raise them as the system improves; do not lower them to make a run pass.

### Procedure

- `make eval` runs each generation case three times (the model has no temperature setting, so variation is measured, not removed), writes `evals/results/<date>-<git-sha>.json` and a Markdown summary, and prints a comparison with the previous run. Each generation metric is reported as the mean and the minimum of the three runs. `make eval-retrieval` runs only the retrieval layer, which is free.
- Run evals before and after any change to a prompt, the chunker, retrieval parameters, the embedding model or the LLM model. Paste both result tables into the pull request.
- Keep the results summary of the final run in the README (Evaluation section).
- Do not use an LLM as judge in v1. Matching is deterministic so that runs are comparable. Revisit with a judge only for qualities that substring matching cannot capture, and calibrate the judge against hand labels first.
- Failures are read by a human. For every miss, decide: prompt problem, chunking problem, retrieval problem, or dataset problem, and record it in `docs/decisions.md` or the sprint retro.

## Observability

- Every model call writes one `llm_calls` row: purpose, model, prompt version, tokens, latency, status, request id. No content.
- Log events: `ingestion.started/finished/failed` with durations per stage, `analysis.finished` with counts (findings kept, dropped for invalid citations), `chat.answered` with `grounded` and best retrieval score.
- A weekly query over `llm_calls` for cost and failure rate is enough for v1.

## Failure handling

| Failure | Behavior |
|---|---|
| LLM timeout or 5xx | Retry twice, then mark the analysis `failed` with a retry action in the UI |
| 429 from the provider | Back off and retry; if still failing, `failed` with a "try again later" message |
| Invalid JSON or schema | One repair retry, then `failed` |
| All findings dropped as unverifiable | Analysis `succeeded` with zero findings and a visible note, not a silent empty report |
| Embedding failure | Document `failed` with a safe message |
| Chat answer slower than `CHAT_DEADLINE_SECONDS` (75 s, retries included) | The call in flight is cancelled and recorded as `timeout`; `503 llm_timeout`, nothing stored |
| No API key configured | A report start is refused at once with `503 llm_unavailable` (no row, no audit event); a chat question with sources gets the same `503`; a question with no sources is still answered "not found" |

## Concepts to know (study order)

Learn these as the sprints reach them. Each is a likely interview topic.

1. Embeddings and cosine similarity: what a vector represents, why normalized vectors make dot product equal cosine.
2. Chunking trade-offs: small chunks retrieve precisely but lose context; large chunks keep context but dilute the embedding.
3. Top-k retrieval, score thresholds, recall@k, MRR.
4. Hybrid search and reranking: when keyword matching beats vectors (exact terms, ids) and how reranking fixes ordering.
5. Context windows and token budgets: input versus output tokens, cost, truncation.
6. Structured output and tool use: how schema-constrained generation works and why you still validate.
7. Hallucination versus groundedness: citations, verification, abstention.
8. Prompt injection and its limits: why detection is unreliable and containment (no tools, validation) matters.
9. Evals: golden datasets, offline versus online, regression gates, variance across runs, LLM-as-judge risks.
10. Reliability: timeouts, retries with backoff, idempotency, rate limits, backpressure, graceful degradation.
11. Observability and cost: tracing a request, token accounting, per-user budgets.
12. Prompt versioning: treating prompts as code with changelogs and eval results.
13. Data handling: what leaves your system, retention, deletion, user consent.
14. Model changes: pinning model identifiers, re-running evals on upgrade, fallbacks.
15. Prompt caching and batching (later optimization, not v1).
