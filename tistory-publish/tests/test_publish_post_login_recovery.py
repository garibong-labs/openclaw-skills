import ast
import contextlib
import io
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import warnings


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'publish-post.sh'
CLOSURE_CONFIRMED = 'Run tab cleanup: target disappearance confirmed'
CLOSURE_UNCONFIRMED = 'Run tab cleanup: closure unconfirmed'


def load_recovery(proc, blog='blog.example.test'):
    source = SCRIPT.read_text().split("<< 'PYTHON_SCRIPT'\n", 1)[1].rsplit('\nPYTHON_SCRIPT', 1)[0]
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', SyntaxWarning)
        tree = ast.parse(source)
    helper = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == 'run_login_recovery')
    run = Mock(return_value=proc, side_effect=proc if isinstance(proc, Exception) else None)
    namespace = dict(
        os=SimpleNamespace(environ={'TISTORY_LOGIN_CRED_FILE': 'fixture.cred',
                                    'TISTORY_LOGIN_SCRIPT': 'fixture.sh'}),
        subprocess=SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired),
        BLOG=blog, CDP_PORT='23456', re=re, sys=sys,
        EDITOR_UNCONFIRMED_EXIT=42,
        EDITOR_UNCONFIRMED_MESSAGE='❌ 로그인 화면을 벗어났지만 티스토리 편집기 확인이 완료되지 않았습니다.',
        CLOSURE_CONFIRMED=CLOSURE_CONFIRMED, CLOSURE_UNCONFIRMED=CLOSURE_UNCONFIRMED,
        log=lambda message: print(message, file=sys.stderr),
    )
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(SCRIPT), 'exec'), namespace)
    return namespace['run_login_recovery'], run


class LoginRecoveryTests(unittest.TestCase):
    def invoke(self, returncode, stdout, stderr):
        return self.invoke_mock(subprocess.CompletedProcess([], returncode, stdout, stderr))

    def invoke_mock(self, proc):
        recovery, run = load_recovery(proc)
        parent_stdout, parent_stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(parent_stdout), contextlib.redirect_stderr(parent_stderr):
            result = recovery()
        run.assert_called_once_with(
            ['bash', 'fixture.sh', '--cred-file', 'fixture.cred', '--blog', 'blog.example.test',
             '--cdp-port', '23456'], text=True, capture_output=True, timeout=240,
        )
        self.assertEqual(parent_stdout.getvalue(), '')
        return result, parent_stderr.getvalue().splitlines()

    def test_slow_helper_can_finish_without_retrying_under_the_bounded_budget(self):
        helper_duration = 195  # Simulated CDP setup + login + editor proof + cleanup.
        recovery, run = load_recovery(None)

        def complete_or_timeout(command, *, timeout, **kwargs):
            if timeout < helper_duration:
                raise subprocess.TimeoutExpired(command, timeout)
            return subprocess.CompletedProcess(command, 0, 'login verified', '')

        run.side_effect = complete_or_timeout
        self.assertEqual(recovery(), ('verified', ''))
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs['timeout'], 240)

    def test_diagnostics_and_cleanup_survive_a_normal_summary(self):
        for returncode, outcome, closure in ((0, 'verified', CLOSURE_CONFIRMED),
                                             (1, 'unconfirmed', CLOSURE_UNCONFIRMED)):
            with self.subTest(returncode=returncode):
                stages = ['Tistory login: stage=form-click result=completed elapsed_ms=0',
                          'Tistory login: stage=form-response result=not-observed elapsed_ms=412',
                          f'Tistory login: stage=manage-screen result={outcome} elapsed_ms=12']
                expected = stages + [closure]
                result, logged = self.invoke(returncode, 'login summary\n', '\n'.join(expected))
                self.assertEqual(result, ('verified' if returncode == 0 else 'failed', ''))
                self.assertEqual(logged, expected)

    def test_only_exact_post_submit_codes_pass_and_stdout_is_never_reflected(self):
        for code in ('rejected', 'human-challenge', 'unconfirmed', 'left-login'):
            with self.subTest(code=code):
                stage = f'Tistory login: stage=post-submit-transition result={code} elapsed_ms=23'
                invalid = [stage + ' private-marker', stage.replace(code, 'other'),
                           stage.replace('post-submit-transition', 'form-request'),
                           'private-marker\v' + stage, stage.replace('23', '-1')]
                result, logged = self.invoke(1, 'https://example.test/private-marker',
                                             '\n'.join(invalid + [stage]))
                self.assertEqual(logged, [stage])
                self.assertNotIn('private-marker', str(result))
                self.assertEqual(result[0], 'failed')

    def test_stderr_fallback_never_copies_unrecognized_lines(self):
        stage = 'Tistory login: stage=post-submit-transition result=human-challenge elapsed_ms=22'
        invalid = ['fixture traceback', stage + ' metadata=fixture', stage + '\x1b[0m',
                   stage.replace('post-submit-transition', 'unknown-stage'),
                   stage.replace('post-submit-transition', 'form-response'),
                   stage.replace('22', '２２'), stage.replace('22', '1234567890')]
        result, logged = self.invoke(1, '', '\n'.join(invalid + [stage, CLOSURE_UNCONFIRMED]))
        self.assertEqual(result, ('failed', 'login helper wrote unrecognized stderr'))
        self.assertEqual(logged, [stage, CLOSURE_UNCONFIRMED])

    def test_no_summary_does_not_duplicate_recognized_lines(self):
        stage = 'Tistory login: stage=initial-login-state result=unconfirmed elapsed_ms=1'
        result, logged = self.invoke(1, '', stage + '\n')
        self.assertEqual(result, ('failed', ''))
        self.assertEqual(logged, [stage])

    def test_timeout_forwards_only_complete_allowlisted_stderr_lines(self):
        stages = ['Tistory login: stage=form-click result=completed elapsed_ms=0',
                  'Tistory login: stage=form-response result=not-observed elapsed_ms=412']
        partial_stage = 'Tistory login: stage=manage-screen result=unconfirmed elapsed_ms=1'
        stderr = (f'{stages[0]}\r\nfixture.cred\v{partial_stage}\n{CLOSURE_CONFIRMED}\n'
                  f'{CLOSURE_UNCONFIRMED}\n{stages[1]}\n{partial_stage}')
        byte_stderr = stderr.encode('ascii').replace(b'fixture.cred', b'fixture.cred\xff')
        for captured in (stderr, byte_stderr):
            with self.subTest(capture_type=type(captured)):
                error = subprocess.TimeoutExpired(
                    ['bash', 'fixture.sh', '--cred-file', 'fixture.cred'], 240,
                    output=stages[0] + '\n', stderr=captured,
                )
                result, logged = self.invoke_mock(error)
                self.assertEqual(result, ('failed', 'login helper timed out'))
                self.assertEqual(logged, stages)

    def test_timeout_without_stderr_ignores_partial_stdout(self):
        error = subprocess.TimeoutExpired(['bash', 'fixture.sh', '--cred-file', 'fixture.cred'],
                                          180, output=b'fixture summary\n')
        result, logged = self.invoke_mock(error)
        self.assertEqual(result, ('failed', 'login helper timed out'))
        self.assertEqual(logged, [])

    def test_other_helper_exception_has_fixed_diagnostic(self):
        result, logged = self.invoke_mock(OSError('could not open fixture.cred'))
        self.assertEqual(result, ('failed', 'login helper execution failed'))
        self.assertEqual(logged, [])

    def test_unconfirmed_exit_requires_explicit_blog_and_exact_final_marker(self):
        marker = '❌ 로그인 화면을 벗어났지만 티스토리 편집기 확인이 완료되지 않았습니다.'
        for blog, summary, expected in (
                ('blog.example.test', 'private-marker\n' + marker + '\n', 'editor-unconfirmed'),
                ('', marker, 'failed'),
                ('blog.example.test', 'private-marker\v' + marker, 'failed'),
                ('blog.example.test', marker + '\nprivate-marker', 'failed')):
            with self.subTest(blog=blog, summary=summary):
                recovery, run = load_recovery(subprocess.CompletedProcess([], 42, summary, ''), blog)
                outcome, detail = recovery()
                self.assertEqual(outcome, expected)
                self.assertNotIn('private-marker', detail)
                run.assert_called_once()
