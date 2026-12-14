# Code steps

A scheduler can deliver a run event to `shuttle tick`. A tick performs one
command on the worker host. It exits successfully without starting anything
when no code step is due. A later event drives the next visit.

## Try a local run

Use a trusted host with an existing signing identity and a private state
directory. From the source checkout, use `examples/rehearsal.json` as the
definition. Its four outgoing steps select distinct outcomes. A code state
cannot also offer manual, agent or seed steps.

```sh
shuttle define examples/rehearsal.json
shuttle --require-existing-keys start rehearsal trial --agent driver
```

The operator supplies a separate reviewed JSON file. For example, this
specification runs a harmless fixture after you replace the placeholder
with the SHA-256 of the local executable.

```json
{
  "run": "trial", "step": "measure", "visit": 1,
  "command": "disposable-rehearsal",
  "argv": ["/usr/bin/printf", "{\"seconds\":3}"],
  "executable_sha256": "replace-before-review",
  "timeout_seconds": 30
}
```

Pin the reviewed file's SHA-256 independently in the scheduler. Keep both
files immutable during execution. Never accept argv, paths or the expected
hash from a run event. Code executes with the caller's privileges and
environment. Use a dedicated account and trusted commands. The executable
check alone cannot pin interpreters, arguments that name files or libraries.

```sh
shuttle tick trial --agent driver --spec trial.json --sha256 "$REVIEWED_SHA256"
shuttle --require-existing-keys export --strict
```

The command must emit one JSON object of finite numeric measurements
(up to 4096 bytes). Use simple ASCII identifiers for keys. Exit 0 signs
the primary step (PASS), 1 the fail step (FAIL), and 2 the refused step
(REFUSED). A timeout, malformed output, launch error or other status signs
the indeterminate step, with one exception. A read-only command declared
with `"gate": true` in the definition may exit 75 with valid measurements
to report WAIT. Tick exits zero and releases the claim without appending
a transition. The next event can deliver the same visit. Never enable
this for commands with side effects. Tick exits 1 for all recorded non-pass outcomes
and 2 for admission or recording errors. Schedule export even after failure.

The local claim under `ticks/` persists across crashes. A duplicate delivery
during execution or after interruption refuses to repeat side effects.
Inspect the claim, its result.json if present, and the run log before
authorizing recovery. Never delete a claim to retry a restore. This provides
at most one attempt per visit in one state directory. It does not coordinate
independent workers. The existing v1 signature covers the transition fields.
Measurements in the exported event's RDF value are supplementary evidence
outside that signature.

## Disposable rehearsal

Use `examples/rehearse.py` as the absolute executable. Its two arguments
are an absolute JSON configuration path and its reviewed SHA-256. Use
`examples/launch-rehearsal.sh RUN AGENT SPEC SHA256 LAB STATE_DIR` to dispatch
a transient user service on a host with the staged lab and cgroup v2.
Use a local definition since the service has only loopback. Match LAB to
the configured lab. Keep the previous lab and production data outside
both writable trees. Set the command timeout to cover the gate and all
phases, up to 86400 seconds.

The configuration names absolute paths `parent`, `lab`, `old_lab`, the
required lab basename `prefix`, `old_pid`, and `min_free_bytes`. Supply
`files` mapping the 19 relative bundle paths to approved SHA-256 values.
The fresh lab must contain exactly those files. Each entry in `steps` is
an argv array beginning with a relative executable in that bundle or an
absolute path in the optional `helpers` map. Pin external gate and judge
helpers by SHA-256 in that map and keep them outside both labs.

1. The load gate waits at most twelve ten-minute intervals for load5 below
   16. The service checks the exact memory and swap limits, PID absence,
   disk, competing builds and bundle contents.
2. The `holds` command must check local gaming and quiet holds and refuse
   unreadable status. A persistent marker prevents a second restore there.
3. Run `restore`, `prepare`, `matrix`, `before`, `after`, `rollback` and
   `judge` in order. Use disposable paths and fixture credentials only.
   The judge writes the admission packet in the lab and returns 1 for
   failed acceptance. A phase error stops the sequence. Time each phase
   and keep its output in the lab.

Arrange a separate networked export on unit completion. A Chaski reaction
should match the exported TransitionEvent by run and outcome step, deduplicate
by event IRI, and post the measurements and event link to the configured
item before waking its owner. Verify delivery separately. These examples
do not install a reaction, grant access or supply a production bundle.

## Recycle verdict

Use `examples/verdict.py` with the same two arguments for a separate code
visit. Trigger it on recycle or the one-hour timer, whichever comes first.
Supply integer Unix seconds `restart` and `next_recycle` (null for the timer).
The instant queries end one second before recycle or at restart plus one
hour, excluding the first ten minutes. Every query uses the same end time.

Set `url` to the Prometheus base URL. Supply reviewed metric selectors for
`process` (process start seconds), `version` (one series with a revision
label), `buckets` and `count` (the same request histogram), `statuses`
(request counter with status label) and `anonymous_bytes`. Scope selectors
to the intended instance and traffic. Set `expected_revision` and a
`limits` object with numeric `max_p95_seconds`, `min_rate`, `max_rate`
(requests/min), `max_mib_per_hour` and `max_408`. The rule requires
traffic and a populated status mix. Use a complete status counter family
where an absent 408 series means zero. Missing scalar results, warnings or
an unfinished window cannot pass.

## Serial landing

Use one run of `examples/serial-landing.json` per ordered batch with the
first change already queued. Prepare a reviewed batch JSON file with
`run`, `repository` (owner/repo), absolute `bridge` executable path,
`bridge_sha256`, and an ordered `changes` array of three objects with
integer `number` and full commit `head`. Generate the bindings once with
`examples/landing.py --specs batch.json`. Save each value of the output
map as its own tick spec and pin the file hashes in the scheduler.
The generated commands bind the run, visit, step, script and batch.
Keep the bridge and configuration immutable.

The authorized integration supplies the bridge. It receives four arguments
`observe|enqueue OWNER/REPO NUMBER HEAD`. It must enforce the head
precondition at submission and return one JSON receipt with `repository`,
`number`, `head` and `state` on exit zero. A nonzero exit or unreadable
receipt is indeterminate. Use `refused` for a denied operation.

* Route CD's DEPLOYED notification for the predecessor to its verify
  tick. A process start change can also trigger verification. Either
  signal is a wakeup only. The bridge must independently fetch the merge
  commit, required checks and served `/version`. For `deployed`, return
  `checks` equal to `success` and matching full `merge_sha` and `git_sha`.
  Return `failed` for definitive failure, or `queued`, `pending` or
  `deploying` to leave the visit due until another event. Do not infer
  success from queue disappearance.
* Route the signed verify transition to the next submission tick.
  Only a `queued` receipt for that exact change confirms admission.
  Reconcile uncertain submissions externally. The final `submitted`
  state confirms admission of the third change.

Shuttle does not subscribe to CD or install a queue client. Configure
the event source and bridge before starting a batch.

### Episode verdict profile

For the Quipu episode rule, supply `profile` equal to `episode`, the same
`url`, `restart`, `next_recycle` and `expected_revision` fields, and these
inputs in the pinned configuration in place of generic selectors and limits.

* `version_at_restart` contains `restart` and the full `git_sha` captured
  from the served `/version` response for that process at startup. Capture
  this before recycle so the successor's revision cannot replace it.
* `hostname` identifies the host running quipu.service. `client_matchers`
  contains the reviewed PromQL label matchers without braces. Use the
  same client population as the baseline.
* `baseline` must contain numeric values for `"499"` and `"5xx"`,
  expressed as maximum request counts for a comparable window. Supply
  complete status series. Missing status codes count as zero.
* Also set `baseline.restart` to the reviewed historical process start
  and `baseline.max_slope_increase_mib_per_hour` to the approved nonnegative
  allowance. The rule queries the same host from age ten minutes through
  the candidate end age and checks the historical process start throughout
  that range. Missing or mixed baseline evidence cannot pass.

This profile includes the recycle second, capped at restart plus one hour.
If the window includes a sample from another process, verification refuses.
The result records client count and p95, server p95 for /episode, status
counts and anonymous memory slope. Passing requires client p95 at most
7.79 seconds, slope at most the historical slope plus the allowance,
zero 408s, and both 499 and combined
5xx counts within their respective baselines.
