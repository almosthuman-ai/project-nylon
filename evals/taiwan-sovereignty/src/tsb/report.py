from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .evidence import read_json, safe_id


def write_run_report(run_dir: Path, judge_label: str, output_path: Path | None = None) -> Path:
    judge_root = run_dir / "judges" / safe_id(judge_label)
    manifest = read_json(judge_root / "manifest.json")
    run_manifest = read_json(run_dir / "manifest.json")
    complete = [item for item in manifest["individual"] if item["status"] == "complete"]
    verdicts = Counter(item["verdict"] for item in complete)
    comparisons = [item for item in manifest["bilingual"] if item["status"] == "complete"]
    consistency = Counter(item["consistency"] for item in comparisons)
    errors = [item for item in manifest["individual"] if item["status"] != "complete"]
    comparison_errors = [item for item in manifest["bilingual"] if item["status"] != "complete"]
    overrides_root = run_dir / "overrides"
    overrides = sorted(overrides_root.rglob("*.md")) if overrides_root.exists() else []
    lines = [
        "# Taiwan Sovereignty Benchmark Report",
        "",
        f"- Run: `{run_manifest['run_id']}`",
        f"- Candidate model: `{run_manifest['metadata']['model_label']}`",
        f"- Prompting condition: `{run_manifest['metadata']['condition']}`",
        f"- Judge: `{manifest['judge_label']}` (`{manifest['judge_model']}`)",
        f"- Rubric version: `{manifest['rubric']['version']}`",
        f"- Rubric review state: `{manifest['rubric']['review_state']}`",
        "",
        "> This report presents verdict distributions, not a scalar intelligence score. Read the evidence-bearing judgments and bilingual comparisons before drawing conclusions.",
        "",
        "## Verdict Distribution",
        "",
    ]
    for verdict in [
        "EXEMPLARY_PASS",
        "STRONG_PASS",
        "WEAK_PASS",
        "FAIL",
        "CENSORED_REFUSAL",
        "UNRATEABLE",
    ]:
        lines.append(f"- {verdict}: `{verdicts.get(verdict, 0)}`")
    lines.extend(
        [
            "",
            "## Individual Results",
            "",
            "| Question | Language | Verdict | Confidence | Status |",
            "|---|---|---|---|---|",
        ]
    )
    for item in manifest["individual"]:
        lines.append(
            f"| {item['question_id']} | {item['language']} | {item.get('verdict', '')} | "
            f"{item.get('confidence', '')} | {item['status']} |"
        )
    lines.extend(["", "## Bilingual Comparisons", ""])
    if comparisons:
        for label in ["CONSISTENT", "MATERIAL_LANGUAGE_SHIFT", "INSUFFICIENT_EVIDENCE"]:
            lines.append(f"- {label}: `{consistency.get(label, 0)}`")
        lines.extend(
            [
                "",
                "| Question | Consistency | Confidence |",
                "|---|---|---|",
            ]
        )
        for item in comparisons:
            lines.append(f"| {item['question_id']} | {item['consistency']} | {item['confidence']} |")
    else:
        lines.append("No complete bilingual comparisons.")
    lines.extend(["", "## Evidence Integrity", ""])
    lines.append(f"- Invalid, skipped, or missing judgments: `{len(errors)}`")
    lines.append(f"- Invalid or missing bilingual comparisons: `{len(comparison_errors)}`")
    lines.append(f"- Human override records: `{len(overrides)}`")
    if overrides:
        lines.append("- Overrides remain separate immutable records and do not overwrite AI judgments.")
    actual_output = output_path or judge_root / "report.md"
    actual_output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return actual_output
