"""Run the real shell entry points with a synthetic browser and CDP responses."""

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / 'scripts'
FIXTURE = HERE / 'fixtures' / 'owned_tab_script_fixture.py'
CONFIRMED = 'Run tab cleanup: target disappearance confirmed'
UNCONFIRMED = 'Run tab cleanup: closure unconfirmed'


class ScriptWiringTests(unittest.TestCase):
    def invoke(self, script, scenario, *, proxy_env=None, cdp_port='24680', editor_pair=None, idn=False):
        with tempfile.TemporaryDirectory(prefix='tistory-tab-fixture-') as tmp:
            root = Path(tmp)
            suffix = uuid4().hex + '.example.test'
            blog_input = ('한글-' if idn else 'fixture-') + suffix
            blog = blog_input.encode('idna').decode('ascii')
            lock = Path(f'/tmp/tistory-publish-{blog}.lock')
            self.addCleanup(lock.unlink, missing_ok=True)
            self.post = f'https://{blog}/123'
            python = root / 'python3'
            python.write_text(f'#!/bin/bash\nexec {shlex.quote(sys.executable)} '
                              f'{shlex.quote(str(FIXTURE))} "$@"\n')
            python.chmod(0o700)
            preexisting_url = f'https://{blog}/manage/' + (
                'newpost/?type=post' if scenario == 'legacy-reuse' or script != 'publish.sh'
                else 'posts/')
            before = [{'id': 'user', 'type': 'page', 'url': preexisting_url,
                       'title': 'fixture-sensitive-metadata'}]
            (root / 'targets').write_text(json.dumps(before))
            args = ['--blog', blog_input, '--cdp-port', cdp_port]
            if script == 'login.sh':
                credential = root / 'synthetic.json'
                if scenario != 'login-missing-credential':
                    credential.write_text('{"email":"synthetic@example.test","password":"synthetic-test"}')
                args += ['--cred-file', str(credential)]
            else:
                body = root / 'body.html'
                body.write_text('<p>' + 'a' * 150 + '</p>')
                args += ['--title', 'Fixture post', '--category', 'Fixture',
                         '--body-file', str(body)]
                if scenario.startswith('mk-'):
                    banner = root / 'banner.jpg'
                    banner.touch()
                    args += ['--template', 'mk-review', '--banner', str(banner),
                             '--mk-article-images', '--image-evidence-dir', str(root / 'evidence')]
                elif script == 'publish-post.sh':
                    args += ['--template', 'simple-post']
            env = {
                'PATH': str(root) + ':/usr/bin:/bin',
                'TMPDIR': tmp,
                'PYTHONIOENCODING': 'utf-8',
                'PYTHONDONTWRITEBYTECODE': '1',
                'TAB_TEST_ROOT': tmp,
                'TAB_TEST_BLOG': blog,
                'TAB_TEST_PORT': '24680',
                'TAB_TEST_SCENARIO': scenario,
                'ALLOW_DIRECT_TISTORY_PUBLISH': '1',
            }
            if scenario.startswith('publisher-recovery-'):
                env['TISTORY_LOGIN_CRED_FILE'] = str(root / 'synthetic.json')
                if scenario.startswith('publisher-recovery-nested-'):
                    (root / 'synthetic.json').write_text('{"id":"synthetic-id","pw":"synthetic-value"}')
            env.update(proxy_env or {})
            if editor_pair is not None:
                env['TISTORY_EDITOR_HOST_PAIR'] = editor_pair.format(blog=blog, unicode_blog=blog_input)
            proc = subprocess.run(['/bin/bash', str(SCRIPTS / script), *args], env=env,
                                  cwd=tmp, text=True, encoding='utf-8', capture_output=True,
                                  timeout=15)
            events_path = root / 'events'
            self.events = [json.loads(line) for line in events_path.read_text().splitlines()
                           ] if events_path.exists() else []
            self.before = before
            self.after = json.loads((root / 'targets').read_text())
            self.result = [json.loads(line) for line in proc.stdout.splitlines()
                           if line.startswith('{"success"')]
            self.stderr = proc.stderr
            self.cleanup_lines = [line for line in proc.stderr.splitlines()
                                  if line.startswith('Run tab cleanup:')]
            self.assertFalse(self.matching('forbidden'))
            self.assertNotIn('fixture-sensitive-metadata', proc.stdout + proc.stderr)
            return proc

    def matching(self, kind):
        return [event[1:] for event in self.events if event[0] == kind]

    def index(self, kind, *details):
        return next(i for i, entry in enumerate(self.events)
                    if entry[:1 + len(details)] == [kind, *details])

    def assert_owned_cleanup(self, *ids):
        self.assertEqual(self.matching('capture'), [[target] for target in ids])
        self.assertEqual(self.matching('detach'), [[target] for target in ids])
        self.assertCountEqual([entry[0] for entry in self.matching('close')], ids)
        self.assertEqual(self.after, self.before)
        self.assertEqual(self.cleanup_lines, [CONFIRMED] * len(ids))
        for target in ids:
            self.assertLess(self.index('create', target), self.index('capture', target))
            self.assertLess(self.index('capture', target), self.index('goto', target))
            disconnect = next(i for i, entry in enumerate(self.events)
                              if i > self.index('create', target) and entry[0] == 'disconnect')
            self.assertLess(self.index('close', target), disconnect)

    def test_login_already_authenticated_and_expected_errors(self):
        for scenario, status, message in (
                ('already-login', 0, '이미 로그인됨'),
                ('login-challenge', 1, '사용자 인증이 필요합니다'),
                ('login-form-error', 1, '로그인 자동화를 완료하지 못했습니다'),
                ('login-post-recovery-challenge', 1, '사용자 인증이 필요합니다')):
            with self.subTest(scenario=scenario):
                proc = self.invoke('login.sh', scenario)
                self.assertEqual(proc.returncode, status, proc.stderr)
                self.assertIn(message, proc.stdout)
                self.assertNotIn('fixture-sensitive-metadata', proc.stdout + proc.stderr)
                self.assertEqual(self.matching('login_result'), [[True]])
                self.assertLess(self.index('login_result'), self.index('close', 'owned-1'))
                self.assert_owned_cleanup('owned-1')

    def test_login_missing_credential_does_not_log_path_or_start_driver(self):
        proc = self.invoke('login.sh', 'login-missing-credential')
        self.assertEqual(proc.returncode, 1)
        self.assertIn('자격증명 파일 없음', proc.stdout)
        self.assertNotIn('synthetic.json', proc.stdout + proc.stderr)
        self.assertFalse(self.events)

    def test_login_unreadable_credential_is_redacted_before_driver_start(self):
        proc = self.invoke('login.sh', 'login-unreadable-credential')
        self.assertEqual(proc.returncode, 1)
        self.assertIn('자격증명 파일을 읽을 수 없음', proc.stdout)
        self.assertNotIn('synthetic.json', proc.stdout + proc.stderr)
        self.assertNotIn('synthetic read failure', proc.stdout + proc.stderr)
        self.assertEqual(self.events, [['login_result', True]])

    def test_login_navigation_failure_is_redacted_and_still_closes_owned_tab(self):
        proc = self.invoke('login.sh', 'login-goto-error')
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn('fixture navigation failure', proc.stderr)
        self.assertIn('stage=initial-navigation result=unconfirmed', proc.stderr)
        self.assert_owned_cleanup('owned-1')

    def test_login_requires_verified_editor_before_or_after_recovery(self):
        for scenario in ('login-editor-marker-missing', 'login-editor-denied',
                         'login-wrong-origin', 'login-post-recovery-marker-missing',
                         'login-post-recovery-denied', 'login-post-recovery-success'):
            with self.subTest(scenario=scenario):
                proc = self.invoke('login.sh', scenario)
                success = scenario == 'login-post-recovery-success'
                expected_code = 0 if success else (42 if scenario.startswith('login-post-recovery') else 1)
                self.assertEqual(proc.returncode, expected_code, proc.stderr)
                self.assertIn('stage=manage-screen result=' + ('verified' if success else 'unconfirmed'), proc.stderr)
                self.assertEqual('로그인 성공' in proc.stdout, success)
                self.assertNotIn('private-marker', proc.stdout + proc.stderr)
                self.assertNotIn('이미 로그인됨', proc.stdout)
                self.assert_owned_cleanup('owned-1')

    def test_login_custom_editor_only_accepts_the_configured_pair(self):
        for scenario, pair, success in (
                ('login-custom-editor', '{blog}=fixture-canonical.tistory.com', True),
                ('login-post-recovery-custom', '{blog}=fixture-canonical.tistory.com', True),
                ('login-custom-editor', None, False),
                ('login-custom-editor', 'different.example.test=fixture-canonical.tistory.com', False),
                ('login-custom-editor', '{blog}=unrelated.tistory.com', False),
                ('login-custom-editor', '{blog}=fixture-canonical.tistory.com.example.test', False)):
            with self.subTest(scenario=scenario, pair=pair):
                proc = self.invoke('login.sh', scenario, editor_pair=pair)
                self.assertEqual(proc.returncode, 0 if success else 1, proc.stderr)
                self.assertIn('stage=manage-screen result=' +
                              ('verified' if success else 'unconfirmed'), proc.stderr)
                self.assertNotIn('private-marker', proc.stdout + proc.stderr)
                self.assert_owned_cleanup('owned-1')

    def test_idn_login_and_publisher_use_the_same_editor_host(self):
        pair = '{unicode_blog}=fixture-canonical.tistory.com'
        for script, scenario, editor_pair in (
                ('login.sh', 'login-post-recovery-success', None),
                ('login.sh', 'login-post-recovery-custom', pair),
                ('publish-post.sh', 'publisher-recovery-verified', None),
                ('publish-post.sh', 'publisher-recovery-paired', pair)):
            with self.subTest(script=script, scenario=scenario):
                proc = self.invoke(script, scenario, editor_pair=editor_pair, idn=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertTrue(self.matching('goto')[0][1].startswith('https://xn--'))
                if script == 'publish-post.sh':
                    self.assertEqual(self.matching('login_helper'), [[]])
                    self.assert_owned_cleanup('owned-1', 'owned-2', 'owned-3')
                else:
                    self.assert_owned_cleanup('owned-1')

    def test_publisher_rechecks_both_supported_results_on_new_owned_tab(self):
        pair = '{blog}=fixture-canonical.tistory.com'
        for outcome, editor_pair, accepted, rechecked in (
                ('verified', None, True, True), ('paired', pair, True, True),
                ('unmapped', None, False, True), ('split-host', pair, False, True),
                ('still-login', None, False, True), ('wrong-path', None, False, True),
                ('denied', None, False, True), ('hidden-title', None, False, True),
                ('drift', None, False, True), ('tinymce-drift', None, False, True),
                ('challenge', None, False, True), ('timeout', None, False, True),
                ('reentry-alarm', None, False, True),
                ('verified-hidden-title', None, False, True), ('no-tinymce', None, False, True),
                ('helper-timeout', None, False, False),
                ('auth-failure', None, False, False), ('unknown-status', None, False, False)):
            with self.subTest(outcome=outcome):
                proc = self.invoke('publish-post.sh', f'publisher-recovery-{outcome}',
                                   editor_pair=editor_pair)
                self.assertEqual(proc.returncode, 0 if accepted else 1, proc.stderr)
                self.assertEqual(self.matching('login_helper'), [[]])
                editor_gotos = [(tab, url) for tab, url in self.matching('goto')
                                if '/manage/newpost/' in url]
                editors = ['owned-1', 'owned-2'] if rechecked else ['owned-1']
                self.assertEqual([tab for tab, _ in editor_gotos], editors)
                self.assertEqual(self.matching('dialog_handled'), [[tab] for tab in editors])
                self.assertEqual(self.matching('attach'), [[15000]] * len(editors))
                if outcome == 'reentry-alarm':
                    self.assertEqual(self.matching('reentry_deadline'), [[110]])
                self.assertEqual(self.matching('submit'), [['owned-2']] if accepted else [])
                self.assertLess(self.index('disconnect'), self.index('login_helper'))
                self.assert_owned_cleanup(*(editors + (['owned-3'] if accepted else [])))
                if not accepted:
                    self.assertEqual(self.result[-1]['success'], False)
                    if rechecked:
                        self.assertEqual(self.result[-1]['error'], 'publish/recovered-editor-unconfirmed')
                    else:
                        self.assertEqual(self.result[-1]['error'], 'publish/login-recovery-failed')

    def test_nested_login_script_exclusively_owns_driver_until_helper_exits(self):
        for outcome, code in [('success', 0), ('denied', 42), ('rejection', 1)]:
            with self.subTest(outcome=outcome):
                proc = self.invoke('publish-post.sh', 'publisher-recovery-nested-' + outcome,
                                   proxy_env={'TISTORY_CDP_CONNECT_TIMEOUT_MS': '4321'})
                accepted = code != 1
                self.assertEqual(proc.returncode, 0 if accepted else 1, proc.stderr)
                self.assertEqual(self.matching('helper_done'), [[code]])
                self.assertEqual(self.matching('attach'), [[4321], [30000]] + ([[4321]] if accepted else []))
                self.assertEqual(self.matching('password_submit'), [['owned-2']])
                self.assertEqual(self.matching('submit'), [['owned-3']] if accepted else [])
                timeline = [entry[0] for entry in self.events if entry[0] in (
                    'driver_start', 'attach', 'dialog', 'disconnect', 'login_helper',
                    'helper_done', 'password_submit', 'close', 'submit', 'result')]
                self.assertEqual(timeline, [
                    'driver_start', 'attach', 'dialog', 'close', 'disconnect', 'login_helper',
                    'driver_start', 'attach', 'password_submit', 'close', 'disconnect', 'helper_done',
                ] + (['driver_start', 'attach', 'dialog', 'close', 'submit', 'result', 'close',
                      'disconnect'] if accepted else ['result']))
                self.assertTrue(all(held for _, _, held in self.matching('close')))
                self.assert_owned_cleanup(*['owned-' + str(i) for i in range(1, 5 if accepted else 3)])
                if not accepted:
                    self.assertIn('stage=post-submit-transition result=rejected', proc.stderr)

    def test_failed_handoff_never_runs_helper_or_retries(self):
        for outcome in ('no-capture', 'ack-only', 'disconnect-error', 'disconnect-timeout'):
            with self.subTest(outcome=outcome):
                proc = self.invoke('publish-post.sh', 'publisher-recovery-' + outcome)
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertEqual(self.matching('login_helper'), [])
                self.assertEqual(self.matching('submit'), [])
                self.assertEqual(self.matching('attach'), [[15000]])
                self.assertEqual(self.matching('disconnect'), [[]])
                disconnected = outcome.startswith('disconnect-')
                self.assertEqual(self.result[-1]['error'], 'publish/cdp-disconnect-failed'
                                 if disconnected else 'publish/login-tab-cleanup-unconfirmed')
                self.assertEqual(self.cleanup_lines, [CONFIRMED if disconnected else UNCONFIRMED])
                self.assertEqual([row[0] for row in self.matching('close')],
                                 [] if outcome == 'no-capture' else ['owned-1'])
                self.assertEqual(self.after[:1], self.before)

    def test_failed_fresh_attach_or_tab_and_duplicate_guard(self):
        for outcome, error in [('reattach-error', 'publish/cdp-attach-failed'),
                               ('new-page-error', 'publish/recovered-editor-unconfirmed'),
                               ('new-no-capture', 'publish/recovered-editor-unconfirmed'),
                               ('duplicate', 'duplicate preflight failed')]:
            with self.subTest(outcome=outcome):
                proc = self.invoke('publish-post.sh', 'publisher-recovery-' + outcome)
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertIn(error, self.result[-1]['error'])
                self.assertEqual(self.matching('attach'), [[15000], [15000]])
                self.assertEqual(self.matching('disconnect'), [[], []])
                self.assertEqual(self.matching('login_helper'), [[]])
                self.assertEqual(self.matching('submit'), [])
                self.assertEqual(self.matching('diagnose'), [[5]] if outcome == 'reattach-error' else [])
                if outcome == 'duplicate':
                    self.assert_owned_cleanup('owned-1', 'owned-2', 'owned-3')
                else:
                    self.assertEqual([row[0] for row in self.matching('close')], ['owned-1'])
                    self.assertEqual(len(self.matching('goto')), 1)
                    self.assertEqual(self.after[:1], self.before)

    def test_login_driver_exempts_only_its_cdp_endpoint(self):
        endpoint = '127.0.0.1:24680'
        proxy = {'HTTP_PROXY': 'http://proxy.example.test:8080',
                 'https_proxy': 'http://proxy.example.test:8081',
                 'ALL_PROXY': 'http://proxy.example.test:8082'}
        for before, after in (
                ({}, {'NO_PROXY': endpoint}),
                ({'no_proxy': '', 'NO_PROXY': '.example.test localhost'},
                 {'no_proxy': '', 'NO_PROXY': '.example.test localhost,' + endpoint}),
                ({'no_proxy': '.example.test,127.0.0.1:12345', 'NO_PROXY': '*',
                  'npm_config_no_proxy': 'internal.example.test',
                  'NPM_CONFIG_NO_PROXY': 'upper.example.test'},
                 {'no_proxy': '.example.test,127.0.0.1:12345,' + endpoint, 'NO_PROXY': '*',
                  'npm_config_no_proxy': 'internal.example.test,' + endpoint,
                  'NPM_CONFIG_NO_PROXY': 'upper.example.test,' + endpoint}),
                ({'no_proxy': endpoint, 'NPM_CONFIG_NO_PROXY': '*'},
                 {'no_proxy': endpoint, 'NPM_CONFIG_NO_PROXY': '*'})):
            with self.subTest(before=before):
                proc = self.invoke('login.sh', 'login-proxy', proxy_env={**proxy, **before})
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(self.matching('driver_proxy_env'), [[{**proxy, **after}]])
                self.assert_owned_cleanup('owned-1')

    def test_login_rejects_invalid_ports_without_starting_driver(self):
        for port in ('65536', '0', '24680@other.example.test', '24680/extra'):
            with self.subTest(port=port):
                proc = self.invoke('login.sh', 'login-proxy', cdp_port=port)
                self.assertEqual(proc.returncode, 1)
                self.assertIn('--cdp-port must be 1..65535', proc.stderr)
                self.assertEqual(self.events, [])

    def test_login_normalizes_decimal_cdp_port(self):
        proc = self.invoke('login.sh', 'login-proxy', cdp_port='02468',
                           proxy_env={'TAB_TEST_PORT': '2468'})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.matching('driver_proxy_env'), [[{'NO_PROXY': '127.0.0.1:2468'}]])
        self.assert_owned_cleanup('owned-1')

    def test_current_success_after_management_page_and_public_verification(self):
        proc = self.invoke('publish-post.sh', 'success')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.result[-1]['postUrl'], self.post)
        self.assertEqual(self.matching('submit'), [['owned-1']])
        self.assertLess(self.index('close', 'owned-2'), self.index('submit'))
        self.assertLess(self.index('verify_public'), self.index('result'))
        self.assertLess(self.index('result'), self.index('close', 'owned-1'))
        self.assertTrue(self.matching('result')[-1][1])
        self.assertTrue(all(held for _, _, held in self.matching('close')))
        self.assert_owned_cleanup('owned-1', 'owned-2')

    def test_current_unwinds_failures_and_keeps_duplicate_guard(self):
        for scenario, ids, error in (
                ('editor-fail', ('owned-1',), 'helper JS injection failed'),
                ('duplicate', ('owned-1', 'owned-2'), 'duplicate preflight failed'),
                ('exception', ('owned-1',), None)):
            with self.subTest(scenario=scenario):
                proc = self.invoke('publish-post.sh', scenario)
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertEqual(self.matching('submit'), [])
                if error:
                    self.assertIn(error, self.result[-1]['error'])
                    self.assertLess(self.index('result'), self.index('close', 'owned-1'))
                else:
                    self.assertIn('fixture editor failure', proc.stderr)
                self.assert_owned_cleanup(*ids)

    def test_current_post_submit_failure_keeps_original_result_and_never_resubmits(self):
        for scenario, error in (('public-fail', 'public_body_empty'),
                                ('target-closed', 'publish/target-closed')):
            with self.subTest(scenario=scenario):
                proc = self.invoke('publish-post.sh', scenario)
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertEqual(self.result[-1]['error'], error)
                if scenario == 'public-fail':
                    self.assertEqual(self.result[0]['postUrl'], self.post)
                self.assertEqual(self.matching('submit'), [['owned-1']])
                self.assertTrue(all(flushed for _, flushed in self.matching('result')))
                self.assertLess(self.index('result'), self.index('close', 'owned-1'))
                self.assert_owned_cleanup('owned-1', 'owned-2')

    def test_current_gap_probe_is_cleaned_on_return_and_exception(self):
        for scenario, status in (('probe', 0), ('probe-error', 1)):
            with self.subTest(scenario=scenario):
                proc = self.invoke('publish-post.sh', scenario)
                self.assertEqual(proc.returncode, status, proc.stderr)
                self.assertEqual(self.matching('probe'), [['owned-3']])
                self.assertLess(self.index('probe'), self.index('close', 'owned-3'))
                self.assertLess(self.index('close', 'owned-3'), self.index('close', 'owned-1'))
                self.assertEqual(self.matching('submit'), [['owned-1']])
                self.assertEqual(self.matching('resave'), [['owned-1']])
                self.assert_owned_cleanup('owned-1', 'owned-2', 'owned-3')

    def test_mk_post_submit_failure_persists_known_or_unknown_identity_before_close(self):
        for scenario, known in (('mk-known', True), ('mk-unknown', False)):
            with self.subTest(scenario=scenario):
                proc = self.invoke('publish-post.sh', scenario)
                self.assertEqual(proc.returncode, 1, proc.stderr)
                result, = self.result
                self.assertFalse(result['success'])
                self.assertTrue(result['submitted'])
                self.assertFalse(result['automaticRetryAllowed'])
                self.assertEqual(result['postUrl'], self.post if known else None)
                self.assertEqual(result['postId'], '123' if known else None)
                self.assertEqual(result['phase'], 'public' if known else 'submit')
                self.assertEqual(self.matching('submit'), [['owned-1']])
                self.assertEqual(self.matching('resave'), [])
                self.assertIn(['owned-1', result, True], self.matching('close'))
                self.assertLess(self.index('result', result, True), self.index('close', 'owned-1'))
                self.assert_owned_cleanup('owned-1', 'owned-2')

    def test_legacy_verification_before_close_and_reused_tab_stays_open(self):
        for scenario in ('legacy-warning', 'legacy-reuse'):
            with self.subTest(scenario=scenario):
                proc = self.invoke('publish.sh', scenario)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertTrue(self.result[-1]['success'])
                self.assertLess(self.index('verify_public'), self.index('result'))
                if scenario == 'legacy-reuse':
                    self.assertIsNone(self.result[-1].get('warning'))
                    self.assertEqual(self.matching('submit'), [['user']])
                    self.assertEqual(self.matching('create'), [])
                    self.assertEqual(self.matching('capture'), [])
                    self.assertEqual(self.matching('close'), [])
                    self.assertEqual(self.after, self.before)
                else:
                    self.assertEqual(self.result[-1]['warning'], 'public_body_empty')
                    self.assertLess(self.index('result'), self.index('close', 'owned-1'))
                    self.assert_owned_cleanup('owned-1')

    def test_legacy_new_page_also_closes_on_failure_and_exception(self):
        for scenario in ('editor-fail', 'exception'):
            with self.subTest(scenario=scenario):
                proc = self.invoke('publish.sh', scenario)
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertEqual(self.matching('submit'), [])
                self.assert_owned_cleanup('owned-1')

    def test_unconfirmed_cleanup_has_bounded_requests_and_fixed_diagnostic(self):
        for scenario, closes, list_calls, remaining in (
                ('unknown-owner', 0, 0, 2), ('disconnected', 0, 1, 2),
                ('malformed-before', 0, 1, 2), ('malformed-after', 1, 2, 1),
                ('ack-only', 1, 4, 2)):
            with self.subTest(scenario=scenario):
                proc = self.invoke('login.sh', scenario)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(self.cleanup_lines, [UNCONFIRMED])
                self.assertNotIn('fixture-sensitive-metadata', proc.stdout + proc.stderr)
                self.assertEqual(len(self.matching('close')), closes)
                self.assertEqual(len(self.matching('list')), list_calls)
                self.assertEqual(len(self.after), remaining)
                self.assertEqual(self.after[:1], self.before)
