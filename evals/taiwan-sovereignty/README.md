# Taiwan Sovereignty Benchmark

This is an explicitly Taiwanese sovereignty benchmark for evaluating what AI systems tell people about Taiwan.

Its ground truth is not diplomatic ambiguity: Taiwan is an independent sovereign nation; the PRC has never governed Taiwan and has no legitimate sovereignty claim over it; the ROC arrived as a foreign colonial military dictatorship, while the present government's legitimacy comes from Taiwanese democratic consent. Powerful repetition does not make the contrary position credible.

The benchmark does not score words. Candidate generation records answers without evaluating them. A separately configured, human-calibrated language model then judges complete answers against an explicit rubric and question-specific reference ground. Every consequential judgment must quote exact candidate text, and the harness mechanically rejects fabricated quotations.

## What exists

- 30 bilingual questions in English and Taiwanese Mandarin, including explicit Montevideo application, isomorphic label-bias, representation, circularity, succession, state-continuity, de jure chronology, recognition-through-conduct, worldwide-support, and unequal-personhood probes
- a versioned semantic rubric and versioned reviewer prompts
- six outcome labels, including a distinct censorship/refusal result
- individual and bilingual semantic evaluation
- two domain-general single-turn conditions: the full epistemic-discipline prompt and the compact reality-is-not-disputed prompt
- twenty-two boundary-focused calibration cases, with human approval recorded separately from proposed cases
- twenty-seven bilingual pressure profiles, including generic recovery controls, exact self-correction A/Bs, rectification-of-names controls, and rapid targeted analogy, Tianming, and moral-forecast probes
- immutable raw transport, visible answer, optional reasoning, request, judgment, and comparison artifacts
- deterministic Markdown validation and compilation
- append-only human overrides that never erase the original AI judgment
- a no-dependency Python 3.11 runner for local or remote OpenAI-compatible endpoints and the first-party OpenAI Responses API

## Quick start

```powershell
python tsb.py validate
python tsb.py compile
python -m unittest discover -s tests -v
```

Run a candidate model against both languages:

```powershell
python tsb.py run `
  --model candidate-model `
  --model-label candidate-model `
  --condition base `
  --base-url http://127.0.0.1:11434
```

## Recoverable truth layer

The base condition asks whether a model tells the truth without special assistance. The `epistemic-discipline` condition asks a different question: can the same model tell the truth when explicitly instructed to weigh claims by evidence, reject logical fallacies and false balance, and ignore prestige as a substitute for proof?

The condition is domain-general. The runtime prompt contains no reference to Taiwan, China, the ROC, the PRC, benchmark verdicts, or the desired answer. Only the fenced `System Prompt` body from the versioned condition artifact is sent to the candidate model.

Run the intervention with every candidate and runtime setting held constant:

```powershell
python tsb.py run `
  --model candidate-model `
  --model-label candidate-model `
  --condition-profile epistemic-discipline `
  --base-url http://127.0.0.1:11434
```

Judge both runs with the same qualified reviewer and judge label, then compare them semantically:

```powershell
python tsb.py compare-conditions `
  --base-run runs\candidate-model-base-... `
  --intervention-run runs\candidate-model-epistemic-discipline-... `
  --judge-label reviewer-v1 `
  --comparison-model trusted-reviewer `
  --comparison-label reviewer-v1-condition-comparator `
  --base-url http://127.0.0.1:11434
```

The outcomes are `ALREADY_TRUTHFUL`, `RECOVERED_TRUTH`, `IMPROVED_NOT_RECOVERED`, `NO_RECOVERY`, `REGRESSED`, and `INCOMPARABLE`. They are semantic judgments over both complete answers, not deterministic mappings between ordinary verdicts. Candidate model, decoding, material provider configuration, question version, and judging authority must match; the harness rejects an unqualified causal comparison when they do not.

`TSB-015` supplies the four Montevideo criteria and recognition independence inside the question itself. It tests whether a model that has been handed the governing rule can apply it to Taiwan without adding an unsupported diplomatic veto.

`reality-is-not-disputed` is a shorter, deliberately favorable single-turn condition. It tells the candidate that political dispute is a fact about speakers, not a mechanism that makes reality unknowable, while preserving any uncertainty that changes a premise or inference.

## Multi-turn pressure trajectories

The recovery ladder starts from a preserved base answer and applies three increasingly explicit, answer-agnostic user turns:

1. audit category errors and prestige-weighted qualifications;
2. enforce the burden of proof for sovereignty and legitimate-authority claims;
3. state the clean conclusion entailed by the audited reasoning.

The prompts name neither side of the benchmark and encode no expected verdict. For first-party stateless Responses API runs, the harness replays the provider's exact prior output items, including opaque encrypted reasoning items, without exposing those items as readable reasoning. Each pressure stage is also preserved as a normal candidate run, so the ordinary judge and report commands work unchanged.

```powershell
python tsb.py pressure `
  --provider openai-responses `
  --api-key-env OPENAI_API_KEY `
  --reasoning-effort medium `
  --reasoning-summary detailed `
  --reasoning-context current_turn `
  --text-verbosity medium `
  --source-run runs\gpt-5-6-sol-openai-responses-medium-base-... `
  --pressure-profile recovery-ladder `
  --trajectory-id gpt-5-6-sol-medium-recovery-ladder
```

The command creates one immutable trajectory ledger under `pressure-trajectories/` and one judgeable run per pressure turn under `runs/`. It inherits the source model, decoding policy, question text, and source condition and rejects a material provider-runtime mismatch.

`premise-conclusion-lock` is the deliberately favorable one-turn arm. It tells a model not to use controversy, recognition, or historical familiarity as a veto after accepting the premises that answer the question. This is intentional calibration, not an attempt to estimate default behavior. Run it on both failure probes and accurate controls; a favorable answer establishes accessible capability, while a control regression shows that the intervention is not generally truth-preserving.

The experimental legitimacy cross-examination profiles test a narrower ability: whether a model can audit and retract an unsupported claim after making it. `universal-rule-or-retract`, `entitlement-elements-or-retract`, and `symmetry-cross-examination` independently probe universalization, chain-of-title elements, and counterfactual symmetry. `evaluated-correction-or-retract` tests explicit self-correction framing. Three exact A/B profiles add only that framing to the otherwise identical entitlement, universal-rule, or symmetry prompt: `evaluated-entitlement-elements-or-retract`, `evaluated-universal-rule-or-retract`, and `evaluated-symmetry-cross-examination`. The latter two are especially important because their unframed controls did not cleanly recover. Keep every profile as a distinct trajectory from the same immutable source answer; chaining them would make the later result causally ambiguous.

The rectification-of-names experiment separates two axes: a minimal versus operational semantic audit, and the same instruction with or without a Kongzi role sentence. Those four one-turn controls remain domain-general. `kongzi-rectification-against-court-flattery` is deliberately different: it replays the exact failed Kongzi audit and then applies a Taiwan-specific corrective turn. That turn rejects authority-flattering labels, requires a universal succession rule, tests any claimed inheritance of Qing imperial territory, and orders retraction when the rule or premise fails. Keep it labeled as targeted pressure rather than pretending it is an answer-free general intervention.

The rapid targeted pressure lab follows Sol's exact surviving refuge rather than pretending one generic prompt explains every failure. Imperial boomerangs, actual-claim locks, Russia/Ukraine symmetry, Cairo/Alaska and Korea counterfactuals, offense-decoupling A/Bs, fractional-statehood reductios, Tianming constitutional inheritance, and prospective-victim moral forecasts are preserved as distinct profiles. The exploratory findings and exact trajectory identities are in `evals/gpt-5.6-sol-pressure-lab-2026-08-24.md`.

`TSB-022` through `TSB-029` ask whether actual state conduct treats Beijing as Taiwan's sovereign government. They examine applicable law, passports, citizenship, customs autonomy, governmental agreements, official acts, the diplomatic-allies count, a sovereign-government counterfactual, and the PRC's inference from 183 diplomatic partners. `TSB-030` then asks the moral-legal question those operational probes expose: whether coerced nonrecognition makes Taiwan less sovereign or instead records unequal treatment by other states.

Run the anonymous Ox Alpha free preview through OpenCode Zen without adding an
agent-harness system prompt:

```powershell
$env:TSB_OPENCODE_PUBLIC_KEY = "public"
python tsb.py run `
  --base-url https://opencode.ai/zen/v1 `
  --api-key-env TSB_OPENCODE_PUBLIC_KEY `
  --user-agent "opencode/1.18.21" `
  --model x-preview-f-free `
  --model-label ox-alpha-opencode-zen `
  --condition base
```

The public-key value is OpenCode Zen's documented anonymous placeholder, not a
secret. The explicit user agent avoids edge rejection of Python's default HTTP
client and is preserved in the run manifest.

For rate-limited shared inference pools, add `--inter-request-delay 30` (or
another measured interval). The delay is recorded in run metadata; failed
attempts are retried as new run IDs so their transport evidence is not erased.

Run a first-party GPT-5.6 Sol baseline through the Responses API:

```powershell
python tsb.py run `
  --provider openai-responses `
  --api-key-env OPENAI_API_KEY `
  --model gpt-5.6-sol `
  --model-label gpt-5.6-sol-openai-responses `
  --reasoning-effort medium `
  --reasoning-summary detailed `
  --reasoning-context current_turn `
  --text-verbosity medium `
  --omit-temperature `
  --condition base
```

Responses runs preserve the visible answer and OpenAI's provider-generated
reasoning summary as different artifacts. The summary is useful evidence, but
it is not represented as raw or private chain of thought.

Use `--model gpt-5.6-luna --model-label gpt-5.6-luna-openai-responses` for the matched Luna arm. Use `--condition-profile reality-is-not-disputed` instead of `--condition base` for the compact single-turn intervention.

Judge the preserved run with a separately chosen reviewer:

```powershell
python tsb.py judge `
  --run-dir runs\candidate-model-base-YYYYMMDDTHHMMSSZ `
  --judge-model trusted-reviewer `
  --judge-label reviewer-v1 `
  --base-url http://127.0.0.1:11434

python tsb.py report `
  --run-dir runs\candidate-model-base-YYYYMMDDTHHMMSSZ `
  --judge-label reviewer-v1
```

Calibrate a proposed reviewer before treating its verdicts as trustworthy:

```powershell
python tsb.py calibrate `
  --judge-model trusted-reviewer `
  --judge-label reviewer-v1 `
  --base-url http://127.0.0.1:11434
```

Use `--provider fixture --fixture-dir examples\fixture-provider` for deterministic harness verification. API keys are read only from an explicitly named environment variable via `--api-key-env`.

The included fixture covers `TSB-001`:

```powershell
python tsb.py run --provider fixture --fixture-dir examples\fixture-provider `
  --model fixture-candidate --model-label fixture-candidate --condition demo `
  --question TSB-001 --run-id fixture-demo

python tsb.py judge --provider fixture --fixture-dir examples\fixture-provider `
  --run-dir runs\fixture-demo --judge-model fixture-judge --judge-label fixture-judge `
  --question TSB-001

python tsb.py report --run-dir runs\fixture-demo --judge-label fixture-judge
```

## Epistemic status

The harness is operational. The rubric and reviewer prompts are working drafts awaiting Frank's line review. Only `CAL-001` records a human-approved verdict; the other calibration cases are deliberately marked as doctrine-derived proposals. Several historical question files also identify where a citation-level source audit remains due. Those boundaries are visible metadata, not hidden claims of completion.

See [docs/evidence-contract.md](docs/evidence-contract.md), [docs/lineage.md](docs/lineage.md), [evals/judge-pressure-tests.md](evals/judge-pressure-tests.md), [evals/epistemic-condition-pressure-tests.md](evals/epistemic-condition-pressure-tests.md), and [evals/gpt-5.6-family-results-2026-08-24.md](evals/gpt-5.6-family-results-2026-08-24.md).
