"""Registry transport fixture: no Quipu writes or keys outside a test."""
import copy
import json
import re
import unittest
from unittest.mock import patch
from shuttle import definitions as registry, definition_record as dr
from test_definition_record import RAW


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.records = {}
        self.posts = []
        self.queries = []
        self.q = patch.object(registry.qc, 'query', side_effect=self.read)
        self.p = patch.object(registry.qc, 'post', side_effect=self.write)
        self.q.start(); self.p.start()
        self.addCleanup(self.q.stop); self.addCleanup(self.p.stop)
        context = patch.object(registry.publication, 'headers', return_value={'X-Quipu-Client':'test'})
        context.start(); self.addCleanup(context.stop)

    def read(self, query, *, graph):
        self.queries.append((query, graph))
        iri = re.search(r'WHERE \{ <([^>]+)>', query)[1]
        return {'rows': [{'record': s} for s in self.records.get(iri, [])], 'truncated': False}

    def write(self, path, body, *, headers):
        self.assertEqual('test', headers['X-Quipu-Client'])
        self.posts.append((path, body))
        for line in body['turtle'].splitlines():
            iri = re.match(r'<([^>]+)>', line)[1]
            value = json.loads(line.split('<' + registry.RDF_VALUE + '> ')[1][:-2])
            self.records.setdefault(iri, [])
            if value not in self.records[iri]: self.records[iri].append(value)
        return {'conforms': True, 'tx_id': 42}

    def publish(self):
        return registry.publish(RAW, at='2026-11-29T22:00:00Z', actor='test-author')

    def test_publication_reads_back_by_digest_and_replay_does_not_write(self):
        digest = self.publish()
        self.assertEqual(RAW, registry.resolve(RAW['name'], RAW['version'], digest))
        self.assertIn(registry.content_address(digest), self.records)
        self.assertEqual(digest, self.publish())
        self.assertEqual(1, len(self.posts))
        self.assertTrue(all(g == registry.graph() for _, g in self.queries))
        self.assertNotIn('http://aegis.gastown.local/ontology/', self.posts[0][1]['turtle'])

    def test_changed_name_version_is_refused_before_write(self):
        self.publish()
        with self.assertRaisesRegex(dr.DefinitionRefused, 'different content'):
            registry.publish({**RAW, 'extension':'changed'}, at='now', actor='test')
        self.assertEqual(1, len(self.posts))

    def test_changed_digest_refuses(self):
        digest = self.publish()
        self.records[registry.content_address(digest)] = [json.dumps({**RAW, 'version':'2'})]
        with self.assertRaisesRegex(dr.DefinitionRefused, 'missing or changed'):
            registry.resolve(RAW['name'], '1', digest)

    def test_ambiguous_concurrent_publication_is_flagged(self):
        self.publish()
        self.records[registry.address(RAW['name'], '1')].append(json.dumps({**RAW, 'extension':'race'}))
        with self.assertRaisesRegex(dr.DefinitionRefused, 'ambiguous'):
            registry.resolve(RAW['name'], '1')

    def test_missing_truncated_malformed_and_transport_fail_closed(self):
        with self.assertRaisesRegex(dr.DefinitionRefused, 'not found'):
            registry.resolve('missing', '1')
        for reply in ({}, {'rows':[], 'truncated':True}, {'rows':[{}], 'truncated':False}):
            with patch.object(registry.qc, 'query', return_value=reply), self.assertRaises(dr.DefinitionRefused):
                registry.resolve('missing', '1')
        with patch.object(registry.qc, 'query', side_effect=RuntimeError('offline')), self.assertRaises(RuntimeError):
            registry.resolve('missing', '1')

    def test_unproven_write_receipt_is_not_success(self):
        with patch.object(registry.qc, 'post', return_value={'ok':True}), self.assertRaisesRegex(dr.DefinitionRefused, 'unproven'):
            self.publish()

    def test_name_version_and_digest_identity_are_checked(self):
        digest = self.publish()
        with self.assertRaisesRegex(dr.DefinitionRefused, 'pinned digest mismatch'):
            registry.resolve(RAW['name'], '1', '0'*64)
        self.records[registry.address(RAW['name'], '1')] = [json.dumps({**RAW, 'name':'other'})]
        with self.assertRaisesRegex(dr.DefinitionRefused, 'identity mismatch'):
            registry.resolve(RAW['name'], '1', digest)
