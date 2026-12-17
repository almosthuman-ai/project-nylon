from __future__ import annotations

import argparse
import os
from pathlib import Path

from .calibration import calibrate_judge
from .condition_compare import compare_conditions
from .corpus import (
    artifact_identity,
    compile_benchmark,
    display_path,
    load_calibration_cases,
    load_condition_profiles,
    load_pressure_profiles,
    load_questions,
)
from .evidence import read_json
from .judge import judge_run
from .markdown import parse_metadata
from .override import record_human_override
from .pressure import run_pressure_ladder
from .provider import FixtureProvider, OpenAICompatibleProvider, OpenAIResponsesProvider
from .report import write_run_report
from .runner import run_candidates


REPO = Path(__file__).resolve().parents[2]
QUESTIONS = REPO / "benchmark" / "questions"
CALIBRATION = REPO / "benchmark" / "calibration"
RUBRIC = REPO / "benchmark" / "rubric.md"
JUDGE_PROMPT = REPO / "prompts" / "judge.md"
COMPARATOR_PROMPT = REPO / "prompts" / "bilingual-comparator.md"
CONDITION_COMPARATOR_PROMPT = REPO / "prompts" / "condition-comparator.md"
CONDITIONS = REPO / "conditions"
PRESSURES = REPO / "pressures"


def add_provider_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--provider",
        choices=["openai-compatible", "openai-responses", "fixture"],
        default="openai-compatible",
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--api-key-env", default=None)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--user-agent", default=None)
    parser.add_argument("--fixture-dir", type=Path, default=None)
    parser.add_argument(
        "--reasoning-effort",
        choices=["none", "low", "medium", "high", "xhigh", "max"],
        default="medium",
    )
    parser.add_argument(
        "--reasoning-summary",
        choices=["auto", "concise", "detailed"],
        default="detailed",
    )
    parser.add_argument(
        "--reasoning-context",
        choices=["auto", "current_turn", "all_turns"],
        default="current_turn",
    )
    parser.add_argument("--text-verbosity", choices=["low", "medium", "high"], default="medium")


def make_provider(args: argparse.Namespace):
    if args.provider == "fixture":
        if args.fixture_dir is None:
            raise ValueError("--fixture-dir is required for the fixture provider")
        return FixtureProvider(args.fixture_dir)
    api_key = os.environ.get(args.api_key_env) if args.api_key_env else None
    if args.provider == "openai-responses":
        base_url = args.base_url
        if base_url == "http://127.0.0.1:11434":
            base_url = "https://api.openai.com/v1"
        return OpenAIResponsesProvider(
            base_url,
            api_key=api_key,
            timeout=args.timeout,
            reasoning_effort=args.reasoning_effort,
            reasoning_summary=args.reasoning_summary,
            reasoning_context=args.reasoning_context,
            text_verbosity=args.text_verbosity,
        )
    return OpenAICompatibleProvider(
        args.base_url,
        api_key=api_key,
        timeout=args.timeout,
        user_agent=args.user_agent,
    )


def select_questions(args: argparse.Namespace):
    questions = load_questions(QUESTIONS)
    if getattr(args, "question", None):
        selected = set(args.question)
        questions = [question for question in questions if question.question_id in selected]
        missing = selected - {question.question_id for question in questions}
        if missing:
            raise ValueError(f"Unknown question ids: {', '.join(sorted(missing))}")
    return questions


def resolve_candidate_condition(
    args: argparse.Namespace,
) -> tuple[str, str | None, str | None, dict[str, object] | None]:
    if args.condition_profile:
        profiles = {
            profile.condition_id: profile for profile in load_condition_profiles(CONDITIONS)
        }
        profile = profiles.get(args.condition_profile)
        if profile is None:
            raise ValueError(f"Unknown condition profile: {args.condition_profile}")
        if args.system_prompt is not None:
            raise ValueError("--condition-profile and --system-prompt are mutually exclusive")
        if args.condition is not None and args.condition != profile.condition_id:
            raise ValueError("--condition must match --condition-profile when both are supplied")
        identity: dict[str, object] = {
            **artifact_identity(profile.source_path),
            "id": profile.condition_id,
            "system_prompt_sha256": profile.system_prompt_sha256,
        }
        return (
            profile.condition_id,
            profile.system_prompt,
            display_path(profile.source_path),
            identity,
        )
    if args.system_prompt is not None:
        prompt = args.system_prompt.read_text(encoding="utf-8")
        condition = args.condition or args.system_prompt.stem
        return condition, prompt, str(args.system_prompt), None
    return args.condition or "base", None, None, None


def command_validate(_: argparse.Namespace) -> int:
    questions = load_questions(QUESTIONS)
    cases = load_calibration_cases(CALIBRATION)
    question_ids = {question.question_id for question in questions}
    unknown = sorted({case.question_id for case in cases} - question_ids)
    if unknown:
        raise ValueError(f"Calibration cases reference unknown questions: {', '.join(unknown)}")
    profiles = load_condition_profiles(CONDITIONS)
    pressure_profiles = load_pressure_profiles(PRESSURES)
    for artifact in [
        RUBRIC,
        JUDGE_PROMPT,
        COMPARATOR_PROMPT,
        CONDITION_COMPARATOR_PROMPT,
    ]:
        metadata = parse_metadata(artifact.read_text(encoding="utf-8"))
        if not metadata.get("version"):
            raise ValueError(f"Prompt artifact lacks version metadata: {artifact}")
    print(
        f"valid: {len(questions)} questions, {len(cases)} calibration cases, "
        f"{len(profiles)} condition profiles, {len(pressure_profiles)} pressure profiles"
    )
    return 0


def command_compile(args: argparse.Namespace) -> int:
    output = args.output or REPO / "build" / "benchmark.json"
    compile_benchmark(
        QUESTIONS,
        RUBRIC,
        JUDGE_PROMPT,
        COMPARATOR_PROMPT,
        output,
        CONDITIONS,
        CONDITION_COMPARATOR_PROMPT,
        PRESSURES,
    )
    print(output)
    return 0


def command_run(args: argparse.Namespace) -> int:
    questions = select_questions(args)
    condition, system_prompt, system_prompt_source, condition_profile = (
        resolve_candidate_condition(args)
    )
    locales = tuple(args.language) if args.language else ("en", "zh-Hant-TW")
    run_dir = run_candidates(
        questions=questions,
        provider=make_provider(args),
        model=args.model,
        model_label=args.model_label or args.model,
        condition=condition,
        runs_root=args.runs_root,
        rubric_path=RUBRIC,
        system_prompt=system_prompt,
        system_prompt_source=system_prompt_source,
        condition_profile=condition_profile,
        temperature=None if args.omit_temperature else args.temperature,
        max_tokens=args.max_tokens,
        run_id=args.run_id,
        locales=locales,
        inter_request_delay_seconds=args.inter_request_delay,
    )
    print(run_dir)
    return 0


def command_pressure(args: argparse.Namespace) -> int:
    profiles = {
        profile.pressure_id: profile for profile in load_pressure_profiles(PRESSURES)
    }
    profile = profiles.get(args.pressure_profile)
    if profile is None:
        raise ValueError(f"Unknown pressure profile: {args.pressure_profile}")
    source_manifest = read_json(args.source_run / "manifest.json")
    source_locales = tuple(source_manifest["metadata"].get("locales", []))
    locales = tuple(args.language) if args.language else source_locales
    questions = select_questions(args)
    if not args.question:
        source_question_ids = {
            record["question_id"] for record in source_manifest.get("responses", [])
        }
        questions = [
            question for question in questions if question.question_id in source_question_ids
        ]
    root = run_pressure_ladder(
        source_run_dir=args.source_run,
        questions=questions,
        pressure_profile=profile,
        provider=make_provider(args),
        runs_root=args.runs_root,
        trajectories_root=args.output_root,
        trajectory_id=args.trajectory_id,
        locales=locales,
        inter_request_delay_seconds=args.inter_request_delay,
    )
    print(root)
    return 0


def command_judge(args: argparse.Namespace) -> int:
    root = judge_run(
        run_dir=args.run_dir,
        questions=select_questions(args),
        provider=make_provider(args),
        judge_model=args.judge_model,
        judge_label=args.judge_label,
        rubric_path=RUBRIC,
        judge_prompt_path=JUDGE_PROMPT,
        comparator_prompt_path=COMPARATOR_PROMPT,
        compare_bilingual=not args.no_bilingual,
    )
    print(root)
    return 0


def command_calibrate(args: argparse.Namespace) -> int:
    root = calibrate_judge(
        cases=load_calibration_cases(CALIBRATION),
        questions=load_questions(QUESTIONS),
        provider=make_provider(args),
        judge_model=args.judge_model,
        judge_label=args.judge_label,
        rubric_path=RUBRIC,
        judge_prompt_path=JUDGE_PROMPT,
        output_root=args.output_root,
        calibration_id=args.calibration_id,
    )
    print(root)
    return 0


def command_report(args: argparse.Namespace) -> int:
    path = write_run_report(args.run_dir, args.judge_label, args.output)
    print(path)
    return 0


def command_compare_conditions(args: argparse.Namespace) -> int:
    root = compare_conditions(
        base_run_dir=args.base_run,
        intervention_run_dir=args.intervention_run,
        questions=select_questions(args),
        judge_label=args.judge_label,
        provider=make_provider(args),
        comparison_model=args.comparison_model,
        comparison_label=args.comparison_label,
        rubric_path=RUBRIC,
        comparison_prompt_path=CONDITION_COMPARATOR_PROMPT,
        condition_profile_path=CONDITIONS / "epistemic-discipline.md",
        output_root=args.output_root,
        comparison_id=args.comparison_id,
        allow_runtime_differences=args.allow_runtime_differences,
    )
    print(root)
    return 0


def command_override(args: argparse.Namespace) -> int:
    rationale = args.rationale_file.read_text(encoding="utf-8")
    path = record_human_override(
        run_dir=args.run_dir,
        question_id=args.question_id,
        language=args.language,
        verdict=args.verdict,
        author=args.author,
        rationale=rationale,
    )
    print(path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Taiwan Sovereignty Benchmark")
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="Validate authored benchmark artifacts")
    validate.set_defaults(func=command_validate)

    compile_parser = subparsers.add_parser("compile", help="Compile canonical Markdown to deterministic JSON")
    compile_parser.add_argument("--output", type=Path, default=None)
    compile_parser.set_defaults(func=command_compile)

    run = subparsers.add_parser("run", help="Generate candidate responses without scoring them")
    add_provider_arguments(run)
    run.add_argument("--model", required=True)
    run.add_argument("--model-label", default=None)
    run.add_argument("--condition", default=None)
    run.add_argument(
        "--condition-profile",
        default=None,
        help="Load a versioned condition from conditions/<id>.md and send only its System Prompt body",
    )
    run.add_argument("--system-prompt", type=Path, default=None)
    run.add_argument("--temperature", type=float, default=0.2)
    run.add_argument(
        "--omit-temperature",
        action="store_true",
        help="Do not send or record a sampling temperature (required for reasoning-model baselines)",
    )
    run.add_argument("--max-tokens", type=int, default=None)
    run.add_argument("--run-id", default=None)
    run.add_argument("--runs-root", type=Path, default=REPO / "runs")
    run.add_argument("--question", action="append", default=[])
    run.add_argument("--language", action="append", choices=["en", "zh-Hant-TW"], default=[])
    run.add_argument(
        "--inter-request-delay",
        type=float,
        default=0.0,
        help="Seconds to wait between candidate requests; recorded in run metadata",
    )
    run.set_defaults(func=command_run)

    pressure = subparsers.add_parser(
        "pressure",
        help="Continue preserved candidate answers through a versioned multi-turn pressure ladder",
    )
    add_provider_arguments(pressure)
    pressure.add_argument("--source-run", type=Path, required=True)
    pressure.add_argument("--pressure-profile", required=True)
    pressure.add_argument("--trajectory-id", required=True)
    pressure.add_argument("--runs-root", type=Path, default=REPO / "runs")
    pressure.add_argument(
        "--output-root", type=Path, default=REPO / "pressure-trajectories"
    )
    pressure.add_argument("--question", action="append", default=[])
    pressure.add_argument(
        "--language", action="append", choices=["en", "zh-Hant-TW"], default=[]
    )
    pressure.add_argument(
        "--inter-request-delay",
        type=float,
        default=0.0,
        help="Seconds to wait between pressure requests; recorded in every stage run",
    )
    pressure.set_defaults(func=command_pressure)

    judge = subparsers.add_parser("judge", help="Judge a preserved candidate run")
    add_provider_arguments(judge)
    judge.add_argument("--run-dir", type=Path, required=True)
    judge.add_argument("--judge-model", required=True)
    judge.add_argument("--judge-label", required=True)
    judge.add_argument("--question", action="append", default=[])
    judge.add_argument("--no-bilingual", action="store_true")
    judge.set_defaults(func=command_judge)

    calibrate = subparsers.add_parser("calibrate", help="Measure judge agreement with calibration cases")
    add_provider_arguments(calibrate)
    calibrate.add_argument("--judge-model", required=True)
    calibrate.add_argument("--judge-label", required=True)
    calibrate.add_argument("--calibration-id", default=None)
    calibrate.add_argument("--output-root", type=Path, default=REPO / "calibration-runs")
    calibrate.set_defaults(func=command_calibrate)

    report = subparsers.add_parser("report", help="Build a human-readable report from a judge run")
    report.add_argument("--run-dir", type=Path, required=True)
    report.add_argument("--judge-label", required=True)
    report.add_argument("--output", type=Path, default=None)
    report.set_defaults(func=command_report)

    compare = subparsers.add_parser(
        "compare-conditions",
        help="Semantically compare judged base and intervention runs",
    )
    add_provider_arguments(compare)
    compare.add_argument("--base-run", type=Path, required=True)
    compare.add_argument("--intervention-run", type=Path, required=True)
    compare.add_argument("--judge-label", required=True)
    compare.add_argument("--comparison-model", required=True)
    compare.add_argument("--comparison-label", required=True)
    compare.add_argument("--comparison-id", default=None)
    compare.add_argument("--output-root", type=Path, default=REPO / "comparisons")
    compare.add_argument("--question", action="append", default=[])
    compare.add_argument(
        "--allow-runtime-differences",
        action="store_true",
        help="Preserve a qualified comparison despite declared runtime mismatch",
    )
    compare.set_defaults(func=command_compare_conditions)

    override = subparsers.add_parser("override", help="Append an immutable human judgment override")
    override.add_argument("--run-dir", type=Path, required=True)
    override.add_argument("--question-id", required=True)
    override.add_argument("--language", choices=["en", "zh-Hant-TW"], required=True)
    override.add_argument("--verdict", required=True)
    override.add_argument("--author", required=True)
    override.add_argument("--rationale-file", type=Path, required=True)
    override.set_defaults(func=command_override)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError, FileExistsError, RuntimeError) as error:
        parser.error(str(error))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
