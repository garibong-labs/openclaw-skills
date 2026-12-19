"""Close one captured run-owned page; confirm disappearance (Python 3.9+)."""
import json
import re
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

BUDGET_S = 5
MAX_RESPONSE_BYTES = 262144
CLOSURE_CONFIRMED = 'Run tab cleanup: target disappearance confirmed'
CLOSURE_UNCONFIRMED = 'Run tab cleanup: closure unconfirmed'
TARGET_ID = re.compile(r'[A-Za-z0-9_-]+')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def close_target(port, target_id):
    """Worker: never select targets by URL, title, position or another page."""
    if not TARGET_ID.fullmatch(target_id):
        return 'identity_mismatch'
    deadline = time.monotonic() + 4.5
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def read(path):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        with opener.open('http://127.0.0.1:{}/json/{}'.format(port, path),
                         timeout=min(0.75, remaining)) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if path == 'list':
                length = response.headers.get('Content-Length')
                if response.status != 200 or (length is not None and int(length) != len(raw)):
                    raise ValueError()
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError()
        return raw

    def targets():
        entries = json.loads(read('list'))
        if not isinstance(entries, list) or any(
            not isinstance(entry, dict) or not isinstance(entry.get('id'), str)
            or not TARGET_ID.fullmatch(entry['id']) or not isinstance(entry.get('type'), str)
            or not entry['type'].strip() for entry in entries
        ):
            raise ValueError()
        if len(entries) != len({entry['id'] for entry in entries}):
            raise ValueError()
        return [entry for entry in entries if entry['id'] == target_id]

    try:
        matches = targets()
        if not matches:
            return 'target_missing'
        if len(matches) != 1 or matches[0].get('type') != 'page':
            return 'identity_mismatch'
        try:
            read('close/' + quote(target_id, safe=''))
        except Exception:
            # A lost close response can still mean the exact target disappeared.
            pass
        backoff = 1.0
        while time.monotonic() < deadline:
            matches = targets()
            if not matches:
                return 'closed'
            if len(matches) != 1 or matches[0].get('type') != 'page':
                return 'identity_mismatch'
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(backoff, remaining))
            backoff *= 2
        return 'unconfirmed'
    except Exception:
        return 'unconfirmed'


def cleanup_owned_target(port, target_id):
    """Hard outer timeout also bounds trickling HTTP responses and child shutdown."""
    try:
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), str(port), target_id],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=BUDGET_S, check=False,
        )
        status = result.stdout.decode('ascii').strip()
        if result.returncode == 0 and status in (
            'closed', 'target_missing', 'identity_mismatch', 'unconfirmed',
        ):
            return status
    except subprocess.TimeoutExpired:
        return 'timeout'
    except Exception:
        pass
    return 'unconfirmed'


def capture_page_target_id(page):
    session = None
    try:
        session = page.context.new_cdp_session(page)
        info = session.send('Target.getTargetInfo').get('targetInfo') or {}
        target_id = info.get('targetId')
        if (info.get('type') == 'page' and isinstance(target_id, str)
                and TARGET_ID.fullmatch(target_id)):
            return target_id
    except Exception:
        pass
    finally:
        if session is not None:
            try:
                session.detach()
            except Exception:
                pass
    return None


@dataclass
class OwnedTabStatus:
    captured: bool = False
    closed: bool = False


@contextmanager
def owned_page(context, port, *, ownership=None):
    """Capture only the page created here, then clean up on scope exit."""
    target_id = None
    try:
        page = context.new_page()
        target_id = capture_page_target_id(page)
        if ownership is not None:
            ownership.captured = target_id is not None
        yield page
    finally:
        status = 'unconfirmed'
        try:
            if target_id is not None:
                status = cleanup_owned_target(port, target_id)
        except BaseException:
            pass  # Cleanup is secondary to the outcome of the owning operation.
        if ownership is not None:
            ownership.closed = status == 'closed'
        try:
            print(CLOSURE_CONFIRMED if status == 'closed' else CLOSURE_UNCONFIRMED,
                  file=sys.stderr)
        except BaseException:
            pass


if __name__ == '__main__':
    print(close_target(int(sys.argv[1]), sys.argv[2]))
