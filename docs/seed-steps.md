# Seed steps

A transition can be performed by a [seeds](https://github.com/intigraph/seeds)
work item instead of by hand:

```json
{"step": "review", "from": "open", "to": "reviewed",
 "seed": {"title": "Review the change", "labels": ["review"]},
 "on_abandon": "reject"}
```

`shuttle reconcile --agent <you>` (on a timer, or by hand) does two things for
every open run:

- For each seed step legal from the run's state, it runs `sd create
  --workflow-run <run> --step <step> --visit <n>`. seeds derives the id from
  that key, so repeating the create returns the same seed. A run that re-enters
  the state gets a new visit and a new seed.
- It reads the seed with `sd show --json`. Outcome `done` advances the run
  through the step, signed, with the seed id, outcome and close time recorded
  as evidence. Any other outcome takes `on_abandon`. With no `on_abandon` the
  run is FLAGGED (exit 1) and never advanced silently.

seeds knows nothing about workflows beyond the link field. A missed tick costs
one tick, not a stuck run. `SHUTTLE_SD` names the `sd` binary; where seeds
stores its work is sd's own configuration.

## Reading a split project

The default single-store setup needs no changes. For a split project, select
the project graph and endpoint in sd's configuration. With an environment-based
sd configuration, set `SEEDS_QUIPU_READ_TOKEN_FILE` to a protected file
containing the named reader's token. For a selected profile, configure its
own credential. Keep the existing write authorization for keyed creates.
A named token alone does not guarantee read-only access. Require the service
to deny mutations by that reader and verify this on an isolated store.

A refused read, incomplete answer, unexpected status or different item
stops reconciliation with exit 2. Check the sd reader and project selection
before retrying.

To exercise the installed Seeds CLI against isolated in-memory stores behind
a loopback HTTP fixture, run

```sh
SHUTTLE_TEST_SD="$(command -v sd)" python3 -m unittest discover -s tests -p test_sd_reader.py
```

The fixture checks explicit graph selection, reader authentication and
write denial. It models the service policy and cannot certify a deployment.
