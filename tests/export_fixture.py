"""An isolated outbox, isolated keys and a scripted loopback store.

Everything lives in a temporary HOME. The store is a real HTTP server on
127.0.0.1, so status codes, dropped connections and slow answers cross the
real transport instead of a mock of it.
"""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from shuttle import export, signing, state

AGENT = 'fixture-agent'
AT = '2026-08-01T00:00:00Z'
DEFINITION = {
    'type': 'define', 'name': 'triage', 'initial': 'open', 'terminal': ['done'], 'at': AT,
    'transitions': [{'step': 'claim', 'from': 'open', 'to': 'claimed'},
                    {'step': 'finish', 'from': 'claimed', 'to': 'done'}]}


class Store:
    """Answers like the real store unless `script(path, body)` says otherwise.

    A script returns None (default answer), `(status, payload)`, raw `bytes`
    for a 200 with that body, `'drop'` to close without answering, or `'drip'`
    to send headers for ever, one byte at a time.
    """

    def __init__(self):
        self.posts, self.script = [], lambda path, body: None
        self.closing = threading.Event()
        store = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.answer(None)

            def do_POST(self):
                self.answer(json.loads(self.rfile.read(int(self.headers['Content-Length']))))

            def answer(self, body):
                store.posts.append((self.path, body))
                reply = store.script(self.path, body)
                if reply == 'drop':
                    self.close_connection = True
                    return
                if reply == 'drip':
                    try:
                        self.wfile.write(b'HTTP/1.1 200 OK\r\nX-Slow: ')
                        while not store.closing.wait(0.02):
                            self.wfile.write(b'x')
                    except OSError:
                        pass
                    return
                if reply is None:
                    reply = (200, {'/knot': {'conforms': True, 'tx_id': 1, 'count': 1},
                                   '/graphs': {'graphs': []},
                                   '/datasets': {'members': []}}.get(self.path, {'ok': True}))
                status, raw = (200, reply) if isinstance(reply, bytes) else (
                    reply[0], json.dumps(reply[1]).encode())
                try:
                    self.send_response(status)
                    self.send_header('Content-Length', str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:
                    pass  # the client was killed on purpose

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.closing.set()
        self.server.shutdown()
        self.server.server_close()

    def runs(self):
        """Run names whose start reached the store, in order, repeats included."""
        out = []
        for path, body in list(self.posts):
            if path == '/knot' and 'WorkflowRun ;' in body['turtle']:
                out.append(body['turtle'].split('run:')[1].split('>')[0])
        return out


class OutboxCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / 'state'
        self.root.mkdir()
        self.store = Store()
        self.addCleanup(self.store.close)
        keep = {k: v for k, v in os.environ.items()
                if not k.startswith(('SHUTTLE_', 'QUIPU_', 'CAMAYOC_', 'XDG_'))}
        self.environ = {**keep, 'HOME': str(self.home), 'SHUTTLE_STATE_DIR': str(self.root),
                        'SHUTTLE_KEY_DIR': str(self.home / 'keys'),
                        'QUIPU_SERVER': self.store.url, 'QUIPU_AUTH_TOKEN': 'synthetic',
                        # Package builders point http_proxy at a dead port. urllib reads
                        # no_proxy per request, so this holds for a cached opener too.
                        'no_proxy': '127.0.0.1'}
        env = mock.patch.dict(os.environ, self.environ, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.key = signing.load_or_generate(AGENT)

    def start(self, run, signed=True, at=AT):
        rec = {'type': 'start', 'run': run, 'definition': 'triage', 'state': 'open',
               'agent': AGENT, 'at': at}
        if signed:
            rec['signature'] = self.key.sign(
                signing.start_message(rec, export.run_iri(run))).hex()
        return rec

    def write_log(self, records):
        (self.root / 'runs.jsonl').write_text(
            ''.join(json.dumps(r, sort_keys=True) + '\n' for r in records))

    def seqs(self):
        return [q['seq'] for q in state.quarantine(self.root)]
