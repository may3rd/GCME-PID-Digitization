// Command palette (Ctrl+K): jump to a hold, tag, line number or sheet, or run a command.
import {el, esc, icon} from '../util.js';
import {t} from '../i18n.js';

let open = false;
// sources(): [{group, items: [{label, sub, icon, run}]}]
export function palette(sources) {
  if (open) return; open = true;
  const prev = document.activeElement;
  const back = el(`<div class="modal-back"><div class="modal palette" role="dialog" aria-label="${esc(t('pal.title'))}">
    <div class="p-in">${icon('search')}<input placeholder="${esc(t('pal.ph'))}" aria-label="${esc(t('pal.ph'))}" autocomplete="off" spellcheck="false"><kbd>Esc</kbd></div>
    <div class="p-list" role="listbox"></div>
    <div class="p-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> ${esc(t('pal.move'))}</span><span><kbd>Enter</kbd> ${esc(t('pal.open'))}</span></div></div></div>`);
  const input = back.querySelector('input'), listEl = back.querySelector('.p-list');
  const all = sources();
  let flat = [], cur = 0;
  const score = (q, s) => {   // substring first, then in-order characters
    s = s.toLowerCase(); const i = s.indexOf(q); if (i >= 0) return 100 - i;
    let j = 0; for (const c of s) if (c === q[j]) j++; return j === q.length ? 10 : -1;
  };
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    flat = []; let html = '';
    for (const g of all) {
      const its = (q ? g.items.map(x => [score(q, x.label + ' ' + (x.sub || '')), x]).filter(x => x[0] >= 0).sort((a, b) => b[0] - a[0]).map(x => x[1]) : g.items).slice(0, q ? 8 : 5);
      if (!its.length) continue;
      html += `<div class="p-group eyebrow">${esc(g.group)}</div>`;
      for (const x of its) { html += `<div class="p-item" role="option" data-i="${flat.length}">${icon(x.icon || 'chevron')}<div class="p-main"><div class="ellipsis">${esc(x.label)}</div>${x.sub ? `<div class="p-sub ellipsis">${esc(x.sub)}</div>` : ''}</div></div>`; flat.push(x); }
    }
    listEl.innerHTML = html || `<div class="empty"><p>${esc(t('pal.none'))}</p></div>`;
    cur = Math.min(cur, Math.max(0, flat.length - 1)); mark();
  };
  const mark = () => listEl.querySelectorAll('.p-item').forEach(n => { const on = +n.dataset.i === cur; n.setAttribute('aria-selected', on); if (on) n.scrollIntoView({block: 'nearest'}); });
  const close = () => { open = false; back.classList.add('leaving'); setTimeout(() => back.remove(), 200); prev?.focus?.(); };
  const go = i => { const x = flat[i]; close(); x?.run(); };
  input.oninput = () => { cur = 0; draw(); };
  input.onkeydown = e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); cur = Math.min(flat.length - 1, cur + 1); mark(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); cur = Math.max(0, cur - 1); mark(); }
    else if (e.key === 'Enter') { e.preventDefault(); go(cur); }
    else if (e.key === 'Escape') { e.preventDefault(); close(); }
  };
  listEl.onclick = e => { const n = e.target.closest('[data-i]'); if (n) go(+n.dataset.i); };
  listEl.onmousemove = e => { const n = e.target.closest('[data-i]'); if (n && +n.dataset.i !== cur) { cur = +n.dataset.i; mark(); } };
  back.addEventListener('pointerdown', e => { if (e.target === back) close(); });
  document.body.append(back); draw(); input.focus();
}
