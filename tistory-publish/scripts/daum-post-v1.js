// Evaluated with a structured argument on an owned Playwright page only.
(input) => {
  const clean = text => text.replace(/\s+/gu, ' ').trim();
  const one = (root, selector) => {
    const elements = root.querySelectorAll(selector);
    if (elements.length !== 1) throw Error('ambiguous element');
    return elements[0];
  };
  const blocks = root => {
    const result = [];
    if (root.querySelector('[data-og-placeholder],[data-image-marker],[data-og-url-pending]')) {
      throw Error('unresolved marker');
    }
    for (const node of root.querySelectorAll('p, figure')) {
      if (node.parentElement.closest('figure')) continue;
      if (node.matches('figure[data-ke-type="image"]')) {
        const img = one(node, 'img');
        if (!/^https:\/\//.test(img.getAttribute('data-src') || img.getAttribute('src'))) {
          throw Error('missing image');
        }
        const filename = img.getAttribute('data-filename') || node.getAttribute('data-filename');
        if (!filename) throw Error('unidentified image');
        result.push(['image', filename]);
      } else if (node.matches('figure[data-ke-type="opengraph"]')) {
        const href = one(node, 'a[href]').getAttribute('href');
        if ((node.getAttribute('data-og-source-url') || href) !== href) throw Error('card');
        result.push(['card', href]);
      } else if (node.matches('p')) {
        const copy = node.cloneNode(true);
        for (const br of copy.querySelectorAll('br')) br.replaceWith(' ');
        const text = clean(copy.textContent);
        const links = node.querySelectorAll('a[href]');
        if (links.length > 1 || node.querySelector('img')) throw Error('paragraph');
        if (text || links.length) result.push(['p', text, links[0]?.getAttribute('href') || '']);
      } else {
        throw Error('unexpected figure');
      }
    }
    return result;
  };

  if (input.op === 'public') {
    const doc = new DOMParser().parseFromString(input.html, 'text/html');
    if (one(doc, 'meta[property="og:title"]').content !== input.title) return null;
    const canonical = doc.querySelector('link[rel="canonical"]');
    if (canonical && canonical.getAttribute('href') !== input.url) return null;
    const root = doc.querySelector('.tt_article_useless_p_margin') ?
      one(doc, '.tt_article_useless_p_margin') : one(doc, '.contents_style');
    return blocks(root);
  }
  if (input.op === 'managedReady') {
    if (location.href !== input.url) return false;
    if (document.querySelector('li strong a[href]')) return 'rows';
    if (document.readyState !== 'complete') return false;

    // The nonempty list's completeness hint alone cannot prove zero posts.
    // Bind the sole total and the explicit empty notice to the same posts panel.
    const visible = el => {
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0 && !el.closest('[hidden],[aria-hidden="true"],[inert]') &&
        el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
    };
    const counts = document.querySelectorAll('.tit_cont .txt_count,.tit_cont .txt_num');
    if (counts.length !== 1 || !visible(counts[0]) || clean(counts[0].innerText) !== '0' ||
        clean(counts[0].textContent) !== '0') return false;
    const title = counts[0].closest('.tit_cont');
    const panel = title.closest('#mArticle,main,[role="main"]') || title.closest('.wrap_cont,.cont_post');
    const postsHeading = /^글\s*관리\s*0$/u;
    if (!panel || !visible(title) || !postsHeading.test(clean(title.innerText)) ||
        !postsHeading.test(clean(title.textContent)) ||
        panel.querySelectorAll('.tit_cont').length !== 1 ||
        panel.querySelectorAll('.txt_count,.txt_num').length !== 1) return false;
    const notices = [...panel.querySelectorAll('p,.txt_empty,.txt_none,.txt_nodata,.no_data')]
      .filter(el => /^(?:아직 )?(?:등록된|작성된|작성한) 글이 없습니다\.?$/u.test(clean(el.innerText)));
    if (notices.length !== 1 || !visible(notices[0])) return false;

    // Unrecognized status text can be a filter, an error, or another total.
    // Allow only neutral toolbar labels besides the heading and empty notice.
    const text = clean(panel.innerText);
    const heading = clean(title.innerText);
    const message = clean(notices[0].innerText);
    if (!text.includes(heading) || !text.includes(message)) return false;
    const extra = clean(text.replace(heading, ' ').replace(message, ' '));
    const toolbar = ['글쓰기', '전체', '선택', '변경', '보기', '전체보기', '검색'];
    if (extra && extra.split(' ').some(label => !toolbar.includes(label))) return false;

    // Reject even partial rows and pagination if the anchor selector drifted.
    if (panel.querySelector('li,tr,[role="row"],article,.item_post,.txt_category,.txt_cate,time,' +
        '[rel="next"],[rel="prev"],[aria-current="page"],[class*="paging"],.pagination,.btn_more,' +
        '.filter_on,.search_on,[aria-pressed="true"],[aria-selected="true"],input:checked') ||
        document.querySelector('progress,[aria-busy="true"],[role="progressbar"],[role="alert"],' +
          '[class*="loading"],.loader,.spinner,.skeleton,[class*="error"]')) {
      return false;
    }
    for (const link of panel.querySelectorAll('a[href]')) {
      if (/^\/(?:[0-9]+|entry\/|manage\/newpost\/[0-9]|manage\/posts\/)/u.test(link.pathname) ||
          /[?&]page=/u.test(link.search)) return false;
    }
    const fields = panel.querySelectorAll('input[type="search"],input[type="text"],input:not([type]),' +
      'input[name="category"],input[name="keyword"],input[name="filter"],select');
    for (const field of fields) {
      if (field.value.trim() && !(field.tagName === 'SELECT' && field.value === 'all')) return false;
    }
    return 'empty';
  }
  if (input.op === 'managed') {
    const leaf = input.category.split('/')[1];
    const anchors = [...document.querySelectorAll('li strong a[href]')];
    return anchors.map(a => {
      const row = a.closest('li');
      const meta = [...row.querySelectorAll('.txt_info,.txt_category,.txt_cate,time')]
        .map(el => el.textContent.trim()).filter(Boolean);
      const dates = meta.map(t => t.match(/^(\d{4})[.\-/]\s*(\d{1,2})[.\-/]\s*(\d{1,2})(?:\.|\s|$)/))
        .filter(Boolean);
      if (dates.length !== 1 || meta.length < 2) throw Error('incomplete managed row');
      const [, y, m, d] = dates[0];
      const daum = meta.some(t => t === leaf || t.split('/').map(s => s.trim()).join('/') === input.category);
      if (!daum && row.textContent.includes(leaf)) throw Error('unclear category');
      return {url: a.href, title: a.textContent.trim(), day: y + m.padStart(2, '0') + d.padStart(2, '0'), daum};
    });
  }
  if (input.op === 'completeList') {
    return [...document.querySelectorAll('.tit_cont .txt_count,.tit_cont .txt_num')]
      .some(el => clean(el.textContent) === String(input.count));
  }

  if (location.href !== input.url) return null;
  // A textarea's textContent is its initial text, even after the user clears it.
  const currentTitle = el => el.tagName === 'TEXTAREA' ? el.value : el.textContent.trim();
  if (input.op === 'existingReady') {
    return Boolean(currentTitle(one(document, '#post-title-inp')).trim() &&
      window.tinymce?.activeEditor?.getBody()?.textContent.trim());
  }
  const category = one(document, '#category-btn');
  const leaf = input.category.split('/')[1];
  const selected = () => {
    // Never strip a literal suffix. Only the editor's separate caret is UI text.
    const [label, caret, extra] = category.childNodes;
    if (!label || extra) return false;
    if (caret) {
      const part = (node, expected, other) => node.tagName === 'I' &&
        node.classList.contains(expected) && !node.classList.contains(other) &&
        node.childNodes.length === 1 && node.childNodes[0].nodeType === 3;
      if (category.getAttribute('role') !== 'combobox' ||
          category.getAttribute('aria-controls') !== 'category-list' ||
          !part(label, 'mce-txt', 'mce-caret') || !part(caret, 'mce-caret', 'mce-txt') ||
          caret.textContent !== '더보기') return false;
    } else if (label.nodeType !== 3) return false;
    const value = label.textContent.trim();
    return value !== '카테고리' && (value === input.category || value === leaf);
  };
  if (input.op === 'category') {
    const options = [...document.querySelectorAll('[role=option]')];
    const matches = [];
    let parent = '';
    for (const opt of options) {
      const label = opt.textContent.trim();
      const child = /^-\s*/.test(label);
      const name = label.replace(/^-\s*/, '');
      if (label.endsWith('/' + leaf) || name === leaf) {
        matches.push({opt, valid: label === input.category ||
          (child && name === leaf && parent + '/' + name === input.category)});
      }
      if (!child) parent = label;
    }
    if (matches.length !== 1 || !matches[0].valid) return false;
    if (input.select) matches[0].opt.click();
    return input.select || selected();
  }

  const editor = window.tinymce?.activeEditor;
  const title = one(document, '#post-title-inp');
  const tags = () => [...document.querySelectorAll('.editor_tag .txt_tag')].map(t => t.textContent);
  if (!editor?.initialized || !selected()) return null;
  if (input.op === 'prepare') {
    if (input.creating) {
      if (currentTitle(title) || editor.getBody().textContent.trim() ||
          editor.getBody().querySelector('img,figure,a,iframe,table')) return false;
      if (title.tagName === 'TEXTAREA') {
        const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
        setter.call(title, input.title);
      } else {
        title.textContent = input.title;
      }
      title.dispatchEvent(new Event('input', {bubbles: true}));
    } else if (editor.getContent() !== input.baseline.html ||
               JSON.stringify(tags()) !== JSON.stringify(input.baseline.tags)) {
      return false;
    }
    if (currentTitle(title) !== input.title) return false;
    editor.setContent(input.body);
    editor.setDirty(true);
    editor.fire('change');
    editor.save();
    return true;
  }
  if (currentTitle(title) !== input.title) return null;
  const snapshot = {
    html: editor.getContent(),
    blocks: blocks(editor.getBody()),
    tags: tags()
  };
  if (input.op === 'snapshot') return snapshot;
  if (input.op === 'submit') {
    if (snapshot.html !== input.staged.html ||
        JSON.stringify(snapshot.tags) !== JSON.stringify(input.staged.tags) ||
        JSON.stringify(snapshot.blocks) !== JSON.stringify(input.staged.blocks)) return false;
    const dialog = one(document, '[role=dialog]');
    const radio = one(dialog, 'input[type=radio][value="20"]');
    const button = one(dialog, '#publish-btn');
    if (!radio.checked || button.disabled || button.getAttribute('aria-disabled') === 'true' ||
        !button.getClientRects().length || button.textContent.trim() !== '공개 발행') return false;
    button.click();
    return true;
  }
  return null;
}
