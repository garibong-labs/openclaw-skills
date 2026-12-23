"""Bounded attach and read-only target diagnostics (Python 3.9+)."""
import http.client
import json
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DIAGNOSTIC_BUDGET_S = 5.0
TARGET_TIMEOUT_S = 0.75
MAX_TARGETS = 8
MAX_LIST_BYTES = 262144
MAX_DURATION_MS = 60000
# socket.timeout is a distinct class on Python 3.9.
LIST_TIMEOUT_ERRORS = (TimeoutError, socket.timeout)
LIST_FAILURE_REASONS = ('timeout', 'transport_error', 'http_error', 'oversize',
                        'invalid_json', 'invalid_shape', 'list_unavailable')


def bounded_duration_ms(started):
    return min(MAX_DURATION_MS, max(0, int((time.monotonic() - started) * 1000)))


def safe_target(target):
    # URLs/titles are deliberately omitted: even origin/path can carry secrets.
    target_id = target.get('id')
    kind = target.get('type')
    return {
        'id': target_id if isinstance(target_id, str) and re.fullmatch(r'[a-fA-F0-9]{1,64}', target_id) else 'redacted',
        'type': kind if kind in ('page', 'iframe', 'worker', 'service_worker', 'shared_worker', 'background_page', 'other') else 'other',
    }


def probe_target(port, target_id, connect, deadline, timeout_error):
    """Only constant evaluation on a direct page socket; never enable/mutate domains."""
    sock = None
    evaluating = False
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return 'unknown', 'budget_exhausted'
        sock = connect('ws://127.0.0.1:{}/devtools/page/{}'.format(port, target_id),
                       timeout=remaining, suppress_origin=True, http_no_proxy=['127.0.0.1'])
        sock.settimeout(max(0.001, deadline - time.monotonic()))
        sock.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate',
                              'params': {'expression': '1', 'returnByValue': True, 'timeout': 500}}))
        evaluating = True
        # Bound event floods as well as each blocking receive.
        for _ in range(32):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return 'unresponsive', 'evaluation_timeout'
            sock.settimeout(remaining)
            raw = sock.recv()
            if not isinstance(raw, str) or len(raw) > MAX_LIST_BYTES:
                return 'unknown', 'invalid_response'
            response = json.loads(raw)
            if response.get('id') != 1:
                continue
            if response.get('result', {}).get('result', {}).get('value') == 1:
                return 'responsive', 'constant_evaluation'
            # CDP errors do not establish a stalled renderer.
            return 'unknown', 'evaluation_error'
        return 'unknown', 'event_limit'
    except timeout_error:
        return ('unresponsive', 'evaluation_timeout') if evaluating else ('unknown', 'transport_timeout')
    except Exception:
        return 'unknown', 'transport_error'
    finally:
        if sock is not None:
            try:
                # Avoid a WebSocket close handshake wait.
                sock.shutdown()
            except Exception:
                pass


def read_target_list(port, deadline):
    try:
        # No proxies, redirects, arbitrary browser-advertised endpoints or metadata logs.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open('http://127.0.0.1:{}/json/list'.format(port),
                         timeout=min(TARGET_TIMEOUT_S, deadline - time.monotonic())) as response:
            raw = response.read(MAX_LIST_BYTES + 1)
            if len(raw) > MAX_LIST_BYTES:
                return None, 'oversize'
            # A bounded read can return a short fixed-length body without raising.
            if response.length is not None and response.length > 0:
                return None, 'transport_error'
        try:
            targets = json.loads(raw)
        except (ValueError, RecursionError):
            return None, 'invalid_json'
    except urllib.error.HTTPError:
        return None, 'http_error'
    except urllib.error.URLError as exc:
        return None, 'timeout' if isinstance(exc.reason, LIST_TIMEOUT_ERRORS) else 'transport_error'
    except LIST_TIMEOUT_ERRORS:
        return None, 'timeout'
    except (OSError, http.client.HTTPException):
        return None, 'transport_error'
    except Exception:
        return None, 'list_unavailable'
    if not isinstance(targets, list):
        return None, 'invalid_shape'
    return targets, None


def diagnose_targets(port, emit, connect=None, timeout_error=TimeoutError):
    list_started = time.monotonic()
    deadline = list_started + DIAGNOSTIC_BUDGET_S
    targets, list_failure = read_target_list(port, deadline)
    if list_failure is not None:
        emit({'stage': 'target_list', 'status': 'unknown', 'reason': list_failure,
              'duration_ms': bounded_duration_ms(list_started)})
        return
    for target in targets[:MAX_TARGETS]:
        if not isinstance(target, dict):
            continue
        record = safe_target(target)
        record['stage'] = 'target_probe'
        started = time.monotonic()
        if started >= deadline:
            status, reason = 'unknown', 'budget_exhausted'
        elif record['type'] != 'page' or record['id'] == 'redacted':
            status, reason = 'unknown', 'unsupported_target'
        elif connect is None:
            status, reason = 'unknown', 'transport_unavailable'
        else:
            status, reason = probe_target(port, record['id'], connect,
                                           min(deadline, started + TARGET_TIMEOUT_S), timeout_error)
        record.update(status=status, reason=reason, duration_ms=int((time.monotonic() - started) * 1000))
        emit(record)
    emit({'stage': 'target_summary', 'status': 'unknown', 'enumerated': min(len(targets), MAX_TARGETS),
          'omitted': max(0, len(targets) - MAX_TARGETS)})


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def run_diagnostics(port, log):
    """Separate process is a hard wall-clock cap, including optional transport/imports."""
    started = time.monotonic()
    try:
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--diagnose', str(port)],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=DIAGNOSTIC_BUDGET_S, check=False)
        output = result.stdout
        reason = 'finished' if result.returncode == 0 else 'worker_failed'
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or b''
        reason = 'budget_exhausted'
    except Exception:
        output = b''
        reason = 'worker_unavailable'
    # Output is generated only by this worker; never relay malformed/raw lines.
    for line in output.splitlines()[:MAX_TARGETS + 1]:
        try:
            record = json.loads(line)
            if record.get('stage') == 'target_probe':
                safe = safe_target(record)
                safe.update(stage='target_probe', status=record['status'], reason=record['reason'],
                            duration_ms=record['duration_ms'])
                if safe['status'] not in ('responsive', 'unresponsive', 'unknown'):
                    continue
                if safe['reason'] not in ('budget_exhausted', 'unsupported_target', 'transport_unavailable',
                                          'constant_evaluation', 'evaluation_timeout', 'evaluation_error',
                                          'event_limit', 'invalid_response', 'transport_timeout', 'transport_error'):
                    continue
                if type(safe['duration_ms']) is not int or not 0 <= safe['duration_ms'] <= MAX_DURATION_MS:
                    continue
                log('CDP diagnostic ' + json.dumps(safe, sort_keys=True))
            elif record.get('stage') == 'target_list':
                list_failure, duration = record.get('reason'), record.get('duration_ms')
                if list_failure in LIST_FAILURE_REASONS and type(duration) is int and 0 <= duration <= MAX_DURATION_MS:
                    log('CDP diagnostic stage=target_list status=unknown reason={} duration_ms={}'.format(
                        list_failure, duration))
            elif record.get('stage') == 'target_summary':
                count, omitted = record['enumerated'], record['omitted']
                if type(count) is int and type(omitted) is int and 0 <= count <= MAX_TARGETS and omitted >= 0:
                    log('CDP diagnostic targets={} omitted={}'.format(count, omitted))
        except Exception:
            continue
    log('CDP diagnostic stage=complete status=unknown reason={} duration_ms={}'.format(
        reason, int((time.monotonic() - started) * 1000)))


def _attach_failure_reason(exc, playwright_timeout_error):
    if playwright_timeout_error is not None and isinstance(exc, playwright_timeout_error):
        return 'timeout'
    try:
        # Only the primary error line is evidence. Call logs can describe normal
        # teardown, and endpoints, headers and response bodies can contain secrets.
        line = str(exc).partition('\n')[0].strip()
        line = line.removeprefix('BrowserType.connect_over_cdp:').lstrip()
    except Exception:
        return 'other'

    refusal = ('Protocol error (Browser.setDownloadBehavior): '
               'Browser context management is not supported')
    if line in (refusal, refusal + '.'):
        return 'chrome_init_refused'

    if re.fullmatch(r'Unexpected status [45][0-9]{2} when connecting to https?://\S+'
                    r'(?: This does not look like a DevTools server, try connecting via ws://\.)?', line):
        return 'http_rejected'

    # Playwright puts the HTTP status after the entire WebSocket URL.
    handshake = re.fullmatch(
        r'(?:WebSocket error: wss?://\S+ |(?:WebSocket error: )?Unexpected server response: |'
        r'server rejected WebSocket connection: HTTP |WebSocket handshake rejected: HTTP |'
        r'Handshake status )([45][0-9]{2})(?: (.+))?', line.partition(' -+-+- ')[0])
    if handshake:
        status, phrase = handshake.groups()
        if phrase is None or phrase == http.client.responses.get(int(status)):
            return 'http_rejected'

    line = line.removeprefix('WebSocket error:').lstrip()
    if re.fullmatch(r'WebSocket (?:connection )?(?:closed|disconnected)'
                    r'(?:(?:: | code=)[0-9]{4}(?: \(abnormal closure\))?)?|'
                    r'WebSocket (?:was )?closed before the connection was established|'
                    r'WebSocket is not open: readyState 3 \(CLOSED\)|'
                    r'(?:\[Errno [0-9]+\] )?Connection reset(?: by peer)?|'
                    r'(?:(?:read|write|connect) )?ECONNRESET|socket hang up|'
                    r'Connection closed(?: while reading from the driver)?', line, re.IGNORECASE):
        return 'transport_disconnected'
    return 'other'


def connect_preflight(chromium, port, timeout_ms, log, *, playwright_timeout_error=None):
    """Return the one real Playwright connection, or fail before any editor access."""
    started = time.monotonic()
    try:
        browser = chromium.connect_over_cdp('http://127.0.0.1:{}'.format(port), timeout=timeout_ms)
    except Exception as exc:
        elapsed = bounded_duration_ms(started)
        reason = _attach_failure_reason(exc, playwright_timeout_error)
        log('CDP stage=attach status=failed duration_ms={} timeout_ms={} reason={}'.format(
            elapsed, timeout_ms, reason))
        try:
            run_diagnostics(port, log)
        except Exception:
            # Diagnostics must never replace the stable primary attach error.
            pass
        # No exception chain: Playwright messages can contain secret endpoint URLs.
        raise RuntimeError('publish/cdp-attach-failed') from None
    log('CDP stage=attach status=connected duration_ms={}'.format(int((time.monotonic() - started) * 1000)))
    return browser


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--diagnose' or not sys.argv[2].isdigit() or not 1 <= int(sys.argv[2]) <= 65535:
        sys.exit(2)
    try:
        import websocket  # Optional websocket-client; never installed automatically.
        connector, timeout_class = websocket.create_connection, websocket.WebSocketTimeoutException
    except ImportError:
        connector, timeout_class = None, TimeoutError
    diagnose_targets(int(sys.argv[2]), lambda record: print(json.dumps(record), flush=True), connector, timeout_class)
