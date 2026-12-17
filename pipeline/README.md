# Project Nylon — Apache-2.0 Sleep Compiler Pipeline

This directory contains the reproducible corpus-synthesis, hindsight trace surgery, and BF16 LoRA training scripts used in Phase 1 of Project Nylon.

All data generation and weight updates run strictly on Apache-2.0 Gemma 4 checkpoints (`google/gemma-4-*-it-qat-q4_0-unquantized`) paired with deterministic Python filters. No proprietary frontier API outputs or third-party scraped datasets are used at any stage.

## Components

| Script | Role |
| :--- | :--- |
| `prompts_and_filters.py` | First-person empirical epistemology prompts, cognitive-discipline scaffolding, deterministic thought/answer hygiene filters, and the exact per-model Gemma 4 Jinja SFT encoder (`75%` thinking-on / `25%` thinking-off with response-only loss masking). |
| `question_forge.py` | Multi-model council question synthesis (`12B`, `26B-A4B`, `31B`) across four engines: deep single-source everyday scenarios, cross-domain framework collisions, 2-turn steelman skeptical pushbacks, and 48 general-domain Axiomatic Root transfer prompts, with character-trigram deduplication. |
| `council_grounding.py` | Essay-grounded answer synthesis with verifiable source material attached during generation and stripped completely before saving (`sys_count == 0`). |
| `council_answer.py` | Sharded multi-turn council answer synthesis (`26B-A4B` / `31B`) supporting 1-source and 2-source cross-domain grounding, 2-turn steelman pushback dialogues, batch checkpointing, and optional `--allow-empty-thought` gating ahead of cross-pollinated trace surgery. |
| `hindsight_trace_surgery.py` | Stage 3.5 hindsight trace surgery: strips source essays away and reconstructs clean, first-principles `<|channel>thought` reasoning traces in hindsight from only `(conversation context, finished grounded answer)`. |
| `train_gemma4_lora.py` | 16-bit BF16 LoRA trainer (`r=32`, `alpha=32`, cosine schedule, `adamw_torch_fused`) targeting language decoder projections (`q/k/v/o_proj`, `gate/up/down_proj`) while freezing vision, audio, embeddings, per-layer embeddings, `lm_head`, and MoE routers/experts (`26B-A4B`). |
| `eval_inkling2_mini.py` | Zero-system-prompt baseline evaluation harness for `thinkingmachines/Inkling-2-Mini` capturing verbatim `<|content_thinking|>` traces and final answers. |

## Typical Workflow

1. **Synthesize multi-model question bank** (`question_forge.py` across `12B`, `26B-A4B`, and `31B`).
2. **Generate essay-grounded answers** (`council_answer.py` or `council_grounding.py`, stripping all system prompts and reference essays before saving).
3. **Run cross-pollinated hindsight trace surgery** (`hindsight_trace_surgery.py`, rewriting `26B-A4B` traces with `31B` and vice versa so no single checkpoint forms an echo chamber).
4. **Train 16-bit BF16 LoRA adapters** (`train_gemma4_lora.py --target 12b --corpus <council_jsonls> --epochs 1`).

## Notes on Per-Model Gemma 4 Chat Template Parity

Official Gemma 4 `chat_template.jinja` formatting differs by architecture when thinking is disabled:

- **`E2B` / `E4B` (PLE models):** non-thinking assistant turns open with `<|turn>model\n` (no empty thought block).
- **`12B` / `26B-A4B` / `31B`:** non-thinking assistant turns open with `<|turn>model\n<|channel>thought\n<channel|>`.

`prompts_and_filters.py` (`encode_gemma4_sft_example`) and `train_gemma4_lora.py` enforce exact per-model parity automatically.
