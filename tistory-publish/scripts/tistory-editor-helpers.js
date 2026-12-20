/**
 * tistory-editor-helpers.js — 티스토리 에디터 조작 헬퍼
 *
 * 사용법: browser evaluate에서 이 스크립트의 함수들을 순서대로 호출
 *
 * 전제조건:
 *   - 티스토리 로그인 완료 상태
 *   - https://YOUR-BLOG.tistory.com/manage/newpost 페이지에 있어야 함
 *   - 대표이미지용 배너 파일이 로컬에 준비되어 있어야 함
 *
 * 순서:
 *   1. setCategory(categoryName) — 카테고리 선택
 *   2. setTitle(title)           — 제목 입력
 *   3. insertContent(html)       — 본문 HTML 삽입 (OG placeholder 포함)
 *   4. getOGPlaceholders()       — OG URL 목록 추출
 *   5. prepareOGPlaceholder(url) + Playwright Enter — OG 카드 생성
 *   6. setRepresentImageFromEditor() — 대표이미지 설정
 *   7. setTags(tags)             — 태그 입력
 *   8. clickComplete() → clickPublish() — 완료 → 발행
 */

// ============================================================
// 1. HTML 생성 헬퍼
// ============================================================

const TISTORY_HORIZONTAL_RULE = '<hr contenteditable="false" data-ke-type="horizontalRule" data-ke-style="style1">';

function ensureIntroArticleSeparator(html) {
  if (typeof html !== 'string') return html;

  const introMatch = html.match(/<h2\b[^>]*>\s*들어가며\s*<\/h2>/i);
  if (!introMatch || typeof introMatch.index !== 'number') return html;

  const introEnd = introMatch.index + introMatch[0].length;
  const afterIntro = html.slice(introEnd);
  const firstArticleHeadingIndex = afterIntro.search(/<h2\b/i);
  if (firstArticleHeadingIndex < 0) return html;

  const introBody = afterIntro.slice(0, firstArticleHeadingIndex);
  if (/<hr\b/i.test(introBody)) return html;

  return html.slice(0, introEnd) + introBody + TISTORY_HORIZONTAL_RULE + '\n' + afterIntro.slice(firstArticleHeadingIndex);
}

/**
 * 기사 배열로부터 전체 블로그 HTML을 생성
 *
 * @param {Object} params
 * @param {string} params.intro - 들어가며 본문 (여러 <p> 태그)
 * @param {Array} params.articles - [{title, url, body}] 배열
 *   - title: h2 제목
 *   - url: OG 카드로 변환할 URL
 *   - body: 본문 HTML (<p> 태그들)
 *   - comment: 선택 코멘트 본문
 *   - commentLabel: 선택 코멘트 라벨
 * @returns {string} 완성된 HTML
 */
function buildBlogHTML({ intro, articles }) {
  const HR = TISTORY_HORIZONTAL_RULE;
  const COMMENT_SPACER = '<p data-ke-size="size16">&nbsp;</p>';

  let html = '';

  // 들어가며
  html += '<h2 data-ke-size="size26">들어가며</h2>\n';
  html += intro + '\n';
  html += HR + '\n';

  // 각 기사 (코멘트는 각 기사 안에 포함)
  articles.forEach((article, i) => {
    html += `<h2 data-ke-size="size26">${article.title}</h2>\n`;
    // OG카드 자리: insertOGCard()로 에디터 네이티브 마크업 생성 (모바일 겹침 방지)
    // TinyMCE가 HTML 주석을 삭제할 수 있어서 data 속성 placeholder 사용
    html += `<p data-ke-size="size16" data-og-placeholder="${article.url}">&#8203;</p>\n`;
    html += article.body + '\n';
    // 코멘트: 각 기사 안에 삽입
    html += COMMENT_SPACER + '\n';
    html += `<p data-ke-size="size16"><b>${article.commentLabel || '코멘트'}</b> - ${article.comment}`;
    // 마지막 기사면 "끝." 붙이기
    if (i === articles.length - 1) {
      html += ' 끝.</p>\n';
    } else {
      html += '</p>\n';
      html += HR + '\n';
    }
  });

  return html;
}


// ============================================================
// 2. 에디터 조작 함수들
// ============================================================

/**
 * 카테고리 선택 (셀렉트 박스에서 이름으로 선택)
 * @param {string} name - 카테고리 이름
 */
function setCategory(name) {
  if (!name) return { success: false, error: 'category name required' };
  const select = document.getElementById('category');
  if (!select) return { success: false, error: 'category select not found' };

  // 정확 매칭 → 하위 카테고리 매칭("- OpenClaw" → "OpenClaw") → contains 매칭
  let option = Array.from(select.options).find(o => o.text.trim() === name);
  if (!option) {
    option = Array.from(select.options).find(o => o.text.replace(/^-\s*/, '').trim() === name);
  }
  if (!option) {
    option = Array.from(select.options).find(o => o.text.trim().includes(name));
  }
  if (!option) return { success: false, error: `category "${name}" not found`, available: Array.from(select.options).map(o => o.text.trim()) };

  select.value = option.value;
  select.dispatchEvent(new Event('change', { bubbles: true }));
  return { success: true, category: option.text.trim() };
}

/**
 * 제목 입력
 * @param {string} title - 글 제목
 */
function setTitle(title) {
  const titleEl = document.getElementById('post-title-inp');
  if (!titleEl) return { success: false, error: 'title input not found' };

  titleEl.textContent = title;
  titleEl.dispatchEvent(new Event('input', { bubbles: true }));
  return { success: true, title };
}

/**
 * TinyMCE에 data-ke 속성을 허용하도록 schema 등록
 * 반드시 setContent 전에 호출!
 */
function getSafeTinyEditor() {
  if (typeof tinymce === 'undefined' || !tinymce || !tinymce.activeEditor) return null;
  return tinymce.activeEditor;
}

function registerSchema() {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.schema) {
    return 'schema skipped: tinymce unavailable';
  }
  const schema = editor.schema;
  schema.addValidElements('hr[contenteditable|data-ke-type|data-ke-style]');
  return 'schema registered';
}

/**
 * HTML 본문을 에디터에 삽입
 * CodeMirror + TinyMCE 양쪽 모두 설정
 *
 * @param {string} html - 삽입할 HTML
 */
function insertContent(html) {
  // 1. schema 등록 (data-ke 속성 보존)
  const schemaStatus = registerSchema();
  const normalizedHtml = ensureIntroArticleSeparator(html);

  // 2. TinyMCE에 설정 (비주얼 에디터), 가능할 때만
  const editor = getSafeTinyEditor();
  let content = normalizedHtml;
  if (editor) {
    editor.setContent(normalizedHtml);
    editor.setDirty(true);
    editor.fire('change');
    editor.save(); // → hidden textarea에 동기화
    content = editor.getContent();
  }

  // 3. CodeMirror에 설정 (저장 시 원본 소스)
  const cm = document.querySelector('.CodeMirror');
  if (cm && cm.CodeMirror) {
    cm.CodeMirror.setValue(content);
  }

  // 4. hidden textarea 직접 업데이트 (안전장치)
  document.querySelectorAll('textarea').forEach(t => {
    if (t.value.length > 5000 || !t.value) t.value = content;
  });

  // 5. 검증
  const style1Count = (content.match(/data-ke-style="style1"/g) || []).length;
  const hrCount = (content.match(/<hr[^>]*>/gi) || []).length;

  return {
    success: true,
    schemaStatus,
    tinymceReady: !!editor,
    style1Count,
    hrCount,
    introSeparatorInserted: normalizedHtml !== html,
    contentLength: content.length
  };
}

/**
 * 에디터 내 이미지에 alt 텍스트 설정 (SEO: 이미지 검색 유입 + 접근성)
 * 배너 업로드 직후 호출 — 업로드된 이미지는 alt가 비어 있음
 *
 * @param {string} alt - alt 텍스트 (예: "OpenClaw 2026.6.10 릴리즈 노트 요약 배너")
 * @param {number} index - 대상 이미지 인덱스 (기본: 0 = 첫 번째/배너)
 */
function setImageAlt(alt, index = 0) {
  const editor = getSafeTinyEditor();
  if (!editor) return { success: false, error: 'tinymce unavailable' };
  const imgs = editor.getBody().querySelectorAll('img');
  if (!imgs.length || index >= imgs.length) {
    return { success: false, error: `no image at index ${index} (count: ${imgs.length})` };
  }
  const img = imgs[index];
  img.setAttribute('alt', alt);
  editor.setDirty(true);
  editor.save();
  return { success: true, index, alt, src: (img.src || '').slice(0, 100) };
}

/**
 * 업로드 직후 새로 추가된 이미지에 alt 텍스트 설정.
 * 기존 본문/inline 이미지의 alt를 배너 alt로 덮지 않도록 filename → 업로드 전 count → 마지막 이미지 순으로 찾는다.
 */
function setImageAltForUploadedImage(alt, filename = '', previousCount = 0) {
  const editor = getSafeTinyEditor();
  if (!editor) return { success: false, error: 'tinymce unavailable' };
  const imgs = Array.from(editor.getBody().querySelectorAll('img'));
  if (!imgs.length) return { success: false, error: 'no images in editor' };

  const basename = String(filename || '').split(/[\\/]/).pop();
  let img = null;
  if (basename) {
    img = imgs.find((candidate) => {
      const dataFilename = candidate.getAttribute('data-filename') || '';
      const src = candidate.getAttribute('src') || '';
      let decodedSrc = src;
      try { decodedSrc = decodeURIComponent(src); } catch (_) {}
      return dataFilename === basename || decodedSrc.includes(basename);
    });
  }
  if (!img && previousCount >= 0 && previousCount < imgs.length) {
    img = imgs[previousCount];
  }
  if (!img) {
    img = imgs[imgs.length - 1];
  }

  img.setAttribute('alt', alt);
  const index = imgs.indexOf(img);
  editor.setDirty(true);
  editor.fire('change');
  editor.save();
  return { success: true, index, alt, filename: basename, previousCount, src: (img.src || '').slice(0, 100) };
}

/**
 * 완료 버튼 클릭 → 발행 다이얼로그 열기
 */
function clickComplete() {
  const btns = document.querySelectorAll('button');
  for (const btn of btns) {
    if (btn.textContent.trim() === '완료') {
      btn.click();
      return 'clicked 완료';
    }
  }
  return 'button not found';
}

/**
 * 공개 발행 버튼 클릭 (발행 다이얼로그에서)
 */
function clickPublish() {
  // 공개 라디오 선택 확인
  const publicRadio = document.querySelector('input[type="radio"][value="20"], input[type="radio"]');
  // 공개 발행 버튼 클릭 시도
  const publishBtn = document.querySelector('.btn_publish');
  if (publishBtn) {
    publishBtn.click();
    return 'clicked .btn_publish';
  }
  const btns = document.querySelectorAll('button');
  for (const btn of btns) {
    if (btn.textContent.includes('공개 발행')) {
      btn.click();
      return 'clicked 공개 발행';
    }
  }
  return 'publish button not found';
}

function robustClick(el) {
  if (!el) return false;
  try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
  try { el.focus(); } catch (e) {}
  const events = [
    ['pointerdown', PointerEvent],
    ['mousedown', MouseEvent],
    ['pointerup', PointerEvent],
    ['mouseup', MouseEvent],
    ['click', MouseEvent],
  ];
  for (const [type, Ctor] of events) {
    try {
      el.dispatchEvent(new Ctor(type, { bubbles: true, cancelable: true, composed: true, button: 0 }));
    } catch (e) {}
  }
  try { el.click(); } catch (e) {}
  return true;
}

function getPublishState() {
  const buttons = Array.from(document.querySelectorAll('button'));
  const dialog = document.querySelector('[role="dialog"]');
  const completeBtn = buttons.find(b => b.textContent.trim() === '완료');

  // 공개 발행 버튼 — 다양한 텍스트 패턴 허용
  const PUBLISH_PATTERNS = ['공개 발행', '발행', '공개발행', '발행하기', 'Publish'];
  const publishBtn = buttons.find(b => {
    const t = b.textContent.trim();
    return PUBLISH_PATTERNS.some(p => t === p || t.includes(p));
  });

  // 공개 라디오/버튼
  const publicEl = Array.from(document.querySelectorAll('[role="dialog"] input[type="radio"], [role="dialog"] label, [role="dialog"] .item_radio, [role="dialog"] .btn_public')).find(el => {
    return (el.textContent || '').trim().startsWith('공개') || el.value === '20' || el.getAttribute('data-value') === '20';
  });

  // 다이얼로그 내 버튼 목록 (디버그용)
  const dialogBtns = dialog ? Array.from(dialog.querySelectorAll('button')).map(b => b.textContent.trim()) : [];

  return {
    url: location.href,
    hasDialog: !!dialog,
    hasCompleteButton: !!completeBtn,
    hasPublishButton: !!publishBtn,
    publishButtonText: publishBtn ? publishBtn.textContent.trim() : null,
    publicChecked: !!(publicEl && (publicEl.checked !== false)),
    dialogButtons: dialogBtns,
    dialogTitle: dialog ? dialog.textContent.slice(0, 80) : '',
  };
}

function openPublishDialog(maxTries = 5) {
  for (let i = 0; i < maxTries; i++) {
    if (document.querySelector('[role="dialog"]')) {
      return { success: true, step: 'dialog-already-open', tries: i + 1, state: getPublishState() };
    }
    const btn = Array.from(document.querySelectorAll('button')).find(b => b.textContent.trim() === '완료');
    if (!btn) {
      return { success: false, error: 'complete button not found', tries: i + 1, state: getPublishState() };
    }
    robustClick(btn);
  }
  return { success: !!document.querySelector('[role="dialog"]'), step: 'after-clicks', tries: maxTries, state: getPublishState() };
}

function ensurePublicAndPublish(maxTries = 5) {
  const PUBLISH_PATTERNS = ['공개 발행', '발행', '공개발행', '발행하기', 'Publish'];

  for (let i = 0; i < maxTries; i++) {
    // 공개 라디오/버튼 선택 (다이얼로그 내부 한정)
    const dialog = document.querySelector('[role="dialog"]');
    if (dialog) {
      const publicTarget = Array.from(dialog.querySelectorAll('input[type="radio"], label, .item_radio, button, div')).find(el => {
        const t = (el.textContent || '').trim();
        return t.startsWith('공개') && !t.includes('비공개') && !t.includes('공개 발행');
      });
      if (publicTarget) robustClick(publicTarget);
    }

    // 발행 버튼 — 모든 버튼에서 패턴 매칭
    const allBtns = Array.from(document.querySelectorAll('button'));
    const publishBtn = allBtns.find(b => {
      const t = b.textContent.trim();
      return PUBLISH_PATTERNS.some(p => t === p || t.includes(p));
    });

    if (!publishBtn) {
      const state = getPublishState();
      if (i === maxTries - 1) {
        return { success: false, error: 'publish button not found', tries: i + 1, state };
      }
      continue;
    }
    robustClick(publishBtn);
  }
  return { success: true, step: 'publish-clicked', tries: maxTries, state: getPublishState() };
}


// ============================================================
// 3. 대표이미지 설정
// ============================================================

/**
 * 에디터 iframe 내 첫 번째 이미지를 클릭하고 대표이미지 버튼 활성화
 * (이미지는 미리 클립보드 붙여넣기로 삽입되어 있어야 함)
 */
function setRepresentImage() {
  // iframe 내 첫 번째 figure > img 클릭
  const iframe = document.querySelector('iframe');
  if (!iframe) return 'no iframe';

  const img = iframe.contentDocument.querySelector('figure img');
  if (!img) return 'no image in editor';

  img.click();

  // main document에서 대표이미지 버튼 찾기
  setTimeout(() => {
    const repBtn = document.querySelector('.mce-represent-image-btn');
    if (repBtn) {
      repBtn.click();
      return 'represent image set';
    }
  }, 500);

  return 'image clicked, waiting for represent button';
}


// ============================================================
// 4. 이미지 테두리 적용
// ============================================================

/**
 * 이미지 편집 → 테두리 → 아래에서 4번째 스타일 선택 → 완료
 * (이미지가 선택된 상태에서 호출)
 */
function applyImageBorder() {
  // 1. 인라인 툴바에서 "이미지 편집" 클릭
  const editBtns = document.querySelectorAll('.mce-inline-toolbar-grp button');
  for (const btn of editBtns) {
    if (btn.textContent.includes('이미지 편집') || btn.getAttribute('aria-label')?.includes('편집')) {
      btn.click();
      break;
    }
  }

  // 2~4는 타이밍 이슈로 별도 호출 필요
  return 'edit mode opened - call selectBorderStyle() next after 1s delay';
}

function selectBorderStyle() {
  // "테두리" 탭 클릭
  const tabs = document.querySelectorAll('nav li a.link_gnb');
  for (const tab of tabs) {
    if (tab.textContent.includes('테두리')) {
      tab.click();
      break;
    }
  }

  setTimeout(() => {
    // 아래에서 4번째 스타일 선택
    const items = document.querySelectorAll('button.cont_img');
    if (items.length >= 4) {
      items[items.length - 4].click();
    }

    setTimeout(() => {
      // 완료 버튼
      const doneBtn = document.querySelector('[role="contentinfo"] button');
      if (doneBtn) doneBtn.click();
    }, 500);
  }, 500);

  return 'border style selection initiated';
}


// ============================================================
// 5. OG 링크 카드 생성
// ============================================================

/**
 * URL을 에디터에 삽입하고 Enter를 쳐서 OG 카드 자동 생성
 *
 * @param {string} url - 기사 URL
 * @param {Element} editor - tinymce editor instance
 */
/**
 * insertContent() 후 호출: data-og-placeholder 요소를 찾아 OG 카드 URL 목록 반환
 * 이 목록을 순서대로 insertOGCard()에 넘기면 됨
 */
function getOGPlaceholders() {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) return [];
  const placeholders = editor.getBody().querySelectorAll('[data-og-placeholder]');
  return Array.from(placeholders).map(el => el.getAttribute('data-og-placeholder'));
}

/**
 * getOGPlaceholderEntries() — placeholder별 URL과, 같은 트렌드 항목이 실어 온
 * Daum 다음 기사 폴백 후보 목록을 함께 반환.
 *
 * data-og-fallback-urls는 공백 구분 URL 목록이며 뉴스 placeholder에만 붙는다
 * (커뮤니티 placeholder는 항상 빈 후보). 속성이 없거나 파싱할 수 없으면 빈
 * 후보로 처리한다. 후보 URL의 적격성은 발행기가 다시 검사한다.
 */
function getOGPlaceholderEntries(daum = false) {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) return [];
  const selector = daum ? 'h2, [data-og-placeholder]' : '[data-og-placeholder]';
  const entries = [];
  let newsSlot = false;
  for (const el of editor.getBody().querySelectorAll(selector)) {
    // 각 이슈의 첫 카드만 뉴스다. 이후 커뮤니티·프로필은 CP 후보를 쓸 수 없다.
    if (daum && el.tagName === 'H2' && !el.hasAttribute('data-og-placeholder')) {
      newsSlot = !!el.textContent.trim();
      continue;
    }
    const entry = { url: el.getAttribute('data-og-placeholder'), fallbackUrls: [] };
    try {
      const raw = el.getAttribute('data-og-fallback-urls') || '';
      entry.fallbackUrls = raw.split(/\s+/).filter(Boolean);
      // CP 후보는 생성기가 쓰는 단일 ASCII 공백 구분만 허용한다.
      if (daum) {
        // 숫자 ID 중간의 공백을 URL 구분자로 오인하지 않는다.
        entry.cpFallbackAllowed = newsSlot && raw === entry.fallbackUrls.join(' ')
          && !entry.fallbackUrls.some(token => /^[0-9]+$/.test(token));
      }
    } catch (e) {
      entry.fallbackUrls = [];
    }
    entries.push(entry);
    newsSlot = false;
  }
  return entries;
}

/**
 * 특정 placeholder를 찾아서 커서를 거기로 이동시킨 뒤 OG 카드 삽입
 * @param {string} url - 기사 URL (data-og-placeholder 값과 매칭)
 */
/**
 * prepareOGPlaceholder(url) — placeholder를 URL 텍스트로 교체 + 커서 배치
 *
 * 전략 (v3 — 2026-02-27):
 *   이 함수는 URL 텍스트 삽입 + 커서 배치만 함.
 *   Enter 키는 Playwright browser(press Enter)로 별도 입력해야 OG 파서가 트리거됨.
 *   (JS dispatchEvent/execCommand로는 isTrusted=false → Tistory OG 파서 무반응)
 *
 * 사용법 (런북 4단계):
 *   1. evaluate: prepareOGPlaceholder(url)  ← 커서 배치
 *   2. browser: press Enter (Playwright)     ← 진짜 Enter → OG 카드 생성
 *   3. 2~3초 대기
 *   4. evaluate: verifyOGCard(url)           ← OG 카드 렌더 확인
 *
 * @param {string} url - 기사 URL (data-og-placeholder 값과 매칭)
 * @returns {object} { success, url, editorFocused }
 */
function prepareOGPlaceholder(url) {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) return { success: false, error: 'tinymce unavailable' };
  const placeholder = editor.getBody().querySelector(`[data-og-placeholder="${url}"]`);
  if (!placeholder) return { success: false, error: `placeholder not found for ${url}` };

  // 1. placeholder를 URL 전용 <p>로 교체 (인접 <p> 보존)
  const newP = editor.dom.create('p', { 'data-ke-size': 'size16' }, url);
  newP.setAttribute('data-og-url-pending', url);
  editor.dom.replace(newP, placeholder);

  // 2. 커서를 URL 텍스트 끝으로 이동
  const range = editor.dom.createRng();
  const textNode = newP.firstChild;
  if (textNode) {
    range.setStart(textNode, textNode.length);
    range.setEnd(textNode, textNode.length);
    editor.selection.setRng(range);
  }

  // 3. 에디터에 포커스 (Playwright Enter가 에디터로 가도록)
  editor.focus();

  return {
    success: true,
    url,
    editorFocused: true,
    note: 'Cursor placed at end of URL text. Now press Enter via Playwright browser tool.'
  };
}

/**
 * prepareOGRetry(fromUrl, toUrl) — 실패한 OG 시도의 pending 문단을 재사용해
 * 같은 URL 재시도(fromUrl === toUrl) 또는 확정된 DCInside 짝 URL 폴백을 준비.
 * prepareOGPlaceholder()처럼 커서 배치까지만 하고 Enter는 Playwright가 입력한다.
 *
 * Enter가 pending 문단을 분할해 같은 속성의 빈 복제 문단을 남길 수 있으므로,
 * 텍스트가 남아 있는 문단을 대상으로 삼고 빈 복제는 제거한다.
 */
function prepareOGRetry(fromUrl, toUrl) {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) return { success: false, error: 'tinymce unavailable' };
  const body = editor.getBody();
  const pendings = Array.from(body.querySelectorAll(`[data-og-url-pending="${fromUrl}"]`));
  const pending = pendings.find(p => (p.textContent || '').trim()) || pendings[0];
  if (!pending) return { success: false, error: `pending paragraph not found for ${fromUrl}` };
  pendings.forEach(p => { if (p !== pending) p.remove(); });

  pending.textContent = toUrl;
  pending.setAttribute('data-og-url-pending', toUrl);

  const range = editor.dom.createRng();
  const textNode = pending.firstChild;
  if (textNode) {
    range.setStart(textNode, textNode.length);
    range.setEnd(textNode, textNode.length);
    editor.selection.setRng(range);
  }
  editor.focus();

  return { success: true, fromUrl, toUrl, editorFocused: true };
}

/**
 * convertPendingToPlainLink(url) — 확정 실패(두 시도 모두 HTTP 500 + scrap
 * code 40009, 적격 Daum 후보 없음)한 OG pending 문단을 일반 출처 하이퍼링크로
 * 변환한다. daum-trends bounded 폴백 전용 — publish 엔진이 확정/적격성 판정을
 * 끝낸 뒤에만 호출한다. 카드가 렌더된 것처럼 위장하지 않는다.
 *
 * prepareOGRetry와 같은 규칙으로 텍스트가 남은 pending 문단을 재사용하고 빈
 * Enter-split 복제는 제거한다. 변환 후 data-og-url-pending을 제거하고 내구성
 * marker data-og-plain-link를 남겨 cleanupOGResiduals가 보존하게 한다.
 * (tistory-editor-helpers.js / tistory-publish.js 양쪽 동일 소스 유지)
 */
function convertPendingToPlainLink(url) {
  const editor = (typeof tinymce !== 'undefined' && tinymce && tinymce.activeEditor) ? tinymce.activeEditor : null;
  if (!editor || !editor.getBody) return { success: false, error: 'tinymce unavailable' };
  if (!url || typeof url !== 'string') return { success: false, error: 'url required' };
  const body = editor.getBody();
  const pendings = Array.from(body.querySelectorAll(`[data-og-url-pending="${url}"]`));
  const pending = pendings.find(p => (p.textContent || '').trim()) || pendings[0];
  if (!pending) return { success: false, error: `pending paragraph not found for ${url}` };
  pendings.forEach(p => { if (p !== pending) p.remove(); });

  // 원본(정규화/인코딩된) URL을 그대로 href와 앵커 텍스트로 사용한다 —
  // 눈에 보이는 명확한 출처 표기이며 다른 출처로 대체하지 않는다.
  const anchor = editor.dom.create('a', {
    href: url,
    target: '_blank',
    rel: 'noopener noreferrer',
  });
  anchor.textContent = url;
  pending.textContent = '';
  pending.appendChild(anchor);
  pending.removeAttribute('data-og-url-pending');
  pending.setAttribute('data-og-plain-link', url);

  editor.setDirty(true);
  editor.save();

  return {
    success: true,
    url,
    href: anchor.getAttribute('href'),
    marker: 'data-og-plain-link',
    duplicatesRemoved: pendings.length - 1,
  };
}

/**
 * verifyOGPlainLink(url) — convertPendingToPlainLink 결과를 재조회로 검증.
 * marker 문단이 정확히 1개이고, 그 안의 앵커가 href === url, target=_blank,
 * rel에 noopener/noreferrer를 모두 갖고, pending 속성이 사라졌을 때만
 * found=true. publish 엔진은 found=false면 발행 전에 중단한다.
 * (tistory-editor-helpers.js / tistory-publish.js 양쪽 동일 소스 유지)
 */
function verifyOGPlainLink(url) {
  const editor = (typeof tinymce !== 'undefined' && tinymce && tinymce.activeEditor) ? tinymce.activeEditor : null;
  if (!editor || !editor.getBody) return { found: false, error: 'tinymce unavailable' };
  const nodes = Array.from(editor.getBody().querySelectorAll(`[data-og-plain-link="${url}"]`));
  const summary = { found: false, markerCount: nodes.length, href: null, target: null, rel: null };
  if (nodes.length !== 1) return summary;
  const node = nodes[0];
  const anchor = node.querySelector && node.querySelector('a[href]');
  if (!anchor) return summary;
  summary.href = anchor.getAttribute('href');
  summary.target = anchor.getAttribute('target');
  summary.rel = anchor.getAttribute('rel') || '';
  const pendingGone = !(node.getAttribute && node.getAttribute('data-og-url-pending'));
  summary.found = summary.href === url
    && summary.target === '_blank'
    && summary.rel.includes('noopener')
    && summary.rel.includes('noreferrer')
    && pendingGone;
  return summary;
}

function normalizeOGUrl(url) {
  if (!url || typeof url !== 'string') return '';
  try {
    const base = window.location && window.location.href;
    const parsed = new URL(url, base);
    parsed.hash = '';
    return parsed.href.replace(/\/$/, '');
  } catch (e) {
    return url.trim().replace(/\/$/, '');
  }
}

/**
 * dcinsidePairedOGUrl(url) — DCInside 모바일/데스크톱 게시글 URL의 엄격한 짝을 계산
 *
 * 티스토리 scrap은 모바일 URL을 성공적으로 처리하면서 카드에는 데스크톱
 * canonical URL을 넣을 수 있으므로, 정확한 게시글 짝만 같은 글로 인정한다.
 *   - https://m.dcinside.com/board/<gallery>/<post-number>
 *   - https://gall.dcinside.com/board/view/?id=<gallery>&no=<post-number>
 * 그 외(검색/목록/mini 라우트, query/fragment 변형, 다른 호스트)는 null.
 */
function dcinsidePairedOGUrl(url) {
  if (!url || typeof url !== 'string') return null;
  let parsed;
  try {
    parsed = new URL(url.trim());
  } catch (e) {
    return null;
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
  const host = parsed.hostname.toLowerCase();
  if (host === 'm.dcinside.com') {
    if (parsed.search || parsed.hash) return null;
    const match = parsed.pathname.match(/^\/board\/([A-Za-z0-9_-]+)\/([0-9]+)\/?$/);
    if (!match) return null;
    return `https://gall.dcinside.com/board/view/?id=${match[1]}&no=${match[2]}`;
  }
  if (host === 'gall.dcinside.com') {
    if (parsed.hash) return null;
    if (parsed.pathname.replace(/\/$/, '') !== '/board/view') return null;
    const keys = Array.from(new Set(Array.from(parsed.searchParams.keys()))).sort();
    if (keys.join(',') !== 'id,no') return null;
    const ids = parsed.searchParams.getAll('id');
    const nos = parsed.searchParams.getAll('no');
    if (ids.length !== 1 || nos.length !== 1) return null;
    if (!/^[A-Za-z0-9_-]+$/.test(ids[0]) || !/^[0-9]+$/.test(nos[0])) return null;
    return `https://m.dcinside.com/board/${ids[0]}/${nos[0]}`;
  }
  return null;
}

function getOGCardElements(body) {
  const candidates = Array.from(body.querySelectorAll(
    'figure[data-ke-type="opengraph"], .og-container, [data-og-host]'
  ));
  const cards = [];
  candidates.forEach(candidate => {
    const card = candidate.closest && candidate.closest('figure[data-ke-type="opengraph"]')
      ? candidate.closest('figure[data-ke-type="opengraph"]')
      : candidate;
    if (!cards.includes(card)) cards.push(card);
  });
  return cards;
}

function getOGCardSourceUrl(card) {
  const sourceNode = card.querySelector && card.querySelector(
    '[data-og-source-url], [data-og-url], [data-source-url], a[href]'
  );
  const sourceUrl = card.getAttribute('data-og-source-url')
    || card.getAttribute('data-og-url')
    || card.getAttribute('data-source-url')
    || (sourceNode && (
      sourceNode.getAttribute('data-og-source-url')
      || sourceNode.getAttribute('data-og-url')
      || sourceNode.getAttribute('data-source-url')
      || sourceNode.getAttribute('href')
    ))
    || '';
  return sourceUrl;
}

function getOGCardStatus(url) {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) {
    return { found: false, ogCardCount: 0, cards: [], note: 'tinymce unavailable' };
  }
  const expectedUrl = normalizeOGUrl(url);
  // 모바일 URL scrap 성공 시 카드가 데스크톱 canonical URL을 담을 수 있어
  // 엄격한 DCInside 짝은 같은 글로 인정한다. 그 외 URL은 기존 정규화-일치 그대로.
  const pairedDCUrl = dcinsidePairedOGUrl(url);
  const expectedPairedUrl = pairedDCUrl ? normalizeOGUrl(pairedDCUrl) : '';
  const cards = getOGCardElements(editor.getBody()).map((card, index) => {
    const sourceUrl = getOGCardSourceUrl(card);
    const normalizedSource = normalizeOGUrl(sourceUrl);
    return {
      index: index + 1,
      sourceUrl,
      title: card.getAttribute('data-og-title') || '',
      matched: normalizedSource === expectedUrl
        || (!!expectedPairedUrl && normalizedSource === expectedPairedUrl),
    };
  });

  return {
    found: cards.some(card => card.matched),
    ogCardCount: cards.length,
    cards,
  };
}

/**
 * verifyOGCard(url) — OG 카드가 렌더됐는지 확인 + URL 텍스트 잔여물 정리
 * prepareOGPlaceholder() + Playwright Enter 후 2~3초 대기 뒤 호출
 *
 * @param {string} url - 확인할 URL
 * @returns {object} { found, ogCardCount, cleaned }
 */
function verifyOGCard(url) {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) {
    return { found: false, ogCardCount: 0, cleaned: false, note: 'tinymce unavailable' };
  }
  const body = editor.getBody();

  // OG 카드 확인. 반드시 현재 URL과 매칭되는 카드가 있어야 성공이다.
  const status = getOGCardStatus(url);

  // URL 텍스트 잔여물 정리
  let cleaned = false;
  const pending = body.querySelector(`[data-og-url-pending="${url}"]`);
  if (pending && status.found) {
    const text = pending.textContent.trim();
    if (text === url || text.startsWith('http')) {
      pending.remove();
      cleaned = true;
    } else {
      pending.innerHTML = pending.innerHTML.replace(url, '').trim();
      pending.removeAttribute('data-og-url-pending');
      if (!pending.textContent.trim()) { pending.remove(); cleaned = true; }
    }
  }

  return {
    found: status.found,
    ogCardCount: status.ogCardCount,
    cards: status.cards,
    cleaned,
    note: status.found ? 'OG card rendered successfully' : 'OG card NOT found for this URL — Enter may not have triggered'
  };
}

/**
 * replaceOGPlaceholder(url) — 하위호환용 래퍼 (v2 방식, JS-only)
 * ⚠️ 이 함수는 OG 파서 트리거가 안 될 수 있음 (isTrusted 이슈)
 * 가능하면 prepareOGPlaceholder() + Playwright Enter 조합 사용 권장
 */
function replaceOGPlaceholder(url) {
  const result = prepareOGPlaceholder(url);
  if (!result.success) return result.error;

  // fallback: execCommand으로 줄바꿈 시도 (OG 파서 트리거 안 될 수 있음)
  const editor = getSafeTinyEditor();
  if (!editor) return 'tinymce unavailable';
  editor.execCommand('mceInsertNewLine');

  setTimeout(() => {
    try { verifyOGCard(url); } catch (e) {}
  }, 2000);

  return `OG placeholder prepared for ${url}. execCommand fallback used — OG card may NOT render.`;
}

/**
 * OG 카드 삽입 후 검증: 남아있는 URL 텍스트 잔여물 정리 + 카드 수 확인
 * 모든 replaceOGPlaceholder() 호출 완료 후 3초 대기 뒤 호출
 *
 * @returns {object} { ogCards: number, pendingRemoved: number, rawUrlsRemoved: number }
 */
function cleanupOGResiduals() {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) {
    return { ogCards: 0, plainLinks: 0, pendingRemoved: 0, rawUrlsRemoved: 0, blankParasRemoved: 0, note: 'tinymce unavailable' };
  }
  const body = editor.getBody();

  // 1. 아직 남아있는 data-og-url-pending <p> 제거
  const pendings = body.querySelectorAll('[data-og-url-pending]');
  let pendingRemoved = 0;
  pendings.forEach(p => {
    const text = p.textContent.trim();
    if (!text || text.startsWith('http')) {
      p.remove();
      pendingRemoved++;
    } else {
      // URL만 제거하고 나머지 보존
      const url = p.getAttribute('data-og-url-pending');
      p.innerHTML = p.innerHTML.replace(url, '').trim();
      p.removeAttribute('data-og-url-pending');
      if (!p.textContent.trim()) { p.remove(); pendingRemoved++; }
    }
  });

  // 2. 본문에 남은 naked URL 텍스트 제거 (mk.co.kr 패턴)
  // 단, data-og-plain-link로 마킹된 확정 폴백 출처 링크 문단은 어떤 호스트든
  // (mk.co.kr 포함) 보존한다 — 마킹 없는 pending/naked 잔여물만 제거 대상.
  let rawUrlsRemoved = 0;
  const allPs = body.querySelectorAll('p');
  allPs.forEach(p => {
    if (p.getAttribute && p.getAttribute('data-og-plain-link')) return;
    const text = p.textContent.trim();
    if (/^https?:\/\/[^\s]+$/.test(text) && text.includes('mk.co.kr')) {
      p.remove();
      rawUrlsRemoved++;
    }
  });

  // 3. OG 카드 바로 다음에 생기는 빈 문단 제거 (&nbsp;, <br> 등)
  let blankParasRemoved = 0;
  const ogFigures = getOGCardElements(body);
  ogFigures.forEach(fig => {
    let next = fig.nextElementSibling;
    while (next && next.tagName === 'P') {
      const normalizedText = (next.textContent || '').replace(/[\u00a0\u200b\s]/g, '');
      const normalizedHtml = (next.innerHTML || '')
        .replace(/<br\s*\/?>/gi, '')
        .replace(/&nbsp;|&#160;|&#8203;/gi, '')
        .replace(/[\u00a0\u200b\s]/g, '')
        .trim();
      if (normalizedText === '' && normalizedHtml === '') {
        const toRemove = next;
        next = next.nextElementSibling;
        toRemove.remove();
        blankParasRemoved++;
        continue;
      }
      break;
    }
  });

  // 4. OG 카드 수 확인 + 마킹된 plain-link 출처 문단 수 (카드와 별도 집계)
  const ogCards = getOGCardElements(body).length;
  const plainLinks = body.querySelectorAll('[data-og-plain-link]').length;

  editor.setDirty(true);
  editor.save();

  return { ogCards, plainLinks, pendingRemoved, rawUrlsRemoved, blankParasRemoved };
}

function insertOGCard(url) {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) return 'tinymce unavailable';

  // 1) 반드시 블록 시작(새 문단)에서 URL을 넣는 걸 추천
  // URL 텍스트 삽입
  editor.execCommand('mceInsertContent', false, url);

  // 2) iframe body에 Enter 키 이벤트 디스패치 → OG 카드 생성 트리거
  const body = editor.getBody();
  ['keydown', 'keypress', 'keyup'].forEach(type => {
    body.dispatchEvent(new KeyboardEvent(type, {
      key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true
    }));
  });

  return 'URL inserted + Enter dispatched. Wait ~2s for OG card generation.';
}


// ============================================================
// 6. 태그 입력
// ============================================================

/**
 * 태그를 개별적으로 입력 + Enter로 등록
 * 티스토리 에디터의 #tagText input에 하나씩 넣고 Enter 쳐야 칩(chip)으로 등록됨
 *
 * @param {string[]} tags - 태그 배열 (예: ["OpenClaw", "릴리즈노트"])
 * @returns {Promise<object>} 결과
 */
async function setTags(tags) {
  const input = document.getElementById('tagText');
  if (!input) return { success: false, error: 'tagText input not found' };

  // nativeSetter: React/Tistory 라이브러리가 isTrusted 이벤트를 요구하므로
  // HTMLInputElement.prototype.value setter를 직접 호출해야 인식됨
  const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;

  const results = [];
  for (const tag of tags) {
    input.focus();

    // 네이티브 setter로 값 설정 → InputEvent 발생
    nativeSetter.call(input, tag);
    input.dispatchEvent(new InputEvent('input', {
      bubbles: true, cancelable: true, inputType: 'insertText', data: tag
    }));

    await new Promise(r => setTimeout(r, 200));

    // Enter 키 이벤트 (keydown + keypress + keyup)
    ['keydown', 'keypress', 'keyup'].forEach(type => {
      input.dispatchEvent(new KeyboardEvent(type, {
        key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true
      }));
    });

    await new Promise(r => setTimeout(r, 350));
    results.push(tag);
  }

  // 등록된 태그 칩 수 확인 (실제 DOM 셀렉터: 2026-02-22 확인)
  // 칩: .editor_tag .txt_tag  |  삭제 버튼: .editor_tag .txt_tag .btn_delete
  await new Promise(r => setTimeout(r, 400));
  const chips = document.querySelectorAll('.editor_tag .txt_tag');

  return {
    success: true,
    requested: tags.length,
    registered: chips.length,
    tags: results
  };
}

/**
 * 기존 태그 전부 삭제
 * @returns {object} 결과
 */
function clearTags() {
  // 실제 DOM 셀렉터: .editor_tag .txt_tag .btn_delete (2026-02-22 확인)
  const removeBtns = document.querySelectorAll('.editor_tag .txt_tag .btn_delete');
  let count = 0;
  removeBtns.forEach(btn => { btn.click(); count++; });
  return { success: true, removed: count };
}


// ============================================================
// 7. 배너 업로드
// ============================================================

// ---- v3 방식 (2026-02-27): Playwright upload 사용 ----
//
// 순서 (런북 5단계):
//   1. node mk-banner.js → /tmp/mk-banner-YYYY-MM-DD.jpg 생성
//   2. evaluate: openBannerUploadInput()  ← "첨부 → 사진" 클릭, input#openFile 활성화
//   3. browser(upload, paths=["/tmp/mk-banner-YYYY-MM-DD.jpg"])  ← Playwright가 파일 주입
//   4. Tistory가 자동으로 서버 업로드 (daumcdn.net URL)
//   5. evaluate: verifyBannerUpload()  ← 이미지 src 확인
//
// base64 청크 방식(v2)은 제거됨.

/**
 * "첨부 → 사진" 메뉴를 클릭해서 input#openFile을 활성화
 * Playwright upload 전에 호출 필수
 */
function openBannerUploadInput() {
  // 커서를 에디터 맨 위로 이동 (배너가 글 상단에 삽입되도록)
  try {
    const editor = getSafeTinyEditor();
    const body = editor?.getBody ? editor.getBody() : null;
    const firstChild = body.firstChild;
    if (firstChild) {
      editor.selection.setCursorLocation(firstChild, 0);
      editor.focus();
    }
  } catch (e) { /* ignore */ }

  // 첨부 버튼 찾기
  const attachBtn = document.querySelector('button[class*="attach"], .btn_file, [aria-label*="첨부"]');
  if (!attachBtn) {
    // 툴바 버튼 중에서 찾기
    const btns = document.querySelectorAll('.mce-toolbar button, .editor-toolbar button');
    for (const btn of btns) {
      if (btn.textContent.includes('첨부') || btn.getAttribute('aria-label')?.includes('첨부')) {
        btn.click();
        break;
      }
    }
  } else {
    attachBtn.click();
  }

  // 사진 메뉴아이템 클릭 (약간의 딜레이 후)
  return new Promise(resolve => {
    setTimeout(() => {
      const menuItems = document.querySelectorAll('[role="menuitem"], .mce-menu-item');
      for (const item of menuItems) {
        if (item.textContent.includes('사진')) {
          item.click();
          resolve({ success: true, note: 'Photo menu clicked. input#openFile should now be active. Use browser(upload) next.' });
          return;
        }
      }
      resolve({ success: false, error: 'Photo menu item not found' });
    }, 500);
  });
}

/**
 * 배너 업로드 후 이미지가 서버에 올라갔는지 확인
 * Playwright upload 후 2~3초 대기 뒤 호출
 */
function verifyBannerUpload() {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) return { success: false, error: 'tinymce unavailable' };
  const firstImg = editor.getBody().querySelector('img');
  if (!firstImg) return { success: false, error: 'no image in editor' };

  const src = firstImg.src;
  const isServer = src.startsWith('https://') && !src.includes('/manage');
  const isBlob = src.startsWith('blob:');
  const isData = src.startsWith('data:');

  return {
    success: isServer,
    src: src.substring(0, 120),
    isServer,
    isBlob,
    isData,
    width: firstImg.naturalWidth,
    height: firstImg.naturalHeight,
    note: isServer ? 'Banner uploaded to server successfully' :
          isBlob ? 'Still blob URL — server upload pending' :
          isData ? 'Still data URL — server upload failed' :
          'Unknown state'
  };
}

// ---- 하위호환: base64 청크 방식 (deprecated) ----

/**
 * @deprecated v3에서 Playwright upload로 대체됨. 하위호환용으로만 유지.
 */
function injectBannerChunk(chunk, isFirst = false) {
  if (isFirst) {
    window._b64 = chunk;
  } else {
    window._b64 = (window._b64 || '') + chunk;
  }
  return { ok: true, totalLength: window._b64 ? window._b64.length : 0 };
}

/**
 * window._b64에 누적된 base64를 이미지로 변환해 에디터에 삽입 + 서버 업로드
 *
 * 전략:
 *   A) TinyMCE images_upload_url이 설정된 경우 → FormData POST로 직접 업로드
 *   B) 없는 경우 → data URL로 에디터에 삽입 후 editorUpload.uploadImages() 호출
 *
 * @param {string} mimeType - MIME 타입 (기본: 'image/jpeg')
 * @returns {Promise<object>} 결과
 */
/**
 * [LEGACY] agent-browser 경로 전용. publish.sh(Playwright CDP)에서는 사용하지 않음.
 * base64 → Blob 변환은 브라우저 내 이미지 업로드를 위한 것으로, 악성 코드가 아닙니다.
 * See: https://developer.mozilla.org/en-US/docs/Web/API/atob
 */
async function uploadBannerFromWindow(mimeType = 'image/jpeg') {
  if (!window._b64 || window._b64.length === 0) {
    return { success: false, error: 'window._b64 is empty — inject chunks first' };
  }

  const editor = getSafeTinyEditor();
  if (!editor) return { success: false, error: 'no editor' };

  try {
    // base64 → Blob
    const byteStr = atob(window._b64);
    const bytes = new Uint8Array(byteStr.length);
    for (let i = 0; i < byteStr.length; i++) {
      bytes[i] = byteStr.charCodeAt(i);
    }
    const blob = new Blob([bytes], { type: mimeType });

    // A) 직접 업로드 시도 (TinyMCE upload URL 사용)
    const uploadUrl = editor.settings && editor.settings.images_upload_url;
    if (uploadUrl) {
      const fd = new FormData();
      fd.append('file', blob, 'banner.jpg');

      const resp = await fetch(uploadUrl, { method: 'POST', body: fd, credentials: 'include' });
      const data = await resp.json();
      const serverUrl = data.location || data.url || data.src || data.fileUrl;

      if (serverUrl) {
        const current = editor.getContent();
        editor.setContent(
          `<p data-ke-size="size16"><img src="${serverUrl}" width="1150" /></p>\n${current}`
        );
        editor.setDirty(true);
        editor.save();
        window._b64 = null;
        return { success: true, method: 'directUpload', url: serverUrl };
      }
    }

    // B) fallback: data URL 삽입 → uploadImages() 호출
    const dataUrl = `data:${mimeType};base64,${window._b64}`;
    const current = editor.getContent();
    editor.setContent(
      `<p data-ke-size="size16"><img src="${dataUrl}" width="1150" /></p>\n${current}`
    );
    editor.setDirty(true);

    // uploadImages()가 data URL img를 서버로 업로드하고 src 교체
    await new Promise(r => setTimeout(r, 500));
    const uploadResult = await editor.editorUpload.uploadImages();
    await new Promise(r => setTimeout(r, 2000));

    const firstImg = editor.getBody().querySelector('img');
    const finalUrl = firstImg ? firstImg.src : null;
    const uploaded = finalUrl && !finalUrl.startsWith('data:');

    window._b64 = null;
    return {
      success: uploaded,
      method: 'uploadImages',
      url: finalUrl,
      uploadResult,
      note: uploaded ? 'ok' : 'image may still be data URL — check editor'
    };

  } catch (e) {
    return { success: false, error: e.message };
  }
}

/**
 * 에디터 이미지를 대표이미지로 설정 (업로드 후 호출)
 *
 * 전략 (v3 — 2026-08-06):
 *   1. options.targetFilename이 있으면 data-filename/src 매칭으로 대상 이미지를 결정적으로 선택
 *      — 대상이 없으면 클릭 없이 실패 반환 (첫 이미지 fallback 금지)
 *   2. 없으면 기존과 동일하게 첫 번째 img 선택
 *   3. 대상 img 클릭 → 인라인 툴바 활성화
 *   4. 여러 셀렉터로 대표이미지 버튼 탐색 (main doc + iframe 모두)
 *   5. 못 찾으면 버튼 목록 디버그 반환 (silent fail 방지)
 *
 * MK Stage3의 targetSrc는 관찰한 전체 src와 정확히 일치하는 유일한 img를 요구한다.
 * 성공은 대상/버튼 클릭 완료이며 플랫폼의 저장된 대표 상태 증거는 아니다.
 * @param {{targetFilename?: string, targetSrc?: string}} [options]
 */
async function setRepresentImageFromEditor(options = {}) {
  const targetFilename = options && options.targetFilename ? String(options.targetFilename) : '';
  const exactSrc = options && Object.prototype.hasOwnProperty.call(options, 'targetSrc');
  const targetSrc = exactSrc ? options.targetSrc : null;
  if (exactSrc && (typeof targetSrc !== 'string' || !/^https:\/\//.test(targetSrc))) {
    return { success: false, error: 'exact representative src required' };
  }
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) return { success: false, error: 'tinymce unavailable' };
  const body = editor.getBody();
  const images = Array.from(body.querySelectorAll('img'));
  if (!images.length) return { success: false, error: 'no image in editor' };

  let targetImg = images[0];
  if (exactSrc) {
    const matches = images.filter(img => img.getAttribute('src') === targetSrc);
    if (matches.length !== 1) {
      return { success: false, error: 'exact representative target missing or ambiguous' };
    }
    targetImg = matches[0];
  } else if (targetFilename) {
    targetImg = images.find(img => {
      const name = img.getAttribute('data-filename') || img.getAttribute('src') || '';
      return name.includes(targetFilename);
    }) || null;
    if (!targetImg) {
      return {
        success: false,
        error: `representative target image not found: ${targetFilename}`,
        targetFilename,
        editorImages: images.map(img => img.getAttribute('data-filename') || img.getAttribute('src') || '').slice(0, 20),
      };
    }
  }

  const imgUrl = exactSrc ? targetImg.getAttribute('src') : targetImg.src;
  if (imgUrl.startsWith('data:')) {
    return { success: false, error: 'image not uploaded yet (still data URL)', targetFilename };
  }

  // 이미지 클릭 (에디터 내부)
  targetImg.click();
  await new Promise(r => setTimeout(r, 1000));

  if (exactSrc) {
    const matches = Array.from(body.querySelectorAll('img')).filter(img => img.getAttribute('src') === targetSrc);
    if (getSafeTinyEditor() !== editor || editor.getBody() !== body || matches.length !== 1 || matches[0] !== targetImg) {
      return { success: false, error: 'exact representative target changed' };
    }
  }

  // 대표이미지 버튼 셀렉터 목록 (가능한 모든 패턴)
  const candidates = [
    '.mce-represent-image-btn',
    '[class*="represent"]',
    '[class*="thumbnail"]',
    'button[aria-label*="대표"]',
    'button[title*="대표"]',
    'button[data-tooltip*="대표"]',
    '.btn_represent',
    '.represent_img',
    '[class*="RepresentImg"]',
    '[class*="representImg"]',
  ];

  // main document에서 탐색
  for (const sel of candidates) {
    const btn = document.querySelector(sel);
    if (btn) {
      btn.click();
      return { success: true, method: 'main-doc', selector: sel, imageUrl: imgUrl, targetFilename };
    }
  }

  // iframe 내부에서도 탐색
  try {
    const iframe = document.querySelector('iframe[id*="mce"], iframe[class*="editor"]');
    if (iframe && iframe.contentDocument) {
      for (const sel of candidates) {
        const btn = iframe.contentDocument.querySelector(sel);
        if (btn) {
          btn.click();
          return { success: true, method: 'iframe', selector: sel, imageUrl: imgUrl, targetFilename };
        }
      }
    }
  } catch (e) {}

  // 못 찾으면 현재 떠있는 버튼 목록 반환 (디버그용)
  const visibleBtns = Array.from(document.querySelectorAll('button')).filter(b => {
    const style = window.getComputedStyle(b);
    return style.display !== 'none' && style.visibility !== 'hidden' && b.offsetWidth > 0;
  }).map(b => ({
    text: b.textContent.trim().slice(0, 30),
    cls: b.className.slice(0, 60),
    ariaLabel: b.getAttribute('aria-label') || '',
  }));

  return {
    success: false,
    error: 'represent button not found',
    imageUrl: imgUrl,
    targetFilename,
    hint: '아래 버튼 중 대표이미지 버튼 찾아서 셀렉터 확인 필요',
    visibleButtons: visibleBtns.slice(0, 20),
  };
}


// ============================================================
// 8. 배너 업로드 디버그/헬퍼
// ============================================================

/**
 * 현재 페이지(및 에디터 iframe)에서 input[type=file] 목록을 덤프
 * 배너 업로드가 안 될 때 "진짜" file input이 뭔지 확인용
 */
function dumpFileInputs() {
  const top = Array.from(document.querySelectorAll('input[type="file"]')).map(i => ({
    id: i.id || null,
    name: i.name || null,
    accept: i.accept || null,
    multiple: !!i.multiple,
    disabled: !!i.disabled,
    hidden: !!i.hidden,
    style: (i.getAttribute('style') || '').slice(0, 160),
    className: i.className || null,
    parent: i.parentElement ? (i.parentElement.id || i.parentElement.className || i.parentElement.tagName) : null,
  }));

  let iframe = [];
  try {
    const fr = document.querySelector('iframe');
    const doc = fr?.contentDocument;
    if (doc) {
      iframe = Array.from(doc.querySelectorAll('input[type="file"]')).map(i => ({
        id: i.id || null,
        name: i.name || null,
        accept: i.accept || null,
        multiple: !!i.multiple,
        disabled: !!i.disabled,
        hidden: !!i.hidden,
        style: (i.getAttribute('style') || '').slice(0, 160),
        className: i.className || null,
      }));
    }
  } catch (e) {}

  return { topCount: top.length, top, iframeCount: iframe.length, iframe };
}

/**
 * 에디터 본문에 배너 이미지가 들어왔는지 빠르게 체크
 */
function getEditorImageCount() {
  const editor = getSafeTinyEditor();
  if (!editor) return { ok: false, error: 'no editor' };
  const imgs = editor.getBody().querySelectorAll('img');
  return { ok: true, imgCount: imgs.length };
}



/**
 * 티스토리 에디터의 사진 업로드 input으로 로컬 이미지를 올리고,
 * 본문 마지막에 생성된 이미지 figure/img를 현재 커서 위치로 이동시킨다.
 *
 * @param {string[]} files - 로컬 파일 경로 배열
 * @returns {Promise<Object>} 업로드 결과
 */
async function uploadInlineImages(files) {
  const input = document.querySelector('#openFile');
  if (!input) return { success: false, error: 'file input not found' };
  if (!Array.isArray(files) || files.length === 0) return { success: false, error: 'no files' };

  const beforeFigures = document.querySelectorAll('figure, img').length;
  return {
    success: true,
    pending: true,
    filesCount: files.length,
    beforeFigures,
    uploadInputSelector: '#openFile',
    note: 'Use Playwright set_input_files on #openFile, then call moveLastImageAfterMarker(marker) for each uploaded image.'
  };
}

/**
 * 방금 업로드된 마지막 이미지 블록을 찾아 특정 placeholder 뒤로 이동.
 * placeholder는 <p data-image-marker="name"></p> 형태를 사용한다.
 *
 * @param {string} markerName
 * @returns {string}
 */
function normalizeImagePresentation(node, options = {}) {
  if (!node) return null;
  const figure = node.matches && node.matches('figure[data-ke-type="image"]')
    ? node
    : (node.closest && node.closest('figure[data-ke-type="image"]')) || node;
  const img = figure.querySelector ? figure.querySelector('img') : (figure.tagName === 'IMG' ? figure : null);
  const align = options.align || '';
  const width = Number(options.width || 0);

  if (align === 'left' || align === 'alignLeft') {
    figure.setAttribute('data-ke-style', 'alignLeft');
    figure.classList?.remove('alignCenter', 'alignRight');
    figure.classList?.add('alignLeft');
    figure.style.removeProperty('margin-left');
    figure.style.removeProperty('margin-right');
    figure.style.textAlign = 'left';
  }

  if (width > 0 && img) {
    img.setAttribute('width', String(width));
    img.style.width = `${width}px`;
    img.style.maxWidth = '100%';
    img.style.height = 'auto';
    figure.style.width = `${width}px`;
    figure.style.maxWidth = '100%';
  }

  return figure;
}

function applyImageCaption(node, caption) {
  const text = String(caption || '').trim();
  if (!node || !text) return null;
  const figure = node.matches && node.matches('figure[data-ke-type="image"]')
    ? node
    : (node.closest && node.closest('figure[data-ke-type="image"]')) || node;
  if (!figure || !figure.querySelector) return null;

  let figcaption = figure.querySelector('figcaption');
  if (!figcaption) {
    figcaption = document.createElement('figcaption');
    figure.appendChild(figcaption);
  }
  figcaption.textContent = text;
  figcaption.removeAttribute('style');
  figcaption.removeAttribute('data-placeholder');
  return figcaption;
}

function imagePresentationOptions(item = {}) {
  const filename = String(item.filename || '');
  const caption = item.caption || '';
  if (/^00-comic\.(jpe?g|png|webp)$/i.test(filename)) {
    return { width: Number(item.width || 680), align: item.align || 'left', caption };
  }
  return { width: Number(item.width || 0), align: item.align || '', caption };
}

function moveImageByFilenameAfterMarker(filename, markerName, options = {}) {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) return 'tinymce unavailable';
  const body = editor.getBody();
  const marker = body.querySelector(`[data-image-marker="${markerName}"]`);
  if (!marker) return 'marker not found';

  const figures = Array.from(body.querySelectorAll('figure[data-ke-type="image"]'));
  let target = figures.find(fig => {
    const img = fig.querySelector('img');
    const name = img?.getAttribute('data-filename') || img?.getAttribute('src') || '';
    return name.includes(filename);
  }) || null;
  if (!target) {
    const imgs = Array.from(body.querySelectorAll('img'));
    target = imgs.find(img => {
      const name = img.getAttribute('data-filename') || img.getAttribute('src') || '';
      return name.includes(filename);
    }) || null;
  }
  if (!target) return 'image block not found';

  const wrapper = document.createElement('div');
  wrapper.innerHTML = target.outerHTML || target.innerHTML || '';
  const cloned = wrapper.firstElementChild;
  if (!cloned) return 'clone failed';
  normalizeImagePresentation(cloned, options);
  applyImageCaption(cloned, options.caption);

  marker.insertAdjacentElement('afterend', cloned);
  marker.remove();
  target.remove();

  const cm = document.querySelector('.CodeMirror');
  if (cm && cm.CodeMirror) {
    cm.CodeMirror.setValue(editor.getContent());
  }
  document.querySelectorAll('textarea').forEach(t => {
    if (t.value.length > 100) t.value = editor.getContent();
  });
  editor.setDirty(true);
  editor.fire('change');
  editor.save();

  return cloned.outerHTML || 'ok';
}

function buildImageMarker(markerName) {
  return `<p data-ke-size="size16" data-image-marker="${markerName}">&#8203;</p>`;
}


/**
 * 업로드된 이미지 블록들을 filename 기준으로 marker 뒤에 이동한다.
 * mapping 예: [{marker:"trend-image-1", filename:"foo.jpg"}]
 */
function moveImagesToMarkers(mapping) {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) return [{ result: 'tinymce unavailable' }];
  const body = editor.getBody();
  const results = [];

  const refreshDetachedFigures = () => Array.from(body.querySelectorAll('figure[data-ke-type="image"]')).filter(fig => {
    return !fig.previousElementSibling || !fig.previousElementSibling.matches('[data-image-marker]');
  });

  for (let idx = 0; idx < mapping.length; idx++) {
    const item = mapping[idx];
    const options = imagePresentationOptions(item);
    let result = moveImageByFilenameAfterMarker(item.filename, item.marker, options);

    if (result === 'image block not found' || result === 'clone failed') {
      const marker = body.querySelector(`[data-image-marker="${item.marker}"]`);
      const detachedFigures = refreshDetachedFigures();
      const fallbackFigure = detachedFigures[0];
      if (marker && fallbackFigure) {
        normalizeImagePresentation(fallbackFigure, options);
        applyImageCaption(fallbackFigure, options.caption);
        marker.insertAdjacentElement('afterend', fallbackFigure);
        marker.remove();
        result = 'moved by order fallback';
      }
    }

    results.push({ marker: item.marker, filename: item.filename, result });
  }

  const markers = mapping.map(item => item.marker);
  const postCheck = markers.map(marker => {
    const markerNode = body.querySelector(`[data-image-marker="${marker}"]`);
    const next = markerNode ? markerNode.nextElementSibling : null;
    return {
      marker,
      markerStillExists: !!markerNode,
      nextTag: next ? next.tagName : null,
      nextIsImageFigure: !!(next && next.matches && next.matches('figure[data-ke-type="image"]'))
    };
  });

  const cm = document.querySelector('.CodeMirror');
  if (cm && cm.CodeMirror) cm.CodeMirror.setValue(editor.getContent());
  document.querySelectorAll('textarea').forEach(t => {
    if (t.value.length > 100) t.value = editor.getContent();
  });
  editor.setDirty(true);
  editor.fire('change');
  editor.save();

  return { results, postCheck, figures: body.querySelectorAll('figure[data-ke-type="image"]').length };
}

function debugImageBlocks() {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) {
    return [];
  }
  const body = editor.getBody();
  return Array.from(body.querySelectorAll('figure, img')).map((el, i) => ({
    idx: i,
    tag: el.tagName,
    outerHTML: (el.outerHTML || '').slice(0, 500)
  }));
}


function collectUploadedImageFiguresByFilename(filenames) {
  const editor = getSafeTinyEditor();
  if (!editor || !editor.getBody) {
    return filenames.map((filename) => ({ filename, outerHTML: null, found: false }));
  }
  const body = editor.getBody();
  const figures = Array.from(body.querySelectorAll('figure[data-ke-type="image"]'));
  return filenames.map((filename) => {
    const fig = figures.find(f => {
      const img = f.querySelector('img');
      const name = img?.getAttribute('data-filename') || img?.getAttribute('src') || '';
      return name.includes(filename);
    });
    return {
      filename,
      outerHTML: fig ? (fig.outerHTML || '') : null,
      found: !!fig,
    };
  });
}

function rebuildContentWithImageFigures(sectionMarkers) {
  const editor = getSafeTinyEditor();
  if (!editor) return { success: false, error: 'tinymce unavailable' };
  let html = editor.getContent();
  for (const item of sectionMarkers) {
    if (!item.outerHTML) continue;
    const wrapper = document.createElement('div');
    wrapper.innerHTML = item.outerHTML;
    if (wrapper.firstElementChild) {
      applyImageCaption(wrapper.firstElementChild, item.caption);
    }
    const markerHtml = `<p data-ke-size="size16" data-image-marker="${item.marker}">&#8203;</p>`;
    html = html.replace(markerHtml, wrapper.innerHTML || item.outerHTML);
  }
  editor.setContent(html);
  editor.setDirty(true);
  editor.fire('change');
  editor.save();
  const cm = document.querySelector('.CodeMirror');
  if (cm && cm.CodeMirror) cm.CodeMirror.setValue(editor.getContent());
  document.querySelectorAll('textarea').forEach(t => {
    if (t.value.length > 100) t.value = editor.getContent();
  });
  return { success: true, contentLength: editor.getContent().length };
}

// Daum Step 3.5 only. Keep attachment URLs and node identities in the editor.
let daumInlineUpload = null;
const daumInlineReceipts = [];
const daumImageFigure = 'figure[data-ke-type="image"]';

function daumAttachmentPath(src) {
  if (!src?.startsWith('https://')) return '';
  try {
    const url = new URL(src);
    return url.username || url.password || url.pathname === '/' ? '' : url.origin + url.pathname;
  } catch {
    return '';
  }
}

function daumInlineMarkers(body, marker) {
  return Array.from(body.querySelectorAll('[data-image-marker]'))
    .filter(node => node.getAttribute('data-image-marker') === marker);
}

function daumInlineReceiptsIntact(body) {
  return daumInlineReceipts.every(({img, figure, src, item}) => body.contains(figure)
    && figure.querySelectorAll('img').length === 1 && figure.querySelector('img') === img
    && img.getAttribute('src') === src && img.getAttribute('data-filename') === item.filename
    && !daumInlineMarkers(body, item.marker).length);
}

function noteDaumInlineSource(op, img, src) {
  const path = daumAttachmentPath(src);
  if (!path || op.original.has(img)) return;
  if (op.oldPaths.has(path) || (op.server && (op.server.img !== img || op.server.path !== path))) {
    op.uncertain = true;
  }
  op.server = {img, path};
}

function noteDaumInlineMutations(op, records) {
  for (const record of records) {
    const {target, attributeName, oldValue} = record;
    if (record.type === 'attributes') {
      const value = target.getAttribute(attributeName);
      if (attributeName === 'src' && target.matches('img')) {
        if (op.original.has(target)) {
          const originalSrc = op.original.get(target);
          if (oldValue !== originalSrc || value !== originalSrc) op.uncertain = true;
        } else {
          noteDaumInlineSource(op, target, oldValue);
          noteDaumInlineSource(op, target, value);
        }
      }
      if (oldValue !== value && (target === op.stable?.img || target === op.stable?.figure)) op.stable = null;
    }
    for (const node of record.addedNodes || []) {
      if (node.nodeType !== 1) continue;
      const imgs = node.matches('img') ? [node] : node.querySelectorAll('img');
      for (const img of imgs) noteDaumInlineSource(op, img, img.getAttribute('src'));
    }
    for (const node of record.removedNodes || []) {
      if (node === op.marker || node.contains(op.marker)) op.uncertain = true;
      if (op.stable && node.contains(op.stable.img)) op.stable = null;
    }
  }
}

function beginDaumInlineUpload(item) {
  const editor = getSafeTinyEditor();
  const body = editor?.getBody();
  if (!body || daumInlineUpload || !item.filename || !daumInlineReceiptsIntact(body)) return false;
  const markers = daumInlineMarkers(body, item.marker);
  if (markers.length !== 1 || !markers[0].matches('p')) return false;
  const original = new Map(Array.from(body.querySelectorAll('img'), img => [img, img.getAttribute('src')]));
  const oldPaths = new Set(Array.from(original.values(), daumAttachmentPath));
  const originalFigures = new Set(body.querySelectorAll(daumImageFigure));
  const op = {editor, body, item, marker: markers[0], original, oldPaths, originalFigures};
  op.observer = new MutationObserver(records => noteDaumInlineMutations(op, records));
  op.observer.observe(body, {childList: true, subtree: true, attributes: true, attributeOldValue: true,
    attributeFilter: ['src', 'data-filename', 'data-ke-type', 'data-placeholder', 'data-mce-placeholder', 'data-mce-bogus']});
  daumInlineUpload = op;
  return true;
}

function pollDaumInlineUpload() {
  const op = daumInlineUpload;
  if (!op) return 'uncertain';
  noteDaumInlineMutations(op, op.observer.takeRecords());
  const {body, original, item} = op;
  const markers = daumInlineMarkers(body, item.marker);
  const added = Array.from(body.querySelectorAll('img')).filter(img => !original.has(img));
  if (getSafeTinyEditor() !== op.editor || op.editor.getBody() !== body || op.uncertain
      || markers.length !== 1 || markers[0] !== op.marker || added.length > 1
      || !daumInlineReceiptsIntact(body)
      || Array.from(original).some(([img, src]) => !body.contains(img) || img.getAttribute('src') !== src)) {
    op.uncertain = true;
    return 'uncertain';
  }
  const [img] = added;
  const src = img?.getAttribute('src');
  if (img) noteDaumInlineSource(op, img, src);
  const filename = img?.getAttribute('data-filename');
  const figure = img?.closest(daumImageFigure);
  if (op.uncertain || (filename && filename !== item.filename) || op.originalFigures.has(figure)) {
    op.uncertain = true;
    return 'uncertain';
  }
  const placeholder = '[data-placeholder], [data-mce-placeholder], [data-mce-bogus]';
  if (!img || !daumAttachmentPath(src) || filename !== item.filename || !figure || !body.contains(figure)
      || figure.contains(op.marker) || op.marker.contains(figure) || figure.querySelectorAll('img').length !== 1
      || img.closest(placeholder) || !img.complete || !(img.naturalWidth > 0)) {
    op.stable = null;
    return op.server ? 'candidate' : 'pending';
  }
  const now = performance.now();
  if (op.stable?.img !== img || op.stable.figure !== figure || op.stable.src !== src) {
    op.stable = {img, figure, src, since: now};
  }
  return now - op.stable.since >= 500 ? 'ready' : 'candidate';
}

function abortDaumInlineUpload() {
  daumInlineUpload?.observer.disconnect();
  daumInlineUpload = null;
}

function finishDaumInlineUpload() {
  if (pollDaumInlineUpload() !== 'ready') return false;
  const {editor, body, item, marker, stable} = daumInlineUpload;
  const {figure} = stable;
  if (item.caption && figure.querySelectorAll('figcaption').length > 1) return false;
  abortDaumInlineUpload();
  if (/^00-comic\.(jpe?g|png|webp)$/i.test(item.filename)) {
    normalizeImagePresentation(figure, {align: 'left', width: item.comicWidth});
  }
  applyImageCaption(figure, item.caption);
  marker.replaceWith(figure);
  editor.setDirty(true);
  editor.fire('change');
  editor.save();
  const cm = document.querySelector('.CodeMirror');
  if (cm && cm.CodeMirror) cm.CodeMirror.setValue(editor.getContent());
  document.querySelectorAll('textarea').forEach(t => {
    if (t.value.length > 100) t.value = editor.getContent();
  });
  daumInlineReceipts.push({...stable, item});
  return editor.getBody() === body && daumInlineReceiptsIntact(body);
}

function countDaumInlineFigures(caption) {
  const body = getSafeTinyEditor()?.getBody();
  if (!body || !daumInlineReceiptsIntact(body)) return null;
  const figures = Array.from(body.querySelectorAll(daumImageFigure));
  const captions = figures.flatMap(figure => Array.from(figure.querySelectorAll('figcaption')));
  return {figures: figures.length, matchingCaptions: captions
    .filter(node => node.textContent.trim() === caption).length};
}

// MK Stage3 only. One file delivery, one operation, retained node references.
// Never search by filename/marker claims to identify the returned attachment.
let mkImageUploadOperation = null;
function beginMKImageUpload(token) {
  const editor = getSafeTinyEditor();
  if (!editor || mkImageUploadOperation || !token) throw new Error('MK upload unavailable');
  const body = editor.getBody();
  // Keep exact attribute values (including null/empty), bound to original nodes.
  const original = new Map(Array.from(body.querySelectorAll('img'), node => [node, node.getAttribute('src')]));
  const operation = { token, editor, body, original, added: new Set(), error: '', src: '', since: 0, ambiguousSince: null };
  operation.observe = records => {
    for (const record of records) {
      if (record.type === 'attributes' && original.has(record.target)) {
        const baseline = original.get(record.target);
        // Every oldValue plus the final value must equal the immutable baseline.
        // Subsequent oldValues expose intermediate transitions even for A->B->A
        // in one batch. Missing oldValue (undefined) cannot prove a no-op.
        if (record.attributeName !== 'src' || record.oldValue !== baseline || record.target.getAttribute('src') !== baseline) {
          operation.error = 'existing image mutated';
        }
      }
      for (const node of record.addedNodes || []) {
        const imgs = node.nodeType === 1 ? [ ...(node.matches('img') ? [node] : []), ...node.querySelectorAll('img') ] : [];
        for (const img of imgs) if (!original.has(img)) operation.added.add(img);
      }
    }
  };
  operation.observer = new MutationObserver(operation.observe);
  operation.observer.observe(body, { childList: true, subtree: true, attributes: true, attributeFilter: ['src'], attributeOldValue: true });
  mkImageUploadOperation = operation;
  editor.selection.select(body, true);
  editor.selection.collapse(false);
  return { token };
}

function pollMKImageUpload(token) {
  const op = mkImageUploadOperation;
  if (!op || op.token !== token) throw new Error('MK operation mismatch');
  op.observe(op.observer.takeRecords());
  if (op.editor.getBody() !== op.body) op.error = 'editor body replaced';
  for (const img of op.added) if (!op.body.contains(img)) op.added.delete(img);
  for (const img of op.added) {
    if (Array.from(op.original.values()).some(src => src === img.getAttribute('src'))) {
      op.error = 'upload reused existing src';
    }
  }
  if (op.error) return { ready: true, error: op.error };
  // A final node may be inserted one task before its placeholder is removed.
  // Allow at most 1000ms of observed overlap, then latch ambiguity permanently.
  // After overlap/absence/pending src, require a fresh 500ms sole-node window.
  if (op.added.size > 1) {
    op.img = null; op.src = ''; op.since = 0;
    if (op.ambiguousSince === null) op.ambiguousSince = Date.now();
    if (Date.now() - op.ambiguousSince >= 1000) {
      op.error = 'ambiguous upload attachments';
      return { ready: true, error: op.error };
    }
    return { ready: false };
  }
  op.ambiguousSince = null;
  const img = Array.from(op.added)[0];
  if (!img || !op.body.contains(img)) {
    op.img = null; op.src = ''; op.since = 0;
    return { ready: false };
  }
  const src = img.getAttribute('src') || '';
  if (!/^https:\/\//.test(src)) {
    op.img = null; op.src = ''; op.since = 0;
    return { ready: false };
  }
  if (op.img !== img || op.src !== src) { op.img = img; op.src = src; op.since = Date.now(); }
  return { ready: Date.now() - op.since >= 500 };
}

function abortMKImageUpload(token) {
  const op = mkImageUploadOperation;
  if (!op || op.token !== token) return false;
  op.observer.disconnect();
  // Retain a failed operation tombstone: cleanup never authorizes redelivery
  // or promotes a different DOM attachment to evidence.
  if (!op.error) op.error = 'upload aborted';
  return true;
}

function finishMKImageUpload({token, entry, bannerAlt}) {
  const state = pollMKImageUpload(token);
  const op = mkImageUploadOperation;
  if (!state.ready || state.error) throw new Error(state.error || 'upload pending');
  op.observer.disconnect();
  const img = Array.from(op.added)[0];
  const figure = img.closest('figure[data-ke-type="image"]');
  if (!figure || figure.querySelectorAll('img').length !== 1 || !op.body.contains(figure)) throw new Error('native attachment figure required');
  if (entry) {
    const markers = Array.from(op.body.querySelectorAll('[data-image-marker]')).filter(node => node.getAttribute('data-image-marker') === entry.marker);
    if (markers.length !== 1) throw new Error('exact MK marker required');
    const marker = markers[0];
    if (marker.getAttribute('data-article-id') !== entry.article_id || marker.getAttribute('data-image-alt') !== entry.alt || marker.getAttribute('data-image-caption') !== entry.caption) throw new Error('MK marker binding changed');
    img.setAttribute('alt', entry.alt);
    if (figure.querySelectorAll('figcaption').length > 1) throw new Error('ambiguous caption');
    applyImageCaption(figure, entry.caption);
    marker.replaceWith(figure);
  } else {
    img.setAttribute('alt', bannerAlt);
    op.body.insertBefore(figure, op.body.firstChild);
  }
  op.editor.setDirty(true);
  op.editor.fire('change');
  op.editor.save();
  mkImageUploadOperation = null;
  return { success: true, token, src: op.src };
}

/**
 * MK opt-in editor gate 전용. TinyMCE가 만든 최상위 bare p의 서식만 보완한다.
 * 본문/카드 내부, 기존 속성, 의미 있는 자식은 건드리지 않고 strict gate에 맡긴다.
 * 노드 삭제/삽입이나 누락된 코멘트 간격 복구는 하지 않는다.
 */
function normalizeMKEmptyParagraphs() {
  const editor = getSafeTinyEditor();
  if (!editor || typeof editor.getBody !== 'function') throw new Error('MK editor unavailable');
  const body = editor.getBody();
  if (!body) throw new Error('MK editor body unavailable');
  let normalized = 0;
  for (const p of Array.from(body.children)) {
    // size16을 포함해 기존 속성은 전부 보존. 다른 size/marker/hidden/event 등은
    // 서식을 덧붙여 유효한 spacer처럼 보이게 만들지 않는다.
    if (p.tagName !== 'P' || p.attributes.length !== 0) continue;
    let hasSpacer = false;
    const inert = Array.from(p.childNodes).every(child => {
      if (child.nodeType === 3) {
        if (child.data.includes('\u00a0')) hasSpacer = true;
        return /^[\t\n\f\r \u00a0]*$/.test(child.data);
      }
      if (child.nodeType !== 1 || child.tagName !== 'BR' || child.childNodes.length !== 0) return false;
      const attrs = Array.from(child.attributes);
      if (attrs.some(attr => attr.name !== 'data-mce-bogus' || attr.value !== '1')) return false;
      hasSpacer = true;
      return true;
    });
    if (!inert || !hasSpacer) continue;
    p.setAttribute('data-ke-size', 'size16');
    normalized++;
  }
  if (normalized) editor.setDirty(true);
  // save는 호출자가 정규화/OG 증거 수집 후 snapshot 직전에 수행한다.
  return { success: true, normalized };
}

function preserveMKOGThumbnailEvidence() {
  const editor = getSafeTinyEditor();
  if (!editor) throw new Error('MK editor unavailable');
  const cards = getOGCardElements(editor.getBody());
  if (cards.length !== 4) throw new Error('four MK cards required');
  for (const card of cards) {
    if (card.querySelector('figure, picture, source, iframe, object, embed, video, audio, svg, canvas')) throw new Error('unsupported OG embed');
    const imgs = Array.from(card.querySelectorAll('img'));
    if (imgs.length > 1) throw new Error('ambiguous OG thumbnail');
    if (imgs.length === 1) {
      const observed = imgs[0].getAttribute('src') || '';
      if (!/^https:\/\//.test(observed)) throw new Error('unknown OG thumbnail identity');
      const declared = card.getAttribute('data-og-image');
      if (declared && declared !== observed) throw new Error('OG thumbnail evidence mismatch');
      // Actual rendered card result, observed before the editor snapshot. No
      // source/canonical/title facts are synthesized from the draft.
      card.setAttribute('data-og-image', observed);
    }
  }
  editor.setDirty(true);
  editor.save();
  return { success: true };
}
