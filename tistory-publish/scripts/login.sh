#!/usr/bin/env bash
# login.sh — Tistory 카카오 로그인 세션 복구 스크립트
# publish.sh 실행 전 로그인 세션이 만료됐을 때 사용
#
# 사용:
#   bash scripts/login.sh --cred-file /path/to/credentials.json [--blog your-blog.tistory.com] [--cdp-port 18800]
#
# 자격증명 파일 형식 (JSON 또는 key: value):
#   {"email": "...", "password": "..."}
#   또는
#   email: ...
#   password: ...
#
# 환경변수로도 지정 가능:
#   TISTORY_CRED_FILE=/path/to/credentials.json

set -euo pipefail

CDP_PORT="${TISTORY_CDP_PORT:-18800}"
CRED_FILE="${TISTORY_CRED_FILE:-}"
BLOG="${TISTORY_BLOG:-}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

while [[ $# -gt 0 ]]; do
  case $1 in
    --cdp-port) CDP_PORT="$2"; shift 2 ;;
    --cred-file) CRED_FILE="$2"; shift 2 ;;
    --blog) BLOG="$2"; shift 2 ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

if [[ ! "$CDP_PORT" =~ ^[0-9]{1,5}$ ]] || (( 10#$CDP_PORT < 1 || 10#$CDP_PORT > 65535 )); then
  echo "--cdp-port must be 1..65535" >&2
  exit 1
fi
CDP_PORT=$((10#$CDP_PORT))

if [[ -z "$CRED_FILE" ]]; then
  echo "❌ 자격증명 파일 미지정"
  echo "   사용: bash login.sh --cred-file /path/to/credentials.json"
  echo "   또는: TISTORY_CRED_FILE=/path/to/cred.json bash login.sh"
  exit 1
fi

if [[ ! -f "$CRED_FILE" ]]; then
  echo "❌ 자격증명 파일 없음"
  exit 1
fi

python3 - "$CDP_PORT" "$CRED_FILE" "$BLOG" "$SCRIPT_DIR" << 'PYTHON_SCRIPT'
import sys, json, time, re, os
from contextlib import ExitStack
from urllib.parse import urlsplit

sys.path.insert(0, sys.argv[4])
from cdp_owned_tab_cleanup import owned_page


class LoginStopped(Exception):
    pass


class HumanChallenge(LoginStopped):
    pass


def login_diagnostic(stage, result, started):
    elapsed = int((time.monotonic() - started) * 1000)
    print(f'Tistory login: stage={stage} result={result} elapsed_ms={elapsed}',
          file=sys.stderr, flush=True)


def secure_host(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme == 'https' and parts.username is None and parts.password is None
                and parts.port in (None, 443)):
            return parts.hostname
    except ValueError:
        pass
    return None


def is_login_page(url, blog):
    host = secure_host(url)
    if host in ('accounts.kakao.com', 'kauth.kakao.com', 'logins.daum.net'):
        return True
    if not host or not (host == blog or host == 'tistory.com' or host.endswith('.tistory.com')):
        return False
    path = urlsplit(url).path
    return path == '/auth/login' or path.startswith('/auth/login/')


def guard_human_challenge(page):
    # 표시된 인증 요구만 검사하며 본문/URL/예외 원문은 출력하지 않는다.
    path = urlsplit(page.url).path.lower()
    challenge = page.locator(
        'iframe[src*="captcha" i], iframe[title*="challenge" i], '
        'iframe[title*="recaptcha" i], input[autocomplete="one-time-code"], '
        'input[name*="otp" i], input[name*="captcha" i], '
        '[id*="captcha" i], [class*="captcha" i]')
    text = page.locator('body').inner_text(timeout=2000)
    if (any(challenge.nth(i).is_visible() for i in range(challenge.count()))
            or re.search(r'/(?:captcha|challenge|two[-_]?step|2fa|mfa|verify)(?:/|$)', path)
            or re.search(r'captcha|2단계\s*인증|추가\s*인증|본인\s*인증|'
                         r'인증\s*번호|보안\s*문자|로봇이\s*아닙|'
                         r'two[- ](?:step|factor)|verification\s*code|verify\s+you\s+are\s+human',
                         text, re.I)):
        raise HumanChallenge('사용자 인증이 필요합니다. 브라우저에서 직접 인증 후 다시 실행하세요.')


def is_simple_login(page):
    url = page.url
    return secure_host(url) == 'accounts.kakao.com' and urlsplit(url).path.rstrip('/') == '/login/simple'


def login_form(page):
    ids = page.locator('input[placeholder*="이메일"]:visible, input[placeholder*="아이디"]:visible, '
                       'input[type="email"]:visible, input[name="loginId"]:visible')
    passwords = page.locator('input[type="password"]:visible')
    return ids, passwords


def select_simple_account(page, expected_id, blog):
    guard_human_challenge(page)
    if not expected_id or any(mark in expected_id for mark in ('*', '…', '•')):
        raise LoginStopped('완전한 예상 계정 식별자가 필요합니다. 자격증명 설정을 확인하세요.')
    deadline = time.monotonic() + 15
    delay = 0.25
    while True:
        guard_human_challenge(page)
        matches = []
        if time.monotonic() < deadline:
            if not is_login_page(page.url, blog):
                return 'left-login'
            if not is_simple_login(page) and secure_host(page.url) == 'accounts.kakao.com':
                ids, passwords = login_form(page)
                if ids.count() and passwords.count():
                    return 'form'
            elif is_simple_login(page):
                buttons = page.locator('button, a.wrap_profile[role="button"]')
                for i in range(buttons.count()):
                    button = buttons.nth(i)
                    if button.is_visible() and button.is_enabled():
                        # 표시된 독립 행의 전체 식별자만 허용한다.
                        if expected_id in [line.strip() for line in button.inner_text().splitlines()]:
                            matches.append(button)
        if len(matches) > 1 or time.monotonic() >= deadline:
            raise LoginStopped('간편로그인 계정을 유일하게 확인할 수 없습니다. '
                               '브라우저에서 예상 계정으로 직접 로그인 후 다시 실행하세요.')
        if len(matches) == 1:
            guard_human_challenge(page)
            # 검사 중 이동했다면 이전 화면의 버튼을 선택하지 않는다.
            if is_simple_login(page) and time.monotonic() < deadline:
                matches[0].click(timeout=5000)
                return 'selected'
        # 렌더링/활성화를 기다리되 제한 시간을 늘리거나 선택을 재시도하지 않는다.
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 1.0)


def wait_login_state(page, blog, allow_simple=False, allow_form=True):
    deadline = time.monotonic() + 15
    while True:
        guard_human_challenge(page)
        if not is_login_page(page.url, blog):
            return 'left-login'
        if allow_simple and is_simple_login(page):
            return 'simple'
        if allow_form and not is_simple_login(page) and secure_host(page.url) == 'accounts.kakao.com':
            ids, passwords = login_form(page)
            if ids.count() and passwords.count():
                return 'form'
        if time.monotonic() >= deadline:
            raise LoginStopped('로그인 화면 전환을 확인하지 못했습니다. '
                               '브라우저에서 로그인 상태를 확인 후 다시 실행하세요.')
        time.sleep(0.2)


class SubmitObservation:
    """Observe at most one Kakao POST on the owned page; never read its payload."""

    def __init__(self, page, started):
        self.page = page
        self.started = started
        self.seen = None
        self.response_seen = False

    def on_request(self, request):
        if (self.seen is None and request.method == 'POST'
                and secure_host(request.url) == 'accounts.kakao.com'
                and urlsplit(request.url).path.rstrip('/') in (
                    '/login', '/login/authenticate', '/weblogin/auth', '/weblogin/authenticate',
                    '/api/v2/login/authenticate.json')):
            # Requests from an iframe or from a worker aren't the form submit.
            try:
                matches = request.frame == self.page.main_frame
            except Exception:
                matches = False
            if matches:
                self.seen = request
                login_diagnostic('form-request', 'observed', self.started)

    def on_response(self, response):
        if self.seen is not None and response.request == self.seen and not self.response_seen:
            self.response_seen = True
            login_diagnostic('form-response', 'observed', self.started)


def submit_password_form(page, blog):
    started = time.monotonic()
    observation = SubmitObservation(page, started)
    with ExitStack() as cleanup:
        for event, callback in (('request', observation.on_request),
                                ('response', observation.on_response)):
            page.on(event, callback)
            cleanup.callback(page.remove_listener, event, callback)
        try:
            try:
                page.locator('button[type="submit"]:visible, button:has-text("로그인"):visible').first.click(timeout=5000)
            except Exception:
                login_diagnostic('form-click', 'unconfirmed', started)
                raise
            login_diagnostic('form-click', 'completed', started)
            try:
                wait_login_state(page, blog, allow_form=False)
            except HumanChallenge:
                login_diagnostic('post-submit-transition', 'human-challenge', started)
                raise
            except Exception:
                login_diagnostic('post-submit-transition', 'unconfirmed', started)
                raise
            login_diagnostic('post-submit-transition', 'left-login', started)
        finally:
            if observation.seen is None:
                login_diagnostic('form-request', 'not-observed', started)
            elif not observation.response_seen:
                login_diagnostic('form-response', 'not-observed', started)


def guard_password_form(page):
    guard_human_challenge(page)
    if secure_host(page.url) != 'accounts.kakao.com':
        raise LoginStopped('카카오 로그인 양식의 출처를 확인하지 못했습니다.')


def complete_kakao_login(page, kakao_id, kakao_pw, blog):
    stage = 'initial-login-state'
    started = time.monotonic()
    try:
        state = wait_login_state(page, blog, allow_simple=True)
        if state == 'simple':
            stage = 'simple-account-selection'
            started = time.monotonic()
            state = select_simple_account(page, kakao_id, blog)
            if state == 'selected':
                stage = 'post-selection-transition'
                started = time.monotonic()
                state = wait_login_state(page, blog)
    except HumanChallenge:
        login_diagnostic(stage, 'human-challenge', started)
        raise
    except Exception:
        login_diagnostic(stage, 'unconfirmed', started)
        raise
    if state == 'left-login':
        return
    guard_password_form(page)
    ids, passwords = login_form(page)
    ids.first.fill(kakao_id, timeout=5000)
    guard_password_form(page)
    passwords.first.fill(kakao_pw, timeout=5000)
    guard_password_form(page)
    submit_password_form(page, blog)


def canonical_editor_host(blog, configured_pair):
    # Bind the override to exactly one configured custom blog. Neither the
    # redirect nor membership in the shared tistory.com domain proves identity.
    alias, separator, canonical = configured_pair.strip().lower().partition('=')
    if (separator and blog and alias == blog and blog != 'tistory.com'
            and not blog.endswith('.tistory.com')
            and re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.tistory\.com', canonical)):
        return canonical
    return None


def is_manage_editor(url, blog, canonical=None):
    host = secure_host(url)
    matches_host = bool(host and host in (blog, canonical)) if blog else bool(host and (
        host == 'tistory.com' or host.endswith('.tistory.com')))
    return matches_host and urlsplit(url).path.rstrip('/') == '/manage/newpost'


def verify_manage_editor(page, response, blog, canonical=None):
    started = time.monotonic()
    try:
        guard_human_challenge(page)
        if (response is None or not 200 <= response.status < 300
                or not is_manage_editor(response.url, blog, canonical)
                or not is_manage_editor(page.url, blog, canonical)
                or secure_host(response.url) != secure_host(page.url)):
            raise LoginStopped('티스토리 관리 화면 접근을 확인하지 못했습니다.')
        # The current publisher uses this exact title control in the editor.
        page.locator('#post-title-inp').wait_for(state='visible', timeout=25000)
        guard_human_challenge(page)
        if (not is_manage_editor(page.url, blog, canonical)
                or secure_host(response.url) != secure_host(page.url)):
            raise LoginStopped('티스토리 관리 화면 접근을 확인하지 못했습니다.')
    except LoginStopped:
        login_diagnostic('manage-screen', 'unconfirmed', started)
        raise
    except Exception:
        login_diagnostic('manage-screen', 'unconfirmed', started)
        raise LoginStopped('티스토리 관리 화면 접근을 확인하지 못했습니다.') from None
    login_diagnostic('manage-screen', 'verified', started)


def exempt_local_cdp_from_proxy(port):
    # The Playwright driver inherits this environment when it starts. Its
    # npm_config_no_proxy can take precedence over the standard exclusion list.
    endpoint = f'127.0.0.1:{port}'
    for key in ('no_proxy', 'NO_PROXY', 'npm_config_no_proxy', 'NPM_CONFIG_NO_PROXY'):
        value = os.environ.get(key)
        if value and value != '*' and endpoint not in re.split(r'[,\s]+', value):
            os.environ[key] = f'{value},{endpoint}'
    if not (os.environ.get('no_proxy') or os.environ.get('NO_PROXY')):
        os.environ['NO_PROXY'] = endpoint


CDP_PORT = sys.argv[1]
CRED_FILE = sys.argv[2]
BLOG = sys.argv[3].strip().lower()
if BLOG and not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+', BLOG):
    print('❌ 블로그 호스트 이름을 확인하세요.', flush=True)
    sys.exit(1)
CDP_URL = f"http://127.0.0.1:{CDP_PORT}"
TARGET_URL = f"https://{BLOG}/manage/newpost/?type=post" if BLOG else "https://www.tistory.com/manage/newpost/?type=post"
CANONICAL_EDITOR_HOST = canonical_editor_host(BLOG, os.environ.get('TISTORY_EDITOR_HOST_PAIR', ''))

with open(CRED_FILE) as f:
    content = f.read()
# Support both JSON and YAML-like (key: value) format
kakao_id = ""
kakao_pw = ""
try:
    cred = json.loads(content)
    kakao_id = cred.get("email") or cred.get("id") or ""
    kakao_pw = cred.get("password") or cred.get("pw") or ""
except json.JSONDecodeError:
    import re
    m_email = re.search(r'email:\s*(.+)', content)
    m_pw = re.search(r'password:\s*(.+)', content)
    if m_email: kakao_id = m_email.group(1).strip()
    if m_pw: kakao_pw = m_pw.group(1).strip()
if not kakao_id or not kakao_pw:
    print("❌ 자격증명 불완전 (email/password 필드 확인)")
    sys.exit(1)

from playwright.sync_api import sync_playwright

exempt_local_cdp_from_proxy(CDP_PORT)
with sync_playwright() as p, ExitStack() as tabs:
    browser = p.chromium.connect_over_cdp(CDP_URL)
    ctx = browser.contexts[0] if browser.contexts else browser.new_context()
    page = tabs.enter_context(owned_page(ctx, CDP_PORT))

    print('Tistory 로그인 확인', flush=True)
    try:
        started = time.monotonic()
        try:
            response = page.goto(TARGET_URL, wait_until='domcontentloaded', timeout=20000)
        except Exception:
            login_diagnostic('initial-navigation', 'unconfirmed', started)
            raise
        if not is_login_page(page.url, BLOG):
            verify_manage_editor(page, response, BLOG, CANONICAL_EDITOR_HOST)
            print('✅ 이미 로그인됨', flush=True)
            sys.exit(0)
        login_diagnostic('initial-navigation', 'login-required', started)
        guard_human_challenge(page)
        host = secure_host(page.url)
        if host not in ('accounts.kakao.com', 'kauth.kakao.com', 'logins.daum.net'):
            started = time.monotonic()
            try:
                page.locator('a:has-text("카카오계정으로 로그인"), button:has-text("카카오계정으로 로그인")').first.click(timeout=5000)
                page.wait_for_url(lambda url: secure_host(url) == 'accounts.kakao.com', timeout=10000)
            except Exception:
                login_diagnostic('kakao-entry', 'unconfirmed', started)
            else:
                login_diagnostic('kakao-entry', 'observed', started)
        complete_kakao_login(page, kakao_id, kakao_pw, BLOG)
        started = time.monotonic()
        try:
            response = page.goto(TARGET_URL, wait_until='domcontentloaded', timeout=20000)
        except Exception:
            login_diagnostic('manage-screen', 'unconfirmed', started)
            raise
        verify_manage_editor(page, response, BLOG, CANONICAL_EDITOR_HOST)
    except LoginStopped as exc:
        print(f"❌ {exc}", flush=True)
        sys.exit(1)
    except Exception:
        # Playwright 예외에는 입력값/DOM이 포함될 수 있으므로 원문 출력 금지.
        print('❌ 로그인 자동화를 완료하지 못했습니다. 브라우저에서 로그인 상태를 확인 후 다시 실행하세요.', flush=True)
        sys.exit(1)
    print('✅ 로그인 성공', flush=True)
PYTHON_SCRIPT
