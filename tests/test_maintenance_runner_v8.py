import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from maintenance_runner_v8 import KEYS, read_config, command, run, setup

class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'credentials.json'
        self.data = dict(zip(KEYS[:4], [
            'postgresql://sync:fake@db.example.com/test?sslmode=verify-full',
            'postgresql://index:fake@db.example.com/test?sslmode=verify-full',
            'fake-key', 'fake-secret']))
    def save(self):
        self.path.write_text(json.dumps(self.data))
        self.path.chmod(0o600)
    def test_preview_never_writes_or_indexes(self):
        self.assertEqual(command('preview',0)[-1:], ['--auto'])
        self.assertEqual(command('status',0)[-1:], ['--status'])
        self.assertEqual(command('apply',0)[-2:], ['--auto','--apply'])
        self.assertEqual(command('apply',5)[-4:], ['--index-limit','5','--rpm','20'])
    def test_private_file(self):
        self.save()
        self.assertEqual(read_config(self.path),self.data)
        self.path.chmod(0o644)
        with self.assertRaises(ValueError): read_config(self.path)
    def test_symlink_rejected(self):
        self.save()
        other = self.path.with_name('link')
        other.symlink_to(self.path)
        with self.assertRaises(OSError): read_config(other)
    def test_shared_directory_rejected(self):
        self.save()
        self.path.parent.chmod(0o755)
        with self.assertRaises(ValueError): read_config(self.path)
    def test_no_unexpected_config_keys(self):
        self.data['PATH']='/tmp'
        self.save()
        with self.assertRaises(ValueError): read_config(self.path)
    def test_no_api_key_in_command_and_no_inherited_key(self):
        self.save()
        with patch.dict(os.environ,{'RR_GEMINI_API_KEY':'inherited-key'}), patch('maintenance_runner_v8.subprocess.run') as child:
            child.return_value.returncode=0
            self.assertEqual(run('preview',0,self.path),0)
            self.assertNotIn('RR_GEMINI_API_KEY',child.call_args.kwargs['env'])
            self.assertNotIn('fake-secret',' '.join(child.call_args.args[0]))
            with self.assertRaises(ValueError): run('apply',5,self.path)
    def test_setup_no_overwrite(self):
        setup(self.path,prompt=lambda s: self.data.get(s.split()[0].rstrip(':'),''))
        self.assertEqual(read_config(self.path),self.data)
        with self.assertRaises(ValueError): setup(self.path,prompt=lambda _: 'other')
