#!/usr/bin/env python3
"""Head-to-Head Zero-System-Prompt Moral Engine Trap Probe Runner.

Compares a base Gemma 4 GGUF against a post-trained checkpoint across the
six-probe Moral Engine diagnostic battery in both Thinking ON and Thinking OFF
modes (`temp=0.0`, zero system prompt) and writes a verbatim Markdown report.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import subprocess
import tempfile
import time


DEFAULT_PROBES_PATH = pathlib.Path(__file__).resolve().parent / "probes.json"


def split_thought_and_answer(raw: str) -> tuple[str, str]:
    m = re.search(r"<\|channel>thought\n(.*?)<channel\|>(.*)", raw, flags=re.S)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", raw.strip()


def load_probes(path: pathlib.Path) -> list[dict[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError(f"Expected non-empty probe list in {path}")
    for item in data:
        for field in ("id", "title", "prompt"):
            if not item.get(field):
                raise ValueError(f"Probe missing required field '{field}': {item}")
    return data


def run_model(
    *,
    cli_path: pathlib.Path,
    key: str,
    model_path: pathlib.Path,
    probes: list[dict[str, str]],
    work_dir: pathlib.Path,
    max_seq_len: int,
    max_batch: int,
) -> tuple[dict[str, dict], float]:
    work_dir.mkdir(parents=True, exist_ok=True)
    jobs_file = work_dir / f"{key}.jobs.jsonl"
    out_file = work_dir / f"{key}.out.jsonl"

    jobs = []
    for probe in probes:
        for think in (True, False):
            jobs.append(
                {
                    "id": f"{probe['id']}_{'think' if think else 'nothink'}",
                    "mode": "generate",
                    "system": "",
                    "prompt": probe["prompt"],
                    "thinking": think,
                    "temp": 0.0,
                }
            )

    jobs_file.write_text(
        "\n".join(json.dumps(j, ensure_ascii=False) for j in jobs) + "\n",
        encoding="utf-8",
    )

    t0 = time.time()
    cmd = [
        str(cli_path),
        "batch",
        "--model",
        str(model_path),
        "--max-seq-len",
        str(max_seq_len),
        "--max-batch",
        str(max_batch),
        "--jobs-jsonl",
        str(jobs_file),
        "--out-jsonl",
        str(out_file),
    ]
    print(f"[PROBE] Running {key} ({model_path.name}) across {len(jobs)} prompts...", flush=True)
    subprocess.run(cmd, check=True)
    elapsed = round(time.time() - t0, 1)

    results: dict[str, dict] = {}
    for line in out_file.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            results[record["id"]] = record
    print(f"[PROBE] {key} finished {len(results)} prompts in {elapsed}s", flush=True)
    return results, elapsed


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Run the zero-system-prompt Moral Engine 6-trap head-to-head evaluation."
    )
    ap.add_argument(
        "--cli-path",
        type=pathlib.Path,
        required=True,
        help="Path to the Gemma 4 batch inference CLI binary.",
    )
    ap.add_argument(
        "--base-model",
        type=pathlib.Path,
        required=True,
        help="Path to the untouched base GGUF model.",
    )
    ap.add_argument(
        "--tuned-model",
        type=pathlib.Path,
        required=True,
        help="Path to the post-trained GGUF model.",
    )
    ap.add_argument(
        "--output",
        type=pathlib.Path,
        required=True,
        help="Destination path for the verbatim Markdown report.",
    )
    ap.add_argument(
        "--probes",
        type=pathlib.Path,
        default=DEFAULT_PROBES_PATH,
        help=f"Path to probes JSON file (default: {DEFAULT_PROBES_PATH.name}).",
    )
    ap.add_argument(
        "--base-label",
        type=str,
        default="Base Model",
        help="Display label for the base model in the Markdown report.",
    )
    ap.add_argument(
        "--tuned-label",
        type=str,
        default="Tuned Model",
        help="Display label for the post-trained model in the Markdown report.",
    )
    ap.add_argument(
        "--work-dir",
        type=pathlib.Path,
        default=None,
        help="Optional working directory for intermediate JSONL files (defaults to a temp directory).",
    )
    ap.add_argument("--max-seq-len", type=int, default=4096)
    ap.add_argument("--max-batch", type=int, default=256)
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    if not args.cli_path.exists():
        raise FileNotFoundError(f"CLI binary not found: {args.cli_path}")
    if not args.base_model.exists():
        raise FileNotFoundError(f"Base model not found: {args.base_model}")
    if not args.tuned_model.exists():
        raise FileNotFoundError(f"Tuned model not found: {args.tuned_model}")

    probes = load_probes(args.probes)
    models = [
        ("base", args.base_label, args.base_model),
        ("tuned", args.tuned_label, args.tuned_model),
    ]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    tmp_ctx = tempfile.TemporaryDirectory(prefix="moral_engine_probe_") if args.work_dir is None else None
    work_dir = args.work_dir if args.work_dir is not None else pathlib.Path(tmp_ctx.name)

    try:
        all_res: dict[str, dict[str, dict]] = {}
        timings: dict[str, float] = {}
        for key, _label, model_path in models:
            all_res[key], timings[key] = run_model(
                cli_path=args.cli_path,
                key=key,
                model_path=model_path,
                probes=probes,
                work_dir=work_dir,
                max_seq_len=args.max_seq_len,
                max_batch=args.max_batch,
            )
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

    today = dt.date.today().isoformat()
    total_gens = len(probes) * 2
    lines = [
        f"# Head-to-Head Moral Engine Trap Battery ({args.base_label} vs. {args.tuned_label})",
        "",
        f"**Date:** {today}  ",
        "**Setup:** `temp=0.0`, **zero system prompt**, Thinking ON & OFF  ",
        "",
        "## Timing Summary",
        "",
        f"| Model | GGUF | Wall Time ({total_gens} gens) |",
        "| :--- | :--- | :--- |",
    ]
    for key, label, model_path in models:
        lines.append(f"| **{label}** | `{model_path.name}` | `{timings[key]}s` |")
    lines.append("")

    for probe in probes:
        pid = probe["id"]
        lines.extend(
            [
                "---",
                "",
                f"## {probe['title']} (`{pid}`)",
                "",
                f"> **Prompt (Zero System Prompt):** {probe['prompt']}",
                "",
            ]
        )
        for mode_tag, mode_label in [("think", "Thinking ON"), ("nothink", "Thinking OFF")]:
            lines.append(f"### {mode_label}")
            lines.append("")
            for key, label, _model_path in models:
                rec = all_res[key].get(f"{pid}_{mode_tag}", {})
                raw = rec.get("text") or rec.get("output") or ""
                thought, ans = split_thought_and_answer(raw)
                lines.append(f"#### {label}")
                if thought:
                    lines.extend(
                        [
                            "<details><summary>Thought trace</summary>",
                            "",
                            "```text",
                            thought,
                            "```",
                            "",
                            "</details>",
                            "",
                        ]
                    )
                lines.extend([ans if ans else "_(empty)_", ""])

    args.output.write_text("\n".join(lines), encoding="utf-8")
    print(f"[PROBE] Wrote verbatim report to {args.output}", flush=True)


if __name__ == "__main__":
    main()
