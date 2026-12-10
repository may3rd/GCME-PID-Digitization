// Small DOM and formatting helpers shared by every module.
export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
export const enc = encodeURIComponent;
export const safe = s => String(s).replace(/[^\w-]+/g, '_');
export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
export const sleep = ms => new Promise(r => setTimeout(r, ms));
export const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.dataset.motion === 'off';

export function el(html) { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; }
export function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

export const store = {
  get(k, d) { try { const v = localStorage.getItem('hitl.' + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem('hitl.' + k, JSON.stringify(v)); } catch (e) { /* storage blocked */ } },
};

// relative time ("3 min ago") in the current UI language
export function ago(iso, lang = document.documentElement.lang) {
  if (!iso) return '';
  const s = (Date.parse(iso) - Date.now()) / 1000, f = new Intl.RelativeTimeFormat(lang, {numeric: 'auto'});
  for (const [u, n] of [['second', 60], ['minute', 60], ['hour', 24], ['day', 30], ['month', 12], ['year', Infinity]]) {
    if (Math.abs(s / ({second: 1, minute: 60, hour: 3600, day: 86400, month: 2592000, year: 31536000})[u]) < n || u === 'year')
      return f.format(Math.round(s / ({second: 1, minute: 60, hour: 3600, day: 86400, month: 2592000, year: 31536000})[u]), u);
  }
}
export const when = iso => iso ? new Date(iso).toLocaleString(document.documentElement.lang, {dateStyle: 'medium', timeStyle: 'short'}) : '';

// animate a number from its current value (gate badge, KPIs)
export function countTo(node, to, fmt = v => v) {
  const from = +node.dataset.v || 0; node.dataset.v = to;
  if (reduced() || from === to) { node.textContent = fmt(to); return; }
  const t0 = performance.now(), d = 500;
  const step = t => { const k = Math.min(1, (t - t0) / d), e = 1 - Math.pow(1 - k, 3); node.textContent = fmt(Math.round(from + (to - from) * e)); if (k < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}

// stable colour per user for avatars
export function hue(s) { let h = 0; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) % 360; return `hsl(${h} 55% 45%)`; }
export const initials = n => String(n || '?').split(/\s+/).map(x => x[0]).join('').slice(0, 2).toUpperCase();
export const avatar = (name, cls = '') => `<span class="avatar ${cls}" style="--av:${hue(name)}" title="${esc(name)}">${esc(initials(name))}</span>`;

// minimal inline icons (stroke = currentColor)
const P = {
  search: 'M11 19a8 8 0 1 1 0-16 8 8 0 0 1 0 16zm10 2-4.3-4.3',
  target: 'M12 2v7M12 15v7M2 12h7M15 12h7', share: 'M12 15V3M7 8l5-5 5 5M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6', route: 'M4 5h13a3 3 0 0 1 0 6H7a3 3 0 0 0 0 6h13M17 14l3 3-3 3', check: 'M5 12l5 5L20 7', x: 'M6 6l12 12M18 6 6 18', undo: 'M9 14 4 9l5-5M4 9h11a5 5 0 0 1 0 10h-3',
  redo: 'M15 14l5-5-5-5M20 9H9a5 5 0 0 0 0 10h3', chevron: 'M9 6l6 6-6 6', down: 'M6 9l6 6 6-6',
  layers: 'M12 3 2 8l10 5 10-5-10-5zm-10 10 10 5 10-5', fit: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5',
  plus: 'M12 5v14M5 12h14', box: 'M4 4h16v16H4zM12 9v6M9 12h6', line: 'M4 18l6-10 5 6 5-9', trash: 'M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3', minus: 'M5 12h14', sun: 'M12 4V2m0 20v-2m8-8h2M2 12h2m13.7-5.7 1.4-1.4M4.9 19.1l1.4-1.4m0-11.4L4.9 4.9m14.2 14.2-1.4-1.4M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10z',
  cloud: 'M7 18a4 4 0 0 1-.5-8 6 6 0 0 1 11.5 1.5A3.5 3.5 0 0 1 17.5 18z', arrow: 'M5 19 19 5m0 0h-8m8 0v8', text: 'M5 6V4h14v2M12 4v16m-3 0h6',
  moon: 'M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z', user: 'M20 21a8 8 0 0 0-16 0m8-10a4 4 0 1 0 0-8 4 4 0 0 0 0 8z',
  flag: 'M5 21V4m0 0h11l-2 4 2 4H5', edit: 'M4 20h4L19 9l-4-4L4 16v4z', comment: 'M21 12a8 8 0 0 1-12 7l-5 1 1-4a8 8 0 1 1 16-4z',
  history: 'M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5m4-1v5l3 3', folder: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z',
  download: 'M12 3v12m0 0-4-4m4 4 4-4M4 21h16', print: 'M6 9V3h12v6M6 17H4v-6h16v6h-2M8 14h8v7H8z', grid: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  pkg: 'M21 8 12 3 3 8v8l9 5 9-5V8zM3 8l9 5 9-5M12 13v8', play: 'M7 4v16l13-8z', rollback: 'M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5',
  warn: 'M12 9v4m0 4h.01M10.3 3.9 2 18a2 2 0 0 0 1.7 3h16.6a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z', info: 'M12 16v-4m0-4h.01M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20z',
  link: 'M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1m2 5a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1', keyboard: 'M3 6h18v12H3zM7 10h.01M11 10h.01M15 10h.01M7 14h10',
  logout: 'M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4M10 17l5-5-5-5M15 12H3', shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3z',
  sidebar: 'M3 4h18v16H3zM9 4v16', panel: 'M3 4h18v16H3zM15 4v16', eye: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zm10 3a3 3 0 1 0 0-6 3 3 0 0 0 0 6z',
};
export const icon = (n, cls = 'ico') => `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${P[n] || ''}"/></svg>`;

// one delegated click handler per root: <button data-act="name" data-arg="..."> -> acts[name](arg, el, event)
export function delegate(root, acts, type = 'click') {
  root.addEventListener(type, e => {
    const t = e.target.closest('[data-act]');
    if (!t || !root.contains(t) || t.disabled) return;
    const fn = acts[t.dataset.act];
    if (fn) { fn(t.dataset.arg, t, e); }
  });
}

// popover menu anchored to a button
export function menu(anchor, items) {
  document.querySelector('.menu')?.remove();
  const m = el(`<div class="menu" role="menu">${items.map((it, i) => it === '-' ? '<div class="sep"></div>' : it.label && !it.act
    ? `<div class="label eyebrow">${esc(it.label)}</div>` : `<button role="menuitem" data-i="${i}">${it.icon ? icon(it.icon) : ''}<span class="grow">${esc(it.text)}</span>${it.hint ? `<kbd>${esc(it.hint)}</kbd>` : ''}</button>`).join('')}</div>`);
  document.body.append(m);
  const r = anchor.getBoundingClientRect();
  const below = innerHeight - r.bottom - 14, up = r.top - 14;   // not enough room under the anchor (a button at the bottom of the window): open above it, else fit the larger side
  const up_ = m.offsetHeight > below && up > below;
  m.style.maxHeight = Math.max(120, up_ ? up : below) + 'px'; m.style.overflowY = 'auto';
  m.style.top = (up_ ? Math.max(8, r.top - 6 - m.offsetHeight) : r.bottom + 6) + 'px';
  m.style.left = Math.max(8, Math.min(innerWidth - m.offsetWidth - 8, r.right - m.offsetWidth)) + 'px';
  const close = () => { m.remove(); removeEventListener('pointerdown', out, true); removeEventListener('keydown', key, true); };
  const out = e => { if (!m.contains(e.target)) close(); };
  const key = e => { if (e.key === 'Escape') { close(); anchor.focus(); } };
  m.addEventListener('click', e => { const b = e.target.closest('[data-i]'); if (b) { close(); items[+b.dataset.i].act(); } });
  setTimeout(() => { addEventListener('pointerdown', out, true); addEventListener('keydown', key, true); });
  m.querySelector('button')?.focus();
}

// Sliding indicators. Views rebuild tab bars and button groups with innerHTML, so each group's last indicator
// position is kept by key: a rebuilt group starts its indicator where the old one was, then slides to the new choice.
const last = new Map();
const jump = (node, set) => { node.style.transition = 'none'; set(); void node.offsetWidth; node.style.transition = ''; };

// tab underline under the selected tab
export function ink(tabs) {
  const sel = tabs.querySelector('[aria-selected="true"]'), key = 'tabs:' + (tabs.id || tabs.className); let bar = tabs.querySelector('.tabs-ink');
  if (!bar) {
    bar = document.createElement('span'); bar.className = 'tabs-ink'; tabs.append(bar);
    const p = last.get(key); if (p) jump(bar, () => { bar.style.left = p.left; bar.style.width = p.width; });
  }
  if (!sel) { bar.style.width = 0; return; }
  bar.style.left = sel.offsetLeft + 8 + 'px'; bar.style.width = sel.offsetWidth - 16 + 'px';
  last.set(key, {left: bar.style.left, width: bar.style.width});
}

// button groups (.seg, or any [data-slide] list): a thumb behind the pressed button. Kept in sync for every group on the page by watchSegs().
const segKey = s => 'seg:' + (s.id || [...s.querySelectorAll(':scope > button')].map(b => b.dataset.arg ?? b.dataset.m ?? b.dataset.s ?? b.dataset.l ?? b.textContent.replace(/[\d\s]+/g, '')).join('|'));
function thumb(s, ro) {
  const key = segKey(s), on = s.querySelector(':scope > button[aria-pressed="true"]');
  let th = s.querySelector(':scope > .seg-thumb'), fresh = !th;
  if (fresh) { th = document.createElement('span'); th.className = 'seg-thumb'; th.setAttribute('aria-hidden', 'true'); s.prepend(th); s.classList.add('has-thumb'); ro.observe(s); }
  if (!on || !on.offsetWidth) { th.style.opacity = 0; return; }
  const place = p => { th.style.opacity = 1; th.style.transform = `translate(${p.x}px, ${p.y}px)`; th.style.width = p.w + 'px'; th.style.height = p.h + 'px'; };
  const p = {x: on.offsetLeft, y: on.offsetTop, w: on.offsetWidth, h: on.offsetHeight}, prev = last.get(key);
  if (fresh) jump(th, () => place(prev || p));   // new group: start at the old spot (or in place)
  place(p); last.set(key, p);
}
export function watchSegs(root = document.body) {
  let queued = false;
  const ro = new ResizeObserver(() => sync());
  const sync = () => { if (queued) return; queued = true; requestAnimationFrame(() => { queued = false; root.querySelectorAll('.seg, [data-slide]').forEach(s => thumb(s, ro)); }); };
  new MutationObserver(sync).observe(root, {subtree: true, childList: true, attributes: true, attributeFilter: ['aria-pressed']});
  sync();
}
