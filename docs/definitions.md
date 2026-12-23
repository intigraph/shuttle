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

Transitions may optionally declare `"performer": "st:review"`. This JSON
field represents the served
`http://aegis.gastown.local/ontology/stepPerformer` relation to an
`http://aegis.gastown.local/ontology/AgentType`. It is an absolute entity IRI,
not an agent instance or a signing key. Parsing refuses malformed IRIs;
publication and resolution require the referenced AgentType assertion in ROOT.
An unknown type, incomplete query or unreachable registry refuses. No query is
added for definitions without performers, and their canonical bytes and digest
stay unchanged. The complete JSON, including each performer, remains covered by
the definition digest. **The v1 signature does not bind that digest or performer.**

`examples/st-ephemeral-review-v2.json` publishes the existing name
`st-ephemeral-review-v1` at version `2`. Its first `review` transition enters
`claimed` and requires `st:review`; the later verdict and report edges are
unchanged. Version 1 retains its original `claim` edge and bytes. `st:review`
is the spec's agent type identifier; its governed declaration must precede
publication. This file does not register the type or grant execution authority.

```sh
shuttle define examples/st-ephemeral-review-v2.json --publish --agent "$QUIPU_AGENT"
shuttle definition st-ephemeral-review-v1 --version 2
shuttle start st-ephemeral-review-v1 review-42 --version 2 --agent "$QUIPU_AGENT" \
  --with focus=https://example.org/pulls/42
```

The focus is an entity IRI whose facts supply repository, PR and head to the
consumer. Shuttle records the binding with the version and digest; this change
does not recruit jobs. Publication still requires the separately issued scoped
credential and read-back of both version and digest addresses.

The files in `workflow-shapes/` are exact proposed admission bytes for existing
Quipu and Quechua w3id classes. They must be accepted and installed through the governed
schema/IaC lane before publication. No legacy-namespace fallback, inline shape
load, graph bootstrap, workflow activation, driver or production st cutover is
part of these source changes. Rollback stops new publication/consumption and
revokes the scoped grant through its owner with a higher revision; retain
published records and existing runs as evidence.

## Reading run starts

Run [observed-runs.rq](../queries/observed-runs.rq) against a run window to
find both pinned and unpinned starts. Both use Quipu's `qp:WorkflowRun` and
Camayoc's `core:sourceKind "observed"`, as specified by the
[ownership snapshot](../tests/fixtures/shuttle-ownership.json) and Shuttle's
start convention. The `core:runOf` target is a content address for a pin and a
workflow name IRI otherwise. The complete start remains in `rdf:value`.

Older pinned starts used `https://w3id.org/intigraph/quechua/ns#WorkflowRun`
without a source kind. The observed query excludes those records. For a
historical inventory, include that class explicitly and read the source kind
as optional. Leave missing provenance unknown. Verification by run ID still
uses creation time and the stored record, independent of class and source kind.
No historical triples, signatures or frozen windows are rewritten.

## Proposed admission rules

[Run validation](workflow-shapes/run.shapes.ttl) requires every `qp:WorkflowRun`
to have one `core:runOf` IRI typed as a Quipu or Quechua workflow definition,
one string creation time, at least one string current state and one observed
source kind. A definition address of the form `urn:shuttle:definition:sha256:`
followed by 64 lowercase hex digits identifies a pinned run. Only these runs
must also carry one signature (128 lowercase hex digits) and one complete
record in `rdf:value` (a string of 1–131072 characters). The shape checks
format and presence. Shuttle verifies signatures and record contents.
Ordinary Shuttle starts may be signed or unsigned. Camayoc's
`cy record workflow-run` can record a finished unpinned run
without either field.

[Transition validation](workflow-shapes/transition.shapes.ttl) targets only
Quechua `q:TransitionEvent`, emitted for pinned runs. Each needs one record,
signature, `core:inRun` IRI typed as `qp:WorkflowRun`, step IRI, performer IRI,
from and to state strings and end time string. Ordinary Shuttle transitions
use Quipu `qp:TransitionEvent`, so this shape imposes no requirements on them.
The run itself still follows the run rules above.
