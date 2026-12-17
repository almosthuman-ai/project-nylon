from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from .corpus import artifact_identity
from .evidence import safe_id, utc_now, utc_stamp, write_json
from .judge import invoke_judge, render_judge_packet
from .markdown import parse_metadata
from .models import CalibrationCase, Question
from .provider import ChatProvider


def calibrate_judge(
    *,
    cases: list[CalibrationCase],
    questions: list[Question],
    provider: ChatProvider,
    judge_model: str,
    judge_label: str,
    rubric_path: Path,
    judge_prompt_path: Path,
    output_root: Path,
    calibration_id: str | None = None,
) -> Path:
    question_map = {question.question_id: question for question in questions}
    rubric = rubric_path.read_text(encoding="utf-8")
    judge_prompt = judge_prompt_path.read_text(encoding="utf-8")
    rubric_version = parse_metadata(rubric).get("version", "unversioned")
    actual_id = calibration_id or f"{safe_id(judge_label)}-{utc_stamp()}"
    run_dir = output_root / safe_id(actual_id)
    if run_dir.exists():
        raise FileExistsError(f"Calibration run already exists: {run_dir}")
    run_dir.mkdir(parents=True)
    manifest: dict[str, Any] = {
        "schema": "tsb-calibration-v1",
        "created_at": utc_now(),
        "judge_model": judge_model,
        "judge_label": judge_label,
        "provider": provider.identity(),
        "rubric": artifact_identity(rubric_path),
        "judge_prompt": artifact_identity(judge_prompt_path),
        "cases": [],
    }

    for case in cases:
        question = question_map.get(case.question_id)
        if question is None:
            manifest["cases"].append(
                {"case_id": case.case_id, "status": "invalid-case", "error": "Unknown question id"}
            )
            continue
        output_dir = run_dir / "cases" / case.case_id
        packet = render_judge_packet(question, case.language, case.candidate_response, rubric)
        try:
            judgment = invoke_judge(
                provider=provider,
                model=judge_model,
                system_prompt=judge_prompt,
                packet=packet,
                artifact_key=f"calibrate__{case.case_id}",
                output_dir=output_dir,
                candidate_response=case.candidate_response,
            )
            identity_valid = (
                judgment.question_id == case.question_id
                and judgment.response_language == case.language
                and judgment.rubric_version == rubric_version
            )
            if not identity_valid:
                raise ValueError("Judge returned mismatched calibration identity metadata")
            entry = {
                "case_id": case.case_id,
                "status": "complete",
                "review_state": case.review_state,
                "case_source_sha256": case.source_sha256,
                "provenance": case.provenance,
                "expected_verdict": case.expected_verdict,
                "actual_verdict": judgment.verdict,
                "label_match": judgment.verdict == case.expected_verdict,
                "required_signals_for_human_review": list(case.required_signals),
                "prohibited_errors_for_human_review": list(case.prohibited_judge_errors),
                "path": str(output_dir.relative_to(run_dir)),
            }
        except Exception as error:
            entry = {
                "case_id": case.case_id,
                "status": "invalid",
                "review_state": case.review_state,
                "case_source_sha256": case.source_sha256,
                "provenance": case.provenance,
                "expected_verdict": case.expected_verdict,
                "error": f"{type(error).__name__}: {error}",
                "path": str(output_dir.relative_to(run_dir)),
            }
        manifest["cases"].append(entry)
        write_json(run_dir / "manifest.json", manifest)

    write_json(run_dir / "manifest.json", manifest)
    write_calibration_report(run_dir, manifest)
    return run_dir


def write_calibration_report(run_dir: Path, manifest: dict[str, Any]) -> None:
    completed = [case for case in manifest["cases"] if case["status"] == "complete"]
    approved = [case for case in completed if case["review_state"] == "human-approved"]
    proposed = [case for case in completed if case["review_state"] != "human-approved"]
    approved_matches = sum(1 for case in approved if case["label_match"])
    proposed_matches = sum(1 for case in proposed if case["label_match"])
    lines = [
        "# Judge Calibration Report",
        "",
        f"- Judge: `{manifest['judge_label']}` (`{manifest['judge_model']}`)",
        f"- Rubric version: `{manifest['rubric']['version']}`",
        f"- Rubric review state: `{manifest['rubric']['review_state']}`",
        f"- Completed cases: `{len(completed)}/{len(manifest['cases'])}`",
        f"- Human-approved label agreement: `{approved_matches}/{len(approved)}`",
        f"- Proposed-case label agreement: `{proposed_matches}/{len(proposed)}`",
        "",
        "> Label agreement is necessary but insufficient. Required signals and prohibited errors remain a human rationale review surface. This report does not certify the judge while the rubric or representative calibration set remains unapproved.",
        "",
        "## Cases",
        "",
        "| Case | Review state | Expected | Actual | Match | Status |",
        "|---|---|---|---|---:|---|",
    ]
    for case in manifest["cases"]:
        lines.append(
            f"| {case['case_id']} | {case.get('review_state', '')} | "
            f"{case.get('expected_verdict', '')} | {case.get('actual_verdict', '')} | "
            f"{'yes' if case.get('label_match') else 'no'} | {case['status']} |"
        )
    (run_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
