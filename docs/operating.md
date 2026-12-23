# Install and operate

## Install

Shuttle is a Python package (3.11+) with one dependency, `cryptography`, used
for ed25519 only. Each release publishes a wheel, an sdist and
`checksums.txt`. Releases after v0.13.5 also have build provenance for the wheel:

```bash
gh attestation verify shuttle-*.whl --repo intigraph/shuttle \
  --signer-workflow intigraph/shuttle/.github/workflows/release.yml
```

| route | use it for |
|---|---|
| `tambo install --tool shuttle` | a stack box. Installs the release wheel whose SHA-256 tambo was reviewed with, then `tambo verify --tool shuttle` runs a real run round trip in a throwaway HOME. |
| the release wheel | anything else: check it against `checksums.txt`, then `pipx install shuttle-<version>-py3-none-any.whl`. |
| `pip install -e .` | development. |

`shuttle version` prints one line, `shuttle <version>`. Deploy tooling parses
the second field, and CI asserts the shape, so treat it as an interface.

## Where state lives

| what | default | override |
|---|---|---|
| the run log (`runs.jsonl`) and export watermark | `~/.local/state/shuttle` | `SHUTTLE_STATE_DIR` |
| per-agent private keys (0600) | `~/.config/shuttle/keys` | `SHUTTLE_KEY_DIR` |

The log is append-only. Never edit it by hand. A bad record is quarantined
by `export`, not rewritten.

`export` verifies each start and transition against the agent's local key
before posting it. A record that does not verify is quarantined (reason
`signature-unverified`) and never exported. A start written before starts
were signed has no signature at all; it is quarantined as
`legacy-unsigned-start`, counted in the summary, and never exported as
signed. A missing key is not a bad record: the drain stops instead.
`export --strict` stops on the first failure of any kind.

The drain runs on a timer, not a daemon: the goldblum role draft in
`deploy/goldblum/roles/shuttle_export` installs a oneshot
`shuttle-export.service` (run with `--require-existing-keys`, under `flock`)
and `shuttle-export.timer`.

## Talking to quipu

| variable | default | meaning |
|---|---|---|
| `QUIPU_SERVER` | `http://localhost:3030` | the quipu `export`, `verify` and `freeze-window` write to and read from |
| `QUIPU_AUTH_TOKEN` / `QUIPU_AUTH_TOKEN_FILE` | unset | bearer for quipu writes |
| `SHUTTLE_ENTITY_NS` | `urn:shuttle:` | IRI namespace for runs, events and workflows |
| `SHUTTLE_OPEN_DATASET` | `urn:shuttle:dataset:open` | dataset holding the open windows |
| `CAMAYOC_PLANE_NS` | `https://camayoc.local/plane/` | namespace of the window graphs |
| `SHUTTLE_SD` | `sd` | the seeds binary `reconcile` runs |

A SHACL refusal from quipu is reported as a refusal. Shuttle never treats it
as a silent success.

## Checking an install

```bash
shuttle version
tambo verify --tool shuttle     # define -> start -> advance -> status, hermetic
```
