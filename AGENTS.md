# Working on Horistum (FlowAi)

Keep repository text in English. Use the user's language in conversation. The [agent contract](.flow-agent/agent-contract.md), [constitution](.flow-agent/architecture-constitution.md) and [runbook](.flow-agent/runbook.md) govern changes. This file is a navigation aid.

## Start at the checkout

Check the revision and preserve unrelated edits. Follow the [active roadmap route](.flow-agent/README.md#active-roadmap-route) and read the selected package, report, release state, quality gates and forbidden directions. The original context generator summarizes an older root stream. For the authoring track, `python3 -B tools/flow_dev.py context` resolves the current pointers and flags disagreement. Check the underlying documents if it cannot resolve them. Keep proposed PR work separate from merged work.

For implementation, create or update a bounded work package before edits. For review, stay read-only. Derive tests from the contract. Keep private evaluation criteria outside generation, repair and reports. Do not execute live automation as part of local verification.

## Choose a workflow only when relevant

| Task | Local workflow | First tooling checks |
| --- | --- | --- |
| Roadmap scope or a module dependency | [Architecture](.agents/skills/flowai-architecture/SKILL.md) | `architecture` |
| Provider composition, projection or unsupported output | [Adapter development](.agents/skills/flowai-adapter-development/SKILL.md) | `adapters` |
| Operation identity, producer or control paths | [Semantic model](.agents/skills/flowai-semantic-model/SKILL.md) | `semantics` |
| Source interpretation, draft, repair or refusal | [Generator review](.agents/skills/flowai-generator-review/SKILL.md) | `authoring` |
| Cohort coverage, measured quality or promotion | [Evaluation](.agents/skills/flowai-evaluation/SKILL.md) | `evaluation` |

Run `python3 -B tools/flow_dev.py check authoring semantics` for a change spanning those areas. Use `--list` to preview modules. Use `python3 -B tools/flow_dev.py owners` with repository-relative files to look up declared Kotlin or packaged authoring sources.

Use Python 3.12 with the [CI dependencies](.github/workflows/flow-agent-check.yml) for context and tests. The ownership lookup and preview use only the standard library.

These are focused Python regressions. Run the broader checks in the [development workflow](README.md#development-workflow) and record actual results, open risks and blocked checks. Preserve the existing CI, conformance, isolation and live-evidence requirements. No external skill installation is required.
