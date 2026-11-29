# Published workflow definitions

Definitions are authored as JSON and published to an already admitted Quipu
graph. A deployment supplies `SHUTTLE_DEFINITIONS_GRAPH`; the configurable
default `urn:shuttle:definitions` never creates a graph or grants authority.
The dedicated publisher uses only `SHUTTLE_DEFINITIONS_TOKEN_FILE`, an owned
regular 0600 file containing its separately issued scoped credential. It does
not fall back to the operator bearer. Required structured attribution comes
from the actual agent/harness/model/session/host environment.

```sh
shuttle define examples/st-code-change-v1.json --publish --agent "$QUIPU_AGENT"
shuttle definition st-code-change-v1 --version 1 --digest "$EXPECTED_DIGEST"
shuttle start st-code-change-v1 change-42 --version 1 --digest "$EXPECTED_DIGEST" \
  --agent "$QUIPU_AGENT" --with change=urn:change:42 \
  --with repo=urn:repository:example --with item=urn:work:42
```

The SHA-256 covers the complete author-supplied JSON object, sorted by member
name, ASCII escaped, without insignificant whitespace, with no nonfinite
numbers or duplicate members. Array order matters. Name/version and digest
addresses carry the same complete `rdf:value` record. Both must read back
uniquely and agree. Publication under an occupied name/version with different
content refuses. Ambiguous concurrent publications flag rather than choosing
a winner. Changed workflows need a new version.

A published run records its definition version, digest and named entity-IRI
parameters. Reads and advances resolve that digest from Quipu; a local file or
same-name local definition cannot substitute. Unknown/missing/truncated reads
refuse. Legacy local workflows remain a separate compatibility path. Older
unpinned st ledger records are flagged, never assigned a retrospective pin.

The code-change example declares the policy query `repo_review_mode`; the
future driver must read it fail-closed. Definitions alone do not run the query,
launch a review, enqueue a change or authorize deployment. The task and review
variants preserve the existing per-job lifecycle edges. st reads these records
through `shuttle definition`, retaining the digest in its job ledger.

This phase does **not** change the signers or v1 signature message. Digest and
parameters are record data and are **not cryptographically bound** by v1.
Broker/client adoption belongs to the next consumer slice; signature-v3
binding, authorization and server enforcement belong to phase two and later.
Do not interpret a verified v1 signature as an attestation of the pin.

The files in `workflow-shapes/` are exact proposed admission bytes for existing
Quechua w3id classes. They must be accepted and installed through the governed
schema/IaC lane before publication. No legacy-namespace fallback, inline shape
load, graph bootstrap, workflow activation, driver or production st cutover is
part of these source changes. Rollback stops new publication/consumption and
revokes the scoped grant through its owner with a higher revision; retain
published records and existing runs as evidence.
