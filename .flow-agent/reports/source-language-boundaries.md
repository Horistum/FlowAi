# AI-A3-S4.13 · Source language review

The [work package](../work-packages/source-language-boundaries.yaml) follows
the [joined output change](explicit-operation-joins.md). The reference for this
review is the previously [measured revision](https://github.com/Horistum/FlowAi/actions/runs/51940582967).
Its results predate the language changes.

## What changed

| Area | Finding | Correction and regression evidence |
| --- | --- | --- |
| P0 · Entry point | A sequence of release sentences could select a packaged distribution before planning. | Only the explicit reference command creates a reference session. Verify the selected kit, target and file contents on resume and materialization. The old request goes through ordinary planning. |
| P1 · Scope | Declaration templates coupled checkout, image and environment evidence to particular wordings. | Resolve the target from its inventory, parse named fields in either order and separate the execution environment from the destination. Require complete consumption. Vary field order, spacing, case and resource identity. |
| P2 · Controls | Independent regular expressions could disagree about a quoted instruction, a total, a delay or a failure outcome. | Use original token spans and grammatical roles. Check event ownership, negative evidence and affirmative citations even when two model calls agree. Exercise conflicting decisions and swapped subject or extent. |
| P3 · Operands | A linking phrase could join unrelated field assignments. An unqualified copy could propagate a record identity across fields. | Keep positions, require a common installed owner and check the number of records covered. Mutate the row count, exception, identifier and target. |
| P4 · Optional normalization | Substrings, phrase lists and words in data could select actions, scheduling or destructive cleanup. | Keep lexical boundaries, polarity and opaque positions in one authority. Require a positive duration with a supported unit for retention. Exercise data, denied actions, malformed bounds and unrelated labels. |

## Scope of the audit

The inventory covered the repository's executable source paths. The review
followed user text through the installed authoring host, compiler frontend,
optional scenario packs and Python provider. It checked direct comparisons,
substring tests, regular expressions, dispatch tables and branches that
consume model citations. It distinguished those paths from command syntax,
protocol enums, compiler diagnostics, rendered code checks, prompts and
test fixtures. Sealed measurement inputs stay outside development.

The source scan covered 1,277 files across Kotlin, Kotlin build scripts,
Python, Go, shell, Groovy, Ruby and the extensionless authoring launcher.
It included new files and regression tests. The private case generator
and sealed inputs were excluded. The scan identified candidates for review.
Behavioral checks verify how those decisions affect a plan.

The readers still use lexical vocabulary, including multilingual words,
phrasal verbs, units, grammatical particles and technical terminology.
They do not provide unrestricted natural language understanding. The
optional normalizer still uses explicit domain terminology to rank its
packs. The model still proposes interpretations. Neither lexical evidence
nor a model reply grants execution or export authority.

In the opt-in normalizer, destructive cleanup requires the resource and
the complete retention limit in the same instruction. Additional clauses
require review even when the extra work appears independent. The safety
policy also checks labelled or quoted destinations and conflicting
defaults. A data value can identify an environment without introducing
another action.

## Reproduction

Run the following from the repository root with the documented toolchain.

```bash
./gradlew test :flow-cli:installDist
python3 -B -m unittest discover -s tools/tests -p 'test_*.py'
python3 -B tools/verify_authoring_host.py --cli flow-cli/build/install/flow-core/bin/flow-core --infrastructure-only
```

Use the [operator instructions](../../docs/GOAL_AUTHORING.md#release-to-an-existing-aks-cluster)
for a fresh explicit selection. Older sessions that inferred the kit from a
goal must be reselected. The installed release fixture checks the same
public command and the separate Jenkins target decision.

The PR records the final workflow links and matched comparison counts for
the tested commit. Keep the public suite, six historical archives and prior
batches alongside fresh inputs. This review leaves the next independent
requirements version for joined projections open.
