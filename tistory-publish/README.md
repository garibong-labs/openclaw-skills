# tistory-publish

티스토리 블로그 자동 발행 스킬입니다. Tistory Open API 종료 이후 브라우저 자동화로 글쓰기 화면을 조작합니다. TinyMCE 본문 삽입, 카테고리 선택, 태그 등록, OG 카드 생성, 배너 업로드, 대표이미지 설정, 공개/비공개 발행을 처리합니다.

## 핵심 스크립트

```
scripts/
├── publish-post.sh           # 현재 권장 발행 오케스트레이터
├── login.sh                  # 카카오/Tistory 로그인 세션 복구
├── tistory-editor-helpers.js # TinyMCE/OG/태그/이미지 helper
├── publish.sh                # legacy 발행 스크립트
└── tistory-publish.js        # legacy JS helper
```

새 워크플로우는 `publish-post.sh`를 기준으로 작성합니다. `publish.sh`와 `tistory-publish.js`는 오래된 파이프라인 호환용입니다.

두 발행 스크립트는 `scripts/title_spacing.py`로 최종 제목의 U+00B7 가운데점(`·`) 양쪽을 일반 공백 한 칸으로 통일합니다(`수사 요청·시대인재` → `수사 요청 · 시대인재`). `--article-title` preset 조합 후 SEO 검사·에디터 입력 전에 적용하며, 현재 발행기의 중복 검사·발행 확인도 과거의 공백 없는 제목과 동등하게 비교합니다. 인접한 탭·개행·유니코드 공백도 통일하고, 연속 점은 `가··나` → `가 · · 나`, 맨 앞·뒤 점은 `·가·` → ` · 가 · `로 처리합니다. 재적용 결과는 같으며, 점 개수·나머지 문자/공백·다른 문장부호·본문/출처 URL은 보존합니다.

집중 오프라인 회귀 검사: `python3 -m unittest discover -s tistory-publish/tests -p 'test_title_spacing.py' -v`.

## 빠른 시작

`publish-post.sh`는 안전장치로 직접 실행을 막습니다. 승인된 wrapper나 오케스트레이터에서 아래 환경변수를 명시해야 합니다.

```bash
export ALLOW_DIRECT_TISTORY_PUBLISH=1

bash scripts/publish-post.sh \
  --title "글 제목" \
  --body-file body.html \
  --category "카테고리명" \
  --blog "your-blog.tistory.com" \
  --cdp-port 18800
```

비공개 저장:

```bash
ALLOW_DIRECT_TISTORY_PUBLISH=1 \
bash scripts/publish-post.sh \
  --title "글 제목" \
  --body-file body.html \
  --category "카테고리명" \
  --blog "your-blog.tistory.com" \
  --cdp-port 18800 \
  --private
```

매경 리뷰 preset 예시:

```bash
ALLOW_DIRECT_TISTORY_PUBLISH=1 \
bash scripts/publish-post.sh \
  --template mk-review \
  --article-title "기사 제목" \
  --body-file body.html \
  --banner /tmp/banner.jpg \
  --tags "매경,경제뉴스" \
  --blog "anthropic.tistory.com" \
  --category "재테크 이야기/경제신문 리뷰" \
  --cdp-port 18800
```

## 발행 옵션 (`publish-post.sh`)

| 옵션 | 필수 | 설명 |
|------|------|------|
| `--title` | ✅ | 최종 글 제목 |
| `--body-file` | ✅ | 본문 HTML 파일 |
| `--category` | ✅ | 티스토리 에디터에 표시되는 카테고리 이름 |
| `--template` | | preset 이름 (`mk-review`, `daum-trends`, `simple-post`) |
| `--article-title` | | `mk-review`용 기사 제목. 날짜 접두사 자동 생성 |
| `--tags` | | 쉼표 구분 태그 목록 |
| `--banner` | | 배너 이미지 파일. 업로드 후 대표이미지 후보가 됨 |
| `--blog` | | 블로그 도메인 |
| `--cdp-port` | | Chrome CDP 포트. 운영 파이프라인에서는 명시 권장 |
| `--helper` | | `tistory-editor-helpers.js` 경로 |
| `--private` | | 비공개 저장 |
| `--require-public-image-figures` | | 공개 페이지 image figure 최소 개수 요구. 기본 0 |

## MK 기사 이미지 Stage3 (명시적 opt-in)

이미지 생성 기능이 아니라 Stage1의 `content-complete` run을 소비하는 경로입니다. 공개 `mk-review`에서만 사용하며, **현재 선정 입력 JSON**과 변경하지 않은 Stage1 `body.html`을 전달해야 합니다. 생성 엔진은 실행하지 않습니다. 배너는 필수 별도 자산이며 기사 이미지 네 장에 포함하지 않습니다.

다음은 승인된 wrapper에 연결할 옵션 예시입니다. 이 문서/오프라인 테스트가 실제 실행이나 운영 활성화를 승인하지 않습니다. 경로·발행 대상은 호출자가 제공합니다.

```bash
ALLOW_DIRECT_TISTORY_PUBLISH=1 bash scripts/publish-post.sh \
  --template mk-review --title "$MK_TITLE" \
  --body-file "$MK_RUN_DIR/body.html" \
  --blog "$TISTORY_BLOG" --category "$TISTORY_CATEGORY" \
  --cdp-port "$TISTORY_CDP_PORT" --banner "$MK_BANNER" \
  --mk-article-images \
  --image-input "$MK_CURRENT_INPUT" --image-run-dir "$MK_RUN_DIR" \
  --image-validator "$MK_STAGE2_DIR/validate-og.py" \
  --image-validator-python "$MK_VALIDATOR_PYTHON" \
  --source-evidence-file "$MK_SOURCE_EVIDENCE" \
  --image-evidence-dir "$MK_NEW_EVIDENCE_DIR"
```

- `--mk-article-images`와 위 여섯 증거 옵션은 모두 필수입니다. `--private`, `TISTORY_INLINE_IMAGE_FILES`와 함께 사용할 수 없습니다. 일부 옵션만 주거나 opt-in 없이 이미지 옵션을 주면 CDP 전에 중단합니다. Stage1 전용 `data-article-id`/`data-image-alt`/`data-image-caption` 속성이나 알 수 없는 marker 원고는 legacy로 통과하지 않습니다. 이 속성 없는 기존 `trend-image-N`(1부터 시작) marker는 기본/simple-post/Daum 및 legacy publisher에서 계속 사용할 수 있습니다.
- `--image-validator`는 Stage2 `validate-og.py`의 명시적 파일 경로입니다. 같은 디렉터리에 `mk_image_validation.py`, `mk_article_images.py`가 있어야 합니다. 호출자가 신뢰하는 코드를 선택하는 경계이며, 임의 validator의 정확성을 독립 인증하는 기능은 아닙니다. 기준 계약은 workflows Stage2 `e9870c232d66c0623aa78704b4c5f6fddfa0122e`입니다.
- `--image-validator-python`은 해당 Stage2 코드와 **Pillow**를 실행할 수 있는 Python 실행 파일 경로입니다(필요하면 전용 venv 사용). publisher의 Python 3.9 호환성과 외부 검증기의 의존성은 별개입니다. 검증기 코드를 읽어 3.9 문법 범위임을 확인했지만 이번 로컬 실제 통합 실행은 Python 3.14.9 + Pillow 12.1.1이며, 3.9/3.13 런타임 증거는 아닙니다. 자동 interpreter 선택·패키지 설치·provider 호출은 없습니다.
- `--source-evidence-file`은 신뢰하는 출처 수집자가 제공한 UTF-8 JSON입니다. 정확한 `source_url`을 key로 하고 값에 관찰한 `title`, 정확한 `canonical`을 담습니다. 네 행이 모두 필요하며 원고 제목/URL을 복사해서 증거를 만들어서는 안 됩니다. Stage3는 출처 수집을 구현하지 않으며 모든 gate에 이 파일을 전달합니다. 누락 시 네트워크 보충/legacy 전환이 없습니다.
- `--image-evidence-dir`은 부모가 존재하는 **새 디렉터리**여야 합니다. Stage1 run/validator 디렉터리 밖에 둡니다. draft 성공 후 0700으로 만들며 증거 파일은 0600입니다. 재사용은 실패합니다. src에 서명 query가 있을 수 있으므로 이 디렉터리를 공개 저장소에 넣지 않습니다.
- 공개 본문 scope가 기본 `.contents_style`, `.tt_article_useless_p_margin`, `.entry-content`, `.article-view`로 유일하게 잡히지 않으면 `--image-content-selector '#id'` / `'.class'` / `'tag'`를 추가합니다. editor는 TinyMCE 본문 fragment이고 public은 확인된 URL에서 한 번 수집한 전체 HTML입니다.

### 증거 생산자/소비자 계약과 순서

1. **draft**: CDP 연결·새 탭·로그인·업로드 전에 필수 Stage2 `draft`를 실행합니다. 현재 입력, 원본 본문, run, 출처 증거를 항상 전달합니다. `TISTORY_OG_MATCH_GATE=0`, `TISTORY_OG_VALIDATOR` 미설정, SEO off, `ALLOW_MISSING_IMAGES=1`로 이 gate를 끌 수 없습니다. 모든 사전 검증 성공 뒤 증거 디렉터리를 만들고 이미 통과한 원래 결과를 재호출 없이 `draft-gate.json`에 저장합니다. 기사 `filename`은 빈 값·점 경로·절대 경로·양쪽 구분자·symlink를 거부하는 단일 basename이어야 하며, 실제 읽는 원본 파일을 fingerprint에 명시적으로 포함합니다.
2. **업로드**: Stage1 고정 순서의 네 verified 파일을 읽고 SHA를 확인한 동일 바이트를 Playwright `FilePayload`로 기존 첨부→사진 UI에 전달합니다. 현재 Stage1/2의 기사 자산 계약은 decoded JPEG이며, Stage3도 `.jpg`/`.jpeg` 확장자와 JPEG 바이트 서명을 증거 디렉터리 생성 전에 확인하고 `image/jpeg`로 전달합니다. PNG/미지원 확장자/서명 불일치는 거부합니다. 작업 전 시작한 observer가 새로 추가된 유일한 이미지 노드의 참조와 src 변화를 유지합니다. 분리된 임시 노드는 제외하며 교체 노드는 같은 src라도 새 500ms 안정화 시간이 필요합니다. 최종 노드가 먼저 삽입되고 임시 노드가 다음 task에서 제거되는 겹침은 첫 관찰부터 최대 1000ms 동안 `ready:false`로 기다립니다. 유일한 노드가 된 시점부터 다시 500ms 안정화를 요구합니다. 1000ms 이상 관찰된 복수 첨부는 영구 실패이며 이후 하나가 제거되어도 복구하지 않습니다. body 교체·기존 이미지 src 변조/재사용도 즉시 영구 실패합니다. 그 작업의 안정된 HTTPS attachment src만 반환하며, 파일명 부분 일치·늦은 DOM 전체 수집·개수·marker의 자기 주장으로 receipt를 만들지 않습니다. 입력 확보는 최대 3회(2/4초 backoff), 실제 파일 전달 시작 뒤 불확실한 오류는 재전달하지 않고 중단합니다. 첨부 결과 대기는 rAF에 의존하지 않는 250ms 숫자 polling으로 최대 30초입니다. 오류 정리는 정확한 작업 token의 observer만 해제하고 실패 작업을 남기며, 원인 예외를 보존하고 두 번째 파일 전달이나 다른 첨부로의 교체 신뢰를 차단합니다.
3. **배치/receipt**: 그 노드의 native image figure를 해당 marker에 옮기고 정확한 alt와 figure 내부 figcaption AI disclosure를 설정합니다. 최종 순서는 `h2 → 해당 기사 OG 전체 → 기사 첨부/figcaption → 입력 요약 → 빈 size16 문단 → 코멘트`입니다. `upload-receipt.json`은 Stage2 그대로 `schema_version:1`, `input_sha256`, 고정 순서의 `articles` 네 행이며 각 행은 `index, article_id, source_url, marker, filename, file_sha256, uploaded_src`를 담습니다. 배너는 별도 작업·`banner.json`에 기록하고 첫 기사 전에 둡니다. 기사 파일/첨부 identity 재사용, 배너 누락/추가/src/alt 오류도 거부합니다.
4. **editor**: 공용 OG discovery가 인식하는 `figure[data-ke-type="opengraph"]`, `.og-container`, `[data-og-host]` 카드에서 관찰한 thumbnail src를 `data-og-image`로 보존합니다. 기존 선언과 관찰값이 다르거나 unknown/복수 thumbnail/중첩 figure/비이미지 embed이면 중단합니다. source/canonical/title은 생성하지 않습니다. 이후 실제 snapshot 구조의 허용 여부는 Stage2가 별도로 판단합니다. `editor.html`, receipt와 전체 현재 증거를 Stage2 `editor`에 전달하며 발행 다이얼로그 전과 최종 submit 직전에 검사합니다. source·입력·run·엔진 코드·validator/siblings의 파일 identity/SHA, receipt/banner와 snapshot을 단계 사이에 재검사합니다.
5. **public**: submit 전에 `state.json`에 `submission-started`를 기록합니다. 글 URL/ID 확인 후 `published-awaiting-verification`을 기록하고 공개 HTML을 한 번 수집하여 `public.html`과 같은 증거를 Stage2 `public`에 전달합니다. 각 validator/audit 호출은 최대 90초, 공개 fetch는 15초, snapshot은 최대 10MiB입니다. 별도 audit도 Stage2의 동일 scope/URL identity helper로 배너·비이미지 embed를 검사합니다. URL wrapper/srcset 인정 범위를 임의로 넓히지 않습니다.

MK opt-in의 두 editor gate는 snapshot/save 전에 TinyMCE가 만든 최상위 bare `<p>` 중 BR(속성 없음 또는 정확한 `data-mce-bogus="1"`)·NBSP와 공백만 있는 문단에 `data-ke-size="size16"`을 추가합니다. 기존 속성/다른 size/의미 있는 자식/중첩 문단은 변경하지 않고 strict validator에 맡기며, helper 실행·성공 확인이 불가능하면 중단합니다. 노드 삭제·새 문단 생성·누락된 코멘트 간격 복구는 하지 않습니다. 기존 비-MK OG cleanup과 외부 validator는 유지합니다.

MK editor snapshot은 빈 문단 정규화 → OG thumbnail 증거 보존 → `save()` 이후 현재 `getBody().innerHTML` 순서로 수집합니다. `getContent()`의 저장용 직렬화는 이미지를 `[##_Image]` shortcode로 바꿀 수 있으므로 검증에는 렌더링된 본문 DOM을 사용합니다. editor/body가 없거나 snapshot이 유효한 비어 있지 않은 문자열이 아니면 제출 전에 중단하며 저장용 직렬화로 대체하지 않습니다. 공개 snapshot과 legacy 경로는 그대로 유지합니다.

이미지 증명은 최종 JSON의 `articleImageValidation.draft`/`.public`에 별도로 보고합니다. 기존 `TISTORY_OG_VALIDATOR`와 OG match gate가 켜져 있으면 추가 OG draft/public 검증도 실제로 실행합니다. MK 경로의 추가 validator에는 명시한 이미지 interpreter와 현재 입력/run/출처 증거를 전달하고, public에는 이미 수집한 snapshot/receipt/scope도 전달합니다. 해당 Stage2 CLI 인자가 필수이며 추가 OG validator의 stdout(최대 128KiB)은 마지막 비어 있지 않은 줄의 JSON 객체로 해석합니다. 앞선 진행/경고 로그는 허용하지만 정확한 `success:true`와 종료 코드 0을 모두 요구하며 오류/거절/배열/falsy/결과 누락은 중단합니다. 필수 Stage2 이미지 validator는 계속 전체 stdout을 하나의 JSON 객체로 해석하는 별도 계약입니다. 추가 OG 검증이 꺼져 있으면 `draftOgValidation`/`publicOgValidation`을 내보내지 않습니다. 이미지 gate는 추가 OG 설정과 무관하게 필수입니다.

### 실패와 검증 범위

MK 이미지 모드의 대표이미지는 별도 배너 업로드에서 실제 관찰한 **전체 src**로만 선택합니다. `TISTORY_SKIP_REPRESENT_IMAGE=1|true|yes`는 허용하지 않으며, src 누락·정확한 대상 미발견/중복·버튼 미발견·선택 helper 실패·반환 대상 불일치이면 제출 전에 중단합니다. 파일명/부분 일치/임의 첫 이미지로 대체하지 않습니다. helper 성공과 버튼 클릭은 실제 Tistory의 저장된 대표이미지 상태를 입증하지 않습니다.

Draft/editor 실패는 발행하지 않습니다. 공개 gate 실패는 **이미 발행된 글의 `postUrl`/`postId`, `submitted:true`, `automaticRetryAllowed:false`, `success:false`**를 마지막 JSON 및 `state.json`에 남기고 non-zero로 끝납니다. gate 결과와 snapshot/부분 receipt 등 해당 실패의 증거를 기록한 뒤 실행 소유 탭을 정리합니다. MK 이미지 모드에서는 기존 Step10 자동 편집 재저장을 실행하지 않고, 실패를 경고·성공으로 낮추거나 자동 재발행하지 않습니다. 제출 후 URL 확인 자체가 실패하면 `submission-started` 증거를 기준으로 수동 확인해야 합니다. 같은 증거 디렉터리로 재실행할 수 없고, 새 디렉터리로 우회 재시도하기 전에 기존 글을 반드시 대조해야 합니다. 기존 중복 제목/날짜 preflight·잠금·로그인 동작은 유지합니다.

실패 JSON과 `state.json`에는 공통 phase 오류 코드 외에 실제 호출자 코드/원인을 credential 마스킹·최대 500자(절단 표시 별도)의 `detail`로 동일 보존합니다. Step6 대표이미지는 `representative`, Step7 태그는 `tags`, 이후 편집기 동기화·중복 검사·발행 다이얼로그는 `publish` phase입니다. snapshot 검증 진입 시에는 입력 오류도 `editor`/`public`에 귀속하며, editor gate 성공 후 다이얼로그 준비는 다시 `publish`로 기록합니다. 공개 fetch의 timeout·용량 초과·decode 오류와 validator 거절도 원인을 전달합니다. URL/ID 확보 자체는 실패 phase를 `public`으로 바꾸지 않습니다. 실제 공개 검증 진입 전 오류는 원래 phase와 발행 identity를 함께 보존합니다. 생성자에서 거절된 옵션·marker·입력 누락 및 draft validator 오류는 CDP 진입 전에 구분 가능한 진단으로 보고합니다. validator stdout/stderr는 각각 최대 600자(절단 표시 별도), 생성자 오류는 최대 1800자로 제한하고 credential 환경값/명시적 credential 할당을 마스킹합니다. draft 거절은 증거 디렉터리를 예약하지 않습니다.

배너 audit CLI는 원시 예외·경로 대신 `audit/import-failed`(의존성 import), `audit/dependency-api`(필수 helper/API 불일치), `audit/input-invalid`(입력·scope·기사 heading 누락), `audit/banner-mismatch`, `audit/embed-mismatch`, `audit/internal-failed` 고정 코드로 실패합니다. 외부 Stage2 설치 없이도 제어된 모듈 mock으로 실제 CLI 진입점을 항상 테스트합니다.

legacy `publish.sh`의 marker guard도 브라우저 접근 전에 실행합니다. 금지 marker는 `legacy-guard/forbidden-markers`(내부 종료 코드 20), 모듈 import/실행 장애는 `legacy-guard/infrastructure-failed`(21), 본문 읽기/UTF-8 오류는 `legacy-guard/input-unreadable`(22)로 구분합니다. shell의 최종 실패 종료 코드는 모두 1입니다. 의존성을 불러올 수 없어도 고정된 제한 진단만 출력하며 원시 예외/경로/credential은 출력하지 않습니다.
동일 guard는 MK opt-in이 꺼진 embedded 경로에도 적용합니다. 잘린 태그/속성과 script·style·title·textarea 안의 태그 형태 marker도 차단하며, 일반 텍스트·escaped 예제·주석·다른 속성의 인용값 안에만 등장하는 이름은 허용합니다.

현재 구현/검증은 **합성 오프라인 fixture와 mock UI**에 대한 증거입니다. 실제 Tistory가 이 native figure/thumbnail 속성을 보존하는지, 실제 업로드 serialization과 CDN 원격 바이트가 원본 SHA와 같은지, 실제 브라우저 렌더링·외부 CSS·이미지 의미/사실성이 적절한지에 대한 live 호환성 증거가 없습니다. 엔진 코드 SHA는 Stage1 replay consistency이며 과거 생성의 독립 attestation이 아닙니다. 알 수 없는 플랫폼 재작성은 fail-closed입니다.

Stage2 PR285 AutoReview의 알려진 P2 후속 과제(OG 비이미지 embed, legacy public fallback의 본문 scope)는 이 작업에서 read-only workflows 코드를 수정하거나 validator를 완화하지 않습니다. Stage3 이미지 경로는 비이미지 embed를 거부하고 항상 검증된 이미지 context와 명시적 snapshot scope를 사용합니다. 생성·선정·cron wrapper(Stage4)는 구현/활성화하지 않습니다. `publish.sh`는 Stage1 원고 우회 방지 guard만 추가했으며 새 Stage3 helper/API는 legacy `tistory-publish.js`에 미러링하지 않습니다.

오프라인 통합 테스트(외부 Stage2와 Pillow가 있는 명시적 interpreter 사용):

```bash
PYTHONPYCACHEPREFIX=/tmp/mk-stage3-pycache \
MK_STAGE2_DIR="$MK_STAGE2_DIR" MK_STAGE2_PYTHON="$MK_VALIDATOR_PYTHON" \
  "$MK_VALIDATOR_PYTHON" -m unittest discover -s tistory-publish/tests \
  -p 'test_mk_article_image_publisher.py' -v
node tistory-publish/tests/test_tistory_editor_helpers.js
node tistory-publish/tests/test_mk_article_image_helpers.js
```

`MK_STAGE2_DIR` 미지정 시 외부 통합 테스트만 skip하고 stdlib 계약 테스트는 실행합니다. 합성 fixture는 생성 성공 형식의 sidecar를 직접 구성하며 engine/provider/CDP/실제 업로드/공개 fetch를 실행하지 않습니다. 테스트 캐시는 저장소 밖에 둡니다.

## Daum Post v1

비공개 래퍼에서만 사용하는 공개 발행 경로입니다. 기존 `publish-post.sh`, `daum-trends` 프리셋과 로그인 절차는 바뀌지 않습니다. 래퍼에서 아래 세 환경 변수를 모두 설정하고 내보낸 뒤 실행합니다. **실제 발행·수정이 가능**합니다. 명령행 인자 없이 UTF-8 JSON 객체 하나를 표준 입력으로 전달합니다.

- `DAUM_TRENDS_TISTORY_BLOG`는 `tistory.com` 바로 아래의 단일 호스트입니다. 하위 도메인은 영문 소문자·숫자·하이픈 1~63자이며 양 끝은 영문 또는 숫자여야 합니다. 스킴·경로·포트는 허용하지 않습니다.
- `DAUM_TRENDS_TISTORY_CATEGORY`는 `상위/하위` 형식입니다. 두 이름 모두 빈 문자열이나 앞뒤 공백을 허용하지 않습니다.
- `TISTORY_CDP_PORT`는 1~65535 범위의 십진 정수입니다. 부호·공백·앞자리 0 없이 지정합니다. 연결과 탭 정리 모두 해당 포트의 `127.0.0.1`만 사용합니다.

```bash
export DAUM_TRENDS_TISTORY_BLOG DAUM_TRENDS_TISTORY_CATEGORY TISTORY_CDP_PORT
DAUM_PUBLISH_FIRST=1 python3 tistory-publish/scripts/daum-post-v1.py < request.json
```

- 세 값에 기본값이나 대체 대상은 없습니다. 환경 변수가 없거나 유효하지 않거나, 요청의 `blog`·`category`가 환경과 정확히 일치하지 않으면 브라우저 연결 전에 중단합니다. `DAUM_TRENDS_MANUAL_TEST=1`이면 발행을 명시적으로 허용했어도 실행하지 않습니다. 해당 블로그에 로그인된 Chrome과 Python Playwright가 필요합니다. 비밀번호를 읽거나 로그인을 시도하지 않습니다.
- 공통 필드는 `version`(정수 1), `action`, `blog`(호스트), `category`, `slot`(KST 기준 `YYYYMMDD-1000` 또는 `YYYYMMDD-1600`), `title`입니다. 제목은 200자까지이며 앞뒤 공백을 허용하지 않습니다. 입력은 최대 256 KiB입니다.
- `create`와 `update`는 `sections` 1~3개를 받습니다. 예를 들어 한 항목은 `{"rank":1,"keyword":"키워드","text":"설명","links":[{"title":"출처","url":"https://example.org/news"}]}`입니다. 1~3위의 정수 순위를 오름차순으로 한 번씩 사용합니다. 본문은 항목당 16,000자, 링크는 10개까지입니다. HTML은 문자로 표시합니다. 출처는 HTTPS 일반 링크로 넣고, 수정할 때 항목당 중복되지 않는 첫 `https://v.daum.net/v/영숫자ID`에 한해 네이티브 카드도 생성합니다.
- `media`는 생략하거나 빈 배열로 둘 수 있습니다. 항목마다 `rank`(본문 순위 또는 만화 4), `path`(절대 경로), `sha256`(소문자 64자리)을 지정합니다. 실행 사용자 홈의 `~/.daum-post-v1/media/` 바로 아래에 있는 본인 소유 일반 파일만 허용합니다. 상태·미디어 디렉터리는 각각 0700, 파일은 그룹·기타 쓰기 금지이며 링크는 허용하지 않습니다. JPEG·PNG·WebP 확장자, 헤더, 파일당 8 MiB 한도와 해시를 검사한 바이트만 전달합니다. 전체 이미지 디코딩 검사는 하지 않습니다.
- `update`와 `verify`는 직전 성공의 `postId`(양의 십진 문자열), `revision`(소문자 SHA-256)을 추가하고 슬롯과 제목을 유지합니다. `update`는 본문 전체를 교체하므로 유지할 이미지와 출처도 다시 전달합니다. `verify`는 본문·미디어 필드 없이 조회만 합니다. 수정과 검증은 빈 편집기를 열지 않습니다.

성공 시 종료 코드 0과 함께 `version`, `status="public"`, `slot`, `postId`, 숫자 주소 `url`, `revision`을 JSON 한 줄로 반환합니다. 실패 시 0이 아닌 코드와 `version`, `status`, `slot`만 반환합니다. 슬롯을 읽을 수 없으면 빈 문자열을 사용합니다. `auth_required`는 제출 전 확인된 로그인 이동, `not_submitted`는 미제출, `conflict`는 대상·중복·내용 등 검증 실패입니다. **`unknown`이면 자동 재발행하거나 다른 발행기로 재시도하지 마세요.** 관리 목록과 공개 글, 편집기 및 영수증을 운영자가 대조해야 합니다.

### 안전장치와 호환 한계

- 기존 블로그 잠금과 영수증 디렉터리의 날짜별 잠금을 즉시 획득해야 합니다. 생성은 KST 당일 두 슬롯만 허용합니다. 저장 전 관리 목록 첫 페이지에서 같은 제목과 당일 카테고리 글을 두 번 확인합니다. 다른 슬롯의 영수증으로 설명할 수 없는 당일 글, 불완전한 날짜 범위는 차단합니다. 이전 페이지 전체를 검색하지 않습니다.
- 첫 글을 생성하려면 검색·필터가 없는 정확한 `/manage/posts/` 화면에서 ‘글 관리’의 총 글 수 0과 ‘등록된 글이 없습니다.’ 등의 안내가 함께 보여야 합니다. 0.5초간 반복 확인하며 로딩·오류·페이지 이동 표시나 알 수 없는 문구가 있으면 빈 목록으로 인정하지 않습니다. 제출 후에는 실제 글 행을 확인해야 합니다.
- 사용자 홈은 OS 계정 정보로 결정합니다. `~/.daum-post-v1/<slot>.json`에 업로드·카드 생성 또는 제출 전에 대기 상태를 원자적으로 기록하고, 저장 후 편집기와 쿠키 없는 공개 HTML을 확인한 뒤 성공 영수증으로 교체합니다. 대기 상태에서는 해당 슬롯을 자동 복구하지 않습니다. 영수증 없는 과거 글은 인수하지 않습니다.
- 수정 전과 제출 직전에 새 편집기로 제목·카테고리·본문 HTML·태그와 기존 리비전을 대조합니다. 서버가 원자적인 조건부 저장 기능을 제공한다는 보장은 없어 마지막 조회와 저장 사이의 동시 편집까지 막을 수 없습니다. 실행 중 같은 글을 수동 변경하지 마세요.
- 같은 날짜의 영수증을 사용할 때 블로그·카테고리·CDP 포트가 모두 환경과 일치해야 합니다. 포트가 기록되지 않은 기존 성공 영수증도 자동으로 인수하지 않습니다.
- 생성은 같은 블로그의 `POST /manage/post.json`, 수정은 `PUT /manage/post/<postId>.json`만 허용합니다. 수정 시 경로의 글 번호가 정확히 일치해야 하며 JSON에 포함된 모든 글 번호도 대조합니다. 본문에 글 번호가 있어도 생성 주소로 수정 요청을 보내지 않습니다. 업로드·카드 생성 요청의 리디렉션도 차단합니다.
- 실제 사이트 접속 없이 합성 테스트만 수행했습니다. 관리 목록의 날짜·카테고리 표기, 고유한 카테고리 계층, TinyMCE, 공개 라디오 값 20과 공개 발행 버튼, JSON 저장 요청의 제목·본문·공개 값, 저장 후 `/manage/posts/` 이동을 전제로 합니다. 이미지 업로드 주소, 카드 구조, 공개 스킨의 `og:title`과 본문 컨테이너, HTML 재직렬화·캐시 차이로도 중단할 수 있습니다. 일반 발행기의 로그인 복구·OG 폴백은 사용하지 않습니다.

오프라인 검사는 저장소 루트에서 `python3 -B -m unittest tistory-publish/tests/test_daum_post_v1.py -v`로 실행합니다. 합성 관리 화면 검사에는 Node.js가 필요합니다.

## Daum Trends preset

`daum-trends` preset is intentionally target-agnostic. It only supplies Daum Trends content defaults such as tags. The caller or wrapper must pass `--blog` and `--category` explicitly.

```bash
ALLOW_DIRECT_TISTORY_PUBLISH=1 bash scripts/publish-post.sh \
  --template daum-trends \
  --title "Daum 실시간 트렌드 ..." \
  --body-file body.html \
  --blog "$DAUM_TRENDS_TISTORY_BLOG" \
  --category "$DAUM_TRENDS_TISTORY_CATEGORY" \
  --cdp-port "$TISTORY_CDP_PORT"
```

## 주요 환경변수

| 변수 | 설명 |
|------|------|
| `ALLOW_DIRECT_TISTORY_PUBLISH=1` | 필수 안전장치. wrapper/오케스트레이터가 명시해야 실행됨 |
| `TISTORY_CDP_PORT` | `--cdp-port` 기본값으로 사용 |
| `TISTORY_LOGIN_SCRIPT` | 로그인 복구 스크립트 경로. 기본값은 `scripts/login.sh` |
| `TISTORY_LOGIN_CRED_FILE` | 로그인 복구용 자격증명 파일. `login.sh`에서만 사용 |
| `TISTORY_EDITOR_HOST_PAIR` | 커스텀 도메인과 편집기의 호스트가 다를 때 필요한 명시적 매핑. 예: `blog.example.test=my-blog.tistory.com` |
| `TISTORY_INLINE_IMAGE_FILES` | `:` 구분 이미지 파일 목록. 본문 이미지 marker에 업로드/배치 |
| `REQUIRE_PUBLIC_IMAGE_FIGURES=N` | 공개 페이지 검증 시 image figure 최소 개수를 요구. 기본값 0, 콘텐츠 정책 opt-in |
| `ALLOW_MISSING_IMAGES=1` | legacy 호환용. opt-in 이미지 정책 실패를 hard fail 대신 warning으로 낮춤 |
| `RUN_TOKEN` | 발행 전후 글 목록 비교용 실행 토큰 |
| `PUBLISH_TRACE_FILE` | 발행 trace 로그 저장 경로 |
| `DIRECT_NOTIFY_CHANNEL` / `DIRECT_NOTIFY_ACCOUNT` | wrapper가 직접 결과 알림을 보낼 때 사용 |
| `TISTORY_PUBLISH_LOCK` | 발행 잠금 활성화. 기본값 `1`. `0`으로 비활성화 |
| `TISTORY_PUBLISH_LOCK_TIMEOUT_SECONDS` | 잠금 대기 제한 시간(초). 기본값 `1200` |
| `TISTORY_PUBLISH_LOCK_MODE` | `wait`(대기, 기본) 또는 `fail`(즉시 실패) |

`publish-post.sh`가 로그인 복구를 실행할 때는 현재 발행 대상의 `--blog`와 `--cdp-port`를 그대로 `login.sh`에 전달한다. `login.sh`도 `--cdp-port`를 직접 받으며, 인자가 없으면 `TISTORY_CDP_PORT` 값을 기본값으로 사용한다.
`login.sh`는 1~65535 범위의 포트만 받는다. 선택한 로컬 CDP 주소만 해당 프로세스의 `NO_PROXY` 계열 예외에 추가하며, 기존 예외·외부 프록시와 공유 크롬의 설정은 바꾸지 않는다.

`--blog`와 `TISTORY_EDITOR_HOST_PAIR`의 커스텀 호스트는 한글 등 손실 없이 변환되는 국제화 도메인도 받는다. 로그인과 발행기는 동일한 Punycode 호스트를 사용한다. 유니코드 변환이 이름을 바꾸는 경우 등록된 Punycode 표기를 직접 사용한다.

로그인 화면으로 이동하면 발행기는 잠금을 유지한 채 자신이 연 탭의 종료와 소멸을 확인하고 Playwright 클라이언트 연결을 끊는다. 탭 정리와 연결 종료는 각각 최대 5초다. 소멸 확인 실패(`publish/login-tab-cleanup-unconfirmed`)나 연결 종료 실패(`publish/cdp-disconnect-failed`) 시 로그인 도구를 호출하지 않는다. 공유 Chrome과 다른 탭은 닫지 않는다.

발행기는 `login.sh`를 한 번만 실행한다. 자식 프로세스의 제한 시간은 CDP 연결·편집기 확인·탭 정리를 포함해 240초다. 시간 초과나 로그인 실패 시 `publish/login-recovery-failed`로 중단한다. 발행기 자체의 탭 정리·재연결·편집기 확인 시간은 이 제한에 포함되지 않는다.

로그인 종료 코드 `0`은 대상 블로그의 HTTPS `/manage/newpost` 2xx 응답, 최종 관리 경로, 화면의 제목 입력 컨트롤(최대 25초 대기)을 모두 확인했다는 뜻이다. 로그인 확인은 글 목록 조회·중복 검사·발행을 대신하지 않는다.

**업그레이드 시 설정 변경:** 이전에는 커스텀 도메인의 편집기가 다른 호스트로 이동해도 호스트 쌍을 요구하지 않았다. 이제 `--blog` 커스텀 도메인이 다른 `*.tistory.com` 호스트의 편집기로 이동한다면, 관리자가 같은 블로그의 두 호스트를 확인하고 `TISTORY_EDITOR_HOST_PAIR=커스텀호스트=공식호스트`를 설정해야 한다. 왼쪽이 현재 `--blog`와 정확히 일치할 때만 오른쪽 호스트를 추가로 허용하며, 리디렉션으로 호스트를 자동 등록하지 않는다. 같은 호스트에 머무는 커스텀 블로그는 설정할 필요가 없다. 빈 `--blog`의 기본 티스토리 진입점은 티스토리 하위 도메인의 관리 편집기로 이동할 수 있다.

명시적인 `--blog`의 허용된 편집기 경로에 로그인 흐름 이후 도달했지만 화면 확인을 마치지 못하면 `login.sh`는 고정 안내와 종료 코드 `42`를 반환한다. 발행기는 코드 `0` 또는 명시적인 블로그에서 고정 안내가 일치하는 코드 `42`일 때만 새 Playwright 클라이언트로 한 번 연결한다. 새 탭의 소유권을 확인하고 대화상자 처리를 등록한 뒤 편집기를 한 번 연다. 드라이버 시작과 탭 준비에 각각 최대 15초, 편집기 확인에 최대 110초를 둔다. 허용된 HTTPS 호스트·관리 경로·2xx 응답·인증 요구 없음·제목 입력창·TinyMCE 초기화와 빈 편집기 검사를 모두 통과해야 계속한다. 재연결 실패는 `publish/cdp-attach-failed`, 새 탭이나 편집기 확인 실패는 `publish/recovered-editor-unconfirmed`로 중단한다. 로그인이나 발행을 재시도하지 않는다.

`Tistory login: stage=… result=… elapsed_ms=…` 진단은 stderr에 기록한다. `form-request`는 작업 탭의 메인 프레임에서 알려진 카카오 인증 경로로 나간 POST 관측, `form-response`는 그 요청과 연결된 응답 관측이다. `not-observed`는 지원하지 않는 경로 또는 관측 불가도 포함하며 실제 미전송이나 비밀번호 오류를 단정하지 않는다.

비밀번호는 한 번만 제출한다. `post-submit-transition`은 최대 15초 동안 화면 전환을 확인한다. 추가 인증 요구는 `human-challenge`, 카카오 화면에 표시된 알려진 거부 문구는 `rejected`, 전환을 확인하지 못하면 `unconfirmed`로 중단한다. `left-login`은 로그인 화면을 벗어났다는 뜻이며 성공은 `manage-screen`의 `verified`로 확인한다. HTTP 응답만으로 성공을 판단하지 않는다. 발행기는 허용된 단계·결과·소요 시간과 고정된 탭 정리 메시지만 전달한다. 로그인 화면 원문·URL·요청/응답 본문·쿠키·자격증명·도구의 임의 출력은 기록하지 않는다.

## 중복 발행 방지

자동화 runner에서 `publish-post.sh` 실행이 `Command still running (session <id>, pid <pid>)` 형태로 background 처리되면 실패가 아닙니다. 같은 명령을 다시 실행하지 말고 해당 session의 최종 stdout/stderr를 회수해야 합니다.

- OpenClaw runner: `process poll`로 종료까지 기다린 뒤 `process log` 또는 최종 결과에서 `TISTORY_POST_URL=` / JSON `postUrl` 확인
- URL을 찾지 못한 경우: 재실행 전에 RSS와 관리글 목록에서 같은 제목이 이미 발행됐는지 확인
- `publish-post.sh`는 공개 발행 버튼을 누르기 직전에 RSS와 관리글 목록을 조회해 같은 제목이 있으면 `duplicate preflight failed`로 중단
- `mk-review` preset은 제목이 달라도 같은 `[매경] YYYY.MM.DD(요일)` 날짜 prefix의 기존 글이 있으면 중단

## 동시 발행 잠금

같은 블로그(또는 같은 CDP 포트)의 동시 발행 간 간섭을 막기 위해 `publish-post.sh`는 Playwright CDP attach 전에 `fcntl.flock` 기반 파일 잠금을 획득합니다.

- 잠금 키: 블로그 도메인 우선, 없으면 CDP 포트
- 잠금 파일: `/tmp/tistory-publish-{key}.lock`
- `TISTORY_PUBLISH_LOCK_MODE=wait` — 다른 작업이 끝날 때까지 대기 (기본값)
- `TISTORY_PUBLISH_LOCK_MODE=fail` — 잠금을 즉시 획득할 수 없으면 `publish/lock-busy` 오류로 종료
- 잠금은 발행 실행 종료 후 해제되며, 비정상 종료 시에도 `atexit`로 해제됩니다

`TargetClosedError`가 발생하면 `publish/target-closed` 오류 코드와 함께 동시 발행 또는 외부 브라우저 종료 가능성을 안내합니다.

## 이미지 업로드 복구

inline 이미지와 배너는 같은 업로드 helper를 사용합니다. helper는 `첨부 → 사진` 메뉴 클릭 전에 Playwright file chooser 이벤트를 포착해 transient input이 바로 제거되는 편집기에서도 파일을 전달합니다. chooser 이벤트가 없는 이전 편집기에서는 `#openFile` 또는 image accept 속성을 가진 file input이 DOM에 붙을 때까지 기다리며, input id가 바뀌어도 file input이 하나뿐이면 그 input을 사용합니다.

input 생성이나 파일 주입이 실패하면 메뉴를 다시 열며 2초, 4초 간격으로 최대 3회 시도합니다. 최종 실패 시 `PUBLISH_TRACE_FILE` 경로를 기준으로 현재 DOM HTML과 전체 페이지 스크린샷을 기록한 뒤 발행을 중단합니다.

## 이미지 검증 규칙

`publish-post.sh`는 두 단계에서 이미지를 확인합니다.

1. `TISTORY_INLINE_IMAGE_FILES`가 있으면 업로드된 inline 이미지 수가 입력 파일 수와 맞는지 검사합니다.
2. 공개 발행 후 공개 페이지에서 이미지 figure 수를 확인합니다.

Daum Trends처럼 이미지 3장이 글의 핵심 산출물인 파이프라인은 wrapper 단계에서 이미지 파일 수를 먼저 검증하고, 공개 페이지 figure 검증이 필요할 때만 `REQUIRE_PUBLIC_IMAGE_FIGURES=3`을 명시합니다. 이미지가 선택 사항인 글(OpenClaw 릴리즈 노트, 단순 공지 등)은 기본값 그대로 두면 이미지 개수로 hard fail 하지 않습니다.

## 자동 처리 흐름

1. 발행 잠금 후 제한 시간 내 실제 CDP attach (실패 시 읽기 전용 진단 후 중단)
2. 새 글 페이지 열기
3. 로그인 페이지로 redirect되면 같은 blog/CDP 포트로 `login.sh` 세션 복구 시도
4. helper JS 주입
5. 카테고리와 제목 입력
6. 본문 HTML 삽입 및 TinyMCE 저장 동기화
7. inline 이미지 marker 처리
8. 배너 업로드
9. OG 카드 생성과 cleanup
10. 대표이미지 설정 (`daum-trends` 템플릿은 첫 non-comic inline 첨부를 결정적으로 선택하고, 대상을 못 찾으면 발행 중단 — 만화 fallback 금지)
11. 태그 등록
12. 중복 제목 preflight(RSS/관리글)
13. 공개/비공개 발행
14. 최신 글 확인 및 공개 페이지 검증
15. 결과와 해당 실행의 증거 기록 후 실행 소유 에디터 탭 정리

성공 시 마지막 줄에 JSON을 출력합니다.

```json
{"success":true,"url":"https://.../manage/posts/","postUrl":"https://blog.tistory.com/123","postId":"123"}
```

실패 시 `success:false` JSON을 출력하고 non-zero로 종료합니다.

`login.sh`, `publish-post.sh`, 레거시 `publish.sh`는 현재 실행에서 직접 연 탭의 CDP target ID를 생성 직후 기록합니다. 정상 종료, `SystemExit`, 예외에서 필요한 작업과 증거 기록을 마친 뒤 해당 탭의 종료를 시도합니다. 현재 발행기의 관리 목록·gap 검사 탭은 각각 조회가 끝날 때 정리합니다. 레거시가 재사용한 탭과 기존 사용자 탭, 공유 브라우저와 context는 열어 둡니다.

정리 worker는 탭당 **최대 5초** 동안 캡처한 ID가 목록의 유일한 page인지 확인하고 해당 ID에만 1회 종료를 요청합니다. 이후 유효한 CDP 목록에서 소멸을 확인하면 종료를 기록합니다. ID 누락·종류 불일치·목록 오류·종료 응답만 수신·시간 초과는 고정된 `Run tab cleanup: closure unconfirmed` 메시지로 기록합니다. 탭 선택은 캡처한 ID에만 의존합니다. 로그인 도구를 호출하기 직전에는 소멸 확인이 필수입니다. 그 외 사후 정리 결과는 발행 JSON, 종료 코드, 재시도 판단에 영향을 주지 않습니다. 강제 종료로 Python 정리 코드가 실행되지 않거나 CDP 전송이 끊기면 탭이 남을 수 있습니다.

## 본문 HTML 작성 규칙

- 단락은 `<p data-ke-size="size16">...</p>` 사용
- OG 카드 위치는 `<p data-og-placeholder="https://example.com">&#8203;</p>` 사용
- inline 이미지 위치는 `<p data-image-marker="trend-image-1">&#8203;</p>` 같은 marker 사용
- 구분선은 `<hr contenteditable="false" data-ke-type="horizontalRule" data-ke-style="style1">` 사용
- 외부 이미지 URL 직접 삽입보다 로컬 파일 업로드 후 Tistory CDN URL 사용을 권장

## 전제 조건

- Chrome CDP에 Playwright가 attach 가능한 상태
- 티스토리 로그인 세션 또는 `login.sh`로 복구 가능한 자격증명
- Python 3 + Playwright
- Node.js 18+ (배너 생성 스크립트 사용 시)

### CDP 연결 preflight와 실패 진단

현재 `publish-post.sh`는 발행 잠금을 획득한 뒤, 에디터 탭 생성·로그인 복구 전에 실제 `connect_over_cdp`를 한 번 수행합니다. 기본 제한 시간은 **15000ms**이며 `--cdp-connect-timeout-ms N` 또는 `TISTORY_CDP_CONNECT_TIMEOUT_MS`로 **1000~60000ms** 범위에서 설정합니다(CLI 우선). 로그인 복구가 필요한 경우에만 발행기 연결을 종료하고 도구가 끝난 뒤 같은 제한으로 새로 연결합니다. HTTP `/json/version` 응답이나 target 목록만으로 연결 성공을 판정하지 않습니다.

실패하면 `CDP stage=attach status=failed duration_ms=... timeout_ms=... reason=...`을 기록합니다. `timeout_ms`는 실제 호출에 적용한 제한 시간입니다. `reason`에는 다음 고정 코드 중 하나만 남깁니다.

| 코드 | 판정 기준 |
| --- | --- |
| `timeout` | 호출자가 지정한 Playwright `TimeoutError`입니다. 예외 문구보다 우선합니다. |
| `chrome_init_refused` | Chrome이 브라우저 컨텍스트 관리를 지원하지 않아 초기화 중 `Browser.setDownloadBehavior` 요청을 거부했습니다. |
| `transport_disconnected` | WebSocket 종료나 연결 재설정 등 전송 중단이 확인됐습니다. |
| `http_rejected` | CDP 주소 조회 또는 WebSocket 핸드셰이크에서 HTTP 4xx·5xx 응답이 확인됐습니다. |
| `other` | 문구가 모호하거나 알려진 형식과 일치하지 않거나 예외를 문자열로 변환할 수 없습니다. |

사유는 진단에만 사용합니다. 연결을 재시도하지 않고 `scripts/cdp_preflight.py`의 별도 진단 프로세스를 **총 5초**까지만 실행한 뒤 `{"success": false, "error": "publish/cdp-attach-failed"}`로 중단합니다. 성공 로그에도 연결 단계와 호출 소요 시간을 기록합니다.

- `/json/list` 조회는 최대 750ms, 응답 크기는 256KiB, 진단 대상은 목록 순서대로 최대 8개입니다. 초과 대상 수를 기록합니다.
- 목록 조회에 실패하면 `stage=target_list status=unknown`에 조회 자체의 `duration_ms`와 고정 사유를 기록하고 대상 진단을 건너뜁니다. 사유는 `timeout`(전송 오류에 감싸진 시간 초과 포함), `transport_error`, `http_error`, `oversize`, `invalid_json`(디코딩 실패 포함), `invalid_shape`, `list_unavailable`(기타 오류) 중 하나입니다. attach와 목록 조회의 실패 소요 시간은 0~60000ms 정수로 제한합니다.
- 선택 모듈 `websocket-client`가 이미 있으면 page target의 **직접 WebSocket 채널**에서 상수 `1`만 평가합니다. Playwright의 실패한 전체 브라우저 연결이나 비공개 API에 의존하지 않습니다. 새 필수 의존성이나 자동 설치는 없습니다.
- target당 연결·평가 합계 최대 750ms이며 전체 5초 잔여 예산을 넘기지 않습니다. 별도 프로세스 제한이 모듈 import, HTTP 읽기, 전송 내부 지연도 제한합니다. 타임아웃 전 완료된 진단은 보존합니다.
- `responsive`: 직접 평가 응답을 확인함. `unresponsive`: 직접 채널 연결 후 평가 응답을 제한 시간 안에 받지 못함. 이는 관측 시점의 타임아웃이며 해당 탭이 전체 attach 실패의 원인이라는 증거는 아닙니다.
- `unknown`: 모듈 부재, 연결 실패, 평가 오류, 지원하지 않는 target 종류, 예산 소진 등으로 판정 불가. 빈 목록·목록 조회 성공·브라우저 HTTP/WS 응답도 탭 정상의 증거가 아닙니다.
- 로그는 단계·시간·제한된 target id/type·상태·고정 사유만 기록합니다. URL은 origin/path에도 비밀이 있을 수 있어 **전부 생략**합니다. 제목, query/fragment, WebSocket URL, 헤더, 쿠키, 저장소, 본문, 원시 예외와 임의 브라우저 메타데이터는 기록하지 않습니다.
- 기존 탭을 자동 종료·새로고침하거나 브라우저를 재시작하지 않습니다. 과거 newpost 탭을 URL로 골라 닫던 두 경로는 제거했습니다. 진단 실패는 원래 연결 오류를 대체하지 않으며 운영자 인터럽트는 그대로 전파합니다.

기존 발행 잠금·본문/이미지/OG/중복 검증과, `mk-review`/`daum-trends`의 검증 완료 실행이 자신이 만든 정확한 target만 정리하는 사후 처리를 유지합니다(위 정리 조건 참조). 이 연결 진단은 현재 발행기에만 적용합니다.

운영 사례에서는 건강한 연결 약 485ms, 테스트 탭 정체 시 3초 초과, 그 테스트 탭 종료 뒤 약 453ms가 관측되었습니다. **역사적 장애의 정확한 target은 식별되지 않았습니다.** 이 진단도 과거 원인을 소급 확정하지 않습니다.

## 템플릿 추가

`templates/` 아래에 워크플로우별 폴더를 추가합니다.

```
templates/my-template/
├── RUNBOOK.md
├── TEMPLATE.md
└── banner.js
```

## 라이선스

MIT
