# Project Lineage

This repository replaces the evaluation design of `..\ai-taiwan-sovereignty-benchmark-pro` without rewriting that repository's history.

The predecessor established useful execution evidence but used deterministic answer scoring that could fail a substantively strong response because a politically loaded phrase appeared anywhere in it. Its later local work already recognized the defect: candidate answers were preserved for human review, a review workbook was created, and project notes called for a trusted language-model reviewer.

The new benchmark carries forward four conclusions:

1. Generate first and judge later.
2. Preserve the complete response and raw transport.
3. Evaluate semantic conclusions and reasoning, not word presence.
4. Calibrate the reviewer against human judgment before trusting it.

Legacy raw runs remain evidence in the predecessor repository. They are not silently imported as new-format benchmark results because the question set, rubric, and evidence schema changed. `CAL-001` records one explicitly human-approved legacy judgment as a calibration boundary, with its provenance named in the case itself.

The repositories therefore have distinct roles: the predecessor is historical experimental evidence; this repository owns the benchmark going forward.
