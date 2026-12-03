"""JavaScript of the making phase: forms behind a button, and the buttons of one record."""

_COMMON = r"""
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const nameOf = (el) => clean(el.getAttribute('aria-label') || el.innerText || el.value ||
    el.getAttribute('title') || '').slice(0, 80);
  const cssOf = (el) => {
    const parts = [];
    for (let n = el; n && n.nodeType === 1 && n !== document.documentElement; n = n.parentElement) {
      if (n.id && document.querySelectorAll('#' + CSS.escape(n.id)).length === 1) {
        parts.unshift('#' + CSS.escape(n.id));
        break;
      }
      let p = n.tagName.toLowerCase();
      const same = n.parentElement
        ? [...n.parentElement.children].filter((c) => c.tagName === n.tagName) : [];
      if (same.length > 1) p += `:nth-of-type(${same.indexOf(n) + 1})`;
      parts.unshift(p);
    }
    return parts.join(' > ');
  };
  const roleOf = (el) => el.getAttribute('role') ||
    (el.tagName === 'A' && el.getAttribute('href') ? 'link' : 'button');
  const hintOf = (el) => {
    const bits = [];
    for (const n of [el, ...el.querySelectorAll('svg, i, img, use, span, path')].slice(0, 8)) {
      const c = typeof n.className === 'string' ? n.className
        : (n.className && n.className.baseVal) || '';
      bits.push(c, n.getAttribute('data-icon') || '', n.getAttribute('alt') || '',
        n.getAttribute('href') || '', n.getAttribute('xlink:href') || '',
        n.getAttribute('title') || '', n.getAttribute('data-testid') || '');
    }
    return clean(bits.join(' ')).slice(0, 400);
  };
  const BUTTONS = 'button, a[href], [role=button], [role=menuitem], [onclick], ' +
    'input[type=button], input[type=submit], summary';
"""

# buttons that may open an empty form («+ Qo'shish»); a link to another page is not one of
# them: the crawl has opened that page already
OPENERS = (
    r"() => {"
    + _COMMON
    + r"""
  const out = [];
  for (const el of document.querySelectorAll('button, [role=button], a, input[type=button]')) {
    if (el.closest('nav, footer, [role=navigation], [role=dialog], dialog') || !vis(el)) continue;
    const href = el.getAttribute('href') || '';
    if (el.tagName === 'A' && href && !href.startsWith('#') && !href.startsWith('javascript'))
      continue;
    if (href.startsWith('#/') || href.startsWith('#!')) continue;
    if (el.closest('form') && (el.type || 'submit') === 'submit' && el.tagName !== 'A') continue;
    const name = nameOf(el);
    if (name) out.push({name, css: cssOf(el), role: roleOf(el)});
  }
  return out.slice(0, 200);
}"""
)

# remember what is on the page now; NEW_FORM and NEW_BUTTONS then tell what a click added
MARK = (
    r"() => {"
    + _COMMON
    + r"""
  window.__yqFields = new WeakSet(
    [...document.querySelectorAll('input, select, textarea')].filter(vis));
  window.__yqButtons = new WeakSet([...document.querySelectorAll(BUTTONS)].filter(vis));
  window.__yqUrl = location.href;
  return true;
}"""
)

# the form a click has opened (a dialog, a drawer, a new page or a part of the same page)
NEW_FORM = (
    r"(saveWords) => {"
    + _COMMON
    + r"""
  const old = window.__yqFields || new WeakSet();
  const save = new RegExp(saveWords, 'i');
  const norm = (t) => t.toLowerCase().replace(/[‘’`ʻʼ´′]/g, "'");
  const all = [...document.querySelectorAll('input, select, textarea')];
  const usable = (el) => !['hidden', 'submit', 'button', 'reset', 'image', 'search']
    .includes((el.type || '').toLowerCase());
  const fresh = all.filter((el) => usable(el) && !old.has(el) &&
    (vis(el) || ['radio', 'checkbox', 'file'].includes(el.type)) &&
    !el.closest('nav, footer, [role=search]'));
  const typed = fresh.filter((el) => !['radio', 'checkbox', 'file'].includes(el.type) && vis(el));
  if (!typed.length) return null;
  let root = typed[0].closest('form, [role=dialog], dialog');
  if (!root) {
    root = typed[0].parentElement;
    while (root && root !== document.body && !typed.every((el) => root.contains(el)))
      root = root.parentElement;
  }
  const buttons = (el) => [...el.querySelectorAll(BUTTONS)].filter(vis);
  for (let up = 0; up < 6 && root && root.parentElement && root !== document.body; up += 1) {
    if (buttons(root).some((b) => save.test(norm(nameOf(b))) || b.type === 'submit')) break;
    root = root.parentElement;
  }
  if (!root) return null;
  const labelOf = (el) => {
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) return clean(l.innerText);
    }
    const wrap = el.closest('label');
    if (wrap) return clean(wrap.innerText);
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    for (let n = el, i = 0; n && i < 3 && n !== root; n = n.parentElement, i += 1) {
      const before = n.previousElementSibling;
      if (before && before.tagName === 'LABEL') return clean(before.innerText);
      const near = n.parentElement && n.parentElement.querySelectorAll('label');
      if (near && near.length === 1) return clean(near[0].innerText);
    }
    return clean(el.getAttribute('placeholder') || '');
  };
  const fields = fresh.filter((el) => root.contains(el)).map((el) => ({
    name: el.name || el.id || '',
    type: el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea'
      : (el.type || 'text').toLowerCase(),
    label: labelOf(el).replace(/\s*[*:]+\s*$/, '').slice(0, 120),
    exact: labelOf(el).slice(0, 120),
    combo: el.getAttribute('role') === 'combobox' || !!el.closest('[role=combobox]'),
    readonly: !!(el.readOnly || el.disabled),
    required: !!el.required || el.getAttribute('aria-required') === 'true',
    minlength: el.minLength > 0 ? el.minLength : null,
    maxlength: el.maxLength > 0 && el.maxLength < 100000 ? el.maxLength : null,
    pattern: el.getAttribute('pattern'),
    min: el.getAttribute('min'),
    max: el.getAttribute('max'),
    filled: !['radio', 'checkbox'].includes(el.type) && el.tagName !== 'SELECT' && !!el.value,
    options: el.tagName === 'SELECT'
      ? [...el.options].map((o) => clean(o.text)).filter(Boolean).slice(0, 20) : null,
    css: cssOf(el),
  }));
  const head = root.querySelector('h1, h2, h3, h4, [class*="title" i], legend');
  return {
    fields,
    heading: head ? clean(head.innerText).slice(0, 100) : '',
    buttons: buttons(root).map((b) => ({
      name: nameOf(b), css: cssOf(b), role: roleOf(b), type: b.type || '',
      disabled: !!b.disabled,
    })),
  };
}"""
)

# buttons that were not there before the click (a confirmation, a menu)
NEW_BUTTONS = (
    r"() => {"
    + _COMMON
    + r"""
  const old = window.__yqButtons || new WeakSet();
  return [...document.querySelectorAll(BUTTONS)]
    .filter((el) => vis(el) && !old.has(el) && !el.closest('nav, footer'))
    .map((el) => ({name: nameOf(el), css: cssOf(el), role: roleOf(el), hint: hintOf(el)}))
    .slice(0, 60);
}"""
)

# the record that carries our own unique value, and the buttons that stand with it
RECORD = (
    r"(marker) => {"
    + _COMMON
    + r"""
  const STOP = ['BODY', 'MAIN', 'TABLE', 'TBODY', 'UL', 'OL', 'FORM', 'HTML'];
  const LIST_ROLES = ['table', 'grid', 'list', 'rowgroup', 'main', 'feed'];
  const noise = '[role=alert], [role=status], [aria-live], [class*="toast" i], ' +
    '[class*="snackbar" i], [class*="notification" i], script, style, textarea, option';
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let home = null;
  for (let t = walker.nextNode(); t; t = walker.nextNode()) {
    if (!t.nodeValue || !t.nodeValue.includes(marker)) continue;
    const el = t.parentElement;
    if (!el || el.closest(noise) || !vis(el)) continue;
    home = el;
    break;
  }
  if (!home) return null;
  const inside = (el) => [...el.querySelectorAll(BUTTONS)].filter(vis).map((b) => ({
    name: nameOf(b), css: cssOf(b), role: roleOf(b), hint: hintOf(b),
    href: b.getAttribute('href') || '', has: (b.innerText || '').includes(marker),
  }));
  let row = null;
  for (let n = home; n && !STOP.includes(n.tagName); n = n.parentElement) {
    const role = n.getAttribute('role') || '';
    if (LIST_ROLES.includes(role)) break;
    if (['TR', 'LI', 'ARTICLE'].includes(n.tagName) || ['row', 'listitem'].includes(role)) {
      row = n;
      break;
    }
  }
  const isRow = !!row;
  if (!row) {
    for (let n = home; n && !STOP.includes(n.tagName); n = n.parentElement) {
      if (LIST_ROLES.includes(n.getAttribute('role') || '')) break;
      row = n;
      if (inside(n).some((b) => !b.has)) break;
    }
  }
  const ids = new Set();
  const take = (value) => {
    for (const id of (value || '').match(
      /(?:\d+|[0-9a-f]{8}-[0-9a-f-]{27,}|[0-9a-f]{24})(?=$|[/?#])/gi) || []) ids.add(id);
  };
  const link = row ? [row, ...row.querySelectorAll('[data-id], [data-key], [data-row-key]')] : [];
  for (const el of link)
    for (const a of ['data-id', 'data-key', 'data-row-key', 'data-record-id']) {
      const v = el.getAttribute && el.getAttribute(a);
      if (v && /^[\w-]{1,40}$/.test(v)) ids.add(v);
    }
  const controls = row ? inside(row) : [];
  for (const c of controls) {
    const path = c.href.split(/[?#]/)[0].split('/').filter(Boolean);
    const last = path.reverse().find((s) => /^(\d+|[0-9a-f-]{20,})$/i.test(s));
    if (last) ids.add(last);
  }
  return {
    row: isRow, controls, ids: [...ids],
    view: cssOf(home), link: !!home.closest('a[href], button, [role=button]'),
    heading: !!home.closest('h1, h2, h3, h4, [class*="title" i]'),
  };
}"""
)

# on the record's own page: the buttons of the main part
PAGE_CONTROLS = (
    r"() => {"
    + _COMMON
    + r"""
  return [...document.querySelectorAll(BUTTONS)]
    .filter((el) => vis(el) && !el.closest('nav, footer, aside, [role=navigation]'))
    .map((el) => ({name: nameOf(el), css: cssOf(el), role: roleOf(el), hint: hintOf(el)}))
    .slice(0, 120);
}"""
)

# the field of an open form that holds our value (only a yes or no leaves the page)
FIELD_WITH = (
    r"(marker) => {"
    + _COMMON
    + r"""
  for (const el of document.querySelectorAll('input, textarea'))
    if (vis(el) && (el.value || '').includes(marker)) return cssOf(el);
  return null;
}"""
)

# what the site says about a form it did not accept
COMPLAINT = r"""
() => {
  const seen = [];
  const sel = '.error, .errorlist, .invalid-feedback, [role=alert], [class*="error" i], ' +
    '.ant-form-item-explain-error, .Mui-error, .text-danger';
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (r.width > 1 && r.height > 1 && t && t.length < 200 && !seen.includes(t)) seen.push(t);
  }
  for (const el of document.querySelectorAll('input:invalid, select:invalid, textarea:invalid'))
    if (el.validationMessage && !seen.includes(el.validationMessage))
      seen.push(el.validationMessage);
  return seen.slice(0, 3).join('; ');
}
"""

SEARCH_BOX = (
    r"() => {"
    + _COMMON
    + r"""
  const words = /qidir|izla|search|поиск|найти/i;
  for (const el of document.querySelectorAll('input')) {
    const said = [el.placeholder, el.name, el.getAttribute('aria-label')].join(' ');
    if (vis(el) && (el.type === 'search' || words.test(said))) return cssOf(el);
  }
  return null;
}"""
)
