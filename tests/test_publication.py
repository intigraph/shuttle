"""New publication refuses before HTTP when credentials/context are absent."""
import unittest
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from shuttle import publication, definition_record as dr

ENV={'QUIPU_AGENT':'test','QUIPU_HARNESS':'codex','QUIPU_MODEL':'fixture-model',
     'QUIPU_SESSION':'fixture-session','QUIPU_HOST':'fixture-host'}


class PublicationTests(unittest.TestCase):
    def test_required_context_is_derived_and_uses_only_scoped_bearer(self):
        with patch.dict('os.environ',ENV,clear=True), patch.object(publication,'token',return_value='fixture-not-a-credential'):
            headers=publication.headers('test')
        self.assertEqual('test',headers['X-Quipu-Agent'])
        self.assertEqual('fixture-session',headers['X-Quipu-Session'])
        self.assertEqual('Bearer fixture-not-a-credential',headers['Authorization'])

    def test_missing_credentials_and_context_and_false_actor_refuse(self):
        for env,actor in [({},'test'), (ENV,'other'), (ENV,'test')]:
            with patch.dict('os.environ',env,clear=True):
                with self.assertRaises(dr.DefinitionRefused): publication.headers(actor)

    def test_scoped_credential_file_is_private_owned_regular_and_bounded(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'scoped-fixture';path.write_text('synthetic-fixture\n');path.chmod(0o600)
            with patch.dict('os.environ',{'SHUTTLE_DEFINITIONS_TOKEN_FILE':str(path)},clear=True):
                self.assertEqual('synthetic-fixture',publication.token())
                path.chmod(0o644)
                with self.assertRaises(dr.DefinitionRefused): publication.token()
                path.chmod(0o600);path.write_text('x'*4097)
                with self.assertRaises(dr.DefinitionRefused): publication.token()
                path.unlink();path.symlink_to(Path(root)/'elsewhere')
                with self.assertRaises(dr.DefinitionRefused): publication.token()
