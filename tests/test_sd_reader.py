"""Run with SHUTTLE_TEST_SD set to a Seeds sd binary supporting read_token_file."""

import json
import os
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from shuttle import seeds

PROJECT = "urn:example:project:demo"
READER = "fixture-workflow-reader"


def term(value, kind="literal"):
    return {"type": kind, "value": value}


class Store(BaseHTTPRequestHandler):
    """Isolated query endpoint for sd's exact-item vocabulary and presence probe."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        auth = self.headers.get_all("Authorization", [])
        self.server.requests.append((self.path, auth, body))
        if self.path != "/query" or (self.server.split and auth != [f"Bearer {READER}"]):
            self.send_error(403, "reader refused")
            return
        query = body["query"]
        if set(body) != {"query"} or f"GRAPH <{PROJECT}>" not in query:
            self.send_error(400, "expected explicit project query")
            return
        subject = re.search(r"<([^<>]+/item/demo-1)>", query).group(1)
        store = self.server.owner if self.server.split else self.server.root
        schema = "https://schema.org/"
        facts = [
            ("http://www.w3.org/1999/02/22-rdf-syntax-ns#type", term(schema + "Action", "uri")),
            (schema + "identifier", term("demo-1")),
            (schema + "name", term(store[subject.rsplit("/", 1)[1]])),
        ]
        rows = [{"probe": term("complete")}]
        rows.extend({"g": term("0"), "s": term(subject, "uri"), "p": term(p, "uri"), "o": o}
                    for p, o in facts)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"results": {"bindings": rows}}).encode())


@unittest.skipUnless(os.getenv("SHUTTLE_TEST_SD"), "set SHUTTLE_TEST_SD for real sd")
class ReaderTest(unittest.TestCase):
    def setUp(self):
        sd = os.path.abspath(os.environ["SHUTTLE_TEST_SD"])
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        cwd = Path.cwd()
        os.chdir(tmp)
        self.addCleanup(os.chdir, cwd)
        server = self.enterContext(HTTPServer(("127.0.0.1", 0), Store))
        server.split = False
        server.root = {"demo-1": "legacy"}
        server.owner = {"demo-1": "owner only"}
        server.requests = []
        self.server = server
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(tmp), "SHUTTLE_SD": sd, "SEEDS_QUIPU_URL": self.url,
            "SEEDS_GRAPH": PROJECT, "SEEDS_PREFIX": "demo",
        }, clear=True))

    def test_legacy(self):
        self.assertEqual(seeds.show("demo-1")["title"], "legacy")
        self.assertEqual([auth for _, auth, _ in self.server.requests], [[]])

    def test_named_reader_cannot_write(self):
        self.server.split = True
        Path("reader").write_text(READER)
        os.environ["SEEDS_QUIPU_READ_TOKEN_FILE"] = "reader"
        self.assertEqual(seeds.show("demo-1")["title"], "owner only")
        self.assertEqual([path for path, _, _ in self.server.requests], ["/query"])
        request = urllib.request.Request(self.url + "/update", data=b'{"update":"INSERT DATA { GRAPH <urn:example:project:demo> { <urn:a> <urn:b> <urn:c> } }"}',
                                         headers={"Authorization": f"Bearer {READER}"})
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request, timeout=2)
        refused.exception.close()
        self.assertEqual(refused.exception.code, 403)
        self.assertEqual(seeds.show("demo-1")["title"], "owner only")

    def test_refused_reader(self):
        self.server.split = True
        Path("reader").write_text("revoked")
        os.environ["SEEDS_QUIPU_READ_TOKEN_FILE"] = "reader"
        with self.assertRaisesRegex(seeds.SeedsError, "sd show.*403"):
            seeds.show("demo-1")
        self.assertEqual([auth for _, auth, _ in self.server.requests], [["Bearer revoked"]])
