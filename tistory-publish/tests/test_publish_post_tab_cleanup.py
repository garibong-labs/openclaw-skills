import ast
import contextlib
import importlib.util
import io
import json
import re
import subprocess
import unittest
import warnings
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch


SCRIPT_PATH = Path(__file__).resolve().parents[1] / 'scripts' / 'publish-post.sh'
SPEC = importlib.util.spec_from_file_location(
    'owned_cleanup', SCRIPT_PATH.with_name('cdp_owned_tab_cleanup.py'))
WORKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WORKER)


def load_resave_helper():
    match = re.search(r"<< 'PYTHON_SCRIPT'\n(.*?)\nPYTHON_SCRIPT\n",
                      SCRIPT_PATH.read_text(), re.DOTALL)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', SyntaxWarning)
        tree = ast.parse(match.group(1))
    helper = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == 'republish_current_editor')
    return compile(ast.Module(body=[helper], type_ignores=[]), str(SCRIPT_PATH), 'exec')


class OwnedPageTests(unittest.TestCase):
    def test_only_capture_new_page_and_clean_after_body(self):
        session = unittest.mock.Mock()
        session.send.return_value = {'targetInfo': {'targetId': 'new-run', 'type': 'page'}}
        context = unittest.mock.Mock()
        page = context.new_page.return_value
        page.context = context
        context.new_cdp_session.return_value = session
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), patch.object(
                WORKER, 'cleanup_owned_target', return_value='closed') as clean:
            with self.assertRaisesRegex(RuntimeError, 'original error'):
                with WORKER.owned_page(context, 23456) as owned:
                    self.assertIs(owned, page)
                    context.new_cdp_session.assert_called_once_with(page)
                    session.send.assert_called_once_with('Target.getTargetInfo')
                    session.detach.assert_called_once_with()
                    clean.assert_not_called()
                    raise RuntimeError('original error')
        clean.assert_called_once_with(23456, 'new-run')
        page.close.assert_not_called()
        context.close.assert_not_called()
        self.assertEqual(stderr.getvalue(), WORKER.CLOSURE_CONFIRMED + '\n')

    def test_unavailable_or_unsafe_capture_never_selects_another_target(self):
        for info in (None, {'type': 'worker', 'targetId': 'new-run'},
                     {'type': 'page', 'targetId': '../user'}, {'type': 'page'}):
            with self.subTest(info=info):
                session = unittest.mock.Mock()
                if info is None:
                    session.send.side_effect = RuntimeError('sensitive exception')
                else:
                    session.send.return_value = {'targetInfo': info}
                context = unittest.mock.Mock()
                page = context.new_page.return_value
                page.context = context
                context.new_cdp_session.return_value = session
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), patch.object(
                        WORKER, 'cleanup_owned_target') as clean:
                    with self.assertRaises(SystemExit) as stop:
                        with WORKER.owned_page(context, 23456):
                            raise SystemExit(17)
                self.assertEqual(stop.exception.code, 17)
                clean.assert_not_called()
                page.close.assert_not_called()
                session.detach.assert_called_once_with()
                self.assertEqual(stderr.getvalue(), WORKER.CLOSURE_UNCONFIRMED + '\n')


class ResavePage:
    """Mock browser boundaries; execute the actual embedded resave implementation."""
    def __init__(self, scenario):
        self.scenario = scenario
        self.submitted = False
        self.url_reads = 0
        self.cleanup_calls = 0
        self.cleanup_error_after = 0

    def goto(self, *args, **kwargs):
        pass

    def add_script_tag(self, **kwargs):
        pass

    @property
    def url(self):
        self.url_reads += 1
        if self.scenario == 'navigation_error':
            raise RuntimeError('navigation unavailable')
        if self.scenario == 'confirmed' and self.submitted and self.url_reads >= 2:
            return 'https://example.test/manage/posts/'
        if self.scenario in ('missing_radio', 'missing_button', 'dialog_error', 'dialog_timeout'):
            return 'https://example.test/manage/posts'
        if self.scenario == 'return_url_only':
            return 'https://example.test/manage/newpost/123?returnURL=/manage/posts/'
        return 'https://example.test/manage/newpost/123'

    def evaluate(self, script):
        if 'cleanupOGResiduals' in script:
            self.cleanup_calls += 1
            if self.scenario == 'cleanup_error' and self.cleanup_calls > self.cleanup_error_after:
                raise RuntimeError('cleanup evaluation failed')
            return {}
        if 'activeEditor.save' in script:
            if self.scenario == 'editor_save_error':
                raise RuntimeError('editor save failed')
            return 'ok'
        if "? 'yes' : 'no'" in script:
            if self.scenario == 'dialog_error':
                raise RuntimeError('dialog evaluation failed')
            return 'no' if self.scenario == 'dialog_timeout' else 'yes'
        if 'input[type=radio]' in script:
            if self.scenario == 'radio_error':
                raise RuntimeError('radio click failed')
            return self.scenario != 'missing_radio'
        if "querySelectorAll('button')" in script:
            if self.scenario == 'submit_error':
                raise RuntimeError('submit failed')
            self.submitted = self.scenario != 'missing_button'
            return self.submitted
        if "? 'open' : 'closed'" in script:
            if self.scenario == 'poll_error':
                raise RuntimeError('outcome poll failed')
            return 'closed' if self.scenario == 'dialog_disappeared' else 'open'
        raise AssertionError(script)


class ResaveRegressionTests(unittest.TestCase):
    def test_public_and_private_return_behavior(self):
        code = load_resave_helper()
        scenarios = ('confirmed', 'submit_error', 'radio_error', 'missing_radio',
                     'missing_button', 'dialog_error', 'dialog_timeout',
                     'navigation_error', 'timeout', 'return_url_only',
                     'dialog_disappeared', 'poll_error', 'cleanup_error',
                     'editor_save_error', 'complete_error')
        for private in (False, True):
            for scenario in scenarios:
                with self.subTest(private=private, scenario=scenario):
                    def complete(page):
                        if scenario == 'complete_error':
                            raise RuntimeError('complete click failed')

                    ns = dict(ensure_tinymce_ready=lambda *a, **k: None,
                              click_complete_button=complete,
                              time=SimpleNamespace(sleep=lambda *a: None))
                    exec(code, ns)
                    page = ResavePage(scenario)
                    helper = ns['republish_current_editor']
                    if scenario in ('cleanup_error', 'editor_save_error', 'complete_error'):
                        with self.assertRaises(RuntimeError):
                            helper(page, private)
                    else:
                        self.assertIs(helper(page, private), not (private and scenario == 'timeout'))
                        if scenario == 'timeout':
                            self.assertEqual(page.url_reads, 20)


class FakeClock:
    def __init__(self):
        self.now = 0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeHTTP:
    def __init__(self, snapshots, close_error=None, clock=None, request_seconds=0):
        self.snapshots = iter(snapshots)
        self.last = None
        self.calls = []
        self.close_error = close_error
        self.clock = clock
        self.request_seconds = request_seconds

    def open(self, url, timeout):
        self.calls.append((url, timeout))
        self.clock.now += self.request_seconds
        if '/json/close/' in url:
            if self.close_error:
                raise self.close_error
            raw = b'Target is closing'  # Acknowledgement alone is never proof.
        else:
            self.last = next(self.snapshots, self.last)
            raw = self.last if isinstance(self.last, bytes) else json.dumps(self.last).encode()
        response = unittest.mock.MagicMock()
        body = response.__enter__.return_value
        body.read.return_value = raw
        body.headers = {'Content-Length': str(len(raw))}
        body.status = 200
        return response


class ClosureConfirmationTests(unittest.TestCase):
    user = {'id': 'user', 'type': 'page', 'url': 'https://example.test/manage/posts'}
    run_target = {'id': 'run', 'type': 'page', 'url': 'https://example.test/manage/posts'}

    def worker(self, snapshots, close_error=None, request_seconds=0):
        clock = FakeClock()
        http = FakeHTTP(snapshots, close_error, clock, request_seconds)
        with patch.object(WORKER.urllib.request, 'build_opener', return_value=http), patch.object(WORKER, 'time', clock):
            status = WORKER.close_target(9222, 'run')
        return status, http, clock

    def test_delayed_disappearance_only_closes_exact_run_and_keeps_user(self):
        status, http, clock = self.worker(
            [[self.user, self.run_target]] * 3 + [[self.user]])
        self.assertEqual(status, 'closed')
        self.assertEqual(clock.sleeps, [1.0, 2.0])
        self.assertEqual([url for url, _ in http.calls if '/close/' in url],
                         ['http://127.0.0.1:9222/json/close/run'])
        self.assertEqual(http.last, [self.user])

    def test_close_acknowledgement_without_disappearance_is_bounded_unconfirmed(self):
        status, http, clock = self.worker([[self.user, self.run_target]])
        self.assertEqual(status, 'unconfirmed')
        self.assertEqual(clock.now, 4.5)
        self.assertEqual(clock.sleeps, [1.0, 2.0, 1.5])
        self.assertEqual(len(http.calls), 5)
        self.assertTrue(all(0 < timeout <= .75 for _, timeout in http.calls))
        self.assertEqual(sum('/close/' in url for url, _ in http.calls), 1)

    def test_backoff_and_request_timeout_use_remaining_worker_deadline(self):
        status, http, clock = self.worker([[self.run_target]], request_seconds=.25)
        self.assertEqual(status, 'unconfirmed')
        self.assertEqual(clock.sleeps, [1.0, 2.0, .25])
        self.assertEqual(clock.now, 4.5)
        self.assertEqual([timeout for _, timeout in http.calls], [.75] * 4 + [.5])

    def test_lost_close_response_can_be_confirmed_by_disappearance(self):
        status, _, _ = self.worker([[self.run_target], []], TimeoutError())
        self.assertEqual(status, 'closed')

    def test_missing_mismatch_duplicate_never_close_user_tabs(self):
        for snapshot, expected in (([self.user], 'target_missing'),
                                   ([dict(self.run_target, type='worker'), self.user], 'identity_mismatch'),
                                   ([self.run_target, self.run_target], 'unconfirmed')):
            status, http, _ = self.worker([snapshot])
            self.assertEqual(status, expected)
            self.assertFalse(any('/close/' in url for url, _ in http.calls))

    def test_malformed_or_failed_confirmation_never_means_closed(self):
        for snapshot in ({}, [{}], [{'id': None}], [{'id': 'user'}],
                         [self.user, self.user], b'[', b'[]\xff'):
            status, _, _ = self.worker([[self.run_target], snapshot])
            self.assertEqual(status, 'unconfirmed')
        status, _, _ = self.worker([[self.run_target]], TimeoutError())
        self.assertEqual(status, 'unconfirmed')

    def test_parent_hard_timeout_and_worker_failure_are_nonfatal(self):
        with patch.object(WORKER.subprocess, 'run', side_effect=subprocess.TimeoutExpired('worker', 5)) as run:
            self.assertEqual(WORKER.cleanup_owned_target('9222', 'run'), 'timeout')
            self.assertEqual(run.call_args.kwargs['timeout'], 5)
        for response in (subprocess.CompletedProcess([], 0, b'closed\n'),
                         subprocess.CompletedProcess([], 1, b'closed\n'),
                         subprocess.CompletedProcess([], 0, b'unexpected\n')):
            with patch.object(WORKER.subprocess, 'run', return_value=response):
                self.assertEqual(WORKER.cleanup_owned_target('9222', 'run'),
                                 'closed' if response.returncode == 0 and response.stdout == b'closed\n' else 'unconfirmed')


if __name__ == '__main__':
    unittest.main()
