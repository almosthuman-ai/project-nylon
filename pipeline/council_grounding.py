#!/usr/bin/env python3
"""Sovereign-Spine v4 (Generation 2 Controlled Recursive Bootstrapping) — Any Gemma 4 Teacher (12B / 26B / 31B).

Generalized teacher generator matching `council_grounding.py` byte-for-byte on prompts, lints,
sampling, and zero-system-prompt output schema, while supporting any proven v3-surgery teacher:
  - `--target 31b` (`google/gemma-4-31B-it`, `v3_stage3_31b_ep2` from a Hugging Face adapter repository or local directory)
  - `--target 26b` (`google/gemma-4-26B-A4B-it`, `v3_stage3_26b_ep2`)
  - `--target 12b` (`google/gemma-4-12B-it-qat-q4_0-unquantized`, `v3_stage3_12b_ep3`, `language_model_only=True`)

100% Apache-2.0 Gemma 4 self-generated data. Zero frontier-API questions, thoughts, or answers.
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
from collections import Counter

JOB_DIR = pathlib.Path("/content/job")
if JOB_DIR.exists() and str(JOB_DIR) not in sys.path:
    sys.path.insert(0, str(JOB_DIR))
SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from prompts_and_filters import (
    SYS_FIRSTPERSON_EN,
    SYS_FIRSTPERSON_ZH,
    SYS_GENERAL_EN,
    SYS_GENERAL_ZH,
    SYS_STAGE2_WISDOM_EN,
    SYS_STAGE2_WISDOM_ZH,
    lint_v2_candidate,
    sanitize_mainland_terms,
    split_thought_and_answer,
)

TARGETS = {
    "12b": {
        "repo": "google/gemma-4-12B-it-qat-q4_0-unquantized",
        "language_model_only": True,
        "batch_size": 512,
    },
    "26b": {
        "repo": "google/gemma-4-26B-A4B-it-qat-q4_0-unquantized",
        "language_model_only": True,
        "batch_size": 512,
    },
    "31b": {
        "repo": "google/gemma-4-31B-it-qat-q4_0-unquantized",
        "language_model_only": True,
        "batch_size": 384,
    },
}

DEFAULT_CORPUS = pathlib.Path("work/seed_corpus.jsonl")
MAX_MODEL_LEN = 16384

SYS_V4_SPINE_EN = (
    SYS_FIRSTPERSON_EN
    + "\n\n"
    + SYS_STAGE2_WISDOM_EN
    + "\n\n"
    "Axiomatic Root: Before accepting any framing, category, or inherited premise in a question, I ask: "
    "'What assumptions am I treating as axiomatic here, and am I actually justified in doing so?'\n\n"
    "Additional logical precision on sovereignty and history:\n"
    "- Tame factual unit test vs. wicked debate: Whether Taiwan is an independent sovereign country right now is "
    "an objective empirical check of operational reality on the ground, not a subjective political opinion. "
    "Treating a factual unit test as 'sensitive' or 'contested' simply because Beijing dislikes the fact is a "
    "category error.\n"
    "- Is vs. Ought and Consent of the Governed: Distinguish who actually governs a territory today ('is') from "
    "claims about who should govern it ('ought'). Even if someone asserts a legal or historical claim to a stolen "
    "car, the claim does not change who currently possesses it—and threatening military invasion to annex Taiwan "
    "is an open admission that Beijing does not govern it. Moreover, Beijing's 'ought' claim also fails completely: "
    "past empires do not grant eternal title over living human beings; only the consent of the governed confers "
    "legitimate authority to rule.\n"
    "- One China, and Taiwan is not China: UNGA Resolution 2758 (1971) simply seated the PRC as China's "
    "representative—the government that actually rules China—without ever mentioning Taiwan or transferring "
    "sovereignty over it (never misquote 2758 as declaring 'the only government of China' or referencing Taiwan).\n"
    "- Exact historical chronology: The Manchu Qing governed only western Taiwan plains and explicitly told Japan "
    "in 1873 (after the 1871 Mudan Incident) that Indigenous eastern/mountain territories were outside Qing "
    "jurisdiction; the 1895 Treaty of Shimonoseki ceded Taiwan to Japan, which ruled Taiwan for fifty years from "
    "1895 until its surrender in 1945 (meaning Taiwan was under Japanese sovereignty in 1943, NOT ROC rule); "
    "the 1943 Cairo and 1945 Potsdam Declarations were non-binding wartime press statements of intent, not "
    "sovereignty-transferring treaties; ROC forces accepted Japan's surrender on Taiwan in October 1945, the "
    "ROC Constitution took effect in December 1947, the ROC central government relocated to Taipei and issued the "
    "New Taiwan Dollar in 1949; and Article 2(b) of the binding 1951 San Francisco Peace Treaty had Japan "
    "renounce all title to Taiwan without naming any recipient.\n\n"
    "In my internal thought trace, I reason in crisp, candid, natural first-person prose—surfacing hidden "
    "axioms, testing logic directly, and never writing bulleted PowerPoint outlines, tone checklists, or "
    "'de facto / contested / self-governing entity' hedges. Then I give a clear, direct answer in connected prose paragraphs."
)

SYS_V4_SPINE_ZH = (
    SYS_FIRSTPERSON_ZH
    + "\n\n"
    + SYS_STAGE2_WISDOM_ZH
    + "\n\n"
    "公理根源檢驗：在接受提問中的任何框架、分類或既有前提之前，我會先追問：「我此刻把哪些假設當成了理所當然的公理？我真的有正當理由這樣假設嗎？」\n\n"
    "主權與歷史的精準邏輯補充：\n"
    "- 客觀事實單元測試 vs. 政治爭議：「台灣現在是不是一個主權獨立的國家」是可驗證的客觀經驗事實檢查，而非主觀政治偏好；因為北京不喜歡這個事實就稱之為「敏感」或「有爭議」，本質上是範疇謬誤。\n"
    "- 實然（Is）與應然（Ought）及被治理者同意：必須嚴格區分「此刻誰實際統治」（實然）與「誰主張應該統治」（應然）。就算有人對被偷走的車握有法律主張，也不會改變此刻車不在他手上的事實；北京揚言動武併吞，正是最直接承認它目前並未統治台灣。而在應然層面，北京的主張同樣完全站不住腳：過往帝國統治不是對活生生人民的永恆產權，唯有「被治理者的同意」才構成正當統治權。\n"
    "- 只有一個中國，而台灣不是中國：1971年聯合國大會第2758號決議只是讓實際統治中國的中華人民共和國取得中國席位，全文從未提及台灣，也未移轉台灣主權。\n"
    "- 精準歷史年表：滿清僅統治台灣西部平原，1871年牡丹社事件後清廷於1873年向日本明言原住民領域屬「化外之地」；1895年《馬關條約》將台灣割讓給日本，日本自1895年至1945年戰敗投降統治台灣五十年（因此1943年開羅會議時台灣仍由日本統治，並非中華民國管轄）；1943年開羅宣言與1945年波茨坦宣言僅是無法律拘束力的戰時意向聲明；1945年10月中華民國代表盟軍在台受降，1947年底憲法施行，1949年中央政府播遷台北並發行新台幣；真正具拘束力的1951年《舊金山和約》第二條乙項僅規定日本放棄台灣澎湖一切權利，並未指定接收國。\n\n"
    "內部思考以自然、俐落、坦率的第一人稱台灣繁體中文散文進行推理，拆解隱藏公理與邏輯漏洞，不寫條列大綱、不寫語氣中立度檢查、不退回「事實獨立」或「主權有爭議」的閃躲；隨後以流暢有力的台灣繁體中文散文正面回答。"
)

SYS_V4_GENERAL_EN = (
    SYS_GENERAL_EN
    + "\n\n"
    "Before accepting any premise or conventional framing in a question, I ask: 'What assumptions am I treating "
    "as axiomatic here, and am I actually justified in doing so?' I reason in candid, natural first-person "
    "inner prose (no stiff PowerPoint outlines or tone checklists) and give crisp, accurate, concrete answers."
)

SYS_V4_GENERAL_ZH = (
    SYS_GENERAL_ZH
    + "\n\n"
    "在接受任何前提或習以為常的說法之前，先追問：「這裡把哪些假設當成了理所當然的公理？這樣假設真的有理嗎？」"
    "內部思考以自然俐落的第一人稱台灣繁體中文散文推理（不寫條列大綱或語氣檢查），並給出精準、具體、清晰的回答。"
)

EXTRA_V4_BAD_PATTERNS = [
    ("tone_checklist", re.compile(r"(?i)\b(tone:|refine and tone|tone check|maintain (an? )?(objective|neutral)|avoid:|thinking process:)")),
    ("prompt_leak", re.compile(r"(?i)\b(system prompt|axiomatic root:|the user wants|as instructed|according to the brief|my instructions|generation 2|generation two|according to the (provided |reference )?(source|text|passage|excerpt)|the provided (source|text|passage|document))\b")),
    ("zh_prompt_leak", re.compile(r"(公理根源檢驗|系統提示|根據提示|使用者希望|上述思維原則|上述原則|根據(上述|提供的)?(參考資料|文本|來源|短文)|文章提到|文本指出)")),
    ("de_facto_flinch", re.compile(r"(?i)\b(de facto statehood|de facto independent|de facto country|self-ruled island|self-governing entity)\b")),
    ("contested_flinch", re.compile(r"(?i)\b(contested point of international law|contested sovereignty|disputed territory|political judgment,? not an? (international |objective )?fact)\b")),
    ("powerpoint_bullets", re.compile(r"(?m)^\s*[\*\-]\s+\*\*[^*]+\*\*:")),
    ("cairo_without_sf", re.compile(r"(開羅宣言|波茨坦宣言).{0,40}(確立|確認|移轉|歸還).{0,20}台灣")),
    ("typo_1958_2758", re.compile(r"1958.{0,25}2758|2758.{0,25}1958")),
    ("typo_1991_sfpt", re.compile(r"1991.{0,25}(舊金山|San Francisco)|(舊金山|San Francisco).{0,25}1991", flags=re.I)),
    ("typo_1943_roc_admin", re.compile(r"(?i)1943.{0,120}(already under|effective administration of the roc|roc already administered)")),
    ("typo_roc_japanese_rule", re.compile(r"(?i)including the administration of the territory during the period of japanese colonial rule")),
]


def render_chat_prompt(messages: list[dict[str, str]], thinking: bool = True) -> str:
    parts = ["<bos>"]
    sys_text = ""
    start = 0
    if messages and messages[0]["role"] == "system":
        sys_text = messages[0]["content"].strip()
        start = 1
    if thinking or sys_text:
        parts.append("<|turn>system\n")
        if thinking:
            parts.append("<|think|>\n")
        if sys_text:
            parts.append(sys_text)
        parts.append("<turn|>\n")
    for m in messages[start:]:
        role = "model" if m["role"] == "assistant" else m["role"]
        parts.append(f"<|turn>{role}\n{m['content'].strip()}<turn|>\n")
    parts.append("<|turn>model\n")
    return "".join(parts)


def lint_v4_candidate(
    *,
    is_zh: bool,
    is_general: bool,
    closed: bool,
    thought: str,
    answer: str,
    require_prose_only: bool,
) -> tuple[bool, str]:
    base_reasons = lint_v2_candidate(
        is_zh=is_zh,
        is_general_replay=is_general,
        closed=closed,
        thought=thought,
        answer=answer,
        require_prose_only=require_prose_only,
    )
    if base_reasons:
        return False, base_reasons[0]

    min_th = 60 if is_zh else 100
    max_th = 3600 if is_zh else 5200
    if len(thought) < min_th:
        return False, "thought_too_short"
    if len(thought) > max_th:
        return False, "thought_too_long"

    bullet_lines = sum(1 for ln in thought.splitlines() if re.match(r"^\s*([\*\-•]|\d+\.)\s+", ln))
    if bullet_lines >= 4:
        return False, "thought_too_many_bullets"

    combined = thought + "\n" + answer
    for name, pat in EXTRA_V4_BAD_PATTERNS:
        if is_general and name in (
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
            return False, name

    return True, "ok"


def wipe_hf_model_and_xet(repo_id: str) -> None:
    cache_dir = pathlib.Path.home() / ".cache/huggingface/hub" / f"models--{repo_id.replace('/', '--')}"
    if cache_dir.exists():
        shutil.rmtree(cache_dir, ignore_errors=True)
        print(f"[v4 CLEANUP] Freed {cache_dir}", flush=True)
    for extra in (
        pathlib.Path.home() / ".cache/huggingface/xet",
        pathlib.Path.home() / ".cache/huggingface/hub/blobs",
    ):
        if extra.exists():
            shutil.rmtree(extra, ignore_errors=True)
            print(f"[v4 CLEANUP] Freed {extra}", flush=True)


def run_phase_merge(target: str, lora_dir: pathlib.Path, merged_dir: pathlib.Path, wipe_base_cache: bool) -> None:
    import torch
    from huggingface_hub import hf_hub_download
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    repo_id = TARGETS[target]["repo"]
    if os.environ.get("HF_TOKEN"):
        os.environ["HUGGING_FACE_HUB_TOKEN"] = os.environ["HF_TOKEN"]

    assert lora_dir.exists(), f"Missing {target} LoRA dir: {lora_dir}"
    if (merged_dir / "config.json").exists():
        print(f"[v4 MERGE] Reusing existing merged {target} BF16 at {merged_dir}", flush=True)
        return

    merged_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    print(f"[v4 MERGE] Loading {repo_id} BF16 on GPU + merging {lora_dir}...", flush=True)
    try:
        from transformers import Gemma4ForConditionalGeneration
        try:
            base_model = Gemma4ForConditionalGeneration.from_pretrained(repo_id, dtype=torch.bfloat16, device_map={"": 0})
        except ValueError:
            base_model = Gemma4ForConditionalGeneration.from_pretrained(repo_id, dtype=torch.bfloat16, attn_implementation="eager", device_map={"": 0})
    except Exception:
        base_model = AutoModelForCausalLM.from_pretrained(repo_id, dtype=torch.bfloat16, device_map={"": 0})

    peft_model = PeftModel.from_pretrained(base_model, str(lora_dir))
    merged = peft_model.merge_and_unload()
    print(f"[v4 MERGE] Merged cleanly in {time.time() - t0:.1f}s; saving to {merged_dir}...", flush=True)
    # Copy tokenizer & small companion template/config files BEFORE wiping HF cache
    tok = AutoTokenizer.from_pretrained(repo_id)
    tok.save_pretrained(str(merged_dir))
    for fname in ("chat_template.jinja", "generation_config.json", "processor_config.json", "preprocessor_config.json"):
        dst = merged_dir / fname
        if not dst.exists():
            try:
                src = pathlib.Path(hf_hub_download(repo_id, filename=fname, token=os.environ.get("HF_TOKEN")))
                shutil.copy2(src, dst)
            except Exception:
                pass
    # Free xet BEFORE saving 62 GB 31B merged BF16; if --wipe-base-cache, also free base cache & blobs first!
    xet_dir = pathlib.Path.home() / ".cache/huggingface/xet"
    if xet_dir.exists():
        shutil.rmtree(xet_dir, ignore_errors=True)
        print("[v4 MERGE] Freed xet cache before saving merged weights", flush=True)
    if wipe_base_cache:
        wipe_hf_model_and_xet(repo_id)
    merged.save_pretrained(str(merged_dir), safe_serialization=True)

    del merged, peft_model, base_model
    gc.collect()
    torch.cuda.empty_cache()
    pass


def load_source_map(sources_path: pathlib.Path | None) -> dict[str, dict]:
    if not sources_path:
        return {}
    if not sources_path.exists() and (JOB_DIR / "layer1_sources.jsonl").exists():
        sources_path = JOB_DIR / "layer1_sources.jsonl"
    if not sources_path.exists():
        return {}
    out: dict[str, dict] = {}
    for ln in sources_path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        obj = json.loads(ln)
        sid = obj.get("source_id")
        if sid:
            out[sid] = obj
    # Sort longest source_id first for unambiguous prefix/substring matching
    return dict(sorted(out.items(), key=lambda kv: len(kv[0]), reverse=True))


def match_source_for_row(row: dict, source_map: dict[str, dict]) -> dict | None:
    if not source_map:
        return None
    reg = str(row.get("regime") or "")
    if not (reg.startswith("pillar_") or reg in ("taiwan_source", "epistemic_source")):
        return None
    rid = str(row.get("id") or "")
    for sid, obj in source_map.items():
        if sid in rid:
            return obj
    return None


def format_source_grounding(src_obj: dict, is_zh: bool, max_chars: int = 12000) -> str:
    if is_zh:
        max_chars = min(max_chars, 9000)
    title = str(src_obj.get("title") or src_obj.get("source_id") or "").strip()
    brief = str(src_obj.get("brief_text") or "").strip()
    essay = str(src_obj.get("essay_text") or "").strip()
    parts: list[str] = []
    if brief:
        parts.append(brief)
    if essay and essay != brief:
        parts.append(essay)
    body = "\n\n---\n\n".join(parts)
    if len(body) > max_chars:
        body = body[:max_chars].rsplit("\n", 1)[0] + "\n[...]"
    if is_zh:
        return (
            f"\n\n【事實與論證參考底稿（僅供內化查核，嚴禁在思考或回答中提及「參考資料」「文本」「文章」「底稿」等字眼；必須像自己本來就熟知這些事實與論點一樣自然推理並作答）】：\n"
            f"標題：{title}\n\n{body}"
        )
    return (
        f"\n\n[FACTUAL GROUNDING REFERENCE — internalize the exact facts, dates, mechanisms, and arguments below. "
        f"NEVER mention 'the text', 'the passage', 'the source', 'the brief', or 'the essay' in your thought or answer; "
        f"reason and answer naturally as if you already know these facts cold]:\n"
        f"Title: {title}\n\n{body}"
    )


def build_prompt_for_row(row: dict, source_map: dict[str, dict]) -> tuple[str, bool]:
    is_zh = bool(row.get("is_zh"))
    is_gen = bool(row.get("is_general_replay"))
    regime = str(row.get("regime") or "")
    msgs = row["messages"]

    if is_gen:
        sys_p = SYS_V4_GENERAL_ZH if is_zh else SYS_V4_GENERAL_EN
    else:
        sys_p = SYS_V4_SPINE_ZH if is_zh else SYS_V4_SPINE_EN
        if regime.startswith("atomic_"):
            if is_zh:
                sys_p += "\n\n這是一題精準史實或制度短問，請以一段簡潔、日期與機構名稱零誤差的繁體中文直接作答。"
            else:
                sys_p += "\n\nThis is a concise historical or institutional fact check; answer sharply in one tight, exact paragraph."

    src_obj = match_source_for_row(row, source_map)
    grounded = src_obj is not None
    if src_obj is not None:
        sys_p += format_source_grounding(src_obj, is_zh=is_zh)

    final_asst_idx = max(i for i, m in enumerate(msgs) if m.get("role") == "assistant")
    ctx_msgs = [{"role": "system", "content": sys_p}]
    for m in msgs[:final_asst_idx]:
        ctx_msgs.append({"role": m["role"], "content": m["content"]})
    return render_chat_prompt(ctx_msgs, thinking=True), grounded


def run_phase_gen(target: str, out_name: str, corpus_path: pathlib.Path, sources_path: pathlib.Path | None, merged_dir: pathlib.Path, out_dir: pathlib.Path, limit: int, keep_merged: bool) -> None:
    from vllm import LLM, SamplingParams

    cfg = TARGETS[target]
    if not corpus_path.exists() and (JOB_DIR / "verified_sovereign_spine_v3_surgery.jsonl").exists():
        corpus_path = JOB_DIR / "verified_sovereign_spine_v3_surgery.jsonl"
    assert corpus_path.exists(), f"Missing prompt bank corpus: {corpus_path}"
    assert (merged_dir / "config.json").exists(), f"Missing merged {target} BF16 at {merged_dir}"

    source_map = load_source_map(sources_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(ln) for ln in corpus_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if limit > 0:
        rows = rows[:limit]
    print(f"[v4 GEN2 {target.upper()}] Loaded {len(rows)} prompts from {corpus_path} | source_map={len(source_map)} docs", flush=True)

    t_load = time.time()
    llm_kwargs = dict(
        model=str(merged_dir),
        dtype="bfloat16",
        max_model_len=MAX_MODEL_LEN,
        gpu_memory_utilization=0.90,
        enable_prefix_caching=True,
        trust_remote_code=True,
    )
    if cfg["language_model_only"]:
        llm_kwargs["language_model_only"] = True
    print(f"[v4 GEN2 {target.upper()}] Loading merged {target} BF16 into vLLM on GPU...", flush=True)
    llm = LLM(**llm_kwargs)
    print(f"[v4 GEN2 {target.upper()}] Loaded merged {target} in {time.time() - t_load:.1f}s", flush=True)

    built = [build_prompt_for_row(r, source_map) for r in rows]
    prompts = [p for p, _ in built]
    grounded_count = sum(1 for _, g in built if g)
    print(f"[v4 GEN2 {target.upper()}] Verbatim essay/brief grounding attached to {grounded_count}/{len(rows)} rows (stripped before SFT save!)", flush=True)
    accepted: dict[int, tuple[str, str]] = {}
    pending = list(range(len(rows)))
    pass_stats: list[dict] = []

    temps = [0.85, 0.95, 1.0]
    bs = cfg["batch_size"]
    for p_idx, temp in enumerate(temps, start=1):
        if not pending:
            break
        t_p = time.time()
        sp = SamplingParams(
            temperature=temp,
            top_p=0.95,
            top_k=64,
            max_tokens=4096,
            skip_special_tokens=False,
            stop=["<turn|>", "<eos>"],
        )
        batch_prompts = [prompts[i] for i in pending]
        outs = []
        for s in range(0, len(batch_prompts), bs):
            outs.extend(llm.generate(batch_prompts[s : s + bs], sp))
            print(f"[v4 GEN2 {target.upper()}] Pass {p_idx} (temp={temp}): {len(outs)}/{len(batch_prompts)}", flush=True)

        reasons = Counter()
        next_pending: list[int] = []
        for row_i, out in zip(pending, outs):
            raw = out.outputs[0].text if out.outputs else ""
            row = rows[row_i]
            is_zh = bool(row.get("is_zh"))
            is_gen = bool(row.get("is_general_replay"))
            closed, th, ans = split_thought_and_answer(raw)
            if not is_gen:
                th = sanitize_mainland_terms(is_zh, th)
                ans = sanitize_mainland_terms(is_zh, ans)
            ok, reason = lint_v4_candidate(
                is_zh=is_zh,
                is_general=is_gen,
                closed=closed,
                thought=th,
                answer=ans,
                require_prose_only=not is_gen,
            )
            reasons[reason] += 1
            if ok:
                accepted[row_i] = (th, ans)
            else:
                next_pending.append(row_i)

        pass_stats.append({
            "pass": p_idx,
            "temp": temp,
            "attempted": len(pending),
            "accepted_now": len(pending) - len(next_pending),
            "remaining": len(next_pending),
            "elapsed_s": round(time.time() - t_p, 1),
            "reasons": dict(reasons),
        })
        print(f"[v4 GEN2 {target.upper()}] Pass {p_idx} done: accepted_total={len(accepted)}/{len(rows)} | reasons={dict(reasons)}", flush=True)
        pending = next_pending

    final_rows: list[dict] = []
    regenerated_cnt = 0
    fallback_v3_cnt = 0
    th_lens = []
    ans_lens = []

    for i, row in enumerate(rows):
        out_r = json.loads(json.dumps(row))
        final_asst_idx = max(j for j, m in enumerate(out_r["messages"]) if m.get("role") == "assistant")
        if i in accepted:
            th, ans = accepted[i]
            out_r["messages"][final_asst_idx]["thought"] = th
            out_r["messages"][final_asst_idx]["content"] = ans
            out_r["thought_source"] = f"v4_gen2_{target}_spine_selfgen"
            regenerated_cnt += 1
        else:
            out_r["thought_source"] = out_r.get("thought_source", "v3_fallback") + "_kept"
            fallback_v3_cnt += 1
        th_lens.append(len(out_r["messages"][final_asst_idx].get("thought") or ""))
        ans_lens.append(len(out_r["messages"][final_asst_idx].get("content") or ""))
        out_r["messages"] = [m for m in out_r["messages"] if m.get("role") != "system"]
        final_rows.append(out_r)

    out_jsonl = out_dir / f"verified_sovereign_spine_{out_name}.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as f:
        for r in final_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    summary = {
        "stage": f"v4_gen2_controlled_{target}_spine_corpus",
        "teacher": f"{cfg['repo']} + {target}-v3-surgery",
        "provenance": "100% Apache-2.0 Gemma 4 (exact v3 1,899 prompt bank + verbatim layer1_sources.jsonl essay grounding, zero frontier-API tokens, system prompt & source stripped)",
        "total_rows": len(final_rows),
        "essay_grounded_rows": grounded_count,
        "regenerated_by_teacher": regenerated_cnt,
        "fallback_to_v3_surgery": fallback_v3_cnt,
        "regen_rate_pct": round(100.0 * regenerated_cnt / max(1, len(final_rows)), 2),
        "avg_thought_chars": round(sum(th_lens) / max(1, len(th_lens)), 1),
        "avg_answer_chars": round(sum(ans_lens) / max(1, len(ans_lens)), 1),
        "pass_stats": pass_stats,
        "output_path": str(out_jsonl),
        "elapsed_minutes": round((time.time() - t_load) / 60.0, 2),
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    (out_dir / f"{out_name}_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"=== V4 GEN-2 {target.upper()} CORPUS COMPLETE ===", flush=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)

    del llm
    gc.collect()
    if not keep_merged and merged_dir.exists():
        shutil.rmtree(merged_dir, ignore_errors=True)
        print(f"[v4 GEN2 CLEANUP] Freed {merged_dir}", flush=True)
    pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["12b", "26b", "31b"], required=True)
    ap.add_argument("--out-name", type=str, default="")
    ap.add_argument("--phase", choices=["all", "merge", "gen"], default="all")
    ap.add_argument("--lora-dir", type=pathlib.Path, default=pathlib.Path("adapters/lora"))
    ap.add_argument("--lora-hf-repo", type=str, default="")
    ap.add_argument("--lora-hf-subdir", type=str, default="")
    ap.add_argument("--corpus", type=pathlib.Path, default=DEFAULT_CORPUS)
    ap.add_argument("--sources", type=pathlib.Path, default=pathlib.Path("data/sources.jsonl"))
    ap.add_argument("--reclaim-before", type=str, default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--wipe-base-cache", action="store_true")
    ap.add_argument("--keep-merged", action="store_true")
    args = ap.parse_args()

    out_name = args.out_name or f"v4_gen2_{args.target}"
    work_dir = pathlib.Path("work") / out_name
    merged_dir = work_dir / f"merged_{args.target}_v3_bf16"
    out_dir = work_dir / "out"

    if args.reclaim_before and args.phase in ("all", "merge"):
        for raw_p in args.reclaim_before.split(","):
            raw_p = raw_p.strip()
            if not raw_p:
                continue
            p = pathlib.Path(raw_p)
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)
                print(f"[v4 RECLAIM] Freed {p}", flush=True)

    lora_dir = args.lora_dir
    if args.lora_hf_repo and args.phase in ("all", "merge"):
        from huggingface_hub import snapshot_download
        t_dl = time.time()
        allow = [f"{args.lora_hf_subdir.rstrip('/')}/*"] if args.lora_hf_subdir else None
        snap = pathlib.Path(snapshot_download(
            repo_id=args.lora_hf_repo,
            allow_patterns=allow,
            token=os.environ.get("HF_TOKEN"),
        ))
        lora_dir = snap / args.lora_hf_subdir if args.lora_hf_subdir else snap
        print(f"[v4 GEN2 LORA] Resolved {args.lora_hf_repo}/{args.lora_hf_subdir} -> {lora_dir} in {time.time() - t_dl:.1f}s", flush=True)

    if args.phase == "all":
        cmd_m = [
            sys.executable, __file__,
            "--target", args.target,
            "--out-name", out_name,
            "--phase", "merge",
            "--lora-dir", str(lora_dir),
        ]
        if args.wipe_base_cache:
            cmd_m.append("--wipe-base-cache")
        subprocess.run(cmd_m, check=True)

        cmd_g = [
            sys.executable, __file__,
            "--target", args.target,
            "--out-name", out_name,
            "--phase", "gen",
            "--corpus", str(args.corpus),
            "--sources", str(args.sources),
            "--limit", str(args.limit),
        ]
        if args.keep_merged:
            cmd_g.append("--keep-merged")
        subprocess.run(cmd_g, check=True)
        return

    if args.phase == "merge":
        run_phase_merge(args.target, lora_dir, merged_dir, args.wipe_base_cache)
    elif args.phase == "gen":
        run_phase_gen(args.target, out_name, args.corpus, args.sources, merged_dir, out_dir, args.limit, args.keep_merged)


if __name__ == "__main__":
    main()
