"""Only synthetic state, media buffers, and a contract fake. No browser startup."""
from contextlib import contextmanager, nullcontext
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
    @contextmanager
    def managed_page(self, initial):
        browser = transport.Browser(dict(request(), category='테스트/뉴스 (A+B)'), None, None, 65535)
        page = Mock(url=browser.manage_url)
        page.goto.return_value = Mock(status=200, url=browser.manage_url)
        page.wait_for_function.return_value.json_value.return_value = initial

        @contextmanager
        def fake_tab(context, port, *, ownership):
            self.assertEqual(port, 65535)
            ownership.captured = True
            yield page
            ownership.closed = True

        with patch.object(transport, 'owned_page', fake_tab):
            yield browser, page

    def test_managed_reads_caller_category_and_uses_same_port_for_cleanup(self):
        with self.managed_page('rows') as (browser, page):
            page.evaluate.return_value = [dict(url=browser.origin + '/42', title='fixture',
                                               day='20240101', daum=True)]
            self.assertEqual(browser.managed()[0]['id'], '42')
        page.locator.return_value.first.wait_for.assert_called_once_with(state='visible')
        page.evaluate.assert_called_once_with(transport.DOM, {'op': 'managed', 'category': browser.q['category']})

    def test_managed_first_post_requires_settled_empty_at_exact_url(self):
        with self.managed_page('empty') as (browser, page):
            page.evaluate.return_value = 'empty'
            self.assertEqual(adapter.check_create(browser, browser.q, None), set())
        probe = {'op': 'managedReady', 'url': 'https://' + BLOG + '/manage/posts/'}
        page.wait_for_function.assert_called_once_with(transport.DOM, arg=probe, polling=100)
        self.assertEqual(page.evaluate.call_count, 5)
        for call in page.evaluate.call_args_list:
            self.assertEqual(call.args, (transport.DOM, probe))
        self.assertEqual(page.wait_for_timeout.call_count, 5)
        page.locator.assert_not_called()

    def test_managed_timeout_missing_or_unstable_evidence_never_means_empty(self):
        with self.managed_page(None) as (browser, page):
            page.wait_for_function.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                browser.managed()
            page.evaluate.assert_not_called()
        for missing in (False, None, [], 0, True, 'loading'):
            with self.subTest(missing=missing), self.managed_page('empty') as (browser, page):
                page.evaluate.side_effect = ['empty', 'empty', missing, 'empty', 'empty']
                with self.assertRaises(adapter.Conflict):
                    browser.managed()
        with self.managed_page('empty') as (browser, page):
            def filtered(*args):
                page.url += '?page=2'
                return 'empty'
            page.evaluate.side_effect = filtered
            with self.assertRaises(adapter.Conflict):
                browser.managed()

    def test_managed_late_row_still_checks_completeness_and_duplicate_title(self):
        with self.managed_page('empty') as (browser, page):
            row = dict(url=browser.origin + '/42', title=browser.q['title'], day=DAY, daum=False)
            page.evaluate.side_effect = ['empty', 'rows', [row], True]
            with self.assertRaises(adapter.Conflict):
                adapter.check_create(browser, browser.q, None)
            page.locator.return_value.first.wait_for.assert_called_once_with(state='visible')
            page.evaluate.assert_called_with(transport.DOM, {'op': 'completeList', 'count': 1})

    def test_managed_after_submit_still_waits_for_a_real_row(self):
        with self.managed_page('empty') as (browser, page):
            browser.sent = True
            page.locator.return_value.first.wait_for.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                browser.managed()
            page.wait_for_function.assert_not_called()
            page.evaluate.assert_not_called()

    def test_managed_vanished_hidden_or_truncated_rows_do_not_become_empty(self):
        with self.managed_page('rows') as (browser, page):
            page.locator.return_value.first.wait_for.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                browser.managed()
            page.evaluate.assert_not_called()
        for rows in ([], [dict(url='https://' + BLOG + '/42', title='other', day=DAY, daum=True)]):
            with self.managed_page('rows') as (browser, page):
                page.evaluate.side_effect = [rows, False]
                with self.assertRaises(adapter.Conflict):
                    browser.managed()

    def test_managed_dom_requires_visible_unfiltered_zero_and_explicit_empty_notice(self):
        # Run the actual page predicate against synthetic selector results. No browser or npm packages.
        script = r"""
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(0, 'utf8');
const url = process.argv[1];
function scope(entries) {
  return {
    querySelectorAll(css) {
      const selectors = css.split(',');
      return entries.filter(el => el.selectors.some(s => selectors.includes(s)));
    },
    querySelector(css) { return this.querySelectorAll(css)[0] || null; }
  };
}
function element(selectors, text, parents = []) {
  return {
    selectors, innerText: text, textContent: text,
    closest: css => scope(parents).querySelector(css),
    getBoundingClientRect: () => ({width: 40, height: 15}),
    checkVisibility: () => true
  };
}
function probe(change = () => {}) {
  const location = {href: url};
  const panel = element(['main'], '글 관리 0\n등록된 글이 없습니다.');
  const title = element(['.tit_cont'], '글 관리 0', [panel]);
  const total = element(['.tit_cont .txt_count', '.txt_count'], '0', [title]);
  const notice = element(['p'], '등록된 글이 없습니다.', [panel]);
  const items = [title, total, notice];
  const document = {readyState: 'complete'};
  change({location, document, title, panel, total, notice, items});
  Object.assign(panel, scope(items));
  Object.assign(document, scope([panel, ...items]));
  const evaluate = require('node:vm').runInNewContext(source, {document, location});
  return evaluate({op: 'managedReady', url});
}
assert.equal(probe(), 'empty');
assert.equal(probe(({total}) => total.selectors = ['.tit_cont .txt_num', '.txt_num']), 'empty');
assert.equal(probe(({panel}) => panel.innerText += '\n글쓰기 전체 선택 변경 보기 검색'), 'empty');
assert.equal(probe(({items}) => items.push(element(['li strong a[href]']))), 'rows');
for (const change of [
  ({location}) => location.href += '?category=1',
  ({location}) => location.href += '#search',
  ({document}) => document.readyState = 'interactive',
  ({items}) => items.splice(1, 1),
  ({items}) => items.pop(),
  ({title}) => title.innerText = '댓글 관리 0',
  ({title}) => title.textContent = '글 관리 0 / 3',
  ({panel}) => panel.selectors = [],
  ({notice}) => notice.innerText = '검색 결과가 없습니다.',
  ({notice}) => notice.innerText = '불러오는 중',
  ({items, notice}) => items.push(notice),
  ({items}) => items.push(element(['.tit_cont .txt_num', '.txt_num'], '0')),
  ({items}) => items.push(element(['.txt_count'], '3')),
  ({total}) => total.textContent = '0 4',
  ({total}) => total.innerText = '',
  ({total}) => total.checkVisibility = () => false,
  ({notice}) => notice.getBoundingClientRect = () => ({width: 0, height: 0}),
  ({title}) => title.checkVisibility = () => false,
  ({items}) => items.push({selectors: ['input[type="search"]'], value: 'restricted'}),
  ({items}) => items.push({selectors: ['input[name="category"]'], value: '7'}),
  ({items}) => items.push({selectors: ['select'], tagName: 'SELECT', value: 'private'}),
  ({items}) => items.push({selectors: ['a[href]'], pathname: '/42', search: ''}),
  ({items}) => items.push({selectors: ['a[href]'], pathname: '/', search: '?page=2'})
]) assert.equal(probe(change), false, String(change));
for (const value of ['1', '00', '0/5', '0개', '']) {
  assert.equal(probe(({total}) => total.textContent = total.innerText = value), false, value);
}
for (const selector of ['li', 'tr', '.item_post', '[class*="paging"]', '[rel="next"]', '.pagination',
                        '[aria-current="page"]', '.filter_on', '.search_on', '[aria-selected="true"]',
                        'progress', '[aria-busy="true"]', '[role="alert"]',
                        '[role="progressbar"]', '[class*="loading"]', '[class*="error"]', '.spinner']) {
  assert.equal(probe(({items}) => items.push(element([selector]))), false, selector);
}
for (const text of ['로딩 중', '오류가 발생했습니다', '전체 2건', '검색 결과', '비공개', '다음 페이지']) {
  assert.equal(probe(({panel}) => panel.innerText += '\n' + text), false, text);
}
"""
        subprocess.run(['node', '-e', script, 'https://' + BLOG + '/manage/posts/'],
                       input=transport.DOM, text=True, check=True, timeout=10)

    def run_editor_dom(self, checks):
        script = r"""
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(0, 'utf8');
const url = '/fixture/editor';
const category = process.argv[1];
const [parent, leaf] = category.split('/');
const text = textContent => ({nodeType: 3, textContent});
const element = (tagName, classes, ...childNodes) => ({
  nodeType: 1, tagName, childNodes, classList: {contains: name => classes.split(' ').includes(name)},
  get textContent() { return this.childNodes.map(n => n.textContent).join(''); }
});
const labelNode = value => element('I', 'mce-txt', text(value));
const caret = (value = '더보기') => element('I', 'mce-caret', text(value));
const combo = value => [labelNode(value), caret()];
const button = element('BUTTON', '');
const attributes = {role: 'combobox', 'aria-controls': 'category-list'};
button.getAttribute = name => attributes[name] ?? null;
const clicks = [];
const menu = (...labels) => labels.map(value => {
  const option = element('DIV', '', element('SPAN', 'mce-text', text(value)));
  option.getAttribute = name => ({role: 'option', 'aria-label': value})[name] ?? null;
  option.click = () => clicks.push(value);
  return option;
});
const options = menu(parent, '- ' + leaf);
const title = {tagName: 'DIV', textContent: 'Fixture', dispatchEvent() {}};
const staged = {html: '', blocks: [], tags: []};
const editor = {
  initialized: true, getContent: () => staged.html,
  getBody: () => ({textContent: '', querySelector: () => null, querySelectorAll: () => []}),
  setContent() {}, setDirty() {}, fire() {}, save() {}
};
const publish = {
  textContent: '공개 발행', getAttribute: () => null, getClientRects: () => [{}],
  click() { clicks.push('submit'); }
};
const dialog = {querySelectorAll: css => ({
  'input[type=radio][value="20"]': [{checked: true}], '#publish-btn': [publish]
})[css]};
const entries = {
  '#category-btn': [button], '[role=option]': options, '#post-title-inp': [title],
  '.editor_tag .txt_tag': [], '[role=dialog]': [dialog]
};
const context = {
  document: {querySelectorAll: css => entries[css]}, location: {href: url},
  window: {tinymce: {activeEditor: editor}}, Event
};
const evaluate = require('node:vm').runInNewContext(source, context);
const run = (op, args = {}) => evaluate({op, url, category, title: 'Fixture', staged, ...args});
"""
        subprocess.run(['node', '-e', script + checks, CATEGORY], input=transport.DOM,
                       text=True, check=True, timeout=10)

    def test_category_dom_selection_and_editor_guards(self):
        self.run_editor_dom(r"""
// Existing post, including the final check against a previously staged snapshot.
for (const label of [leaf, category]) {
  for (const nodes of [[text(label)], combo(label)]) {
    button.childNodes = nodes;
    assert.equal(run('category', {select: false}), true);
    assert.equal(run('snapshot').html, staged.html);
    assert.equal(run('submit'), true);
    assert.deepEqual(clicks.splice(0), ['submit']);
  }
}

// The same combined text can denote a different, literal category name.
const literal = {select: false, category: category + '더보기'};
entries['[role=option]'] = menu(literal.category);
button.childNodes = combo(leaf);
assert.equal(run('category', literal), false);
button.childNodes = [text(leaf + '더보기')];
assert.equal(run('category', literal), true);
button.childNodes = combo(leaf + '더보기');
assert.equal(run('category', literal), true);
entries['[role=option]'] = options;

// Creation starts with a placeholder. Only an explicit selection may click the option.
button.childNodes = combo('카테고리');
assert.equal(run('category', {select: false}), false);
assert.equal(run('snapshot', {category: parent + '/카테고리'}), null);
assert.equal(run('category', {select: true}), true);
assert.deepEqual(clicks.splice(0), ['- ' + leaf]);
title.textContent = '';
assert.equal(run('prepare', {creating: true, body: ''}), null);
button.childNodes = combo(leaf);
assert.equal(run('prepare', {creating: true, body: ''}), true);
assert.equal(run('snapshot').html, staged.html);
assert.equal(run('submit'), true);
assert.deepEqual(clicks.splice(0), ['submit']);

for (const labels of [
  ['Other', '- ' + leaf], [parent, '- ' + leaf, 'Other', '- ' + leaf],
  [category, category], ['- ' + leaf], [parent, leaf], [parent, '- ' + leaf + 's']
]) {
  entries['[role=option]'] = menu(...labels);
  for (const select of [false, true]) assert.equal(run('category', {select}), false);
}
entries['[role=option]'] = options;
function reject(nodes) {
  button.childNodes = nodes;
  assert.equal(run('category', {select: false}), false, button.textContent);
  assert.equal(run('snapshot'), null);
  assert.equal(run('submit'), null);
}
for (const name of ['role', 'aria-controls']) {
  const saved = attributes[name];
  attributes[name] = 'other';
  reject(combo(leaf));
  attributes[name] = saved;
}
for (const nodes of [
  [], combo('카테고리'), [caret()], [labelNode(leaf)], [text(leaf + '더보기')],
  [text(category + '더보기')], combo(leaf + '더보기'), combo('Other/' + leaf),
  combo(leaf + 's'), combo('X' + leaf), [text(leaf), text('더보기')], [text(leaf), caret()],
  [labelNode(leaf), caret('더보기!')], [labelNode(leaf), caret(' 더보기')],
  [...combo(leaf), text('extra')], [...combo(leaf), caret()], [labelNode(leaf), ...combo(leaf)],
  [labelNode('Other'), ...combo(leaf)], [caret(), labelNode(leaf)],
  [element('SPAN', 'mce-txt', text(leaf)), caret()], [labelNode(leaf), element('I', 'other', text('더보기'))],
  [element('I', 'mce-txt mce-caret', text(leaf)), caret()],
  [labelNode(leaf), element('I', 'mce-caret mce-txt', text('더보기'))],
  [element('I', 'mce-txt', labelNode(leaf)), caret()], [labelNode(leaf), element('I', 'mce-caret', caret())]
]) reject(nodes);
assert.deepEqual(clicks, []);
""")

    def test_existing_editor_wait_uses_live_title_probe(self):
        browser = transport.Browser(dict(request(), action='update', postId='42'), None, None, PORT)
        url = browser.editor_url('42')
        page = Mock(url=url)
        page.goto.return_value = Mock(status=200, url=url)
        with patch.object(browser, 'tab', return_value=nullcontext(page)), browser.editor('42'):
            page.wait_for_function.assert_called_with(transport.DOM, arg={'op': 'existingReady', 'url': url})

    def test_title_dom_live_textarea_value_and_native_create(self):
        self.run_editor_dom(r"""
button.childNodes = combo(leaf);
const events = [];
class HTMLTextAreaElement {
  get value() { return this.live; }
  set value(value) { this.live = value; }
  dispatchEvent(event) { events.push([event.type, event.bubbles, this.value]); }
}
context.HTMLTextAreaElement = HTMLTextAreaElement;
const area = new HTMLTextAreaElement();
area.tagName = 'TEXTAREA';
// An instance setter must not intercept the native write. textContent stays at the initial text.
Object.defineProperty(area, 'value', {
  get() { return this.live; },
  set() { throw Error('instance setter'); }
});
entries['#post-title-inp'] = [area];
const body = editor.getBody();
editor.getBody = () => body;
const writes = [];
editor.setContent = value => writes.push(value);
const create = {creating: true, body: 'created'};
const update = {creating: false, baseline: staged, body: 'updated'};
const ready = () => evaluate({op: 'existingReady', url});

body.textContent = 'existing';
area.textContent = '';
area.live = 'Fixture';
assert.equal(ready(), true);
assert.equal(run('prepare', update), true);
assert.equal(run('snapshot').html, staged.html);
assert.equal(run('submit'), true);
assert.deepEqual(clicks.splice(0), ['submit']);
assert.deepEqual(writes.splice(0), ['updated']);

area.textContent = 'Fixture';
for (const live of ['', 'manual', 'Fixture ']) {
  area.live = live;
  assert.equal(ready(), Boolean(live));
  assert.equal(run('prepare', update), false);
  assert.equal(run('snapshot'), null);
  assert.equal(run('submit'), null);
}
assert.deepEqual(clicks, []);
assert.deepEqual(writes, []);

body.textContent = '';
area.textContent = '';
area.live = 'manual';
assert.equal(ready(), false);
assert.equal(run('prepare', create), false);
assert.equal(area.value, 'manual');
assert.deepEqual(events, []);
area.textContent = 'stale';
area.live = '';
assert.equal(run('prepare', create), true);
assert.equal(area.textContent, 'stale');
assert.deepEqual(events, [['input', true, 'Fixture']]);
assert.deepEqual(writes.splice(0), ['created']);
assert.equal(run('snapshot').html, staged.html);

// Re-read the live value after synchronous input handlers, before changing the body.
area.live = '';
area.dispatchEvent = () => { area.live = 'manual'; };
assert.equal(run('prepare', create), false);
assert.deepEqual(writes, []);

entries['#post-title-inp'] = [title];
body.textContent = 'existing';
title.textContent = ' Fixture ';
assert.equal(ready(), true);
assert.equal(run('snapshot').html, staged.html);
title.textContent = '';
assert.equal(ready(), false);
""")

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
