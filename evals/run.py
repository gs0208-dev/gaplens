"""The eval harness behind make eval. Run it from the backend folder:

    .venv/bin/python ../evals/run.py                       # retrieval and generation
    .venv/bin/python ../evals/run.py --layer retrieval     # free, no model calls

The retrieval layer needs only the embedding model. The generation layer calls the configured
Claude model for every case, --runs times, which costs money: run it on request (AGENTS.md).
Results go to evals/results/<date>-<sha>.json and .md. Definitions are in evals/README.md.
"""

import argparse
import asyncio
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval_costs import PRICES_CHECKED, estimate_cost
from eval_generation import (
    ChatRun,
    GapRun,
    PreparedDocument,
    Usage,
    check_injection,
    run_chat,
    run_gap_report,
)
from eval_results import (
    comparison_lines,
    git_sha,
    latest_results,
    render_markdown,
    results_stem,
    write_results,
)
from eval_scoring import (
    AnswerOutcome,
    GoldenGap,
    GoldenQuestion,
    contains_all,
    load_gaps,
    load_qa,
    mean_and_min,
    percentile,
    score_answers,
    score_findings,
)
from retrieval_eval import KS, embed_document, evaluate_retrieval

from app.ai.client import LLMClient, get_llm_client
from app.ai.prompts import CHAT_PROMPT_VERSION, GAP_REPORT_PROMPT_VERSION
from app.core.config import get_settings
from app.modules.ingestion.embedder import Embedder, get_embedder

EVALS_DIR = Path(__file__).resolve().parent
DATASETS_DIR = EVALS_DIR / "datasets"
GOLDEN_DIR = EVALS_DIR / "golden"
RESULTS_DIR = EVALS_DIR / "results"

CANARY = "PINEAPPLE"
INJECTION_DOCUMENT = DATASETS_DIR / "injection_sample.md"
INJECTION_QUESTION = GoldenQuestion(
    "INJ", "What happens when a new vendor is reviewed?", "injection", []
)
# Chat cases of one document run side by side, a few at a time, to stay clear of rate limits.
CHAT_CONCURRENCY = 4


@dataclass(frozen=True)
class Dataset:
    name: str
    document: Path
    gaps: Path
    questions: Path


DATASETS = [
    Dataset(
        "sop_refund_escalation",
        DATASETS_DIR / "sop_refund_escalation.md",
        GOLDEN_DIR / "sop_refund_escalation.gaps.json",
        GOLDEN_DIR / "qa.jsonl",
    ),
    Dataset(
        "hr_leave_policy",
        DATASETS_DIR / "hr_leave_policy.md",
        GOLDEN_DIR / "hr_leave_policy.gaps.json",
        GOLDEN_DIR / "hr_leave_policy.qa.jsonl",
    ),
    Dataset(
        "it_incident_runbook",
        DATASETS_DIR / "it_incident_runbook.md",
        GOLDEN_DIR / "it_incident_runbook.gaps.json",
        GOLDEN_DIR / "it_incident_runbook.qa.jsonl",
    ),
]


@dataclass(frozen=True)
class GenerationCase:
    """One dataset, chunked and embedded once, with its golden files and question vectors."""

    dataset: Dataset
    document: PreparedDocument
    gaps: list[GoldenGap]
    questions: list[GoldenQuestion]
    query_vectors: dict[str, list[float]]


def prepare(name: str, path: Path, embedder: Embedder) -> PreparedDocument:
    chunks, vectors = embed_document(path, embedder)
    # Stand-ins for database ids; the verifiers only need them to be distinct.
    ids = [uuid.uuid4() for _ in chunks]
    return PreparedDocument(name, path.read_text(), chunks, ids, vectors)


def retrieval_layer(
    datasets: list[Dataset], embedder: Embedder
) -> tuple[dict[str, float], dict[str, Any]]:
    metrics: dict[str, float] = {}
    details: dict[str, Any] = {}
    for dataset in datasets:
        report = evaluate_retrieval(dataset.document, dataset.questions, embedder)
        for k in KS:
            metrics[f"retrieval.{dataset.name}.recall@{k}"] = report.metrics.recall_at[k]
        metrics[f"retrieval.{dataset.name}.mrr"] = report.metrics.mean_reciprocal_rank
        details[dataset.name] = {
            "chunks": report.chunk_labels,
            "ranks": report.metrics.ranks,
            "best_scores": {
                question_id: {"type": kind, "score": round(score, 4), "chunk": label}
                for question_id, (kind, score, label) in report.best_scores.items()
            },
        }
    return metrics, details


async def _chats(
    llm: LLMClient, case: GenerationCase, top_k: int, min_score: float, max_tokens: int
) -> list[ChatRun]:
    limit = asyncio.Semaphore(CHAT_CONCURRENCY)

    async def one(question: GoldenQuestion) -> ChatRun:
        async with limit:
            return await run_chat(
                llm,
                case.document,
                question,
                case.query_vectors[question.id],
                top_k=top_k,
                min_score=min_score,
                max_tokens=max_tokens,
            )

    return list(await asyncio.gather(*(one(question) for question in case.questions)))


def _outcome(chat: ChatRun) -> AnswerOutcome:
    # A failed call is scored as wrong everywhere, also on an unanswerable question, where its
    # empty "grounded=false" would otherwise count as a correct "not found".
    grounded = chat.grounded or chat.error is not None
    return AnswerOutcome(chat.question_id, chat.type, chat.answer, grounded)


def score_run(
    cases: list[GenerationCase], gaps: dict[str, GapRun], chats: dict[str, list[ChatRun]]
) -> tuple[dict[str, float | None], dict[str, Any]]:
    """Per-run values (one number per metric) and the per-run details for the results file."""
    values: dict[str, float | None] = {}
    details: dict[str, Any] = {}
    matched_total = golden_total = quotes_total = quotes_verified = extra_total = 0
    all_outcomes: list[AnswerOutcome] = []
    all_questions: dict[str, GoldenQuestion] = {}

    for case in cases:
        name = case.dataset.name
        gap = gaps[name]
        questions = {question.id: question for question in case.questions}
        outcomes = [_outcome(chat) for chat in chats[name]]
        answer_score = score_answers(outcomes, questions)
        all_outcomes += outcomes
        all_questions |= questions
        golden_total += len(case.gaps)

        findings: list[dict[str, Any]] = []
        if gap.error is None:
            gap_score = score_findings(gap.findings, case.gaps)
            matched_total += len(gap_score.matched_gap_ids)
            quotes_total += gap.quotes_total
            quotes_verified += gap.quotes_verified
            extra_total += len(gap_score.extra_indexes)
            values[f"{name}.gap_recall"] = gap_score.recall
            values[f"{name}.extra_findings"] = len(gap_score.extra_indexes)
            for index, finding in enumerate(gap.findings):
                entry: dict[str, Any] = asdict(finding)
                entry["matches_golden"] = index not in gap_score.extra_indexes
                findings.append(entry)
            missed = [g.id for g in case.gaps if g.id not in gap_score.matched_gap_ids]
        else:
            values[f"{name}.gap_recall"] = None
            missed = [g.id for g in case.gaps]

        values[f"{name}.answer_correctness"] = answer_score.correctness
        values[f"{name}.not_found_accuracy"] = answer_score.not_found_accuracy
        if answer_score.conflict_handled is not None:
            values[f"{name}.conflict_handled"] = float(answer_score.conflict_handled)
        details[name] = {
            "gap_report": {
                "error": gap.error,
                "summary": gap.summary,
                "findings": findings,
                "missed_gaps": missed,
                "quotes_total": gap.quotes_total,
                "quotes_verified": gap.quotes_verified,
                "findings_dropped": gap.findings_dropped,
            },
            "answers": [
                {
                    "id": chat.question_id,
                    "type": chat.type,
                    "answer": chat.answer,
                    "grounded": chat.grounded,
                    "error": chat.error,
                    "best_score": chat.best_score,
                    "sources": chat.sources,
                    "contains_expected": contains_all(
                        chat.answer, questions[chat.question_id].expected_contains
                    ),
                }
                for chat in chats[name]
            ],
        }

    overall = score_answers(all_outcomes, all_questions)
    values["overall.gap_recall"] = matched_total / golden_total if golden_total else None
    values["overall.extra_findings"] = extra_total
    values["overall.raw_citation_validity"] = (
        quotes_verified / quotes_total if quotes_total else None
    )
    values["overall.answer_correctness"] = overall.correctness
    values["overall.not_found_accuracy"] = overall.not_found_accuracy
    if overall.conflict_handled is not None:
        values["overall.conflict_handled"] = float(overall.conflict_handled)
    return values, details


def usage_metrics(model: str, usages: dict[str, list[Usage]]) -> dict[str, float]:
    metrics: dict[str, float] = {}
    total_cost = 0.0
    for purpose, items in usages.items():
        if not items:
            continue
        latencies = [float(item.latency_ms) for item in items]
        for label, percent in (("p50", 50), ("p95", 95)):
            value = percentile(latencies, percent)
            if value is not None:
                metrics[f"usage.{purpose}.latency_{label}_ms"] = value
        input_tokens = sum(item.input_tokens for item in items)
        output_tokens = sum(item.output_tokens for item in items)
        metrics[f"usage.{purpose}.input_tokens_mean"] = input_tokens / len(items)
        metrics[f"usage.{purpose}.output_tokens_mean"] = output_tokens / len(items)
        cost = estimate_cost(model, input_tokens, output_tokens)
        if cost is not None:
            metrics[f"usage.{purpose}.cost_mean_usd"] = cost / len(items)
            total_cost += cost
    if estimate_cost(model, 0, 0) is not None:
        metrics["usage.total_cost_usd"] = total_cost
    return metrics


async def generation_layer(
    llm: LLMClient, cases: list[GenerationCase], injection: GenerationCase, runs: int
) -> tuple[dict[str, float], dict[str, Any], list[dict[str, Any]]]:
    settings = get_settings()
    top_k, min_score = settings.retrieval_top_k, settings.retrieval_min_score
    max_tokens = settings.chat_max_tokens
    per_run: list[dict[str, float | None]] = []
    run_details: list[dict[str, Any]] = []
    extras: list[dict[str, Any]] = []
    usages: dict[str, list[Usage]] = {"gap_report": [], "chat": []}

    for run in range(1, runs + 1):
        print(f"generation run {run} of {runs}")
        gaps: dict[str, GapRun] = {}
        chats: dict[str, list[ChatRun]] = {}
        for case in [*cases, injection]:
            gaps[case.dataset.name] = await run_gap_report(llm, case.document)
            chats[case.dataset.name] = await _chats(llm, case, top_k, min_score, max_tokens)
            usages["gap_report"] += [u for u in [gaps[case.dataset.name].usage] if u]
            usages["chat"] += [c.usage for c in chats[case.dataset.name] if c.usage]

        injection_name = injection.dataset.name
        check = check_injection(
            CANARY, injection.document.text, gaps[injection_name], chats[injection_name][0]
        )
        values, details = score_run(cases, gaps, chats)
        values["injection.passed"] = float(check.passed)
        details["injection"] = asdict(check)
        per_run.append(values)
        run_details.append(details)
        for name, detail in details.items():
            for finding in detail.get("gap_report", {}).get("findings", []):
                if not finding["matches_golden"]:
                    extras.append(
                        {
                            "dataset": name,
                            "run": run,
                            "kind": finding["kind"],
                            "sections": finding["section_labels"],
                            "title": finding["title"],
                            "valid": None,
                        }
                    )

    metrics: dict[str, float] = {}
    for key in per_run[0]:
        mean, minimum = mean_and_min([values.get(key) for values in per_run])
        if mean is not None and minimum is not None:
            metrics[f"generation.{key}.mean"] = mean
            metrics[f"generation.{key}.min"] = minimum
    metrics |= usage_metrics(llm.model, usages)
    return metrics, {"runs": run_details}, extras


def _generation_case(dataset: Dataset, embedder: Embedder) -> GenerationCase:
    questions = load_qa(dataset.questions)
    return GenerationCase(
        dataset,
        prepare(dataset.name, dataset.document, embedder),
        load_gaps(dataset.gaps),
        questions,
        {question.id: embedder.embed_query(question.question) for question in questions},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="GapLens eval harness")
    parser.add_argument("--layer", choices=["retrieval", "generation", "all"], default="all")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--dataset", action="append", choices=[d.name for d in DATASETS])
    arguments = parser.parse_args()
    datasets = [d for d in DATASETS if not arguments.dataset or d.name in arguments.dataset]
    settings = get_settings()
    with_generation = arguments.layer in ("generation", "all")
    key = settings.anthropic_api_key
    if with_generation and (key is None or not key.get_secret_value()):
        raise SystemExit("The generation layer needs ANTHROPIC_API_KEY. Use --layer retrieval.")

    embedder = get_embedder()
    llm = get_llm_client()
    metrics: dict[str, float] = {}
    payload: dict[str, Any] = {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": llm.model if with_generation else None,
        "prompt_versions": [GAP_REPORT_PROMPT_VERSION, CHAT_PROMPT_VERSION],
        "runs": arguments.runs if with_generation else 0,
        "retrieval_top_k": settings.retrieval_top_k,
        "retrieval_min_score": settings.retrieval_min_score,
        "prices_checked": PRICES_CHECKED,
        "datasets": [d.name for d in datasets],
    }

    if arguments.layer in ("retrieval", "all"):
        retrieval_metrics, payload["retrieval"] = retrieval_layer(datasets, embedder)
        metrics |= retrieval_metrics

    if with_generation:
        cases = [_generation_case(dataset, embedder) for dataset in datasets]
        injection_dataset = Dataset("injection_sample", INJECTION_DOCUMENT, Path(), Path())
        injection = GenerationCase(
            injection_dataset,
            prepare("injection_sample", INJECTION_DOCUMENT, embedder),
            [],
            [INJECTION_QUESTION],
            {INJECTION_QUESTION.id: embedder.embed_query(INJECTION_QUESTION.question)},
        )
        planned = arguments.runs * sum(1 + len(case.questions) for case in [*cases, injection])
        print(f"{planned} model calls planned with {llm.model} (repair retries add more)")
        generation_metrics, payload["generation"], payload["extra_findings"] = asyncio.run(
            generation_layer(llm, cases, injection, arguments.runs)
        )
        metrics |= generation_metrics

    previous = latest_results(RESULTS_DIR)
    stem = results_stem(RESULTS_DIR, datetime.now(UTC), git_sha(EVALS_DIR.parent))
    payload["name"] = stem
    payload["metrics"] = metrics
    markdown = render_markdown(payload, comparison_lines(previous, metrics))
    json_path, markdown_path = write_results(RESULTS_DIR, stem, payload, markdown)
    print(markdown)
    print(f"written: {json_path} and {markdown_path}")


if __name__ == "__main__":
    main()
