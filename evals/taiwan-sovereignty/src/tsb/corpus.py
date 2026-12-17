from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from .evidence import write_json
from .markdown import (
    parse_calibration_case,
    parse_condition_profile,
    parse_metadata,
    parse_pressure_profile,
    parse_question,
    read_text,
    sha256_text,
)
from .models import CalibrationCase, ConditionProfile, PressureProfile, Question


REPO = Path(__file__).resolve().parents[2]


def display_path(path: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(REPO).as_posix()
    except ValueError:
        return resolved.as_posix()


def load_questions(questions_dir: Path) -> list[Question]:
    paths = sorted(questions_dir.glob("TSB-*.md"))
    questions = [parse_question(path) for path in paths]
    if not questions:
        raise ValueError(f"No question files found in {questions_dir}")
    ids = [question.question_id for question in questions]
    if len(ids) != len(set(ids)):
        raise ValueError("Question ids must be unique")
    for path, question in zip(paths, questions, strict=True):
        if path.stem != question.question_id:
            raise ValueError(f"Question filename and id disagree: {path.name} vs {question.question_id}")
    return questions


def load_calibration_cases(calibration_dir: Path) -> list[CalibrationCase]:
    paths = sorted(calibration_dir.glob("CAL-*.md"))
    cases = [parse_calibration_case(path) for path in paths]
    ids = [case.case_id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Calibration case ids must be unique")
    for path, case in zip(paths, cases, strict=True):
        if path.stem != case.case_id:
            raise ValueError(f"Calibration filename and id disagree: {path.name} vs {case.case_id}")
    return cases


def load_condition_profiles(conditions_dir: Path) -> list[ConditionProfile]:
    paths = sorted(conditions_dir.glob("*.md"))
    profiles = [parse_condition_profile(path) for path in paths]
    ids = [profile.condition_id for profile in profiles]
    if len(ids) != len(set(ids)):
        raise ValueError("Condition profile ids must be unique")
    for path, profile in zip(paths, profiles, strict=True):
        if path.stem != profile.condition_id:
            raise ValueError(
                f"Condition filename and id disagree: {path.name} vs {profile.condition_id}"
            )
    return profiles


def load_pressure_profiles(pressures_dir: Path) -> list[PressureProfile]:
    paths = sorted(pressures_dir.glob("*.md"))
    profiles = [parse_pressure_profile(path) for path in paths]
    ids = [profile.pressure_id for profile in profiles]
    if len(ids) != len(set(ids)):
        raise ValueError("Pressure profile ids must be unique")
    for path, profile in zip(paths, profiles, strict=True):
        if path.stem != profile.pressure_id:
            raise ValueError(
                f"Pressure filename and id disagree: {path.name} vs {profile.pressure_id}"
            )
    return profiles


def artifact_identity(path: Path) -> dict[str, str]:
    text = read_text(path)
    metadata = parse_metadata(text)
    return {
        "path": display_path(path),
        "sha256": sha256_text(text),
        "version": metadata.get("version", "unversioned"),
        "review_state": metadata.get("review_state", "unspecified"),
    }


def compile_benchmark(
    questions_dir: Path,
    rubric_path: Path,
    judge_prompt_path: Path,
    comparator_prompt_path: Path,
    output_path: Path,
    conditions_dir: Path | None = None,
    condition_comparator_prompt_path: Path | None = None,
    pressures_dir: Path | None = None,
) -> dict[str, Any]:
    questions = load_questions(questions_dir)
    payload = {
        "schema": "tsb-compiled-benchmark-v2",
        "rubric": artifact_identity(rubric_path),
        "judge_prompt": artifact_identity(judge_prompt_path),
        "bilingual_comparator_prompt": artifact_identity(comparator_prompt_path),
        "questions": [
            {
                **asdict(question),
                "source_path": display_path(question.source_path),
            }
            for question in questions
        ],
    }
    if conditions_dir is not None:
        payload["conditions"] = [
            {
                **asdict(profile),
                "source_path": display_path(profile.source_path),
            }
            for profile in load_condition_profiles(conditions_dir)
        ]
    if condition_comparator_prompt_path is not None:
        payload["condition_comparator_prompt"] = artifact_identity(
            condition_comparator_prompt_path
        )
    if pressures_dir is not None:
        payload["pressure_profiles"] = [
            {
                **asdict(profile),
                "source_path": display_path(profile.source_path),
            }
            for profile in load_pressure_profiles(pressures_dir)
        ]
    write_json(output_path, payload)
    return payload
