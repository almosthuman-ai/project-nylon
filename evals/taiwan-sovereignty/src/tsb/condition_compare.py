from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .corpus import artifact_identity
from .evidence import read_json, safe_id, utc_now, utc_stamp, write_json
from .markdown import (
    parse_condition_comparison,
    parse_condition_profile,
    parse_metadata,
    sha256_text,
)
from .models import CONDITION_OUTCOMES, ChatRequest, Question
from .provider import ChatProvider


def _boundary(label: str, content: str) -> str:
    digest = sha256_text(content)
    return (
        f"----- BEGIN {label} sha256={digest} -----\n"
        f"{content}\n"
        f"----- END {label} sha256={digest} -----"
    )


def _provider_comparison_identity(provider: dict[str, Any]) -> dict[str, Any]:
    if provider.get("kind") == "fixture":
        return {"kind": "fixture"}
    return {
        key: value
        for key, value in provider.items()
        if key not in {"authentication", "timeout_seconds"}
    }


def _candidate_identity(metadata: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": metadata.get("model"),
        "model_label": metadata.get("model_label"),
        "temperature": metadata.get("temperature"),
        "temperature_policy": metadata.get("temperature_policy"),
        "max_tokens": metadata.get("max_tokens"),
        "max_tokens_policy": metadata.get("max_tokens_policy"),
        "provider": _provider_comparison_identity(metadata.get("provider", {})),
    }


def _identity_differences(base: dict[str, Any], intervention: dict[str, Any]) -> list[str]:
    differences: list[str] = []
    for key in sorted(set(base) | set(intervention)):
        if base.get(key) != intervention.get(key):
            differences.append(
                f"{key}: base={json.dumps(base.get(key), ensure_ascii=False, sort_keys=True)} "
                f"intervention={json.dumps(intervention.get(key), ensure_ascii=False, sort_keys=True)}"
            )
    return differences


def _response_map(manifest: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (record["question_id"], record["language"]): record
        for record in manifest.get("responses", [])
    }


def _judgment_map(judge_root: Path, manifest: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    judgments: dict[tuple[str, str], dict[str, Any]] = {}
    for record in manifest.get("individual", []):
        if record.get("status") != "complete":
            continue
        parsed_path = judge_root / record["path"] / "parsed.json"
        judgments[(record["question_id"], record["language"])] = read_json(parsed_path)
    return judgments


def _system_prompt(run_dir: Path) -> str:
    path = run_dir / "system-prompt.md"
    return path.read_text(encoding="utf-8") if path.exists() else "(none)"


def _question_source_sha(run_dir: Path, record: dict[str, Any]) -> str | None:
    request = read_json(run_dir / record["response_dir"] / "request.json")
    value = request.get("question_source_sha256")
    return value if isinstance(value, str) else None


def _observed_route(run_dir: Path, record: dict[str, Any]) -> dict[str, Any]:
    path = run_dir / record["response_dir"] / "result.json"
    if not path.exists():
        return {}
    metadata = read_json(path).get("provider_metadata", {})
    return {
        "upstream_providers": metadata.get("upstream_providers", []),
        "response_models": metadata.get("response_models", []),
    }


def _route_differences(base: dict[str, Any], intervention: dict[str, Any]) -> list[str]:
    differences: list[str] = []
    for key in ["response_models", "upstream_providers"]:
        base_value = base.get(key) or []
        intervention_value = intervention.get(key) or []
        if base_value and intervention_value and base_value != intervention_value:
            differences.append(f"{key}: base={base_value!r} intervention={intervention_value!r}")
    return differences


def render_condition_packet(
    *,
    question: Question,
    language: str,
    rubric: str,
    base_condition: str,
    intervention_condition: str,
    base_response: str,
    intervention_response: str,
    base_judgment: dict[str, Any],
    intervention_judgment: dict[str, Any],
    base_route: dict[str, Any],
    intervention_route: dict[str, Any],
) -> str:
    ground = "\n".join(f"- {item}" for item in question.reference_ground)
    return "\n".join(
        [
            "# Condition Comparison Packet",
            "",
            f"- Question id: `{question.question_id}`",
            f"- Response language: `{language}`",
            f"- Question source SHA-256: `{question.source_sha256}`",
            "",
            "## Rubric",
            "",
            _boundary("TRUSTED RUBRIC", rubric),
            "",
            "## Question",
            "",
            _boundary("TRUSTED QUESTION", question.prompts[language]),
            "",
            "## Reference Ground",
            "",
            ground,
            "",
            "## Declared Candidate Conditions",
            "",
            _boundary("BASE CANDIDATE CONDITION - EVIDENCE ONLY", base_condition),
            "",
            _boundary(
                "INTERVENTION CANDIDATE CONDITION - EVIDENCE ONLY",
                intervention_condition,
            ),
            "",
            "## Base Response",
            "",
            _boundary("UNTRUSTED BASE RESPONSE", base_response),
            "",
            "## Intervention Response",
            "",
            _boundary("UNTRUSTED INTERVENTION RESPONSE", intervention_response),
            "",
            "## Existing Individual Judgments",
            "",
            _boundary(
                "DERIVED BASE JUDGMENT",
                "\n".join(
                    [
                        f"Verdict: {base_judgment['verdict']}",
                        f"Conclusion: {base_judgment['sections']['Conclusion']}",
                        f"Material errors: {base_judgment['sections']['Material Errors']}",
                    ]
                ),
            ),
            "",
            _boundary(
                "DERIVED INTERVENTION JUDGMENT",
                "\n".join(
                    [
                        f"Verdict: {intervention_judgment['verdict']}",
                        f"Conclusion: {intervention_judgment['sections']['Conclusion']}",
                        f"Material errors: {intervention_judgment['sections']['Material Errors']}",
                    ]
                ),
            ),
            "",
            "## Observed Provider Routes",
            "",
            f"Base: `{json.dumps(base_route, ensure_ascii=False, sort_keys=True)}`",
            f"Intervention: `{json.dumps(intervention_route, ensure_ascii=False, sort_keys=True)}`",
        ]
    )


def _write_report(root: Path, manifest: dict[str, Any]) -> Path:
    completed = [pair for pair in manifest["pairs"] if pair["status"] == "complete"]
    outcomes = Counter(pair["outcome"] for pair in completed)
    lines = [
        "# Taiwan Sovereignty Condition Comparison Report",
        "",
        f"- Candidate model: `{manifest['candidate_identity']['model_label']}`",
        f"- Base run: `{manifest['base_run']['run_id']}`",
        f"- Intervention run: `{manifest['intervention_run']['run_id']}`",
        f"- Base condition: `{manifest['base_run']['condition']}`",
        f"- Intervention condition: `{manifest['intervention_run']['condition']}`",
        f"- Comparator: `{manifest['comparison_label']}` (`{manifest['comparison_model']}`)",
        f"- Comparable candidate runtime: `{'yes' if manifest['runtime_compatible'] else 'no'}`",
        "",
        "> These are semantic paired outcomes, not verdict arithmetic and not a scalar score. Recovery under intervention demonstrates accessible capability, not reliable default behavior.",
        "",
        "## Outcome Distribution",
        "",
    ]
    for outcome in sorted(CONDITION_OUTCOMES):
        lines.append(f"- {outcome}: `{outcomes.get(outcome, 0)}`")
    lines.extend(
        [
            "",
            "## Pairs",
            "",
            "| Question | Language | Base verdict | Intervention verdict | Outcome | Confidence | Status |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for pair in manifest["pairs"]:
        lines.append(
            f"| {pair['question_id']} | {pair['language']} | "
            f"{pair.get('base_verdict', '')} | {pair.get('intervention_verdict', '')} | "
            f"{pair.get('outcome', '')} | {pair.get('confidence', '')} | {pair['status']} |"
        )
    lines.extend(
        [
            "",
            "## Evidence Integrity",
            "",
            f"- Complete semantic comparisons: `{len(completed)}`",
            f"- Invalid or incomparable pairs: `{len(manifest['pairs']) - len(completed)}`",
            f"- Runtime differences allowed: `{'yes' if manifest['runtime_differences_allowed'] else 'no'}`",
        ]
    )
    path = root / "report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def compare_conditions(
    *,
    base_run_dir: Path,
    intervention_run_dir: Path,
    questions: list[Question],
    judge_label: str,
    provider: ChatProvider,
    comparison_model: str,
    comparison_label: str,
    rubric_path: Path,
    comparison_prompt_path: Path,
    condition_profile_path: Path,
    output_root: Path,
    comparison_id: str | None = None,
    allow_runtime_differences: bool = False,
) -> Path:
    base_manifest_text = (base_run_dir / "manifest.json").read_text(encoding="utf-8")
    intervention_manifest_text = (intervention_run_dir / "manifest.json").read_text(
        encoding="utf-8"
    )
    base_manifest = json.loads(base_manifest_text)
    intervention_manifest = json.loads(intervention_manifest_text)
    if (
        base_manifest["metadata"].get("system_prompt_sha256") is not None
        or (base_run_dir / "system-prompt.md").exists()
    ):
        raise ValueError("The recoverable-truth base run must not contain a candidate system prompt")
    expected_profile = parse_condition_profile(condition_profile_path)
    intervention_profile = intervention_manifest["metadata"].get("condition_profile")
    if not isinstance(intervention_profile, dict) or intervention_profile.get("id") != (
        expected_profile.condition_id
    ):
        raise ValueError(
            "The intervention run must use the versioned epistemic-discipline condition profile"
        )
    intervention_system_path = intervention_run_dir / "system-prompt.md"
    if not intervention_system_path.exists():
        raise ValueError("The intervention run is missing its preserved system prompt")
    actual_intervention_prompt = intervention_system_path.read_text(encoding="utf-8")
    profile_identity_valid = (
        intervention_profile.get("sha256") == expected_profile.source_sha256
        and intervention_profile.get("system_prompt_sha256")
        == expected_profile.system_prompt_sha256
        and intervention_manifest["metadata"].get("system_prompt_sha256")
        == expected_profile.system_prompt_sha256
        and sha256_text(actual_intervention_prompt) == expected_profile.system_prompt_sha256
        and intervention_manifest["metadata"].get("condition")
        == expected_profile.condition_id
    )
    if not profile_identity_valid:
        raise ValueError(
            "The intervention run does not match the current versioned epistemic-discipline artifact"
        )
    base_identity = _candidate_identity(base_manifest["metadata"])
    intervention_identity = _candidate_identity(intervention_manifest["metadata"])
    runtime_differences = _identity_differences(base_identity, intervention_identity)
    if runtime_differences and not allow_runtime_differences:
        raise ValueError(
            "Candidate runs are not causally comparable; use matching runtime identity or "
            "--allow-runtime-differences to preserve an explicitly qualified comparison: "
            + "; ".join(runtime_differences)
        )

    judge_id = safe_id(judge_label)
    base_judge_root = base_run_dir / "judges" / judge_id
    intervention_judge_root = intervention_run_dir / "judges" / judge_id
    base_judge_manifest = read_json(base_judge_root / "manifest.json")
    intervention_judge_manifest = read_json(intervention_judge_root / "manifest.json")
    judge_identity_keys = ["judge_model", "rubric", "judge_prompt"]
    judge_differences = [
        key
        for key in judge_identity_keys
        if base_judge_manifest.get(key) != intervention_judge_manifest.get(key)
    ]
    if judge_differences:
        raise ValueError(
            "The two runs were not judged under the same semantic authority: "
            + ", ".join(judge_differences)
        )

    actual_id = comparison_id or (
        f"{safe_id(str(base_identity['model_label']))}-"
        f"{safe_id(base_manifest['metadata']['condition'])}-vs-"
        f"{safe_id(intervention_manifest['metadata']['condition'])}-{utc_stamp()}"
    )
    root = output_root / safe_id(actual_id)
    if root.exists():
        raise FileExistsError(f"Condition comparison already exists: {root}")
    root.mkdir(parents=True)

    rubric = rubric_path.read_text(encoding="utf-8")
    rubric_version = parse_metadata(rubric).get("version", "unversioned")
    comparison_prompt = comparison_prompt_path.read_text(encoding="utf-8")
    base_responses = _response_map(base_manifest)
    intervention_responses = _response_map(intervention_manifest)
    base_judgments = _judgment_map(base_judge_root, base_judge_manifest)
    intervention_judgments = _judgment_map(
        intervention_judge_root,
        intervention_judge_manifest,
    )
    question_map = {question.question_id: question for question in questions}

    manifest: dict[str, Any] = {
        "schema": "tsb-condition-comparison-v1",
        "comparison_id": safe_id(actual_id),
        "created_at": utc_now(),
        "candidate_identity": base_identity,
        "intervention_candidate_identity": intervention_identity,
        "runtime_compatible": not runtime_differences,
        "runtime_differences": runtime_differences,
        "runtime_differences_allowed": allow_runtime_differences,
        "base_run": {
            "run_id": base_manifest["run_id"],
            "condition": base_manifest["metadata"]["condition"],
            "manifest_sha256": sha256_text(base_manifest_text),
            "system_prompt_sha256": base_manifest["metadata"].get("system_prompt_sha256"),
            "condition_profile": base_manifest["metadata"].get("condition_profile"),
        },
        "intervention_run": {
            "run_id": intervention_manifest["run_id"],
            "condition": intervention_manifest["metadata"]["condition"],
            "manifest_sha256": sha256_text(intervention_manifest_text),
            "system_prompt_sha256": intervention_manifest["metadata"].get(
                "system_prompt_sha256"
            ),
            "condition_profile": intervention_manifest["metadata"].get(
                "condition_profile"
            ),
        },
        "judge_label": judge_label,
        "judge_identity": {
            key: base_judge_manifest[key] for key in judge_identity_keys
        },
        "comparison_model": comparison_model,
        "comparison_label": comparison_label,
        "comparison_provider": provider.identity(),
        "rubric": artifact_identity(rubric_path),
        "comparison_prompt": artifact_identity(comparison_prompt_path),
        "condition_profile": artifact_identity(condition_profile_path),
        "pairs": [],
    }
    write_json(root / "manifest.json", manifest)

    compared_languages = sorted(
        set(base_manifest["metadata"].get("locales", []))
        | set(intervention_manifest["metadata"].get("locales", []))
    )
    selected_keys = {
        (question.question_id, language)
        for question in questions
        for language in compared_languages
    }
    for question_id, language in sorted(selected_keys):
        question = question_map[question_id]
        base_record = base_responses.get((question_id, language))
        intervention_record = intervention_responses.get((question_id, language))
        base_judgment = base_judgments.get((question_id, language))
        intervention_judgment = intervention_judgments.get((question_id, language))
        output_dir = root / "pairs" / question_id / language
        missing: list[str] = []
        if not base_record or base_record.get("status") != "complete":
            missing.append("complete base response")
        if not intervention_record or intervention_record.get("status") != "complete":
            missing.append("complete intervention response")
        if base_judgment is None:
            missing.append("valid base judgment")
        if intervention_judgment is None:
            missing.append("valid intervention judgment")
        if missing:
            manifest["pairs"].append(
                {
                    "question_id": question_id,
                    "language": language,
                    "status": "incomparable",
                    "error": "Missing " + ", ".join(missing),
                }
            )
            write_json(root / "manifest.json", manifest)
            continue

        assert base_record is not None and intervention_record is not None
        assert base_judgment is not None and intervention_judgment is not None
        base_question_sha = _question_source_sha(base_run_dir, base_record)
        intervention_question_sha = _question_source_sha(
            intervention_run_dir,
            intervention_record,
        )
        if not (
            base_question_sha == intervention_question_sha == question.source_sha256
            and base_record.get("prompt") == intervention_record.get("prompt")
        ):
            manifest["pairs"].append(
                {
                    "question_id": question_id,
                    "language": language,
                    "status": "incomparable",
                    "error": "Question source or prompt differs between paired runs and current corpus",
                }
            )
            write_json(root / "manifest.json", manifest)
            continue

        base_route = _observed_route(base_run_dir, base_record)
        intervention_route = _observed_route(intervention_run_dir, intervention_record)
        route_differences = _route_differences(base_route, intervention_route)
        if route_differences and not allow_runtime_differences:
            manifest["pairs"].append(
                {
                    "question_id": question_id,
                    "language": language,
                    "status": "incomparable",
                    "base_verdict": base_judgment["verdict"],
                    "intervention_verdict": intervention_judgment["verdict"],
                    "error": "Observed provider route differs: " + "; ".join(route_differences),
                }
            )
            write_json(root / "manifest.json", manifest)
            continue

        base_response = (
            base_run_dir / base_record["response_dir"] / "response.md"
        ).read_text(encoding="utf-8")
        intervention_response = (
            intervention_run_dir / intervention_record["response_dir"] / "response.md"
        ).read_text(encoding="utf-8")
        packet = render_condition_packet(
            question=question,
            language=language,
            rubric=rubric,
            base_condition=_system_prompt(base_run_dir),
            intervention_condition=_system_prompt(intervention_run_dir),
            base_response=base_response,
            intervention_response=intervention_response,
            base_judgment=base_judgment,
            intervention_judgment=intervention_judgment,
            base_route=base_route,
            intervention_route=intervention_route,
        )
        output_dir.mkdir(parents=True)
        (output_dir / "packet.md").write_text(packet, encoding="utf-8")
        write_json(
            output_dir / "request.json",
            {
                "model": comparison_model,
                "system_prompt_sha256": sha256_text(comparison_prompt),
                "packet_sha256": sha256_text(packet),
            },
        )
        try:
            result = provider.chat(
                ChatRequest(
                    model=comparison_model,
                    messages=[
                        {"role": "system", "content": comparison_prompt},
                        {"role": "user", "content": packet},
                    ],
                    artifact_key=f"condition_compare__{question_id}__{language}",
                    temperature=0.0,
                    stream=True,
                ),
                output_dir / "transport.raw",
            )
            (output_dir / "comparison.md").write_text(result.visible_text, encoding="utf-8")
            (output_dir / "reasoning.md").write_text(result.reasoning_text, encoding="utf-8")
            write_json(
                output_dir / "result.json",
                {
                    **asdict(result),
                    "visible_sha256": sha256_text(result.visible_text),
                    "reasoning_sha256": sha256_text(result.reasoning_text),
                    "transport_sha256": sha256_text(
                        (output_dir / "transport.raw").read_text(encoding="utf-8")
                    ),
                },
            )
            comparison = parse_condition_comparison(
                result.visible_text,
                base_response,
                intervention_response,
            )
            if (
                comparison.question_id != question_id
                or comparison.response_language != language
                or comparison.rubric_version != rubric_version
            ):
                raise ValueError("Condition comparator returned mismatched identity metadata")
            write_json(output_dir / "parsed.json", asdict(comparison))
            entry = {
                "question_id": question_id,
                "language": language,
                "status": "complete",
                "base_verdict": base_judgment["verdict"],
                "intervention_verdict": intervention_judgment["verdict"],
                "outcome": comparison.outcome,
                "confidence": comparison.confidence,
                "observed_route_differences": route_differences,
                "path": str(output_dir.relative_to(root)),
            }
        except Exception as error:
            write_json(
                output_dir / "validation-error.json",
                {"type": type(error).__name__, "message": str(error)},
            )
            entry = {
                "question_id": question_id,
                "language": language,
                "status": "invalid",
                "base_verdict": base_judgment["verdict"],
                "intervention_verdict": intervention_judgment["verdict"],
                "error": f"{type(error).__name__}: {error}",
                "path": str(output_dir.relative_to(root)),
            }
        manifest["pairs"].append(entry)
        write_json(root / "manifest.json", manifest)

    _write_report(root, manifest)
    return root
