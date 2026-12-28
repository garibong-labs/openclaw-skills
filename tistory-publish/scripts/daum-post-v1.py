#!/usr/bin/env python3
"""Opt-in, single-request Daum publisher. No login, retries or target discovery."""
import fcntl
import hashlib
import html
import json
import os
from pathlib import Path
import pwd
import re
import stat
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from daum_browser_v1 import Conflict, LoginRequired, live_browser

KST = timezone(timedelta(hours=9))
HEX = re.compile('[0-9a-f]{64}')
POST = re.compile('[1-9][0-9]{0,19}')
SLOT = re.compile('[0-9]{8}-(1000|1600)')
LIMIT = 256 * 1024
# Pending updates include the target twice, once in the previous receipt.
RECEIPT_LIMIT = 2 * LIMIT + 2048
LOCK_DIR = Path('/tmp')


def require(ok):
    if not ok:
        raise ValueError()


def guard(ok):
    if not ok:
        raise Conflict()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    return sha(json.dumps(value, sort_keys=True, separators=(',', ':')).encode())


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def decode(raw, limit=LIMIT):
    require(len(raw) <= limit)
    return json.loads(raw.decode('utf-8'), object_pairs_hook=unique)


def plain(value, limit, multiline=False):
    require(isinstance(value, str) and value.strip() and len(value) <= limit)
    require(not re.search(r'[\x00-\x09\x0b-\x1f\x7f-\x9f\ud800-\udfff]', value))
    require(multiline or '\n' not in value)


def validate_link(link):
    require(type(link) is dict and link.keys() == {'title', 'url'})
    plain(link['title'], 300)
    url = link['url']
    plain(url, 2048)
    require(url.startswith('https://') and not re.search(r"""[\s\\<>"'`]""", url))
    parts = urlsplit(url)
    require(parts.port in (None, 443) and parts.username is None and parts.password is None)
    require(re.fullmatch(r'(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+'
                         r'[a-zA-Z]{2,63}(?::443)?', parts.netloc))


def wrapper_target():
    blog = os.environ['DAUM_TRENDS_TISTORY_BLOG']
    category = os.environ['DAUM_TRENDS_TISTORY_CATEGORY']
    port = os.environ['TISTORY_CDP_PORT']
    require(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.tistory\.com', blog))
    plain(category, LIMIT)
    parts = category.split('/')
    require(len(parts) == 2 and all(part and part == part.strip() for part in parts))
    require(re.fullmatch('[1-9][0-9]{0,4}', port) and int(port) <= 65535)
    return dict(blog=blog, category=category, cdpPort=int(port))


def validate(q, target):
    fields = {'version', 'slot', 'action', 'blog', 'category', 'title'}
    require(type(q['version']) is int and q['version'] == 1)
    action = q['action']
    require(action in ('create', 'update', 'verify'))
    require(q['blog'] == target['blog'] and q['category'] == target['category'])
    require(SLOT.fullmatch(q['slot']))
    datetime.strptime(q['slot'][:8], '%Y%m%d')
    plain(q['title'], 200)
    require(q['title'] == q['title'].strip())
    if action != 'create':
        fields.update(('postId', 'revision'))
        require(POST.fullmatch(q['postId']) and HEX.fullmatch(q['revision']))
    if action != 'verify':
        fields.add('sections')
        sections = q['sections']
        require(type(sections) is list and 1 <= len(sections) <= 3)
        ranks = []
        for s in sections:
            require(type(s) is dict and s.keys() == {'rank', 'keyword', 'text', 'links'})
            rank = s['rank']
            require(type(rank) is int and (not ranks or rank > ranks[-1]) and 1 <= rank <= 3)
            ranks.append(rank)
            plain(s['keyword'], 200)
            plain(s['text'], 16000, multiline=True)
            require(type(s['links']) is list and len(s['links']) <= 10)
            for link in s['links']:
                validate_link(link)
        if 'media' in q:
            fields.add('media')
            require(type(q['media']) is list and len(q['media']) <= 4)
            seen = set()
            for m in q['media']:
                require(type(m) is dict and m.keys() == {'rank', 'path', 'sha256'})
                rank = m['rank']
                require(type(rank) is int and rank in ranks + [4] and rank not in seen)
                seen.add(rank)
                plain(m['path'], 1024)
                require(Path(m['path']).is_absolute() and HEX.fullmatch(m['sha256']))
    require(q.keys() == fields)


def private_dir(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o700)


def state_directory():
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    info = home.lstat()
    require(home.is_absolute() and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid() and not info.st_mode & 0o022)
    root = home / '.daum-post-v1'
    root.mkdir(mode=0o700, exist_ok=True)
    private_dir(root)
    return root


def read_file(path, limit, private=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                and not info.st_mode & (0o077 if private else 0o022) and 0 < info.st_size <= limit)
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(limit + 1)
        require(len(data) == info.st_size)
        return data
    finally:
        os.close(fd)


def media_files(q, root):
    result = {}
    for m in q.get('media', []):
        folder = root / 'media'
        private_dir(folder)
        path = Path(m['path'])
        require(str(folder / path.name) == m['path'])
        require(re.fullmatch(r'[\w.-]{1,120}\.(?:jpe?g|png|webp)', path.name, re.I))
        data = read_file(path, 8 * 1024 * 1024)
        require(sha(data) == m['sha256'])
        ext = path.suffix.lower()[1:].replace('jpg', 'jpeg')
        require((ext == 'jpeg' and data.startswith(b'\xff\xd8\xff'))
                or (ext == 'png' and data.startswith(b'\x89PNG\r\n\x1a\n'))
                or (ext == 'webp' and data[:4] == b'RIFF' and data[8:12] == b'WEBP'))
        rank = m['rank']
        # Deliver the checked buffer once. Never let Chrome reopen a caller path.
        result[rank] = {'name': f'daum-{rank}-{m["sha256"][:16]}.{ext}',
                        'mimeType': 'image/' + ext, 'buffer': data}
    return result


def blog_lock(blog):
    return file_lock(LOCK_DIR / f'tistory-publish-{blog}.lock')


@contextmanager
def file_lock(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid())
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def write_receipt(path, data):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        json.dump(data, stream, sort_keys=True, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Pending(Exception):
    pass


def receipt(root, slot, target):
    try:
        raw = read_file(root / (slot + '.json'), RECEIPT_LIMIT, private=True)
    except FileNotFoundError:
        return None
    record = decode(raw, RECEIPT_LIMIT)
    if record.get('pending') is True:
        raise Pending()
    guard(record.keys() == {'slot', 'titleHash', 'postId', 'revision', 'bodyHash'} | target.keys())
    guard(record['slot'] == slot and type(record['cdpPort']) is int
          and all(record[k] == value for k, value in target.items()) and POST.fullmatch(record['postId'])
          and all(HEX.fullmatch(record[k]) for k in ('revision', 'titleHash', 'bodyHash')))
    return record


def normalize(text):
    return ' '.join(text.split())


def render(q, files):
    chunks, blocks, cards = [], [], []

    def paragraph(text, url=None):
        content = html.escape(text).replace('\n', '<br>')
        if url:
            content = f'<a href="{html.escape(url)}" rel="noopener noreferrer">{content}</a>'
        chunks.append(f'<p data-ke-size="size16">{content}</p>')
        blocks.append(['p', normalize(text), url or ''])

    def image(rank):
        if rank in files:
            chunks.append(f'<p data-image-marker="trend-image-{rank}">&#8203;</p>')
            blocks.append(['image', files[rank]['name']])

    paragraph('Daum 실시간 트렌드 · ' + q['slot'] + ' KST')
    for s in q['sections']:
        paragraph(f'{s["rank"]}위 · {s["keyword"]}')
        image(s['rank'])
        paragraph(s['text'])
        for link in s['links']:
            paragraph(link['title'], link['url'])
        # Only send canonical Daum article IDs to the native scrap service.
        for link in s['links'] if q['action'] == 'update' else ():
            url = link['url']
            if re.fullmatch(r'https://v\.daum\.net/v/[A-Za-z0-9]{1,64}', url) and url not in cards:
                cards.append(url)
                chunks.append(f'<p data-og-placeholder="{html.escape(url)}">&#8203;</p>')
                blocks.append(['card', url])
                break
    image(4)
    return ''.join(chunks), blocks, cards


def revision(q, post_id, snapshot):
    return digest([1, q['blog'], q['category'], q['slot'], post_id, q['title'], snapshot])


def check_existing(browser, q, record):
    post_id = q['postId']
    with browser.editor(post_id) as page:
        observed = browser.snapshot(page, post_id)
        guard(revision(q, post_id, observed) == record['revision'])
        guard(digest(observed['blocks']) == record['bodyHash'])
    guard(digest(browser.public(post_id)) == record['bodyHash'])


def check_create(browser, q, sibling):
    guard(q['slot'][:8] == datetime.now(KST).strftime('%Y%m%d'))
    rows = browser.managed()
    guard(not any(normalize(r['title']) == normalize(q['title']) for r in rows))
    today = [r['id'] for r in rows if r['day'] == q['slot'][:8] and r['daum']]
    # Two slots per KST day. Never guess which slot an unowned post belongs to.
    guard(len(today) < 2 and (not today or (sibling and today == [sibling['postId']])))
    return {r['id'] for r in rows}


def publish(browser, q, root, record, sibling, files, target):
    creating = q['action'] == 'create'
    post_id = q.get('postId')
    if creating:
        before = check_create(browser, q, sibling)
    else:
        check_existing(browser, q, record)
        if q['action'] == 'verify':
            return record
    body, blocks, cards = render(q, files)
    path = root / (q['slot'] + '.json')
    intent = dict(target, pending=True, slot=q['slot'], postId=post_id, previous=record)
    with browser.editor(post_id) as page:
        baseline = None
        if not creating:
            baseline = browser.snapshot(page, post_id)
            guard(revision(q, post_id, baseline) == record['revision'])
        browser.prepare(page, post_id, body, baseline)
        if files or cards:
            # Persist before any external delivery. Ambiguous upload is not retryable.
            write_receipt(path, intent)
            browser.effects = True
            browser.enrich(page, files, cards)
        browser.dialog(page, creating)
        staged = browser.snapshot(page, post_id)
        guard(staged['blocks'] == blocks)
        if creating:
            before |= check_create(browser, q, sibling)
        else:
            # Reread the server after preparation, not the locally modified editor.
            check_existing(browser, q, record)
        guard(browser.snapshot(page, post_id) == staged)
        if not browser.effects:
            write_receipt(path, intent)
            browser.effects = True
        browser.submit(page, post_id, staged)
    if creating:
        matches = [r['id'] for r in browser.managed()
                   if r['title'] == q['title'] and r['day'] == q['slot'][:8] and r['daum']]
        guard(len(matches) == 1 and POST.fullmatch(matches[0]) and matches[0] not in before)
        post_id = matches[0]
    with browser.editor(post_id) as page:
        saved = browser.snapshot(page, post_id)
        guard(saved == staged)
    guard(browser.public(post_id) == blocks)
    result = dict(target, slot=q['slot'], titleHash=digest(q['title']),
                  postId=post_id, revision=revision(q, post_id, saved), bodyHash=digest(blocks))
    write_receipt(path, result)
    return result


def execute(raw, args, *, connect=live_browser):
    slot = ''
    browser = None
    status = 'not_submitted'
    try:
        q = decode(raw)
        if isinstance(q, dict) and isinstance(q.get('slot'), str) and SLOT.fullmatch(q['slot']):
            slot = q['slot']
        require(not args and os.environ.get('DAUM_PUBLISH_FIRST') == '1'
                and os.environ.get('DAUM_TRENDS_MANUAL_TEST') != '1')
        target = wrapper_target()
        validate(q, target)
        root = state_directory()
        # Both slots share a private namespace even across different blog locks.
        with blog_lock(target['blog']), file_lock(root / (slot[:8] + '.lock')):
            old = receipt(root, slot, target)
            sibling = None
            if q['action'] == 'create':
                guard(old is None)
                sibling = receipt(root, slot[:9] + ('1600' if slot.endswith('1000') else '1000'), target)
            else:
                guard(old and old['postId'] == q['postId'] and old['revision'] == q['revision']
                      and old['titleHash'] == digest(q['title']))
            files = media_files(q, root)
            with connect(q, target['cdpPort']) as browser:
                result = publish(browser, q, root, old, sibling, files, target)
        post_id = result['postId']
        return dict(version=1, status='public', slot=slot, postId=post_id,
                    url=f'https://{q["blog"]}/{post_id}', revision=result['revision'])
    except Pending:
        status = 'unknown'
    except Conflict:
        status = 'conflict'
    except LoginRequired:
        status = 'auth_required'
    except Exception:
        pass  # Never export browser exceptions, payloads, paths or page contents.
    if browser is not None and browser.effects:
        status = 'unknown'
    return dict(version=1, status=status, slot=slot)


if __name__ == '__main__':
    result = execute(sys.stdin.buffer.read(LIMIT + 1), sys.argv[1:])
    print(json.dumps(result, separators=(',', ':')))
    sys.exit(0 if result['status'] == 'public' else 1)
