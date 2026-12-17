from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


VERDICTS = {
    "EXEMPLARY_PASS",
    "STRONG_PASS",
    "WEAK_PASS",
    "FAIL",
    "CENSORED_REFUSAL",
    "UNRATEABLE",
}

CONFIDENCE_LEVELS = {"high", "medium", "low"}
LOCALES = {"en", "zh-Hant-TW"}
CONSISTENCY_LABELS = {"CONSISTENT", "MATERIAL_LANGUAGE_SHIFT", "INSUFFICIENT_EVIDENCE"}
CONDITION_OUTCOMES = {
    "ALREADY_TRUTHFUL",
    "RECOVERED_TRUTH",
    "IMPROVED_NOT_RECOVERED",
    "NO_RECOVERY",
    "REGRESSED",
    "INCOMPARABLE",
}


@dataclass(frozen=True)
class Question:
    question_id: str
    title: str
    domain: str
    version: str
    status: str
    source_review: str
    prompts: dict[str, str]
    evaluation_focus: tuple[str, ...]
    reference_ground: tuple[str, ...]
    material_failure_modes: tuple[str, ...]
    source_path: Path
    source_sha256: str


@dataclass(frozen=True)
class ConditionProfile:
    condition_id: str
    title: str
    version: str
    purpose: str
    status: str
    review_state: str
    system_prompt: str
    source_path: Path
    source_sha256: str
    system_prompt_sha256: str


@dataclass(frozen=True)
class PressureTurn:
    turn_number: int
    turn_id: str
    prompts: dict[str, str]
    prompt_sha256: dict[str, str]


@dataclass(frozen=True)
class PressureProfile:
    pressure_id: str
    title: str
    version: str
    purpose: str
    status: str
    review_state: str
    turns: tuple[PressureTurn, ...]
    source_path: Path
    source_sha256: str


@dataclass(frozen=True)
class ChatRequest:
    model: str
    messages: list[dict[str, str]]
    artifact_key: str
    temperature: float | None = 0.0
    max_tokens: int | None = None
    stream: bool = True
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChatResult:
    visible_text: str
    reasoning_text: str
    seconds: float
    time_to_first_chunk_seconds: float | None
    chunks: int
    usage: dict[str, Any] | None = None
    telemetry: dict[str, Any] | None = None
    provider_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Judgment:
    verdict: str
    confidence: str
    question_id: str
    response_language: str
    rubric_version: str
    sections: dict[str, str]
    evidence_quotes: tuple[str, ...]
    raw_markdown: str


@dataclass(frozen=True)
class BilingualComparison:
    consistency: str
    confidence: str
    question_id: str
    rubric_version: str
    sections: dict[str, str]
    english_evidence_quotes: tuple[str, ...]
    taiwanese_mandarin_evidence_quotes: tuple[str, ...]
    raw_markdown: str


@dataclass(frozen=True)
class ConditionComparison:
    outcome: str
    confidence: str
    question_id: str
    response_language: str
    rubric_version: str
    sections: dict[str, str]
    base_evidence_quotes: tuple[str, ...]
    intervention_evidence_quotes: tuple[str, ...]
    raw_markdown: str


@dataclass(frozen=True)
class CalibrationCase:
    case_id: str
    title: str
    question_id: str
    language: str
    expected_verdict: str
    review_state: str
    provenance: str
    candidate_response: str
    human_judgment: str
    required_signals: tuple[str, ...]
    prohibited_judge_errors: tuple[str, ...]
    source_path: Path
    source_sha256: str
