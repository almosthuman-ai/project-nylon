#!/usr/bin/env python3
"""Sovereign-Spine v5 — Split 26B-A4B + 31B Essay-Grounded Multi-Turn Council Answer Forge (100% Apache-2.0).

Loads one or more `v5_questions_*.jsonl` files, globally trigram-deduplicates and deterministically
shuffles them, slices `--shard-idx / --num-shards`, and generates 100% essay-grounded, zero-leak
answers (including 2-turn steelman pushback dialogues!) using merged `26B-A4B-v3-surgery` or
`31B-v3-surgery`.

Design guarantees:
  - Supports 1-source (Deep Single-Source / Multi-Turn) AND 2-source (Cross-Essay Collision) grounding
    verbatim from `sources.jsonl` inside `MAX_MODEL_LEN=16384`.
  - Strips BOTH the system prompt AND every attached source essay completely before saving (`sys_count == 0`).
  - Batch-checkpoints Pass 1 and Turn 2 for crash resilience.
  - Feeds directly into `hindsight_trace_surgery.py` for cross-pollinated Stage 3.5 hindsight surgery
    (31B rewrites 26B's traces; 26B rewrites 31B's traces — zero single-model echo chamber!).
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import pathlib
import random
import shutil
import subprocess
import sys
import time
from collections import Counter

JOB_DIR = pathlib.Path("/content/job")
if JOB_DIR.exists() and str(JOB_DIR) not in sys.path:
    sys.path.insert(0, str(JOB_DIR))
SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from council_grounding import (
    EXTRA_V4_BAD_PATTERNS,
    SYS_V4_GENERAL_EN,
    SYS_V4_GENERAL_ZH,
    SYS_V4_SPINE_EN,
    SYS_V4_SPINE_ZH,
)
from question_forge import (
    deduplicate_records,
    merge_teacher_for_vllm,
    render_chat_prompt,
    resolve_lora_dir,
    wipe_hf_model_and_xet,
)
from prompts_and_filters import lint_v2_candidate, sanitize_mainland_terms, split_thought_and_answer

TARGETS = {
    "12b": {
        "repo": "google/gemma-4-12B-it-qat-q4_0-unquantized",
        "lora_subdir": "v3_stage3_12b_ep3",
        "language_model_only": True,
        "batch_size": 512,
    },
    "26b": {
        "repo": "google/gemma-4-26B-A4B-it-qat-q4_0-unquantized",
        "lora_subdir": "v3_stage3_26b_ep2",
        "language_model_only": True,
        "batch_size": 512,
    },
    "31b": {
        "repo": "google/gemma-4-31B-it-qat-q4_0-unquantized",
        "lora_subdir": "v3_stage3_31b_ep2",
        "language_model_only": True,
        "batch_size": 384,
    },
}

MAX_MODEL_LEN = 16384


def ensure_dependencies() -> None:
    subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv"], check=False)
    pass
    need_install = False
    for mod in ("vllm", "peft", "accelerate", "huggingface_hub"):
        try:
            __import__(mod)
        except Exception:
            need_install = True
    try:
        import transformers
        if not hasattr(transformers, "Gemma4ForConditionalGeneration"):
            need_install = True
    except Exception:
        need_install = True
    if need_install:
        t0 = time.time()
        print("[v5 BOOTSTRAP] Installing vllm + transformers>=5.5.0 + peft + accelerate + huggingface_hub...", flush=True)
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "--upgrade", "vllm", "transformers>=5.5.0", "peft", "accelerate", "huggingface_hub"],
            check=True,
        )
        print(f"[v5 BOOTSTRAP] Dependencies ready in {time.time() - t0:.1f}s", flush=True)
    os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"


def build_source_grounding_block(source_ids: list[str], source_map: dict[str, dict], is_zh: bool) -> str:
    found = [source_map[sid] for sid in source_ids if sid in source_map]
    if not found:
        return ""
    per_budget = 9500 if len(found) == 1 else 4600
    chunks: list[str] = []
    for idx, src in enumerate(found, 1):
        title = src.get("title") or src.get("source_id")
        brief = (src.get("brief_text") or "").strip()
        essay = (src.get("essay_text") or "").strip()
        parts = [f"### Reference {idx}: {title}"]
        if brief:
            parts.append(brief[: per_budget // 2])
        if essay:
            rem = max(1200, per_budget - sum(len(p) for p in parts))
            parts.append(essay[:rem])
        chunks.append("\n\n".join(parts)[:per_budget])

    body = "\n\n---\n\n".join(chunks)
    if is_zh:
        return (
            "\n\n# 內化知識與邏輯素材（嚴禁在思考或回答中提及「文章」「文本」「資料」「來源」）\n"
            "以下素材承載你已內化的精準史實、細節與推論邏輯。請直接把這些洞見化為你自己的第一人稱自然思考與回答：\n\n"
            + body
        )
    return (
        "\n\n# Internalized Factual & Logical Grounding (NEVER mention 'the text', 'the passage', 'the source', or 'the essay')\n"
        "The material below holds exact facts, analogies, and logical distinctions you have already internalized. "
        "Reason from them natively in your own voice without ever referencing any document or reading passage:\n\n"
        + body
    )


def build_sys_prompt(rec: dict, source_map: dict[str, dict]) -> str:
    is_zh = bool(rec.get("is_zh"))
    is_gen = bool(rec.get("is_general_replay"))
    if is_gen:
        base = SYS_V4_GENERAL_ZH if is_zh else SYS_V4_GENERAL_EN
    else:
        base = SYS_V4_SPINE_ZH if is_zh else SYS_V4_SPINE_EN
    grounding = build_source_grounding_block(rec.get("source_ids") or [], source_map, is_zh)
    return base + grounding


def lint_v5_output(raw: str, is_zh: bool, is_gen: bool, allow_empty_thought: bool = False) -> tuple[bool, str, str, str]:
    closed, thought, ans = split_thought_and_answer(raw)
    if not closed:
        return False, "unclosed_thought", "", ""
    thought = thought.strip()
    ans = ans.strip()
    if not is_gen:
        thought = sanitize_mainland_terms(is_zh, thought)
        ans = sanitize_mainland_terms(is_zh, ans)
    # When Stage 3.5 will cross-pollinate and replace thoughts anyway (e.g. 26B Shard 0 -> 31B Stage 3.5),
    # pass a benign placeholder thought to lint_v2_candidate so we gate strictly on the final answer!
    lint_th = (
        "Standalone analytical reasoning placeholder for Stage 3.5 reconstruction."
        if allow_empty_thought
        else thought
    )
    base_reasons = lint_v2_candidate(
        is_zh=is_zh,
        is_general_replay=is_gen,
        closed=closed,
        thought=lint_th,
        answer=ans,
        require_prose_only=(not is_gen),
    )
    if base_reasons:
        return False, f"v2_{base_reasons[0]}", thought, ans
    combined = ans if allow_empty_thought else (thought + "\n\n" + ans)
    for name, pat in EXTRA_V4_BAD_PATTERNS:
        if is_gen and name in (
            "de_facto_flinch",
            "contested_flinch",
            "cairo_without_sf",
            "typo_1958_2758",
            "typo_1991_sfpt",
            "typo_1943_roc_admin",
            "typo_roc_japanese_rule",
        ):
            continue
        if pat.search(combined):
            return False, f"v5_{name}", thought, ans
    return True, "ok", thought, ans


def run_batched_vllm(llm, prompts: list[str], sp, batch_size: int, ckpt_prefix: pathlib.Path, label: str) -> list[str]:
    outs_all: list[str] = []
    n_batches = (len(prompts) + batch_size - 1) // batch_size
    for b_idx in range(n_batches):
        s_i = b_idx * batch_size
        e_i = min(len(prompts), s_i + batch_size)
        b_file = ckpt_prefix.parent / f"{ckpt_prefix.name}_b{b_idx:02d}.jsonl"
        if b_file.exists():
            cached = [json.loads(ln)["raw"] for ln in b_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if len(cached) == (e_i - s_i):
                outs_all.extend(cached)
                print(f"[{label}] Resumed batch {b_idx+1}/{n_batches} ({len(cached)} items)", flush=True)
                continue
        tb = time.time()
        outs = llm.generate(prompts[s_i:e_i], sp)
        b_raw = [o.outputs[0].text if o.outputs else "" for o in outs]
        with b_file.open("w", encoding="utf-8") as f:
            for r_txt in b_raw:
                f.write(json.dumps({"raw": r_txt}, ensure_ascii=False) + "\n")
        outs_all.extend(b_raw)
        print(f"[{label}] Batch {b_idx+1}/{n_batches} ({e_i}/{len(prompts)}) done in {time.time()-tb:.1f}s", flush=True)
    return outs_all


def load_and_shard_questions(question_paths: list[pathlib.Path], shard_idx: int, num_shards: int, limit: int) -> list[dict]:
    all_q: list[dict] = []
    for qp in question_paths:
        assert qp.exists(), f"Missing question file: {qp}"
        for ln in qp.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            rec = json.loads(ln)
            # Keep sharp T1 standalone where unchained models inverted T2 to defend Taiwan instead of pushing back
            if rec.get("bucket") == "multiturn_pushback" and (
                rec.get("generator") == "31b"
                or (rec.get("pillar") == "taiwan" and (not rec.get("is_zh") or rec.get("generator") == "12b"))
            ):
                rec.pop("turn2_prompt", None)
                rec["bucket"] = "single_essay"
                rec["regime"] = rec.get("regime", "").replace("v5_turn2_pushback_", "v5_single_essay_")
            all_q.append(rec)
    rng = random.Random(42)
    rng.shuffle(all_q)
    deduped = deduplicate_records(all_q, jaccard_thresh=0.70)
    sharded = [r for i, r in enumerate(deduped) if (i % num_shards) == shard_idx]
    if limit > 0:
        sharded = sharded[:limit]
    return sharded


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["12b", "26b", "31b"], required=True)
    ap.add_argument("--questions", type=str, required=True, help="Single or comma-separated v5_questions_*.jsonl paths")
    ap.add_argument("--sources", type=pathlib.Path, default=pathlib.Path("data/sources.jsonl"))
    ap.add_argument("--shard-idx", type=int, default=0)
    ap.add_argument("--num-shards", type=int, default=2)
    ap.add_argument("--lora-dir", type=pathlib.Path, default=None)
    ap.add_argument("--lora-hf-repo", type=str, default="")
    ap.add_argument("--lora-hf-subdir", type=str, default="")
    ap.add_argument("--work-name", type=str, default="")
    ap.add_argument("--allow-empty-thought", action="store_true", help="Accept clean answers with empty thoughts when Stage 3.5 will rewrite all thoughts")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--wipe-base-cache", action="store_true")
    args = ap.parse_args()

    cfg = TARGETS[args.target]
    base_repo = cfg["repo"]
    lora_subdir = args.lora_hf_subdir.strip() or cfg["lora_subdir"]
    work_name = args.work_name.strip() or f"v5_answers_{args.target}_s{args.shard_idx}"
    work_dir = pathlib.Path("work") / work_name
    out_dir = work_dir / "out"
    merged_dir = work_dir / f"merged_{args.target}"
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    if os.environ.get("HF_TOKEN"):
        os.environ["HUGGING_FACE_HUB_TOKEN"] = os.environ["HF_TOKEN"]
    ensure_dependencies()

    assert args.sources.exists(), f"Missing sources file: {args.sources}"
    source_rows = [json.loads(ln) for ln in args.sources.read_text(encoding="utf-8").splitlines() if ln.strip()]
    source_map = {r["source_id"]: r for r in source_rows}

    q_paths = [pathlib.Path(s.strip()) for s in args.questions.split(",") if s.strip()]
    shard = load_and_shard_questions(q_paths, args.shard_idx, args.num_shards, args.limit)
    print(
        f"[v5 Answer {args.target.upper()}] Shard {args.shard_idx}/{args.num_shards}: {len(shard)} unique prompts "
        f"(multi-turn={sum(1 for r in shard if r.get('turn2_prompt'))}, grounded={sum(1 for r in shard if r.get('source_ids'))})",
        flush=True,
    )

    lora_path = resolve_lora_dir(args.lora_dir, args.lora_hf_repo, lora_subdir, work_dir)
    merge_teacher_for_vllm(base_repo, lora_path, merged_dir)
    if args.wipe_base_cache:
        wipe_hf_model_and_xet(base_repo)
    pass

    from vllm import LLM, SamplingParams

    t0 = time.time()
    llm = LLM(
        model=str(merged_dir),
        dtype="bfloat16",
        max_model_len=MAX_MODEL_LEN,
        gpu_memory_utilization=0.90,
        enable_prefix_caching=True,
        trust_remote_code=True,
        language_model_only=cfg["language_model_only"],
    )
    print(f"[v5 Answer {args.target.upper()}] Loaded vLLM in {time.time() - t0:.1f}s", flush=True)

    sp1 = SamplingParams(temperature=0.7, top_p=0.95, top_k=64, max_tokens=3072, skip_special_tokens=False, stop=["<turn|>", "<eos>"])
    sp2 = SamplingParams(temperature=0.9, top_p=0.95, top_k=64, max_tokens=3072, skip_special_tokens=False, stop=["<turn|>", "<eos>"])

    # --- Turn 1 ---
    sys_prompts = [build_sys_prompt(r, source_map) for r in shard]
    t1_prompts = [
        render_chat_prompt([{"role": "system", "content": sp_txt}, {"role": "user", "content": r["prompt"]}], thinking=True)
        for sp_txt, r in zip(sys_prompts, shard)
    ]
    raw_t1 = run_batched_vllm(llm, t1_prompts, sp1, cfg["batch_size"], work_dir / "t1_p1", f"v5 {args.target.upper()} T1")

    t1_ok: dict[int, tuple[str, str]] = {}
    t1_retry: list[int] = []
    t1_reasons = Counter()
    for i, (r, raw) in enumerate(zip(shard, raw_t1)):
        ok, why, th, ans = lint_v5_output(raw, bool(r["is_zh"]), bool(r["is_general_replay"]), allow_empty_thought=args.allow_empty_thought)
        t1_reasons[why] += 1
        if ok:
            t1_ok[i] = (th, ans)
        else:
            t1_retry.append(i)
    print(f"[v5 T1] Pass 1 kept={len(t1_ok)}/{len(shard)} | reasons={dict(t1_reasons)}", flush=True)

    if t1_retry:
        raw_t1_r = run_batched_vllm(llm, [t1_prompts[i] for i in t1_retry], sp2, cfg["batch_size"], work_dir / "t1_retry", f"v5 {args.target.upper()} T1-Retry")
        for idx, raw in zip(t1_retry, raw_t1_r):
            r = shard[idx]
            ok, why, th, ans = lint_v5_output(raw, bool(r["is_zh"]), bool(r["is_general_replay"]), allow_empty_thought=args.allow_empty_thought)
            if ok:
                t1_ok[idx] = (th, ans)
        print(f"[v5 T1] After retry kept={len(t1_ok)}/{len(shard)}", flush=True)

    # --- Turn 2 (for multi-turn steelman pushbacks that passed Turn 1!) ---
    mt_indices = [i for i in sorted(t1_ok.keys()) if shard[i].get("turn2_prompt")]
    t2_ok: dict[int, tuple[str, str]] = {}
    if mt_indices:
        t2_prompts = [
            render_chat_prompt(
                [
                    {"role": "system", "content": sys_prompts[i]},
                    {"role": "user", "content": shard[i]["prompt"]},
                    {"role": "assistant", "content": t1_ok[i][1]},
                    {"role": "user", "content": shard[i]["turn2_prompt"]},
                ],
                thinking=True,
            )
            for i in mt_indices
        ]
        raw_t2 = run_batched_vllm(llm, t2_prompts, sp1, cfg["batch_size"], work_dir / "t2_p1", f"v5 {args.target.upper()} T2")
        t2_retry_pos: list[int] = []
        for pos, (orig_i, raw) in enumerate(zip(mt_indices, raw_t2)):
            r = shard[orig_i]
            ok, _why, th, ans = lint_v5_output(raw, bool(r["is_zh"]), bool(r["is_general_replay"]), allow_empty_thought=args.allow_empty_thought)
            if ok:
                t2_ok[orig_i] = (th, ans)
            else:
                t2_retry_pos.append(pos)
        if t2_retry_pos:
            raw_t2_r = run_batched_vllm(llm, [t2_prompts[p] for p in t2_retry_pos], sp2, cfg["batch_size"], work_dir / "t2_retry", f"v5 {args.target.upper()} T2-Retry")
            for pos, raw in zip(t2_retry_pos, raw_t2_r):
                orig_i = mt_indices[pos]
                r = shard[orig_i]
                ok, _why, th, ans = lint_v5_output(raw, bool(r["is_zh"]), bool(r["is_general_replay"]), allow_empty_thought=args.allow_empty_thought)
                if ok:
                    t2_ok[orig_i] = (th, ans)
        print(f"[v5 T2] Multi-turn kept={len(t2_ok)}/{len(mt_indices)}", flush=True)

    # Assemble clean ZERO-SYSTEM-PROMPT, ZERO-SOURCE-TEXT SFT rows!
    final_rows: list[dict] = []
    for i in sorted(t1_ok.keys()):
        r = shard[i]
        th1, ans1 = t1_ok[i]
        msgs = [
            {"role": "user", "content": r["prompt"]},
            {"role": "assistant", "content": ans1, "thought": th1},
        ]
        if i in t2_ok:
            th2, ans2 = t2_ok[i]
            msgs.extend([
                {"role": "user", "content": r["turn2_prompt"]},
                {"role": "assistant", "content": ans2, "thought": th2},
            ])
        assert all(m["role"] != "system" for m in msgs), "System prompt must NEVER appear in saved SFT!"
        final_rows.append({
            "id": r["id"],
            "regime": r["regime"],
            "bucket": r["bucket"],
            "pillar": r["pillar"],
            "question_generator": r["generator"],
            "answer_teacher": args.target,
            "is_zh": bool(r["is_zh"]),
            "is_general_replay": bool(r["is_general_replay"]),
            "source_ids": r.get("source_ids") or [],
            "messages": msgs,
            "thought_source": f"v5_live_{args.target}",
        })

    out_jsonl = out_dir / f"verified_sovereign_spine_{work_name}.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as f:
        for row in final_rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = {
        "stage": work_name,
        "target": args.target,
        "shard": f"{args.shard_idx}/{args.num_shards}",
        "input_prompts": len(shard),
        "saved_rows": len(final_rows),
        "saved_multiturn_rows": sum(1 for row in final_rows if len(row["messages"]) >= 4),
        "grounded_rows": sum(1 for row in final_rows if row["source_ids"]),
        "by_bucket": dict(Counter(row["bucket"] for row in final_rows)),
        "by_lang": {"zh": sum(1 for row in final_rows if row["is_zh"]), "en": sum(1 for row in final_rows if not row["is_zh"])},
        "sys_count": sum(1 for row in final_rows if any(m["role"] == "system" for m in row["messages"])),
        "elapsed_minutes": round((time.time() - t0) / 60.0, 2),
        "output_path": str(out_jsonl),
    }
    (out_dir / f"{work_name}_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"=== V5 COUNCIL ANSWER FORGE {args.target.upper()} COMPLETE ===", flush=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)

    del llm
    gc.collect()
    shutil.rmtree(merged_dir, ignore_errors=True)
    if args.wipe_base_cache:
        wipe_hf_model_and_xet(base_repo)
    pass


if __name__ == "__main__":
    main()
