"""Only synthetic state, media buffers, and a contract fake. No browser startup."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
SPEC = importlib.util.spec_from_file_location('adapter', SCRIPTS / 'daum-post-v1.py')
adapter = importlib.util.module_from_spec(SPEC)
with patch.object(sys, 'path', [str(SCRIPTS)] + sys.path):
    SPEC.loader.exec_module(adapter)
    import daum_browser_v1 as transport

BLOG = 'fixture.tistory.com'
CATEGORY = 'Examples/Briefing'
PORT = 49151
ENV = {'DAUM_PUBLISH_FIRST': '1', 'DAUM_TRENDS_TISTORY_BLOG': BLOG,
       'DAUM_TRENDS_TISTORY_CATEGORY': CATEGORY, 'TISTORY_CDP_PORT': str(PORT)}
DAY = datetime.now(adapter.KST).strftime('%Y%m%d')
SLOT = DAY + '-1000'


def request():
    return dict(version=1, slot=SLOT, action='create', title='브리핑', blog=BLOG,
                category=CATEGORY, sections=[dict(rank=1, keyword='A & B',
                text='본문 <b>문자</b>', links=[dict(title='출처 <1>', url='https://example.org/a?b=2&c=3')])])


class FakeBrowser:
    def __init__(self):
        self.rows = []
        self.posts = {}
        self.opens = []
        self.clicks = []
        self.deliveries = []
        self.connections = 0
        self.after_click = None
        self.before_click = None
        self.public_override = None
        self.login = False

    @contextmanager
    def connect(self, q, port):
        self.port = port
        self.connections += 1
        self.effects = False
        self.q = q
        yield self

    def managed(self):
        if self.login:
            raise adapter.LoginRequired()
        return deepcopy(self.rows)

    @contextmanager
    def editor(self, post_id):
        self.opens.append(post_id)
        if self.login:
            raise adapter.LoginRequired()
        yield {} if post_id is None else deepcopy(self.posts[post_id])

    def snapshot(self, page, post_id):
        return deepcopy(page)

    def prepare(self, page, post_id, body, baseline):
        files = {m['rank']: {'name': f'daum-{m["rank"]}-{m["sha256"][:16]}.png'}
                 for m in self.q.get('media', [])}
        _, blocks, _ = adapter.render(self.q, files)
        page.update(html=body, blocks=blocks, tags=[])

    def enrich(self, page, files, cards):
        self.deliveries.append((files, cards))

    def dialog(self, page, creating):
        if self.before_click:
            self.before_click()

    def submit(self, page, post_id, staged):
        self.clicks.append(post_id)
        if post_id is None:
            post_id = str(42 + len(self.posts))
            self.rows.insert(0, dict(id=post_id, title=self.q['title'], day=DAY, daum=True))
        self.posts[post_id] = deepcopy(page)
        if self.after_click:
            self.after_click()

    def public(self, post_id):
        if self.public_override is not None:
            return self.public_override
        return deepcopy(self.posts[post_id]['blocks'])


class AdapterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.browser = FakeBrowser()
        for mock in (patch.dict(os.environ, ENV, clear=True),
                     patch.object(adapter, 'LOCK_DIR', self.root),
                     patch.object(adapter, 'state_directory', return_value=self.root)):
            mock.start()
            self.addCleanup(mock.stop)

    def send(self, q, status='public'):
        result = adapter.execute(json.dumps(q).encode(), [], connect=self.browser.connect)
        self.assertEqual(result['status'], status, result)
        if status != 'public':
            self.assertEqual(result, dict(version=1, slot=q['slot'], status=status))
        else:
            self.assertRegex(result['revision'], '^[a-f0-9]{64}$')
            self.assertEqual(result, dict(version=1, slot=q['slot'], status=status,
                postId=result['postId'], url='https://' + q['blog'] + '/' + result['postId'],
                revision=result['revision']))
        return result

    def update_request(self):
        result = self.send(request())
        self.browser.opens.clear()
        q = dict(request(), action='update', postId='42', revision=result['revision'])
        q['sections'][0]['text'] = '추가 내용'
        return q

    def test_same_id_update_verify_and_stale_revision(self):
        q = self.update_request()
        updated = self.send(q)
        self.assertEqual(updated['postId'], '42')
        self.assertNotEqual(updated['revision'], q['revision'])
        self.send(q, 'conflict')
        del q['sections']
        verify = dict(q, action='verify', revision=updated['revision'])
        self.assertEqual(self.send(verify), updated)
        self.assertEqual(set(self.browser.opens), {'42'})
        self.assertEqual(self.browser.clicks, [None, '42'])
        self.assertEqual((self.root / (SLOT + '.json')).stat().st_mode & 0o777, 0o600)

    def test_manual_editor_html_edit_even_with_unchanged_public_text(self):
        q = self.update_request()
        self.browser.posts['42']['html'] += '<p>수동 편집</p>'
        self.send(q, 'conflict')
        self.assertEqual(self.browser.opens, ['42'])
        self.assertEqual(self.browser.clicks, [None])

    def test_fresh_server_read_detects_manual_edit_during_preparation(self):
        q = self.update_request()
        self.browser.before_click = lambda: self.browser.posts['42'].update(tags=['changed'])
        self.send(q, 'conflict')
        self.assertNotIn(None, self.browser.opens)
        self.assertEqual(self.browser.clicks, [None])

    def test_wrong_id_title_slot_or_revision_never_opens_editor(self):
        q = self.update_request()
        for key, value in [('postId', '43'), ('title', 'else'), ('slot', DAY + '-1600'),
                           ('revision', 'a' * 64)]:
            self.send(dict(q, **{key: value}), 'conflict')
        self.assertEqual(self.browser.opens, [])

    def test_public_mismatch_and_editor_failure_do_not_create(self):
        q = self.update_request()
        self.browser.public_override = []
        self.send(q, 'conflict')
        self.browser.posts.clear()
        self.send(q, 'not_submitted')
        self.assertNotIn(None, self.browser.opens)
        self.assertEqual(self.browser.clicks, [None])

    def test_managed_duplicates_daily_limit_and_late_duplicate(self):
        row = dict(id='22', title='브리핑', day='20240101', daum=False)
        self.browser.rows = [row]
        self.send(request(), 'conflict')
        self.browser.rows = [dict(row, id=str(i), title='other', day=DAY, daum=True) for i in (1, 2)]
        self.send(request(), 'conflict')
        self.assertEqual(self.browser.opens, [])
        self.browser.rows = []
        self.browser.before_click = lambda: self.browser.rows.append(row)
        self.send(request(), 'conflict')
        self.assertEqual(self.browser.clicks, [])

    def test_two_owned_slots_and_no_repeat(self):
        self.send(request())
        self.send(request(), 'conflict')
        second = dict(request(), slot=DAY + '-1600', title='오후 브리핑')
        self.assertEqual(self.send(second)['postId'], '43')
        self.send(second, 'conflict')
        self.assertEqual(self.browser.clicks, [None, None])

    def test_login_only_before_submit_and_durable_uncertainty(self):
        self.browser.login = True
        self.send(request(), 'auth_required')
        self.browser.login = False
        self.browser.after_click = lambda: setattr(self.browser, 'login', True)
        self.send(request(), 'unknown')
        self.browser.login = False
        self.browser.rows.clear()
        self.send(request(), 'unknown')
        self.assertEqual(self.browser.clicks, [None])

    def test_timeout_after_update_and_receipt_fence(self):
        q = self.update_request()
        self.browser.after_click = Mock(side_effect=TimeoutError())
        self.send(q, 'unknown')
        pending = json.loads((self.root / (SLOT + '.json')).read_bytes())
        self.assertIs(pending['pending'], True)
        for record in (pending, pending['previous']):
            self.assertEqual((record['blog'], record['category'], record['cdpPort']), (BLOG, CATEGORY, PORT))
        self.send(q, 'unknown')
        self.send(request(), 'unknown')
        self.assertEqual(self.browser.clicks, [None, '42'])
        self.assertNotIn(None, self.browser.opens)

    def test_saved_editor_or_public_mismatch_cannot_be_blessed(self):
        self.browser.after_click = lambda: self.browser.posts['42'].update(html='manual')
        self.send(request(), 'unknown')
        self.send(request(), 'unknown')
        self.assertEqual(self.browser.clicks, [None])

    def test_stale_public_after_save_unknown(self):
        self.browser.public_override = [['p', 'unrelated', '']]
        self.send(request(), 'unknown')
        self.send(request(), 'unknown')

    def test_malformed_and_wrong_target_rejected_without_browser(self):
        for overrides in [dict(version=True), dict(blog='other.tistory.com'), dict(category='Other/Briefing'),
                          dict(slot='20260230-1000'), dict(sections=[]), dict(title='\ud800'),
                          dict(title=' '), dict(action='edit'), dict(postId='1'), dict(html='<p>'),
                          dict(sections=request()['sections'] * 2), dict(media=[{}])]:
            self.send(dict(request(), **overrides), 'not_submitted')
        for url in ['javascript:alert(1)', 'https://abc.example@other.net/', 'https://a.b/\nfoo',
                    'https://example.net/"onclick="bad', 'https://example.net\\@other.net']:
            q = request()
            q['sections'][0]['links'][0]['url'] = url
            self.send(q, 'not_submitted')
        self.assertEqual(self.browser.connections, 0)

    def test_missing_or_invalid_wrapper_targets_never_reach_state_or_browser(self):
        cases = {
            'DAUM_TRENDS_TISTORY_BLOG': ('', 'tistory.com', 'a.b.tistory.com', 'fixture.example',
                'https://' + BLOG, BLOG + ':443', BLOG + '/', BLOG + '.example', 'x@' + BLOG,
                '-x.tistory.com', 'x-.tistory.com', 'a' * 64 + '.tistory.com', BLOG + '\n'),
            'DAUM_TRENDS_TISTORY_CATEGORY': ('', 'a', 'a/', '/b', 'a/b/c', 'a/ ', ' a/b', 'a/\nb'),
            'TISTORY_CDP_PORT': ('', '0', '65536', '-1', '+1', '01', ' 1', '1\n', '１２', '1.0',
                                 '127.0.0.1:1234', 'http://example.org'),
        }
        for name, values in cases.items():
            for value in (None,) + values:
                with self.subTest(name=name, value=value), patch.dict(os.environ, ENV):
                    q = request()
                    if value is None:
                        del os.environ[name]
                    else:
                        os.environ[name] = value
                        if name != 'TISTORY_CDP_PORT':
                            q['blog' if name.endswith('BLOG') else 'category'] = value
                    self.send(q, 'not_submitted')
        self.send(dict(request(), cdpPort=PORT), 'not_submitted')
        adapter.state_directory.assert_not_called()
        self.assertEqual(self.browser.connections, 0)

    def test_alternate_wrapper_target_create_update_and_verify(self):
        q = dict(request(), blog='test-2.tistory.com', category='테스트/뉴스 (A+B)')
        os.environ.update(DAUM_TRENDS_TISTORY_BLOG=q['blog'], DAUM_TRENDS_TISTORY_CATEGORY=q['category'],
                          TISTORY_CDP_PORT='65535')
        self.send(request(), 'not_submitted')
        created = self.send(q)
        self.assertEqual(self.browser.port, 65535)
        edit = dict(q, action='update', postId=created['postId'], revision=created['revision'])
        edit['sections'][0]['text'] = '새 소식'
        updated = self.send(edit)
        del edit['sections']
        self.assertEqual(self.send(dict(edit, action='verify', revision=updated['revision'])), updated)
        self.assertEqual(self.browser.clicks, [None, '42'])

    def test_receipt_target_mismatch_blocks_same_and_sibling_slot(self):
        q = self.update_request()
        path = self.root / (SLOT + '.json')
        original = path.read_bytes()
        for name, value in [('DAUM_TRENDS_TISTORY_BLOG', 'test-2.tistory.com'),
                            ('DAUM_TRENDS_TISTORY_CATEGORY', 'Examples/Other'), ('TISTORY_CDP_PORT', '1')]:
            with self.subTest(name=name), patch.dict(os.environ, {name: value}):
                target = dict(blog=os.environ['DAUM_TRENDS_TISTORY_BLOG'],
                              category=os.environ['DAUM_TRENDS_TISTORY_CATEGORY'])
                edit = dict(q, **target)
                self.send(edit, 'conflict')
                del edit['sections']
                self.send(dict(edit, action='verify'), 'conflict')
                self.send(dict(request(), slot=DAY + '-1600', title='Other', **target), 'conflict')
                self.assertEqual(path.read_bytes(), original)
        legacy = json.loads(original)
        del legacy['cdpPort']
        adapter.write_receipt(path, legacy)
        self.send(q, 'conflict')
        self.assertEqual(self.browser.connections, 1)

    def test_manual_test_blocks_create_and_update_even_with_opt_in(self):
        with patch.dict(os.environ, {'DAUM_TRENDS_MANUAL_TEST': '1'}):
            self.send(request(), 'not_submitted')
        self.assertEqual(self.browser.connections, 0)
        q = self.update_request()
        with patch.dict(os.environ, {'DAUM_TRENDS_MANUAL_TEST': '1'}):
            self.send(q, 'not_submitted')
        self.assertEqual(self.browser.connections, 1)
        self.assertEqual(self.browser.clicks, [None])

    def test_escaped_content_plain_create_and_enriched_update(self):
        body, _, cards = adapter.render(request(), {})
        self.assertIn('&lt;b&gt;문자&lt;/b&gt;', body)
        self.assertIn('A &amp; B', body)
        self.assertIn('출처 &lt;1&gt;', body)
        self.assertIn('b=2&amp;c=3', body)
        self.assertFalse(cards)
        q = self.update_request()
        url = 'https://v.daum.net/v/20261228000001'
        q['sections'][0]['links'].append(dict(title='기사', url=url))
        folder = self.root / 'media'
        folder.mkdir(mode=0o700)
        path = folder / 'fixture.png'
        data = b'\x89PNG\r\n\x1a\ncontract fake'
        path.write_bytes(data)
        q['media'] = [dict(rank=1, path=str(path), sha256=adapter.sha(data))]
        self.send(q)
        files, cards = self.browser.deliveries[0]
        self.assertEqual(files[1]['buffer'], data)
        self.assertEqual(cards, [url])

    def test_media_wrong_hash_symlink_or_path_blocked(self):
        folder = self.root / 'media'
        folder.mkdir(mode=0o700)
        outside = self.root / 'outside.png'
        outside.write_bytes(b'\x89PNG\r\n\x1a\nexample')
        symlink = folder / 'linked.png'
        symlink.symlink_to(outside)
        real = folder / 'real.png'
        real.write_bytes(outside.read_bytes())
        for path in [outside, symlink, real, folder / '..' / outside.name]:
            checksum = 'a' * 64 if path == real else adapter.sha(outside.read_bytes())
            self.send(dict(request(), media=[dict(rank=1, path=str(path), sha256=checksum)]),
                      'not_submitted')
        self.assertEqual(self.browser.connections, 0)

    def test_existing_lock_and_opt_in(self):
        with adapter.blog_lock(BLOG):
            self.send(request(), 'not_submitted')
        with adapter.file_lock(self.root / (DAY + '.lock')):
            self.send(request(), 'not_submitted')
        raw = json.dumps(request()).encode()
        result = adapter.execute(raw, ['--blog', BLOG], connect=self.browser.connect)
        self.assertEqual(result, dict(version=1, status='not_submitted', slot=SLOT))
        os.environ['DAUM_PUBLISH_FIRST'] = '0'
        self.send(request(), 'not_submitted')
        del os.environ['DAUM_PUBLISH_FIRST']
        self.send(request(), 'not_submitted')
        self.assertEqual(self.browser.connections, 0)

    def test_cli_bounded_single_json_no_traceback(self):
        for raw in [b'{}{}', b'\xff', b'{"version":1,"version":1}', b'[]', b'x' * (adapter.LIMIT + 1)]:
            p = subprocess.run([sys.executable, '-B', str(SCRIPTS / 'daum-post-v1.py')],
                               input=raw, capture_output=True, env={'DAUM_PUBLISH_FIRST': '0'})
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(len(p.stdout.splitlines()), 1)
            self.assertEqual(json.loads(p.stdout), dict(version=1, status='not_submitted', slot=''))
            self.assertEqual(p.stderr, b'')


class TransportTests(unittest.TestCase):
    def test_managed_reads_caller_category_and_uses_same_port_for_cleanup(self):
        q = dict(request(), category='테스트/뉴스 (A+B)')
        browser = transport.Browser(q, None, None, 65535)
        page = Mock(url=browser.manage_url)
        page.evaluate.return_value = [dict(url=browser.origin + '/42', title='fixture',
                                           day='20240101', daum=True)]

        @contextmanager
        def fake_tab(context, port, *, ownership):
            self.assertEqual(port, 65535)
            ownership.captured = True
            yield page
            ownership.closed = True

        with patch.object(transport, 'owned_page', fake_tab), patch.object(browser, 'navigate'):
            self.assertEqual(browser.managed()[0]['id'], '42')
        page.evaluate.assert_called_once_with(transport.DOM, {'op': 'managed', 'category': q['category']})

    def test_edit_url_never_accepts_blank_or_other_id(self):
        browser = transport.Browser(dict(request(), action='update', postId='42'), None, None, PORT)
        for post in [None, '41', '42/../', '42?type=post']:
            with self.assertRaises(adapter.Conflict):
                browser.editor_url(post)
        self.assertEqual(browser.editor_url('42'),
                         f'https://{BLOG}/manage/newpost/42?type=post&returnURL=/manage/posts/')

    def test_editor_save_route_pins_id_visibility_and_single_delivery(self):
        q = dict(request(), action='update', postId='42')
        payload = dict(title=q['title'], visibility=20, content='<p>' + SLOT + '</p>', id=42)
        for delta, expected in [({}, True), ({'id': 0}, False), ({'id': None}, False),
                                ({'id': 43}, False), ({'postId': 43}, False),
                                ({'entryId': '041'}, False), ({'title': 'other'}, False),
                                ({'visibility': 0}, False), ({'content': 'unrelated'}, False)]:
            browser = transport.Browser(q, None, None, PORT)
            page = Mock(url=browser.editor_url('42'))
            browser.armed = page
            route = Mock()
            route.request.method = 'PUT'
            route.request.url = browser.origin + '/manage/post/42.json'
            route.request.post_data = json.dumps(dict(payload, **delta))
            route.fetch.return_value.status = 200
            browser.editor_route(page, '42', route)
            self.assertEqual(browser.sent, expected)
            if expected:
                route.fulfill.assert_called_once()
                browser.editor_route(page, '42', route)
                route.fetch.assert_called_once_with(max_redirects=0, timeout=20000)
            else:
                route.fetch.assert_not_called()
            route.abort.assert_called_once()

    def test_save_cannot_switch_action_or_target(self):
        origin = 'https://' + BLOG
        payload = dict(title='title', visibility=20, content=SLOT)
        req = Mock(method='POST', url=origin + '/manage/post.json', post_data=json.dumps(payload))
        self.assertTrue(transport.save_matches(req, origin, None, 'title', SLOT))
        self.assertFalse(transport.save_matches(req, origin, '42', 'title', SLOT))
        req.method = 'PUT'
        req.url = origin + '/manage/post/42.json'
        self.assertTrue(transport.save_matches(req, origin, '42', 'title', SLOT))
        self.assertFalse(transport.save_matches(req, origin, None, 'title', SLOT))
        self.assertFalse(transport.save_matches(req, origin, '43', 'title', SLOT))
        req.url = 'https://other.tistory.com/manage/post/42.json'
        self.assertFalse(transport.save_matches(req, origin, '42', 'title', SLOT))

    def test_edit_rejects_create_and_aliases_even_with_matching_body_ids(self):
        q = dict(request(), action='update', postId='42')
        payload = dict(title=q['title'], visibility=20, content=SLOT, id=42, postId='42', entryId=42)
        for method, path in [('POST', '/manage/post.json'), ('PUT', '/manage/post.json'),
                             ('POST', '/manage/post/42.json'), ('PATCH', '/manage/post/42.json'),
                             ('PUT', '/manage/post'), ('PUT', '/manage/post/42'),
                             ('PUT', '/manage/post/43.json'), ('PUT', '/manage/post/042.json'),
                             ('PUT', '/manage/post/42.json?x=1'), ('PUT', '/manage/post/42.json/')]:
            with self.subTest(method=method, path=path):
                browser = transport.Browser(q, None, None, PORT)
                page = Mock(url=browser.editor_url('42'))
                browser.armed = page
                route = Mock(request=Mock(method=method, url=browser.origin + path,
                                          post_data=json.dumps(payload)))
                browser.editor_route(page, '42', route)
                route.abort.assert_called_once()
                route.fetch.assert_not_called()
                route.continue_.assert_not_called()
                self.assertTrue(browser.interrupted)
                self.assertFalse(browser.sent)

    def test_create_requires_exact_method_path_and_no_existing_id(self):
        origin = 'https://' + BLOG
        payload = dict(title='title', visibility='20', content=SLOT)
        for method, path, body in [('PUT', '/manage/post.json', payload),
                                   ('PATCH', '/manage/post.json', payload),
                                   ('POST', '/manage/post', payload),
                                   ('POST', '/manage/post/42.json', payload),
                                   ('POST', '/manage/post.json?x=1', payload),
                                   ('POST', '/manage/post.json', dict(payload, postId=42))]:
            req = Mock(method=method, url=origin + path, post_data=json.dumps(body))
            self.assertFalse(transport.save_matches(req, origin, None, 'title', SLOT))

    def test_enrichment_cannot_redirect_post_to_create(self):
        q = dict(request(), action='update', postId='42')
        browser = transport.Browser(q, None, None, PORT)
        page = Mock(url=browser.editor_url('42'))
        browser.enriching = page
        route = Mock(request=Mock(method='POST', url=browser.origin + '/manage/scrap'))
        route.fetch.return_value = Mock(status=307, headers={'location': '/manage/post.json'})
        browser.editor_route(page, '42', route)
        route.fetch.assert_called_once_with(max_redirects=0, timeout=30000)
        route.abort.assert_called_once()
        route.continue_.assert_not_called()
        self.assertTrue(browser.interrupted)

    def test_enrichment_does_not_allow_create_even_with_media(self):
        q = dict(request(), action='update', postId='42', media=[{'rank': 1}])
        for host in (BLOG, 'fixture.kakaocdn.net'):
            browser = transport.Browser(q, None, None, PORT)
            page = Mock(url=browser.editor_url('42'))
            browser.enriching = page
            route = Mock(request=Mock(method='POST', url='https://' + host + '/manage/post.json'))
            browser.editor_route(page, '42', route)
            route.abort.assert_called_once()
            route.fetch.assert_not_called()
            route.continue_.assert_not_called()

    def test_first_hop_redirect_never_follows_blank_editor(self):
        browser = transport.Browser(dict(request(), action='update', postId='42'), None, None, PORT)
        for location, error in [('/manage/newpost/?type=post', RuntimeError),
                                ('https://www.tistory.com/auth/login', adapter.LoginRequired)]:
            page, route = Mock(), Mock()
            route.fetch.return_value = Mock(status=302, headers={'location': location})

            def goto(url, **kwargs):
                page.route.call_args.args[1](route)
                raise RuntimeError()

            page.goto.side_effect = goto
            with self.assertRaises(error):
                browser.navigate(page, browser.editor_url('42'))
            page.goto.assert_called_once()
            route.fetch.assert_called_once_with(max_redirects=0, timeout=15000)
            route.abort.assert_called_once()
            route.fulfill.assert_not_called()

    def test_anonymous_read_rejects_redirect_and_never_parses_it(self):
        requests = Mock()
        client = requests.new_context.return_value
        client.get.return_value = Mock(status=302)
        browser = transport.Browser(request(), None, requests, PORT)
        with self.assertRaises(adapter.Conflict):
            browser.public('42')
        client.get.assert_called_once_with('https://' + BLOG + '/42', max_redirects=0, timeout=15000)
        client.dispose.assert_called_once()
        client.get.return_value.body.assert_not_called()

    def test_auth_redirect_requires_exact_origin(self):
        self.assertTrue(transport.login_url('https://www.tistory.com/auth/login?redirect=x'))
        for url in ('https://evil.test/auth/login', 'https://www.tistory.com@evil.test/auth/login',
                    'https://accounts.kakao.com/challenge', 'http://accounts.kakao.com/login'):
            self.assertFalse(transport.login_url(url))


if __name__ == '__main__':
    unittest.main()
