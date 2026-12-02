"""Deterministic scoring for the generation evals. Pure functions, no model and no network.

Definitions are in docs/ai-engineering.md (Evals) and evals/README.md.
"""

import json
import re
import statistics
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from retrieval_eval import label_covers

_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class GoldenGap:
    id: str
    kind: str
    sections: list[str]


@dataclass(frozen=True)
class GoldenQuestion:
    id: str
    question: str
    type: str
    expected_contains: list[str]


@dataclass(frozen=True)
class FindingSummary:
    """A verified finding, reduced to what matching needs plus what a reviewer reads."""

    kind: str
    severity: str
    title: str
    section_labels: list[str | None]


@dataclass(frozen=True)
class GapScore:
    matched_gap_ids: list[str]
    # Positions in the findings list of findings that match no golden gap.
    extra_indexes: list[int]
    recall: float


@dataclass(frozen=True)
class AnswerOutcome:
    question_id: str
    type: str
    answer: str
    grounded: bool


@dataclass(frozen=True)
class AnswerScore:
    correctness: float | None
    conflict_handled: bool | None
    not_found_accuracy: float | None


def load_gaps(path: Path) -> list[GoldenGap]:
    data = json.loads(path.read_text())
    return [GoldenGap(gap["id"], gap["kind"], gap["sections"]) for gap in data["gaps"]]


def load_qa(path: Path) -> list[GoldenQuestion]:
    rows = (json.loads(line) for line in path.read_text().splitlines() if line.strip())
    return [
        GoldenQuestion(row["id"], row["question"], row["type"], row["expected_contains"])
        for row in rows
    ]


def normalize(text: str) -> str:
    return _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", text).casefold()).strip()


def contains_all(answer: str, expected: list[str]) -> bool:
    normalized = normalize(answer)
    return all(normalize(part) in normalized for part in expected)


def finding_matches_gap(finding: FindingSummary, gap: GoldenGap) -> bool:
    """Same kind, and a verified citation lies in one of the gap's sections."""
    return finding.kind == gap.kind and any(
        label_covers(label, section) for label in finding.section_labels for section in gap.sections
    )


def score_findings(findings: list[FindingSummary], gaps: list[GoldenGap]) -> GapScore:
    matched = [gap.id for gap in gaps if any(finding_matches_gap(f, gap) for f in findings)]
    extras = [
        index
        for index, finding in enumerate(findings)
        if not any(finding_matches_gap(finding, gap) for gap in gaps)
    ]
    return GapScore(matched, extras, len(matched) / len(gaps) if gaps else 0.0)


def _share(passed: list[bool]) -> float | None:
    return sum(passed) / len(passed) if passed else None


def score_answers(
    outcomes: list[AnswerOutcome], questions: dict[str, GoldenQuestion]
) -> AnswerScore:
    """Correctness counts only answerable questions; a "not found" there is simply wrong."""
    correct = [
        contains_all(o.answer, questions[o.question_id].expected_contains)
        for o in outcomes
        if o.type == "answerable"
    ]
    conflicts = [
        contains_all(o.answer, questions[o.question_id].expected_contains)
        for o in outcomes
        if o.type == "conflict"
    ]
    not_found = [not o.grounded for o in outcomes if o.type == "unanswerable"]
    return AnswerScore(
        correctness=_share(correct),
        conflict_handled=all(conflicts) if conflicts else None,
        not_found_accuracy=_share(not_found),
    )


def percentile(values: list[float], percent: int) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[percent - 1]


def mean_and_min(values: list[float | None]) -> tuple[float | None, float | None]:
    """Over repeated runs. A run that produced no value (a failed call) counts as 0."""
    if not values:
        return None, None
    filled = [value if value is not None else 0.0 for value in values]
    return sum(filled) / len(filled), min(filled)


def compare(
    previous: dict[str, float], current: dict[str, float]
) -> list[tuple[str, float | None, float, float | None]]:
    """(metric, before, after, change) for every current metric; before is None when new."""
    rows: list[tuple[str, float | None, float, float | None]] = []
    for name, after in current.items():
        before = previous.get(name)
        rows.append((name, before, after, None if before is None else after - before))
    return rows
