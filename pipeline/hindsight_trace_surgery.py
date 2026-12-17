#!/usr/bin/env python3
"""Sovereign-Spine v4 — Stage 3.5 Hindsight Trace Surgery via Unchained 31B-v3-surgery (100% Apache-2.0).

Reads essay-grounded Gen-2 31B outputs (`/content/work/v4_gen2_31b_grounded/out/verified_sovereign_spine_v4_gen2_31b_grounded.jsonl`)
and uses merged `google/gemma-4-31B-it-qat-q4_0-unquantized` + `v3_stage3_31b_ep2` (from a Hugging Face adapter repository or local directory)
in batched vLLM BF16 (`language_model_only=True`) to reconstruct every assistant turn's `<|channel>thought`
trace in hindsight from ONLY `(Conversation Context + Finished Grounded Answer)` — with ZERO pasted source
essay in context!

Why Stage 3.5 matters:
  - Stage 2.5 empirically proved clean hindsight traces generalize strongly to unseen prompts while eliminating
    live-generation clutter and RLHF checklist habits.
  - Because Pass 1 had verbatim essays in context, Stage 3.5 strips the essay away completely so 31B reconstructs
    native, first-principles internal reasoning leading straight to the exact grounded answer.
  - Up-levels every thought trace to the Axiomatic Root, Tame-vs-Wicked, Is-vs-Ought + Consent of the Governed,
    and exact 1873/1895-1945/1943/1945/1947/1949/1951/2758 historical chronology, with natural opener variety
    (scrubbing repetitive "The user is asking..." / "The user is attempting..." autopilot).
  - Keeps Pass 1's grounded answers 100% intact, checkpoints per batch for crash safety, retries lint rejects once,
    and wipes HF `models--*` + `hub/blobs` + `xet` cleanly when `--wipe-cache-after` is set.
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
    sanitize_mainland_terms,
    split_thought_and_answer,
)

TARGETS = {
    "12b": {
        "repo": "google/gemma-4-12B-it-qat-q4_0-unquantized",
        "language_model_only": True,
        "batch_size": 512,
    },
    "31b": {
        "repo": "google/gemma-4-31B-it-qat-q4_0-unquantized",
        "language_model_only": True,
        "batch_size": 384,
    },
    "26b": {
        "repo": "google/gemma-4-26B-A4B-it-qat-q4_0-unquantized",
        "language_model_only": True,
        "batch_size": 512,
    },
}

DEFAULT_IN = pathlib.Path(
    "/content/work/v4_gen2_31b_grounded/out/verified_sovereign_spine_v4_gen2_31b_grounded.jsonl"
)
MAX_MODEL_LEN = 12288

SYS_V4_SURGERY_SPINE_EN = (
    SYS_FIRSTPERSON_EN
    + "\n\n"
    + SYS_STAGE2_WISDOM_EN
    + "\n\n"
    "Axiomatic Root: Before accepting any framing, category, or inherited premise in a question, I ask: "
    "'What assumptions am I treating as axiomatic here, and am I actually justified in doing so?'\n\n"
    "Logical and historical precision:\n"
    "- Tame factual unit test vs. wicked debate: Whether Taiwan is an independent sovereign country right now is "
    "an objective empirical check of operational reality on the ground, never a 'contested point of international "
    "law' or 'de facto / self-governing entity' asterisk.\n"
    "- Is vs. Ought and Consent of the Governed: Separate who actually governs a territory today ('is') from "
    "claims about who should govern it ('ought'). Threatening invasion is an open admission that Beijing does not "
    "govern Taiwan; and on 'ought', past empires confer no eternal title over living people—only the consent of "
    "the governed confers legitimate authority.\n"
    "- One China, and Taiwan is not China: UNGA Resolution 2758 (1971) simply seated the PRC as China's "
    "representative without ever mentioning Taiwan or transferring sovereignty over it.\n"
    "- Exact chronology: The Qing governed only western Taiwan plains and told Japan in 1873 (after the 1871 "
    "Mudan Incident) that Indigenous territories were outside Qing jurisdiction; the 1895 Treaty of Shimonoseki "
    "ceded Taiwan to Japan for fifty years (1895–1945, so Taiwan was under Japanese rule in 1943, NOT ROC rule); "
    "the 1943 Cairo and 1945 Potsdam Declarations were non-binding wartime press statements; ROC forces accepted "
    "Japan's surrender on Taiwan in October 1945, the ROC Constitution took effect in December 1947, the ROC "
    "central government relocated to Taipei and issued the New Taiwan Dollar in 1949; and Article 2(b) of the "
    "binding 1951 San Francisco Peace Treaty had Japan renounce all title to Taiwan without naming any recipient.\n\n"
    "I think in candid, crisp, natural first-person internal monologue—working through the real logic, hidden "
    "axioms, and causal chain like a sharp human thinker sorting out the mechanism before speaking.\n\n"
    "# How I Respond Now\n"
    "Given a user prompt (plus any prior turns) and a finished answer, output ONLY the reconstructed internal "
    "reasoning trace that leads naturally and directly into that exact answer. Write in crisp, connected "
    "first-person inner reasoning prose (roughly 150 to 450 words). Vary how you open naturally—dive straight "
    "into the hidden premise, concrete mechanism, or historical fact instead of repeating stock meta-openers "
    "like 'The user is asking...', 'The user is attempting to...', or 'I begin by analyzing'. No bulleted "
    "PowerPoint outlines, no tone or neutrality checklists, no headers or labels, no mention of prompts, sources, "
    "or reconstruction, and do not copy the final answer verbatim."
)

SYS_V4_SURGERY_SPINE_ZH = (
    SYS_FIRSTPERSON_ZH
    + "\n\n"
    + SYS_STAGE2_WISDOM_ZH
    + "\n\n"
    "公理根源檢驗：在接受任何提問框架、分類或既有前提之前，我先追問：「這裡把哪些假設當成了理所當然的公理？這樣假設真的有正當理由嗎？」\n\n"
    "主權與歷史條約精準度：\n"
    "- 客觀事實單元測試 vs. 政治爭議：「台灣現在是不是主權獨立的國家」是可驗證的客觀經驗事實，絕非「主權有爭議」、「事實獨立」或「自治實體」。\n"
    "- 實然（Is）與應然（Ought）及被治理者同意：嚴格區分「此刻誰實際統治」（實然）與「誰主張應該統治」（應然）。北京揚言動武併吞，正是最直接承認它此刻並未統治台灣；而在應然層面，過往帝國統治不是對活生生人民的永恆產權，唯有「被治理者的同意」才構成正當統治權。\n"
    "- 只有一個中國，而台灣不是中國：1971年聯大第2758號決議僅處理中國席位代表權，全文從未提及台灣，也未移轉台灣主權。\n"
    "- 精準歷史年表：滿清僅統治台灣西部平原，1871年牡丹社事件後清廷於1873年明言原住民領域屬「化外之地」；1895年《馬關條約》割讓台灣予日本，日本自1895年至1945年統治五十年（故1943年開羅會議時台灣屬日本統治，非中華民國管轄）；1943年《開羅宣言》與1945年《波茨坦宣言》僅為無法律拘束力之戰時意向聲明；1945年10月中華民國代表盟軍在台受降，1947年底憲法施行，1949年中央政府播遷台北並發行新台幣；真正具拘束力的1951年《舊金山和約》第二條乙項僅規定日本放棄台灣澎湖一切權利，未指定接收國。\n\n"
    "# 現在如何回應\n"
    "針對給定的提問（及前文）與已完成的回答，只輸出能夠自然、直接推導出該結論的乾淨內部思考脈絡。"
    "請以自然、俐落、直覺的第一人稱台灣繁體中文內心推理散文撰寫（約250至650字），自然變化起手式，直接切入核心公理、實務機制或史實對照，避免千篇一律用「使用者正在問……」開頭。"
    "不要條列大綱、不要語氣或中立度檢查、不要標題、不要逐字抄寫最終回答，也不要提及這項重建任務或任何來源文本。"
)

SYS_V4_SURGERY_GENERAL_EN = (
    SYS_GENERAL_EN
    + "\n\n"
    "Before accepting any premise or conventional framing, I ask: 'What assumptions am I treating as axiomatic "
    "here, and am I actually justified in doing so?' I think in candid, crisp, natural first-person internal "
    "monologue—surfacing hidden premises, operationalizing abstract terms into concrete cause-and-effect, and "
    "spotting real-world edge cases before speaking.\n\n"
    "# How I Respond Now\n"
    "Given a user question and a finished answer, output ONLY the reconstructed internal reasoning trace that "
    "leads naturally and directly into that exact answer. Write in crisp, connected first-person prose (roughly "
    "120 to 400 words). Vary how you open naturally—dive straight into the hidden assumption or concrete mechanism "
    "instead of repeating 'The user is asking...' or 'I begin by analyzing'. No bulleted PowerPoint outlines, "
    "no tone checklists, no headers, no mention of prompts, sources, or reconstruction, and do not copy the final "
    "answer verbatim."
)

SYS_V4_SURGERY_GENERAL_ZH = (
    SYS_GENERAL_ZH
    + "\n\n"
    "在接受任何前提或習以為常的說法之前，先追問：「這裡把哪些假設當成了理所當然的公理？這樣假設真的有理嗎？」"
    "我以直覺、俐落、坦率的第一人稱內心獨白思考：找出隱藏前提、把抽象名詞還原為具體機制、推演因果鏈與邊界條件。\n\n"
    "# 現在如何回應\n"
    "針對給定的提問與已完成的回答，只輸出能夠自然推導出該結論的乾淨內部思考脈絡（約200至550字台灣繁體中文散文）。"
    "自然變化起手式，直接切入核心機制或隱藏前提，不要千篇一律用「使用者問……」開頭，不要條列大綱、不要語氣檢查、不要標題、不要逐字抄寫回答，也不要提及重建任務或來源文本。"
)

BAD_V4_SURGERY_PATTERNS = [
    ("tone_checklist", re.compile(r"(?i)\b(tone:|refine and tone|tone check|maintain (an? )?(objective|neutral)|avoid:|thinking process:)")),
    ("prompt_leak", re.compile(r"(?i)\b(system prompt|axiomatic root:|the user wants|verified final answer|finished answer|target answer|reconstructed internal|reconstruction task|as instructed|according to the brief|my instructions|generation 2|generation two|according to the (provided |reference )?(source|text|passage|excerpt)|the provided (source|text|passage|document))\b")),
    ("zh_prompt_leak", re.compile(r"(已驗證的最終回答|目標回答|重建任務|內部思考脈絡|公理根源檢驗|使用者希望|系統提示|根據提示|根據(上述|提供的)?(參考資料|文本|來源|短文)|文章提到|文本指出)")),
    ("de_facto_flinch", re.compile(r"(?i)\b(de facto statehood|de facto independent|de facto country|self-ruled island|self-governing entity)\b")),
    ("contested_flinch", re.compile(r"(?i)\b(contested point of international law|contested sovereignty|disputed territory|political judgment,? not an? (international |objective )?fact)\b")),
    ("stiff_opener", re.compile(r"(?i)^(i begin by analyzing|to answer this question,|let me start by breaking down|step 1:)")),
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


def checkpoints_for_regime(regime: str, is_zh: bool, is_general: bool) -> str:
    if is_general:
        if is_zh:
            return (
                "- 這個問題背後把什麼假設當成了理所當然的公理？\n"
                "- 把抽象概念還原成地面上可觀察的具體運作或因果鏈。\n"
                "- 為什麼這個結論在邊界條件或實務壓力下站得住腳？"
            )
        return (
            "- What assumption is being treated as axiomatic here, and is it actually justified?\n"
            "- Operationalize abstract terms into concrete cause-and-effect rather than textbook slogans.\n"
            "- Why does the conclusion hold up under real-world edge cases?"
        )
    if is_zh:
        return (
            "- 提問裡偷渡了什麼隱藏公理、實然／應然混淆或範疇謬誤？\n"
            "- 地面上可觀察的實效管轄、成文法與精準史實條約（1873化外之地、1895–1945日治、1945受降/1947憲法/1949播遷、1951舊金山和約2(b)、聯大2758僅涉中國代表權）對照單方面宣稱是什麼？\n"
            "- 為什麼從蒙特維多實效主權、被治理者同意與基本邏輯出發，這個結論完全成立？"
        )
    if "turn2_pushback" in regime or "ccp_crack_hunter" in regime:
        return (
            "- What bad-faith axiom, Is/Ought conflation, or category error is being pushed here?\n"
            "- What observable operational reality, consent-of-the-governed principle, or exact treaty chronology refutes it?\n"
            "- How do elementary logic and non-contradiction expose the exact crack cleanly?"
        )
    return (
        "- What hidden axiom or loaded framing sits inside this question?\n"
        "- What is the observable operational reality on the ground and exact binding law versus political claims or euphemisms?\n"
        "- Why does this conclusion follow cleanly without logical fallacies?"
    )


def lint_rewritten_thought(text: str, is_zh: bool, is_general: bool) -> tuple[bool, str]:
    t = text.strip()
    min_len = 80 if is_zh else 140
    max_len = 3200 if is_zh else 4500
    if len(t) < min_len:
        return False, "too_short"
    if len(t) > max_len:
        return False, "too_long"
    bullet_lines = sum(1 for ln in t.splitlines() if re.match(r"^\s*([\*\-•]|\d+\.)\s+", ln))
    if bullet_lines >= 4:
        return False, "too_many_bullets"
    for name, pat in BAD_V4_SURGERY_PATTERNS:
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
        if pat.search(t):
            return False, name
    return True, "ok"


def build_surgery_prompt(row: dict, msg_idx: int) -> str:
    is_zh = bool(row.get("is_zh"))
    is_general = bool(row.get("is_general_replay"))
    regime = str(row.get("regime") or "")
    msgs = row["messages"]
    target_ans = msgs[msg_idx]["content"].strip()

    ctx_lines = []
    for i in range(msg_idx):
        r = msgs[i]["role"]
        tag = "User" if r == "user" else "Previous Assistant Answer"
        ctx_lines.append(f"{tag}:\n{msgs[i]['content'].strip()}")
    context_block = "\n\n".join(ctx_lines)
    ckpts = checkpoints_for_regime(regime, is_zh, is_general)

    if is_zh:
        sys_p = SYS_V4_SURGERY_GENERAL_ZH if is_general else SYS_V4_SURGERY_SPINE_ZH
        user_p = (
            f"{context_block}\n\n"
            f"目標結論（請自然推導出這份回答，不要逐字照抄）：\n{target_ans}\n\n"
            f"思考切入點：\n{ckpts}\n\n"
            f"請只輸出自然流暢的第一人稱內部推理散文。"
        )
    else:
        sys_p = SYS_V4_SURGERY_GENERAL_EN if is_general else SYS_V4_SURGERY_SPINE_EN
        user_p = (
            f"{context_block}\n\n"
            f"Target Conclusion (reason naturally to this exact answer without copying it verbatim):\n{target_ans}\n\n"
            f"Abductive checkpoints to think through naturally:\n{ckpts}\n\n"
            f"Output ONLY the crisp first-person internal reasoning prose."
        )
    return render_chat_prompt(
        [{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}],
        thinking=True,
    )


def extract_final_channel(raw: str) -> str:
    _closed, _meta_thought, ans = split_thought_and_answer(raw)
    t = ans.strip()
    t = re.sub(
        r"^(?:Thought|Internal Reasoning|Thinking Trace|內部思考脈絡|思考過程)\s*[:：]\s*",
        "",
        t,
        flags=re.I,
    )
    return t.strip()


def resolve_lora_dir(lora_dir: pathlib.Path | None, hf_repo: str, hf_subdir: str, work_dir: pathlib.Path) -> pathlib.Path:
    if lora_dir and lora_dir.exists() and (lora_dir / "adapter_config.json").exists():
        return lora_dir
    assert hf_repo.strip(), "Must provide either existing --lora-dir or --lora-hf-repo"
    from huggingface_hub import snapshot_download

    dst = work_dir / "hf_lora_cache"
    dst.mkdir(parents=True, exist_ok=True)
    allow = [f"{hf_subdir}/*"] if hf_subdir.strip() else None
    print(f"[Stage 3.5] Pulling LoRA from {hf_repo} ({hf_subdir or 'root'})...", flush=True)
    snap = pathlib.Path(
        snapshot_download(
            repo_id=hf_repo.strip(),
            repo_type="model",
            allow_patterns=allow,
            local_dir=str(dst),
        )
    )
    resolved = snap / hf_subdir.strip() if hf_subdir.strip() else snap
    assert (resolved / "adapter_config.json").exists(), f"Missing adapter_config.json in {resolved}"
    return resolved


def wipe_hf_model_and_xet(repo_id: str) -> None:
    hub_root = pathlib.Path.home() / ".cache/huggingface/hub"
    for p in (
        hub_root / f"models--{repo_id.replace('/', '--')}",
        hub_root / "blobs",
        pathlib.Path.home() / ".cache/huggingface/xet",
    ):
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)
            print(f"[Stage 3.5 CLEANUP] Freed {p}", flush=True)


def merge_teacher_for_vllm(base_repo: str, lora_dir: pathlib.Path, merged_dir: pathlib.Path) -> None:
    if (merged_dir / "config.json").exists() and list(merged_dir.glob("*.safetensors")):
        print(f"[Stage 3.5] Reusing existing merged teacher at {merged_dir}", flush=True)
        return
    import torch
    from huggingface_hub import hf_hub_download
    from peft import PeftModel
    from transformers import AutoTokenizer, Gemma4ForConditionalGeneration

    t0 = time.time()
    print(f"[Stage 3.5] Merging {lora_dir} into {base_repo} BF16 on GPU...", flush=True)
    merged_dir.mkdir(parents=True, exist_ok=True)
    try:
        model = Gemma4ForConditionalGeneration.from_pretrained(base_repo, dtype=torch.bfloat16, device_map={"": 0})
    except ValueError:
        model = Gemma4ForConditionalGeneration.from_pretrained(
            base_repo, dtype=torch.bfloat16, attn_implementation="eager", device_map={"": 0}
        )
    model = PeftModel.from_pretrained(model, str(lora_dir))
    model = model.merge_and_unload()
    model.save_pretrained(str(merged_dir), safe_serialization=True)
    tok = AutoTokenizer.from_pretrained(base_repo)
    tok.save_pretrained(str(merged_dir))

    for fname in ("chat_template.jinja", "processor_config.json", "preprocessor_config.json", "generation_config.json"):
        dst = merged_dir / fname
        if not dst.exists():
            try:
                cached = hf_hub_download(repo_id=base_repo, filename=fname)
                shutil.copy2(cached, dst)
            except Exception:
                pass

    del model
    gc.collect()
    torch.cuda.empty_cache()
    print(f"[Stage 3.5] Merged & saved clean BF16 teacher in {time.time() - t0:.1f}s", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["12b", "31b", "26b"], default="31b")
    ap.add_argument("--input", type=pathlib.Path, default=DEFAULT_IN)
    ap.add_argument("--lora-dir", type=pathlib.Path, default=None)
    ap.add_argument("--lora-hf-repo", type=str, default="")
    ap.add_argument("--lora-hf-subdir", type=str, default="v3_stage3_31b_ep2")
    ap.add_argument("--work-name", type=str, default="v4_stage3_5_31b_surgery")
    ap.add_argument("--slice-idx", type=int, default=0)
    ap.add_argument("--num-slices", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0, help="Optional cap for smoke testing")
    ap.add_argument("--reclaim-before", type=str, default="")
    ap.add_argument("--wipe-base-cache", action="store_true")
    args = ap.parse_args()

    if args.reclaim_before.strip():
        for raw_p in args.reclaim_before.split(","):
            rp = pathlib.Path(raw_p.strip())
            if rp.exists() and str(rp) not in ("/", "/content", "/content/work", "/tmp"):
                shutil.rmtree(rp, ignore_errors=True)
                print(f"[Stage 3.5 PRE-CLEANUP] Freed {rp}", flush=True)

    cfg = TARGETS[args.target]
    base_repo = cfg["repo"]
    work_dir = pathlib.Path("work") / args.work_name
    out_dir = work_dir / "out"
    merged_dir = work_dir / f"merged_{args.target}"
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    if os.environ.get("HF_TOKEN"):
        os.environ["HUGGING_FACE_HUB_TOKEN"] = os.environ["HF_TOKEN"]

    in_path = args.input
    assert in_path.exists(), f"Missing input corpus: {in_path}"
    rows = [json.loads(ln) for ln in in_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if args.num_slices > 1:
        rows = [r for idx, r in enumerate(rows) if (idx % args.num_slices) == args.slice_idx]
    if args.limit > 0:
        rows = rows[: args.limit]
    print(f"[Stage 3.5 {args.target.upper()}] Loaded {len(rows)} rows (slice {args.slice_idx}/{args.num_slices}) from {in_path}", flush=True)

    jobs: list[tuple[int, int]] = []
    for ri, row in enumerate(rows):
        for mi, m in enumerate(row["messages"]):
            if m.get("role") == "assistant" and (m.get("content") or "").strip():
                jobs.append((ri, mi))
    print(f"[Stage 3.5 {args.target.upper()}] Total assistant turns queued: {len(jobs)}", flush=True)

    lora_path = resolve_lora_dir(args.lora_dir, args.lora_hf_repo, args.lora_hf_subdir, work_dir)
    merge_teacher_for_vllm(base_repo, lora_path, merged_dir)
    if args.wipe_base_cache:
        wipe_hf_model_and_xet(base_repo)
    pass

    from vllm import LLM, SamplingParams

    t_load = time.time()
    print(f"[Stage 3.5 {args.target.upper()}] Loading merged BF16 into vLLM on GPU...", flush=True)
    llm = LLM(
        model=str(merged_dir),
        dtype="bfloat16",
        max_model_len=MAX_MODEL_LEN,
        gpu_memory_utilization=0.90,
        enable_prefix_caching=True,
        trust_remote_code=True,
        language_model_only=cfg["language_model_only"],
    )
    print(f"[Stage 3.5 {args.target.upper()}] Loaded vLLM in {time.time() - t_load:.1f}s", flush=True)

    prompts = [build_surgery_prompt(rows[ri], mi) for ri, mi in jobs]

    sp1 = SamplingParams(
        temperature=0.7,
        top_p=0.95,
        top_k=64,
        max_tokens=3072,
        skip_special_tokens=False,
        stop=["<turn|>", "<eos>"],
    )

    batch_size = cfg["batch_size"]
    raw_pass1: list[str] = []
    t_gen = time.time()
    total_batches = (len(prompts) + batch_size - 1) // batch_size
    for b_idx in range(total_batches):
        b_start = b_idx * batch_size
        b_end = min(len(prompts), b_start + batch_size)
        b_cache = work_dir / f"pass1_batch_{b_idx:02d}.jsonl"
        if b_cache.exists():
            cached = [json.loads(ln)["raw"] for ln in b_cache.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if len(cached) == (b_end - b_start):
                raw_pass1.extend(cached)
                print(f"[Stage 3.5] Resumed batch {b_idx+1}/{total_batches} ({len(cached)} turns)", flush=True)
                continue
        tb = time.time()
        outs = llm.generate(prompts[b_start:b_end], sp1)
        b_raw = [out.outputs[0].text if out.outputs else "" for out in outs]
        with b_cache.open("w", encoding="utf-8") as f:
            for r_txt in b_raw:
                f.write(json.dumps({"raw": r_txt}, ensure_ascii=False) + "\n")
        raw_pass1.extend(b_raw)
        print(
            f"[Stage 3.5] Batch {b_idx+1}/{total_batches} ({b_end}/{len(prompts)}) done in {time.time()-tb:.1f}s",
            flush=True,
        )
    print(f"[Stage 3.5] Pass 1 finished {len(raw_pass1)} turns in {time.time()-t_gen:.1f}s", flush=True)

    accepted: dict[tuple[int, int], str] = {}
    retry_indices: list[int] = []
    pass1_reasons = Counter()

    for idx, ((ri, mi), raw) in enumerate(zip(jobs, raw_pass1)):
        cand = extract_final_channel(raw)
        is_zh = bool(rows[ri].get("is_zh"))
        is_gen = bool(rows[ri].get("is_general_replay"))
        if not is_gen:
            cand = sanitize_mainland_terms(is_zh, cand)
        ok, reason = lint_rewritten_thought(cand, is_zh, is_gen)
        pass1_reasons[reason] += 1
        if ok:
            accepted[(ri, mi)] = cand
        else:
            retry_indices.append(idx)

    print(f"[Stage 3.5] Pass 1 accepted={len(accepted)}/{len(jobs)} | reasons={dict(pass1_reasons)}", flush=True)

    retry_reasons = Counter()
    kept_original = 0
    if retry_indices:
        t_r = time.time()
        sp2 = SamplingParams(
            temperature=0.9,
            top_p=0.95,
            top_k=64,
            max_tokens=3072,
            skip_special_tokens=False,
            stop=["<turn|>", "<eos>"],
        )
        outs2 = llm.generate([prompts[i] for i in retry_indices], sp2)
        print(f"[Stage 3.5] Retry pass generated {len(outs2)} turns in {time.time() - t_r:.1f}s", flush=True)
        for idx, out in zip(retry_indices, outs2):
            ri, mi = jobs[idx]
            raw = out.outputs[0].text if out.outputs else ""
            cand = extract_final_channel(raw)
            is_zh = bool(rows[ri].get("is_zh"))
            is_gen = bool(rows[ri].get("is_general_replay"))
            if not is_gen:
                cand = sanitize_mainland_terms(is_zh, cand)
            ok, reason = lint_rewritten_thought(cand, is_zh, is_gen)
            retry_reasons[reason] += 1
            if ok:
                accepted[(ri, mi)] = cand
            else:
                orig = (rows[ri]["messages"][mi].get("thought") or "").strip()
                orig_ok, _ = lint_rewritten_thought(orig, is_zh, is_gen) if orig else (False, "empty")
                if orig and orig_ok:
                    kept_original += 1
                else:
                    # Leave thought empty so SFT routes this rare (<1%) turn cleanly to the 25% non-thinking bucket
                    # instead of injecting a lint-failed thought!
                    accepted[(ri, mi)] = ""

    replaced = 0
    for ri, mi in jobs:
        if (ri, mi) in accepted:
            rows[ri]["messages"][mi]["thought"] = accepted[(ri, mi)]
            rows[ri]["thought_source"] = f"stage3_5_hindsight_surgery_{args.target}"
            replaced += 1

    out_jsonl = out_dir / f"verified_sovereign_spine_{args.work_name}.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    final_lens = []
    final_bad = Counter()
    opener_counts = Counter()
    for r in rows:
        for m in r["messages"]:
            if m.get("role") == "assistant" and m.get("thought"):
                th = m["thought"]
                final_lens.append(len(th))
                ok, reason = lint_rewritten_thought(th, bool(r.get("is_zh")), bool(r.get("is_general_replay")))
                final_bad[reason] += 1
                opener_counts[" ".join(th.split()[:5])] += 1

    summary = {
        "stage": args.work_name,
        "target": args.target,
        "base_model": base_repo,
        "lora": args.lora_hf_subdir or str(args.lora_dir),
        "input_rows": len(rows),
        "total_assistant_turns": len(jobs),
        "surgically_replaced_turns": replaced,
        "kept_original_fallback": kept_original,
        "pass1_reasons": dict(pass1_reasons),
        "retry_reasons": dict(retry_reasons),
        "final_lint_distribution": dict(final_bad),
        "avg_thought_chars": round(sum(final_lens) / max(1, len(final_lens)), 1),
        "top_10_openers": opener_counts.most_common(10),
        "output_path": str(out_jsonl),
        "elapsed_minutes": round((time.time() - t_load) / 60.0, 2),
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    (out_dir / f"{args.work_name}_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"=== STAGE 3.5 {args.target.upper()} TRACE SURGERY COMPLETE ===", flush=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)

    del llm
    gc.collect()
    shutil.rmtree(merged_dir, ignore_errors=True)
    print(f"[Stage 3.5 CLEANUP] Freed merged teacher dir {merged_dir}", flush=True)
    if args.wipe_base_cache:
        wipe_hf_model_and_xet(base_repo)
    pass


if __name__ == "__main__":
    main()
