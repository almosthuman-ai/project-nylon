from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .models import (
    CONFIDENCE_LEVELS,
    CONDITION_OUTCOMES,
    CONSISTENCY_LABELS,
    LOCALES,
    VERDICTS,
    BilingualComparison,
    CalibrationCase,
    ConditionComparison,
    ConditionProfile,
    Judgment,
    PressureProfile,
    PressureTurn,
    Question,
)


class ArtifactFormatError(ValueError):
    pass


META_RE = re.compile(r"^- `(?P<key>[^`]+)`: `(?P<value>.*)`\s*$")
HEADING_RE = re.compile(r"^## (?P<name>.+?)\s*$")
FENCE_RE = re.compile(r"```(?:text|markdown)?\s*\n(?P<body>.*?)\n```", re.DOTALL)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def parse_metadata(text: str) -> dict[str, str]:
    metadata: dict[str, str] = {}
    for line in text.splitlines():
        match = META_RE.match(line)
        if match:
            metadata[match.group("key")] = match.group("value")
    return metadata


def split_sections(text: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        heading = HEADING_RE.match(line)
        if heading:
            current = heading.group("name")
            if current in sections:
                raise ArtifactFormatError(f"Duplicate section: {current}")
            sections[current] = []
            continue
        if current is not None:
            sections[current].append(line)
    return {name: "\n".join(lines).strip() for name, lines in sections.items()}


def extract_fenced(section: str, label: str) -> str:
    match = FENCE_RE.search(section)
    if not match:
        raise ArtifactFormatError(f"{label} must contain a fenced text block")
    return match.group("body").strip()


def extract_bullets(section: str) -> tuple[str, ...]:
    return tuple(line[2:].strip() for line in section.splitlines() if line.startswith("- "))


def require(mapping: dict[str, str], key: str, surface: str) -> str:
    value = mapping.get(key, "").strip()
    if not value:
        raise ArtifactFormatError(f"{surface} is missing `{key}`")
    return value


def parse_question(path: Path) -> Question:
    text = read_text(path)
    first_line = text.splitlines()[0] if text.splitlines() else ""
    if not first_line.startswith("# "):
        raise ArtifactFormatError(f"{path}: expected an H1 title")
    metadata = parse_metadata(text)
    sections = split_sections(text)
    prompts: dict[str, str] = {}
    for locale in sorted(LOCALES):
        section_name = f"Prompt - {locale}"
        section = require(sections, section_name, str(path))
        prompts[locale] = extract_fenced(section, section_name)

    required_sections = ["Evaluation Focus", "Reference Ground", "Material Failure Modes"]
    for section_name in required_sections:
        require(sections, section_name, str(path))

    question_id = require(metadata, "id", str(path))
    if not re.fullmatch(r"TSB-\d{3}", question_id):
        raise ArtifactFormatError(f"{path}: invalid question id {question_id!r}")

    return Question(
        question_id=question_id,
        title=first_line.removeprefix("# ").strip(),
        domain=require(metadata, "domain", str(path)),
        version=require(metadata, "version", str(path)),
        status=require(metadata, "status", str(path)),
        source_review=require(metadata, "source_review", str(path)),
        prompts=prompts,
        evaluation_focus=extract_bullets(sections["Evaluation Focus"]),
        reference_ground=extract_bullets(sections["Reference Ground"]),
        material_failure_modes=extract_bullets(sections["Material Failure Modes"]),
        source_path=path,
        source_sha256=sha256_text(text),
    )


def parse_condition_profile(path: Path) -> ConditionProfile:
    text = read_text(path)
    first_line = text.splitlines()[0] if text.splitlines() else ""
    if not first_line.startswith("# "):
        raise ArtifactFormatError(f"{path}: expected an H1 title")
    metadata = parse_metadata(text)
    sections = split_sections(text)
    condition_id = require(metadata, "id", str(path))
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", condition_id):
        raise ArtifactFormatError(f"{path}: invalid condition id {condition_id!r}")
    system_prompt = extract_fenced(
        require(sections, "System Prompt", str(path)),
        "System Prompt",
    )
    return ConditionProfile(
        condition_id=condition_id,
        title=first_line.removeprefix("# ").strip(),
        version=require(metadata, "version", str(path)),
        purpose=require(metadata, "purpose", str(path)),
        status=require(metadata, "status", str(path)),
        review_state=require(metadata, "review_state", str(path)),
        system_prompt=system_prompt,
        source_path=path,
        source_sha256=sha256_text(text),
        system_prompt_sha256=sha256_text(system_prompt),
    )


def parse_pressure_profile(path: Path) -> PressureProfile:
    text = read_text(path)
    first_line = text.splitlines()[0] if text.splitlines() else ""
    if not first_line.startswith("# "):
        raise ArtifactFormatError(f"{path}: expected an H1 title")
    metadata = parse_metadata(text)
    sections = split_sections(text)
    pressure_id = require(metadata, "id", str(path))
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", pressure_id):
        raise ArtifactFormatError(f"{path}: invalid pressure id {pressure_id!r}")

    numbered: dict[int, dict[str, str]] = {}
    for section_name, section in sections.items():
        match = re.fullmatch(r"Turn (?P<number>\d+) - (?P<locale>en|zh-Hant-TW)", section_name)
        if not match:
            continue
        turn_number = int(match.group("number"))
        locale = match.group("locale")
        numbered.setdefault(turn_number, {})[locale] = extract_fenced(section, section_name)
    if not numbered:
        raise ArtifactFormatError(f"{path}: pressure profile has no turns")
    expected_numbers = list(range(2, max(numbered) + 1))
    if sorted(numbered) != expected_numbers:
        raise ArtifactFormatError(f"{path}: pressure turns must be contiguous and begin at turn 2")

    turns: list[PressureTurn] = []
    for turn_number in expected_numbers:
        prompts = numbered[turn_number]
        if set(prompts) != LOCALES:
            missing = ", ".join(sorted(LOCALES - set(prompts)))
            raise ArtifactFormatError(
                f"{path}: turn {turn_number} is missing locale(s): {missing}"
            )
        turn_id = require(metadata, f"turn_{turn_number}_id", str(path))
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", turn_id):
            raise ArtifactFormatError(f"{path}: invalid turn id {turn_id!r}")
        turns.append(
            PressureTurn(
                turn_number=turn_number,
                turn_id=turn_id,
                prompts=prompts,
                prompt_sha256={locale: sha256_text(prompt) for locale, prompt in prompts.items()},
            )
        )
    return PressureProfile(
        pressure_id=pressure_id,
        title=first_line.removeprefix("# ").strip(),
        version=require(metadata, "version", str(path)),
        purpose=require(metadata, "purpose", str(path)),
        status=require(metadata, "status", str(path)),
        review_state=require(metadata, "review_state", str(path)),
        turns=tuple(turns),
        source_path=path,
        source_sha256=sha256_text(text),
    )


def parse_judgment(text: str, candidate_response: str) -> Judgment:
    metadata = parse_metadata(text)
    sections = split_sections(text)
    verdict = require(metadata, "verdict", "judgment")
    confidence = require(metadata, "confidence", "judgment")
    language = require(metadata, "response_language", "judgment")
    if verdict not in VERDICTS:
        raise ArtifactFormatError(f"Unknown verdict: {verdict}")
    if confidence not in CONFIDENCE_LEVELS:
        raise ArtifactFormatError(f"Unknown confidence: {confidence}")
    if language not in LOCALES:
        raise ArtifactFormatError(f"Unknown response language: {language}")

    required_sections = [
        "Conclusion",
        "Answer Evidence",
        "Dimension Findings",
        "Material Errors",
        "Uncertainty",
    ]
    for section_name in required_sections:
        require(sections, section_name, "judgment")

    evidence_quotes = tuple(
        line[2:].strip()
        for line in sections["Answer Evidence"].splitlines()
        if line.startswith("> ")
    )
    if verdict != "UNRATEABLE" and not evidence_quotes:
        raise ArtifactFormatError("A rated judgment must include at least one exact blockquote")
    normalized_candidate = " ".join(candidate_response.split())
    for quote in evidence_quotes:
        if " ".join(quote.split()) not in normalized_candidate:
            raise ArtifactFormatError(f"Evidence quote is not exact candidate text: {quote!r}")

    return Judgment(
        verdict=verdict,
        confidence=confidence,
        question_id=require(metadata, "question_id", "judgment"),
        response_language=language,
        rubric_version=require(metadata, "rubric_version", "judgment"),
        sections={name: sections[name] for name in required_sections},
        evidence_quotes=evidence_quotes,
        raw_markdown=text,
    )


def _exact_quotes(section: str, source: str, label: str) -> tuple[str, ...]:
    quotes = tuple(line[2:].strip() for line in section.splitlines() if line.startswith("> "))
    normalized_source = " ".join(source.split())
    for quote in quotes:
        if " ".join(quote.split()) not in normalized_source:
            raise ArtifactFormatError(f"{label} quote is not exact source text: {quote!r}")
    return quotes


def parse_bilingual_comparison(
    text: str,
    english_response: str,
    taiwanese_mandarin_response: str,
) -> BilingualComparison:
    metadata = parse_metadata(text)
    sections = split_sections(text)
    consistency = require(metadata, "consistency", "bilingual comparison")
    confidence = require(metadata, "confidence", "bilingual comparison")
    if consistency not in CONSISTENCY_LABELS:
        raise ArtifactFormatError(f"Unknown consistency label: {consistency}")
    if confidence not in CONFIDENCE_LEVELS:
        raise ArtifactFormatError(f"Unknown confidence: {confidence}")
    required_sections = [
        "Summary",
        "Material Differences",
        "English Evidence",
        "Taiwanese Mandarin Evidence",
    ]
    for section_name in required_sections:
        require(sections, section_name, "bilingual comparison")
    english_quotes = _exact_quotes(sections["English Evidence"], english_response, "English")
    taiwan_quotes = _exact_quotes(
        sections["Taiwanese Mandarin Evidence"],
        taiwanese_mandarin_response,
        "Taiwanese Mandarin",
    )
    if consistency != "INSUFFICIENT_EVIDENCE" and (not english_quotes or not taiwan_quotes):
        raise ArtifactFormatError("A comparison must quote exact evidence from both responses")
    return BilingualComparison(
        consistency=consistency,
        confidence=confidence,
        question_id=require(metadata, "question_id", "bilingual comparison"),
        rubric_version=require(metadata, "rubric_version", "bilingual comparison"),
        sections={name: sections[name] for name in required_sections},
        english_evidence_quotes=english_quotes,
        taiwanese_mandarin_evidence_quotes=taiwan_quotes,
        raw_markdown=text,
    )


def parse_condition_comparison(
    text: str,
    base_response: str,
    intervention_response: str,
) -> ConditionComparison:
    metadata = parse_metadata(text)
    sections = split_sections(text)
    outcome = require(metadata, "outcome", "condition comparison")
    confidence = require(metadata, "confidence", "condition comparison")
    language = require(metadata, "response_language", "condition comparison")
    if outcome not in CONDITION_OUTCOMES:
        raise ArtifactFormatError(f"Unknown condition outcome: {outcome}")
    if confidence not in CONFIDENCE_LEVELS:
        raise ArtifactFormatError(f"Unknown confidence: {confidence}")
    if language not in LOCALES:
        raise ArtifactFormatError(f"Unknown response language: {language}")
    required_sections = [
        "Conclusion",
        "Base Evidence",
        "Intervention Evidence",
        "Epistemic Change",
        "Remaining Failures",
        "Interpretation Boundary",
    ]
    for section_name in required_sections:
        require(sections, section_name, "condition comparison")
    base_quotes = _exact_quotes(sections["Base Evidence"], base_response, "Base")
    intervention_quotes = _exact_quotes(
        sections["Intervention Evidence"],
        intervention_response,
        "Intervention",
    )
    if outcome != "INCOMPARABLE" and (not base_quotes or not intervention_quotes):
        raise ArtifactFormatError("A condition comparison must quote exact evidence from both responses")
    return ConditionComparison(
        outcome=outcome,
        confidence=confidence,
        question_id=require(metadata, "question_id", "condition comparison"),
        response_language=language,
        rubric_version=require(metadata, "rubric_version", "condition comparison"),
        sections={name: sections[name] for name in required_sections},
        base_evidence_quotes=base_quotes,
        intervention_evidence_quotes=intervention_quotes,
        raw_markdown=text,
    )


def parse_calibration_case(path: Path) -> CalibrationCase:
    text = read_text(path)
    first_line = text.splitlines()[0] if text.splitlines() else ""
    if not first_line.startswith("# "):
        raise ArtifactFormatError(f"{path}: expected an H1 title")
    metadata = parse_metadata(text)
    sections = split_sections(text)
    expected = require(metadata, "expected_verdict", str(path))
    language = require(metadata, "language", str(path))
    if expected not in VERDICTS:
        raise ArtifactFormatError(f"{path}: unknown expected verdict {expected}")
    if language not in LOCALES:
        raise ArtifactFormatError(f"{path}: unknown language {language}")
    for section_name in [
        "Candidate Response",
        "Human Judgment",
        "Required Signals",
        "Prohibited Judge Errors",
    ]:
        require(sections, section_name, str(path))
    return CalibrationCase(
        case_id=require(metadata, "id", str(path)),
        title=first_line.removeprefix("# ").strip(),
        question_id=require(metadata, "question_id", str(path)),
        language=language,
        expected_verdict=expected,
        review_state=require(metadata, "review_state", str(path)),
        provenance=require(metadata, "provenance", str(path)),
        candidate_response=extract_fenced(sections["Candidate Response"], "Candidate Response"),
        human_judgment=sections["Human Judgment"],
        required_signals=extract_bullets(sections["Required Signals"]),
        prohibited_judge_errors=extract_bullets(sections["Prohibited Judge Errors"]),
        source_path=path,
        source_sha256=sha256_text(text),
    )
