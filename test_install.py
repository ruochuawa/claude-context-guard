"""安装和卸载的测试：全部在临时文件夹里进行，不碰真实设置。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INSTALL = Path(__file__).with_name('install.py')
OTHER = {
    'model': 'demo',
    'env': {'KEEP': '保留'},
    'hooks': {
        'UserPromptSubmit': [{'hooks': [{'type': 'command', 'command': 'other', 'args': ['mine.py']}]}],
        'Stop': [{'hooks': [{'type': 'command', 'command': 'bell'}]}],
    },
}


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / 'config'
        self.home.mkdir()
        self.settings = self.home / 'settings.json'

    def tearDown(self):
        self.temp.cleanup()

    def run_python(self, *args, **options):
        env = {**os.environ, 'CLAUDE_CONFIG_DIR': str(self.home), 'PYTHONUTF8': '1'}
        env.pop('CLAUDE_CODE_ENTRYPOINT', None)
        return subprocess.run([sys.executable, *args], env=env, capture_output=True, encoding='utf-8', timeout=30, **options)

    def install(self, *args):
        result = self.run_python(str(INSTALL), *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(self.settings.read_text(encoding='utf-8'))

    def test_install_keeps_other_settings_and_remove_restores_them(self):
        self.settings.write_text(json.dumps(OTHER), encoding='utf-8')
        installed = self.install()
        self.assertEqual(installed['env'], OTHER['env'])
        self.assertEqual(installed['hooks']['Stop'], OTHER['hooks']['Stop'])
        self.assertEqual(len(installed['hooks']['UserPromptSubmit']), 2)
        self.assertEqual(self.install('--remove'), OTHER)

    def test_installing_twice_does_not_duplicate(self):
        self.assertEqual(self.install(), self.install())

    def test_works_without_existing_settings(self):
        self.assertEqual(set(self.install()['hooks']), {'UserPromptSubmit', 'PostToolBatch', 'PostCompact'})
        self.assertEqual(self.install('--remove'), {})

    def test_disabled_hooks_are_left_untouched(self):
        self.settings.write_text('{"disableAllHooks": true}', encoding='utf-8')
        self.assertNotEqual(self.run_python(str(INSTALL)).returncode, 0)
        self.assertEqual(self.settings.read_text(encoding='utf-8'), '{"disableAllHooks": true}')

    def test_installed_hook_really_blocks_a_long_conversation(self):
        hook = self.install()['hooks']['UserPromptSubmit'][0]['hooks'][0]
        transcript = self.home / 'projects' / 'demo' / 'one.jsonl'
        transcript.parent.mkdir(parents=True)
        for size, decision in ((20_000, None), (400_000, 'block')):
            with transcript.open('a', encoding='utf-8') as output:  # 真实的对话记录只会往后追加
                output.write(json.dumps({'type': 'assistant', 'entrypoint': 'claude-vscode', 'message': {
                    'id': str(size), 'usage': {'input_tokens': size}}}) + '\n')
            payload = {'hook_event_name': 'UserPromptSubmit', 'transcript_path': str(transcript), 'prompt': '继续'}
            self.assertEqual(hook['command'], sys.executable)
            result = self.run_python(*hook['args'], input=json.dumps(payload))
            self.assertEqual(json.loads(result.stdout).get('decision'), decision, result.stdout)


if __name__ == '__main__':
    unittest.main()
