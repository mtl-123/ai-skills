from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
INSTALL_SH = Path(os.environ.get('TOKEN_SAVER_INSTALL_SH') or ROOT / 'token-saver/install.sh')


class TestTokenSaverCompatibility(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.project = base / 'project'
        self.project.mkdir()
        self.env = {**os.environ, 'TOKEN_SAVER_HOME': str(base / 'global')}
        subprocess.run(['bash', str(INSTALL_SH), str(self.project)], env=self.env, capture_output=True, check=True)
        self.engine_path = self.project / '.agents/skills/token-saver/scripts/engine.py'
        spec = importlib.util.spec_from_file_location('compat_engine', self.engine_path)
        self.engine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.engine)
        self.transcript = self.project / 'transcript.jsonl'

    def hook(self, event: str, sid: str = 'compat', **extra) -> dict:
        payload = {'session_id': sid, 'hook_event_name': event, 'cwd': str(self.project), **extra}
        proc = subprocess.run([sys.executable, str(self.engine_path)], input=json.dumps(payload),
                              text=True, capture_output=True, env=self.env, check=True)
        return json.loads(proc.stdout)

    def state(self, sid: str = 'compat') -> dict:
        return json.loads((self.project / '.token-saver/.state.json').read_text())[sid]

    def append_usage(self, ident: str, **extra) -> None:
        obj = {'type': 'assistant', 'message': {'id': ident, 'role': 'assistant',
               'content': [{'type': 'text', 'text': 'Verified compilation'}],
               'usage': {'input_tokens': 200000, 'cache_read_input_tokens': 10000, 'output_tokens': 100}}, **extra}
        with self.transcript.open('a') as stream:
            stream.write(json.dumps(obj) + chr(10))

    def test_exec_command_alias_and_failed_exit_codes(self) -> None:
        (self.project / '.token-saver').mkdir(exist_ok=True)
        (self.project / '.token-saver/config.json').write_text(json.dumps({'mode': 'guard'}))
        for name in ('exec_command', 'functions.exec_command'):
            with self.subTest(name=name):
                res = self.hook('PreToolUse', sid=name, tool_name=name, tool_input={'cmd': 'git log'})
                self.assertEqual(res['hookSpecificOutput']['permissionDecision'], 'deny')
        for outcome in ({'exit_code': 1}, {'exitCode': '2'}, {'is_error': True}):
            sid = json.dumps(outcome)
            args = {'tool_name': 'Bash', 'tool_input': {'command': 'compile-example'}}
            for _ in range(2):
                self.hook('PreToolUse', sid=sid, **args)
                self.hook('PostToolUse', sid=sid, tool_response=outcome, **args)
            denied = self.hook('PreToolUse', sid=sid, **args)
            self.assertEqual(denied['hookSpecificOutput']['permissionDecision'], 'deny')
            self.assertEqual(self.state(sid)['failed_streak'], 2)

    def test_failure_event_and_stderr_success(self) -> None:
        installed = json.loads((self.project / '.claude/settings.json').read_text())
        self.assertIn('PostToolUseFailure', installed['hooks'])
        args = {'tool_name': 'Bash', 'tool_input': {'command': 'compile-example'}}
        for _ in range(2):
            self.hook('PostToolUseFailure', **args, error='compiler error')
        self.assertEqual(self.state()['failed_streak'], 2)
        self.hook('PostToolUse', **args, tool_response={'exit_code': 0, 'stderr': 'warning only'})
        self.assertEqual(self.state()['failed_streak'], 0)

    def test_usage_without_step_index_batching_and_deduplication(self) -> None:
        self.append_usage('message-1')
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        self.append_usage('message-2')
        self.append_usage('message-3')
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        self.assertEqual(self.state()['idle_streak'], 3)
        self.assertEqual(self.state()['cache_drops_detected'], 3)
        with self.transcript.open('a') as stream:
            stream.write(json.dumps({'type': 'tool_result', 'content': 'done'}) + chr(10))
        self.hook('Stop', transcript_path=str(self.transcript))
        self.hook('Stop', transcript_path=str(self.transcript))
        self.assertEqual(self.state()['idle_streak'], 3)
        self.append_usage('message-3')
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        self.assertEqual(self.state()['idle_streak'], 3)
        self.assertEqual(self.state()['usage_source'], 'upstream')

    def test_usage_estimate_does_not_generate_idle_observations(self) -> None:
        self.transcript.write_text(json.dumps({'type': 'tool_result', 'content': 'x' * 300000}))
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        self.assertEqual(self.state()['usage_source'], 'estimated')
        self.assertEqual(self.state()['cache_drops_detected'], 0)
        self.assertEqual(self.state()['idle_steps_detected'], 0)

    def test_rewritten_transcript_without_message_or_step_identity(self) -> None:
        for size in (210000, 220000, 230000):
            self.transcript.write_text(json.dumps({'prompt_tokens': size, 'completion_tokens': 100}) + chr(10))
            self.hook('PostToolUse', transcript_path=str(self.transcript))
        self.assertEqual(self.state()['idle_streak'], 3)

    def test_partial_usage_does_not_hide_final_message_usage(self) -> None:
        partial = {'type': 'assistant', 'message': {'id': 'streamed-message',
                   'usage': {'input_tokens': 210000, 'cache_read_input_tokens': 0}}}
        self.transcript.write_text(json.dumps(partial) + chr(10))
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        partial['message']['usage']['output_tokens'] = 100
        with self.transcript.open('a') as stream:
            stream.write(json.dumps(partial) + chr(10))
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        self.assertEqual(self.state()['idle_streak'], 1)
        self.assertEqual(self.state()['cache_drops_detected'], 1)

    def test_responses_usage_and_nested_text(self) -> None:
        tokens = self.engine._extract_tokens_from_obj({'response': {'model': 'example', 'usage': {
            'input_tokens': 20000, 'input_tokens_details': {'cached_tokens': 15000}, 'output_tokens': 300}}})
        self.assertEqual(tokens[:3], (20000, 15000, 300))
        entries = [
            {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'Keep Python compatibility'}]}},
            {'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'thinking', 'thinking': 'private reasoning'},
                {'type': 'text', 'text': 'Verified compilation'},
                {'type': 'tool_use', 'input': {'secret': 'do not copy'}}]}},
        ]
        self.transcript.write_text(chr(10).join(json.dumps(x) for x in entries))
        users, replies = self.engine._extract_recent_context_from_transcript(str(self.transcript))
        self.assertEqual(users, ['Keep Python compatibility'])
        self.assertEqual(replies, ['Verified compilation'])

    def test_partial_transcript_line_is_not_counted_as_usage(self) -> None:
        self.append_usage('first')
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        fragment = json.dumps({'id': 'second', 'prompt_tokens': 220000, 'completion_tokens': 100})
        with self.transcript.open('a') as stream:
            stream.write(fragment[:25])
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        self.assertEqual(self.state()['idle_streak'], 1)
        with self.transcript.open('a') as stream:
            stream.write(fragment[25:] + chr(10))
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        self.assertEqual(self.state()['idle_streak'], 2)

    def test_task_cli_scaffold_uses_same_scope_as_hooks(self) -> None:
        subprocess.run([sys.executable, str(self.engine_path), 'handoff', str(self.project), 'checkpoint',
                        '--task-id', 'task-A'], env=self.env, check=True, capture_output=True)
        resumed = self.hook('SessionStart', task_id='task-A')
        self.assertIn('关键约束', json.dumps(resumed, ensure_ascii=False))
        self.assertNotIn('关键约束', json.dumps(self.hook('SessionStart', sid='wrong-task', task_id='task-B'), ensure_ascii=False))

    def test_relative_transcript_and_shell_workdir(self) -> None:
        (self.project / '.token-saver').mkdir(exist_ok=True)
        (self.project / '.token-saver/config.json').write_text(json.dumps({'mode': 'guard'}))
        nested = self.project / 'nested'
        nested.mkdir()
        (nested / 'huge.log').write_text('x' * 100000)
        blocked = self.hook('PreToolUse', tool_name='functions.exec_command',
                            tool_input={'cmd': 'cat huge.log', 'workdir': str(nested)})
        self.assertEqual(blocked.get('hookSpecificOutput', {}).get('permissionDecision'), 'deny')
        self.append_usage('relative')
        self.hook('PostToolUse', transcript_path='transcript.jsonl')
        self.assertEqual(self.state()['usage_source'], 'upstream')

    def test_handoff_requires_confirmation_and_keeps_unrelated_session_out(self) -> None:
        rt = self.project / '.token-saver'
        rt.mkdir(exist_ok=True)
        hp = rt / 'handoff.md'
        hp.write_text('# Task A: internal progress')
        self.hook('SessionStart', sid='unrelated')
        self.assertNotIn('consumed', hp.read_text())
        unrelated = self.hook('UserPromptSubmit', sid='unrelated', prompt='Build a different feature')
        self.assertNotIn('internal progress', json.dumps(unrelated))
        resumed = self.hook('UserPromptSubmit', sid='related', prompt='继续')
        self.assertIn('internal progress', json.dumps(resumed))
        self.assertIn('token-saver:consumed', hp.read_text())
        self.assertNotIn('internal progress', json.dumps(self.hook('SessionStart', sid='third')))

    def test_task_handoffs_do_not_overwrite_or_consume_each_other(self) -> None:
        for task in ('task-A', 'task-B'):
            self.append_usage(task)
            self.hook('Stop', sid='old-' + task, task_id=task, stepIdx=190, transcript_path=str(self.transcript))
        b = self.hook('SessionStart', sid='new-B', task_id='task-B')
        a = self.hook('SessionStart', sid='new-A', task_id='task-A')
        self.assertIn('old-task-B', json.dumps(b))
        self.assertIn('old-task-A', json.dumps(a))
        self.assertNotIn('old-task-B', json.dumps(a))

    def test_lock_timeout_skips_state_mutation_and_explains_degradation(self) -> None:
        if self.engine.fcntl is None:
            self.skipTest('POSIX lock contention probe')
        self.hook('SessionStart')
        path = self.project / '.token-saver/.state.json'
        before = path.read_bytes()
        with (path.parent / '.lock').open('w') as owner:
            self.engine.fcntl.flock(owner, self.engine.fcntl.LOCK_EX | self.engine.fcntl.LOCK_NB)
            payload = {'session_id': 'blocked', 'hook_event_name': 'PostToolUse', 'cwd': str(self.project)}
            proc = subprocess.run([sys.executable, str(self.engine_path)], input=json.dumps(payload), text=True,
                                  capture_output=True, env=self.env, check=True, timeout=3)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(json.loads(proc.stdout), {})
        self.assertIn('lock', proc.stderr.lower())
        self.assertIn('degraded', proc.stderr.lower())

    def test_lock_body_errors_do_not_reenter_context(self) -> None:
        with self.assertRaisesRegex(OSError, 'body failure'):
            with self.engine._file_lock(Path(self.tmp.name) / 'body.lock') as acquired:
                self.assertTrue(acquired)
                raise OSError('body failure')

    def test_report_describes_estimates(self) -> None:
        self.hook('PreToolUse', tool_name='Bash', tool_input={'command': 'git log'})
        output = subprocess.check_output([sys.executable, str(self.engine_path), 'report'], env=self.env, text=True)
        self.assertNotIn('实测节省', output)
        self.assertIn('估算', output)
        report = json.loads(subprocess.check_output([sys.executable, str(self.engine_path), 'report', '--json'], env=self.env, text=True))
        self.assertEqual(report['savings_basis'], 'counterfactual_estimate')
        self.assertIsNone(report['verified_cost_savings_usd'])

    def test_no_lock_backend_never_claims_ownership(self) -> None:
        with mock.patch.object(self.engine, 'fcntl', None), mock.patch.object(self.engine, 'msvcrt', None):
            with self.engine._file_lock(Path(self.tmp.name) / 'unsupported.lock') as acquired:
                self.assertFalse(acquired)

    def test_windows_byte_lock_branch_and_release(self) -> None:
        backend = mock.Mock()
        backend.LK_NBLCK = 1
        backend.LK_UNLCK = 0
        path = Path(self.tmp.name) / 'windows.lock'
        with mock.patch.object(self.engine, 'fcntl', None), mock.patch.object(self.engine, 'msvcrt', backend):
            with self.engine._file_lock(path) as acquired:
                self.assertTrue(acquired)
        self.assertEqual([call.args[1:] for call in backend.locking.call_args_list], [(1, 1), (0, 1)])
        self.assertEqual(path.stat().st_size, 1)

    def test_unknown_usage_and_truncated_tail_are_explicit(self) -> None:
        self.hook('SessionStart')
        status = json.loads((self.project / '.token-saver/status.json').read_text())
        self.assertEqual(status['sessions']['compat']['usage_source'], 'unknown')
        self.transcript.write_text(json.dumps({'type': 'tool_result', 'content': 'x' * 300000}) + chr(10))
        self.append_usage('visible-tail')
        self.hook('PostToolUse', transcript_path=str(self.transcript))
        self.assertEqual(self.state()['usage_source'], 'upstream')
        self.assertTrue(self.state()['usage_tail_truncated'])


if __name__ == '__main__':
    unittest.main()
