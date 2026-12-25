# Export runs and quarantine recovery

`shuttle export` posts records from `runs.jsonl` in order. The watermark in
`export-watermark.json` is the number of records dealt with: a watermark of
`N` means records `0` to `N - 1` were exported or quarantined, and record `N`
is next.

## What a run does with a record

| outcome | what happens | exit |
|---|---|---|
| the store accepted it | the watermark passes it | 0 |
| the record itself is refused | its entry is written to `quarantine.jsonl` and fsynced, then the watermark passes it | 1 |
| anything else fails | the run stops, and the watermark stays in front of the record | 2 |

"Anything else" is a 401 or 403, an unreachable store, a timeout, a server
error, an answer without a receipt, a refused window setup, a missing key or a
failed local write.
The message names the class and the record. Nothing is sent again within that
run. After a timeout the write may have landed; the next run starts at the
same record, and identical writes are idempotent in Quipu. Treat 401 and 403
as final until the credential is fixed. Do not retry them as another identity.

`export --strict` stops at the first record that cannot be posted, for any
reason, and quarantines nothing.

### Quarantine reasons

| reason | meaning |
|---|---|
| `legacy-unsigned-start` | an unsigned start below the declared legacy cutoff |
| `signature-unverified` | a signature that does not verify, or any other unsigned start |
| `export-failed` | verified, but it cannot be rendered or the store refused it |

### The legacy cutoff

Older logs hold starts written before starts were signed. Only you know where
that ended in your log, so Shuttle assumes nothing. Declare the first record
from which every start is signed, with `--legacy-unsigned-before SEQ` or
`SHUTTLE_LEGACY_UNSIGNED_BEFORE`. Record `SEQ` itself is not excused. Without
a cutoff every unsigned start is `signature-unverified`, because a stripped
signature looks the same as one that was never written.

This prints one more than the last unsigned start, a candidate to review:

```bash
python3 -c 'import json,sys
print(1 + max(i for i, r in enumerate(map(json.loads, sys.stdin))
              if r["type"] == "start" and not r.get("signature")))' < runs.jsonl
```

Compare its timestamp with the release that began signing starts. A later
unsigned start is a finding, not a reason to raise the cutoff.

### Bounds

One run handles at most 10,000 records (`--max-records`) and sends no request
after 1,200 seconds (`--max-seconds`, at most 1,500). One request takes at
most 30 seconds in total, however slowly the answer arrives, so a default run
ends within about 21 minutes. That leaves a margin under a 30-minute service
timeout. A run that reaches a bound exits 0, says how many records remain, and
the next run continues. A run that cannot finish even one record in its time
exits 2.

## Restore missing quarantine entries

Shuttle releases that wrote the quarantine only at the end of a run could lose
it when the run was killed, although the watermark had already moved. The log
still holds the records, so what they decide by themselves can be recomputed.

Ranges are half-open: `[start, end)` includes `start` and excludes `end`. Use
the watermark before the killed run as `start` and the watermark after it as
`end`. Both are exact numbers from the watermark file. Do not estimate them.

1. Back up `quarantine.jsonl` if it exists. Leave `runs.jsonl` and
   `export-watermark.json` alone.
2. Count first. This writes nothing:

   ```bash
   shuttle --require-existing-keys recompute-quarantine \
     --start 1000 --end 5000 --legacy-unsigned-before 1800 --dry-run
   ```

3. Compare `reasons` with what you know about the log. Then run the same
   command without `--dry-run`.
4. Run it once more. `appended` must be 0.

The command prints one JSON object. It makes no request, posts nothing, never
moves the watermark, and creates no key. It only appends entries that are
missing, marked `"origin": "recompute"`. Existing entries stay as they are, so
overlapping ranges and repeated runs are safe. It refuses with exit 2, writing
nothing, when the range is empty, reversed, negative, longer than 100,000
records or past the watermark, when a key is missing, or while an export runs.
Exit 1 means some existing entries give a different reason
(`reason_differs`); they were kept, so review them.

### What it cannot restore

**`server_outcomes` is always `unknown`.** The log does not say what the store
answered. A record that passes the local checks may still have been refused, or
skipped during an outage, by the killed run. To settle that, compare the
records of the range with the window graphs in a separate, independent check,
and keep "absent" apart from "could not look". Pinned runs whose definition
would have to be read from the registry are counted in
`pinned_definitions_not_resolved`.

## Rollback

Install the previous release. The log, the watermark and the quarantine file
keep their formats, and recomputed entries only add a field. An older release
again skips records during an outage and writes the quarantine only at the end
of a run, so pause the schedule until the newer release is back. Never move the
watermark back and never delete quarantine entries.
