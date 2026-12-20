#!/usr/bin/env bash
# publish-post.sh — 범용 티스토리 발행 오케스트레이터 (OpenClaw Playwright CDP 기반)
#
# 사용법:
#   bash publish-post.sh --title "글 제목" --body-file body.html --category "카테고리"
#   bash publish-post.sh --template mk-review --article-title "기사 제목" --body-file body.html --banner banner.jpg
#
# 필수: --title, --body-file, --category
# 선택: --tags, --banner, --blog, --helper, --private, --template, --article-title, --cdp-port, --require-public-image-figures

set -euo pipefail

# ── 기본값 ──
TITLE=""
ARTICLE_TITLE=""
BODY_FILE=""
CATEGORY=""
TAGS=""
BANNER=""
BANNER_ALT=""
BLOG=""
HELPER=""
TEMPLATE=""
PRIVATE=false
SEO_CHECK="${TISTORY_SEO_CHECK:-off}"
SEO_KEYWORD=""
SEO_MIN_BODY_CHARS="${TISTORY_SEO_MIN_BODY_CHARS:-1000}"
CDP_PORT="${TISTORY_CDP_PORT:-18800}"
CDP_CONNECT_TIMEOUT_MS="${TISTORY_CDP_CONNECT_TIMEOUT_MS:-15000}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ALLOW_DIRECT_TISTORY_PUBLISH="${ALLOW_DIRECT_TISTORY_PUBLISH:-}"
RUN_TOKEN="${RUN_TOKEN:-}"
REQUIRE_PUBLIC_IMAGE_FIGURES="${REQUIRE_PUBLIC_IMAGE_FIGURES:-0}"
MK_ARTICLE_IMAGES=false
IMAGE_INPUT=""
IMAGE_RUN_DIR=""
IMAGE_VALIDATOR=""
IMAGE_VALIDATOR_PYTHON=""
SOURCE_EVIDENCE_FILE=""
IMAGE_EVIDENCE_DIR=""
IMAGE_CONTENT_SELECTOR=""

log() { echo "[$(date +%H:%M:%S)] $*" >&2; }
fail() { echo "{\"success\":false,\"error\":\"$*\"}" ; exit 1; }

usage() {
  cat >&2 <<'EOF'
Usage:
  bash publish-post.sh --title "글 제목" --body-file body.html --category "카테고리"
  bash publish-post.sh --template mk-review --article-title "기사 제목" --body-file body.html --banner banner.jpg

Options:
  --template       템플릿 preset (mk-review, daum-trends, simple-post)
  --title          최종 제목
  --article-title  mk-review용 기사 제목 (자동 접두사 생성)
  --body-file      본문 HTML 파일
  --category       카테고리명
  --tags           쉼표 구분 태그
  --banner         배너 이미지 파일
  --banner-alt     배너 이미지 alt 텍스트 (SEO, 기본: 제목)
  --blog           블로그 도메인 (예: anthropic.tistory.com)
  --helper         JS helper 경로
  --cdp-port       OpenClaw Chrome CDP 포트 (기본: TISTORY_CDP_PORT 또는 18800)
  --cdp-connect-timeout-ms N
                  실제 Playwright 연결 제한 시간 (1000~60000ms, 기본: 15000)
  --mk-article-images
                  MK Stage3 opt-in (공개 mk-review 전용, 아래 경로 모두 필수)
  --image-input FILE --image-run-dir DIR
  --image-validator FILE --image-validator-python EXECUTABLE
  --source-evidence-file FILE --image-evidence-dir NEW_DIR
                  현재 선정 입력/Stage1 run/Stage2 validator+siblings/명시적 Python/출처 증거/새 증거 디렉터리
  --image-content-selector SELECTOR
                  공개 snapshot 본문 scope (선택, #id/.class/tag)
  --private        비공개 발행
  --seo-check      발행 전 SEO 검사: off|warn|strict (기본: off, strict는 error 시 발행 중단)
  --seo-keyword    SEO 핵심 키워드 (기본: 제목 첫 단어)
  --seo-min-body-chars
                  SEO 본문 최소 노출 글자수 (기본: 1000)
  --require-public-image-figures N
                  공개 페이지 검증 시 image figure 최소 개수 요구 (기본: 0, 콘텐츠 정책 opt-in)
EOF
}

# ── 인자 파싱 ──
while [[ $# -gt 0 ]]; do
  case "$1" in
    --template)      TEMPLATE="$2"; shift 2;;
    --title)         TITLE="$2"; shift 2;;
    --article-title) ARTICLE_TITLE="$2"; shift 2;;
    --body-file)     BODY_FILE="$2"; shift 2;;
    --category)      CATEGORY="$2"; shift 2;;
    --tags)          TAGS="$2"; shift 2;;
    --banner)        BANNER="$2"; shift 2;;
    --banner-alt)    BANNER_ALT="$2"; shift 2;;
    --blog)          BLOG="$2"; shift 2;;
    --helper)        HELPER="$2"; shift 2;;
    --cdp-port)      CDP_PORT="$2"; shift 2;;
    --cdp-connect-timeout-ms) CDP_CONNECT_TIMEOUT_MS="$2"; shift 2;;
    --seo-check)     SEO_CHECK="$2"; shift 2;;
    --seo-keyword)   SEO_KEYWORD="$2"; shift 2;;
    --seo-min-body-chars) SEO_MIN_BODY_CHARS="$2"; shift 2;;
    --require-public-image-figures) REQUIRE_PUBLIC_IMAGE_FIGURES="$2"; shift 2;;
    --mk-article-images) MK_ARTICLE_IMAGES=true; shift;;
    --image-input|--image-run-dir|--image-validator|--image-validator-python|--source-evidence-file|--image-evidence-dir|--image-content-selector)
      [[ $# -ge 2 && -n "$2" && "$2" != --* ]] || fail "image option value required"
      case "$1" in
        --image-input) IMAGE_INPUT="$2";;
        --image-run-dir) IMAGE_RUN_DIR="$2";;
        --image-validator) IMAGE_VALIDATOR="$2";;
        --image-validator-python) IMAGE_VALIDATOR_PYTHON="$2";;
        --source-evidence-file) SOURCE_EVIDENCE_FILE="$2";;
        --image-evidence-dir) IMAGE_EVIDENCE_DIR="$2";;
        --image-content-selector) IMAGE_CONTENT_SELECTOR="$2";;
      esac
      shift 2;;
    --private)       PRIVATE=true; shift;;
    -h|--help)       usage; exit 0;;
    *) echo "Unknown option: $1" >&2; usage; exit 1;;
  esac
done

# ── 템플릿 preset ──
if [[ -n "$TEMPLATE" ]]; then
  case "$TEMPLATE" in
    mk-review)
      if [[ -n "$ARTICLE_TITLE" && -z "$TITLE" ]]; then
        DOW_KR=$(python3 -c "from datetime import datetime;d=datetime.now();dow='월화수목금토일';print(dow[d.weekday()])")
        DATE_PREFIX=$(date "+%Y.%m.%d(${DOW_KR})")
        TITLE="[매경] ${DATE_PREFIX} - ${ARTICLE_TITLE}"
      fi
      [[ -z "$CATEGORY" ]] && CATEGORY="재테크 이야기/경제신문 리뷰"
      [[ -z "$BLOG" ]] && BLOG="anthropic.tistory.com"
      ;;
    daum-trends)
      [[ -z "$TAGS" ]] && TAGS="Daum,실시간트렌드,Daum-Trends"
      ;;
    simple-post) ;;
    *) fail "unknown template: $TEMPLATE" ;;
  esac
fi

# ── 필수값 검증 ──
[[ "$ALLOW_DIRECT_TISTORY_PUBLISH" != "1" ]] && fail "publish-post.sh must be called via approved wrapper (ALLOW_DIRECT_TISTORY_PUBLISH=1 required)"
[[ -z "$TITLE" ]]     && fail "--title required"
[[ -z "$BODY_FILE" ]] && fail "--body-file required"
[[ -z "$CATEGORY" ]]  && fail "--category required"
[[ ! -f "$BODY_FILE" ]] && fail "body file not found: $BODY_FILE"
[[ -n "$BANNER" && ! -f "$BANNER" ]] && fail "banner file not found: $BANNER"
[[ "$TEMPLATE" == "mk-review" && -z "$BANNER" ]] && fail "--banner required for template mk-review"
[[ ! "$REQUIRE_PUBLIC_IMAGE_FIGURES" =~ ^[0-9]+$ ]] && fail "--require-public-image-figures must be a non-negative integer"
[[ "$SEO_CHECK" != "off" && "$SEO_CHECK" != "warn" && "$SEO_CHECK" != "strict" ]] && fail "--seo-check must be off|warn|strict"
[[ ! "$SEO_MIN_BODY_CHARS" =~ ^[0-9]+$ ]] && fail "--seo-min-body-chars must be a non-negative integer"

# 연결 옵션은 브라우저/로그인 접근 전에 고정 범위로 검증한다.
[[ ! "$CDP_PORT" =~ ^[0-9]{1,5}$ ]] && fail "--cdp-port must be 1..65535"
(( 10#$CDP_PORT >= 1 && 10#$CDP_PORT <= 65535 )) || fail "--cdp-port must be 1..65535"
[[ ! "$CDP_CONNECT_TIMEOUT_MS" =~ ^[0-9]{4,5}$ ]] && fail "--cdp-connect-timeout-ms must be 1000..60000"
(( 10#$CDP_CONNECT_TIMEOUT_MS >= 1000 && 10#$CDP_CONNECT_TIMEOUT_MS <= 60000 )) || fail "--cdp-connect-timeout-ms must be 1000..60000"

# preset 최종 제목을 SEO/에디터/확인에 쓰기 전에 통일한다.
# sentinel은 command substitution이 제목의 기존 끝 개행을 지우지 않게 한다.
TITLE="$(python3 "$SCRIPT_DIR/title_spacing.py" "$TITLE" && printf '.')" || fail "title normalization failed"
TITLE="${TITLE%.}"

# 배너가 있는데 alt가 없으면 제목을 alt로 사용 (빈 alt로 올라가는 것 방지)
if [[ -n "$BANNER" && -z "$BANNER_ALT" ]]; then
  BANNER_ALT="$TITLE"
fi

if [[ -z "$HELPER" ]]; then
  HELPER="$SCRIPT_DIR/tistory-editor-helpers.js"
fi
[[ ! -f "$HELPER" ]] && fail "helper JS not found: $HELPER"

# ── SEO 검사 (발행 전) ──
if [[ "$SEO_CHECK" != "off" ]]; then
  log "SEO 검사 실행 (mode=$SEO_CHECK)"
  SEO_ARGS=(--title "$TITLE" --body-file "$BODY_FILE" --mode "$SEO_CHECK" --min-body-chars "$SEO_MIN_BODY_CHARS")
  [[ -n "$TAGS" ]]        && SEO_ARGS+=(--tags "$TAGS")
  [[ -n "$SEO_KEYWORD" ]] && SEO_ARGS+=(--keyword "$SEO_KEYWORD")
  [[ -n "$BLOG" ]]        && SEO_ARGS+=(--blog "$BLOG")
  if ! python3 "$SCRIPT_DIR/seo_check.py" "${SEO_ARGS[@]}"; then
    fail "SEO check failed (mode=strict) — 위 error 항목을 수정 후 재발행"
  fi
fi

# ── 메인: Python Playwright CDP ──
log "Launching Playwright CDP publish (port=$CDP_PORT)"
DIRECT_NOTIFY_CHANNEL="${DIRECT_NOTIFY_CHANNEL:-}"
DIRECT_NOTIFY_ACCOUNT="${DIRECT_NOTIFY_ACCOUNT:-}"
DIRECT_NOTIFY_WORKFLOW="${DIRECT_NOTIFY_WORKFLOW:-}"
DIRECT_NOTIFY_AUTHOR="${DIRECT_NOTIFY_AUTHOR:-}"
PUBLISH_TRACE_FILE="${PUBLISH_TRACE_FILE:-}"
TISTORY_LOGIN_SCRIPT="${TISTORY_LOGIN_SCRIPT:-$SCRIPT_DIR/login.sh}"
TMP_STDERR="$(mktemp -t tistory-publish-stderr.XXXXXX)"

set +e
PYTHON_RESULT=$(TISTORY_LOGIN_SCRIPT="$TISTORY_LOGIN_SCRIPT" python3 - "$CDP_PORT" "$BLOG" "$TITLE" "$BODY_FILE" "$CATEGORY" "$TAGS" "$BANNER" "$HELPER" "$PRIVATE" "$REQUIRE_PUBLIC_IMAGE_FIGURES" "$TEMPLATE" "$BANNER_ALT" "$SCRIPT_DIR" "$CDP_CONNECT_TIMEOUT_MS" "$MK_ARTICLE_IMAGES" "$IMAGE_INPUT" "$IMAGE_RUN_DIR" "$IMAGE_VALIDATOR" "$IMAGE_VALIDATOR_PYTHON" "$SOURCE_EVIDENCE_FILE" "$IMAGE_EVIDENCE_DIR" "$IMAGE_CONTENT_SELECTOR" 2> >(tee "$TMP_STDERR" >&2) << 'PYTHON_SCRIPT'
import sys, json, time, os, re, subprocess, urllib.request, urllib.error, ipaddress
import html as htmlmod
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit

HARD_FAIL = None
ALLOW_MISSING_IMAGES = os.environ.get('ALLOW_MISSING_IMAGES', '').lower() in ('1','true','yes')  # legacy: downgrade opt-in image policy failures to warnings
RUN_TOKEN = os.environ.get('RUN_TOKEN', '').strip()

CDP_PORT   = sys.argv[1]
TITLE      = sys.argv[3]
BODY_FILE  = sys.argv[4]
CATEGORY   = sys.argv[5]
TAGS_STR   = sys.argv[6]
BANNER     = sys.argv[7]
HELPER_JS  = sys.argv[8]
PRIVATE    = sys.argv[9] == "true"
REQUIRE_PUBLIC_IMAGE_FIGURES = int(sys.argv[10])
TEMPLATE   = sys.argv[11]
BANNER_ALT = sys.argv[12] if len(sys.argv) > 12 else ""

sys.path.insert(0, sys.argv[13])
from cdp_preflight import connect_preflight
from cdp_owned_tab_cleanup import CLOSURE_CONFIRMED, CLOSURE_UNCONFIRMED, OwnedTabStatus, owned_page
from title_spacing import normalize_title_spacing
from tistory_editor_access import (EDITOR_UNCONFIRMED_EXIT, EDITOR_UNCONFIRMED_MESSAGE,
                                   canonical_editor_host, has_human_challenge,
                                   matches_editor_navigation, normalize_blog_host)
BLOG = normalize_blog_host(sys.argv[2])
if BLOG is None:
    print(json.dumps({"success": False, "error": "블로그 호스트 이름을 확인하세요."}), flush=True)
    sys.exit(1)
CDP_CONNECT_TIMEOUT_MS = int(sys.argv[14])
NEWPOST_URL = f"https://{BLOG}/manage/newpost/?type=post" if BLOG else "https://www.tistory.com/manage/newpost/?type=post"
POSTS_URL = f"https://{BLOG}/manage/posts/" if BLOG else "https://www.tistory.com/manage/posts/"

def normalize_public_base_url(base='', blog=''):
    value = (base or '').strip() or (blog or '').strip()
    if not value:
        return ''
    if '://' not in value:
        value = f"https://{value}"
    parts = urlsplit(value)
    if not parts.netloc:
        return ''
    return urlunsplit((parts.scheme or 'https', parts.netloc, '', '', '')).rstrip('/')

PUBLIC_BASE_URL = normalize_public_base_url(
    os.environ.get('TISTORY_PUBLIC_BASE_URL', ''),
    os.environ.get('TISTORY_PUBLIC_BLOG', ''),
)

def public_url_for(url):
    if not PUBLIC_BASE_URL or not url:
        return url
    try:
        parts = urlsplit(url)
    except Exception:
        return url
    if not parts.netloc or '/manage/' in parts.path:
        return url
    blog_host = (BLOG or '').lower()
    if blog_host and parts.netloc.lower() != blog_host:
        return url
    public_parts = urlsplit(PUBLIC_BASE_URL)
    return urlunsplit((public_parts.scheme, public_parts.netloc, parts.path, parts.query, parts.fragment))

def log(msg): print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr)
def fail(msg):
    if globals().get('mk_images') and mk_images.enabled:
        result = mk_failure_result(msg)
        print(json.dumps(result), flush=True)
        sys.exit(1)
    print(json.dumps({"success": False, "error": msg}), flush=True)
    sys.exit(1)

def mk_failure_result(error):
    # Confirmation can precede Step 9. Preserve that exact evidence even if a
    # later lookup or navigation fails before the normal Stage3 public gate.
    info = globals().get('post_info') or {}
    failed_phase = mk_images.phase
    if not mk_images.post_url and info.get('url') and info.get('id'):
        try:
            mk_images.confirm_publication(info.get('publicUrl') or public_url_for(info['url']), info['id'])
        except Exception:
            pass
        finally:
            mk_images.phase = failed_phase
    return mk_images.failure(error)

OG_GATE_ENABLED = os.environ.get('TISTORY_OG_MATCH_GATE', '1').lower() not in ('0', 'false', 'no')
OG_VALIDATOR = os.environ.get('TISTORY_OG_VALIDATOR', '').strip()

def should_run_og_gate():
    return OG_GATE_ENABLED and bool(OG_VALIDATOR)

def run_og_gate(mode, *args):
    if not should_run_og_gate():
        return None
    validator = Path(OG_VALIDATOR)
    if not validator.exists():
        fail(f"OG validation gate unavailable: {validator}")
    cmd = [sys.executable, str(validator), mode]
    if mode == 'draft':
        cmd += ['--body-file', BODY_FILE]
    elif mode == 'public':
        cmd += ['--body-file', BODY_FILE, '--post-url', args[0]]
    else:
        fail(f"unknown OG validation mode: {mode}")
    image_mode = bool(globals().get('mk_images') and mk_images.enabled)
    if image_mode:
        cmd[0] = str(mk_images.interpreter)
        cmd += ['--image-input', str(mk_images.current), '--image-run-dir', str(mk_images.run_dir),
                '--source-evidence-file', str(mk_images.sources)]
        if mode == 'public':
            cmd += ['--snapshot-file', str(mk_images.evidence / 'public.html'),
                    '--upload-receipt', str(mk_images.evidence / 'upload-receipt.json')]
            if mk_images.selector:
                cmd += ['--content-selector', mk_images.selector]
        mk_images.check_binding()
    proc = subprocess.run(cmd, text=True, capture_output=True, timeout=90)
    if image_mode:
        detail = bounded_diagnostic('stdout=' + (proc.stdout or '') + '; stderr=' + (proc.stderr or ''))
        if len(proc.stdout or '') > 131072:
            fail('OG ' + mode + ' validator output oversized: ' + detail)
        if proc.returncode != 0:
            fail('OG ' + mode + ' validation failed: ' + detail)
        try:
            proof = json.loads((proc.stdout or '').strip().splitlines()[-1])
        except (ValueError, TypeError, IndexError):
            fail('OG ' + mode + ' validator did not return structured success: ' + detail)
        if not isinstance(proof, dict) or proof.get('success') is not True:
            fail('OG ' + mode + ' validation rejected: ' + detail)
        mk_images.check_binding()
        return proof
    detail = (proc.stdout or proc.stderr or '').strip()
    if detail:
        log(f"  - OG {mode} gate: {detail[:1200]}")
    if proc.returncode != 0:
        fail(f"OG {mode} validation failed: {detail[:1000]}")
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        return {"success": True, "raw": proc.stdout.strip()}


# ── OG 카드 렌더: 제한된 재시도 + 확정 40002 DCInside 짝 폴백 ─────────────────
# 2026-08-13 발행 abort 대응. Tistory /manage/scrap 결과는 URL 변형별로
# transient하므로 (같은 URL이 500/40002 후 200/0으로 성공), 원본 URL을 짧게
# 1회 재시도하고, 두 시도 모두 payload code=40002로 확정된 경우에만 엄격한
# DCInside 모바일/데스크톱 짝 URL을 정확히 1회 시도한다. scrap 응답을 안전하게
# 연관/파싱하지 못하면 기존 fail-closed 동작을 유지한다.
#
# 2026-08-16 추가: Daum 뉴스 카드의 지속 실패(HTTP 500 + payload code=40009)
# 전용 다음 기사 폴백. placeholder가 실어 온 같은 트렌드 항목의 ordered
# 후보(data-og-fallback-urls) 중 첫 적격 v.daum.net 기사 URL을, 두 시도 모두
# 500/40009로 확정된 경우에만 정확히 1회 시도한다. 후보가 없거나 그 1회가
# 실패하면 기존 fail-closed abort를 유지한다.
# daum-trends의 정확한 Daum 뉴스 리다이렉트 URL도 두 원본 시도가 모두
# HTTP 500 + code=40002로 확정되면 같은 다음 기사 렌더 경로를 사용한다.
#
# 2026-09-29 추가: daum-trends 전용 plain-link 폴백. 두 원본 시도가 모두
# HTTP 500 + payload code=40009로 확정되고, 적격 Daum 다음 기사 후보가 전혀
# 없고, caller가 allow_plain_link_fallback=True로 명시적으로 켠 경우에만
# (TEMPLATE == daum-trends 이고 custom OG validator가 꺼진 경우), 보수적으로
# 안전한 외부 http(s) 원본 URL을 카드 대신 일반 출처 하이퍼링크로 유지한다.
# 후보가 있으면 기존대로 후보 1회 시도 후 실패 시 fail-closed. plain link는
# 절대 카드 성공으로 계산하지 않으며, generic/미확정 실패 게이트는 그대로다.
#
# 2026-10-01 추가: daum-trends 전용 짝 소진(exhausted-pair) plain-link 폴백.
# 엄격한 DCInside 짝이 계산된 원본 URL에 대해 제한된 3회 시퀀스(original,
# original-retry, 계산된 짝으로의 dcinside-paired-fallback 정확히 1회)가
# 전부 안전 연관된 HTTP 500 + payload code=40002로 확정 실패한 경우에만
# (마이너 갤러리 모바일 URL은 /board/view 데스크톱 짝이 틀린 경로라 짝도
# 같은 40002로 죽는 부류), caller opt-in + 보수적 safe external URL 조건
# 아래에서 원본 URL(짝이 아님)을 일반 출처 하이퍼링크로 유지한다. 시퀀스
# 종류/순서/횟수 불일치, 짝 URL 불일치, 미관측/미파싱/타 상태/타 코드,
# 짝 시도 자체가 없던 원본 전용 실패는 전부 기존 fail-closed abort 유지.

def dcinside_paired_og_url(url):
    """Strict DCInside mobile<->desktop post-URL pair; None for anything else.

    Mobile:  https://m.dcinside.com/board/<gallery>/<post-number>
    Desktop: https://gall.dcinside.com/board/view/?id=<gallery>&no=<post-number>
    Query/fragment variants, search/list/mini routes, malformed ids, and other
    hosts never pair, so the fallback can never touch unrelated URLs.
    """
    try:
        parts = urlsplit(str(url or '').strip())
    except ValueError:
        return None
    if parts.scheme not in ('http', 'https'):
        return None
    host = parts.netloc.lower()
    if host == 'm.dcinside.com':
        if parts.query or parts.fragment:
            return None
        match = re.match(r'^/board/([A-Za-z0-9_-]+)/([0-9]+)/?$', parts.path)
        if not match:
            return None
        gallery_id, post_no = match.groups()
        return f'https://gall.dcinside.com/board/view/?id={gallery_id}&no={post_no}'
    if host == 'gall.dcinside.com':
        if parts.fragment or parts.path.rstrip('/') != '/board/view':
            return None
        params = parse_qs(parts.query, keep_blank_values=True)
        if sorted(params.keys()) != ['id', 'no']:
            return None
        if len(params['id']) != 1 or len(params['no']) != 1:
            return None
        gallery_id = params['id'][0]
        post_no = params['no'][0]
        if not re.fullmatch(r'[A-Za-z0-9_-]+', gallery_id) or not re.fullmatch(r'[0-9]+', post_no):
            return None
        return f'https://m.dcinside.com/board/{gallery_id}/{post_no}'
    return None


def scrap_response_matches(target_url, response_url):
    """True only for a /manage/scrap request whose query carries exactly the
    attempted URL — the safe association between an Enter attempt and its
    scrap result. Anything else stays unassociated (→ fail-closed)."""
    try:
        parts = urlsplit(response_url or '')
    except ValueError:
        return False
    if not parts.path.rstrip('/').endswith('/manage/scrap'):
        return False
    params = parse_qs(parts.query, keep_blank_values=True)
    target = str(target_url or '').strip()
    if not target:
        return False
    return any(value.strip() == target for values in params.values() for value in values)


def classify_scrap_code(body_text, *, exact=False):
    """Parse the scrap payload's `code`. Returns the code as a string, or
    None when the payload cannot be parsed (never guessed)."""
    text = (body_text or '').strip()
    if not text:
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        payload = None
    if isinstance(payload, dict) and payload.get('code') is not None:
        return str(payload.get('code')).strip()
    if exact:
        match = re.fullmatch(r'code\s*[:=]\s*(-?[0-9]+)', text)
        return match.group(1) if match else None
    # NOTE: keep this regex free of single-quote characters — the embedded
    # script lives in a bash $( << heredoc ) and unbalanced quotes break
    # bash's substitution parser. Unparsable payloads stay None (fail-closed).
    match = re.search(r'["]?\bcode\b["]?\s*[:=]\s*["]?(-?[0-9]+)', text)
    return match.group(1) if match else None


def summarize_scrap_responses(responses, *, confirm_500_40002=False):
    summary = {'observed': False, 'status': None, 'code': None}
    if not responses:
        return summary
    response = responses[-1]
    summary['observed'] = True
    try:
        summary['status'] = response.status
    except Exception:
        summary['status'] = None
    body = ''
    try:
        body = response.text()
    except Exception as e:
        summary['bodyError'] = f'{type(e).__name__}: {e}'
    summary['code'] = classify_scrap_code(body)
    if confirm_500_40002:
        summary['confirmed50040002'] = (
            type(summary['status']) is int
            and summary['status'] == 500
            and classify_scrap_code(body, exact=True) == '40002'
        )
    return summary


def daum_article_og_url(url):
    """Conservative Daum news-article URL, mirroring the daum-trends research
    source contract: http/https, host exactly v.daum.net, path /v/<id>, no
    query/fragment. Search pages, other Daum services, community URLs, and
    external publishers are never eligible. Returns the stripped verbatim
    URL, or None (fail-closed)."""
    text = str(url or '').strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme not in ('http', 'https'):
        return None
    if parts.netloc.lower() != 'v.daum.net':
        return None
    if parts.query or parts.fragment:
        return None
    if not re.fullmatch(r'/v/[A-Za-z0-9]+/?', parts.path):
        return None
    return text


def daum_article_dedup_key(url):
    try:
        parts = urlsplit(str(url or '').strip())
    except ValueError:
        return ''
    return parts.netloc.lower() + parts.path.rstrip('/')


def daum_cp_news_url(url):
    return isinstance(url, str) and re.fullmatch(
        r'https://cp\.news\.search\.daum\.net/p/[0-9]+', url
    ) is not None


def select_daum_fallback_url(current_url, candidate_urls, *, allow_cp=False):
    """First eligible distinct Daum article among this placeholder's own
    ordered candidates. Skips the current URL, exact/normalized duplicates,
    malformed values, and non-Daum URLs; None when nothing is eligible."""
    if not isinstance(candidate_urls, (list, tuple)):
        return None
    # Never stop at a CP candidate: even a later direct article wins.
    cp_candidate = None
    current_key = daum_article_dedup_key(current_url)
    for candidate in candidate_urls:
        if not isinstance(candidate, str):
            continue
        if allow_cp and cp_candidate is None and candidate != current_url and daum_cp_news_url(candidate):
            cp_candidate = candidate
        eligible = daum_article_og_url(candidate)
        if eligible is None:
            continue
        if daum_article_dedup_key(eligible) == current_key:
            continue
        return eligible
    return cp_candidate


def safe_plain_link_source_url(url):
    """Conservative safe external http(s) URL gate for the daum-trends
    plain-link fallback. Returns the stripped verbatim URL (normalized/encoded
    form preserved, never rewritten) or None (fail-closed).

    Rejected: empty/malformed values, non-http(s) schemes, userinfo,
    localhost/.localhost/.local/dotless internal names, and literal IPs that
    are not global (loopback/private/link-local/reserved/multicast/etc.)."""
    text = str(url or '').strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme not in ('http', 'https'):
        return None
    if '@' in parts.netloc:
        return None
    try:
        hostname = parts.hostname
    except ValueError:
        return None
    host = (hostname or '').strip('.').lower()
    if not host:
        return None
    if host == 'localhost' or host.endswith('.localhost'):
        return None
    if host == 'local' or host.endswith('.local'):
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        # is_global이 loopback/private/link-local/reserved/unspecified를 거르고,
        # multicast는 일부 범위가 global로 분류되므로 별도로 거른다.
        if not ip.is_global or ip.is_multicast:
            return None
    elif '.' not in host:
        return None
    return text


def exhausted_pair_confirmed_500_40002(url, attempts):
    """True only for the exact exhausted bounded DCInside pair sequence:
    the original URL is a strict DCInside post URL with a non-null computed
    pair, the attempt list is exactly the three bounded records (original and
    original-retry on the original URL, then dcinside-paired-fallback on
    exactly the helper-computed pair URL), and every record carries exactly
    found=False and scrapObserved=True with a safely associated scrap response
    of non-bool int HTTP status 500 + string payload code '40002'.
    Any deviation (missing pair, wrong kind/order/count, mismatched URL,
    rendered card, unobserved/unparsable scrap, other status or code, or any
    non-exact type standing in for those confirmations) is ineligible,
    keeping the existing fail-closed abort."""
    paired_url = dcinside_paired_og_url(url)
    if not paired_url:
        return False
    if not isinstance(attempts, list) or len(attempts) != 3:
        return False
    expected_sequence = [
        (url, 'original'),
        (url, 'original-retry'),
        (paired_url, 'dcinside-paired-fallback'),
    ]
    for attempt, (expected_url, expected_kind) in zip(attempts, expected_sequence):
        if not isinstance(attempt, dict):
            return False
        if attempt.get('url') != expected_url or attempt.get('kind') != expected_kind:
            return False
        if attempt.get('found') is not False:
            return False
        if attempt.get('scrapObserved') is not True:
            return False
        scrap_status = attempt.get('scrapStatus')
        if type(scrap_status) is not int or scrap_status != 500:
            return False
        if attempt.get('scrapCode') != '40002':
            return False
    return True


def degrade_to_plain_link(page, url, phase, prefix, attempts, reason, log_label, pending_url=None):
    """Shared plain-link conversion/verification policy for both bounded
    degrade cases: confirmed 500/40009 without an eligible Daum candidate and
    the confirmed 500/40002 exhausted DCInside pair. Converts the failed
    pending paragraph into an ordinary source hyperlink, verifies the marked
    link, and returns the structured non-card outcome; conversion or
    verification failure aborts before publish (fail-closed). The outcome is
    never mixed up with a card success and is never counted as a card.

    pending_url is the URL currently keyed on the editor's pending paragraph
    (data-og-url-pending) when it differs from the desired link URL: the
    exhausted-pair case leaves the paragraph keyed/texted to the paired URL
    after the last prepareOGRetry. In that case the paragraph is first rebound
    back to the original URL via prepareOGRetry (text/cursor only — no Enter,
    no new scrap attempt); a missing or failed rebind aborts before any
    conversion. The 40009 path passes no pending_url and is unchanged."""
    if pending_url is not None and pending_url != url:
        rebind_result = page.evaluate(
            "({fromUrl, toUrl}) => typeof prepareOGRetry === 'function' ? prepareOGRetry(fromUrl, toUrl) : {success: false, error: 'prepareOGRetry unavailable'}",
            {'fromUrl': pending_url, 'toUrl': url},
        )
        if not (isinstance(rebind_result, dict) and rebind_result.get('success')):
            fail(f"{prefix}OG plain-link pending rebind failed before publish: {json.dumps({'url': url, 'pendingUrl': pending_url, 'result': rebind_result, 'attempts': attempts}, ensure_ascii=False)}")
    convert_result = page.evaluate(
        "(url) => typeof convertPendingToPlainLink === 'function' ? convertPendingToPlainLink(url) : {success: false, error: 'convertPendingToPlainLink unavailable'}",
        url,
    )
    if not (isinstance(convert_result, dict) and convert_result.get('success')):
        fail(f"{prefix}OG plain-link conversion failed before publish: {json.dumps({'url': url, 'result': convert_result, 'attempts': attempts}, ensure_ascii=False)}")
    verify_result = page.evaluate(
        "(url) => typeof verifyOGPlainLink === 'function' ? verifyOGPlainLink(url) : {found: false, error: 'verifyOGPlainLink unavailable'}",
        url,
    )
    if not (isinstance(verify_result, dict) and verify_result.get('found')):
        fail(f"{prefix}OG plain-link verification failed before publish: {json.dumps({'url': url, 'result': verify_result, 'attempts': attempts}, ensure_ascii=False)}")
    log(f"  - {prefix}OG [{url[:40]}...] {log_label} -> degraded to plain source link (phase={phase}, url={url})")
    return {
        'plainLinkFallback': True,
        'url': url,
        'reason': reason,
        'phase': phase,
    }


def normalize_og_entries(raw_entries):
    """Fail-closed placeholder entries for render_og_cards: each entry keeps
    its placeholder URL (even when unusable, so the mandatory-card gate still
    fails on it) while malformed candidate lists collapse to []."""
    entries = []
    for raw in (raw_entries if isinstance(raw_entries, list) else []):
        if isinstance(raw, dict):
            url = raw.get('url')
            fallback_urls = raw.get('fallbackUrls')
        else:
            url = raw
            fallback_urls = []
        if not isinstance(url, str):
            url = ''
        if not isinstance(fallback_urls, list):
            fallback_urls = []
        # Older helpers cannot prove the news position or raw separators.
        # Keep their existing direct-article behavior without authorizing CP.
        cp_allowed = isinstance(raw, dict) and raw.get('cpFallbackAllowed') is True
        entries.append({
            'url': url,
            'fallbackUrls': [c for c in fallback_urls if isinstance(c, str)
                             and (cp_allowed or not daum_cp_news_url(c))],
        })
    return entries


def og_backoff_delay_s(attempt):
    base = float(os.environ.get('TISTORY_OG_RETRY_BACKOFF_BASE_S', '2'))
    cap = float(os.environ.get('TISTORY_OG_RETRY_BACKOFF_MAX_S', '8'))
    return max(0.0, min(base * (2 ** max(0, attempt - 1)), cap))


def ensure_og_helpers(page, require_plain_link_helpers=False):
    # 기본 계약은 기존 카드 플로우가 쓰는 4개 함수만 요구한다. plain-link
    # 폴백 함수 2개는 caller가 폴백을 켠 경우에만 필수 — 그렇지 않은
    # (mk-review, custom validator, 비 opt-in) 경로는 구버전 helper 표면도
    # 그대로 통과해야 한다.
    check = (
        "typeof prepareOGPlaceholder === 'function'"
        " && typeof prepareOGRetry === 'function'"
        " && typeof getOGCardStatus === 'function'"
        " && typeof cleanupOGResiduals === 'function'"
    )
    if require_plain_link_helpers:
        check += (
            " && typeof convertPendingToPlainLink === 'function'"
            " && typeof verifyOGPlainLink === 'function'"
        )
    try:
        ready = page.evaluate(check)
    except Exception:
        ready = False
    if not ready:
        page.add_script_tag(path=HELPER_JS)
        time.sleep(0.5)
        try:
            ready = page.evaluate(check)
        except Exception:
            ready = False
    if not ready:
        fail('OG helper functions unavailable after helper injection')


def attempt_og_render(page, target_url, min_card_count, *, confirm_500_40002=False):
    """One prepared attempt: press Enter, poll for a matching card, and
    passively collect the /manage/scrap response tied to this exact URL.
    Bodies are read only after polling, never inside the event handler."""
    responses = []

    def on_response(response):
        try:
            if scrap_response_matches(target_url, response.url):
                responses.append(response)
        except Exception:
            pass

    page.on('response', on_response)
    og_status = {}
    try:
        time.sleep(0.5)
        page.keyboard.press('Enter')
        for _ in range(8):
            time.sleep(1.5)
            og_status = page.evaluate(
                "(url) => typeof getOGCardStatus === 'function' ? getOGCardStatus(url) : {found: false, error: 'getOGCardStatus unavailable'}",
                target_url,
            )
            if og_status.get('found') and og_status.get('ogCardCount', 0) >= min_card_count:
                break
    finally:
        try:
            page.remove_listener('response', on_response)
        except Exception:
            pass
    scrap = summarize_scrap_responses(responses, confirm_500_40002=confirm_500_40002)
    if scrap.get('confirmed50040002'):
        # 같은 Enter에 연관된 응답끼리도 증거가 일치해야 한다.
        scrap['confirmed50040002'] = all(
            summarize_scrap_responses([response], confirm_500_40002=True)['confirmed50040002']
            for response in responses[:-1]
        )
    return {
        'found': bool(og_status.get('found')),
        'ogStatus': og_status,
        'scrap': scrap,
    }


def render_og_card_with_fallback(page, url, index, phase, fallback_urls=None,
                                 allow_plain_link_fallback=False, reserved_cp_urls=()):
    prefix = '' if phase == 'step5' else f'{phase} '
    attempts = []
    daum_redirect = TEMPLATE == 'daum-trends' and daum_cp_news_url(url)

    def describe(attempt_url, kind, outcome):
        scrap = outcome.get('scrap') or {}
        return {
            'url': attempt_url,
            'kind': kind,
            'found': outcome.get('found', False),
            'ogCardCount': (outcome.get('ogStatus') or {}).get('ogCardCount', 0),
            'scrapObserved': scrap.get('observed', False),
            'scrapStatus': scrap.get('status'),
            'scrapCode': scrap.get('code'),
        }

    prep_result = page.evaluate("(url) => prepareOGPlaceholder(url)", url)
    if isinstance(prep_result, dict) and not prep_result.get('success', False):
        fail(f"{prefix}OG placeholder preparation failed before publish: {json.dumps(prep_result, ensure_ascii=False)}")
    outcome = attempt_og_render(page, url, index, confirm_500_40002=daum_redirect)
    attempts.append(describe(url, 'original', outcome))
    log(f"  - {prefix}OG [{url[:40]}...] attempt 1: {json.dumps(attempts[-1], ensure_ascii=False)}")
    if outcome['found']:
        return url
    first_confirmed_redirect_40002 = outcome['scrap'].get('confirmed50040002') is True

    # 원본 URL 재시도: 정확히 1회, 제한된 지수 백오프 지연 후
    time.sleep(og_backoff_delay_s(1))
    prep_result = page.evaluate(
        "({fromUrl, toUrl}) => typeof prepareOGRetry === 'function' ? prepareOGRetry(fromUrl, toUrl) : {success: false, error: 'prepareOGRetry unavailable'}",
        {'fromUrl': url, 'toUrl': url},
    )
    if isinstance(prep_result, dict) and not prep_result.get('success', False):
        fail(f"{prefix}OG retry preparation failed before publish: {json.dumps(prep_result, ensure_ascii=False)}")
    outcome = attempt_og_render(page, url, index, confirm_500_40002=daum_redirect)
    attempts.append(describe(url, 'original-retry', outcome))
    log(f"  - {prefix}OG [{url[:40]}...] attempt 2: {json.dumps(attempts[-1], ensure_ascii=False)}")
    if outcome['found']:
        return url
    both_confirmed_redirect_40002 = (
        daum_redirect
        and first_confirmed_redirect_40002
        and outcome['scrap'].get('confirmed50040002') is True
    )

    # 짝 URL 폴백: 두 시도 모두 scrap payload code=40002로 확정된 경우에만.
    # generic found=false, HTTP 오류, timeout, 미관측/미파싱 응답은 폴백 금지.
    paired_url = dcinside_paired_og_url(url)
    both_confirmed_40002 = len(attempts) == 2 and all(
        attempt.get('scrapObserved') and attempt.get('scrapCode') == '40002'
        for attempt in attempts
    )
    if paired_url and both_confirmed_40002:
        log(f"  - {prefix}OG [{url[:40]}...] scrap code=40002 confirmed twice; trying paired DCInside URL once: {paired_url}")
        time.sleep(og_backoff_delay_s(2))
        prep_result = page.evaluate(
            "({fromUrl, toUrl}) => typeof prepareOGRetry === 'function' ? prepareOGRetry(fromUrl, toUrl) : {success: false, error: 'prepareOGRetry unavailable'}",
            {'fromUrl': url, 'toUrl': paired_url},
        )
        if isinstance(prep_result, dict) and not prep_result.get('success', False):
            fail(f"{prefix}OG paired-fallback preparation failed before publish: {json.dumps(prep_result, ensure_ascii=False)}")
        outcome = attempt_og_render(page, paired_url, index)
        attempts.append(describe(paired_url, 'dcinside-paired-fallback', outcome))
        log(f"  - {prefix}OG [{url[:40]}...] paired fallback: {json.dumps(attempts[-1], ensure_ascii=False)}")
        if outcome['found']:
            return paired_url
        # 짝 소진 plain-link 폴백: 제한된 3회 시퀀스(원본 2회 + 계산된 짝
        # 정확히 1회)가 전부 HTTP 500 + payload code=40002로 확정 실패하고,
        # caller가 명시적으로 opt-in 했고, 원본이 보수적 safe external URL일
        # 때만 원본 URL(짝이 아님)을 일반 출처 링크로 유지한다. 그 외는 전부
        # 아래의 기존 fail-closed abort로 떨어진다. 마지막 짝 시도가 pending
        # 문단을 짝 URL로 키잉해 두었으므로 pending_url=paired_url로 전달해
        # 변환 전에 원본 URL로 재바인딩한다 (Enter/추가 scrap 시도 없음).
        if (
            allow_plain_link_fallback
            and exhausted_pair_confirmed_500_40002(url, attempts)
            and safe_plain_link_source_url(url)
        ):
            return degrade_to_plain_link(
                page, url, phase, prefix, attempts,
                'confirmed scrap 500/code=40002 on original twice and paired fallback once',
                'confirmed 500/code=40002 on original twice and paired fallback once',
                pending_url=paired_url,
            )

    # Daum 다음 기사 폴백: 확정 500/40009와 daum-trends의 정확한 뉴스
    # 리다이렉트에서 확정 500/40002가 각각 두 번 관측된 경우, 이 placeholder의
    # 첫 적격 v.daum.net 기사를 우선한다. 40002에서만 직접 기사가 없으면
    # 같은 뉴스 슬롯의 다른 CP URL 하나를 대신 쓴다. 두 경로 모두 총 1회다.
    both_confirmed_500_40009 = len(attempts) == 2 and all(
        attempt.get('scrapObserved')
        and attempt.get('scrapStatus') == 500
        and attempt.get('scrapCode') == '40009'
        for attempt in attempts
    )
    if both_confirmed_500_40009 or both_confirmed_redirect_40002:
        scrap_code = '40009' if both_confirmed_500_40009 else '40002'
        next_daum_url = select_daum_fallback_url(
            url, fallback_urls, allow_cp=both_confirmed_redirect_40002,
        )
        # Never advance past the one selected candidate to borrow another slot.
        if daum_cp_news_url(next_daum_url) and next_daum_url in reserved_cp_urls:
            next_daum_url = None
        if next_daum_url:
            log(f"  - {prefix}OG [{url[:40]}...] scrap 500/code={scrap_code} confirmed twice; trying next Daum source once: {next_daum_url}")
            time.sleep(og_backoff_delay_s(2))
            prep_result = page.evaluate(
                "({fromUrl, toUrl}) => typeof prepareOGRetry === 'function' ? prepareOGRetry(fromUrl, toUrl) : {success: false, error: 'prepareOGRetry unavailable'}",
                {'fromUrl': url, 'toUrl': next_daum_url},
            )
            if isinstance(prep_result, dict) and not prep_result.get('success', False):
                fail(f"{prefix}OG next-source-fallback preparation failed before publish: {json.dumps(prep_result, ensure_ascii=False)}")
            outcome = attempt_og_render(page, next_daum_url, index)
            attempts.append(describe(next_daum_url, 'daum-next-source-fallback', outcome))
            log(f"  - {prefix}OG [{url[:40]}...] next-source fallback: {json.dumps(attempts[-1], ensure_ascii=False)}")
            if outcome['found'] and (
                not both_confirmed_redirect_40002 or attempts[-1]['ogCardCount'] >= index
            ):
                # CP fallback source markers must match literally, even if
                # the generic helper normalizes a fragment or trailing slash.
                if not daum_cp_news_url(next_daum_url):
                    return next_daum_url
                cards = outcome['ogStatus'].get('cards') or []
                if len(cards) >= index and cards[index - 1].get('sourceUrl') == next_daum_url:
                    return next_daum_url
        elif both_confirmed_500_40009 and allow_plain_link_fallback and safe_plain_link_source_url(url):
            # plain-link 폴백: 확정 500/40009 + 적격 Daum 후보 없음 + caller의
            # 명시적 opt-in + 보수적 safe external URL일 때만. 변환/검증/집계
            # 정책은 확정 40002 짝 소진 케이스와 degrade_to_plain_link로 공유.
            # 카드 성공(URL 반환)과 절대 섞이지 않는 별도 구조화 결과를 반환.
            return degrade_to_plain_link(
                page, url, phase, prefix, attempts,
                'confirmed scrap 500/code=40009 twice, no eligible Daum candidate',
                'confirmed 500/code=40009',
            )
        else:
            log(f"  - {prefix}OG [{url[:40]}...] scrap 500/code={scrap_code} confirmed twice but no eligible next Daum candidate; failing closed")

    fail(f"{prefix}OG card render failed before publish: {json.dumps({'url': url, 'attempts': attempts}, ensure_ascii=False)}")


def render_og_cards(page, og_entries, phase, allow_plain_link_fallback=False):
    """Shared OG-card flow for Step 5 and the unexpected-navigation recovery
    path so the two cannot drift. Entries carry each placeholder's own ordered
    Daum fallback candidates; plain URL strings mean no candidates.

    Returns a summary dict: real card count plus any plain-link fallbacks.
    A plain link is never counted as a card: the cleanup gate compares the
    real OG-card count with len(entries) minus the plain-link count, and the
    marked plain-link count in the editor must equal the fallback count."""
    summary = {'phase': phase, 'ogCards': 0, 'plainLinkFallbacks': []}
    if not og_entries:
        return summary
    prefix = '' if phase == 'step5' else f'{phase} '
    ensure_og_helpers(page, require_plain_link_helpers=allow_plain_link_fallback)
    card_count = 0
    reserved = {entry.get('url') if isinstance(entry, dict) else entry for entry in og_entries}
    for entry in og_entries:
        if isinstance(entry, dict):
            url = entry.get('url') or ''
            fallback_urls = entry.get('fallbackUrls') or []
        else:
            url = entry
            fallback_urls = []
        outcome = render_og_card_with_fallback(
            page, url, card_count + 1, phase, fallback_urls,
            allow_plain_link_fallback=allow_plain_link_fallback, reserved_cp_urls=reserved,
        )
        if isinstance(outcome, dict) and outcome.get('plainLinkFallback'):
            summary['plainLinkFallbacks'].append({
                'url': outcome.get('url'),
                'reason': outcome.get('reason'),
                'phase': phase,
            })
        else:
            card_count += 1
            if daum_cp_news_url(outcome):
                reserved.add(outcome)
    plain_link_count = len(summary['plainLinkFallbacks'])
    expected_cards = len(og_entries) - plain_link_count
    cleanup_result = page.evaluate("typeof cleanupOGResiduals === 'function' ? cleanupOGResiduals() : null")
    log(f"  - {prefix}OG cleanup result: {cleanup_result}")
    if isinstance(cleanup_result, dict):
        if cleanup_result.get('ogCards') != expected_cards:
            fail(f"{prefix}OG card count mismatch before publish: expected {expected_cards}, got {cleanup_result.get('ogCards')}")
        marked_plain_links = cleanup_result.get('plainLinks') or 0
        if marked_plain_links != plain_link_count:
            fail(f"{prefix}OG plain-link count mismatch before publish: expected {plain_link_count}, got {marked_plain_links}")
    elif plain_link_count:
        fail(f"{prefix}OG plain-link count unverifiable before publish: cleanup result {cleanup_result}")
    summary['ogCards'] = expected_cards
    return summary


def write_debug_artifacts(page, prefix):
    try:
        base = os.environ.get('PUBLISH_TRACE_FILE') or f'/tmp/{prefix}'
        if base.endswith('.log'):
            base = base[:-4]
        html_path = f'{base}.{prefix}.html'
        png_path = f'{base}.{prefix}.png'
        try:
            Path(html_path).write_text(page.content(), encoding='utf-8')
            log(f"  - wrote html dump: {html_path}")
        except Exception as e:
            log(f"  ⚠️ html dump failed: {e}")
        try:
            page.screenshot(path=png_path, full_page=True)
            log(f"  - wrote screenshot: {png_path}")
        except Exception as e:
            log(f"  ⚠️ screenshot failed: {e}")
    except Exception as e:
        log(f"  ⚠️ debug artifact wrapper failed: {e}")

def norm_title(s):
    s = htmlmod.unescape(s or '')
    s = s.replace('&hellip;', '…')
    s = normalize_title_spacing(s)
    s = re.sub(r'\s+', ' ', s or '').strip()
    for ch in ['"', "'", '“', '”', '‘', '’']:
        s = s.replace(ch, '')
    return s

def same_title(a, b):
    return norm_title(a) == norm_title(b)

def mk_review_date_prefix(title):
    if TEMPLATE != 'mk-review':
        return None
    m = re.match(r'^(\[매경\]\s+\d{4}\.\d{2}\.\d{2}\([^)]*\))', norm_title(title))
    return m.group(1) if m else None

def same_mk_review_date(a, b):
    pa = mk_review_date_prefix(a)
    pb = mk_review_date_prefix(b)
    return bool(pa and pb and pa == pb)

def wait_tinymce(page, timeout_s=40, *, fail_on_error=False):
    ready = False
    for _ in range(int(timeout_s / 2)):
        try:
            ready = page.evaluate("typeof tinymce !== 'undefined' && tinymce.activeEditor && tinymce.activeEditor.initialized")
        except Exception:
            if fail_on_error:
                raise
            ready = False
        if ready:
            return True
        time.sleep(2)
    return False

def run_login_recovery():
    cred = (os.environ.get('TISTORY_LOGIN_CRED_FILE') or os.environ.get('TISTORY_CRED_FILE') or '').strip()
    login_script = os.environ.get('TISTORY_LOGIN_SCRIPT', '').strip()
    if not cred:
        return 'failed', 'missing TISTORY_LOGIN_CRED_FILE or TISTORY_CRED_FILE'
    if not login_script:
        return 'failed', 'missing TISTORY_LOGIN_SCRIPT'
    # Forward only fixed login.sh stage/result pairs, not raw stderr from
    # Playwright, Python, or a caller-supplied login helper.
    stage_line = re.compile(
        r'Tistory login: stage=(?:'
        r'initial-navigation result=(?:login-required|unconfirmed)|'
        r'kakao-entry result=(?:observed|unconfirmed)|'
        r'(?:initial-login-state|simple-account-selection|post-selection-transition)'
        r' result=(?:human-challenge|unconfirmed)|'
        r'form-click result=(?:completed|unconfirmed)|'
        r'form-(?:request|response) result=(?:observed|not-observed)|'
        r'post-submit-transition result=(?:rejected|human-challenge|unconfirmed|left-login)|'
        r'manage-screen result=(?:verified|unconfirmed)) elapsed_ms=[0-9]{1,9}'
    )
    try:
        cmd = ['bash', login_script, '--cred-file', cred]
        if BLOG:
            cmd += ['--blog', BLOG]
        if CDP_PORT:
            cmd += ['--cdp-port', CDP_PORT]
        proc = subprocess.run(
            cmd,
            text=True,
            capture_output=True,
            # Include CDP startup, editor proof and owned-tab cleanup without
            # changing any per-stage wait or retrying the helper.
            timeout=240,
        )
        unrecognized_stderr = False
        for message in proc.stderr.split('\n'):
            message = message.removesuffix('\r')
            if message in (CLOSURE_CONFIRMED, CLOSURE_UNCONFIRMED):
                print(message, file=sys.stderr)
            elif stage_line.fullmatch(message):
                log(message)
            elif message.strip():
                unrecognized_stderr = True
        # stdout is untrusted, even for a successful helper. Only the exact
        # final marker can qualify exit 42 for a new editor proof.
        if (BLOG and proc.returncode == EDITOR_UNCONFIRMED_EXIT
                and proc.stdout.rstrip('\r\n').split('\n')[-1] == EDITOR_UNCONFIRMED_MESSAGE):
            return 'editor-unconfirmed', EDITOR_UNCONFIRMED_MESSAGE
        outcome = 'verified' if proc.returncode == 0 else 'failed'
        detail = 'login helper wrote unrecognized stderr' if unrecognized_stderr else ''
        return outcome, detail
    except subprocess.TimeoutExpired as error:
        stderr = error.stderr
        if isinstance(stderr, bytes):
            stderr = stderr.decode('utf-8', errors='replace')
        if isinstance(stderr, str):
            # Partial capture is not evidence of cleanup. Only forward stages
            # from lines with an observed LF (including CRLF) terminator.
            for message in stderr.split('\n')[:-1]:
                message = message.removesuffix('\r')
                if stage_line.fullmatch(message):
                    log(message)
        return 'failed', 'login helper timed out'
    except Exception:
        return 'failed', 'login helper execution failed'


def recovered_editor_matches(page, response, blog, canonical):
    return (matches_editor_navigation(response, page.url, blog, canonical)
            and 200 <= response.status < 300 and not has_human_challenge(page)
            and matches_editor_navigation(response, page.url, blog, canonical))


def get_editor_state(page):
    try:
        return page.evaluate("""() => ({
            hasTinymce: typeof tinymce !== 'undefined',
            activeEditor: !!(typeof tinymce !== 'undefined' && tinymce.activeEditor),
            initialized: !!(typeof tinymce !== 'undefined' && tinymce.activeEditor && tinymce.activeEditor.initialized),
            textareaLength: document.getElementById('editor-tistory') ? document.getElementById('editor-tistory').value.length : -1,
            iframeCount: document.querySelectorAll('iframe').length,
            completeButtons: Array.from(document.querySelectorAll('button')).filter(b => (b.textContent || '').trim() === '완료').length,
            dialogOpen: !!document.querySelector('[role=dialog]'),
            url: location.href
        })""")
    except Exception as e:
        return {"error": str(e)}


def ensure_tinymce_ready(page, timeout_s=20, step_name='tinymce-check', allow_textarea_fallback=False, min_textarea_len=100):
    if wait_tinymce(page, timeout_s=timeout_s):
        return True
    state = get_editor_state(page)
    log(f"  ⚠️ {step_name}: tinymce unavailable, state={state}")
    if allow_textarea_fallback and state.get('textareaLength', -1) >= min_textarea_len:
        log(f"  - {step_name}: continuing with textarea fallback")
        return True
    return False

def open_attach_image_menu(page):
    page.evaluate("""(() => {
        const btns = document.querySelectorAll('[aria-label="첨부"]');
        for (const b of btns) {
            if (b.offsetParent !== null) { b.click(); return 'clicked-visible'; }
        }
        if (btns[0]) { btns[0].click(); return 'clicked-first'; }
        return 'not-found';
    })()""")
    time.sleep(0.5)

    selectors = [
        '#attach-image',
        '[role=menuitem]#attach-image',
        '[role=menuitem]:has-text("사진")',
    ]
    last_error = None
    for selector in selectors:
        try:
            item = page.locator(selector).first
            item.wait_for(state='attached', timeout=3000)
            try:
                item.click(timeout=3000)
                return
            except Exception as e:
                last_error = e
                item.click(timeout=3000, force=True)
                return
        except Exception as e:
            last_error = e

    clicked = page.evaluate("""(() => {
        const item =
            document.querySelector('#attach-image') ||
            Array.from(document.querySelectorAll('[role="menuitem"]'))
                .find(el => (el.textContent || '').includes('사진'));
        if (!item) return false;
        item.dispatchEvent(new MouseEvent('mousedown', {bubbles:true, cancelable:true, view:window}));
        item.dispatchEvent(new MouseEvent('mouseup', {bubbles:true, cancelable:true, view:window}));
        item.click();
        return true;
    })()""")
    if not clicked:
        raise RuntimeError(f"attach image menu item not clickable: {last_error}")


def get_image_upload_dom_state(page):
    try:
        return page.evaluate("""() => ({
            fileInputs: Array.from(document.querySelectorAll('input[type="file"]')).map((input, index) => ({
                index,
                id: input.id || '',
                name: input.name || '',
                accept: input.accept || '',
                multiple: !!input.multiple,
                connected: !!input.isConnected,
            })),
            attachButtons: Array.from(document.querySelectorAll('[aria-label="첨부"]')).map((button, index) => ({
                index,
                visible: button.offsetParent !== null,
                disabled: !!button.disabled,
            })),
            photoMenuItems: Array.from(document.querySelectorAll('[role="menuitem"]'))
                .filter((item) => (item.textContent || '').includes('사진'))
                .map((item, index) => ({index, id: item.id || '', visible: item.offsetParent !== null})),
        })""")
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


def find_image_file_input(page, timeout_ms=3500):
    preferred_selector = '#openFile, input[type="file"][accept*="image" i]'
    preferred = page.locator(preferred_selector).first
    last_error = None
    try:
        preferred.wait_for(state='attached', timeout=timeout_ms)
        return preferred, preferred_selector
    except Exception as e:
        last_error = e

    # Tistory has changed the generated input id before. If the photo menu created
    # exactly one file input, use that input instead of depending on #openFile.
    try:
        file_inputs = page.locator('input[type="file"]')
        if file_inputs.count() == 1:
            only_input = file_inputs.first
            only_input.wait_for(state='attached', timeout=500)
            return only_input, 'single-file-input'
    except Exception as e:
        last_error = e

    raise RuntimeError(f"image file input not attached: {last_error}")


def upload_editor_image(page, image_path, context, attempts=3, single_delivery=False, daum_delivery=None):
    last_error = None
    last_state = None
    delivery_started = False
    delivery_options = {'timeout': 5000} if daum_delivery is not None else {}
    for attempt in range(1, attempts + 1):
        chooser_error = None
        try:
            # Current Tistory emits a native file chooser from the photo-menu
            # click and may remove the transient input immediately when nobody
            # is listening for that event. Capture the chooser first; keep the
            # DOM-input path below for older editor builds.
            with page.expect_file_chooser(timeout=5000) as chooser_info:
                open_attach_image_menu(page)
            delivery_started = True
            if daum_delivery is not None:
                arm_daum_inline_delivery(page, daum_delivery)
            chooser_info.value.set_files(image_path, **delivery_options)
            if daum_delivery is None:
                log(f"  - {context} file input ready (attempt {attempt}/{attempts}, selector=file-chooser)")
            return
        except Exception as e:
            if daum_delivery is not None and (delivery_started or daum_delivery['dialog'] is not None):
                raise
            if single_delivery and delivery_started:
                raise RuntimeError('MK upload delivery uncertain; no second file delivery') from e
            chooser_error = e

        try:
            file_input, selector = find_image_file_input(page)
            delivery_started = True
            if daum_delivery is not None:
                arm_daum_inline_delivery(page, daum_delivery)
            file_input.set_input_files(image_path, **delivery_options)
            if daum_delivery is None:
                log(f"  - {context} file input ready (attempt {attempt}/{attempts}, selector={selector})")
            return
        except Exception as e:
            if daum_delivery is not None:
                if delivery_started or daum_delivery['dialog'] is not None:
                    raise
                if attempt < attempts:
                    time.sleep(2 ** attempt)
                continue
            if single_delivery and delivery_started:
                raise RuntimeError('MK upload delivery uncertain; no second file delivery') from e
            last_error = e
            last_state = get_image_upload_dom_state(page)
            chooser_detail = (
                f", chooser_error={type(chooser_error).__name__}: {chooser_error}"
                if chooser_error else ''
            )
            log(
                f"  ⚠️ {context} upload input unavailable "
                f"(attempt {attempt}/{attempts}, error={type(e).__name__}: {e}"
                f"{chooser_detail}, state={last_state})"
            )

        if attempt < attempts:
            delay_s = 2 ** attempt
            log(f"  - {context} upload retry in {delay_s}s")
            time.sleep(delay_s)

    if daum_delivery is not None:
        return False
    artifact_context = re.sub(r'[^a-z0-9]+', '-', context.lower()).strip('-') or 'image'
    write_debug_artifacts(page, f'{artifact_context}-upload-input-failed')
    raise RuntimeError(
        f"{context} image upload unavailable after {attempts} attempts; "
        f"last_error={type(last_error).__name__}: {last_error}; state={last_state}"
    )


def arm_daum_inline_delivery(page, delivery):
    if delivery['dialog'] is not None:
        raise RuntimeError('daum-inline/pre-delivery-dialog')
    if page.evaluate('(item) => beginDaumInlineUpload(item)', delivery['item']) is not True:
        raise RuntimeError('daum-inline/observer-unavailable')
    if delivery['dialog'] is not None:
        raise RuntimeError('daum-inline/pre-delivery-dialog')
    delivery['started'] = True


def observe_daum_inline_dialog(dialog, delivery):
    try:
        if (delivery['started'] and delivery['dialog'] is None
                and dialog.type == 'alert'
                and dialog.message == '업로드가 실패했습니다. 네트워크 상태를 확인해 주세요.'):
            delivery['dialog'] = 'upload-failed'
            delivery['alert_at'] = time.monotonic()
        else:
            delivery['dialog'] = 'uncertain'
        if dialog.type == 'confirm' and '이어서 작성하시겠습니까?' in dialog.message:
            dialog.dismiss()
        else:
            dialog.accept()
    except Exception:
        delivery['dialog'] = 'uncertain'


def confirm_daum_inline_upload(page, delivery):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = page.evaluate('() => pollDaumInlineUpload()')
        dialog = delivery['dialog']
        if state not in ('pending', 'candidate', 'ready') or dialog == 'uncertain':
            return 'completion-uncertain'
        if dialog == 'upload-failed':
            if state != 'pending':
                return 'completion-uncertain'
            if time.monotonic() - delivery['alert_at'] >= 0.5:
                return 'editor-reported-failure'
        elif state == 'ready':
            if page.evaluate('() => finishDaumInlineUpload()') is True and delivery['dialog'] is None:
                return None
            return 'completion-uncertain'
        remaining = deadline - time.monotonic()
        if remaining > 0:
            # Pump Playwright's native dialog events between DOM observations.
            page.wait_for_timeout(min(250, remaining * 1000))
    return 'completion-uncertain'


def upload_daum_inline_slot(page, image_path, delivery):
    failure = 'assignment-uncertain'
    try:
        try:
            assigned = upload_editor_image(page, image_path, 'daum-inline', daum_delivery=delivery)
        except Exception:
            if delivery['started'] and delivery['dialog'] == 'upload-failed':
                failure = 'completion-uncertain'
                if confirm_daum_inline_upload(page, delivery) == 'editor-reported-failure':
                    failure = 'editor-reported-failure'
        else:
            if assigned is False:
                failure = 'input-unavailable'
            else:
                failure = 'completion-uncertain'
                failure = confirm_daum_inline_upload(page, delivery)
    except Exception:
        pass  # Playwright errors can contain file paths, editor content or URLs.
    finally:
        if failure:
            try:
                page.evaluate('() => abortDaumInlineUpload()')
            except Exception:
                pass
    if failure == 'editor-reported-failure' and delivery['dialog'] != 'upload-failed':
        return 'completion-uncertain'
    return failure


def upload_daum_inline_images(page, image_files, caption):
    global daum_inline_delivery
    try:
        comic_width = int(os.environ.get('DAUM_TRENDS_COMIC_DISPLAY_WIDTH', '680'))
    except ValueError:
        fail('daum-inline/invalid-comic-width slot=1')
    delivery = {'started': False, 'dialog': None}
    daum_inline_delivery = delivery
    try:
        for slot, image_path in enumerate(image_files, 1):
            item = {'marker': f'trend-image-{slot}', 'filename': os.path.basename(image_path),
                    'caption': caption, 'comicWidth': comic_width}
            delivery.update(item=item, started=False, dialog=None)
            failure = upload_daum_inline_slot(page, image_path, delivery)
            if failure:
                fail(f'daum-inline/{failure} slot={slot}')

        delivery['started'] = False
        try:
            state = page.evaluate('(caption) => countDaumInlineFigures(caption)', caption)
            figures_ok = state['figures'] >= len(image_files)
            captions_ok = not caption or state['matchingCaptions'] >= len(image_files)
        except Exception:
            fail(f'daum-inline/completion-uncertain slot={len(image_files)}')
        if delivery['dialog'] is not None:
            fail(f'daum-inline/completion-uncertain slot={len(image_files)}')
    finally:
        daum_inline_delivery = None
    if not figures_ok:
        fail(f'daum-inline/figure-count-mismatch slot={len(image_files)}')
    if not captions_ok:
        fail(f'daum-inline/caption-count-mismatch slot={len(image_files)}')


def select_mk_banner_representative(page, banner_src, skip_setting):
    """MK는 업로드에서 관찰한 별도 배너 src만 대표이미지 대상으로 허용한다."""
    if skip_setting.lower() in ('1', 'true', 'yes'):
        fail('mk-images/representative-skip-forbidden')
    if not isinstance(banner_src, str) or not banner_src.startswith('https://'):
        fail('mk-images/representative-banner-src-missing')
    result = page.evaluate(
        "(src) => typeof setRepresentImageFromEditor === 'function' ? setRepresentImageFromEditor({targetSrc: src}) : {success: false}",
        banner_src,
    )
    if not (isinstance(result, dict) and result.get('success') is True
            and result.get('imageUrl') == banner_src):
        detail = bounded_diagnostic(result.get('error', '') if isinstance(result, dict) else '', 300)
        fail('mk-images/representative-banner-selection-failed' + (': ' + detail if detail else ''))


def resolve_represent_image_target(template, image_filenames):
    """daum-trends 대표이미지 대상(첫 non-comic 본문 첨부 파일명)을 결정한다.

    다른 템플릿은 None을 반환해 기존 첫 이미지 동작을 유지한다.
    daum-trends에서 non-comic 첨부를 찾지 못하면 ValueError —
    만화(00-comic.*)가 대표이미지로 조용히 선택되는 것을 금지한다.
    """
    if template != 'daum-trends':
        return None
    comic_re = re.compile(r'^00-comic\.(jpe?g|png|webp)$', re.IGNORECASE)
    for name in image_filenames or []:
        base = os.path.basename(str(name).strip())
        if base and not comic_re.match(base):
            return base
    raise ValueError('no non-comic inline image available for daum-trends representative image')

def focus_tag_input(page, tag_input):
    last_error = None
    try:
        tag_input.wait_for(state='attached', timeout=5000)
    except Exception as e:
        last_error = e

    for force in (False, True):
        try:
            tag_input.click(timeout=5000, force=force)
            return
        except Exception as e:
            last_error = e

    focused = page.evaluate("""(() => {
        const input = document.querySelector('#tagText');
        if (!input) return false;
        try { input.scrollIntoView({block:'center', inline:'center'}); } catch (e) {}
        try { input.click(); } catch (e) {}
        input.focus();
        return document.activeElement === input;
    })()""")
    if not focused:
        raise RuntimeError(f"tag input not focusable: {last_error}")

def enter_tag(page, tag_input, tag):
    focus_tag_input(page, tag_input)
    try:
        tag_input.fill('', timeout=5000)
    except Exception:
        page.evaluate("""(() => {
            const input = document.querySelector('#tagText');
            if (!input) return false;
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
            if (setter) setter.call(input, '');
            else input.value = '';
            input.dispatchEvent(new InputEvent('input', {bubbles:true, cancelable:true, inputType:'deleteContentBackward'}));
            input.focus();
            return true;
        })()""")

    typed = False
    try:
        tag_input.type(tag, delay=20, timeout=5000)
        typed = True
    except Exception:
        focus_tag_input(page, tag_input)
        try:
            page.keyboard.insert_text(tag)
            typed = True
        except Exception:
            typed = False
    if not typed:
        page.evaluate("""(tag) => {
            const input = document.querySelector('#tagText');
            if (!input) return false;
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
            if (setter) setter.call(input, tag);
            else input.value = tag;
            input.dispatchEvent(new InputEvent('input', {
                bubbles:true, cancelable:true, inputType:'insertText', data:tag
            }));
            input.focus();
            return true;
        }""", tag)

    try:
        tag_input.press('Enter', timeout=5000)
    except Exception:
        try:
            page.keyboard.press('Enter')
        except Exception:
            page.evaluate("""(() => {
                const input = document.querySelector('#tagText');
                if (!input) return false;
                input.focus();
                ['keydown', 'keypress', 'keyup'].forEach(type => {
                    input.dispatchEvent(new KeyboardEvent(type, {
                        key:'Enter', code:'Enter', keyCode:13, which:13, bubbles:true
                    }));
                });
                return true;
            })()""")

def click_complete_button(page):
    selectors = [
        '#publish-layer-btn',
        'button#publish-layer-btn',
        "button:has-text('완료')",
    ]
    last_error = None
    for selector in selectors:
        try:
            button = page.locator(selector).first
            button.wait_for(state='attached', timeout=5000)
            try:
                button.click(timeout=5000)
                return
            except Exception as e:
                last_error = e
                button.click(timeout=5000, force=True)
                return
        except Exception as e:
            last_error = e

    clicked = page.evaluate("""(() => {
        const button =
            document.querySelector('#publish-layer-btn') ||
            Array.from(document.querySelectorAll('button'))
                .find(btn => (btn.textContent || '').trim() === '완료');
        if (!button) return false;
        try { button.scrollIntoView({block:'center', inline:'center'}); } catch (e) {}
        try { button.focus(); } catch (e) {}
        button.dispatchEvent(new MouseEvent('mousedown', {bubbles:true, cancelable:true, view:window}));
        button.dispatchEvent(new MouseEvent('mouseup', {bubbles:true, cancelable:true, view:window}));
        button.click();
        return true;
    })()""")
    if not clicked:
        raise RuntimeError(f"complete button not clickable: {last_error}")

def click_publish_submit_button(page, private=False):
    selectors = []
    if private:
        selectors = [
            '#publish-btn',
            'button#publish-btn',
            '[role="dialog"] button:has-text("비공개 저장")',
            '[role="dialog"] button:has-text("저장")',
        ]
    else:
        selectors = [
            '#publish-btn',
            'button#publish-btn',
            '[role="dialog"] button:has-text("공개 발행")',
            '[role="dialog"] button:has-text("발행")',
        ]

    last_error = None
    for selector in selectors:
        try:
            button = page.locator(selector).first
            button.wait_for(state='attached', timeout=5000)
            try:
                button.click(timeout=5000)
                return {'clicked': True, 'clickMethod': f'playwright:{selector}'}
            except Exception as e:
                last_error = e
                button.click(timeout=5000, force=True)
                return {'clicked': True, 'clickMethod': f'playwright-force:{selector}'}
        except Exception as e:
            last_error = e

    result = page.evaluate("""(privateMode) => {
        const dialog = document.querySelector('[role="dialog"]') || document;
        const btns = Array.from(dialog.querySelectorAll('button'));
        const btn = btns.find(b => {
            const t = (b.textContent || '').trim();
            if (privateMode) return t.includes('비공개 저장') || t === '저장';
            return t.includes('공개 발행') || t === '발행' || t.includes('발행하기') || t === 'Publish';
        }) || document.querySelector('#publish-btn');
        if (!btn) return {clicked:false, text:null};
        try { btn.scrollIntoView({block:'center', inline:'center'}); } catch (e) {}
        try { btn.focus(); } catch (e) {}
        btn.dispatchEvent(new MouseEvent('mousedown', {bubbles:true, cancelable:true, view:window}));
        btn.dispatchEvent(new MouseEvent('mouseup', {bubbles:true, cancelable:true, view:window}));
        btn.click();
        return {
            clicked:true,
            clickMethod:'dom-events',
            text:(btn.textContent || '').trim(),
            disabled:!!btn.disabled,
            ariaDisabled:btn.getAttribute('aria-disabled'),
            className:btn.className || ''
        };
    }""", private)
    if not result.get('clicked'):
        raise RuntimeError(f"publish submit button not clickable: {last_error}")
    return result

def debug_newpost_state(page):
    try:
        return page.evaluate("""() => {
            const buttons = Array.from(document.querySelectorAll('button')).map(b => ({
                text: (b.textContent || '').trim(),
                disabled: !!b.disabled,
                className: b.className || ''
            })).filter(b => b.text).slice(0, 30);
            const titleEl = document.querySelector('input[placeholder*="제목"], textarea[placeholder*="제목"], input[name="title"]');
            const categoryText = Array.from(document.querySelectorAll('button, [role="button"], .txt_category, .category')).map(el => (el.textContent || '').trim()).filter(Boolean).slice(0, 20);
            return {
                url: location.href,
                titleValue: titleEl ? (titleEl.value || '') : null,
                textareaLength: document.getElementById('editor-tistory') ? document.getElementById('editor-tistory').value.length : -1,
                buttons,
                categoryText,
                hasDialog: !!document.querySelector('[role="dialog"]')
            };
        }""")
    except Exception as e:
        return {"error": str(e)}

def get_dialog_state(page):
    try:
        return page.evaluate("""() => {
            const dialog = document.querySelector('[role="dialog"]');
            const buttons = Array.from(document.querySelectorAll('button')).map(b => ({
                text: (b.textContent || '').trim(),
                disabled: !!b.disabled,
                ariaDisabled: b.getAttribute('aria-disabled'),
                className: b.className || '',
            })).filter(b => b.text);
            const dialogButtons = dialog ? Array.from(dialog.querySelectorAll('button')).map(b => ({
                text: (b.textContent || '').trim(),
                disabled: !!b.disabled,
                ariaDisabled: b.getAttribute('aria-disabled'),
                className: b.className || '',
            })).filter(b => b.text) : [];
            const radios = dialog ? Array.from(dialog.querySelectorAll('input[type="radio"]')).map(r => ({value: r.value, checked: !!r.checked, disabled: !!r.disabled})) : [];
            const invalids = dialog ? Array.from(dialog.querySelectorAll('[aria-invalid="true"], .error, .txt_error, .invalid, .field_error')).map(el => (el.textContent || '').trim()).filter(Boolean).slice(0, 10) : [];
            const publishBtn = dialog ? Array.from(dialog.querySelectorAll('button')).find(b => ((b.textContent || '').trim().includes('공개 발행') || (b.textContent || '').trim() === '발행')) : null;
            return {
                url: location.href,
                hasDialog: !!dialog,
                dialogText: dialog ? (dialog.textContent || '').slice(0, 300) : '',
                dialogButtons,
                buttons,
                radios,
                invalids,
                publishBtn: publishBtn ? {
                    text: (publishBtn.textContent || '').trim(),
                    disabled: !!publishBtn.disabled,
                    ariaDisabled: publishBtn.getAttribute('aria-disabled'),
                    className: publishBtn.className || '',
                } : null,
            };
        }""")
    except Exception as e:
        return {"error": str(e)}

def list_recent_posts(page, navigate=True):
    if "/manage/posts" not in page.url:
        if not navigate:
            return []
        page.goto(POSTS_URL, wait_until="domcontentloaded", timeout=30000)
        time.sleep(1)
    return page.evaluate("""() =>
        Array.from(document.querySelectorAll('strong a[href*="tistory.com/"]')).slice(0, 30).map(a => ({
            href: a.href,
            text: (a.textContent || '').trim()
        }))
    """)

def find_latest_post(page, title_hint, before_posts=None, timeout_s=60):
    hint = norm_title(title_hint)
    before_hrefs = set((p.get('href') or '') for p in (before_posts or []))
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        posts = list_recent_posts(page)
        if posts:
            exact_new = []
            exact_any = []
            for post in posts:
                href = post.get('href', '')
                text = norm_title(post.get('text', ''))
                is_new = href not in before_hrefs
                if text == hint:
                    if is_new:
                        exact_new.append(post)
                    exact_any.append(post)
            target = exact_new[0] if exact_new else (exact_any[0] if exact_any else None)
            if target:
                m = re.search(r'/([0-9]+)$', target.get('href', ''))
                if m:
                    return {"id": m.group(1), "url": target['href'], "text": target['text']}
        time.sleep(2)
    return None

def find_public_post_by_rss(title_hint, timeout_s=30, match_date_prefix=False):
    if not BLOG:
        return None
    import urllib.request
    import xml.etree.ElementTree as ET
    rss_url = f"https://{BLOG}/rss"
    deadline = time.time() + timeout_s
    last_error = None
    while time.time() < deadline:
        try:
            req = urllib.request.Request(rss_url, headers={'User-Agent': 'Mozilla/5.0'})
            raw = urllib.request.urlopen(req, timeout=10).read()
            root = ET.fromstring(raw)
            for item in root.findall('./channel/item'):
                title = item.findtext('title') or ''
                link = item.findtext('link') or ''
                matched = same_title(title, title_hint) or (match_date_prefix and same_mk_review_date(title, title_hint))
                if matched and link:
                    m = re.search(r'/([0-9]+)$', link)
                    return {'id': m.group(1) if m else None, 'url': link, 'text': title, 'source': 'rss'}
        except Exception as e:
            last_error = e
        time.sleep(2)
    if last_error:
        log(f"  ⚠️ RSS publish confirmation failed: {last_error}")
    return None

def find_manage_post_by_title(context, title_hint, match_date_prefix=False):
    if not BLOG:
        return None
    with owned_page(context, CDP_PORT) as manage_page:
        manage_page.goto(POSTS_URL, wait_until="domcontentloaded", timeout=30000)
        time.sleep(1)
        posts = list_recent_posts(manage_page, navigate=False)
        for post in posts:
            matched = same_title(post.get('text', ''), title_hint) or (match_date_prefix and same_mk_review_date(post.get('text', ''), title_hint))
            if matched:
                href = post.get('href') or ''
                m = re.search(r'/([0-9]+)$', href)
                return {
                    'id': m.group(1) if m else None,
                    'url': href,
                    'text': post.get('text', ''),
                    'source': 'manage-posts',
                }
    return None

def assert_no_duplicate_title_before_publish(context, title_hint):
    if not BLOG:
        log("  - duplicate preflight skipped: BLOG not set")
        return None
    match_date_prefix = TEMPLATE == 'mk-review'
    existing = find_public_post_by_rss(title_hint, timeout_s=4, match_date_prefix=match_date_prefix)
    if existing:
        reason = 'same date prefix' if match_date_prefix and same_mk_review_date(existing.get('text', ''), title_hint) and not same_title(existing.get('text', ''), title_hint) else 'same title'
        fail(f"duplicate preflight failed: existing public post {existing.get('url')} ({existing.get('source')}, {reason})")
    try:
        existing = find_manage_post_by_title(context, title_hint, match_date_prefix=match_date_prefix)
    except Exception as e:
        log(f"  ⚠️ duplicate preflight manage-posts check failed: {e}")
        existing = None
    if existing:
        reason = 'same date prefix' if match_date_prefix and same_mk_review_date(existing.get('text', ''), title_hint) and not same_title(existing.get('text', ''), title_hint) else 'same title'
        fail(f"duplicate preflight failed: existing managed post {existing.get('url')} ({existing.get('source')}, {reason})")
    log("  - duplicate preflight: no existing post with same title/date prefix")
    return None

def confirm_public_publish(page, title_hint, before_posts=None, timeout_s=30):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            current_url = page.url
            if "/manage/posts" in current_url or re.search(r'https://[^/]+/entry/[^/?#]+', current_url):
                latest = find_latest_post(page, title_hint, before_posts=before_posts, timeout_s=4)
                return latest or {'id': None, 'url': current_url, 'text': title_hint, 'source': 'navigation'}
        except Exception as e:
            log(f"  ⚠️ navigation publish confirmation skipped: {e}")

        # Public RSS is checked before navigating away from the editor. If Tistory already
        # created the post but left the editor dialog stuck with an alert, this confirms
        # success without discarding the still-open editor state.
        rss_post = find_public_post_by_rss(title_hint, timeout_s=4)
        if rss_post:
            return rss_post

        try:
            latest = find_latest_post(page, title_hint, before_posts=before_posts, timeout_s=4)
            if latest:
                latest['source'] = latest.get('source') or 'manage-posts'
                return latest
        except Exception as e:
            log(f"  ⚠️ manage-posts publish confirmation skipped: {e}")
        time.sleep(1)
    return None

def republish_current_editor(page, private):
    ensure_tinymce_ready(page, timeout_s=10, step_name='republish', allow_textarea_fallback=True, min_textarea_len=100)
    page.evaluate("typeof cleanupOGResiduals === 'function' ? cleanupOGResiduals() : null")
    page.evaluate("typeof tinymce !== 'undefined' && tinymce.activeEditor ? (tinymce.activeEditor.save(), 'ok') : 'no-tinymce'")
    click_complete_button(page)
    time.sleep(2)

    for _ in range(10):
        try:
            dlg = page.evaluate("document.querySelector('[role=dialog]') ? 'yes' : 'no'")
        except Exception:
            dlg = 'yes'
            break
        if dlg == 'yes':
            break
        time.sleep(1)

    if private:
        try:
            page.evaluate("""(() => {
                const r = document.querySelector('input[type=radio][value="0"]');
                if (r) { r.click(); r.checked = true; r.dispatchEvent(new Event('change', {bubbles:true})); return r.checked === true; }
                return false;
            })()""")
            time.sleep(0.5)
            page.evaluate("""(() => {
                const btns = document.querySelectorAll('button');
                for (const b of btns) { if (b.textContent.includes('비공개 저장')) { b.click(); return true; } }
                return false;
            })()""")
        except Exception:
            return True

        for _ in range(20):
            try:
                current_url = page.url
                if "/manage/posts" in current_url:
                    return True
                dlg_gone = page.evaluate("document.querySelector('[role=dialog]') ? 'open' : 'closed'")
                if dlg_gone == 'closed':
                    return True
            except Exception:
                return True
            time.sleep(1)
        return False
    else:
        try:
            page.evaluate("""(() => {
                const r = document.querySelector('input[type=radio][value="20"]');
                if (r) { r.click(); r.checked = true; r.dispatchEvent(new Event('change', {bubbles:true})); return r.checked === true; }
                return false;
            })()""")
            time.sleep(0.5)
            page.evaluate("""(() => {
                const btns = document.querySelectorAll('button');
                for (const b of btns) { if (b.textContent.includes('공개 발행')) { b.click(); return true; } }
                return false;
            })()""")
        except Exception:
            return True

        for _ in range(20):
            try:
                current_url = page.url
                if "/manage/posts" in current_url:
                    return True
            except Exception:
                return True
            time.sleep(1)
        return True

def inspect_gap(page, post_url):
    with owned_page(page.context, CDP_PORT) as probe:
        probe.goto(post_url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(2)
        return probe.evaluate("""() => {
            const fig = document.querySelector('figure[data-ke-type="opengraph"]');
            const next = fig?.nextElementSibling;
            const next2 = next?.nextElementSibling;
            return {
                nextOuter: next?.outerHTML || null,
                next2Outer: next2?.outerHTML || null,
                gapPersists: !!(next && next.tagName === 'P' && ((next.innerHTML || '').trim() === '&nbsp;' || (next.textContent || '').replace(/[\u00a0\u200b\s]/g, '') === ''))
            };
        }""")

from playwright.sync_api import sync_playwright, TimeoutError as PwTimeout
import fcntl, atexit, signal

# ── Publish lock ──────────────────────────────────────────────────────────
# Prevents concurrent publish jobs on the same blog/CDP browser from
# interfering with each other (e.g. closing the other run's editor page).

class PublishLock:
    def __init__(self):
        self._fd = None
        self._path = None
        enabled = os.environ.get('TISTORY_PUBLISH_LOCK', '1') == '1'
        if not enabled:
            return
        key = BLOG if BLOG else f"cdp-{CDP_PORT}"
        key = re.sub(r'[^a-zA-Z0-9._-]', '_', key)
        self._path = f"/tmp/tistory-publish-{key}.lock"

    def acquire(self):
        if not self._path:
            log("Publish lock: disabled (TISTORY_PUBLISH_LOCK=0)")
            return
        timeout = int(os.environ.get('TISTORY_PUBLISH_LOCK_TIMEOUT_SECONDS', '1200'))
        mode = os.environ.get('TISTORY_PUBLISH_LOCK_MODE', 'wait')
        log(f"Publish lock: waiting ({self._path}, mode={mode}, timeout={timeout}s)")
        self._fd = open(self._path, 'w')
        if mode == 'fail':
            try:
                fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (IOError, OSError):
                self._fd.close()
                self._fd = None
                fail("publish/lock-busy: another publish job holds the lock")
        else:
            deadline = time.time() + timeout
            while True:
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except (IOError, OSError):
                    if time.time() >= deadline:
                        self._fd.close()
                        self._fd = None
                        fail(f"publish/lock-timeout: waited {timeout}s for {self._path}")
                    time.sleep(1)
        log(f"Publish lock: acquired ({self._path})")

    def release(self):
        if self._fd:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
                self._fd.close()
                log(f"Publish lock: released ({self._path})")
            except Exception as e:
                log(f"Publish lock: release error: {e}")
            self._fd = None

publish_lock = PublishLock()
atexit.register(publish_lock.release)

# ── TargetClosedError classification ──────────────────────────────────────
def _is_target_closed(exc):
    msg = str(exc)
    name = type(exc).__name__
    return (name == 'TargetClosedError'
            or 'Target page, context or browser has been closed' in msg
            or 'Target closed' in msg)

def report_publish_exception(error):
    if globals().get('mk_images') and mk_images.enabled:
        fail(error)
    if _is_target_closed(error):
        print(json.dumps({
            "success": False,
            "error": "publish/target-closed",
            "detail": str(error),
            "hint": "Concurrent publish job may have closed the page, or the browser was shut down externally.",
        }), flush=True)
        sys.exit(1)

@contextmanager
def report_failure_before_cleanup():
    try:
        yield
    except (Exception, KeyboardInterrupt) as error:
        # Explicit fail() calls already write evidence before raising SystemExit.
        report_publish_exception(error)
        raise

_orig_excepthook = sys.excepthook
def _classify_excepthook(etype, evalue, etb):
    publish_lock.release()
    report_publish_exception(evalue)
    _orig_excepthook(etype, evalue, etb)
sys.excepthook = _classify_excepthook

start = time.time()
last_dialog_message = None
daum_inline_delivery = None
body_html = open(BODY_FILE, 'r', encoding='utf-8').read()
draft_og_gate = None
public_og_gate = None
public_image_gate = None

from mk_article_image_publisher import MKArticleImages, bounded_diagnostic
mk_images = None
try:
    mk_images = MKArticleImages(
        enabled=sys.argv[15] == 'true', template=TEMPLATE, private=PRIVATE,
        body=BODY_FILE, current=sys.argv[16], run_dir=sys.argv[17],
        validator=sys.argv[18], interpreter=sys.argv[19], sources=sys.argv[20],
        evidence_dir=sys.argv[21], selector=sys.argv[22], banner=BANNER,
        banner_alt=BANNER_ALT, legacy_images=os.environ.get('TISTORY_INLINE_IMAGE_FILES', ''))
except Exception as error:
    fail('mk-images/draft-preflight-failed: ' + bounded_diagnostic(error))

if should_run_og_gate():
    log("Preflight: OG URL/title validation")
    draft_og_gate = run_og_gate('draft')
    log(f"  - OG draft gate OK ({draft_og_gate.get('count', 0)} cards)")

def handle_dialog(dialog):
    global last_dialog_message
    if daum_inline_delivery is not None:
        observe_daum_inline_dialog(dialog, daum_inline_delivery)
        return
    try:
        if not opening_editor:
            last_dialog_message = {"type": dialog.type, "message": dialog.message}
            log(f"  - browser dialog: {last_dialog_message}")
        msg = (dialog.message or '').strip()
        if dialog.type == 'confirm' and '이어서 작성하시겠습니까?' in msg:
            dialog.dismiss()
            log("  - browser dialog action: dismiss draft recovery")
        else:
            dialog.accept()
            log("  - browser dialog action: accept")
    except Exception:
        log("  ⚠️ dialog handler failed")


@contextmanager
def publisher_deadline(seconds):
    # The synchronous driver start/stop, new_page and CDP session APIs have
    # no timeout option. This script runs on the POSIX main thread.
    expired = False

    def interrupt(signum, frame):
        nonlocal expired
        expired = True
        raise TimeoutError()

    previous = signal.signal(signal.SIGALRM, interrupt)
    try:
        signal.alarm(seconds)
        yield
        if expired:
            raise TimeoutError()
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def disconnect_publisher(driver):
    # Exiting sync_playwright stops our driver transport. Never close Chrome
    # or a shared context. ExitStack consumes the callback even on failure.
    try:
        with publisher_deadline(5):
            driver.close()
        return True
    except Exception:
        log('publish/cdp-disconnect-failed')
        return False


def open_publisher_tab(driver, tabs, recovering=False):
    log('Preflight: Playwright CDP reattach after login' if recovering else 'Preflight: Playwright CDP attach')
    try:
        with publisher_deadline(15):
            p = driver.enter_context(sync_playwright())
        browser = connect_preflight(p.chromium, int(CDP_PORT), CDP_CONNECT_TIMEOUT_MS, log,
                                    playwright_timeout_error=PwTimeout)
    except Exception:
        fail('publish/cdp-attach-failed')

    ownership = OwnedTabStatus()
    try:
        with publisher_deadline(15):
            ctx0 = browser.contexts[0] if browser.contexts else browser.new_context()
            page = tabs.enter_context(owned_page(ctx0, CDP_PORT, ownership=ownership))
            if recovering and not ownership.captured:
                fail('publish/recovered-editor-unconfirmed')
            page.on('dialog', handle_dialog)
        return page, ownership
    except Exception:
        fail('publish/recovered-editor-unconfirmed' if recovering else 'publish/editor-open-failed')


def assert_clean_editor(page):
    # 에디터 초기화 검증
    stale_state = page.evaluate("""() => ({
        title: !!(document.getElementById('post-title-inp')?.textContent || '').trim(),
        bodyLength: typeof tinymce !== 'undefined' && tinymce.activeEditor ? tinymce.activeEditor.getContent().length : -1,
        ogCount: typeof tinymce !== 'undefined' && tinymce.activeEditor ? tinymce.activeEditor.getBody().querySelectorAll('figure[data-ke-type=\"opengraph\"], [data-og-placeholder]').length : -1,
        imageCount: typeof tinymce !== 'undefined' && tinymce.activeEditor ? tinymce.activeEditor.getBody().querySelectorAll('figure[data-ke-type=\"image\"]').length : -1
    })""")
    if stale_state.get('title') or (stale_state.get('bodyLength', 0) > 20) or (stale_state.get('ogCount', 0) > 0) or (stale_state.get('imageCount', 0) > 0):
        fail("editor not clean at start")


def prove_recovered_editor(page):
    canonical = canonical_editor_host(BLOG, os.environ.get('TISTORY_EDITOR_HOST_PAIR', ''))
    try:
        with publisher_deadline(110):
            resp = page.goto(NEWPOST_URL, wait_until='domcontentloaded', timeout=30000)
            if not recovered_editor_matches(page, resp, BLOG, canonical):
                raise RuntimeError
            title = page.locator('#post-title-inp')
            title.wait_for(state='visible', timeout=25000)
            if not recovered_editor_matches(page, resp, BLOG, canonical):
                raise RuntimeError
            if not wait_tinymce(page, fail_on_error=True):
                raise RuntimeError
            assert_clean_editor(page)
            if not (recovered_editor_matches(page, resp, BLOG, canonical) and title.is_visible()
                    and matches_editor_navigation(resp, page.url, BLOG, canonical)):
                raise RuntimeError
    except Exception:
        fail('publish/recovered-editor-unconfirmed')


publish_lock.acquire()
if mk_images.enabled:
    mk_images.check_binding()

opening_editor = True
with ExitStack() as cleanup, report_failure_before_cleanup():
    # Close each tab before its driver, after any failure evidence is written.
    # Both stacks are empty after the handoff and own only fresh resources on return.
    driver = ExitStack()
    cleanup.callback(disconnect_publisher, driver)
    tabs = cleanup.enter_context(ExitStack())
    log("Step 1: 새 글 페이지 열기")
    page, ownership = open_publisher_tab(driver, tabs)
    try:
        page.goto(NEWPOST_URL, wait_until='domcontentloaded', timeout=30000)
        login_redirect = any(x in page.url for x in (
            'auth/login', 'accounts.kakao.com', 'logins.daum.net', 'kauth.kakao.com'))
    except Exception:
        fail('publish/editor-open-failed')

    if login_redirect:
        log('  - login redirect detected')
        try:
            tabs.close()
        except Exception:
            fail('publish/login-tab-cleanup-unconfirmed')
        if not ownership.closed:
            fail('publish/login-tab-cleanup-unconfirmed')
        if not disconnect_publisher(driver):
            fail('publish/cdp-disconnect-failed')
        del page, ownership
        login_outcome, login_detail = run_login_recovery()
        log(f"  - login recovery attempted: outcome={login_outcome}, detail={login_detail}")
        if login_outcome not in ('verified', 'editor-unconfirmed'):
            fail('publish/login-recovery-failed')
        page, ownership = open_publisher_tab(driver, tabs, recovering=True)
        prove_recovered_editor(page)
    else:
        if not wait_tinymce(page, fail_on_error=True):
            fail("tinymce not ready after 40s")
        assert_clean_editor(page)
    ctx0 = page.context
    opening_editor = False
    log("Step 1: 완료")

    # ── Helper JS 주입 (addScriptTag — CSP 우회) ──
    log("Injecting helper JS...")
    page.add_script_tag(path=HELPER_JS)
    time.sleep(1)
    if not page.evaluate("typeof insertContent === 'function'"):
        fail("helper JS injection failed")

    # ── Step 2: 카테고리 & 제목 ──
    log("Step 2: 카테고리 & 제목")
    page.evaluate("document.getElementById('category-btn').click()")
    time.sleep(0.5)
    cat_result = page.evaluate(f"""(() => {{
        const rawName = {json.dumps(CATEGORY)};
        const target = rawName.trim();
        const targetLeaf = target.split('/').pop().trim();
        const opts = document.querySelectorAll('[role=option]');
        for (const o of opts) {{
            const t = o.textContent.trim();
            const leaf = t.replace(/^-\\s*/, '').trim();
            if (
                t === target ||
                leaf === target ||
                t.includes(target) ||
                leaf.includes(target) ||
                leaf === targetLeaf ||
                leaf.includes(targetLeaf)
            ) {{
                o.click();
                return 'ok: ' + t;
            }}
        }}
        return 'not found: ' + Array.from(opts).map(o => o.textContent.trim()).join('|');
    }})()""")
    if not cat_result.startswith("ok"):
        fail(f"category select failed: {cat_result}")

    final_title = normalize_title_spacing(TITLE if not RUN_TOKEN else f"{TITLE} [{RUN_TOKEN}]")
    page.evaluate(f"""(() => {{
        const t = document.getElementById('post-title-inp');
        if (!t) return 'no el';
        t.textContent = {json.dumps(final_title)};
        t.dispatchEvent(new Event('input', {{bubbles:true}}));
        return 'ok';
    }})()""")
    log(f"Step 2: 완료 (title={final_title})")

    # ── Step 3: 본문 삽입 ──
    log("Step 3: 본문 삽입")
    if not ensure_tinymce_ready(page, timeout_s=20, step_name='step3'):
        fail('tinymce unavailable before content insert')
    page.evaluate("""(html) => {
        if (typeof tinymce === 'undefined' || !tinymce.activeEditor) return 'no-tinymce';
        tinymce.activeEditor.setContent(html);
        tinymce.activeEditor.setDirty(true);
        tinymce.activeEditor.save();
        return 'ok';
    }""", body_html)

    content_len = page.evaluate("typeof tinymce !== 'undefined' && tinymce.activeEditor ? tinymce.activeEditor.getContent().length : -1")
    log(f"  - content length: {content_len}")
    if content_len < 100:
        fail(f"body too short ({content_len})")
    log("Step 3: 완료")

    # ── Step 3.5: inline 이미지 업로드 + marker 이동 ──
    image_files = []
    image_files_env = os.environ.get('TISTORY_INLINE_IMAGE_FILES', '').strip()
    inline_image_caption = os.environ.get('TISTORY_INLINE_IMAGE_CAPTION', '').strip()
    if mk_images.enabled:
        mk_images.upload_articles(page, upload_editor_image)
    elif TEMPLATE == 'daum-trends' and image_files_env:
        image_files = [p for p in image_files_env.split(':') if p]
        if not image_files:
            fail('daum-inline/empty-file-list slot=1')
        upload_daum_inline_images(page, image_files, inline_image_caption)
        log("Step 3.5: 완료")
    elif image_files_env:
        log("Step 3.5: inline 이미지 업로드")
        image_files = [p for p in image_files_env.split(':') if p]
        marker_names = [f'trend-image-{i+1}' for i in range(len(image_files))]
        try:
            page.evaluate("typeof uploadInlineImages === 'function' && typeof moveImagesToMarkers === 'function'")
            mapping = []
            for idx, img_path in enumerate(image_files):
                upload_editor_image(page, img_path, f'inline image {idx+1}/{len(image_files)}')
                time.sleep(4)
                debug_blocks = page.evaluate("typeof debugImageBlocks === 'function' ? debugImageBlocks() : []")
                log(f"  - inline image {idx+1}/{len(image_files)} blocks: {debug_blocks}")
                item = {"marker": marker_names[idx], "filename": os.path.basename(img_path)}
                if inline_image_caption:
                    item["caption"] = inline_image_caption
                mapping.append(item)
            moved = page.evaluate("(mapping) => moveImagesToMarkers(mapping)", mapping)
            log(f"  - inline image mapping results: {moved}")
            comic_display_width = int(os.environ.get('DAUM_TRENDS_COMIC_DISPLAY_WIDTH', '680'))
            comic_presentation = page.evaluate(
                """
                ({width}) => {
                  const editor = tinymce?.activeEditor;
                  if (!editor || !editor.getBody) return {success:false, error:'tinymce unavailable'};
                  const body = editor.getBody();
                  const figures = Array.from(body.querySelectorAll('figure[data-ke-type="image"]'));
                  const changed = [];
                  for (const figure of figures) {
                    const img = figure.querySelector('img');
                    const filename = img?.getAttribute('data-filename') || '';
                    if (!/^00-comic\.(jpe?g|png|webp)$/i.test(filename)) continue;
                    figure.setAttribute('data-ke-style', 'alignLeft');
                    figure.classList?.remove('alignCenter', 'alignRight');
                    figure.classList?.add('alignLeft');
                    figure.style.textAlign = 'left';
                    figure.style.width = `${width}px`;
                    figure.style.maxWidth = '100%';
                    if (img) {
                      img.setAttribute('width', String(width));
                      img.style.width = `${width}px`;
                      img.style.maxWidth = '100%';
                      img.style.height = 'auto';
                    }
                    changed.push({filename, width});
                  }
                  editor.setDirty(true);
                  editor.fire('change');
                  editor.save();
                  const cm = document.querySelector('.CodeMirror');
                  if (cm && cm.CodeMirror) cm.CodeMirror.setValue(editor.getContent());
                  document.querySelectorAll('textarea').forEach(t => { if (t.value.length > 100) t.value = editor.getContent(); });
                  return {success:true, changed};
                }
                """,
                {"width": comic_display_width},
            )
            log(f"  - Daum comic presentation result: {comic_presentation}")
            image_debug = page.evaluate("() => ({ markers: Array.from(tinymce.activeEditor.getBody().querySelectorAll('[data-image-marker]')).length, figures: Array.from(tinymce.activeEditor.getBody().querySelectorAll('figure[data-ke-type=\"image\"]')).length, contentLength: tinymce.activeEditor.getContent().length })")
            log(f"  - inline image editor state: {image_debug}")
            marker_figures = page.evaluate("(filenames) => typeof collectUploadedImageFiguresByFilename === 'function' ? collectUploadedImageFiguresByFilename(filenames) : []", [os.path.basename(p) for p in image_files])
            log(f"  - inline image collected figures: {marker_figures}")
            missing = [item for item in marker_figures if not item.get('found')]
            if missing and page.evaluate("typeof rebuildContentWithImageFigures === 'function'"):
                rebuild_payload = []
                for idx, item in enumerate(marker_figures):
                    rebuild_payload.append({
                        'marker': marker_names[idx],
                        'outerHTML': item.get('outerHTML'),
                        'caption': inline_image_caption,
                    })
                rebuilt = page.evaluate("(payload) => rebuildContentWithImageFigures(payload)", rebuild_payload)
                log(f"  - inline image rebuild result: {rebuilt}")
                image_debug = page.evaluate("() => ({ markers: Array.from(tinymce.activeEditor.getBody().querySelectorAll('[data-image-marker]')).length, figures: Array.from(tinymce.activeEditor.getBody().querySelectorAll('figure[data-ke-type=\"image\"]')).length, contentLength: tinymce.activeEditor.getContent().length })")
                log(f"  - inline image editor state after rebuild: {image_debug}")
            if inline_image_caption:
                caption_debug = page.evaluate(
                    """
                    (caption) => {
                      const editor = tinymce?.activeEditor;
                      if (!editor || !editor.getBody) return {caption, matchingCaptions: 0, totalCaptions: 0};
                      const captions = Array.from(editor.getBody().querySelectorAll('figure[data-ke-type="image"] figcaption'));
                      return {
                        caption,
                        matchingCaptions: captions.filter((node) => node.textContent.trim() === caption).length,
                        totalCaptions: captions.length,
                      };
                    }
                    """,
                    inline_image_caption,
                )
                log(f"  - inline image caption state: {caption_debug}")
                if caption_debug.get('matchingCaptions', 0) < len(image_files):
                    fail(f"inline image caption count mismatch: expected {len(image_files)}, got {caption_debug.get('matchingCaptions', 0)}")
            log(f"  - inline image editor state: {image_debug}")
            try:
                collected = page.evaluate("typeof collectImageFiguresByFilename === 'function' ? collectImageFiguresByFilename() : []")
                log(f"  - inline image collected figures: {collected}")
            except Exception as e:
                log(f"  ⚠️ inline image collect failed: {e}")
            if image_debug.get('figures', 0) < len(image_files):
                fail(f"inline image figure count mismatch: expected {len(image_files)}, got {image_debug.get('figures', 0)}")
            log("Step 3.5: 완료")
        except Exception as e:
            import traceback
            log(f"  ⚠️ inline image exception repr: {repr(e)}")
            log(traceback.format_exc())
            fail(f"inline image upload failed: {e}")
    else:
        log("Step 3.5: inline 이미지 생략")

    # ── Step 4: 배너 업로드 ──
    if mk_images.enabled:
        mk_images.upload_banner(page, upload_editor_image)
    elif BANNER:
        log("Step 4: 배너 업로드")
        # visible한 첨부 버튼 찾기 — aria-label="첨부" 중 visible인 것
        uploaded = False
        try:
            before_banner_image_count = page.evaluate("() => typeof tinymce !== 'undefined' && tinymce.activeEditor ? tinymce.activeEditor.getBody().querySelectorAll('img').length : 0")
            upload_editor_image(page, BANNER, 'banner')
            time.sleep(4)
            uploaded = True
            log("  - 배너 파일 전송 완료")
        except Exception as e:
            log(f"  ⚠️ 배너 업로드 실패: {e}")

        if uploaded and BANNER_ALT:
            try:
                alt_result = page.evaluate(
                    "({alt, filename, previousCount}) => typeof setImageAltForUploadedImage === 'function' ? setImageAltForUploadedImage(alt, filename, previousCount) : {success: false, error: 'setImageAltForUploadedImage unavailable'}",
                    {"alt": BANNER_ALT, "filename": os.path.basename(BANNER), "previousCount": before_banner_image_count},
                )
                log(f"  - 배너 alt 설정: {alt_result}")
            except Exception as e:
                log(f"  ⚠️ 배너 alt 설정 실패 (발행은 계속): {e}")

        if not uploaded:
            log("  ⚠️ 배너 업로드 실패 — 발행은 계속 진행")
        log(f"Step 4: {'완료' if uploaded else '⚠️ 미완료 (발행은 계속)'}")
    else:
        log("Step 4: 배너 생략")

    # ── Step 5: OG 카드 ──
    log("Step 5: OG 카드")
    # placeholder별 Daum 다음 기사 폴백 후보까지 함께 수집한다. 구버전 helper가
    # entries 함수를 못 주면 후보 없는 기존 동작으로 fail-closed 축소된다.
    og_entries = normalize_og_entries(page.evaluate(
        "(daum) => typeof getOGPlaceholderEntries === 'function'"
        " ? getOGPlaceholderEntries(daum)"
        " : (typeof getOGPlaceholders === 'function' ? getOGPlaceholders() : [])",
        TEMPLATE == 'daum-trends',
    ))
    log(f"  - OG URLs: {len(og_entries)}")
    # plain-link 폴백은 daum-trends가 명시적으로 켤 때만, 그리고 strict custom
    # OG validator(should_run_og_gate)가 꺼진 경우에만 허용한다.
    og_render_summary = render_og_cards(page, og_entries, 'step5', allow_plain_link_fallback=(TEMPLATE == 'daum-trends' and not should_run_og_gate()))
    log("Step 5: 완료")

    # ── Step 6: 대표이미지 ──
    if mk_images.enabled:
        mk_images.phase = 'representative'
        log("Step 6: 관찰한 MK 배너 src로 대표이미지 선택")
        select_mk_banner_representative(
            page, mk_images.banner_src, os.environ.get('TISTORY_SKIP_REPRESENT_IMAGE', ''),
        )
        log("Step 6: 배너 선택 helper 성공 (플랫폼 대표 상태 검증 아님)")
    elif os.environ.get('TISTORY_SKIP_REPRESENT_IMAGE', '').lower() in ('1', 'true', 'yes'):
        log("Step 6: 대표이미지 생략")
    else:
        log("Step 6: 대표이미지")
        try:
            represent_target = resolve_represent_image_target(TEMPLATE, [os.path.basename(p) for p in image_files])
        except ValueError as e:
            fail(f"representative image target unresolved (template={TEMPLATE}): {e}")
        if represent_target:
            represent_result = page.evaluate(
                "(target) => typeof setRepresentImageFromEditor === 'function' ? setRepresentImageFromEditor({targetFilename: target}) : {success: false, error: 'setRepresentImageFromEditor unavailable'}",
                represent_target,
            )
            log(f"  - 대표이미지 대상 {represent_target} 결과: {json.dumps(represent_result, ensure_ascii=False)}")
            if not (isinstance(represent_result, dict) and represent_result.get('success')):
                fail(f"representative image selection failed (target={represent_target}): {json.dumps(represent_result, ensure_ascii=False)}")
        else:
            page.evaluate("typeof setRepresentImageFromEditor === 'function' && setRepresentImageFromEditor()")
        time.sleep(1)
        log("Step 6: 완료")

    # ── Step 7: 태그 ──
    if mk_images.enabled:
        mk_images.phase = 'tags'
    if TAGS_STR:
        log("Step 7: 태그")
        tags = list(dict.fromkeys(t.strip() for t in TAGS_STR.split(',') if t.strip()))
        try:
            if page.is_closed():
                fail('page closed before tag step')
        except Exception:
            fail('page unavailable before tag step')

        try:
            live_state = debug_newpost_state(page)
            log(f"  - pre-tag state: {live_state}")
        except Exception as e:
            log(f"  ⚠️ pre-tag debug skipped: {e}")

        try:
            page.add_script_tag(path=HELPER_JS)
            time.sleep(0.3)
        except Exception as e:
            log(f"  ⚠️ helper reinject skipped: {e}")

        tag_input = page.locator('#tagText').first
        tag_input.wait_for(state='attached', timeout=5000)
        for tag in tags:
            enter_tag(page, tag_input, tag)
            time.sleep(0.35)

        chip_count = page.evaluate("document.querySelectorAll('.editor_tag .txt_tag').length")
        log(f"  - tag chips registered: {chip_count}/{len(tags)}")
        if chip_count < len(tags):
            registered_tags = page.evaluate("""() =>
                Array.from(document.querySelectorAll('.editor_tag .txt_tag'))
                    .map(el => (el.textContent || '').replace(/\\s*삭제\\s*$/, '').trim())
                    .filter(Boolean)
            """)
            missing_tags = [tag for tag in tags if tag not in registered_tags]
            if missing_tags:
                fallback_result = page.evaluate(
                    "(tags) => typeof setTags === 'function' ? setTags(tags) : {success:false,error:'setTags unavailable'}",
                    missing_tags,
                )
                log(f"  - tag helper fallback result: {fallback_result}")
                time.sleep(0.5)
                chip_count = page.evaluate("document.querySelectorAll('.editor_tag .txt_tag').length")
                log(f"  - tag chips after fallback: {chip_count}/{len(tags)}")
        if chip_count < len(tags):
            fail(f'tag registration incomplete: {chip_count}/{len(tags)}')
        log("Step 7: 완료")
    else:
        log("Step 7: 태그 생략")

    if mk_images.enabled:
        mk_images.phase = 'publish'
    page.evaluate("typeof tinymce !== 'undefined' && tinymce.activeEditor ? (tinymce.activeEditor.save(), 'ok') : 'no-tinymce'")
    time.sleep(1)
    current_url = page.url
    if "/manage/posts" in current_url:
        if mk_images.enabled:
            fail('MK editor navigated before validation; no draft rebuild fallback')
        log(f"  ⚠️ unexpected navigation before publish: {current_url}")
        page.goto(NEWPOST_URL, wait_until="domcontentloaded", timeout=30000)
        if not wait_tinymce(page, timeout_s=40):
            fail('tinymce not ready after unexpected navigation recovery')
        page.evaluate(f"""(html) => {{
            tinymce.activeEditor.setContent(html);
            tinymce.activeEditor.setDirty(true);
            tinymce.activeEditor.save();
        }}""", body_html)
        time.sleep(1)
        # 복구 경로도 Step 5와 동일한 candidate-aware render_og_cards 헬퍼와
        # 같은 per-placeholder 후보, 같은 plain-link 폴백 게이트를 사용한다
        # (드리프트 금지). 최신 summary가 최종 결과 JSON에 반영되도록 덮어쓴다.
        # goto로 helper JS가 사라졌을 수 있으므로 헬퍼가 재주입을 보장한다.
        og_render_summary = render_og_cards(page, og_entries, 'recovery', allow_plain_link_fallback=(TEMPLATE == 'daum-trends' and not should_run_og_gate()))

    log("Step 7.5: 중복 제목 preflight")
    assert_no_duplicate_title_before_publish(ctx0, final_title)

    before_posts = list_recent_posts(page, navigate=False)
    log(f"  - before posts count: {len(before_posts)}")

    # ── Step 8: 발행 ──
    log("Step 8: 발행")
    # 이전 단계의 draft recovery confirm 등은 publish 결과 판정에 섞지 않는다.
    # 이후 publish 중 새로 발생한 alert/confirm은 handle_dialog가 다시 기록한다.
    last_dialog_message = None
    warning = None
    post_info = None
    gap_check = None
    # 발행 직전 OG 뒤 빈 문단 정리 1회 더 수행 (티스토리 직렬화 과정에서 재삽입되는 케이스 대응)
    step8_has_tinymce = wait_tinymce(page, timeout_s=20)
    if not step8_has_tinymce:
        state = get_editor_state(page)
        log(f"  ⚠️ step8: tinymce unavailable, state={state}")
    if step8_has_tinymce:
        final_cleanup = page.evaluate("typeof cleanupOGResiduals === 'function' ? cleanupOGResiduals() : null")
        log(f"  - final cleanup before publish: {final_cleanup}")
        # 발행 직전 save 재실행 (빈 본문 방지)
        save_state = page.evaluate("typeof tinymce !== 'undefined' && tinymce.activeEditor ? (tinymce.activeEditor.save(), 'ok') : 'no-tinymce'")
        log(f"  - pre-publish save state: {save_state}")
    else:
        log("  - step8 fallback: skip TinyMCE cleanup/save and rely on synced textarea")
    ta_len = page.evaluate("document.getElementById('editor-tistory') ? document.getElementById('editor-tistory').value.length : -1")
    log(f"  - textarea sync check: {ta_len}")
    if ta_len < 100:
        fail(f"textarea too short before publish ({ta_len})")

    if mk_images.enabled:
        mk_images.editor_gate(page)
        mk_images.phase = 'publish'

    try:
        pre_complete_state = debug_newpost_state(page)
        log(f"  - pre-complete state: {pre_complete_state}")
    except Exception as e:
        log(f"  ⚠️ pre-complete debug skipped: {e}")

    # 완료 버튼 — Tistory can leave it attached but not "stable" for Playwright.
    click_complete_button(page)
    time.sleep(2)
    try:
        post_complete_state = debug_newpost_state(page)
        log(f"  - post-complete state: {post_complete_state}")
    except Exception as e:
        log(f"  ⚠️ post-complete debug skipped: {e}")

    # 다이얼로그 대기
    for i in range(10):
        try:
            dlg = page.evaluate("document.querySelector('[role=dialog]') ? 'yes' : 'no'")
        except Exception as e:
            log(f"  - dialog wait interrupted: {e}")
            dlg = 'closed'
            break
        if dlg == 'yes':
            break
        time.sleep(1)
    if dlg != 'yes' and not PRIVATE:
        fail("publish dialog not found after 10s")

    dialog_state_before_submit = get_dialog_state(page)
    log(f"  - publish dialog state: {dialog_state_before_submit}")

    # 공개 선택 후 다이얼로그가 '공개 발행' 상태로 바뀔 때까지 먼저 대기
    if not PRIVATE:
        promoted = False
        for _ in range(10):
            preview_state = get_dialog_state(page)
            dialog_buttons = preview_state.get('dialogButtons') or []
            radios = preview_state.get('radios') or []
            if any(((b.get('text') if isinstance(b, dict) else b) == '공개 발행') for b in dialog_buttons) and any(r.get('value') == '20' and r.get('checked') for r in radios):
                promoted = True
                break
            page.evaluate("""(() => {
                const dialog = document.querySelector('[role="dialog"]') || document;
                const radio = dialog.querySelector('input[type="radio"][value="20"]');
                if (radio) {
                    radio.click();
                    radio.checked = true;
                    radio.dispatchEvent(new Event('click', {bubbles:true}));
                    radio.dispatchEvent(new Event('input', {bubbles:true}));
                    radio.dispatchEvent(new Event('change', {bubbles:true}));
                }
                const publicLabel = Array.from(dialog.querySelectorAll('label, .item_radio, button, div')).find(el => {
                    const t = (el.textContent || '').trim();
                    return t === '공개' || (t.startsWith('공개') && !t.includes('보호') && !t.includes('비공개') && !t.includes('공개 발행'));
                });
                if (publicLabel) {
                    try { publicLabel.click(); } catch (e) {}
                }
            })()""")
            time.sleep(0.5)
        log(f"  - public mode promoted: {promoted}, state={get_dialog_state(page)}")
        if not promoted:
            fail(f"public mode not activated in dialog: {get_dialog_state(page)}")
        page.evaluate("""(() => {
            const dialog = document.querySelector('[role="dialog"]') || document;
            const clickByText = (scope, texts) => {
                const nodes = Array.from(scope.querySelectorAll('button, label, .btn_date, .mce-btn-type1, .item_radio, .txt_date, .txt_public'));
                for (const node of nodes) {
                    const t = (node.textContent || '').trim();
                    if (texts.includes(t)) {
                        try { node.click(); return t; } catch (e) {}
                    }
                }
                return null;
            };
            const publicRadio = dialog.querySelector('input[type="radio"][value="20"]');
            if (publicRadio) {
                publicRadio.checked = true;
                publicRadio.dispatchEvent(new Event('input', {bubbles:true}));
                publicRadio.dispatchEvent(new Event('change', {bubbles:true}));
            }
            clickByText(dialog, ['공개']);
            clickByText(dialog, ['현재']);
        })()""")
        time.sleep(0.8)
        log(f"  - public mode normalized state: {get_dialog_state(page)}")

    if mk_images.enabled:
        # Fresh editor gate after dialog preparation, directly before submit.
        mk_images.before_submit(page)
    if PRIVATE:
        page.evaluate("""(() => {
            const dialog = document.querySelector('[role="dialog"]') || document;
            const radio = dialog.querySelector('input[type="radio"][value="0"]');
            if (radio) {
                radio.click();
                radio.checked = true;
                radio.dispatchEvent(new Event('change', {bubbles:true}));
            }
        })()""")
        result = click_publish_submit_button(page, private=True)
    else:
        result = page.evaluate("""(() => {
            const dialog = document.querySelector('[role="dialog"]') || document;
            const afterRadios = Array.from(dialog.querySelectorAll('input[type="radio"]')).map(r => ({value: r.value, checked: !!r.checked}));
            const btns = Array.from(dialog.querySelectorAll('button'));
            const btn = btns.find(b => {
                const t = (b.textContent || '').trim();
                return t.includes('공개 발행') || t == '발행' || t.includes('발행하기') || t == 'Publish';
            });
            if (!btn) return {clicked: false, text: null, radios: afterRadios};
            try { btn.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
            try { btn.focus(); } catch (e) {}
            return {
                clicked: false,
                readyForNativeClick: true,
                text: (btn.textContent || '').trim(),
                radios: afterRadios,
                disabled: !!btn.disabled,
                ariaDisabled: btn.getAttribute('aria-disabled'),
                className: btn.className || '',
            };
        })()""")
        if result.get('readyForNativeClick'):
            click_result = click_publish_submit_button(page, private=False)
            result.update(click_result)
    log(f"  - submit click result: {result}")
    if not result.get('clicked'):
        fail(f"publish submit button not found: {get_dialog_state(page)}")

    # 완료 대기 — 공개: manage/posts 또는 entry 이동 / 비공개: 다이얼로그 닫힘
    time.sleep(3)
    try:
        log(f"  - post-submit immediate state: {get_dialog_state(page)}")
    except Exception as e:
        log(f"  - post-submit immediate state skipped: {e}")
    if last_dialog_message:
        log(f"  - browser dialog before publish wait: {last_dialog_message}")
    if PRIVATE:
        # 비공개 저장은 manage/posts 리다이렉트, 다이얼로그 닫힘, 페이지 교체/닫힘을 모두 성공 경로로 본다.
        private_saved = False
        dlg_gone = 'open'
        for i in range(15):
            try:
                current_url = page.url
                log(f"  - private wait[{i}] url={current_url}")
            except Exception as e:
                log(f"  - private wait[{i}] page unavailable: {e}")
                private_saved = True
                dlg_gone = 'page-closed'
                break
            if "/manage/posts" in current_url:
                private_saved = True
                dlg_gone = 'redirected'
                break
            try:
                dlg_gone = page.evaluate("document.querySelector('[role=dialog]') ? 'open' : 'closed'")
                log(f"  - private wait[{i}] dialog={dlg_gone}")
            except Exception as e:
                log(f"  - private wait[{i}] dialog check unavailable: {e}")
                private_saved = True
                dlg_gone = 'page-changed'
                break
            if dlg_gone == 'closed':
                private_saved = True
                break
            time.sleep(1)
        if not private_saved:
            try:
                final_private_state = get_dialog_state(page)
            except Exception as e:
                final_private_state = {"skipped": True, "error": str(e)}
            fail(f"private save did not complete, state={final_private_state} url={getattr(page, 'url', 'unavailable')}")
        log(f"  - 비공개 저장 완료 (다이얼로그: {dlg_gone}, url: {getattr(page, 'url', 'unavailable')})")
    else:
        published = False
        for i in range(15):
            current_url = page.url
            if "/manage/posts" in current_url or re.search(r'https://[^/]+/entry/[^/?#]+', current_url):
                published = True
                break
            try:
                load_state = page.evaluate("document.readyState")
            except Exception:
                load_state = 'unknown'
            log(f"  - publish wait[{i}] url={current_url} readyState={load_state}")
            time.sleep(2)
        if last_dialog_message:
            log(f"  - browser dialog during publish: {last_dialog_message}")
        if not published:
            log(f"  - publish wait final state: {get_dialog_state(page)}")
            recovered_post = confirm_public_publish(page, final_title, before_posts=before_posts, timeout_s=30)
            log(f"  - post-submit publish confirmation: {recovered_post}")
            if recovered_post:
                published = True
                post_info = recovered_post
                try:
                    page.goto(POSTS_URL, wait_until="domcontentloaded", timeout=30000)
                except Exception as e:
                    log(f"  ⚠️ post-submit recovery navigation skipped: {e}")
            else:
                if last_dialog_message:
                    fail(f"browser dialog during publish and no post found: {last_dialog_message['message']}")
                fail(f"publish did not navigate to post/manage page, state={get_dialog_state(page)} url={page.url}")

    elapsed = int((time.time() - start) * 1000)
    final_url = page.url
    log(f"Step 8: 완료 — {final_url}")

    # ── Step 9: 최신 글 확인 ──
    if BLOG:
        log("Step 9: 최신 글 확인")
        if PRIVATE and "/manage/posts" in page.url:
            try:
                posts = list_recent_posts(page, navigate=False)
                log(f"  - recent posts count: {len(posts)}")
                target = None
                hint = norm_title(final_title)
                for post in posts:
                    text = norm_title(post.get('text', ''))
                    if text == hint:
                        target = post
                        break
                if not target and posts:
                    target = posts[0]
                if target:
                    m = re.search(r'/([0-9]+)$', target.get('href', ''))
                    post_info = {
                        'id': m.group(1) if m else None,
                        'url': target.get('href'),
                        'text': target.get('text', ''),
                    }
            except Exception as e:
                log(f"  ⚠️ private latest-post lookup failed: {e}")
        if not post_info:
            post_info = find_latest_post(page, final_title, before_posts=before_posts, timeout_s=60)
        log(f"  - latest post info: {post_info}")
        if not post_info or not post_info.get('url') or not post_info.get('id'):
            fail('post publish confirmation failed: postUrl/postId not found')
        post_info['publicUrl'] = public_url_for(post_info.get('url'))
        if post_info.get('publicUrl') != post_info.get('url'):
            log(f"  - public post url: {post_info['publicUrl']}")

    if mk_images.enabled:
        if not post_info or not post_info.get('url') or not post_info.get('id'):
            fail('MK confirmed publication identity missing')
        mk_images.confirm_publication(post_info.get('publicUrl') or post_info['url'], post_info['id'])

    # ── Step 10: 발행 후 cleanup 재진입 ──
    if post_info and og_entries and not mk_images.enabled:
        log("Step 10: 발행 후 cleanup 재진입")
        edit_url = f"https://{BLOG}/manage/newpost/{post_info['id']}?type=post&returnURL=/manage/posts/"
        page.goto(edit_url, wait_until="domcontentloaded", timeout=30000)
        if not wait_tinymce(page, timeout_s=40):
            warning = "post_publish_edit_tinymce_timeout"
            log("  ⚠️ post-publish edit tinymce timeout")
        else:
            page.add_script_tag(path=HELPER_JS)
            time.sleep(1)
            second_cleanup = page.evaluate("typeof cleanupOGResiduals === 'function' ? cleanupOGResiduals() : null")
            log(f"  - post-publish cleanup result: {second_cleanup}")
            try:
                saved = republish_current_editor(page, PRIVATE)
                log(f"  - post-publish resave: {saved}")
                if not saved:
                    warning = "post_publish_resave_failed"
            except Exception as e:
                log(f"  ⚠️ post-publish resave raced with navigation: {e}")
                saved = False

        gap_url = post_info.get('publicUrl') or post_info['url']
        gap_check = inspect_gap(page, gap_url)
        log(f"  - gap check: {gap_check}")
        if gap_check and gap_check.get('gapPersists'):
            warning = "og_gap_persisted"

    # ── Step 11: 공개 페이지 재검증 ──
    if mk_images.enabled:
        def fetch_mk_public(post_url):
            req = urllib.request.Request(post_url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=15) as response:
                raw = response.read(10 * 1024 * 1024 + 1)
                if len(raw) > 10 * 1024 * 1024:
                    raise RuntimeError('public snapshot too large')
                return raw.decode(response.headers.get_content_charset() or 'utf-8', 'strict')
        try:
            public_image_gate = mk_images.public_gate(fetch_mk_public)
            if should_run_og_gate():
                public_og_gate = run_og_gate('public', mk_images.post_url)
        except Exception as error:
            fail('MK public image/OG validation failed; ' + bounded_diagnostic(error, 500)
                 + '; publication retained; no automatic retry')
    elif not PRIVATE and post_info and post_info.get('url'):
        log("Step 11: 공개 페이지 검증")
        import urllib.request
        post_url = post_info.get('publicUrl') or post_info['url']
        log(f"  - 검증 URL: {post_url}")
        try:
            req = urllib.request.Request(post_url, headers={'User-Agent':'Mozilla/5.0'})
            html = urllib.request.urlopen(req, timeout=10).read().decode('utf-8','ignore')
            m = re.search(r'<div[^>]+class="[^"]*tt_article[^"]*"[^>]*>(.*?)</div>', html, re.DOTALL)
            if not m:
                m = re.search(r'<article[^>]*>(.*?)</article>', html, re.DOTALL)
            text = re.sub('<[^>]+>', '', m.group(1) if m else '').strip() if m else ''
            vlen = len(text)
            log(f"  - 공개 페이지 본문 length: {vlen}")
            if vlen < 100:
                HARD_FAIL = "public_body_empty"
                log(f"  ❌ 본문 비어있음 ({vlen})")
            content_html = m.group(1) if m else html
            data_ke_image_count = len(re.findall(r'<figure[^>]+data-ke-type=.image.', content_html, re.IGNORECASE))
            figure_count = len(re.findall(r'<figure\b', content_html, re.IGNORECASE))
            img_count = len(re.findall(r'<img\b', content_html, re.IGNORECASE))
            expected_filenames = [os.path.basename(p) for p in image_files] if 'image_files' in locals() else []
            filename_hit_count = sum(1 for name in expected_filenames if name and name in html)
            image_count = max(data_ke_image_count, figure_count, img_count, filename_hit_count)
            log(f"  - 공개 페이지 이미지 count: effective={image_count}, data-ke={data_ke_image_count}, figure={figure_count}, img={img_count}, filenameHits={filename_hit_count}")
            if REQUIRE_PUBLIC_IMAGE_FIGURES > 0 and image_count < REQUIRE_PUBLIC_IMAGE_FIGURES:
                policy_error = f"public_image_count_{image_count}_lt_required_{REQUIRE_PUBLIC_IMAGE_FIGURES}"
                if ALLOW_MISSING_IMAGES:
                    warning = policy_error
                else:
                    HARD_FAIL = policy_error
            required_caption = os.environ.get('REQUIRE_PUBLIC_IMAGE_CAPTION', inline_image_caption).strip()
            if required_caption:
                required_caption_count = len(image_files) if image_files else REQUIRE_PUBLIC_IMAGE_FIGURES
                caption_count = len(re.findall(re.escape(required_caption), content_html))
                log(f"  - 공개 페이지 이미지 캡션 count: caption={required_caption!r}, count={caption_count}, required={required_caption_count}")
                if required_caption_count > 0 and caption_count < required_caption_count:
                    HARD_FAIL = f"public_image_caption_count_{caption_count}_lt_required_{required_caption_count}"
            if should_run_og_gate():
                log("  - public OG source/canonical/title 검증")
                public_og_gate = run_og_gate('public', post_url)
                log(f"  - OG public gate OK ({public_og_gate.get('card_count', 0)} cards)")
        except Exception as e:
            HARD_FAIL = f"public_verification_failed: {e}"
            log(f"  ❌ 검증 실패: {e}")

    result = {"success": True, "url": final_url, "elapsed_ms": elapsed, "private": PRIVATE}
    if post_info:
        result["postUrl"] = post_info.get('publicUrl') or post_info.get('url')
        result["postId"] = post_info.get('id')
        if post_info.get('url') and post_info.get('publicUrl') and post_info.get('url') != post_info.get('publicUrl'):
            result["managePostUrl"] = post_info.get('url')
    if PUBLIC_BASE_URL:
        result["publicBaseUrl"] = PUBLIC_BASE_URL
    if gap_check:
        result["gapCheck"] = gap_check
    # plain-link 폴백은 OG 카드로 라벨링하지 않고 별도 키로 정확한 URL/사유/phase를 노출한다.
    if og_render_summary and og_render_summary.get('plainLinkFallbacks'):
        result["ogPlainLinkFallbacks"] = og_render_summary['plainLinkFallbacks']
    if draft_og_gate:
        result["draftOgValidation"] = {"success": True, "count": draft_og_gate.get('count')}
    if public_og_gate:
        result["publicOgValidation"] = {"success": True, "cardCount": public_og_gate.get('card_count')}
    if mk_images.enabled:
        result["articleImageValidation"] = {
            "draft": {"success": True, "images": mk_images.draft_validation['images']},
            "public": {"success": True, "images": public_image_gate['images']},
        }
    if warning:
        result["warning"] = warning
    if HARD_FAIL:
        result["success"] = False
        result["error"] = HARD_FAIL
        print(json.dumps(result), flush=True)
        fail(HARD_FAIL)
    print(json.dumps(result), flush=True)
    if result.get("postUrl"):
        print(f"TISTORY_POST_URL={result['postUrl']}", file=sys.stderr)
publish_lock.release()

PYTHON_SCRIPT
)
EXIT_CODE=$?
set -e
printf '%s\n' "$PYTHON_RESULT"
if [[ -n "$PUBLISH_TRACE_FILE" ]]; then
  mkdir -p "$(dirname "$PUBLISH_TRACE_FILE")"
  {
    echo "=== STDOUT ==="
    printf '%s\n' "$PYTHON_RESULT"
    echo "=== STDERR ==="
    cat "$TMP_STDERR"
  } > "$PUBLISH_TRACE_FILE"
fi
if [[ $EXIT_CODE -eq 0 && -n "$DIRECT_NOTIFY_CHANNEL" ]]; then
  POST_URL=$(PYTHON_RESULT_B64="$(printf '%s' "$PYTHON_RESULT" | base64)" python3 - <<'PY'
import base64, json, os
raw = base64.b64decode(os.environ.get('PYTHON_RESULT_B64', '')).decode('utf-8', 'ignore').strip().splitlines()
for line in reversed(raw):
    line = line.strip()
    if not line or not line.startswith('{'):
        continue
    try:
        obj = json.loads(line)
        print(obj.get('postUrl', ''))
        break
    except Exception:
        continue
PY
)
  if [[ -n "$POST_URL" ]]; then
    NOTIFY_WORKFLOW="$DIRECT_NOTIFY_WORKFLOW"
    if [[ -z "$NOTIFY_WORKFLOW" ]]; then
      NOTIFY_WORKFLOW="${TEMPLATE:-Tistory}"
    fi
    NOTIFY_MESSAGE="발행됨: $NOTIFY_WORKFLOW"
    NOTIFY_MESSAGE+=$'\n'"제목: $TITLE"
    NOTIFY_MESSAGE+=$'\n'"카테고리: $CATEGORY"
    if [[ -n "$DIRECT_NOTIFY_AUTHOR" ]]; then
      NOTIFY_MESSAGE+=$'\n'"작성자: $DIRECT_NOTIFY_AUTHOR"
    elif [[ -n "$DIRECT_NOTIFY_ACCOUNT" ]]; then
      NOTIFY_MESSAGE+=$'\n'"계정: $DIRECT_NOTIFY_ACCOUNT"
    fi
    if [[ -n "$BLOG" ]]; then
      NOTIFY_MESSAGE+=$'\n'"블로그: $BLOG"
    fi
    NOTIFY_MESSAGE+=$'\n'"URL: <$POST_URL>"
    echo "[direct-notify] target=$DIRECT_NOTIFY_CHANNEL workflow=$NOTIFY_WORKFLOW title=$TITLE category=$CATEGORY postUrl=$POST_URL" >&2
    set +e
    NOTIFY_ARGS=(message send --channel discord --target "$DIRECT_NOTIFY_CHANNEL" --message "$NOTIFY_MESSAGE")
    if [[ -n "$DIRECT_NOTIFY_ACCOUNT" ]]; then
      NOTIFY_ARGS+=(--account "$DIRECT_NOTIFY_ACCOUNT")
    fi
    openclaw "${NOTIFY_ARGS[@]}"
    NOTIFY_EXIT=$?
    set -e
    echo "[direct-notify] exit=$NOTIFY_EXIT" >&2
  else
    echo "[direct-notify] skipped: empty postUrl" >&2
  fi
fi
rm -f "$TMP_STDERR"
exit $EXIT_CODE
