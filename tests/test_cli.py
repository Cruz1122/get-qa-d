import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from getqad.cli import main, save, interactive
from getqad.provider import ChatModel

class CLITest(unittest.TestCase):
    def test_start_report_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            path=str(Path(d)/'session.json')
            self.assertEqual(main(['start','--session',path,'--goal','Pizza']),0)
            self.assertEqual(main(['report','--session',path]),0)
            self.assertEqual(main(['start','--session',path,'--goal','New']),1)
            self.assertEqual(json.loads(Path(path).read_text())['goal'],'Pizza')
    def test_atomic_write(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'session.json'
            save(path,{'x':1}); save(path,{'x':2})
            self.assertEqual(json.loads(path.read_text()),{'x':2})
    @patch.dict('os.environ',{'GETQAD_MODEL':'test','GETQAD_BASE_URL':'http://example.com/v1'},clear=True)
    def test_insecure_remote_rejected(self):
        with self.assertRaises(ValueError): ChatModel()
    @patch.dict('os.environ',{'GETQAD_MODEL':'test','GETQAD_BASE_URL':'http://localhost:11434/v1'},clear=True)
    def test_local_provider(self):
        self.assertEqual(ChatModel().model,'test')

    def test_interactive_persistence(self):
        from getqad.engine import new_session
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            path=Path(d)/'session.json'; session=new_session('Explore',{}); save(path,session)
            model=Mock(); model.complete.return_value={'patterns':[],'open_hypotheses':[],'questions':[],'suggestions':[]}
            with patch('builtins.input',side_effect=['first observation','second observation','/quit']):
                self.assertEqual(interactive(model,session,path,3),0)
            self.assertEqual(len(json.loads(path.read_text())['events']),2)
