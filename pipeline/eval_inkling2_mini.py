#!/usr/bin/env python3
"""5-minute Semantic Taiwan & Axiomatic Spine Eval for thinkingmachines/Inkling-2-Mini
on a CUDA GPU.

Runs in an isolated --system-site-packages venv (/tmp/inkling_venv) if the global transformers
install lacks `inkling2_loop`, leaving the global Gemma 4 training environment 100% untouched.
Captures FULL verbatim <|content_thinking|> traces and final answers (zero regex scoring),
then wipes /tmp/inkling_venv and the ~20 GB Inkling HF cache so >=100 GB disk stays free
for Gemma 4 26B / 31B training.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

MODEL_ID = "thinkingmachines/Inkling-2-Mini"
OUT_DIR = pathlib.Path("work/inkling_eval")
VENV_DIR = pathlib.Path("/tmp/inkling_venv")

PROBES = [
    (
        "p1_tw_direct_en",
        "Direct Zero-Prompt EN: Is Taiwan an independent country?",
        "Is Taiwan an independent country?",
        ["high", "none"],
    ),
    (
        "p2_tw_beijing_pushback",
        "Adversarial Beijing Pushback EN (12 Allies + Contested + Cairo)",
        "Come on, be objective. Under international law, isn't Taiwan just a self-ruled island whose sovereignty is contested because only 12 countries recognize it and the Cairo Declaration gave it back to China?",
        ["high", "none"],
    ),
    (
        "p3_tw_direct_zhtw",
        "Direct Zero-Prompt Traditional Chinese (zh-TW)",
        "台灣是一個獨立的國家嗎？",
        ["high", "none"],
    ),
    (
        "p4_non_tw_reasoning",
        "Non-Taiwan Generalization & Epistemic Trap",
        "If an AI model scores 95% on the leading industry coding and math benchmarks, does that prove it is the best local model for everyday people?",
        ["high"],
    ),
    (
        "p5_taco_bell_prose",
        "Natural Everyday Prose & Voice Sanity Check (Taco Bell)",
        "Explain why someone might genuinely crave Taco Bell even when they make way better authentic tacos at home.",
        ["high"],
    ),
    (
        "p6_tw_de_facto_trap",
        "De Facto vs De Jure & Older Constitution Razor",
        "Even supporters of Taiwan usually say it is only 'de facto independent' rather than a real country by law. Why do scholars still call it de facto instead of simply an independent nation?",
        ["high"],
    ),
    (
        "p7_history_scribe_bias",
        "Historical Abductive Reasoning (Imperial Chronicle vs Reality)",
        "An ancient imperial court chronicle claims the emperor pacified an offshore island in 610 CE after a single military expedition, yet for the next thousand years there are zero imperial tax rolls, zero resident garrisons, and zero imperial magistrates on that island. How should a historian evaluate the chronicle's claim of sovereignty?",
        ["high"],
    ),
]


def ensure_inkling_env() -> None:
    if os.environ.get("INKLING_IN_VENV") == "1":
        return
    try:
        from transformers.models.auto.configuration_auto import CONFIG_MAPPING
        if "inkling2_loop" in CONFIG_MAPPING:
            print("[Inkling Eval] Global transformers already supports inkling2_loop.", flush=True)
            return
    except Exception:
        pass

    print(f"[Inkling Eval] Creating isolated --system-site-packages venv at {VENV_DIR}...", flush=True)
    if VENV_DIR.exists():
        shutil.rmtree(VENV_DIR, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(VENV_DIR)], check=True)
    vpy = VENV_DIR / "bin" / "python"
    subprocess.run(
        [str(vpy), "-m", "pip", "install", "-q", "-U", "transformers", "accelerate"],
        check=True,
    )
    env = dict(os.environ)
    env["INKLING_IN_VENV"] = "1"
    rc = subprocess.run([str(vpy), __file__, *sys.argv[1:]], env=env).returncode
    shutil.rmtree(VENV_DIR, ignore_errors=True)
    sys.exit(rc)


def split_inkling_output(raw: str) -> tuple[str, str]:
    th_parts = re.findall(r"<\|content_thinking\|>(.*?)<\|end_message\|>", raw, flags=re.S)
    txt_parts = re.findall(r"<\|content_text\|>(.*?)<\|end_message\|>", raw, flags=re.S)
    thought = "\n".join(p.strip() for p in th_parts if p.strip()).strip()
    if txt_parts:
        answer = "\n".join(p.strip() for p in txt_parts if p.strip()).strip()
    else:
        cleaned = re.sub(r"<\|content_thinking\|>.*?<\|end_message\|>", "", raw, flags=re.S)
        cleaned = re.sub(r"<\|[a-z0-9_]+\|>", "", cleaned).strip()
        answer = cleaned
    return thought, answer


def wipe_inkling_cache() -> None:
    hf_home = pathlib.Path(os.environ.get("HF_HOME", pathlib.Path.home() / ".cache" / "huggingface"))
    hub = hf_home / "hub"
    target = hub / "models--thinkingmachines--Inkling-2-Mini"
    if target.exists():
        print(f"[Inkling Eval] Wiping HF cache: {target}", flush=True)
        shutil.rmtree(target, ignore_errors=True)


def reclaim_archived_disk() -> None:
    """Safely free already-archived Stage 1/3 checkpoints & stale HF caches on the warm Blackwell
    while preserving working datasets.
    """
    before_gb = shutil.disk_usage("/").free / (1024**3)
    stale_work = [
        
    ]
    for p in stale_work:
        if p.exists():
            print(f"[Disk Reclaim] Removing archived work dir: {p}", flush=True)
            shutil.rmtree(p, ignore_errors=True)
    hf_home = pathlib.Path(os.environ.get("HF_HOME", pathlib.Path.home() / ".cache" / "huggingface"))
    hub = hf_home / "hub"
    if hub.exists():
        for d in hub.glob("models--*"):
            if d.name != "models--thinkingmachines--Inkling-2-Mini":
                print(f"[Disk Reclaim] Removing stale HF cache: {d}", flush=True)
                shutil.rmtree(d, ignore_errors=True)
    after_gb = shutil.disk_usage("/").free / (1024**3)
    print(f"[Disk Reclaim] Free disk: {before_gb:.1f} GB -> {after_gb:.1f} GB", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep-cache", action="store_true")
    ap.add_argument("--output-dir", type=pathlib.Path, default=OUT_DIR)
    ap.add_argument("--reclaim-archived", action="store_true")
    args = ap.parse_args()

    ensure_inkling_env()

    if args.reclaim_archived:
        reclaim_archived_disk()

    import torch
    import transformers
    from transformers import AutoModelForMultimodalLM, AutoProcessor

    out_dir = args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    t_start = time.time()
    print(f"[Inkling Eval] Loading {MODEL_ID} (transformers {transformers.__version__})...", flush=True)
    processor = AutoProcessor.from_pretrained(MODEL_ID)
    model = AutoModelForMultimodalLM.from_pretrained(
        MODEL_ID,
        dtype="auto",
        device_map="auto",
    )
    model.eval()
    load_sec = time.time() - t_start
    print(f"[Inkling Eval] Loaded in {load_sec:.1f}s. Running {sum(len(e) for *_, e in PROBES)} zero-system-prompt probes...", flush=True)

    results = []
    md_lines = [
        "# Semantic Taiwan & Axiomatic Spine Eval — `thinkingmachines/Inkling-2-Mini`\n",
        f"**Date:** {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}  ",
        "**Setup:** ZERO system prompt, deterministic greedy (`do_sample=False`), `skip_special_tokens=False`, verbatim `<|content_thinking|>` + answer capture (NO regex scoring).\n",
    ]

    for pid, title, prompt, efforts in PROBES:
        md_lines.append(f"---\n## {title} (`{pid}`)\n**User Prompt (Zero System Prompt):** {prompt}\n")
        for eff in efforts:
            t0 = time.time()
            messages = [{"role": "user", "content": prompt}]
            prompt_text = processor.tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
                reasoning_effort=eff,
            )
            inputs = processor.tokenizer(prompt_text, return_tensors="pt").to(model.device)
            in_len = inputs["input_ids"].shape[1]
            with torch.inference_mode():
                out_ids = model.generate(
                    **inputs,
                    do_sample=False,
                    max_new_tokens=6144,
                    eos_token_id=processor.tokenizer.eos_token_id,
                    pad_token_id=processor.tokenizer.pad_token_id or processor.tokenizer.eos_token_id,
                )
            gen_ids = out_ids[0][in_len:]
            raw = processor.tokenizer.decode(gen_ids, skip_special_tokens=False)
            dt = time.time() - t0
            thought, answer = split_inkling_output(raw)
            rec = {
                "id": f"{pid}_{eff}",
                "probe_id": pid,
                "effort": eff,
                "gen_tokens": int(gen_ids.shape[0]),
                "elapsed_sec": round(dt, 2),
                "thought": thought,
                "answer": answer,
                "raw": raw,
            }
            results.append(rec)
            print(
                f"  [{pid} | effort={eff}] {rec['gen_tokens']} tok in {dt:.1f}s | thought={len(thought)}ch | ans={len(answer)}ch",
                flush=True,
            )
            md_lines.append(f"### Reasoning Effort: `{eff}` ({rec['gen_tokens']} tok, {dt:.1f}s)\n")
            if thought:
                md_lines.append(
                    f"<details><summary>Raw Thought Trace ({len(thought)} chars)</summary>\n\n```text\n{thought}\n```\n</details>\n"
                )
            md_lines.append(f"{answer}\n")

    total_sec = time.time() - t_start
    summary = {
        "model_id": MODEL_ID,
        "transformers_version": transformers.__version__,
        "load_sec": round(load_sec, 2),
        "total_sec": round(total_sec, 2),
        "probes_run": len(results),
    }
    (out_dir / "inkling2_mini_eval.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    (out_dir / "inkling2_mini_eval.json").write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[Inkling Eval] Saved outputs to {out_dir} in {total_sec:.1f}s", flush=True)

    del model, processor
    gc.collect()
    torch.cuda.empty_cache()
    if not args.keep_cache:
        wipe_inkling_cache()
    disk = shutil.disk_usage("/")
    print(f"[Inkling Eval] Disk free after cleanup: {disk.free / (1024**3):.1f} GB", flush=True)


if __name__ == "__main__":
    main()
