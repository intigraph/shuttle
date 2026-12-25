"""The quipu HTTP client — shantytown's hard-won discipline, inherited.

Three rules, each paid for elsewhere in the stack before being written here:

1. **`CouldNotLook` is never "nothing there".** An unreachable store raises
   `QuipuUnreachable`; only a reachable store's answer is evidence. Returning
   `[]` for a network error is the lie every consumer downstream then
   repeats.
2. **A SHACL refusal hides in a 200.** `/knot` and `/episode` report
   `{"conforms": false, "violations": N}` with NO "error" key — shantytown's
   identity writes silently no-op'd for months on exactly this. Every write
   here checks `conforms` explicitly and raises `QuipuWriteRejected`.
3. **Probe capability, never assume it.** The deployed store can lag source
   (NeuralAmplifier measured GRAPH-errors/FROM-ignored on an older build).
   `probe_graph_kinds()` uses `GET /graphs` — 404 means "this store predates
   graph kinds", which is *cannot tell*, never *no graphs*.

Windowed writes go through `/knot` with its STRICT `graph` param (landed
with camayoc-s0h's fix): the target must already be registered committed,
and an unknown graph refuses rather than being minted or silently dropped.
The old measurement — a `graph` key silently dropped, the write landing in
ROOT at canonical standing — is exactly why strictness is required of the
lane shuttle uses.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import signal
import threading
import time
import urllib.error
import urllib.request
from contextvars import ContextVar
from pathlib import Path

#: One request may take this long, whatever it is waiting for.
REQUEST_TIMEOUT_S = 30

#: The statuses with which the store judges the request itself.
_REFUSED = (400, 413, 422)
#: Reason codes the store sends with a 4xx when it did NOT judge the request.
#: An unknown graph is the window's fault: it would refuse every record alike.
_NO_VERDICT = ("request_failed", "cannot_verify", "query_timeout",
               "request_timeout", "read_not_started", "unknown_graph",
               "graph_not_registered")

clock = time.monotonic
_DEADLINE: ContextVar[float | None] = ContextVar("shuttle_request_deadline", default=None)


class QuipuUnreachable(RuntimeError):
    """Could not look. NOT evidence about what the store holds."""


class QuipuUncertain(QuipuUnreachable):
    """Asked, but got no answer to trust: a timeout, a dropped connection, a
    server error, an unreadable body. The write MAY have landed."""


class RequestBudgetSpent(QuipuUnreachable):
    """The caller's deadline passed, so this request was never sent."""


class QuipuWriteRejected(RuntimeError):
    """The store looked, and refused — SHACL or policy. The write did NOT land."""


class QuipuAccessRefused(QuipuWriteRejected):
    """401/403: this identity may not do this. Terminal, whatever the record;
    never retried and never tried again as someone else."""


class QuipuCapabilityMissing(RuntimeError):
    """The store predates a surface this client needs. Loud, never zero rows."""


def server() -> str:
    return os.environ.get("QUIPU_SERVER", "http://localhost:3030").rstrip("/")


def _auth_token() -> str | None:
    tok = os.environ.get("QUIPU_AUTH_TOKEN")
    if tok:
        return tok
    path = os.environ.get("QUIPU_AUTH_TOKEN_FILE")
    if path:
        try:
            return Path(path).read_text().strip()
        except OSError:
            return None
    default = Path.home() / ".config" / "quipu" / "token"
    if default.exists():
        try:
            return default.read_text().strip()
        except OSError:
            return None
    return None


@contextlib.contextmanager
def request_budget(deadline: float):
    """Send no request after `deadline` (on `clock`), and let none outlive
    REQUEST_TIMEOUT_S. Work under a budget therefore ends by
    deadline + REQUEST_TIMEOUT_S."""
    token = _DEADLINE.set(deadline)
    try:
        yield
    finally:
        _DEADLINE.reset(token)


@contextlib.contextmanager
def _wall_limit():
    """Bound a whole request. The socket timeout bounds one read, so a store
    that sends a byte at a time could hold a request open for ever."""
    if (_DEADLINE.get() is None or not hasattr(signal, "setitimer")
            or threading.current_thread() is not threading.main_thread()):
        yield
        return

    def expired(*_):
        raise TimeoutError(f"no complete answer within {REQUEST_TIMEOUT_S}s")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, REQUEST_TIMEOUT_S)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _error_body(error: urllib.error.HTTPError) -> dict:
    """The refusal's JSON, or {}: the status alone still tells the caller something."""
    try:
        payload = json.loads(error.read())
    except (OSError, http.client.HTTPException, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _request(method: str, path: str, body: dict | None = None, *, headers=None) -> tuple[int, dict]:
    deadline = _DEADLINE.get()
    if deadline is not None and clock() >= deadline:
        raise RequestBudgetSpent(f"{method} {path}: not sent, the time budget is spent")
    req = urllib.request.Request(
        f"{server()}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", "X-Quipu-Client": "shuttle"},
        method=method,
    )
    tok = None if headers and 'Authorization' in headers else _auth_token()
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with _wall_limit():  # around both reads: one request, one limit
            try:
                with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as r:
                    payload = json.loads(r.read())
                    if not isinstance(payload, dict):
                        raise ValueError("the answer is not a JSON object")
                    return r.status, payload
            except urllib.error.HTTPError as e:
                return e.code, _error_body(e)
    except urllib.error.URLError as e:
        raise QuipuUnreachable(
            f"{method} {path}: {e.reason} — could not look; this is not "
            "evidence about the store"
        ) from e
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise QuipuUncertain(
            f"{method} {path}: no usable answer ({type(e).__name__}: {e}) — "
            "a write may or may not have landed"
        ) from e


def post(path: str, body: dict, *, headers=None) -> dict:
    """POST, refusing loudly on HTTP errors AND on conforms:false-in-a-200.

    `QuipuWriteRejected` means the store judged THIS request and refused it.
    Anything that is not such a verdict is a different exception, because a
    caller may step over a refused record but never over an outage.
    """
    status, payload = (_request("POST", path, body) if headers is None
                       else _request("POST", path, body, headers=headers))
    if status in (401, 403, 407):
        raise QuipuAccessRefused(f"{path} access refused: HTTP {status} {payload}")
    if status == 404:
        raise QuipuCapabilityMissing(
            f"{path} returned 404 — this quipu predates the surface. "
            "Refusing to continue as if it succeeded."
        )
    if status >= 400:
        # A 400 without a body the store would send may be a proxy's.
        if (status not in _REFUSED or not payload
                or payload.get("reason_code") in _NO_VERDICT):
            raise QuipuUncertain(
                f"{path} failed: HTTP {status} {payload} — not a verdict on the "
                "request; a write may or may not have landed")
        raise QuipuWriteRejected(f"{path} failed: HTTP {status} {payload}")
    if payload.get("conforms") is False:
        raise QuipuWriteRejected(
            f"{path} REFUSED by validation: {payload.get('violations', '?')} "
            f"violation(s), issues: {payload.get('issues', [])[:3]} — a "
            "conforms:false 200 is a refusal, not a success"
        )
    if path == "/knot" and payload.get("conforms") is not True:
        raise QuipuUncertain(
            f"{path} answered HTTP {status} without a receipt: {payload} — the "
            "write may or may not have landed")
    return payload


def query(sparql: str, graph: str | None = None, include_kinds: list[str] | None = None) -> dict:
    """POST /query with explicit scope. Never widens silently: pass `graph`
    (a graph or dataset IRI) or `include_kinds` to compose beyond ROOT."""
    body: dict = {"query": sparql}
    if graph is not None:
        body["graph"] = graph
    if include_kinds:
        body["include_kinds"] = include_kinds
    return post("/query", body)


def probe_graph_kinds() -> list[dict]:
    """`GET /graphs` — the capability probe AND the registry listing.

    Raises `QuipuCapabilityMissing` on 404 (a pre-graph-kinds store) so a
    consumer can say "cannot tell" instead of reading zero rows as truth.
    """
    status, payload = _request("GET", "/graphs")
    if status in (401, 403, 407):
        raise QuipuAccessRefused(f"GET /graphs access refused: HTTP {status}")
    if status == 404:
        raise QuipuCapabilityMissing(
            "GET /graphs returned 404 — this quipu predates graph kinds. "
            "Shuttle's windowed facts would read as silent zero rows here; "
            "upgrade the store before exporting."
        )
    if status >= 400:
        raise QuipuUnreachable(f"GET /graphs failed: HTTP {status}")
    return payload.get("graphs", [])
