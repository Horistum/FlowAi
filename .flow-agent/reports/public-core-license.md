# Public core licensing and distribution

The [work package](../work-packages/public-core-license.yaml) covers the standard Apache
text, the existing contributor attribution and their inclusion in distributions. The
[license section](../../README.md#license) records the historical differences. This
maintenance change leaves product behavior, roadmap and release state unchanged.

## Local verification

- `LICENSE` matches the [official text](https://www.apache.org/licenses/LICENSE-2.0.txt)
  byte for byte (SHA-256 `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30`).
- `python3 -m unittest tools.tests.test_product_isolation` passed all 21 tests.
  The new checks rejected missing and altered notices and allowed third-party terms.
- `python3 tools/flow_agent_validate.py` and `git diff --check` passed.
- The full Python suite had 814 passes, 3 skips and 12 failures. The same 12 observer
  failures reproduced at the baseline. This environment denied Unix socket creation
  with `EPERM`.
- All 95 tests across product, adapter, compiler and kernel isolation, product
  relocation and CI cost policy passed.
- Gradle 9.5.0 on JDK 25 built `:flow-cli:installDist`, `:flow-cli:distZip`,
  `:flow-conformance-kit:distZip` and `:distZip`. Each ZIP and its project JARs contained
  byte-identical copies of both files. The installed CLI passed the distribution check
  and smoke tests for help, diagnostics and rejection of verification commands.
