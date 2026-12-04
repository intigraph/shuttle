# Design: one run per seed, from assignment to close

Status: proposal. Building is on hold until the maintainers schedule it; this document records the design so it is not lost.

Today a Shuttle run for a code change starts when a pull request opens: one
`st-code-change-v1` run per (repository, PR). Everything before the PR (who
took the work, which branch, which commits) and everything after the merge
(closing the work item) is outside the signed record. This design moves the
start of the run to the moment a seed is **assigned**. The PR then joins that
run instead of starting its own. Risk assessment and review become steps of the
same run.

It covers three pieces of work that share one state machine:

1. **Seed-start runs.** A run starts at assignment and ends when the seed
   closes.
2. **Per-repository contribution workflows.** Each repository's workflow is a
   fact in Quipu, not a constant in code.
3. **Risk-gated review.** High-risk PRs get a review step. It runs shadow-first
   and never jams landing.

## Where the run starts: assignment, not creation

Most seeds are never worked: they are filed, ranked, merged into others or
closed as stale. A run per created seed would fill the record with runs that
never take a step, and every reader would have to filter them out. Assignment
is the first moment someone commits to doing the work, so that is where the
run starts.

The cost is that the time from filing to assignment is not inside a run. It is
already in the seed's own history (`created_at`, `assigned_at`), which is
enough to measure queue time. If that ever needs signing, a definition can add
an `unassigned` state before `assigned` without changing any later step.

## The first workflow: `change`

```text
assigned ──start-work──▶ working ──push──▶ pushed ──open-pr──▶ pr-open
   │                                                            │
   └──abandon──▶ abandoned                                ci-passed
                                                                ▼
                                   ┌───────────── classify-risk ── ci-green
                                   ▼                             │
                         review-required                  no-review
                                   │                             │
                            review (seed) ──request-changes──▶ working
                                   │                             │
                                approve                          │
                                   ▼                             ▼
                                enqueued ◀───────────────────────┘
                                   │
                                 merge
                                   ▼
                                merged ──close-seed──▶ closed
```

| Step | From → to | Performer | Output (checked) |
|---|---|---|---|
| `start-work` | assigned → working | the assignee's job | the branch name, which carries the run id |
| `push` | working → pushed | the assignee's job | the head SHA exists on the remote at that branch |
| `open-pr` | pushed → pr-open | the assignee's job | the PR number; its head equals the pushed SHA |
| `ci-passed` | pr-open → ci-green | whoever first sees complete green CI at the head | the check-run set at that exact SHA |
| `classify-risk` | ci-green → review-required, or → enqueued via `no-review` | driver (code) | the risk tier at that head SHA, signed into the step record |
| `review` | review-required → reviewed | a review seed, performed by an ephemeral review job | the verdict and the SHA it was given at |
| `approve` / `request-changes` | reviewed → enqueued / → working | the review job | — |
| `merge` | enqueued → merged | the merge path (merge queue or merge job) | the merge commit SHA |
| `close-seed` | merged → closed | driver | the seed is closed, with the run id as its reason |
| `abandon` | any open state → abandoned | the assignee, or the reconciler when the seed closes unworked | the seed's close reason |

Rules that keep it honest:

- **Work is tagged to the run.** The branch is named
  `<prefix>/<run-id>-<slug>`, and each commit carries a `Shuttle-Run: <run-id>`
  trailer. That is how `push` and `open-pr` find their run without a lookup
  table.
- **A new head SHA re-runs the tail.** A push after `pr-open` returns the run to
  `pushed`. Any open review seed for the old SHA is closed as superseded, never
  left blocking.
- **The PR joins; it does not start.** `open-pr` looks up the run by the branch's
  run id. A PR with no run id (an outside contributor, or an older branch)
  starts a run at `pushed` under the same definition. Nothing is refused for
  lacking one.
- **The review is a seed step.** It uses the existing `shuttle reconcile`
  mechanism (`docs/seed-steps.md`): the transition into `review-required` mints
  the review seed, and the seed's outcome advances the run. Launching the
  ephemeral review job is the reaction to that seed being created. The run never
  waits on a named person's queue.

## Risk-gated review, shadow first

`classify-risk` is a driver step. It runs the existing risk classifier at the
exact head SHA and signs the tier into the step record, so the record shows what
was decided and on which code.

**Every PR is classified, not only the ones that get a label.** Today the
classifier's tier appears as a label on a minority of merged PRs. Over the last
30 days, about 2% of merged PRs carried a tier label, and nearly all of those
were high-tier. That figure measures the labeling path, not the risk rate. The
shadow stage gets a real rate because every run classifies.

Enablement, each step a flag that defaults OFF:

| Stage | What happens | Needs |
|---|---|---|
| A. Shadow | Classify every PR. Mint review seeds for high-tier PRs; reviews run. **Nothing gates landing**: `no-review` is taken for every PR whatever its tier, and the review runs alongside. Measure for at least 3 days: the high-tier share per repository, time from seed to verdict, and what the reviews found. | nothing |
| B. One repository gated | High-tier PRs in one repository wait for `approve` or the time limit. | the owner's go, with the stage A numbers |
| C. Others, one at a time | As B. | the owner's go per repository |

No-jam guards, all required before stage B:

- **Time limit** (proposed: 4 hours). On expiry the run takes `no-review` with
  reason `review-timeout`. The PR lands on the normal path; the miss is recorded
  and alerted.
- **Cap on open review seeds per repository.** Over the cap, new high-tier PRs
  fall back to shadow and an alert fires.
- **One switch** returns every repository to today's behavior. It is documented
  and exercised once in a test.
- **Fix the classifier first if the high-tier share in shadow is above about
  15%.** At that rate, gating would jam by construction.
- **An author never reviews its own PR.** PRs from the automation identities
  count as internal.

## Contribution workflows are Quipu facts

Each repository names its workflow in the graph:

```turtle
<repo/shantytown> shuttle:contributionWorkflow <definition/change/v1> .
<definition/change/v1> a shuttle:WorkflowDefinition ;
    shuttle:definitionName "change" ;
    shuttle:definitionVersion 1 ;
    shuttle:workKind "change" .
```

- `shuttle:contributionWorkflow` points from a repository to a published,
  versioned definition. A repository may name more than one, distinguished by
  `shuttle:workKind`; the first kind is `change`.
- A stored query, `repo_contribution_workflow(repo, kind)`, returns the
  definition. st and the jobs read the workflow only through that query.
- **A missing fact means the built-in default `change` definition, stated
  explicitly** in the run's start record (`workflow_source: default`). An
  unreadable or timed-out read is UNKNOWN: the run does not start, and the work
  proceeds unrecorded, with an alert. It is never silently defaulted.
- Changing a repository's workflow is a governed graph write. The next run
  started for that repository uses the new definition. Runs already open keep
  the definition they started with, because definitions never change once a run
  uses them.

## Designed for later, not built now

**A docs-updated step.** A step between `pushed` and `open-pr` whose output
contract is "the change touches the documented surface, or carries an explicit
`no-docs` reason".

**Required fields.** A step can declare fields that must be filled before its
transition can be signed. The definition format gains a `required_fields` list
per step; the driver refuses to sign until each field has a nonempty value, and
the values go into the step record:

```json
{"step": "open-pr", "from": "pushed", "to": "pr-open",
 "required_fields": [
   {"name": "what_changed", "type": "text"},
   {"name": "why", "type": "text"},
   {"name": "how_verified", "type": "text"}
 ]}
```

Neither is in the first definition. The format change is backward-compatible:
a step without `required_fields` behaves as today.

## Never blocks work

Recording keeps the existing never-raise contract. If Shuttle or Quipu is down,
the job does its work, the step is recorded as missed, and the run shows a gap
instead of stopping the work. A run that cannot advance (a missed step, an
illegal transition, a seed outcome with no edge) is flagged and alerted. It is
never advanced silently and never blocks the PR.

## Migration from PR-start runs

1. Publish `change` v1 with the states above. Keep the PR-start definition
   published and unchanged for runs already open.
2. Seed-start runs begin when a seed is assigned in the pilot repository. In
   that repository, `open-pr` joins the seed's run; PRs without a run id still
   start a PR-start run at `pushed`.
3. The per-PR run work already planned (task, review and merge jobs each signing
   their own steps) becomes the tail of this run (`open-pr` through `merge`)
   rather than a run of its own. Its tests carry over unchanged: every edge, the
   join case and the request-changes loop.
4. Pilot one repository (shantytown or shuttle itself). Acceptance: a seed is
   assigned and its run exists; its PR joins that run; the review job is launched
   by the transition; the merge closes the seed; `shuttle verify` passes on the
   whole run; changing the repository's workflow fact changes the next run's
   definition.
5. Then the remaining repositories, one at a time. Infrastructure repositories
   come last.

## Names introduced

| Name | Kind | Meaning |
|---|---|---|
| `change` | definition | The basic contribution workflow above |
| `shuttle:contributionWorkflow` | predicate | repository → workflow definition |
| `shuttle:workKind` | predicate | which kind of work a definition covers |
| `shuttle:WorkflowDefinition` | class | a published, versioned definition |
| `repo_contribution_workflow` | stored query | (repo, kind) → definition |
| `Shuttle-Run` | commit trailer | ties commits to their run |
| `required_fields` | definition field | per-step fields that must be filled before signing (later) |
