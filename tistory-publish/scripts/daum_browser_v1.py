"""Playwright transport for daum-post-v1. All pages belong to this invocation."""
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

from cdp_owned_tab_cleanup import OwnedTabStatus, owned_page

HERE = Path(__file__).resolve().parent
DOM = (HERE / 'daum-post-v1.js').read_text(encoding='utf-8')


class Conflict(Exception):
    pass


class LoginRequired(Exception):
    pass


def check(condition):
    if not condition:
        raise Conflict()


def login_url(url):
    parsed = urlsplit(url)
    return (parsed.scheme == 'https' and
            ((parsed.netloc == 'www.tistory.com' and parsed.path.rstrip('/') == '/auth/login')
             or (parsed.netloc == 'accounts.kakao.com' and parsed.path.rstrip('/') in
                 ('/login', '/login/form', '/weblogin/account'))))


def save_matches(request, origin, post_id, title, slot):
    """Do not allow a blank-create request to escape from an edit tab."""
    if post_id is None:
        if request.method != 'POST' or request.url != origin + '/manage/post.json':
            return False
    elif (not re.fullmatch('[1-9][0-9]{0,19}', post_id) or request.method != 'PUT'
          or request.url != origin + '/manage/post/' + post_id + '.json'):
        return False

    def unique(pairs):
        result = dict(pairs)
        check(len(result) == len(pairs))
        return result

    try:
        data = json.loads(request.post_data, object_pairs_hook=unique)
        if not isinstance(data, dict) or data.get('title') != title:
            return False
        if (str(data.get('visibility')) != '20' or not isinstance(data.get('content'), str)
                or slot not in data['content']):
            return False
        ids = [data[k] for k in ('id', 'postId', 'entryId') if k in data]
        if post_id is None:
            return all(str(i) in ('0', '') or i is None for i in ids)
        return all(str(i) == post_id for i in ids)
    except (TypeError, ValueError, Conflict, RecursionError):
        return False


@contextmanager
def live_browser(q, port):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        # No probing other targets on failure. Only disconnect from shared Chrome.
        browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}', timeout=10000)
        check(len(browser.contexts) == 1)
        yield Browser(q, browser.contexts[0], pw.request, port)


class Browser:
    def __init__(self, q, context, requests, port):
        self.q = q
        self.port = port
        self.context = context
        self.requests = requests
        self.origin = 'https://' + q['blog']
        self.manage_url = self.origin + '/manage/posts/'
        self.effects = False
        self.interrupted = False
        self.armed = None
        self.sent = False
        self.enriching = None

    def editor_route(self, page, post_id, route):
        request = route.request
        parts = urlsplit(request.url)
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            if request.is_navigation_request() and request.frame == page.main_frame:
                # Initial navigation has its own one-shot, no-redirect handler.
                if not self.sent or request.url != self.manage_url:
                    self.interrupted = True
                    return route.abort()
                response = route.fetch(max_redirects=0, timeout=15000)
                if response.status != 200:
                    self.interrupted = True
                    return route.abort()
                return route.fulfill(response=response)
            return route.continue_()
        if (self.armed is page and not self.sent and not self.interrupted
                and self.q['action'] == ('create' if post_id is None else 'update')
                and page.url == self.editor_url(post_id)):
            if save_matches(request, self.origin, post_id, self.q['title'], self.q['slot']):
                self.sent = True
                response = route.fetch(max_redirects=0, timeout=20000)
                if not 200 <= response.status < 300:
                    self.interrupted = True
                    return route.abort()
                return route.fulfill(response=response)
        # Read-only tabs, autosaves, second submissions and unrecognized write
        # endpoints cannot send a post. Only the active enrichment tab may upload.
        if (self.enriching is page and not self.interrupted and request.method == 'POST'
                and parts.scheme == 'https'):
            upload = (parts.netloc == self.q['blog'] and parts.path in
                      ('/manage/scrap', '/manage/attach.json', '/manage/post/attach.json'))
            cdn = (self.q.get('media') and parts.netloc.endswith(('.kakaocdn.net', '.daumcdn.net'))
                   and not parts.path.startswith('/manage/'))
            if upload or cdn:
                # A 307/308 could otherwise replay the POST on an unrouted save endpoint.
                response = route.fetch(max_redirects=0, timeout=30000)
                if 300 <= response.status < 400:
                    self.interrupted = True
                    return route.abort()
                return route.fulfill(response=response)
        if parts.path.startswith('/manage/post'):
            self.interrupted = True
        return route.abort()

    @contextmanager
    def tab(self):
        ownership = OwnedTabStatus()
        with owned_page(self.context, self.port, ownership=ownership) as page:
            if not ownership.captured:
                page.close()
                raise Conflict()
            page.set_default_timeout(12000)

            def dismiss(dialog):
                self.interrupted = True
                dialog.dismiss()

            page.on('dialog', dismiss)
            yield page
            check(not self.interrupted)
        check(ownership.closed)

    def navigate(self, page, url):
        # Playwright normally follows redirects without routing each hop. Inspect
        # the first response instead, especially for edit -> blank newpost.
        redirects = []

        def direct(route):
            response = route.fetch(max_redirects=0, timeout=15000)
            if 300 <= response.status < 400:
                redirects.append(urljoin(url, response.headers.get('location', '')))
                route.abort()
            else:
                route.fulfill(response=response)

        page.route(re.compile('^' + re.escape(url) + '$'), direct, times=1)
        try:
            response = page.goto(url, wait_until='domcontentloaded', timeout=20000)
        except Exception:
            if len(redirects) == 1 and login_url(redirects[0]):
                raise LoginRequired() from None
            raise
        check(response and response.status == 200 and response.url == page.url == url
              and not redirects and not self.interrupted)

    def _confirmed_empty(self, page):
        probe = {'op': 'managedReady', 'url': self.manage_url}
        state = page.wait_for_function(DOM, arg=probe, polling=100).json_value()
        check(page.url == self.manage_url and state in ('empty', 'rows'))
        # An initial zero can precede the async list response. Require the
        # same positive evidence at each sample over half a second.
        for _ in range(5):
            if state == 'rows':
                return False
            page.wait_for_timeout(100)
            state = page.evaluate(DOM, probe)
            check(page.url == self.manage_url and state in ('empty', 'rows'))
        return state == 'empty'

    def managed(self):
        with self.tab() as page:
            self.navigate(page, self.manage_url)
            # After submission we still need a real row to identify the saved post.
            if self.q['action'] == 'create' and not self.sent and self._confirmed_empty(page):
                return []
            page.locator('li strong a[href]').first.wait_for(state='visible')
            rows = page.evaluate(DOM, {'op': 'managed', 'category': self.q['category']})
            check(page.url == self.manage_url and rows and len(rows) <= 100)
            seen = set()
            previous = None
            for row in rows:
                match = re.fullmatch(re.escape(self.origin) + r'/([1-9][0-9]{0,19})', row.pop('url'))
                check(match and match[1] not in seen and row['title'])
                row['id'] = match[1]
                seen.add(match[1])
                day = datetime.strptime(row['day'], '%Y%m%d')
                check(previous is None or previous >= day)
                previous = day
            # Do not infer the daily total from a truncated page of today's posts.
            check(rows[-1]['day'] < self.q['slot'][:8]
                  or page.evaluate(DOM, {'op': 'completeList', 'count': len(rows)}))
            return rows

    def editor_url(self, post_id):
        if post_id is None:
            check(self.q['action'] == 'create')
            return self.origin + '/manage/newpost/?type=post'
        check(re.fullmatch('[1-9][0-9]{0,19}', post_id))
        check(self.q['action'] == 'create' or self.q['postId'] == post_id)
        return self.origin + '/manage/newpost/' + post_id + '?type=post&returnURL=/manage/posts/'

    @contextmanager
    def editor(self, post_id):
        url = self.editor_url(post_id)
        with self.tab() as page:
            page.route('**/*', lambda route: self.editor_route(page, post_id, route))
            self.navigate(page, url)
            check(page.evaluate('() => !navigator.serviceWorker?.controller'))
            page.locator('#post-title-inp').wait_for(state='visible')
            page.wait_for_function("""() => window.tinymce?.activeEditor?.initialized &&
                tinymce.activeEditor.getBody() && document.querySelector('#category-btn')""")
            if post_id is not None:
                page.wait_for_function("""() => document.querySelector('#post-title-inp').textContent.trim()
                    && tinymce.activeEditor.getBody().textContent.trim()""")
            check(page.url == url and not self.interrupted)
            page.locator('#category-btn').click()
            page.locator('[role=option]').first.wait_for(state='attached')
            check(page.evaluate(DOM, {'op': 'category', 'select': post_id is None,
                                      'category': self.q['category'], 'url': url}))
            if post_id is not None:
                page.locator('#category-btn').click()
            check(page.url == url and not self.interrupted)
            yield page

    def inspect(self, page, post_id, op, **extra):
        check(not self.interrupted)
        return page.evaluate(DOM, dict(op=op, url=self.editor_url(post_id),
                                       title=self.q['title'], category=self.q['category'], **extra))

    def snapshot(self, page, post_id):
        value = self.inspect(page, post_id, 'snapshot')
        check(value and value['html'] and value['blocks'])
        return value

    def public(self, post_id):
        # Isolated, cookie-free request. Parse inert HTML without visiting the
        # article in a logged-in browser or executing skin/advertising scripts.
        url = self.origin + '/' + post_id
        client = self.requests.new_context(extra_http_headers={'Cache-Control': 'no-cache'})
        try:
            response = client.get(url, max_redirects=0, timeout=15000)
            check(response.status == 200 and response.url == url
                  and response.headers.get('content-type', '').lower().startswith('text/html'))
            raw = response.body()
            check(0 < len(raw) <= 8 * 1024 * 1024)
        finally:
            client.dispose()
        with self.tab() as page:
            page.route('**/*', lambda route: route.abort())
            blocks = page.evaluate(DOM, {'op': 'public', 'html': raw.decode('utf-8'),
                                         'title': self.q['title'], 'url': url})
            check(blocks)
            return blocks

    def prepare(self, page, post_id, body, baseline):
        check(self.inspect(page, post_id, 'prepare', body=body, creating=post_id is None,
                           baseline=baseline))

    def enrich(self, page, files, cards):
        self.enriching = page
        page.add_script_tag(path=str(HERE / 'tistory-editor-helpers.js'))
        for rank, payload in sorted(files.items()):
            check(page.url == self.editor_url(self.q.get('postId')) and not self.interrupted)
            page.locator('[aria-label="첨부"]:visible').click()
            with page.expect_file_chooser(timeout=5000) as chooser:
                page.locator('#attach-image').click()
            check(page.evaluate('(item) => beginDaumInlineUpload(item)',
                                {'filename': payload['name'], 'marker': f'trend-image-{rank}'}))
            chooser.value.set_files(payload, timeout=5000)
            page.wait_for_function("""() => ['ready', 'uncertain'].includes(pollDaumInlineUpload())""",
                                   timeout=30000, polling=200)
            check(not self.interrupted and page.evaluate('() => finishDaumInlineUpload()'))
        lead = next((files[r] for r in sorted(files) if r != 4), None)
        if lead:
            selected = page.evaluate('(name) => setRepresentImageFromEditor({targetFilename:name})',
                                     lead['name'])
            check(selected and selected.get('success') is True)
        for url in cards:
            check(page.url == self.editor_url(self.q.get('postId')) and not self.interrupted)
            check(page.evaluate('(url) => prepareOGPlaceholder(url).success', url))
            page.keyboard.press('Enter')
            page.wait_for_function('(url) => getOGCardStatus(url).found', arg=url)
            check(page.evaluate('(url) => verifyOGCard(url).found', url))
        page.evaluate("""() => {
            const e = tinymce.activeEditor;
            e.setDirty(true); e.fire('change'); e.save();
        }""")
        self.enriching = None

    def dialog(self, page, creating):
        check(page.url == self.editor_url(self.q.get('postId')) and not self.interrupted)
        page.locator('#publish-layer-btn').click()
        dialog = page.locator('[role=dialog]')
        dialog.wait_for(state='visible')
        radio = dialog.locator('input[type=radio][value="20"]')
        if creating and not radio.is_checked():
            radio.check(force=True)
        check(radio.is_checked())

    def submit(self, page, post_id, staged):
        # One synchronous check + click, no fallbacks after a timeout.
        check(self.effects and not self.sent and self.armed is None)
        self.armed = page
        check(self.inspect(page, post_id, 'submit', staged=staged))
        page.wait_for_url(self.manage_url, wait_until='domcontentloaded', timeout=30000)
        check(self.sent and page.url == self.manage_url and not self.interrupted)
