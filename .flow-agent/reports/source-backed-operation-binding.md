# Source positions and repeated work

AI-A3-S4.12 follows #291 on `8be7300c`. The external provider remains a candidate. The compiler, target permissions, evaluator, reference prompts and portfolio generator are unchanged.

## Findings on the merged revision

A protected procedure without a retry could lose its original layout during repair. A communication channel and a second required operand could move between occurrences. Two different source positions with identical wording could be rejected as one instruction. A sketch could use one policy to justify two independent retry regions. Conversely, an uncertain count led directly to refusal, including when a single source instruction specified both the operand and its policy.

## Changes

- Confirm the protected tree before argument binding. Check each local object role and its aliases by structural position. Preserve distinct source positions until association checks finish.
- When counts conflict, classify source clauses without giving the model generated positions or counts. Keep only placements consistent with complete literal operands and explicit bounds. Reject ambiguous layouts, unclaimed policies and deletions that would strand a reference or handler. A verified row expansion retains its separate row and layout checks.
- Restrict copied input choices during focused repair. Split long requests into complete clauses when their bounded phrase sets fit. Leave the existing unresolved, reference and clarification paths available.

## Verification

Run the Python suite with `python3 -m unittest discover -s tools/tests`. The new ownership, declaration and clause tests use generated and synthetic identifiers, controlled model responses and adversarial mutations. Their results demonstrate provider behavior under those responses. The PR records the actual hosted checks.

### Independent comparison

A maintainer can add one to four lines in the form `Replay-Archive: ARTIFACT_ID sha256:HEX_DIGEST` to a same-repository PR body, then apply the existing `live-authoring` label. The separate archived check verifies an unexpired live artifact from this repository and its portfolio digest. It selects every previous failure and invokes the existing evaluator with one new local model dispatch per case and no repair. Comparison requires matching public provider inputs, provider identity and model version, excluding only the dispatch ID. Only aggregate counts are printed. No source requests or expected answers are copied into provider code, logs or new artifacts.

An unavailable archive or an input mismatch is an incomplete measurement. A refusal remains a failure. The separate fresh sample cannot replace a historical result. No live acceptance or architecture milestone is closed by this change.
