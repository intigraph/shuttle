"""Published definitions drive run folds without any local definition file."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from shuttle import cli, state, definitions, definition_record as dr
from test_definition_record import RAW


class PublishedRunTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory(); self.addCleanup(self.root.cleanup)
        self.env = patch.dict('os.environ', {'SHUTTLE_STATE_DIR':self.root.name})
        self.env.start(); self.addCleanup(self.env.stop)
        self.resolver = patch.object(definitions, 'resolve', return_value=RAW)
        self.resolver.start(); self.addCleanup(self.resolver.stop)
        self.signer = patch.object(cli.signing, 'sign_start', return_value='test-start-signature')
        self.start_sign = self.signer.start(); self.addCleanup(self.signer.stop)
        self.transition = patch.object(cli.signing, 'sign_transition', return_value='test-signature')
        self.sign = self.transition.start(); self.addCleanup(self.transition.stop)

    def run_cli(self, *args):
        with redirect_stdout(io.StringIO()):
            return cli.main(list(args))

    def start(self, *extra):
        return self.run_cli('start', RAW['name'], 'r1', '--version','1', '--digest',dr.digest(RAW),
                            '--agent','test', '--with','change=urn:change:1', *extra)

    def test_run_pin_and_parameters_survive_log_fold(self):
        self.assertEqual(0, self.start())
        start = state.records()[0]
        self.assertEqual('start', start['type']) # no local define record is needed
        self.assertEqual(dr.digest(RAW), start['definition_digest'])
        self.assertEqual({'change':'urn:change:1'}, start['parameters'])
        self.assertEqual(0, self.run_cli('advance','r1','--step','verify','--agent','test'))
        transition = state.records()[-1]
        self.assertEqual(start['definition_digest'], transition['definition_digest'])
        self.assertEqual('verified', cli._run_state(*cli._index(), 'r1')[2])

    def test_changed_pinned_content_refuses_before_sign_or_append(self):
        self.assertEqual(0, self.start())
        before = state.records()
        with patch.object(definitions,'resolve',return_value={**RAW,'version':'2'}):
            self.assertEqual(2, self.run_cli('advance','r1','--step','verify','--agent','test'))
        self.sign.assert_not_called()
        self.assertEqual(before, state.records())

    def test_missing_or_duplicate_parameters_refuse_without_start(self):
        self.assertEqual(2,self.run_cli('start',RAW['name'],'r1','--version','1','--agent','test'))
        self.assertEqual(2,self.start('--with','change=urn:other'))
        self.assertEqual([],state.records());self.start_sign.assert_not_called()

    def test_resolver_json_is_digest_checked_by_registry(self):
        out=io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0,cli.main(['definition',RAW['name'],'--version','1']))
        result=json.loads(out.getvalue());self.assertEqual(RAW,result['definition'])
        self.assertEqual(dr.digest(RAW),result['digest'])

    def test_publish_does_not_append_a_local_definition(self):
        p=Path(self.root.name)/'definition.json';p.write_text(json.dumps(RAW))
        with patch.object(definitions,'publish',return_value=dr.digest(RAW)) as publish:
            self.assertEqual(0,self.run_cli('define',str(p),'--publish','--agent','test'))
            publish.assert_called_once()
        self.assertEqual([],state.records())
