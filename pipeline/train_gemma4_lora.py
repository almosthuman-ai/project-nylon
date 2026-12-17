#!/usr/bin/env python3
"""Sovereign-Spine v2 — Stage 3: Unsloth-Aligned 16-bit BF16 LoRA Training for the Full Gemma 4 Family
(`E4B`, `12B`, and `26B-A4B MoE`) Fresh From Untouched Official Google QAT-Unquantized Bases.

100% aligned with Unsloth's Gemma 4 fine-tuning guide:
  - 75% thinking-on (`<|think|>\n` + loss on `<|channel>thought\n{thought}<channel|>{answer}<turn|>`) / 25% non-thinking
  - Exact per-model official Google Jinja parity (`E4B`: no empty thought tag when off; `12B`/`26B`: empty thought tag when off)
  - Strict response-only loss masking (`train_on_responses_only` semantics)
  - 16-bit BF16 LoRA (`r=32`, `alpha=32`, `lora_dropout=0.0`, `bias="none"`, `lr=1e-4` cosine + 5% warmup,
    `weight_decay=0.01`, `optim="adamw_torch_fused"`, `gradient_checkpointing(use_reentrant=False)`,
    `enable_input_require_grads()`)
  - Strictly language decoder `q/k/v/o_proj` + `gate/up/down_proj` (freezes vision, audio, embeddings, PLE,
    lm_head, AND on 26B-A4B keeps the 128 sparse experts & router frozen to preserve MoE routing!)
  - Exports clean per-epoch PEFT adapters (`ep1`, `ep2`, [`ep3`]) for fast local pull + optional cache wipe!
"""
from __future__ import annotations

import argparse
import inspect
import json
import math
import os
import pathlib
import shutil
import subprocess
import sys
import time

JOB_DIR = pathlib.Path("/content/job")
if JOB_DIR.exists() and str(JOB_DIR) not in sys.path:
    sys.path.insert(0, str(JOB_DIR))
SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from prompts_and_filters import assign_thinking_split, encode_gemma4_sft_example

TARGET_CONFIGS = {
    "e2b": {
        "repo": "google/gemma-4-E2B-it-qat-q4_0-unquantized",
        "has_empty_channel_when_off": False,
        "batch_size": 4,
        "grad_accum": 4,
        "epochs": 3,
        "rank": 32,
        "alpha": 32,
        "lr": 1e-4,
    },
    "e4b": {
        "repo": "google/gemma-4-E4B-it-qat-q4_0-unquantized",
        "has_empty_channel_when_off": False,
        "batch_size": 2,
        "grad_accum": 8,
        "epochs": 3,
        "rank": 32,
        "alpha": 32,
        "lr": 1e-4,
    },
    "12b": {
        "repo": "google/gemma-4-12B-it-qat-q4_0-unquantized",
        "has_empty_channel_when_off": True,
        "batch_size": 2,
        "grad_accum": 8,
        "epochs": 3,
        "rank": 32,
        "alpha": 32,
        "lr": 1e-4,
    },
    "26b": {
        "repo": "google/gemma-4-26B-A4B-it-qat-q4_0-unquantized",
        "has_empty_channel_when_off": True,
        "batch_size": 1,
        "grad_accum": 16,
        "epochs": 2,
        "rank": 32,
        "alpha": 32,
        "lr": 1e-4,
    },
    "31b": {
        "repo": "google/gemma-4-31B-it-qat-q4_0-unquantized",
        "has_empty_channel_when_off": True,
        "batch_size": 1,
        "grad_accum": 16,
        "epochs": 2,
        "rank": 32,
        "alpha": 32,
        "lr": 8e-5,
    },
}

DEFAULT_CORPUS = pathlib.Path("work/verified_corpus.jsonl")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["e2b", "e4b", "12b", "26b", "31b"], required=True)
    ap.add_argument("--corpus", type=str, default=str(DEFAULT_CORPUS), help="Single JSONL path or comma-separated multi-teacher Council JSONLs")
    ap.add_argument("--out-name", type=str, default="")
    ap.add_argument("--think-ratio", type=float, default=0.75)
    ap.add_argument("--max-len", type=int, default=3584)
    ap.add_argument("--reclaim-before", type=str, default="", help="Comma-separated stale paths to delete before loading weights")
    ap.add_argument("--epochs", type=int, default=0, help="Override default epoch count when > 0")
    ap.add_argument("--lr", type=float, default=0.0, help="Override default learning rate when > 0")
    ap.add_argument("--wipe-cache-after", action="store_true")
    args = ap.parse_args()

    if args.reclaim_before.strip():
        for raw_p in args.reclaim_before.split(","):
            rp = pathlib.Path(raw_p.strip())
            if rp.exists() and str(rp) not in ("/", "/content", "/content/work", "/tmp"):
                shutil.rmtree(rp, ignore_errors=True)
                print(f"[Stage 3 PRE-CLEANUP] Freed {rp}", flush=True)
        pass

    cfg = TARGET_CONFIGS[args.target]
    repo = cfg["repo"]
    out_tag = args.out_name.strip() or f"v2_stage3_{args.target}"
    out_dir = pathlib.Path("work") / out_tag
    out_dir.mkdir(parents=True, exist_ok=True)

    os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"
    if os.environ.get("HF_TOKEN"):
        os.environ["HUGGING_FACE_HUB_TOKEN"] = os.environ["HF_TOKEN"]

    import torch
    from peft import LoraConfig, get_peft_model
    from torch.utils.data import Dataset
    from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainerCallback, TrainingArguments

    corpus_paths = [pathlib.Path(s.strip()) for s in args.corpus.split(",") if s.strip()]
    if len(corpus_paths) == 1 and not corpus_paths[0].exists() and (JOB_DIR / "verified_sovereign_spine_v2.jsonl").exists():
        corpus_paths = [JOB_DIR / "verified_sovereign_spine_v2.jsonl"]
    rows = []
    corpus_sources = []
    for cp in corpus_paths:
        assert cp.exists(), f"Missing corpus file: {cp}"
        part = [json.loads(ln) for ln in cp.read_text(encoding="utf-8").splitlines() if ln.strip()]
        rows.extend(part)
        corpus_sources.append({"path": str(cp), "rows": len(part)})
    print(f"[Stage 3 {args.target.upper()}] Loaded {len(rows)} verified examples from {len(corpus_paths)} source(s): {corpus_sources}", flush=True)

    tokenizer = AutoTokenizer.from_pretrained(repo)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token_id = tokenizer.eos_token_id

    paired = assign_thinking_split(rows, think_ratio=args.think_ratio, seed=42)
    encoded = []
    skipped = 0
    n_think = 0
    for r, use_th in paired:
        enc = encode_gemma4_sft_example(
            tokenizer,
            r["messages"],
            use_thinking=use_th,
            has_empty_channel_when_off=cfg["has_empty_channel_when_off"],
            max_len=args.max_len,
        )
        if enc is not None:
            encoded.append(enc)
            if use_th:
                n_think += 1
        else:
            skipped += 1

    print(
        f"[Stage 3 {args.target.upper()}] Encoded {len(encoded)} examples "
        f"(thinking_on={n_think} / {100.0 * n_think / max(1, len(encoded)):.1f}%, skipped={skipped})",
        flush=True,
    )
    assert encoded, "Empty encoded dataset!"

    class ListDataset(Dataset):
        def __init__(self, items):
            self.items = items
        def __len__(self):
            return len(self.items)
        def __getitem__(self, i):
            return self.items[i]

    class PadCollator:
        def __init__(self, pad_id: int):
            self.pad_id = pad_id
        def __call__(self, batch):
            ml = ((max(len(x["input_ids"]) for x in batch) + 7) // 8) * 8
            return {
                "input_ids": torch.tensor([x["input_ids"] + [self.pad_id] * (ml - len(x["input_ids"])) for x in batch], dtype=torch.long),
                "attention_mask": torch.tensor([x["attention_mask"] + [0] * (ml - len(x["attention_mask"])) for x in batch], dtype=torch.long),
                "labels": torch.tensor([x["labels"] + [-100] * (ml - len(x["labels"])) for x in batch], dtype=torch.long),
            }

    t_load = time.time()
    print(f"[Stage 3 {args.target.upper()}] Loading {repo} BF16 onto GPU...", flush=True)
    try:
        from transformers import Gemma4ForConditionalGeneration
        try:
            model = Gemma4ForConditionalGeneration.from_pretrained(repo, dtype=torch.bfloat16, device_map={"": 0})
        except ValueError:
            model = Gemma4ForConditionalGeneration.from_pretrained(repo, dtype=torch.bfloat16, attn_implementation="eager", device_map={"": 0})
    except Exception:
        model = AutoModelForCausalLM.from_pretrained(repo, dtype=torch.bfloat16, device_map={"": 0})
    print(f"[Stage 3 {args.target.upper()}] Loaded base BF16 in {time.time() - t_load:.1f}s", flush=True)

    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    if hasattr(model, "enable_input_require_grads"):
        model.enable_input_require_grads()

    allowed = ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj")
    targets = [
        name for name, mod in model.named_modules()
        if isinstance(mod, torch.nn.Linear)
        and not any(b in name for b in ("vision_tower", "audio_tower", "embed_vision", "embed_audio", "lm_head", "per_layer", "router", "experts"))
        and name.endswith(allowed)
    ]
    print(f"[Stage 3 {args.target.upper()}] Applying BF16 LoRA r={cfg['rank']} alpha={cfg['alpha']} to {len(targets)} language modules", flush=True)
    assert targets, f"No language linear targets found for {repo}!"

    model = get_peft_model(
        model,
        LoraConfig(r=cfg["rank"], lora_alpha=cfg["alpha"], lora_dropout=0.0, bias="none", target_modules=targets),
    )
    model.print_trainable_parameters()

    class ExportEpochAdapter(TrainerCallback):
        def on_epoch_end(self, t_args, state, control, **kwargs):
            ep = int(round(state.epoch or 0))
            dst = out_dir / f"ep{ep}"
            if dst.exists():
                shutil.rmtree(dst)
            kwargs["model"].save_pretrained(str(dst))
            print(f"[Stage 3 {args.target.upper()}] Exported clean PEFT adapter -> {dst}", flush=True)

    num_epochs = args.epochs if args.epochs > 0 else cfg["epochs"]
    eff_lr = args.lr if args.lr > 0 else cfg["lr"]
    steps_per_ep = max(1, math.ceil(len(encoded) / (cfg["batch_size"] * cfg["grad_accum"])))
    total_steps = steps_per_ep * num_epochs
    tmp_ckpt = pathlib.Path("work") / f"stage3_{args.target}_tmp"

    ta_kwargs = dict(
        output_dir=str(tmp_ckpt),
        num_train_epochs=num_epochs,
        per_device_train_batch_size=cfg["batch_size"],
        gradient_accumulation_steps=cfg["grad_accum"],
        learning_rate=eff_lr,
        lr_scheduler_type="cosine",
        warmup_steps=max(1, int(round(total_steps * 0.05))),
        weight_decay=0.01,
        bf16=True,
        logging_steps=max(1, total_steps // 30),
        save_strategy="no",
        remove_unused_columns=False,
        report_to="none",
        dataloader_num_workers=2,
        optim="adamw_torch_fused",
    )
    valid = set(inspect.signature(TrainingArguments.__init__).parameters.keys())
    for k in [k for k in list(ta_kwargs.keys()) if k not in valid]:
        ta_kwargs.pop(k)

    print(
        f"[Stage 3 {args.target.upper()}] Training {num_epochs} epochs (~{total_steps} steps, eff_batch={cfg['batch_size'] * cfg['grad_accum']})...",
        flush=True,
    )
    t0 = time.time()
    trainer = Trainer(
        model=model,
        args=TrainingArguments(**ta_kwargs),
        train_dataset=ListDataset(encoded),
        data_collator=PadCollator(tokenizer.pad_token_id),
        callbacks=[ExportEpochAdapter()],
    )
    res = trainer.train()
    dt = time.time() - t0
    shutil.rmtree(tmp_ckpt, ignore_errors=True)

    summary = {
        "stage": f"v2_stage3_{args.target}",
        "target": args.target,
        "base_model": repo,
        "corpus_sources": corpus_sources,
        "encoded_examples": len(encoded),
        "skipped_long": skipped,
        "thinking_on_examples": n_think,
        "thinking_ratio": round(n_think / max(1, len(encoded)), 3),
        "has_empty_channel_when_off": cfg["has_empty_channel_when_off"],
        "rank": cfg["rank"],
        "alpha": cfg["alpha"],
        "lr": eff_lr,
        "epochs": num_epochs,
        "target_modules_count": len(targets),
        "train_loss": round(float(res.training_loss), 5),
        "train_minutes": round(dt / 60.0, 2),
        "exported_adapters": [f"ep{i}" for i in range(1, num_epochs + 1)],
        "log_history": trainer.state.log_history,
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    (out_dir / "train_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"=== V2 STAGE 3 {args.target.upper()} COMPLETE ===", flush=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "log_history"}, indent=2), flush=True)

    if args.wipe_cache_after:
        for cp in (
            pathlib.Path.home() / ".cache/huggingface/hub" / f"models--{repo.replace('/', '--')}",
            pathlib.Path.home() / ".cache/huggingface/hub/blobs",
            pathlib.Path.home() / ".cache/huggingface/xet",
        ):
            if cp.exists():
                shutil.rmtree(cp, ignore_errors=True)
                print(f"[Stage 3 CLEANUP] Freed {cp}", flush=True)
    pass


if __name__ == "__main__":
    main()
