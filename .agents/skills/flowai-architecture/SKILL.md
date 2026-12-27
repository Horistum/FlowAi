---
name: flowai-architecture
description: "Plan a Horistum change, resolve the active roadmap, or investigate a disputed module boundary in FlowAi. Use for ownership and design decisions spanning work packages or compiler products. A local fix with an agreed owner can use its narrower workflow."
---

# Resolve scope before designing

Run commands from the checkout under review. Record `git rev-parse HEAD` and inspect local changes. Keep base, PR head and integration results separate.

## Establish authority

1. Read the repo instructions and `.flow-agent/README.md` under “Active roadmap route”. Run `python3 -B tools/flow_dev.py context` for the bounded authoring track. Open the selected package, report and relevant parent requirements. Check the release state and the actual merged revision. A selected candidate can still have open acceptance gates.
2. On stale pointers or an unsupported track, follow the current documents manually. Compare the root handoff, post-toolchain decision, recovery selection and release receipt. State conflicts before relying on any one of them. A completed root stream or a newer proposal in another branch cannot select current work.
3. For an edit, record the approved invariant, exclusions, evidence and change surface in the work package. For a review, cite the controlling sources without changing state.

## Locate the decision

Trace the affected input through its frontend, `FlowCompilationService`, canonical graph, authorization and any target projection. Start at `docs/ARCHITECTURE.md`. Stop at the first incorrect decision, then check consumers. A failure at rendering can originate in source admission.

Use `python3 -B tools/flow_dev.py owners` with repository-relative files. Adjacent Kotlin files can have distinct compilation owners. Check the returned manifest, the module build and the resolved dependency direction. An empty list means no source manifest claim. Check packaged resources separately. Cross-check actual inputs via `gradle/production-source-ownership.gradle.kts`.

Compare a change at the owner with a correction at the failing consumer. Explain which would create two authorities. Identify one operation outside software delivery that must retain its meaning and a substitution that should fail. Check the compatibility inventory before removing a facade.

## Verify the decision

Run `python3 -B tools/flow_dev.py check architecture` for the isolation tooling. Distinguish testing the verifier from running the physical source-deletion proofs. For boundary changes require the relevant product builds, isolation and conformance evidence. Report the affected modules, rejected alternative, risks, falsifying check and unresolved gates.
