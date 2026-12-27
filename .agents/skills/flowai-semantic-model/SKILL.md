---
name: flowai-semantic-model
description: "Investigate canonical meaning, data lineage, repeated operation identity, control paths or authorization in Horistum. Use when a source or proposal appears to lose meaning before target binding, including repair and compatibility views."
---

# Trace a semantic claim

Read `docs/ARCHITECTURE.md` and the applicable versioned schema. Use the actual frontend and compatibility surface under test. Compare with `conformance/operation-regions/observations.proposal.json` and its independent requirements when checking occurrence and region semantics. Keep independent criteria out of authoring inputs.

## Preserve identity across representations

1. For each disputed field, write a short trace from authored clause and occurrence to typed input, literal or producing occurrence/output, controlling arm, availability and observable consumer. Separate order edges from data edges. An earlier operation need not produce a value for the later one.
2. In external proposals examine `examples/goal-authoring/source_identity.py` and `operation_graph.py` in that directory. Check how a replacement preserves the selector, occurrence, source evidence and disputed field set when generated IDs change. Do not equate repeated capabilities, similarly named resources or matching literal values.
3. In the compiler follow frontend lowering into `CanonicalExecutionGraph` and `CompilationAuthorization`. Compare the authorized graph with the derived view. A valid digest cannot recover a field discarded before lowering. Locate the first divergent representation and correct its owner.
4. For a branch, retry or handler, check every reachable use. Evaluate zero iterations, failure before a write, recovery versus propagation, and visibility after a merge where applicable. Require explicit evidence for a join. An implicit value from a mutually exclusive producer is unsafe.

## Try to falsify preservation

Rename generated nodes consistently and insert independent work within a permitted arm. Observable dependencies must survive. Then redirect one input to another occurrence of the same kind or move it across a control boundary. Require a concrete rejection or changed independent verdict. Preserve unresolved ambiguity.

Start with `python3 -B tools/flow_dev.py check semantics`. These checks cover source order and repair. For compiler changes exercise the affected JVM module, public artifacts and independent conformance vectors. Report the first failing edge, expected versus actual effect and the earliest diagnostic. Bound claims to the tested contract version.
