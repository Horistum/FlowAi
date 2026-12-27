---
name: flowai-evaluation
description: "Assess Horistum authoring measurements, CI evidence, replay coverage and promotion claims. Use to compare revisions or interpret failed, incomplete or contradictory results. Keep independent criteria isolated from provider development."
---

# Compare authoring evidence

Read `docs/GOAL_AUTHORING_GROUNDING.md` under “Evidence and promotion” and the selected work package. Record both revisions and identify the claim being evaluated. Keep compiler correctness, provider fidelity, native rendering and live behavior separate.

## Establish the denominator first

1. Obtain the expected cohort identities from the selected registry and the workflow for that revision. Check the registry route in `tools/authoring_replays.py`. A PR body or a convenient subset cannot remove required coverage.
2. Keep the requested sample, input identity, model, compiler, tool access, budget and repetition count fixed across a pair. Check the evidence producer and aggregation code in `tools/compare_authoring_providers.py`. Separate genuine matched comparisons from unmatched or invalid runs. Record what changed when two revisions cannot be compared.
3. Reconcile planned, available, dispatched, completed, reviewed and passing trials. Report missing archives, interrupted calls, refusals and invalid receipts separately. A measured miss belongs in the denominator. An unavailable comparison remains unresolved.
4. Give gains and losses by matched trial alongside totals. Report consistency across formulations. Faster rejection or omitted work cannot establish an efficiency gain. Compare time and token usage for equivalent work and disclose missing counters.

## Keep the evidence boundary intact

Use aggregate evidence for development. Do not copy sealed inputs or held-out criteria, reconstruct private tasks from diagnostics, or tune generation to a known answer. Reproduce suspected causes with a fresh synthetic catalog and independent assertions. Confirm that expectations cannot reach provider calls or repairs.

Run `python3 -B tools/flow_dev.py check evaluation` for offline evaluator regressions. Simulated responses can test accounting and isolation. They do not measure real model quality. Do not trigger paid inference, release actions or workflow dispatch as part of this review.

Conclude separately on coverage and measured quality, citing the relevant run or report. Name any unresolved independent render or runtime gate. Do not change roadmap or release state from a local comparison.
