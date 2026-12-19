"""Shared proof rules for the Tistory editor; no browser or credential ownership."""

import re
from unicodedata import normalize
from urllib.parse import urlsplit


EDITOR_UNCONFIRMED_EXIT = 42
EDITOR_UNCONFIRMED_MESSAGE = '❌ 로그인 화면을 벗어났지만 티스토리 편집기 확인이 완료되지 않았습니다.'


def normalize_blog_host(value):
    """Return the ASCII DNS name, '' for default, or None for invalid input."""
    host = normalize('NFC', value.strip().lower())
    if not host:
        return ''
    labels = host.split('.')
    if len(labels) < 2:
        return None
    ascii_labels = []
    for label in labels:
        try:
            encoded = label.encode('idna').decode('ascii')
            # IDNA2003 can silently map an input to a different name (e.g.
            # ß to ss). Require an explicit A-label for lossy Unicode cases.
            if not label.isascii() and encoded.encode('ascii').decode('idna') != label:
                return None
        except UnicodeError:
            return None
        if not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', encoded):
            return None
        ascii_labels.append(encoded)
    result = '.'.join(ascii_labels)
    return result if len(result) <= 253 else None


def secure_host(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme == 'https' and parts.username is None and parts.password is None
                and parts.port in (None, 443)):
            return parts.hostname
    except ValueError:
        pass
    return None


def canonical_editor_host(blog, configured_pair):
    # Bind the override to exactly one configured custom blog. Neither the
    # redirect nor membership in the shared tistory.com domain proves identity.
    alias, separator, canonical = configured_pair.strip().lower().partition('=')
    alias = normalize_blog_host(alias)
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


def matches_editor_navigation(response, page_url, blog, canonical=None):
    return (response is not None
            and is_manage_editor(response.url, blog, canonical)
            and is_manage_editor(page_url, blog, canonical)
            and secure_host(response.url) == secure_host(page_url))


def has_human_challenge(page, visible_text=None):
    # 표시된 인증 요구만 검사하며 본문/URL/예외 원문은 출력하지 않는다.
    path = urlsplit(page.url).path.lower()
    challenge = page.locator(
        'iframe[src*="captcha" i], iframe[title*="challenge" i], '
        'iframe[title*="recaptcha" i], input[autocomplete="one-time-code"], '
        'input[name*="otp" i], input[name*="captcha" i], '
        '[id*="captcha" i], [class*="captcha" i]')
    text = visible_text if visible_text is not None else page.locator('body').inner_text(timeout=2000)
    return bool(any(challenge.nth(i).is_visible() for i in range(challenge.count()))
                or re.search(r'/(?:captcha|challenge|two[-_]?step|2fa|mfa|verify)(?:/|$)', path)
                or re.search(r'captcha|2단계\s*인증|추가\s*인증|본인\s*인증|'
                             r'인증\s*번호|보안\s*문자|로봇이\s*아닙|'
                             r'카카오톡(?:으로|에서)\s*인증|인증\s*요청을\s*보냈습니다|'
                             r'additional\s*verification|verify\s+your\s+identity|'
                             r'two[- ](?:step|factor)|verification\s*code|verify\s+you\s+are\s+human',
                             text, re.I))
