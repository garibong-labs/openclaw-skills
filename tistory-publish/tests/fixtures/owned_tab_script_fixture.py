"""Test interpreter for the unmodified shell entry points and exact-target worker."""

import builtins
import fcntl
import io
import json
import os
from pathlib import Path
import runpy
import signal
import socket
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace
import urllib.request

ROOT = Path(os.environ['TAB_TEST_ROOT'])
SCENARIO = os.environ['TAB_TEST_SCENARIO']
BLOG = os.environ['TAB_TEST_BLOG']
PORT = os.environ['TAB_TEST_PORT']
ORIGIN = f'https://{BLOG}'
POST = ORIGIN + '/123'
TITLE = 'Fixture post'
WORKER = 'cdp_owned_tab_cleanup.py'
SECRET = 'fixture-sensitive-metadata'


def event(kind, *details):
    with (ROOT / 'events').open('a') as stream:
        stream.write(json.dumps([kind, *details]) + '\n')


def targets():
    return json.loads((ROOT / 'targets').read_text())


def save_targets(value):
    (ROOT / 'targets').write_text(json.dumps(value))


def forbidden(*args, **kwargs):
    event('forbidden')
    raise AssertionError('real network or unscoped close attempted by fixture')


class Response(io.BytesIO):
    def __init__(self, payload):
        super().__init__(payload)
        self.status = 200
        self.headers = {'Content-Length': str(len(payload))}


def fetch(request, *, timeout):
    url = request.full_url
    if url == ORIGIN + '/rss':
        return Response(b'<rss><channel/></rss>')
    assert url == POST, url
    event('verify_public')
    body = 'short' if SCENARIO in ('legacy-warning', 'public-fail') else 'a' * 150
    return Response(f'<article>{body}</article>'.encode())


class TabList:
    def open(self, url, *, timeout):
        root = f'http://127.0.0.1:{PORT}/json/'
        assert url.startswith(root), url
        path = url[len(root):]
        pages = targets()
        if path == 'list':
            event('list')
            if SCENARIO == 'disconnected':
                raise ConnectionError(SECRET)
            if (SCENARIO == 'malformed-before' or
                    (SCENARIO == 'malformed-after' and len(pages) == 1)):
                return Response(b'[{"id":"user","title":"fixture-sensitive-metadata"}]')
            return Response(json.dumps(pages).encode())
        assert path.startswith('close/'), path
        target_id = path.split('/')[1]
        assert target_id.startswith('owned-'), target_id
        state_path = ROOT / 'evidence' / 'state.json'
        state = json.loads(state_path.read_text()) if state_path.exists() else None
        lock_path = Path(f'/tmp/tistory-publish-{BLOG}.lock')
        held = False
        if lock_path.exists():
            with lock_path.open() as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    held = True
        event('close', target_id, state, held)
        if SCENARIO not in ('ack-only', 'publisher-recovery-ack-only'):
            save_targets([page for page in pages if page['id'] != target_id])
        return Response(b'Target is closing')


class Locator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector
        self.first = self

    def count(self):
        return int('visible' in self.selector)

    def inner_text(self, **kwargs):
        needs_human = (SCENARIO == 'login-challenge'
                       or (SCENARIO == 'login-post-recovery-challenge' and self.page.navigations == 2)
                       or (SCENARIO == 'publisher-recovery-challenge' and self.page.id == 'owned-2'))
        if self.page.login_clicks and SCENARIO == 'login-post-recovery-rejection':
            return '비밀번호가 일치하지 않습니다. ' + SECRET
        return 'verification code' if needs_human else ''

    def is_visible(self):
        return self.selector == '#post-title-inp'

    def wait_for(self, **kwargs):
        if self.selector == '#post-title-inp' and SCENARIO == 'publisher-recovery-drift':
            self.page.location = 'https://other.example.test/manage/newpost/'
        if self.selector == '#post-title-inp' and SCENARIO in (
                'login-editor-marker-missing', 'login-post-recovery-marker-missing',
                'publisher-recovery-hidden-title', 'publisher-recovery-verified-hidden-title'):
            raise RuntimeError(SECRET)

    def fill(self, value, **kwargs):
        assert (SCENARIO == 'login-form-error' or SCENARIO.startswith('login-post-recovery')) and value.startswith('synthetic')
        if SCENARIO == 'login-form-error':
            raise RuntimeError(SECRET)

    def click(self, **kwargs):
        if self.selector == '#publish-btn':
            self.page.submit()
        if SCENARIO.startswith('login-post-recovery') and self.selector.startswith('button[type="submit"]'):
            self.page.login_clicks += 1
            event('password_submit', self.page.id)
            if SCENARIO != 'login-post-recovery-rejection':
                self.page.location = ORIGIN + '/manage/newpost/'


class Page:
    close = forbidden

    def __init__(self, context, entry):
        self.context = context
        self.id = entry['id']
        self.location = entry['url']
        self.keyboard = SimpleNamespace(press=lambda key: event('key', key))
        self.submitted = False
        self.probe = False
        self.login_clicks = 0
        self.navigations = 0

    @property
    def url(self):
        if self.submitted and SCENARIO in ('mk-unknown', 'target-closed'):
            raise RuntimeError('Target closed')
        return self.location

    def goto(self, url, **kwargs):
        assert self.context.active
        assert url.startswith(ORIGIN + '/'), url
        event('goto', self.id, url)
        if SCENARIO == 'login-goto-error':
            raise RuntimeError('fixture navigation failure')
        if SCENARIO == 'login-form-error' or (SCENARIO.startswith('login-post-recovery') and not self.login_clicks):
            url = 'https://accounts.kakao.com/login/'
        if SCENARIO == 'login-wrong-origin':
            url = 'https://different.example.test/manage/newpost/?private-marker'
        if SCENARIO in ('login-custom-editor', 'login-post-recovery-custom') and url.startswith(ORIGIN):
            url = 'https://fixture-canonical.tistory.com/manage/newpost/?private-marker'
        self.navigations += 1
        if SCENARIO.startswith('publisher-recovery-') and '/manage/newpost' in url:
            self.dialog(SimpleNamespace(type='alert', message=SECRET,
                                        accept=lambda: event('dialog_handled', self.id)))
            if self.id == 'owned-1' or SCENARIO == 'publisher-recovery-still-login':
                url = 'https://accounts.kakao.com/login/?' + SECRET
            elif SCENARIO.endswith(('-paired', '-unmapped', '-split-host')):
                url = 'https://fixture-canonical.tistory.com/manage/newpost/'
            elif SCENARIO == 'publisher-recovery-wrong-path':
                url = ORIGIN + '/manage/posts/'
            elif SCENARIO == 'publisher-recovery-timeout':
                raise TimeoutError(SECRET)
            elif SCENARIO == 'publisher-recovery-reentry-alarm':
                event('reentry_deadline', signal.alarm(0))
                signal.raise_signal(signal.SIGALRM)
        self.probe = url == POST
        self.location = url
        response_url = ORIGIN + '/manage/newpost/' if (SCENARIO == 'publisher-recovery-split-host'
                                                       and self.id == 'owned-2') else url
        return SimpleNamespace(status=403 if SCENARIO in ('login-editor-denied',
                               'login-post-recovery-denied', 'publisher-recovery-denied') else 200,
                               url=response_url)

    def submit(self):
        self.submitted = True
        self.location = ORIGIN + '/manage/posts/'
        event('submit', self.id)

    def title(self):
        return "Fixture editor"

    def on(self, kind, callback):
        if kind == 'dialog':
            event('dialog', self.id)
            self.dialog = callback

    def remove_listener(self, *args):
        pass

    def add_script_tag(self, **kwargs):
        pass

    def locator(self, selector):
        return Locator(self, selector)

    def is_closed(self):
        return False

    def evaluate(self, script, *args):
        assert self.context.active
        if SCENARIO == 'publisher-recovery-no-tinymce' and script.startswith("typeof tinymce"):
            return False
        if self.probe:
            event('probe', self.id)
            if SCENARIO == 'probe-error':
                raise RuntimeError('fixture probe failure')
            return {'gapPersists': False}
        if (SCENARIO == 'publisher-recovery-tinymce-drift'
                and script.startswith("typeof tinymce !== 'undefined'")):
            self.location = 'https://other.example.test/manage/newpost/'
        if 'ogCount:' in script and 'bodyLength:' in script:
            return {'title': ''}
        if "typeof insertContent === 'function'" in script:
            if SCENARIO == 'exception':
                raise RuntimeError('fixture editor failure')
            if SCENARIO == 'editor-fail':
                return False
        if "querySelectorAll('[role=option]')" in script:
            return 'ok: category'
        if 'getContent().length' in script or 'editor-tistory' in script and script.startswith('document.'):
            return 150
        if 'getOGPlaceholder' in script:
            return [ORIGIN + '/source'] if SCENARIO in ('probe', 'probe-error') else []
        if script.startswith('(url) => prepareOGPlaceholder'):
            return {'success': True}
        if 'typeof prepareOGPlaceholder' in script:
            return True
        if 'getOGCardStatus' in script:
            return {'found': True, 'ogCardCount': 1}
        if 'cleanupOGResiduals' in script:
            return {'ogCards': 1}
        if 'targetSrc: src' in script:
            return {'success': True, 'imageUrl': args[0]}
        if '? \'yes\' : \'no\'' in script:
            return 'yes'
        if '? \'open\' : \'closed\'' in script:
            return 'closed'
        if 'dialogButtons,' in script:
            return {'dialogButtons': [{'text': '공개 발행'}],
                    'radios': [{'value': '20', 'checked': True}]}
        if 'readyForNativeClick' in script:
            return {'readyForNativeClick': True}
        if 'strong a[href*=' in script:
            if self.submitted or SCENARIO in ('duplicate', 'publisher-recovery-duplicate'):
                return [{'href': POST, 'text': TITLE}]
            return []
        if "const links = document.querySelectorAll('a')" in script:
            return POST
        if 'b.click(); return;' in script and ('공개 발행' in script or '비공개 저장' in script):
            self.submit()
        if 'b.click(); return true;' in script and '공개 발행' in script:
            event('resave', self.id)
            self.location = ORIGIN + '/manage/posts/'
        return True


class Context:
    close = forbidden

    def __init__(self):
        self.pages = [Page(self, entry) for entry in targets()]
        self.active = True

    def new_page(self):
        assert self.active
        counter = ROOT / 'counter'
        number = (int(counter.read_text()) if counter.exists() else 0) + 1
        counter.write_text(str(number))
        if number == 2 and SCENARIO == 'publisher-recovery-new-page-error':
            raise RuntimeError(SECRET)
        entry = {'id': f'owned-{number}', 'type': 'page', 'url': 'about:blank'}
        save_targets(targets() + [entry])
        event('create', entry['id'])
        return Page(self, entry)

    def new_cdp_session(self, page):
        def send(command):
            assert command == 'Target.getTargetInfo'
            event('capture', page.id)
            if (SCENARIO == 'unknown-owner'
                    or SCENARIO == 'publisher-recovery-no-capture' and page.id == 'owned-1'
                    or SCENARIO == 'publisher-recovery-new-no-capture' and page.id == 'owned-2'):
                raise RuntimeError(SECRET)
            return {'targetInfo': {'targetId': page.id, 'type': 'page'}}

        return SimpleNamespace(send=send, detach=lambda: event('detach', page.id))


class Playwright:
    def __enter__(self):
        event('driver_start')
        self.context = None
        if SCENARIO == 'login-proxy':
            keys = ('no_proxy', 'NO_PROXY', 'npm_config_no_proxy', 'NPM_CONFIG_NO_PROXY',
                    'HTTP_PROXY', 'https_proxy', 'ALL_PROXY')
            event('driver_proxy_env', {key: os.environ[key] for key in keys if key in os.environ})
        self.chromium = SimpleNamespace(connect_over_cdp=self.connect)
        return self

    def __exit__(self, *args):
        if self.context:
            self.context.active = False
        event('disconnect')
        if SCENARIO == 'publisher-recovery-disconnect-error':
            raise RuntimeError(SECRET)
        if SCENARIO == 'publisher-recovery-disconnect-timeout':
            assert signal.getsignal(signal.SIGALRM) != signal.SIG_DFL
            signal.raise_signal(signal.SIGALRM)

    def connect(self, url, **kwargs):
        assert url == f'http://127.0.0.1:{PORT}', url
        event('attach', kwargs.get('timeout'))
        if SCENARIO == 'publisher-recovery-reattach-error' and (ROOT / 'counter').exists():
            raise TimeoutError(SECRET)
        self.context = Context()
        return SimpleNamespace(contexts=[self.context], close=forbidden)


def patch_mk_inputs():
    from mk_article_image_publisher import MKArticleImages

    def setup(self, *, enabled, evidence_dir, **kwargs):
        assert enabled
        self.enabled = self.ready = True
        self.evidence = Path(evidence_dir)
        self.evidence.mkdir(mode=0o700)
        self.phase = 'draft'
        self.post_url = self.post_id = None
        self.submitted = False
        self.banner_src = ORIGIN + '/fixture.jpg'

    def snapshot(self, phase, html, *args):
        assert phase == 'public' and '<article>' in html
        raise RuntimeError('fixture public gate rejected')

    # Exercise the real submission state, confirmation, failure and evidence writes.
    MKArticleImages.__init__ = setup
    MKArticleImages.check_binding = lambda self: None
    MKArticleImages.upload_articles = lambda *args: None
    MKArticleImages.upload_banner = lambda *args: None
    MKArticleImages.editor_gate = lambda *args: None
    MKArticleImages.snapshot_gate = snapshot


def install():
    socket.socket.connect = socket.socket.connect_ex = forbidden
    urllib.request.urlopen = fetch
    urllib.request.build_opener = lambda *handlers: TabList()
    elapsed = [0.0]

    def advance(seconds):
        elapsed[0] += seconds

    time.sleep = advance
    time.monotonic = lambda: elapsed[0]
    time.time = lambda: 1800000000 + elapsed[0]
    playwright = ModuleType('playwright')
    sync = ModuleType('playwright.sync_api')
    sync.sync_playwright = Playwright
    sync.TimeoutError = TimeoutError
    sys.modules.update({'playwright': playwright, 'playwright.sync_api': sync})

    run, output, file_open = subprocess.run, builtins.print, builtins.open

    def open_fixture(path, *args, **kwargs):
        if SCENARIO == 'login-unreadable-credential' and path == str(ROOT / 'synthetic.json'):
            raise PermissionError(13, 'synthetic read failure', path)
        return file_open(path, *args, **kwargs)

    builtins.open = open_fixture

    def run_fake_worker(command, *args, **kwargs):
        if SCENARIO.startswith('publisher-recovery-') and Path(command[1]).name == 'login.sh':
            event('login_helper')
            if SCENARIO.startswith('publisher-recovery-nested-'):
                env = dict(os.environ, TAB_TEST_SCENARIO='login-post-recovery-' + SCENARIO.split('-')[-1])
                result = run(command, *args, env=env, **kwargs)
                event('helper_done', result.returncode)
                return result
            if SCENARIO == 'publisher-recovery-helper-timeout':
                raise subprocess.TimeoutExpired(command, kwargs['timeout'], output=SECRET)
            if SCENARIO.startswith('publisher-recovery-verified'):
                return subprocess.CompletedProcess(command, 0, SECRET, SECRET)
            code = 1 if SCENARIO.endswith('-auth-failure') else 42
            summary = ('로그인 실패' if code == 1 else
                       '❌ 로그인 화면을 벗어났지만 티스토리 편집기 확인이 완료되지 않았습니다.')
            if SCENARIO.endswith('-unknown-status'):
                summary = SECRET
            return subprocess.CompletedProcess(command, code, summary + '\n', '')
        if Path(command[1]).name == 'cdp_preflight.py':
            event('diagnose', kwargs['timeout'])
            return subprocess.CompletedProcess(command, 0, b'', b'')
        assert Path(command[1]).name == WORKER, command
        return run([command[0], __file__, *command[1:]], *args, **kwargs)

    def record_output(*args, **kwargs):
        output(*args, **kwargs)
        if kwargs.get('file', sys.stdout) is sys.stdout and len(args) == 1:
            line = args[0]
            if isinstance(line, str) and line.startswith('{"success"'):
                event('result', json.loads(line), kwargs.get('flush', False))
            if isinstance(line, str) and ('이미 로그인됨' in line or line.startswith(('❌', '✅ 로그인 성공'))):
                event('login_result', kwargs.get('flush', False))

    subprocess.run = run_fake_worker
    builtins.print = record_output


if __name__ == '__main__':
    install()
    sys.argv.pop(0)
    if sys.argv[0] == '-':
        if SCENARIO.startswith('mk-') and len(sys.argv) == 23:
            sys.path.insert(0, sys.argv[13])
            patch_mk_inputs()
        exec(compile(sys.stdin.read(), '<script heredoc>', 'exec'),
             {'__name__': '__main__'})
    else:
        runpy.run_path(sys.argv[0], run_name='__main__')
