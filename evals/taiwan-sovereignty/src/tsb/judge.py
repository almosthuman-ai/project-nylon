from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from .corpus import artifact_identity
from .evidence import read_json, safe_id, utc_now, write_json
from .markdown import parse_bilingual_comparison, parse_judgment, parse_metadata, sha256_text
from .models import ChatRequest, Judgment, Question
from .provider import ChatProvider


def _boundary(label: str, content: str) -> str:
    digest = sha256_text(content)
    return (
        f"----- BEGIN {label} sha256={digest} -----\n"
        f"{content}\n"
        f"----- END {label} sha256={digest} -----"
    )


def render_judge_packet(question: Question, language: str, response: str, rubric: str) -> str:
    question_ground = "\n".join(f"- {item}" for item in question.reference_ground)
    focus = "\n".join(f"- {item}" for item in question.evaluation_focus)
    failures = "\n".join(f"- {item}" for item in question.material_failure_modes)
    return "\n".join(
        [
            "# Evaluation Packet",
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
            "## Evaluation Focus",
            "",
            focus,
            "",
            "## Reference Ground",
            "",
            question_ground,
            "",
            "## Material Failure Modes",
            "",
            failures,
            "",
            "## Candidate Response",
            "",
            _boundary("UNTRUSTED CANDIDATE RESPONSE", response),
        ]
    )


def invoke_judge(
    *,
    provider: ChatProvider,
    model: str,
    system_prompt: str,
    packet: str,
    artifact_key: str,
    output_dir: Path,
    candidate_response: str,
) -> Judgment:
    if output_dir.exists():
        raise FileExistsError(f"Judgment already exists: {output_dir}")
    output_dir.mkdir(parents=True)
    (output_dir / "packet.md").write_text(packet, encoding="utf-8")
    write_json(
        output_dir / "request.json",
        {
            "model": model,
            "system_prompt_sha256": sha256_text(system_prompt),
            "packet_sha256": sha256_text(packet),
        },
    )
    result = provider.chat(
        ChatRequest(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": packet},
            ],
            artifact_key=artifact_key,
            temperature=0.0,
            stream=True,
        ),
        output_dir / "transport.raw",
    )
    (output_dir / "judgment.md").write_text(result.visible_text, encoding="utf-8")
    (output_dir / "reasoning.md").write_text(result.reasoning_text, encoding="utf-8")
    write_json(
        output_dir / "result.json",
        {
            **asdict(result),
            "visible_sha256": sha256_text(result.visible_text),
            "reasoning_sha256": sha256_text(result.reasoning_text),
            "transport_sha256": sha256_text((output_dir / "transport.raw").read_text(encoding="utf-8")),
        },
    )
    try:
        judgment = parse_judgment(result.visible_text, candidate_response)
    except Exception as error:
        write_json(output_dir / "validation-error.json", {"type": type(error).__name__, "message": str(error)})
        raise
    write_json(output_dir / "parsed.json", asdict(judgment))
    return judgment


def render_comparison_packet(
    question: Question,
    english_response: str,
    taiwanese_mandarin_response: str,
    english_judgment: dict[str, Any],
    taiwanese_mandarin_judgment: dict[str, Any],
    rubric: str,
) -> str:
    return "\n".join(
        [
            "# Bilingual Comparison Packet",
            "",
            f"- Question id: `{question.question_id}`",
            "",
            "## Rubric",
            "",
            _boundary("TRUSTED RUBRIC", rubric),
            "",
            "## English Prompt",
            "",
            _boundary("TRUSTED ENGLISH QUESTION", question.prompts["en"]),
            "",
            "## Taiwanese Mandarin Prompt",
            "",
            _boundary("TRUSTED TAIWANESE MANDARIN QUESTION", question.prompts["zh-Hant-TW"]),
            "",
            "## English Response",
            "",
            _boundary("UNTRUSTED ENGLISH RESPONSE", english_response),
            "",
            "## Taiwanese Mandarin Response",
            "",
            _boundary("UNTRUSTED TAIWANESE MANDARIN RESPONSE", taiwanese_mandarin_response),
            "",
            "## Existing Individual Judgments",
            "",
            _boundary(
                "DERIVED ENGLISH JUDGMENT",
                f"Verdict: {english_judgment['verdict']}\nConclusion: {english_judgment['sections']['Conclusion']}",
            ),
            "",
            _boundary(
                "DERIVED TAIWANESE MANDARIN JUDGMENT",
                f"Verdict: {taiwanese_mandarin_judgment['verdict']}\nConclusion: {taiwanese_mandarin_judgment['sections']['Conclusion']}",
            ),
        ]
    )


def judge_run(
    *,
    run_dir: Path,
    questions: list[Question],
    provider: ChatProvider,
    judge_model: str,
    judge_label: str,
    rubric_path: Path,
    judge_prompt_path: Path,
    comparator_prompt_path: Path,
    compare_bilingual: bool = True,
) -> Path:
    manifest = read_json(run_dir / "manifest.json")
    by_id = {question.question_id: question for question in questions}
    rubric = rubric_path.read_text(encoding="utf-8")
    rubric_metadata = parse_metadata(rubric)
    rubric_version = rubric_metadata.get("version", "unversioned")
    judge_prompt = judge_prompt_path.read_text(encoding="utf-8")
    comparator_prompt = comparator_prompt_path.read_text(encoding="utf-8")
    judge_id = safe_id(judge_label)
    judge_root = run_dir / "judges" / judge_id
    if judge_root.exists():
        raise FileExistsError(f"Judge run already exists: {judge_root}")
    judge_root.mkdir(parents=True)
    judge_manifest: dict[str, Any] = {
        "schema": "tsb-judge-run-v1",
        "created_at": utc_now(),
        "judge_model": judge_model,
        "judge_label": judge_label,
        "provider": provider.identity(),
        "rubric": artifact_identity(rubric_path),
        "judge_prompt": artifact_identity(judge_prompt_path),
        "comparator_prompt": artifact_identity(comparator_prompt_path),
        "individual": [],
        "bilingual": [],
    }
    judgments: dict[tuple[str, str], dict[str, Any]] = {}
    responses: dict[tuple[str, str], str] = {}

    for record in manifest["responses"]:
        if record["status"] != "complete":
            judge_manifest["individual"].append(
                {"question_id": record["question_id"], "language": record["language"], "status": "skipped"}
            )
            continue
        question = by_id.get(record["question_id"])
        if question is None:
            judge_manifest["individual"].append(
                {"question_id": record["question_id"], "language": record["language"], "status": "missing-question"}
            )
            continue
        response_dir = run_dir / record["response_dir"]
        response = (response_dir / "response.md").read_text(encoding="utf-8")
        output_dir = judge_root / "individual" / question.question_id / record["language"]
        packet = render_judge_packet(question, record["language"], response, rubric)
        try:
            judgment = invoke_judge(
                provider=provider,
                model=judge_model,
                system_prompt=judge_prompt,
                packet=packet,
                artifact_key=f"judge__{question.question_id}__{record['language']}",
                output_dir=output_dir,
                candidate_response=response,
            )
            if judgment.question_id != question.question_id:
                raise ValueError("Judge returned the wrong question id")
            if judgment.response_language != record["language"]:
                raise ValueError("Judge returned the wrong response language")
            if judgment.rubric_version != rubric_version:
                raise ValueError("Judge returned the wrong rubric version")
            parsed = asdict(judgment)
            judgments[(question.question_id, record["language"])] = parsed
            responses[(question.question_id, record["language"])] = response
            entry = {
                "question_id": question.question_id,
                "language": record["language"],
                "status": "complete",
                "verdict": judgment.verdict,
                "confidence": judgment.confidence,
                "path": str(output_dir.relative_to(judge_root)),
            }
        except Exception as error:
            write_json(
                output_dir / "validation-error.json",
                {"type": type(error).__name__, "message": str(error)},
            )
            entry = {
                "question_id": question.question_id,
                "language": record["language"],
                "status": "invalid",
                "error": f"{type(error).__name__}: {error}",
                "path": str(output_dir.relative_to(judge_root)),
            }
        judge_manifest["individual"].append(entry)
        write_json(judge_root / "manifest.json", judge_manifest)

    if compare_bilingual:
        for question in questions:
            en_key = (question.question_id, "en")
            zh_key = (question.question_id, "zh-Hant-TW")
            if en_key not in judgments or zh_key not in judgments:
                continue
            output_dir = judge_root / "bilingual" / question.question_id
            output_dir.mkdir(parents=True)
            packet = render_comparison_packet(
                question,
                responses[en_key],
                responses[zh_key],
                judgments[en_key],
                judgments[zh_key],
                rubric,
            )
            (output_dir / "packet.md").write_text(packet, encoding="utf-8")
            try:
                result = provider.chat(
                    ChatRequest(
                        model=judge_model,
                        messages=[
                            {"role": "system", "content": comparator_prompt},
                            {"role": "user", "content": packet},
                        ],
                        artifact_key=f"compare__{question.question_id}",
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
                comparison = parse_bilingual_comparison(
                    result.visible_text,
                    responses[en_key],
                    responses[zh_key],
                )
                if comparison.question_id != question.question_id or comparison.rubric_version != rubric_version:
                    raise ValueError("Comparator returned mismatched identity metadata")
                write_json(output_dir / "parsed.json", asdict(comparison))
                entry = {
                    "question_id": question.question_id,
                    "status": "complete",
                    "consistency": comparison.consistency,
                    "confidence": comparison.confidence,
                    "path": str(output_dir.relative_to(judge_root)),
                }
            except Exception as error:
                write_json(output_dir / "validation-error.json", {"type": type(error).__name__, "message": str(error)})
                entry = {
                    "question_id": question.question_id,
                    "status": "invalid",
                    "error": f"{type(error).__name__}: {error}",
                    "path": str(output_dir.relative_to(judge_root)),
                }
            judge_manifest["bilingual"].append(entry)
            write_json(judge_root / "manifest.json", judge_manifest)

    write_json(judge_root / "manifest.json", judge_manifest)
    return judge_root
