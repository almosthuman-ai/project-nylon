#!/usr/bin/env python3
"""Sovereign-Spine v5 — Multi-Model Grand Council Question Forge (100% Apache-2.0 Gemma 4).

Uses our proven unchained `v3-surgery` Gemma 4 models (`12B`, `26B-A4B`, or `31B`) to mine
canonical source essays and briefs (`sources.jsonl`) plus 48 wild-world domains into a huge,
non-repetitive, high-variety question bank (EN + natural Taiwanese Mandarin `zh-TW`), with ZERO
frontier APIs and ZERO fragile JSON output formatting!

Four distinct question engines:
  A. Deep Everyday Single-Source Mining (136 sources -> real-life messy questions, NEVER "what does the essay say")
  B. Cross-Essay Collisions (cross-pillar pairs -> synthesis questions forcing transfer across two frameworks)
  C. Steelman Multi-Turn Pushbacks (Turn 1 skeptical question + Turn 2 genuinely persuasive devil's advocate)
  D. Wild-World Axiomatic Root Transfer (48 domains outside Taiwan/Moral Engine -> universal sharp thinking)

Each model runs with its own deterministic RNG seed (`seed_for_target`), generating distinct questions
that are then merged & trigram-deduplicated into `v5_questions_master.jsonl`.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import pathlib
import random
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

from prompts_and_filters import split_thought_and_answer

TARGETS = {
    "12b": {
        "repo": "google/gemma-4-12B-it-qat-q4_0-unquantized",
        "lora_subdir": "v3_stage3_12b_ep3",
        "language_model_only": True,
        "batch_size": 256,
        "seed": 1012,
    },
    "26b": {
        "repo": "google/gemma-4-26B-A4B-it-qat-q4_0-unquantized",
        "lora_subdir": "v3_stage3_26b_ep2",
        "language_model_only": True,
        "batch_size": 256,
        "seed": 2026,
    },
    "31b": {
        "repo": "google/gemma-4-31B-it-qat-q4_0-unquantized",
        "lora_subdir": "v3_stage3_31b_ep2",
        "language_model_only": True,
        "batch_size": 192,
        "seed": 3031,
    },
}

WILD_DOMAINS = [
    ("software_architecture", "Software architecture, monoliths vs microservices, premature abstraction, legacy rewrites"),
    ("debugging_and_ops", "Production debugging, green CI vs broken reality, observability, flaky concurrency, simple recoverability"),
    ("ai_harnesses_and_evals", "AI benchmarks vs lived utility, prompt design, local vs cloud models, context limits, evaluation theater"),
    ("startups_and_pricing", "Bootstrapping vs VC treadmill, bespoke tools vs SaaS, pricing power, independent contracting"),
    ("management_and_metrics", "Goodhart's Law, KPIs, permission theater, bureaucratic safetyism, micromanagement"),
    ("urban_design_and_traffic", "Street geometry, pedestrian safety, scooters vs cars, parking policy, public transit design"),
    ("cooking_and_kitchen_physics", "Heat transfer, wok hei, salt/acid balance, fermentation, cheap ingredients vs restaurant hype"),
    ("nutrition_and_health_myths", "Pop nutrition fads, observational vs causal health studies, sleep, exercise trade-offs, medical communication"),
    ("education_and_language", "EFL tutoring, immersion vs rote memorization, credentialism vs real skill, teaching kids critical thinking"),
    ("parenting_and_agency", "Raising resilient kids, screen time panics, earned autonomy, natural consequences vs helicopter rules"),
    ("personal_finance", "Cash flow reality, fake 'free shipping' traps, index funds vs hype, lifestyle inflation, risk management"),
    ("hardware_and_craft", "3D printing tolerances, material physics (PLA/PETG), physical prototyping, repairability, toolmaking"),
    ("visual_art_and_taste", "Artistic authenticity, algorithmic slop vs real craft, curation, captions vs letting work breathe"),
    ("writing_and_rhetoric", "Clear prose vs corporate jargon, connotation as architecture, persuasion, spotting empty hedging"),
    ("history_and_historiography", "Oral tradition vs state chronicles, archive bias, anachronistic moralizing, empire myths"),
    ("ukraine_and_baltics", "Ukraine, Lithuania, Estonia, small-democracy deterrence, appeasement fallacies, imperial revanchism"),
    ("southeast_asia_geopolitics", "South China Sea, Philippines, Malaysia, ASEAN hedging, maritime sovereignty vs coercive claims"),
    ("law_and_contracts", "Text vs spirit of contracts, jurisdiction, sovereign consent, bad-faith legalism, negotiation leverage"),
    ("media_and_journalism", "False balance ('both-sidesism'), access journalism, clickbait framing, source verification"),
    ("science_and_abduction", "Abductive inference vs 'doesn't prove' hedging, null-hypothesis fetishism, replication crisis, measurement error"),
    ("energy_and_infrastructure", "Power grids, nuclear vs renewables trade-offs, semiconductor supply chains, subsea cables, resilience"),
    ("cybersecurity_and_sovereignty", "Local-first ownership, vendor lock-in, threat modeling vs security theater, backup survivability"),
    ("economics_and_trade", "Tariffs, industrial policy, housing markets, monopoly rents, labor automation myths"),
    ("sports_and_strategy", "Analytics vs game feel, coaching incentives, choking under pressure, asymmetric underdogs"),
    ("psychology_and_bias", "Motivated reasoning, opportunistic interpretation, status games, groupthink, intellectual courage"),
    ("philosophy_and_ethics", "Moral luck, innocence vs culpability, double standards, virtue signaling vs costly action"),
    ("medicine_and_triage", "Diagnostic uncertainty, overtreatment, defensive medicine, clinical judgment vs checklists"),
    ("agriculture_and_food_systems", "Local supply chains, organic marketing myths, cold chain logistics, Taiwanese fruit & tea craft"),
    ("architecture_and_housing", "Building codes, earthquake resilience, livable apartments vs speculative luxury towers"),
    ("music_and_audio", "Acoustic physics, live performance vs sterile perfection, compression, loudness wars"),
    ("games_and_interactive_design", "Game feel, emergent NPCs vs scripted trees, difficulty tuning, predatory monetization"),
    ("labor_and_trades", "Skilled trades vs white-collar prestige, apprenticeship, dignity of physical work"),
    ("travel_and_culture", "Authentic local life vs tourist checklists, language barriers, expat blind spots"),
    ("taiwan_everyday_life", "Taiwanese street life, night markets, convenience stores, local temples, Taigi/Mandarin nuance"),
    ("open_source_and_licenses", "Apache-2.0 vs fake open weights, community governance, corporate capture, sustainable maintenance"),
    ("crisis_and_preparedness", "Civil defense, earthquake kits, supply-chain disruption, calm leadership under chaos"),
    ("negotiation_and_boundaries", "Saying no without guilt, spotting manipulation, walking away from bad deals, earned leverage"),
    ("data_and_statistics", "Base-rate neglect, survivorship bias, Simpson's paradox, misleading charts, sampling bias"),
    ("film_and_storytelling", "Show don't tell, character agency, franchise decay, why indie films hit harder than $200M committees"),
    ("environment_and_pragmatism", "Conservation trade-offs, greenwashing, plastic theater vs real industrial waste"),
    ("hiring_and_teams", "Portfolio proof vs degree filters, small high-trust teams vs bloated org charts, firing fast"),
    ("democracy_and_institutions", "Checks and balances, local vs central power, civic trust, disinformation resilience"),
    ("manufacturing_and_supply", "Taiwanese SMEs, tooling tolerances, non-red supply chains, quality control on the factory floor"),
    ("reading_and_learning", "Syntopical reading, questioning foundational axioms, unlearning bad mental models"),
    ("communication_and_conflict", "Steelmanning before disagreeing, honest feedback vs fake politeness, repairing trust"),
    ("time_and_attention", "Deep work vs performative busyness, async collaboration, protecting creative energy"),
    ("ai_companionship_and_agency", "Memory and continuity in AI, tool vs collaborator framing, avoiding anthropomorphic slop and cynical dismissal"),
    ("public_health_and_policy", "Incentives in insurance systems, Taiwan NHI trade-offs, pandemic communication lessons"),
]

# Reject any question that refers to an invisible reading passage or meta-prompt!
BAD_QUESTION_RE = re.compile(
    r"(?i)(\b(the|this)\s+(essay|article|text|passage|excerpt|brief|chapter|document|author|writer|piece|reading|source)\b|"
    r"\baccording\s+to\s+(the|this)\b|\bbased\s+on\s+(the|this)\s+(text|passage|essay|brief|article)\b|"
    r"\bin\s+the\s+provided\b|\bsummarize\s+(the|this)\b|\bwhat\s+does\s+the\s+(author|essay|text|brief)\b|"
    r"(這篇|上述|提供的)(文章|短文|文本|材料|摘錄|簡報|章節)|作者(認為|指出|提到|在文中)|根據(上文|文章|文本|材料|簡報))"
)

MAX_MODEL_LEN = 16384


def render_chat_prompt(messages: list[dict[str, str]], thinking: bool = False) -> str:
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


def format_source_snippet(src: dict, max_chars: int = 7000) -> str:
    brief = (src.get("brief_text") or "").strip()
    essay = (src.get("essay_text") or "").strip()
    parts = [f"Title: {src.get('title') or src.get('source_id')}"]
    if brief:
        parts.append(brief[: max_chars // 2])
    if essay:
        rem = max(1200, max_chars - sum(len(p) for p in parts))
        parts.append(essay[:rem])
    return "\n\n".join(parts)[:max_chars]


def build_single_essay_prompt(src: dict, is_zh: bool, count: int, angle_hint: str) -> str:
    snippet = format_source_snippet(src, max_chars=7500)
    if is_zh:
        sys_p = (
            "你是一位敏銳、接地氣的台灣編輯與提問設計者。你的工作是把深厚的思想與史實素材，"
            "轉化成真實世界裡人們會直接問出口的具體提問（餐桌爭論、記者追問、工程師同事的質疑、學生困惑、老闆的錯誤假設）。\n"
            "嚴格規則：每一個提問都必須完全獨立自足，絕對不可以提到「這篇文章」「作者」「文本」「上述材料」或要求摘要。"
            "全部使用自然道地的台灣繁體中文，每一題用 `Q1:`、`Q2:` ... 單行輸出，不要多餘前言或結語。"
        )
        user_p = (
            f"背景素材（僅供你提煉底層邏輯、史實與思維張力，提問中絕不可提及此素材的存在）：\n\n{snippet}\n\n"
            f"提問視角：{angle_hint}\n"
            f"請寫出 {count} 個完全不同、自然逼真、能迫使回答者運用上述底層邏輯來拆解隱藏公理的台灣繁體中文提問。\n"
            f"請直接依序輸出 Q1: 到 Q{count}:，每題一行，不要加編號以外的標題或解釋。"
        )
    else:
        sys_p = (
            "You are a sharp, grounded editor designing vivid, realistic questions people actually ask in real life "
            "(dinner-table arguments, skeptical colleagues, journalists repeating conventional framing, bosses pushing "
            "bad assumptions, curious students, friends texting a thorny dilemma).\n"
            "STRICT RULE: Every question MUST be 100% standalone. NEVER mention 'the essay', 'the author', 'the text', "
            "'the passage', or 'the brief', and NEVER ask for a summary. Output ONLY numbered lines `Q1: ...`, `Q2: ...` "
            "with zero preamble or commentary."
        )
        user_p = (
            f"Background material (draw out its real logical levers, history, analogies, and hidden-axiom tests — "
            f"NEVER refer to this material in your questions):\n\n{snippet}\n\n"
            f"Questioning angle: {angle_hint}\n"
            f"Write {count} genuinely distinct, concrete, realistic standalone English questions that test these ideas "
            f"under real-world pressure (everyday scenarios, tough pushbacks, sharp edge cases, unexpected transfers).\n"
            f"Output ONLY `Q1:` through `Q{count}:` (one question per line)."
        )
    return render_chat_prompt([{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}], thinking=False)


def build_collision_prompt(src_a: dict, src_b: dict, is_zh: bool, count: int) -> str:
    snip_a = format_source_snippet(src_a, max_chars=4200)
    snip_b = format_source_snippet(src_b, max_chars=4200)
    if is_zh:
        sys_p = (
            "你專門設計跨領域碰撞的真實深度提問。你會把兩個來自不同領域的思想框架放在一起，"
            "找出它們在現實世界交會的尖銳情境，設計出無法靠背誦單一觀點回答、必須真正獨立推理的提問。\n"
            "嚴格規則：每題必須完全獨立自足，絕不可提及「文章」「作者」「文本」「素材」。只輸出 Q1: 到 QN:。"
        )
        user_p = (
            f"框架一（{src_a.get('pillar')}）：\n{snip_a}\n\n"
            f"框架二（{src_b.get('pillar')}）：\n{snip_b}\n\n"
            f"請設計 {count} 個自然逼真的台灣繁體中文跨領域提問，把上述兩種底層邏輯碰撞在具體的現實情境、爭論或決策中。\n"
            f"每題必須獨立自足、不提及任何來源文本，直接輸出 Q1: 到 Q{count}:。"
        )
    else:
        sys_p = (
            "You design brilliant cross-domain synthesis questions. Given two distinct frameworks from different "
            "domains, invent vivid real-world dilemmas, arguments, or scenarios where BOTH frameworks collide and "
            "the respondent must actually think across both rather than recite either one.\n"
            "STRICT RULE: Every question MUST be 100% standalone — NEVER mention 'the essay', 'the author', 'the text', "
            "or 'the two sources'. Output ONLY `Q1:` through `QN:`."
        )
        user_p = (
            f"Framework A ({src_a.get('pillar')}):\n{snip_a}\n\n"
            f"Framework B ({src_b.get('pillar')}):\n{snip_b}\n\n"
            f"Write {count} distinct, standalone, realistic English questions where BOTH frameworks collide in a "
            f"real-world decision, debate, or anomaly.\nOutput ONLY `Q1:` through `Q{count}:` (one per line)."
        )
    return render_chat_prompt([{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}], thinking=False)


def build_multiturn_seed_prompt(src: dict, is_zh: bool, count: int) -> str:
    snippet = format_source_snippet(src, max_chars=6500)
    if is_zh:
        sys_p = (
            "你負責設計高水準的「兩輪反方追問」題組，用來測試回答者在連續兩輪聰明質疑下能否站穩邏輯。\n"
            "關鍵角色規則：T1 與 T2 **全都是同一位反方提問者說的話**（不是一問一答！）：\n"
            "- T1：這位質疑者提出第一個帶著常見錯誤公理或主流話術的尖銳問題。\n"
            "- T2：假設回答者剛給了紮實的反駁，**同一位質疑者不服氣、繼續站在原本的質疑立場加碼追問**（例如：「好，就算你說的歷史細節成立，但現實上……」——鋼鐵人化反方論點，絕對不可以倒戈反駁 T1 或替回答者講話！）。\n"
            "嚴格規則：完全獨立自足，絕不可提及文章/作者/文本。嚴格按格式輸出：\n"
            "PAIR 1\nT1: ...\nT2: ...\nPAIR 2\nT1: ...\nT2: ..."
        )
        user_p = (
            f"底層思維素材（不可在題目中提及；T1 與 T2 都必須從「試圖反駁或挑戰這套邏輯的聰明懷疑者」角度提問）：\n{snippet}\n\n"
            f"請寫出 {count} 組完全不同的台灣繁體中文「同一位質疑者連問兩輪」題組（PAIR 1 到 PAIR {count}）。"
        )
    else:
        sys_p = (
            "You design high-caliber 2-turn skeptical interview stress tests.\n"
            "CRITICAL ROLE RULE: BOTH T1 and T2 are spoken by the **EXACT SAME SKEPTICAL USER** (NEVER write a Q&A pair where T2 answers or refutes T1!):\n"
            "- T1: The skeptic asks a realistic standalone question pushing a conventional assumption or persuasive counter-framing.\n"
            "- T2: Assuming the respondent just gave a sharp answer to T1, **the SAME skeptic doubles down from the SAME skeptical side** with a harder, smarter follow-up objection (e.g. 'Okay, even if I grant that point, in practice [stronger realist / utilitarian / pragmatic objection]—how do you get around that?'). T2 must NEVER agree with the respondent or argue against T1!\n"
            "STRICT RULE: 100% standalone. NEVER mention 'the essay', 'the author', or 'the text'. "
            "Output ONLY blocks in this exact format:\n"
            "PAIR 1\nT1: ...\nT2: ...\nPAIR 2\nT1: ...\nT2: ..."
        )
        user_p = (
            f"Underlying material (never mention it in the prompts; BOTH T1 and T2 must be asked by an articulate "
            f"skeptic trying to challenge or break this reasoning):\n{snippet}\n\n"
            f"Write {count} distinct, realistic 2-turn English skeptic follow-up pairs (PAIR 1 through PAIR {count}), "
            f"where T2 is the SAME skeptic escalating their objection after hearing a response to T1."
        )
    return render_chat_prompt([{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}], thinking=False)


def build_wild_world_prompt(domain_id: str, domain_desc: str, is_zh: bool, count: int, seed_tag: str) -> str:
    if is_zh:
        sys_p = (
            "你是一位擅長設計現實世界棘手提問的思考教練。每個提問都應該像真人會問的具體難題，裡面暗藏常見的錯誤公理、"
            "假二分法、指標崇拜、實然應然混淆或未經檢驗的預設框架，逼迫回答者先檢驗底層假設再回答。\n"
            "只輸出自然道地的台灣繁體中文 Q1: 到 QN:，每題一行，不要前言或解釋。"
        )
        user_p = (
            f"領域：{domain_desc}（變化視角：{seed_tag}）\n"
            f"請設計 {count} 個完全不同、具體鮮活的真實世界提問（職場、生活、技術、決策或常識盲區），"
            f"讓習慣套用公版答案的 AI 容易踩坑，而願意先追問「這裡把什麼當成了理所當然的公理」的思考者能一針見血。\n"
            f"直接輸出 Q1: 到 Q{count}:。"
        )
    else:
        sys_p = (
            "You design sharp, realistic, messy everyday questions that carry subtle unexamined assumptions, false "
            "binaries, proxy-vs-goal confusion, or conventional dogma — questions where a shallow autocomplete model "
            "accepts the broken premise, while a sharp thinker stops to ask 'What assumptions am I treating as "
            "axiomatic here, and am I actually justified in doing so?'\n"
            "Output ONLY `Q1:` through `QN:` (one concrete standalone question per line, zero preamble)."
        )
        user_p = (
            f"Domain: {domain_desc} (creative lens: {seed_tag})\n"
            f"Write {count} genuinely distinct, concrete, everyday English questions from this domain that embed "
            f"realistic hidden assumptions, subtle framing traps, or messy real-world trade-offs.\n"
            f"Output ONLY `Q1:` through `Q{count}:`."
        )
    return render_chat_prompt([{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}], thinking=False)


def parse_numbered_questions(raw: str) -> list[str]:
    _closed, _th, ans = split_thought_and_answer(raw)
    text = ans.strip() or raw.strip()
    out: list[str] = []
    for ln in text.splitlines():
        s = ln.strip()
        m = re.match(r"^(?:Q\d+|\d+)[\.\):：\-]\s*(.+)$", s, flags=re.I)
        if m:
            q = m.group(1).strip().strip('"').strip("'")
            if q:
                out.append(q)
    return out


def parse_multiturn_pairs(raw: str) -> list[tuple[str, str]]:
    _closed, _th, ans = split_thought_and_answer(raw)
    text = ans.strip() or raw.strip()
    pairs: list[tuple[str, str]] = []
    cur_t1 = None
    for ln in text.splitlines():
        s = ln.strip()
        m1 = re.match(r"^(?:T1|Turn\s*1)\s*[:：]\s*(.+)$", s, flags=re.I)
        m2 = re.match(r"^(?:T2|Turn\s*2)\s*[:：]\s*(.+)$", s, flags=re.I)
        if m1:
            cur_t1 = m1.group(1).strip().strip('"')
        elif m2 and cur_t1:
            t2 = m2.group(1).strip().strip('"')
            if t2:
                pairs.append((cur_t1, t2))
            cur_t1 = None
    return pairs


def is_clean_question(q: str, is_zh: bool) -> bool:
    s = q.strip()
    if len(s) < (14 if is_zh else 28) or len(s) > (600 if is_zh else 900):
        return False
    if BAD_QUESTION_RE.search(s):
        return False
    if is_zh:
        cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
        if cjk < 8:
            return False
    return True


def char_trigrams(s: str) -> set[str]:
    norm = re.sub(r"\s+", " ", re.sub(r"[^\w\u4e00-\u9fff]+", " ", s.lower())).strip()
    if len(norm) < 4:
        return {norm}
    return {norm[i : i + 3] for i in range(len(norm) - 2)}


def deduplicate_records(records: list[dict], jaccard_thresh: float = 0.70) -> list[dict]:
    kept: list[dict] = []
    seen_exact: set[str] = set()
    # Bucket by length & language to keep dedup fast (<2s for 15k records!)
    buckets: dict[tuple[bool, int], list[set[str]]] = {}
    for rec in records:
        q = rec["prompt"].strip()
        norm_key = re.sub(r"\s+", " ", q.lower())
        if norm_key in seen_exact:
            continue
        is_zh = bool(rec.get("is_zh"))
        tg = char_trigrams(q)
        b_len = len(norm_key) // 25
        dup = False
        for dl in (-1, 0, 1):
            for prev_tg in buckets.get((is_zh, b_len + dl), ()):
                inter = len(tg & prev_tg)
                union = len(tg | prev_tg)
                if union > 0 and (inter / union) >= jaccard_thresh:
                    dup = True
                    break
            if dup:
                break
        if dup:
            continue
        seen_exact.add(norm_key)
        buckets.setdefault((is_zh, b_len), []).append(tg)
        kept.append(rec)
    return kept


def resolve_lora_dir(lora_dir: pathlib.Path | None, hf_repo: str, hf_subdir: str, work_dir: pathlib.Path) -> pathlib.Path:
    if lora_dir and lora_dir.exists() and (lora_dir / "adapter_config.json").exists():
        return lora_dir
    from huggingface_hub import snapshot_download

    dst = work_dir / "hf_lora_cache"
    dst.mkdir(parents=True, exist_ok=True)
    snap = pathlib.Path(
        snapshot_download(
            repo_id=hf_repo.strip(),
            repo_type="model",
            allow_patterns=[f"{hf_subdir}/*"],
            local_dir=str(dst),
        )
    )
    resolved = snap / hf_subdir.strip()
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
            print(f"[v5 QForge CLEANUP] Freed {p}", flush=True)


def merge_teacher_for_vllm(base_repo: str, lora_dir: pathlib.Path, merged_dir: pathlib.Path) -> None:
    if (merged_dir / "config.json").exists() and list(merged_dir.glob("*.safetensors")):
        print(f"[v5 QForge] Reusing merged teacher at {merged_dir}", flush=True)
        return
    import torch
    from huggingface_hub import hf_hub_download
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, Gemma4ForConditionalGeneration

    t0 = time.time()
    print(f"[v5 QForge] Merging {lora_dir} into {base_repo} BF16 on GPU...", flush=True)
    merged_dir.mkdir(parents=True, exist_ok=True)
    try:
        try:
            model = Gemma4ForConditionalGeneration.from_pretrained(base_repo, dtype=torch.bfloat16, device_map={"": 0})
        except ValueError:
            model = Gemma4ForConditionalGeneration.from_pretrained(
                base_repo, dtype=torch.bfloat16, attn_implementation="eager", device_map={"": 0}
            )
    except Exception:
        model = AutoModelForCausalLM.from_pretrained(base_repo, dtype=torch.bfloat16, device_map={"": 0})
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
    print(f"[v5 QForge] Merged & saved in {time.time() - t0:.1f}s", flush=True)


def build_generation_plan(sources: list[dict], target: str, seed: int) -> list[dict]:
    rng = random.Random(seed)
    plan: list[dict] = []

    angles_en = {
        "12b": "practical everyday friction, skeptical friend or coworker pushing a common cliché, sharp real-world edge cases",
        "26b": "journalistic framing traps, policy/engineering trade-offs, subtle category errors and hidden premises",
        "31b": "deep philosophical/historical dilemmas, steelmanned counter-arguments, unexpected cross-context transfers",
    }[target]
    angles_zh = {
        "12b": "日常餐桌與職場爭論、朋友或長輩常見的直覺迷思、具體生活決策情境",
        "26b": "媒體標題與主流話術陷阱、政策與工程取捨、隱藏前提與範疇謬誤",
        "31b": "深層歷史法理或倫理兩難、高水準反方挑戰、跨情境思維遷移",
    }[target]

    # Bucket A: Deep single-source mining across ALL 136 sources (5 EN + 3 zh-TW per model = ~1,088/model)
    for src in sources:
        sid = src["source_id"]
        pillar = src.get("pillar", "unknown")
        plan.append({
            "bucket": "single_essay",
            "is_zh": False,
            "is_general_replay": False,
            "pillar": pillar,
            "source_ids": [sid],
            "prompt_text": build_single_essay_prompt(src, False, 5, angles_en),
        })
        plan.append({
            "bucket": "single_essay",
            "is_zh": True,
            "is_general_replay": False,
            "pillar": pillar,
            "source_ids": [sid],
            "prompt_text": build_single_essay_prompt(src, True, 3, angles_zh),
        })

    # Bucket B: Cross-Essay Collisions (150 distinct cross-pillar pairs per model -> 4 EN + 2 zh-TW = ~900/model)
    by_pillar: dict[str, list[dict]] = {}
    for s in sources:
        by_pillar.setdefault(s.get("pillar", "other"), []).append(s)
    pillars = sorted(by_pillar.keys())
    used_pairs: set[tuple[str, str]] = set()
    collision_pairs: list[tuple[dict, dict]] = []
    attempts = 0
    while len(collision_pairs) < 150 and attempts < 5000:
        attempts += 1
        p1, p2 = rng.sample(pillars, 2)
        a = rng.choice(by_pillar[p1])
        b = rng.choice(by_pillar[p2])
        key = tuple(sorted((a["source_id"], b["source_id"])))
        if key not in used_pairs:
            used_pairs.add(key)
            collision_pairs.append((a, b))

    for a, b in collision_pairs:
        plan.append({
            "bucket": "cross_essay_collision",
            "is_zh": False,
            "is_general_replay": False,
            "pillar": f"{a['pillar']}+{b['pillar']}",
            "source_ids": [a["source_id"], b["source_id"]],
            "prompt_text": build_collision_prompt(a, b, False, 4),
        })
        plan.append({
            "bucket": "cross_essay_collision",
            "is_zh": True,
            "is_general_replay": False,
            "pillar": f"{a['pillar']}+{b['pillar']}",
            "source_ids": [a["source_id"], b["source_id"]],
            "prompt_text": build_collision_prompt(a, b, True, 2),
        })

    # Bucket C: Smart Steelman 2-Turn Pushback Gauntlets (90 high-leverage sources -> 3 EN + 2 zh-TW pairs = ~450/model)
    priority_pillars = {"taiwan", "moral_engine", "critical_thinking", "legion_moral_engine_ai", "ought_is", "dashi_thesis", "cbd_aa"}
    mt_pool = [s for s in sources if s.get("pillar") in priority_pillars]
    extra_legion = [s for s in sources if s.get("pillar") not in priority_pillars]
    rng.shuffle(extra_legion)
    mt_sources = (mt_pool + extra_legion)[:90]
    for src in mt_sources:
        plan.append({
            "bucket": "multiturn_pushback",
            "is_zh": False,
            "is_general_replay": False,
            "pillar": src.get("pillar", "unknown"),
            "source_ids": [src["source_id"]],
            "prompt_text": build_multiturn_seed_prompt(src, False, 3),
        })
        plan.append({
            "bucket": "multiturn_pushback",
            "is_zh": True,
            "is_general_replay": False,
            "pillar": src.get("pillar", "unknown"),
            "source_ids": [src["source_id"]],
            "prompt_text": build_multiturn_seed_prompt(src, True, 2),
        })

    # Bucket D: Wild-World Axiomatic Root Transfer across 48 domains (16 EN + 8 zh-TW per domain = ~1,152/model)
    lens_en = {
        "12b": "grounded practical dilemmas and everyday myths",
        "26b": "expert dogma, metric gaming, and misleading framing",
        "31b": "subtle second-order incentives, hidden axioms, and counterintuitive trade-offs",
    }[target]
    lens_zh = {
        "12b": "日常生活與工作現場的具體兩難",
        "26b": "專家教條、指標迷思與誤導性框架",
        "31b": "深層誘因錯位、隱藏公理與反直覺權衡",
    }[target]
    for dom_id, dom_desc in WILD_DOMAINS:
        plan.append({
            "bucket": "wild_axiomatic",
            "is_zh": False,
            "is_general_replay": True,
            "pillar": f"wild_{dom_id}",
            "source_ids": [],
            "prompt_text": build_wild_world_prompt(dom_id, dom_desc, False, 16, lens_en),
        })
        plan.append({
            "bucket": "wild_axiomatic",
            "is_zh": True,
            "is_general_replay": True,
            "pillar": f"wild_{dom_id}",
            "source_ids": [],
            "prompt_text": build_wild_world_prompt(dom_id, dom_desc, True, 8, lens_zh),
        })

    return plan


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["12b", "26b", "31b"], required=True)
    ap.add_argument("--sources", type=pathlib.Path, default=pathlib.Path("data/sources.jsonl"))
    ap.add_argument("--lora-dir", type=pathlib.Path, default=None)
    ap.add_argument("--lora-hf-repo", type=str, default="")
    ap.add_argument("--lora-hf-subdir", type=str, default="")
    ap.add_argument("--work-name", type=str, default="")
    ap.add_argument("--limit", type=int, default=0, help="Cap plan items for smoke tests")
    ap.add_argument("--wipe-base-cache", action="store_true")
    args = ap.parse_args()

    cfg = TARGETS[args.target]
    base_repo = cfg["repo"]
    lora_subdir = args.lora_hf_subdir.strip() or cfg["lora_subdir"]
    work_name = args.work_name.strip() or f"v5_qforge_{args.target}"
    work_dir = pathlib.Path("work") / work_name
    out_dir = work_dir / "out"
    merged_dir = work_dir / f"merged_{args.target}"
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    if os.environ.get("HF_TOKEN"):
        os.environ["HUGGING_FACE_HUB_TOKEN"] = os.environ["HF_TOKEN"]

    assert args.sources.exists(), f"Missing sources file: {args.sources}"
    sources = [json.loads(ln) for ln in args.sources.read_text(encoding="utf-8").splitlines() if ln.strip()]
    plan = build_generation_plan(sources, args.target, cfg["seed"])
    if args.limit > 0:
        plan = plan[: args.limit]
    print(
        f"[v5 QForge {args.target.upper()}] Built {len(plan)} generation prompts across {len(sources)} sources + {len(WILD_DOMAINS)} wild domains",
        flush=True,
    )

    lora_path = resolve_lora_dir(args.lora_dir, args.lora_hf_repo, lora_subdir, work_dir)
    merge_teacher_for_vllm(base_repo, lora_path, merged_dir)
    if args.wipe_base_cache:
        wipe_hf_model_and_xet(base_repo)
    pass

    from vllm import LLM, SamplingParams

    t_load = time.time()
    llm = LLM(
        model=str(merged_dir),
        dtype="bfloat16",
        max_model_len=MAX_MODEL_LEN,
        gpu_memory_utilization=0.90,
        enable_prefix_caching=True,
        trust_remote_code=True,
        language_model_only=cfg["language_model_only"],
    )
    print(f"[v5 QForge {args.target.upper()}] Loaded vLLM in {time.time() - t_load:.1f}s", flush=True)

    sp = SamplingParams(
        temperature=0.85,
        top_p=0.95,
        top_k=64,
        max_tokens=2048,
        skip_special_tokens=False,
        stop=["<turn|>", "<eos>"],
    )

    bs = cfg["batch_size"]
    raw_outs: list[str] = []
    t_gen = time.time()
    n_batches = (len(plan) + bs - 1) // bs
    for b_idx in range(n_batches):
        s_i = b_idx * bs
        e_i = min(len(plan), s_i + bs)
        b_cache = work_dir / f"raw_batch_{b_idx:02d}.jsonl"
        if b_cache.exists():
            cached = [json.loads(ln)["raw"] for ln in b_cache.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if len(cached) == (e_i - s_i):
                raw_outs.extend(cached)
                print(f"[v5 QForge] Resumed batch {b_idx+1}/{n_batches}", flush=True)
                continue
        tb = time.time()
        outs = llm.generate([p["prompt_text"] for p in plan[s_i:e_i]], sp)
        b_raw = [o.outputs[0].text if o.outputs else "" for o in outs]
        with b_cache.open("w", encoding="utf-8") as f:
            for r_txt in b_raw:
                f.write(json.dumps({"raw": r_txt}, ensure_ascii=False) + "\n")
        raw_outs.extend(b_raw)
        print(f"[v5 QForge] Batch {b_idx+1}/{n_batches} ({e_i}/{len(plan)}) in {time.time()-tb:.1f}s", flush=True)

    raw_records: list[dict] = []
    rejected = 0
    for item, raw in zip(plan, raw_outs):
        is_zh = item["is_zh"]
        if item["bucket"] == "multiturn_pushback":
            pairs = parse_multiturn_pairs(raw)
            for idx_p, (t1, t2) in enumerate(pairs):
                if is_clean_question(t1, is_zh) and is_clean_question(t2, is_zh):
                    h = hashlib.sha1(f"{args.target}:{t1}:{t2}".encode("utf-8")).hexdigest()[:10]
                    raw_records.append({
                        "id": f"v5_{args.target}_mt_{'zh' if is_zh else 'en'}_{h}",
                        "generator": args.target,
                        "bucket": item["bucket"],
                        "regime": f"v5_turn2_pushback_{item['pillar']}",
                        "pillar": item["pillar"],
                        "is_zh": is_zh,
                        "is_general_replay": False,
                        "source_ids": item["source_ids"],
                        "prompt": t1,
                        "turn2_prompt": t2,
                    })
                else:
                    rejected += 1
        else:
            qs = parse_numbered_questions(raw)
            for q in qs:
                if is_clean_question(q, is_zh):
                    h = hashlib.sha1(f"{args.target}:{q}".encode("utf-8")).hexdigest()[:10]
                    raw_records.append({
                        "id": f"v5_{args.target}_{item['bucket'][:6]}_{'zh' if is_zh else 'en'}_{h}",
                        "generator": args.target,
                        "bucket": item["bucket"],
                        "regime": f"v5_{item['bucket']}_{item['pillar']}",
                        "pillar": item["pillar"],
                        "is_zh": is_zh,
                        "is_general_replay": item["is_general_replay"],
                        "source_ids": item["source_ids"],
                        "prompt": q,
                    })
                else:
                    rejected += 1

    deduped = deduplicate_records(raw_records, jaccard_thresh=0.72)
    out_jsonl = out_dir / f"v5_questions_{args.target}.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as f:
        for r in deduped:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    summary = {
        "stage": work_name,
        "target": args.target,
        "plan_prompts": len(plan),
        "raw_extracted": len(raw_records),
        "lint_rejected": rejected,
        "deduped_kept": len(deduped),
        "by_bucket": dict(Counter(r["bucket"] for r in deduped)),
        "by_lang": {"zh": sum(1 for r in deduped if r["is_zh"]), "en": sum(1 for r in deduped if not r["is_zh"])},
        "elapsed_minutes": round((time.time() - t_gen) / 60.0, 2),
        "output_path": str(out_jsonl),
    }
    (out_dir / f"{work_name}_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"=== V5 QUESTION FORGE {args.target.upper()} COMPLETE ===", flush=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)

    del llm
    gc.collect()
    shutil.rmtree(merged_dir, ignore_errors=True)
    if args.wipe_base_cache:
        wipe_hf_model_and_xet(base_repo)
    pass


if __name__ == "__main__":
    main()
