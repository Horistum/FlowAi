# Proprietary project notices

The [work package](../work-packages/proprietary-notices.yaml) changes the
terms offered for original project material going forward. The earlier
[Apache license](../../LICENSES/Apache-2.0.txt) is identical to the root
license in commit `733032e51f0c0fb007cb35f826025179c06baa10`.
[NOTICE](../../NOTICE) retains the historical attribution. Third-party
source excerpts and the Gradle wrapper keep their upstream terms.

The project build copies the terms, attribution and both SPDX license
files into distributions and the `META-INF` directory of project JARs.
The isolated product check compares every installed notice with its source.
It also rejects missing, duplicate or altered notices in project JARs.
Dependency JARs retain their original contents.

## Verification

- The 96 focused tests for product, adapter, compiler and kernel isolation,
  product relocation and CI cost policy passed.
- A separate run of `prepare_isolated_project` copied 633 actual inputs.
  The four notice files matched their source digests.
- The repository validator and whitespace checks passed.
- Full application builds still require the Kotlin JVM plugin 2.4.10
  and JDK 25. Neither was available in the offline test environment.
