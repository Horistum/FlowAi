---
name: flowai-adapter-development
description: "Add or review a Horistum adapter, target catalog, provider selection, renderer or packaged target artifact. Diagnose provider-specific behavior leaking into shared code, unsupported fallbacks and claims of execution readiness."
---

# Verify provider substitution

Start at `docs/ARCHITECTURE.md` and the actual installed distribution. Record which catalog, provider artifacts, contract roots and versions are in scope. Use `python3 -B tools/flow_dev.py owners` with the changed sources. Check `gradle/reference-contract-resources.txt` separately for packaged contract files.

## Establish ownership

Follow the request from target selection through the catalog, implementation binding and topology checks to native output. Inspect `AdapterCatalog.kt`, `TargetProjectionProvider.kt` and `ReferenceTargetProjections.kt` at the current revision. Use the registration path that actually exists. Keep the public meaning in the kernel, deterministic validation in the compiler and native syntax and limitations with the provider.

Distinguish an intentionally finite reference distribution from an accidental global allowlist. Inspect defaults, schema enums, generated prompts and diagnostics as well as dispatch code. A list in configuration can still be a second authority. A descriptor can advertise a target without supplying a renderer or permission to execute.

## Check the boundary with competing cases

- Substitute an unfamiliar provider ID and artifact name via the supported composition boundary. Remove an existing provider and permute the installed set. Verify choices follow installation evidence, with no silent fallback to a familiar target. Avoid inferring identifiers from display strings.
- Supply two providers with colliding aliases or incompatible contracts. Verify the documented conflict behavior, including the diagnostic. Check that one provider's local rule cannot reject another's valid input.
- Keep the action available while removing required topology, workspace continuity, value transport or control support. Confirm the exact stage that must withhold executable output. Recheck the authorized graph before trusting a render.

## Collect proof

Run `python3 -B tools/flow_dev.py check adapters` for the isolation harness. For product changes follow `tools/verify_adapter_isolation.py` and `tools/verify_product_isolation.py` with the required toolchain. Check actual installed output and a negative conformance case. Separate parsing, binding, projection, executable readiness and observed runtime evidence. State which stages remain untested. Never deploy to prove a local change.
