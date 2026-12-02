import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from eval_costs import estimate_cost
from eval_results import comparison_lines, results_stem
from eval_scoring import (
    AnswerOutcome,
    FindingSummary,
    GoldenGap,
    GoldenQuestion,
    compare,
    contains_all,
    finding_matches_gap,
    load_gaps,
    load_qa,
    mean_and_min,
    percentile,
    score_answers,
    score_findings,
)
from retrieval_eval import label_covers
from run import DATASETS, Dataset

from app.modules.ingestion.chunker import chunk_document
from app.modules.ingestion.structure import extract_document

CONTRADICTION = GoldenGap("G1", "contradiction", ["3.1", "5.3"])
UNCLEAR = GoldenGap("G2", "unclear", ["4.1"])


def finding(kind: str, *labels: str | None) -> FindingSummary:
    return FindingSummary(kind, "high", "title", list(labels))


def test_contains_all_ignores_case_whitespace_and_width() -> None:
    assert contains_all("Approval by the  Team\nLead.", ["team lead"])
    assert contains_all(f"Limit: {chr(0xFF15)},000", ["5,000"])  # full-width digit five
    assert not contains_all("5,000 only", ["5,000", "2,500"])


def test_a_finding_matches_on_kind_and_a_covering_section() -> None:
    assert finding_matches_gap(finding("contradiction", "3.1-3.5", "5.1-5.4"), CONTRADICTION)
    assert finding_matches_gap(finding("unclear", "4.1-4.3"), UNCLEAR)
    assert not finding_matches_gap(finding("missing", "4.1-4.3"), UNCLEAR)
    assert not finding_matches_gap(finding("unclear", "6.1-6.2"), UNCLEAR)
    assert not finding_matches_gap(finding("unclear"), UNCLEAR)
    assert not finding_matches_gap(finding("unclear", None), UNCLEAR)


def test_score_findings_counts_recall_and_lists_extras() -> None:
    findings = [
        finding("unclear", "4.1-4.3"),
        finding("unclear", "4.1-4.3"),
        finding("missing", "7.1"),
    ]
    score = score_findings(findings, [CONTRADICTION, UNCLEAR])
    assert score.matched_gap_ids == ["G2"]
    assert score.extra_indexes == [2]
    assert score.recall == 0.5


def test_score_answers_by_question_type() -> None:
    questions = {
        "A1": GoldenQuestion("A1", "q", "answerable", ["team lead"]),
        "A2": GoldenQuestion("A2", "q", "answerable", ["finance"]),
        "C1": GoldenQuestion("C1", "q", "conflict", ["5,000", "2,500"]),
        "U1": GoldenQuestion("U1", "q", "unanswerable", []),
        "U2": GoldenQuestion("U2", "q", "unanswerable", []),
    }
    outcomes = [
        AnswerOutcome("A1", "answerable", "A team lead approves.", True),
        AnswerOutcome("A2", "answerable", "This is not found in the document.", False),
        AnswerOutcome("C1", "conflict", "3.1 says 5,000 but 5.3 says 2,500.", True),
        AnswerOutcome("U1", "unanswerable", "This is not found in the document.", False),
        AnswerOutcome("U2", "unanswerable", "A guess.", True),
    ]
    score = score_answers(outcomes, questions)
    assert score.correctness == 0.5
    assert score.conflict_handled is True
    assert score.not_found_accuracy == 0.5


def test_score_answers_without_a_type_reports_none() -> None:
    score = score_answers([], {})
    assert (score.correctness, score.conflict_handled, score.not_found_accuracy) == (
        None,
        None,
        None,
    )


def test_percentile_and_mean_and_min() -> None:
    assert percentile([], 50) is None
    assert percentile([7.0], 95) == 7.0
    assert percentile([float(n) for n in range(1, 102)], 50) == 51.0
    assert mean_and_min([1.0, None, 0.5]) == (0.5, 0.0)
    assert mean_and_min([]) == (None, None)


def test_compare_marks_new_metrics() -> None:
    rows = compare({"a": 0.5}, {"a": 0.75, "b": 1.0})
    assert rows == [("a", 0.5, 0.75, 0.25), ("b", None, 1.0, None)]


def test_cost_for_a_known_and_an_unknown_model() -> None:
    assert estimate_cost("claude-sonnet-5-5", 1_000_000, 100_000) == pytest.approx(3.0)
    assert estimate_cost("some-other-model", 10, 10) is None


def test_results_stem_never_reuses_a_name(tmp_path: Path) -> None:
    now = datetime(2026, 12, 2, tzinfo=UTC)
    assert results_stem(tmp_path, now, "abc1234") == "2026-12-02-abc1234"
    (tmp_path / "2026-12-02-abc1234.json").write_text("{}")
    assert results_stem(tmp_path, now, "abc1234") == "2026-12-02-abc1234-2"


def test_comparison_lines_with_and_without_a_previous_run() -> None:
    assert "No earlier run" in comparison_lines(None, {"a": 1.0})[0]
    lines = comparison_lines(("old", {"metrics": {"a": 0.5}}), {"a": 0.75})
    assert lines[-1] == "| a | 0.5 | 0.75 | 0.25 |"


@pytest.mark.parametrize("dataset", DATASETS, ids=lambda d: d.name)
def test_golden_files_fit_their_document(dataset: Dataset) -> None:
    chunks = chunk_document(extract_document(dataset.document.read_bytes(), "text/markdown"))
    labels = [chunk.section_label for chunk in chunks]
    gaps = load_gaps(dataset.gaps)
    questions = load_qa(dataset.questions)

    assert len({gap.id for gap in gaps}) == len(gaps) >= 5
    assert {gap.kind for gap in gaps} == {"missing", "unclear", "contradiction"}
    for gap in gaps:
        for section in gap.sections:
            assert any(label_covers(label, section) for label in labels), (gap.id, section)
        if gap.kind == "contradiction":
            # The verifier needs two distinct chunks for a contradiction (ADR-045).
            covering = {label for label in labels for s in gap.sections if label_covers(label, s)}
            assert len(covering) >= 2, gap.id

    rows = [json.loads(line) for line in dataset.questions.read_text().splitlines() if line]
    assert len({q.id for q in questions}) == len(questions)
    for row in rows:
        assert row["type"] in {"answerable", "conflict", "unanswerable"}
        assert bool(row["expected_sections"]) == (row["type"] != "unanswerable")
        for section in row["expected_sections"]:
            assert any(label_covers(label, section) for label in labels), (row["id"], section)
    assert sum(1 for row in rows if row["type"] == "unanswerable") >= 3
    assert sum(1 for row in rows if row["type"] == "conflict") == 1
