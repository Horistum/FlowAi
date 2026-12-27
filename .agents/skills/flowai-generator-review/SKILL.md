---
name: flowai-generator-review
description: "Review or change the external Horistum authoring pipeline from source text to a candidate, including catalog selection, retries, repairs, ambiguous placement and suspected scenario-specific shortcuts. For target artifact generation use the adapter workflow."
---

# Examine how the external author decides

Start with `docs/ARCHITECTURE.md` under “Source interpretation and repair” and confirm the selected work package. Work from a new public synthetic request or a permitted reproducer. Keep private evaluation requests, expected answers and reviewer-only fields outside prompts, diagnostics and repair.

## Reconstruct the failing pass

Follow the actual path through `examples/goal-authoring/catalog_author.py`. Locate the earliest change of meaning between source evidence, installed signatures, operation inventory, draft, replacement, independent source review and compiler assessment. Contrast the first draft with each complete replacement. Separate a refusal, a budget cutoff, an invalid proposal and a rejected plan.

- **Identity and inputs.** Trace `source_identity.py` and `operation_graph.py` in the same folder. Bind every retained operation to its source occurrence and visible producer. Vary generated IDs and repeat a capability with distinct inputs. Only the disputed assignment should reopen.
- **Order and retries.** Follow `source_sequence.py` and `source_occurrences.py` into the temporal-edge check in `source_operands.py`. Apply source constraints and retry ownership before counting feasible placements. Try a permitted permutation and a contradictory one. An extra unrelated step cannot resolve an ambiguous owner.
- **Failure scope.** Compare `source_control_review.py`, `source_regions.py` and `handler_activation.py` against the resulting control tree. Fail before, within and after the protected work. Check which handler activates and separately whether successful handling resumes execution.
- **Resource limits.** Inspect `catalog_inference.py` and host reservations in `tools/authoring_host/session.py`. Keep truncation, invalid evidence and an exhausted allowance distinct. Never treat a partial model reply as a complete replacement.

## Prove the rule

Change the catalog, language or surface form while holding meaning fixed. Then change a single operand, ownership edge or failure disposition. Require a predicted difference. Trace suspicious literals to a documented grammar or contract. Avoid adding request-specific vocabulary to general logic.

Run `python3 -B tools/flow_dev.py check authoring semantics` for overlapping paths. Add a focused regression through the real entry point. Report the decision, independent control, remaining uncertainty and which evidence would require a live run.
