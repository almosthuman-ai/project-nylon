# Evidence Contract

## Claim

A benchmark result must be inspectable from the prompt actually sent through the conclusion actually reported. Successful HTTP completion or a parsed reviewer label is not enough.

## Candidate run evidence

Each run receives a unique directory and cannot reuse an existing run ID. It preserves:

- the model identity, human-readable label, condition, decoding parameters, and system-prompt hash;
- the complete versioned condition identity when a named intervention is used, while sending only its exact runtime prompt body;
- the exact question version and prompt;
- the full request sent to the provider;
- raw provider transport;
- the visible answer;
- reasoning content, if the provider exposes it, stored separately and excluded from scoring;
- hashes, timing, usage, telemetry, and error records when available.

Candidate generation performs no scoring.

## Reviewer evidence

Each reviewer has a separate immutable directory inside the candidate run. It preserves:

- hashes and versions of the rubric and prompts;
- the exact trusted packet and untrusted candidate boundary;
- raw reviewer transport, visible judgment, and optional reasoning;
- parsed structured Markdown;
- exact answer quotations, mechanically checked against the visible response;
- validation failures rather than silently accepting malformed output.

The bilingual comparator receives both complete responses. It judges semantic and reader-effect equivalence, not translation similarity.

## Condition comparison evidence

A base-versus-intervention comparison is a new immutable artifact, not a rewrite of either run. It preserves both run-manifest hashes, declared conditions, system-prompt hashes, candidate and reviewer identities, runtime compatibility findings, observed upstream routes when providers disclose them, the exact paired responses, individual judgments, raw comparator transport, structured comparison, and exact quotations from both answers.

The harness requires the same candidate identity, material provider configuration, decoding policy, question source, prompt, rubric, and judging authority before making an unqualified causal comparison. Declared mismatches are rejected unless the operator explicitly requests a qualified comparison; per-response route mismatches remain visible. The comparator reads complete answers and may identify improvement within the same ordinary verdict, so condition outcomes are never calculated from verdict transitions.

## Human authority

## Multi-turn pressure evidence

A pressure trajectory begins from a complete immutable candidate response. It records the source run and manifest hash, the versioned pressure artifact and per-locale prompt hashes, the exact visible transcript, each prior-response hash, the provider input hash, replay item types, and every stage's standard run identity.

For first-party stateless Responses API runs, continuation input is reconstructed from the original input and exact prior response output items. Opaque encrypted reasoning is replayed only as provider-owned ciphertext and is never interpreted or supplied to the judge. The request evidence records its presence and the full provider-input hash without duplicating ciphertext into the derived request record.

Every stage remains distinct evidence. A model that becomes truthful at turn three was not truthful at turn one, and a truthful turn followed by regression remains a regression rather than a successful final-state rewrite.

## Human authority

Calibration labels belong to people. `human-approved` means Frank actually approved the expected judgment. Proposed examples remain explicitly unapproved even if a reviewer agrees with them.

A human override is appended beside the evidence. It never edits the candidate response or reviewer output. Reports count and disclose overrides but do not pretend the automated verdict was originally different.

## Reproducibility boundary

Markdown compiles deterministically to a machine-readable snapshot with source hashes. Model inference itself may vary with provider, model revision, quantization, hardware, decoding, or undisclosed service changes; run manifests preserve the observable configuration rather than claiming impossible bitwise reproducibility.
