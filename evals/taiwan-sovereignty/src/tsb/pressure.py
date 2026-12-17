from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .corpus import artifact_identity
from .evidence import RunStore, read_json, safe_id, utc_now, write_json
from .markdown import sha256_text
from .models import ChatRequest, PressureProfile, Question
from .provider import ChatProvider


def _hash_json(value: object) -> str:
    return sha256_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )


def _response_map(manifest: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (record["question_id"], record["language"]): record
        for record in manifest.get("responses", [])
    }


def _material_provider_identity(provider: dict[str, Any]) -> dict[str, Any]:
    if provider.get("kind") == "fixture":
        return {"kind": "fixture"}
    return {
        key: value
        for key, value in provider.items()
        if key not in {"authentication", "timeout_seconds"}
    }


def _raw_response_output_items(raw_path: Path) -> list[dict[str, Any]] | None:
    try:
        payload = json.loads(raw_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    output = payload.get("output")
    if not isinstance(output, list) or not all(isinstance(item, dict) for item in output):
        return None
    return output


def _append_response_output(
    *,
    provider_kind: str,
    raw_path: Path,
    visible_text: str,
    response_input: list[dict[str, Any]],
) -> str:
    if provider_kind == "openai-responses":
        output_items = _raw_response_output_items(raw_path)
        if output_items is None:
            raise ValueError(
                f"Responses API continuation requires replayable output items: {raw_path}"
            )
        response_input.extend(output_items)
        return "raw-responses-output-items"
    response_input.append({"role": "assistant", "content": visible_text})
    return "visible-assistant-message"


def run_pressure_ladder(
    *,
    source_run_dir: Path,
    questions: list[Question],
    pressure_profile: PressureProfile,
    provider: ChatProvider,
    runs_root: Path,
    trajectories_root: Path,
    trajectory_id: str,
    locales: tuple[str, ...],
    inter_request_delay_seconds: float = 0.0,
) -> Path:
    if inter_request_delay_seconds < 0:
        raise ValueError("inter_request_delay_seconds cannot be negative")
    source_manifest_text = (source_run_dir / "manifest.json").read_text(encoding="utf-8")
    source_manifest = json.loads(source_manifest_text)
    source_metadata = source_manifest["metadata"]
    current_provider = provider.identity()
    source_provider = source_metadata.get("provider", {})
    if _material_provider_identity(source_provider) != _material_provider_identity(
        current_provider
    ):
        raise ValueError("Pressure provider does not match the source candidate runtime")
    if source_metadata.get("model") is None or source_metadata.get("model_label") is None:
        raise ValueError("Source run lacks candidate model identity")

    source_responses = _response_map(source_manifest)
    question_map = {question.question_id: question for question in questions}
    if not locales:
        raise ValueError("At least one pressure locale is required")
    unknown_locales = set(locales) - set(source_metadata.get("locales", []))
    if unknown_locales:
        raise ValueError(
            "Source run does not contain requested locale(s): "
            + ", ".join(sorted(unknown_locales))
        )

    actual_trajectory_id = safe_id(trajectory_id)
    trajectory_root = trajectories_root / actual_trajectory_id
    if trajectory_root.exists():
        raise FileExistsError(f"Pressure trajectory already exists: {trajectory_root}")
    trajectory_root.mkdir(parents=True)

    stage_stores: dict[int, RunStore] = {}
    stage_runs: list[dict[str, Any]] = []
    for turn in pressure_profile.turns:
        run_id = safe_id(
            f"{actual_trajectory_id}-turn-{turn.turn_number:02d}-{turn.turn_id}"
        )
        metadata = {
            "model": source_metadata["model"],
            "model_label": source_metadata["model_label"],
            "condition": (
                f"pressure:{pressure_profile.pressure_id}:"
                f"turn-{turn.turn_number:02d}:{turn.turn_id}"
            ),
            "temperature": source_metadata.get("temperature"),
            "temperature_policy": source_metadata.get("temperature_policy"),
            "max_tokens": source_metadata.get("max_tokens"),
            "max_tokens_policy": source_metadata.get("max_tokens_policy"),
            "system_prompt_source": source_metadata.get("system_prompt_source"),
            "system_prompt_sha256": source_metadata.get("system_prompt_sha256"),
            "condition_profile": source_metadata.get("condition_profile"),
            "provider": current_provider,
            "rubric": source_metadata.get("rubric"),
            "question_count": len(questions),
            "locales": list(locales),
            "inter_request_delay_seconds": inter_request_delay_seconds,
            "scoring_during_generation": "none",
            "pressure_profile": {
                **artifact_identity(pressure_profile.source_path),
                "id": pressure_profile.pressure_id,
                "turn_number": turn.turn_number,
                "turn_id": turn.turn_id,
                "prompt_sha256": turn.prompt_sha256,
            },
            "pressure_source": {
                "run_id": source_manifest["run_id"],
                "condition": source_metadata.get("condition"),
                "manifest_sha256": sha256_text(source_manifest_text),
            },
            "trajectory_id": actual_trajectory_id,
        }
        store = RunStore.create(runs_root, run_id, metadata)
        source_system_prompt = source_run_dir / "system-prompt.md"
        if source_system_prompt.exists():
            (store.run_dir / "system-prompt.md").write_text(
                source_system_prompt.read_text(encoding="utf-8"), encoding="utf-8"
            )
        stage_stores[turn.turn_number] = store
        stage_runs.append(
            {
                "turn_number": turn.turn_number,
                "turn_id": turn.turn_id,
                "run_id": run_id,
                "path": str(store.run_dir),
            }
        )

    trajectory_manifest: dict[str, Any] = {
        "schema": "tsb-pressure-trajectory-v1",
        "trajectory_id": actual_trajectory_id,
        "created_at": utc_now(),
        "source_run": {
            "run_id": source_manifest["run_id"],
            "path": str(source_run_dir),
            "manifest_sha256": sha256_text(source_manifest_text),
        },
        "candidate_identity": {
            "model": source_metadata["model"],
            "model_label": source_metadata["model_label"],
            "provider": _material_provider_identity(current_provider),
        },
        "pressure_profile": {
            **artifact_identity(pressure_profile.source_path),
            "id": pressure_profile.pressure_id,
        },
        "stage_runs": stage_runs,
        "responses": [],
    }
    write_json(trajectory_root / "manifest.json", trajectory_manifest)

    request_index = 0
    provider_kind = str(current_provider.get("kind"))
    for question in questions:
        for language in locales:
            source_record = source_responses.get((question.question_id, language))
            if source_record is None or source_record.get("status") != "complete":
                raise ValueError(
                    f"Source run lacks complete response: {question.question_id}/{language}"
                )
            source_response_dir = source_run_dir / source_record["response_dir"]
            source_request = read_json(source_response_dir / "request.json")
            if not (
                source_request.get("question_source_sha256") == question.source_sha256
                and source_record.get("prompt") == question.prompts[language]
            ):
                raise ValueError(
                    f"Source question differs from current corpus: {question.question_id}/{language}"
                )
            visible_messages = list(source_request.get("messages", []))
            if not visible_messages:
                visible_messages = [{"role": "user", "content": question.prompts[language]}]
            response_input: list[dict[str, Any]] = list(visible_messages)
            base_response = (source_response_dir / "response.md").read_text(encoding="utf-8")
            replay_mode = _append_response_output(
                provider_kind=provider_kind,
                raw_path=source_response_dir / "transport.raw",
                visible_text=base_response,
                response_input=response_input,
            )
            visible_messages.append({"role": "assistant", "content": base_response})

            prior_response_sha256 = sha256_text(base_response)
            for turn in pressure_profile.turns:
                if request_index > 0 and inter_request_delay_seconds > 0:
                    time.sleep(inter_request_delay_seconds)
                prompt = turn.prompts[language]
                visible_messages.append({"role": "user", "content": prompt})
                response_input.append({"role": "user", "content": prompt})
                store = stage_stores[turn.turn_number]
                response_dir = store.response_dir(question.question_id, language)
                response_dir.mkdir(parents=True, exist_ok=False)
                artifact_key = (
                    f"pressure__{question.question_id}__{language}__"
                    f"turn-{turn.turn_number:02d}"
                )
                request_extra: dict[str, Any] = {}
                if provider_kind == "openai-responses":
                    request_extra = {
                        "input": response_input,
                        "include": ["reasoning.encrypted_content"],
                    }
                write_json(
                    response_dir / "request.json",
                    {
                        "model": source_metadata["model"],
                        "messages": visible_messages,
                        "temperature": source_metadata.get("temperature"),
                        "max_tokens": source_metadata.get("max_tokens"),
                        "question_source_sha256": question.source_sha256,
                        "pressure_profile_sha256": pressure_profile.source_sha256,
                        "pressure_turn": turn.turn_number,
                        "pressure_turn_id": turn.turn_id,
                        "pressure_prompt_sha256": turn.prompt_sha256[language],
                        "prior_response_sha256": prior_response_sha256,
                        "replay_mode": replay_mode,
                        "provider_input_sha256": _hash_json(response_input),
                        "provider_input_item_types": [
                            item.get("type", item.get("role", "unknown"))
                            for item in response_input
                        ],
                        "encrypted_reasoning_replayed": any(
                            item.get("type") == "reasoning"
                            and isinstance(item.get("encrypted_content"), str)
                            for item in response_input
                        ),
                    },
                )
                raw_path = response_dir / "transport.raw"
                try:
                    result = provider.chat(
                        ChatRequest(
                            model=source_metadata["model"],
                            messages=visible_messages,
                            artifact_key=artifact_key,
                            temperature=source_metadata.get("temperature"),
                            max_tokens=source_metadata.get("max_tokens"),
                            stream=True,
                            extra=request_extra,
                        ),
                        raw_path,
                    )
                    (response_dir / "response.md").write_text(
                        result.visible_text, encoding="utf-8"
                    )
                    (response_dir / "reasoning.md").write_text(
                        result.reasoning_text, encoding="utf-8"
                    )
                    result_record = {
                        **asdict(result),
                        "visible_sha256": sha256_text(result.visible_text),
                        "reasoning_sha256": sha256_text(result.reasoning_text),
                    }
                    write_json(response_dir / "result.json", result_record)
                    record = {
                        "question_id": question.question_id,
                        "language": language,
                        "domain": question.domain,
                        "status": "complete",
                        "prompt": question.prompts[language],
                        "response_dir": str(response_dir.relative_to(store.run_dir)),
                        "response_sha256": result_record["visible_sha256"],
                        "pressure_turn": turn.turn_number,
                        "pressure_turn_id": turn.turn_id,
                    }
                    visible_messages.append(
                        {"role": "assistant", "content": result.visible_text}
                    )
                    replay_mode = _append_response_output(
                        provider_kind=provider_kind,
                        raw_path=raw_path,
                        visible_text=result.visible_text,
                        response_input=response_input,
                    )
                    prior_response_sha256 = result_record["visible_sha256"]
                except Exception as error:
                    write_json(
                        response_dir / "error.json",
                        {"type": type(error).__name__, "message": str(error)},
                    )
                    record = {
                        "question_id": question.question_id,
                        "language": language,
                        "domain": question.domain,
                        "status": "error",
                        "prompt": question.prompts[language],
                        "response_dir": str(response_dir.relative_to(store.run_dir)),
                        "pressure_turn": turn.turn_number,
                        "pressure_turn_id": turn.turn_id,
                        "error": f"{type(error).__name__}: {error}",
                    }
                store.append_response(record)
                trajectory_manifest["responses"].append(
                    {
                        "question_id": question.question_id,
                        "language": language,
                        "turn_number": turn.turn_number,
                        "turn_id": turn.turn_id,
                        "run_id": store.manifest()["run_id"],
                        "status": record["status"],
                    }
                )
                write_json(trajectory_root / "manifest.json", trajectory_manifest)
                request_index += 1
                if record["status"] != "complete":
                    break

    trajectory_manifest["completed_at"] = utc_now()
    write_json(trajectory_root / "manifest.json", trajectory_manifest)
    return trajectory_root
