"""Offline AST tests: no credential files, Playwright import, CDP or network."""
import ast
from contextlib import ExitStack, contextmanager, redirect_stderr
from io import StringIO
from html.parser import HTMLParser
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from urllib.parse import urlsplit


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'login.sh'
EXPECTED = 'owner@example.test'
PASSWORD = 'synthetic-password'
BLOG = 'blog.example.test'
SIMPLE = 'https://accounts.kakao.com/login/simple/'
FORM = 'https://accounts.kakao.com/login/'
AUTH = 'https://blog.example.test/manage/newpost/'


class Clock:
    def __init__(self):
        self.now = 0
        self.sleeps = []
        self.on_sleep = None

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds
        if self.on_sleep:
            self.on_sleep(self.now)


class Element:
    def __init__(self, text='', visible=True, enabled=True, action=None,
                 tag='button', attrs=None):
        self.text, self.visible, self.enabled = text, visible, enabled
        self.action = action
        self.clicks = 0
        self.fills = []
        self.tag, self.attrs = tag, attrs or {}

    def is_visible(self):
        return self.visible

    def is_enabled(self):
        return self.enabled

    def inner_text(self, **kwargs):
        return self.text

    def click(self, **kwargs):
        self.clicks += 1
        if self.action:
            self.action()

    def fill(self, value, **kwargs):
        self.fills.append(value)
        if self.action:
            self.action()


class Locator:
    def __init__(self, elements):
        self.elements = elements

    def count(self):
        return len(self.elements)

    def nth(self, index):
        return self.elements[index]

    @property
    def first(self):
        return self.nth(0)

    def inner_text(self, **kwargs):
        return self.first.inner_text(**kwargs)


class ControlFixtureParser(HTMLParser):
    """Synthetic controls only; span/div boundaries model displayed profile lines.

    This is not a browser layout or Playwright selector-engine integration test.
    """
    def __init__(self, html):
        super().__init__()
        self.controls = []
        self.current = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in ('a', 'button'):
            self.current = Element(tag=tag, attrs=dict(attrs))
            self.controls.append(self.current)

    def handle_data(self, data):
        if self.current:
            self.current.text += data

    def handle_endtag(self, tag):
        if self.current and tag in ('span', 'div'):
            self.current.text += '\n'
        if tag in ('a', 'button'):
            self.current = None


def account_anchor(identifier=EXPECTED):
    return ControlFixtureParser(
        '<a class="wrap_profile" role="button"><div class="cont_profile">'
        '<span class="tit_profile">' + identifier + '</span>'
        '<span>fixture name</span></div></a>').controls[0]


class Page:
    def __init__(self, url=SIMPLE, buttons=()):
        self.url = url
        self.buttons = list(buttons)
        self.body = Element()
        self.challenges = []
        self.id = Element()
        self.password = Element()
        self.submit = Element(action=lambda: self.transition(AUTH))
        self.has_form = url == FORM
        self.main_frame = object()
        self.listeners = {}

    def on(self, event, callback):
        self.listeners[event] = callback

    def remove_listener(self, event, callback):
        assert self.listeners.pop(event) == callback

    def transition(self, url):
        self.url = url
        self.has_form = url == FORM

    def locator(self, selector):
        if selector == 'body':
            return Locator([self.body])
        if selector == 'button':
            return Locator([b for b in self.buttons if b.tag == 'button'])
        if selector == 'button, a.wrap_profile[role="button"]':
            # CSS selector lists return each matching node once.
            return Locator([b for b in self.buttons if b.tag == 'button' or (
                b.tag == 'a' and 'wrap_profile' in b.attrs.get('class', '').split()
                and b.attrs.get('role') == 'button')])
        if selector.startswith('iframe'):
            return Locator(self.challenges)
        if selector.startswith('input[placeholder'):
            return Locator([self.id] if self.has_form else [])
        if selector.startswith('input[type="password"]'):
            return Locator([self.password] if self.has_form else [])
        if selector.startswith('button[type="submit"]'):
            return Locator([self.submit])
        raise AssertionError('Unexpected selector')


class SimpleLoginTests(unittest.TestCase):
    def setUp(self):
        source = re.search(r"<< 'PYTHON_SCRIPT'\n(.*?)\nPYTHON_SCRIPT", SCRIPT.read_text(), re.S).group(1)
        tree = ast.parse(source)
        nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
        self.clock = Clock()
        with open(SCRIPT.with_name('tistory_editor_access.py')) as helper:
            self.ns = {}
            exec(compile(helper.read(), helper.name, 'exec'), self.ns)
        self.ns.update({'time': self.clock, 're': re, 'urlsplit': urlsplit,
                   'sys': sys, 'ExitStack': ExitStack, 'contextmanager': contextmanager})
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SCRIPT), 'exec'), self.ns)
        self.stopped = self.ns['LoginStopped']

    def run_login(self, page):
        self.logs = StringIO()
        with redirect_stderr(self.logs):
            self.ns['complete_kakao_login'](page, EXPECTED, PASSWORD, BLOG)

    def assert_stops(self, page):
        with self.assertRaises(self.stopped) as caught:
            self.run_login(page)
        message = str(caught.exception)
        for secret in (EXPECTED, PASSWORD, 'other@example.test', page.body.text or 'private-marker'):
            self.assertNotIn(secret, message)
        return message

    def assert_no_credentials(self, page):
        self.assertEqual(page.id.fills, [])
        self.assertEqual(page.password.fills, [])
        self.assertEqual(page.submit.clicks, 0)

    def test_actual_profile_anchor_selected_once_without_control_decoys(self):
        exact = account_anchor()
        decoys = ControlFixtureParser(
            '<a class="btn_close" role="button">계정 삭제</a>'
            '<a class="link_add" role="button">다른 계정으로 로그인</a>'
            '<button class="btn_close">계정 삭제</button>'
            '<button>다른 계정으로 로그인</button>').controls
        page = Page(buttons=decoys + [exact])
        exact.action = lambda: page.transition(FORM)
        self.run_login(page)
        self.assertEqual(exact.clicks, 1)
        self.assertTrue(all(b.clicks == 0 for b in decoys))
        self.assertEqual(page.id.fills, [EXPECTED])
        self.assertEqual(page.submit.clicks, 1)

    def test_native_role_button_is_counted_once(self):
        exact = ControlFixtureParser(
            '<button class="wrap_profile" role="button">' + EXPECTED + '</button>').controls[0]
        page = Page(buttons=[exact])
        exact.action = lambda: page.transition(AUTH)
        self.run_login(page)
        self.assertEqual(exact.clicks, 1)
        self.assert_no_credentials(page)

    def test_mixed_and_anchor_duplicate_exact_accounts_stop_immediately(self):
        for duplicate in (Element(EXPECTED), account_anchor()):
            with self.subTest(tag=duplicate.tag):
                exact = account_anchor()
                page = Page(buttons=[exact, duplicate])
                self.assert_stops(page)
                self.assertEqual((exact.clicks, duplicate.clicks), (0, 0))
                self.assertEqual(self.clock.sleeps, [])
                self.assert_no_credentials(page)

    def test_profile_anchor_ineligible_identifiers_and_states(self):
        candidates = [account_anchor(identifier) for identifier in (
            'other@example.test', 'own***@example.test', 'owner@example',
            'x' + EXPECTED, EXPECTED + '.invalid', 'Log in as ' + EXPECTED)]
        hidden, disabled = account_anchor(), account_anchor()
        hidden.visible, disabled.enabled = False, False
        for exact in candidates + [hidden, disabled]:
            with self.subTest(text=exact.text, visible=exact.visible, enabled=exact.enabled):
                page = Page(buttons=[exact])
                self.assert_stops(page)
                self.assertEqual(exact.clicks, 0)
                self.assert_no_credentials(page)

    def test_non_profile_anchors_with_exact_identifier_are_not_candidates(self):
        decoys = ControlFixtureParser(
            '<a class="btn_close" role="button">' + EXPECTED + '</a>'
            '<a class="link_add" role="button">' + EXPECTED + '</a>'
            '<a class="wrap_profile">' + EXPECTED + '</a>').controls
        page = Page(buttons=decoys)
        self.assert_stops(page)
        self.assertTrue(all(b.clicks == 0 for b in decoys))
        self.assert_no_credentials(page)

    def test_profile_anchor_delayed_render_then_enable_preserves_backoff(self):
        page = Page()
        exact = account_anchor()
        exact.enabled = False
        exact.action = lambda: page.transition(AUTH)
        def appear(now):
            if now >= 0.75:
                page.buttons = [exact]
            if now >= 1.75:
                exact.enabled = True
        self.clock.on_sleep = appear
        self.run_login(page)
        self.assertEqual(self.clock.sleeps, [0.25, 0.5, 1.0])
        self.assertEqual(exact.clicks, 1)
        self.assert_no_credentials(page)

    def test_profile_anchor_challenge_before_during_and_after_selection(self):
        for stage in ('before', 'during', 'after'):
            with self.subTest(stage=stage):
                exact = account_anchor()
                page = Page(buttons=[exact] if stage != 'during' else [])
                def challenge():
                    page.body.text = '추가 인증'
                if stage == 'before':
                    challenge()
                elif stage == 'during':
                    def appear(now):
                        page.buttons = [exact]
                        challenge()
                    self.clock.on_sleep = appear
                else:
                    def select():
                        page.transition(FORM)
                        challenge()
                    exact.action = select
                self.assertIn('사용자 인증', self.assert_stops(page))
                self.assertEqual(exact.clicks, 1 if stage == 'after' else 0)
                self.assert_no_credentials(page)

    def test_unique_exact_account_with_decoys_then_form(self):
        page = Page()
        exact = Element('Synthetic Owner\n' + EXPECTED, action=lambda: page.transition(FORM))
        decoys = [Element('other@example.test'), Element('own***@example.test'),
                  Element('다른 계정으로 로그인'), Element('계정 삭제')]
        page.buttons = decoys + [exact]
        self.run_login(page)
        self.assertEqual(exact.clicks, 1)
        self.assertTrue(all(b.clicks == 0 for b in decoys))
        self.assertEqual(page.id.fills, [EXPECTED])
        self.assertEqual(page.password.fills, [PASSWORD])
        self.assertEqual(page.submit.clicks, 1)
        self.assertEqual(page.url, AUTH)

    def test_no_matching_account_stops_without_alternate_click(self):
        page = Page(buttons=[Element('other@example.test'), Element('다른 계정으로 로그인')])
        self.assert_stops(page)
        self.assertTrue(all(b.clicks == 0 for b in page.buttons))
        self.assert_no_credentials(page)

    def test_delayed_option_insertion_selects_exact_account_once(self):
        decoy = Element('다른 계정으로 로그인')
        page = Page(buttons=[decoy])
        exact = Element('Name\n' + EXPECTED, action=lambda: page.transition(AUTH))
        self.clock.on_sleep = lambda now: setattr(page, 'buttons', [decoy, exact]) if now >= 0.75 else None
        self.run_login(page)
        self.assertEqual(self.clock.sleeps, [0.25, 0.5])
        self.assertEqual((exact.clicks, decoy.clicks), (1, 0))
        self.assert_no_credentials(page)

    def test_delayed_enabling_selects_exact_account_once(self):
        page = Page()
        exact = Element(EXPECTED, enabled=False, action=lambda: page.transition(AUTH))
        page.buttons = [exact]
        self.clock.on_sleep = lambda now: setattr(exact, 'enabled', True) if now >= 1.75 else None
        self.run_login(page)
        self.assertEqual(self.clock.sleeps, [0.25, 0.5, 1.0])
        self.assertEqual(exact.clicks, 1)
        self.assert_no_credentials(page)

    def test_delayed_ambiguous_options_stop_immediately_without_selection(self):
        page = Page()
        options = [Element(EXPECTED), Element('Name\n' + EXPECTED)]
        self.clock.on_sleep = lambda now: setattr(page, 'buttons', options)
        self.assert_stops(page)
        self.assertEqual(self.clock.sleeps, [0.25])
        self.assertTrue(all(b.clicks == 0 for b in options))
        self.assert_no_credentials(page)

    def test_challenge_during_readiness_prevents_ready_account_selection(self):
        for control in (False, True):
            with self.subTest(control=control):
                page = Page()
                exact = Element(EXPECTED)
                def appear(now):
                    page.buttons = [exact]
                    if control:
                        page.challenges = [Element()]
                    else:
                        page.body.text = '추가 인증'
                self.clock.on_sleep = appear
                self.assertIn('사용자 인증', self.assert_stops(page))
                self.assertEqual(exact.clicks, 0)
                self.assert_no_credentials(page)

    def test_redirect_during_readiness_to_form_or_authenticated(self):
        for destination in (FORM, AUTH):
            with self.subTest(destination=destination):
                exact = Element(EXPECTED, enabled=False)
                page = Page(buttons=[exact])
                def redirect(now):
                    exact.enabled = True  # 이전 화면의 버튼이 남아 있어도 선택 금지
                    page.transition(destination)
                self.clock.on_sleep = redirect
                self.run_login(page)
                self.assertEqual(exact.clicks, 0)
                if destination == FORM:
                    self.assertEqual(page.id.fills, [EXPECTED])
                    self.assertEqual(page.password.fills, [PASSWORD])
                    self.assertEqual(page.submit.clicks, 1)
                else:
                    self.assert_no_credentials(page)

    def test_challenge_on_redirect_during_readiness_stops_before_form(self):
        page = Page()
        def redirect(now):
            page.transition(FORM)
            page.body.text = 'CAPTCHA'
        self.clock.on_sleep = redirect
        self.assertIn('사용자 인증', self.assert_stops(page))
        self.assert_no_credentials(page)

    def test_readiness_deadline_exhaustion_uses_bounded_backoff(self):
        page = Page(buttons=[Element('다른 계정으로 로그인')])
        self.assert_stops(page)
        self.assertEqual(self.clock.now, 15)
        self.assertEqual(self.clock.sleeps, [0.25, 0.5] + [1.0] * 14 + [0.25])
        self.assertEqual(page.buttons[0].clicks, 0)
        self.assert_no_credentials(page)

    def test_option_arriving_at_deadline_is_not_selected(self):
        page = Page()
        exact = Element(EXPECTED, action=lambda: page.transition(AUTH))
        self.clock.on_sleep = lambda now: setattr(page, 'buttons', [exact]) if now >= 15 else None
        self.assert_stops(page)
        self.assertEqual(self.clock.now, 15)
        self.assertEqual(exact.clicks, 0)
        self.assert_no_credentials(page)

    def test_unresolved_redirect_during_readiness_keeps_original_deadline(self):
        page = Page()
        self.clock.on_sleep = lambda now: page.transition('https://accounts.kakao.com/login/loading/')
        self.assert_stops(page)
        self.assertEqual(self.clock.now, 15)
        self.assert_no_credentials(page)

    def test_multiple_exact_matches_stop(self):
        page = Page(buttons=[Element(EXPECTED), Element('Name\n' + EXPECTED)])
        self.assert_stops(page)
        self.assertTrue(all(b.clicks == 0 for b in page.buttons))
        self.assert_no_credentials(page)

    def test_hidden_disabled_masked_partial_and_substring_are_ineligible(self):
        for button in (Element(EXPECTED, visible=False), Element(EXPECTED, enabled=False),
                       Element('own***@example.test'), Element('owner@example'),
                       Element('x' + EXPECTED), Element(EXPECTED + '.invalid'),
                       Element('Log in as ' + EXPECTED), Element('owner@\nexample.test')):
            with self.subTest(text=button.text):
                page = Page(buttons=[button])
                self.assert_stops(page)
                self.assertEqual(button.clicks, 0)
                self.assert_no_credentials(page)

    def test_hidden_exact_decoy_does_not_make_visible_exact_ambiguous(self):
        page = Page()
        visible = Element(EXPECTED, action=lambda: page.transition(AUTH))
        hidden = Element(EXPECTED, visible=False)
        page.buttons = [visible, hidden]
        self.run_login(page)
        self.assertEqual((visible.clicks, hidden.clicks), (1, 0))
        self.assert_no_credentials(page)

    def test_direct_form_preserved(self):
        page = Page(FORM)
        self.run_login(page)
        self.assertEqual(page.id.fills, [EXPECTED])
        self.assertEqual(page.password.fills, [PASSWORD])
        self.assertEqual(page.submit.clicks, 1)

    def test_already_authenticated_does_not_fill(self):
        page = Page(AUTH)
        self.run_login(page)
        self.assert_no_credentials(page)

    def test_selected_account_redirects_authenticated_without_fill(self):
        page = Page()
        button = Element(EXPECTED, action=lambda: page.transition(AUTH))
        page.buttons = [button]
        self.run_login(page)
        self.assertEqual(button.clicks, 1)
        self.assert_no_credentials(page)

    def test_human_challenges_before_selection(self):
        for text in ('CAPTCHA', '2단계 인증', '추가 인증', '본인 인증', '인증번호',
                     '보안 문자', '로봇이 아닙니다', 'Two-factor authentication', 'Verification code'):
            with self.subTest(challenge=text):
                button = Element(EXPECTED)
                page = Page(buttons=[button])
                page.body.text = text
                self.assert_stops(page)
                self.assertEqual(button.clicks, 0)
                self.assert_no_credentials(page)

    def test_visible_challenge_control_before_credentials(self):
        page = Page(FORM)
        page.challenges = [Element()]
        self.assert_stops(page)
        self.assert_no_credentials(page)

    def test_hidden_challenge_control_does_not_block_form(self):
        page = Page(FORM)
        page.challenges = [Element(visible=False)]
        self.run_login(page)
        self.assertEqual(page.submit.clicks, 1)

    def test_challenge_after_account_selection_before_credentials(self):
        page = Page()
        def select():
            page.transition(FORM)
            page.body.text = '추가 인증'
        button = Element(EXPECTED, action=select)
        page.buttons = [button]
        self.assert_stops(page)
        self.assertEqual(button.clicks, 1)
        self.assert_no_credentials(page)

    def test_challenge_after_id_before_password(self):
        page = Page(FORM)
        page.id.action = lambda: setattr(page.body, 'text', 'CAPTCHA')
        self.assert_stops(page)
        self.assertEqual(page.id.fills, [EXPECTED])
        self.assertEqual(page.password.fills, [])
        self.assertEqual(page.submit.clicks, 0)

    def test_challenge_after_password_before_submit(self):
        page = Page(FORM)
        page.password.action = lambda: setattr(page.body, 'text', '2단계 인증')
        self.assert_stops(page)
        self.assertEqual(page.submit.clicks, 0)

    def test_post_submit_challenge_stops_even_on_non_login_url(self):
        page = Page(FORM)
        def submit():
            page.transition(AUTH)
            page.body.text = 'Verification code'
        page.submit.action = submit
        self.assert_stops(page)
        self.assertEqual(page.submit.clicks, 1)

    def test_challenge_url_before_form(self):
        page = Page('https://accounts.kakao.com/mfa/')
        page.has_form = True
        self.assert_stops(page)
        self.assert_no_credentials(page)

    def test_selection_without_transition_is_bounded_and_never_reselected(self):
        button = Element(EXPECTED)
        page = Page(buttons=[button])
        self.assert_stops(page)
        self.assertEqual(button.clicks, 1)
        self.assert_no_credentials(page)
        self.assertLess(self.clock.now, 15.3)

    def test_submit_without_redirect_is_bounded_and_never_resubmitted(self):
        page = Page(FORM)
        page.submit.action = None
        self.assert_stops(page)
        self.assertEqual(page.submit.clicks, 1)
        self.assertLess(self.clock.now, 15.3)
        self.assertIn('stage=form-click result=completed', self.logs.getvalue())
        self.assertIn('stage=form-request result=not-observed', self.logs.getvalue())
        self.assertIn('stage=post-submit-transition result=unconfirmed', self.logs.getvalue())
        self.assertFalse(page.listeners)

    def test_same_page_results_after_one_submit_are_redacted_even_with_http_200(self):
        for text, expected in (
                ('카카오계정 또는 비밀번호를 다시 확인해 주세요.', 'rejected'),
                ('카카오계정과 비밀번호가 일치하지 않습니다.', 'rejected'),
                ('Incorrect email or password', 'rejected'),
                ('카카오톡으로 인증해 주세요.', 'human-challenge'),
                ('비밀번호가 틀렸습니다. 추가 인증', 'human-challenge'),
                ('Additional verification required', 'human-challenge'),
                ('비밀번호 찾기', 'unconfirmed'), ('Unknown form error', 'unconfirmed'),
                ('', 'unconfirmed')):
            with self.subTest(text=text):
                self.clock = self.ns['time'] = Clock()
                page = Page(FORM)
                request = SimpleNamespace(method='POST', frame=page.main_frame,
                    url='https://accounts.kakao.com/login/authenticate?private-marker')

                def submit():
                    page.listeners['request'](request)
                    page.listeners['response'](SimpleNamespace(request=request, status=200))
                    self.clock.on_sleep = lambda now: setattr(
                        page.body, 'text', f'{text} private-marker {EXPECTED} {PASSWORD}')

                page.submit.action = submit
                message = self.assert_stops(page)
                logs = self.logs.getvalue()
                self.assertIn('stage=form-response result=observed', logs)
                self.assertEqual(logs.count('stage=post-submit-transition'), 1)
                self.assertIn('stage=post-submit-transition result=' + expected + ' ', logs)
                self.assertEqual(page.submit.clicks, 1)
                self.assertEqual(page.password.fills, [PASSWORD])
                self.assertFalse(page.listeners)
                self.assertLess(self.clock.now, 15.3)
                self.assertEqual(self.clock.now >= 15, expected == 'unconfirmed')
                for marker in (text, 'private-marker', EXPECTED, PASSWORD, FORM):
                    if marker:
                        self.assertNotIn(marker, logs + message)

    def test_tistory_login_route_accepts_only_exact_path_or_child_segments(self):
        is_login = self.ns['is_login_page']
        for url, expected in (
                (f'https://{BLOG}/auth/login', True),
                ('https://www.tistory.com/auth/login/?next=editor', True),
                ('https://fixture.tistory.com/auth/login/continue', True),
                (f'https://{BLOG}/auth/login/continue?next=editor', True),
                (f'https://{BLOG}/auth/login-other', False),
                (f'https://{BLOG}/manage/newpost?next=/auth/login/continue', False),
                ('https://fixture.tistory.com.example.test/auth/login/continue', False),
                (f'http://{BLOG}/auth/login/continue', False),
                (f'https://{BLOG}:444/auth/login/continue', False),
                ('https://accounts.kakao.com/login/', True)):
            with self.subTest(url=url):
                self.assertEqual(is_login(url, BLOG), expected)

    def test_blog_normalization_does_not_silently_change_host_identity(self):
        normalize = self.ns['normalize_blog_host']
        self.assertEqual(normalize('  '), '')
        self.assertEqual(normalize(' Blog.Example.TEST '), 'blog.example.test')
        self.assertEqual(normalize('한글.example'), 'xn--bj0bj06e.example')
        self.assertEqual(normalize('xn--fa-hia.example'), 'xn--fa-hia.example')
        for malformed in ('https://한글.example', '한글.example:443', 'user@한글.example',
                          '한글.example/path', '한글。example.test', '한글..example',
                          '한글\\.example', '한글.example.', 'faß.example', 'ａｂｃ.example',
                          'a' * 64 + '.example'):
            with self.subTest(malformed=malformed):
                self.assertIsNone(normalize(malformed))
        canonical = self.ns['canonical_editor_host']
        self.assertEqual(canonical('xn--bj0bj06e.example', '한글.example=editor.tistory.com'),
                         'editor.tistory.com')
        self.assertIsNone(canonical('fass.example', 'faß.example=editor.tistory.com'))

    def test_manage_editor_origin_and_path_boundaries(self):
        is_editor = self.ns['is_manage_editor']
        for blog, url, expected in (
                ('', 'https://www.tistory.com/manage/newpost/', True),
                ('', 'https://first-blog.tistory.com/manage/newpost/?type=post', True),
                (BLOG, AUTH, True),
                (BLOG, 'https://first-blog.tistory.com/manage/newpost/', False),
                ('', 'https://nottistory.com/manage/newpost/', False),
                (BLOG, f'https://{BLOG}:444/manage/newpost/', False),
                (BLOG, f'https://{BLOG}/manage/newpost/123', False),
                (BLOG, f'http://{BLOG}/manage/newpost/', False),
                (BLOG, f'https://user@{BLOG}/manage/newpost/', False)):
            with self.subTest(blog=blog, url=url):
                self.assertEqual(is_editor(url, blog), expected)

    def test_manage_editor_waits_for_visible_title_and_rechecks_navigation(self):
        for outcome in ('delayed-title', 'hidden-title', 'redirect'):
            with self.subTest(outcome=outcome), redirect_stderr(StringIO()):
                self.clock = self.ns['time'] = Clock()
                page = Page(AUTH)
                original_locator = page.locator

                def wait_for(*, state, timeout):
                    self.assertEqual(state, 'visible')
                    self.assertGreaterEqual(timeout, 6000)
                    self.assertLessEqual(timeout, 30000)
                    self.clock.sleep(6)
                    if outcome == 'hidden-title':
                        raise RuntimeError('private-marker')
                    if outcome == 'redirect':
                        page.transition(FORM)

                page.locator = lambda selector: (SimpleNamespace(wait_for=wait_for)
                    if selector == '#post-title-inp' else original_locator(selector))
                response = SimpleNamespace(status=200, url=AUTH)
                verify = self.ns['verify_manage_editor']
                if outcome == 'delayed-title':
                    verify(page, response, BLOG)
                    self.assertEqual(self.clock.now, 6)
                else:
                    with self.assertRaises(self.stopped) as error:
                        verify(page, response, BLOG)
                    self.assertNotIn('private-marker', str(error.exception))

    def test_json_auth_request_matches_only_the_exact_kakao_main_frame_post(self):
        page = Page(FORM)
        observer = self.ns['SubmitObservation'](page, self.clock.monotonic())
        path = '/api/v2/login/authenticate.json'
        base = 'https://accounts.kakao.com'
        with redirect_stderr(StringIO()) as logs:
            for method, url, frame in (
                    ('POST', base + path + '.extra', page.main_frame),
                    ('POST', base + '/api/v2/login/talk_tms_auth/poll.json', page.main_frame),
                    ('GET', base + path, page.main_frame),
                    ('POST', base + path, object()),
                    ('POST', 'https://accounts.kakao.com.example.test' + path, page.main_frame)):
                observer.on_request(SimpleNamespace(method=method, url=url, frame=frame))
                self.assertIsNone(observer.seen)
            request = SimpleNamespace(method='POST', url=base + path + '?private-marker',
                                      frame=page.main_frame)
            observer.on_request(request)
            observer.on_response(SimpleNamespace(request=request))
        self.assertIs(observer.seen, request)
        self.assertIn('stage=form-request result=observed', logs.getvalue())
        self.assertIn('stage=form-response result=observed', logs.getvalue())
        self.assertNotIn('private-marker', logs.getvalue())

    def test_observed_request_is_correlated_to_exact_response(self):
        for outcome in ('unrelated', 'response', 'challenge', 'redirect'):
            with self.subTest(outcome=outcome):
                self.clock = self.ns['time'] = Clock()
                page = Page(FORM)
                request = SimpleNamespace(method='POST', frame=page.main_frame,
                    url='https://accounts.kakao.com/weblogin/authenticate?private-marker')

                def submit():
                    page.listeners['request'](SimpleNamespace(method='POST', frame=object(), url=request.url))
                    page.listeners['request'](SimpleNamespace(method='POST', frame=page.main_frame,
                        url='https://accounts.kakao.com.example.test/weblogin/authenticate'))
                    page.listeners['request'](request)
                    page.listeners['response'](SimpleNamespace(request=SimpleNamespace()))
                    if outcome != 'unrelated':
                        page.listeners['response'](SimpleNamespace(request=request))
                    if outcome == 'challenge':
                        page.transition('https://accounts.kakao.com/mfa/')
                    if outcome == 'redirect':
                        page.transition(AUTH)

                page.submit.action = submit
                if outcome == 'redirect':
                    self.run_login(page)
                else:
                    self.assert_stops(page)
                log = self.logs.getvalue()
                self.assertEqual(log.count('stage=form-request result=observed'), 1)
                expected = 'not-observed' if outcome == 'unrelated' else 'observed'
                self.assertIn('stage=form-response result=' + expected, log)
                result = {'challenge': 'human-challenge', 'redirect': 'left-login'}.get(outcome, 'unconfirmed')
                self.assertIn('stage=post-submit-transition result=' + result, log)
                self.assertNotIn('private-marker', log)
                self.assertFalse(page.listeners)
                self.assertEqual(page.submit.clicks, 1)


if __name__ == '__main__':
    unittest.main()
