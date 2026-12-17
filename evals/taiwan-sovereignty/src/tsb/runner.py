from __future__ import annotations

import time
from dataclasses import asdict
from pathlib import Path
from typing import Iterable

from .corpus import artifact_identity
from .evidence import RunStore, safe_id, utc_stamp, write_json
from .markdown import sha256_text
from .models import ChatRequest, Question
from .provider import ChatProvider


def run_candidates(
    *,
    questions: Iterable[Question],
    provider: ChatProvider,
    model: str,
    model_label: str,
    condition: str,
    runs_root: Path,
    rubric_path: Path,
    system_prompt: str | None = None,
    system_prompt_source: str | None = None,
    condition_profile: dict[str, object] | None = None,
    temperature: float | None = 0.2,
    max_tokens: int | None = None,
    run_id: str | None = None,
    locales: tuple[str, ...] = ("en", "zh-Hant-TW"),
    inter_request_delay_seconds: float = 0.0,
) -> Path:
    if inter_request_delay_seconds < 0:
        raise ValueError("inter_request_delay_seconds cannot be negative")
    question_list = list(questions)
    actual_run_id = run_id or f"{safe_id(model_label)}-{safe_id(condition)}-{utc_stamp()}"
    metadata = {
        "model": model,
        "model_label": model_label,
        "condition": condition,
        "temperature": temperature,
        "temperature_policy": "omitted" if temperature is None else "explicit",
        "max_tokens": max_tokens,
        "max_tokens_policy": "omitted" if max_tokens is None else "explicit",
        "system_prompt_source": system_prompt_source,
        "system_prompt_sha256": sha256_text(system_prompt) if system_prompt is not None else None,
        "condition_profile": condition_profile,
        "provider": provider.identity(),
        "rubric": artifact_identity(rubric_path),
        "question_count": len(question_list),
        "locales": list(locales),
        "inter_request_delay_seconds": inter_request_delay_seconds,
        "scoring_during_generation": "none",
    }
    store = RunStore.create(runs_root, actual_run_id, metadata)
    if system_prompt is not None:
        (store.run_dir / "system-prompt.md").write_text(system_prompt, encoding="utf-8")

    request_index = 0
    for question in question_list:
        for language in locales:
            if request_index > 0 and inter_request_delay_seconds > 0:
                time.sleep(inter_request_delay_seconds)
            prompt = question.prompts[language]
            response_dir = store.response_dir(question.question_id, language)
            response_dir.mkdir(parents=True, exist_ok=False)
            messages: list[dict[str, str]] = []
            if system_prompt is not None:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})
            artifact_key = f"candidate__{question.question_id}__{language}"
            request = ChatRequest(
                model=model,
                messages=messages,
                artifact_key=artifact_key,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
            )
            write_json(
                response_dir / "request.json",
                {
                    "model": model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "question_source_sha256": question.source_sha256,
                },
            )
            raw_path = response_dir / "transport.raw"
            try:
                result = provider.chat(request, raw_path)
                (response_dir / "response.md").write_text(result.visible_text, encoding="utf-8")
                (response_dir / "reasoning.md").write_text(result.reasoning_text, encoding="utf-8")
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
                    "prompt": prompt,
                    "response_dir": str(response_dir.relative_to(store.run_dir)),
                    "response_sha256": result_record["visible_sha256"],
                }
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
                    "prompt": prompt,
                    "response_dir": str(response_dir.relative_to(store.run_dir)),
                    "error": f"{type(error).__name__}: {error}",
                }
            store.append_response(record)
            request_index += 1
    return store.run_dir
