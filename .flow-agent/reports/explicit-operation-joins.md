# AI-A3-S4.13 · Explicit joins of operation outputs

The [source language review](source-language-boundaries.md) records the
follow-up changes to request interpretation and explicit kit selection.

## Entry evidence

The tree merged by [PR #300](https://github.com/Horistum/FlowAi/pull/300)
at `a39ab851` matches the measured candidate `2fd73341`.
[Run 51908751127](https://github.com/Horistum/FlowAi/actions/runs/51908751127)
passed the public suite (32/32), replay coverage and independent quality.
The candidate passed 61/61 independent comparisons against 48/61 on the
previous baseline, with 13 gains and no losses. The nine full comparisons
included 27/27 groups with both formulations passing on the candidate.
These figures describe the prerequisite for this change. The previous
portfolio cannot demonstrate correct handling of newly declared joins.

## Design and verification

| Priority | Risk | Decision and falsification test |
| --- | --- | --- |
| P0 | A depth-first index alone exposes a value on paths where it does not exist. | Check both positions, their full ancestor paths, the named arms and the consumer after the decision. Reject attempts to read across a retry or handler. |
| P1 | The destination accepts any type, or a required value might be absent. | Revalidate both public signatures and the receiving input on replay. Reject unlike or unconstrained sources and missing required-output guarantees. |
| P2 | Reused values, nested decisions or renamed inputs change binding identity. | Index each distinct pair by ordered producer positions and fields. Add local projections and a merge using the shared allocator. Generate varied inventories with name collisions and multiple consumers. |
| P3 | A proposal has valid types and ordering but reads a different field. | Compare the compiler's ordered assignments, graph identities, resolved data edges and receiving arguments. Compile a second valid proposal with changed projections and require scope rejection. |
| P4 | The new surface inadvertently changes other review or authorization paths. | Run the installed host through file and interactive capture, fresh process replay and negative controls. Preserve the existing matched portfolio, independent requirements and export policy. |

The [operator guide](../../docs/GOAL_AUTHORING.md#joining-outputs-after-a-decision)
describes the public declaration. Operation positions count declared calls.
The order of object keys, compiler node IDs and generated names do not identify
a pair. The compiler plan stays intact. Only the local view used to compare
ordinary task positions omits verified synthetic statements.

The installed example produced five resolved VALUE relations. All five
require corresponding ORDERING relations. The consumer's VALUE evidence
also names its module, action and binding. A second compilation changed
both source projections from JSON to Boolean. The compiler accepted the
types, and scope review rejected the change. Additional public probes
covered a nested branch, a later branch, two consumers, two pairs, an
attempt with propagation, a colliding input name and a local retry.

A reused dependency is evidence about the binding root. It cannot prove
how many fields read it. Compare each input separately, exclude reserved
literal names and reject embedded template reads in literal arguments.

## Reproduction

Run these commands at the repository root with the documented toolchain.

```sh
python3 -B -m unittest tools.tests.test_operation_joins tools.tests.test_joined_provider \
  tools.tests.test_join_review tools.tests.test_path_sensitive_operations
./gradlew --no-daemon :flow-cli:installDist
python3 -B tools/verify_authoring_host.py --infrastructure-only \
  --cli flow-cli/build/install/flow-core/bin/flow-core
```

## Remaining boundary

This slice covers explicit operation declarations. Optional outputs may
still be absent at runtime. There is no implicit choice of producer, new
target transport, model approval, render permission or execution authority.
Keep requirements versions 9 and 10 direct-only. The next slice needs an
independent reviewer contract for field projections across a decision.
An existing limitation also affects scopes with nonempty literal maps.
The diagnostic renderer can print unquoted map keys. Scope comparison
requires an unambiguous literal and can reject these drafts. Keep this
closed until the compiler provides a typed comparison for such values.
AI-A3 and architecture recovery remain open.
