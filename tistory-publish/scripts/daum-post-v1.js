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
  const category = one(document, '#category-btn');
  const leaf = input.category.split('/')[1];
  const selected = () => [input.category, leaf].includes(category.textContent.trim());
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
      if (title.textContent.trim() || editor.getBody().textContent.trim() ||
          editor.getBody().querySelector('img,figure,a,iframe,table')) return false;
      title.textContent = input.title;
      title.dispatchEvent(new Event('input', {bubbles: true}));
    } else if (editor.getContent() !== input.baseline.html ||
               JSON.stringify(tags()) !== JSON.stringify(input.baseline.tags)) {
      return false;
    }
    if (title.textContent.trim() !== input.title) return false;
    editor.setContent(input.body);
    editor.setDirty(true);
    editor.fire('change');
    editor.save();
    return true;
  }
  if (title.textContent.trim() !== input.title) return null;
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
