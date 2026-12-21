# Compiler and verification boundaries

PR #299 contains the same patches as #296, #297 and #298 on base `8be7300c`.
They are included once. The additional build changes make the CLI's dependency
on concrete adapters runtime-only through the reference distribution. The
resolved classpath check now rejects those implementations on the CLI compile
classpath. Shared verification fixtures have one implementation.

## Review corrections

- Use the same projection for direct planning and workflow programs. Independent
  triggers are ordered by identifier before computing the plan, matching the
  canonical projection. Reversing valid trigger declarations used to fail the
  exact projection check. The check itself is unchanged. Unknown schedule kinds,
  empty expressions, missing event names and external conditions on manual
  triggers are rejected before creating a capability.
- Preserve cancellation and unexpected exceptions from the expression port.
  Existing input checks still use argument and state exceptions. Their types
  alone cannot distinguish every programming error from a validation failure.
- Require explicit Kotlin opt-in for the two retained internal constructors as
  well as the compatibility factories and gate overloads. This is a compilation
  safeguard. The AR-07 removal, runtime gates and published formats are unchanged.
- Verify actual database handles after initialization, failed inspection, backup
  and successful readback. The backup must close both handles and persist data.

## Verification and limits

Run the tooling suite, repository validator and context generator, then the
complete JVM tests, installed conformance and physical module isolation checks.
The PR records results for the tested revisions. The changes do not activate
a new release or advance an architecture milestone.

The independent provider candidate in #295 is outside this change. Its revision
`d0820ebf` passed the regular compiler checks but passed only five of six fresh
independent trials and two of six archived trials. No held-out inputs, model
changes, new evaluation workflow or acceptance claim are included here.
