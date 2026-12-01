# Release to an existing AKS cluster from Jenkins

Commit the four exported files at the root of a **trusted release repository**. Copy
`release.example.json` to `release.json` and supply the actual subscription, cluster,
workload names, release image by digest and an application-specific HTTP acceptance
probe. The example uses a sentinel digest. The stable and canary Deployments must
already exist in the same namespace with different values of a shared selector label,
at least one replica each and the named application container. Allocate canary traffic
or isolate it according to your service routing policy. The pipeline changes only the
named container image. Use a single writer for these images, including during review.
Per-Deployment compare-and-set protects concurrent edits to that object. Kubernetes
has no cross-Deployment transaction.

Have the image build publish its SBOM as `sbom.intoto.json` in this same trusted
revision. Use an in-toto Statement v1 with one subject whose `name` is the full image
repository (without the tag or digest) and whose `digest.sha256` is the lowercase
64-character manifest digest. Supported predicates are SPDX 2.x JSON
(`https://spdx.dev/Document`) and CycloneDX JSON (`https://cyclonedx.org/bom`).
Use build provenance and protected release revisions to establish the origin of the
unsigned build output. The release step signs those exact statement bytes. It does
not inventory the image again or independently certify the build's inventory.

For example, the trusted build can wrap its CycloneDX inventory using the exact
manifest reference returned by its registry push. Set `IMAGE_REF` from that
build output, and archive the resulting statement alongside the release revision.

```sh
jq -ne --arg ref "$IMAGE_REF" --slurpfile bom build.cdx.json '
  ($ref | capture("^(?<name>.+)@sha256:(?<sha>[0-9a-f]{64})$")) as $image |
  select(($bom | length) == 1 and $bom[0].bomFormat == "CycloneDX") |
  { _type: "https://in-toto.io/Statement/v1",
    subject: [{name: $image.name, digest: {sha256: $image.sha}}],
    predicateType: "https://cyclonedx.org/bom", predicate: $bom[0] }
' > sbom.intoto.json
```

Configure a Pipeline from SCM job for the trusted release revision, a Jenkins root URL and dedicated
Linux agents labelled `aks-release-canary` and `aks-release-promote` with Python 3, OpenSSL, sha256sum, kubectl,
kubelogin, Azure CLI and network access to AKS. Install Pipeline: Declarative,
Pipeline: Input Step, Credentials Binding, Git and Timestamper. Provide:

- A Jenkins secret-file credential named `aks-sbom-signing-key` containing a PEM
  signing key without an interactive passphrase, compatible with OpenSSL SHA-256 (RSA or ECDSA). Set `SBOM_PUBLIC_KEY`
  to the path of its independently provisioned public key on every release agent.
- A job-level environment variable `AKS_RELEASE_APPROVERS` with the Jenkins user or
  group allowed to approve. Configure a human-only group and restrict job configure,
  replay and administrator privileges. Jenkins administrators can also approve.
- An authenticated, agent-isolated Azure CLI identity with cluster-user credential
  access to the named cluster for each agent role. Both identities need get/list/watch
  on the named Deployments, list on ReplicaSets and Pods, and get on pods/proxy.
  Grant the canary identity patch only on the canary Deployment and the promotion
  identity patch only on stable. Scope pod proxy permissions to a dedicated release
  namespace. The job obtains a temporary user kubeconfig for each phase.
- A release retention policy for the archived SBOM, detached signature, observed
  pod identities, response hashes, approval log and promotion receipt.

Run the job. Jenkins verifies the signature against the trusted public key, patches
the existing canary and waits for rollout completion. It probes **every ready
candidate Pod twice, ten seconds apart**, using the configured port, path and exact
response body. Review the archived results and digest before approving. The input
wait occupies no build executor. After approval Jenkins verifies the same signed
SBOM, release configuration, report hash and canary revision, probes again, and
conditionally patches the original stable Deployment. The deadline for a decision
is one hour.

A failed probe, rejection or expired approval attempts to restore the previous
canary image only if the release still owns that revision. If another actor changed
the workload, inspect the live state before taking action. A terminated agent or
failed API call can also require manual recovery. A failed stable rollout is
reported for operator recovery. Inspect the signed bytes independently with:

```sh
openssl dgst -sha256 -verify trusted-public.pem -signature evidence/sbom.sig sbom.intoto.json
```
