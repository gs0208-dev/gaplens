"""Writing an eval run to evals/results/ and comparing it with the run before."""

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from eval_scoring import compare


def git_sha(repo: Path) -> str:
    """Short commit id, with -dirty when the working tree has uncommitted changes."""
    git = shutil.which("git")
    if git is None:
        return "nogit"
    # Fixed arguments and no shell, so nothing outside this file reaches the command line.
    sha = subprocess.run(  # noqa: S603
        [git, "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True, check=False
    ).stdout.strip()
    status = subprocess.run(  # noqa: S603
        [git, "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=False
    ).stdout.strip()
    return f"{sha or 'nogit'}{'-dirty' if status else ''}"


def results_stem(results_dir: Path, now: datetime, sha: str) -> str:
    """<date>-<sha>, then -2, -3 and so on, so a run never overwrites an earlier one."""
    base = f"{now:%Y-%m-%d}-{sha}"
    stem, number = base, 1
    while (results_dir / f"{stem}.json").exists():
        number += 1
        stem = f"{base}-{number}"
    return stem


def latest_results(results_dir: Path) -> tuple[str, dict[str, Any]] | None:
    files = sorted(results_dir.glob("*.json"), key=lambda path: path.stat().st_mtime)
    if not files:
        return None
    return files[-1].stem, json.loads(files[-1].read_text())


def _number(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}".rstrip("0").rstrip(".")


def comparison_lines(
    previous: tuple[str, dict[str, Any]] | None, metrics: dict[str, float]
) -> list[str]:
    if previous is None:
        return ["No earlier run in evals/results/ to compare with."]
    name, payload = previous
    lines = [
        f"Compared with {name}.",
        "",
        "| Metric | Before | After | Change |",
        "|---|---|---|---|",
    ]
    for metric, before, after, change in compare(payload.get("metrics", {}), metrics):
        lines.append(f"| {metric} | {_number(before)} | {_number(after)} | {_number(change)} |")
    return lines


def render_markdown(payload: dict[str, Any], comparison: list[str]) -> str:
    lines = [
        f"# Eval run {payload['name']}",
        "",
        f"Model: {payload['model'] or 'none (retrieval only)'}. "
        f"Prompts: {', '.join(payload['prompt_versions'])}. "
        f"Runs per case: {payload['runs']}. Retrieval top k: {payload['retrieval_top_k']}, "
        f"min score: {payload['retrieval_min_score']}.",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
    ]
    lines += [f"| {name} | {_number(value)} |" for name, value in payload["metrics"].items()]
    lines += ["", "## Comparison", "", *comparison]

    extras = payload.get("extra_findings", [])
    lines += ["", "## Extra findings to review", ""]
    if not extras:
        lines.append("None.")
    for extra in extras:
        sections = ", ".join(str(label) for label in extra["sections"]) or "no citation"
        lines.append(
            f"- {extra['dataset']}, run {extra['run']}: {extra['kind']} ({sections}): "
            f"{extra['title']}"
        )
    lines.append("")
    return "\n".join(lines)


def write_results(
    results_dir: Path, stem: str, payload: dict[str, Any], markdown: str
) -> tuple[Path, Path]:
    results_dir.mkdir(parents=True, exist_ok=True)
    json_path = results_dir / f"{stem}.json"
    markdown_path = results_dir / f"{stem}.md"
    json_path.write_text(json.dumps(payload, indent=2) + "\n")
    markdown_path.write_text(markdown)
    return json_path, markdown_path
