// Modal dialogs with enter/leave animation, focus trap and Escape. All return Promises.
import {el, esc} from '../util.js';
import {t} from '../i18n.js';

/**
 * dialog({title, text, body (html), actions: [{label, value, kind}], wide, onOpen(node), validate(value, node)})
 * resolves with the clicked action's value, or null on cancel / Escape / backdrop.
 */
export function dialog({title, text = '', body = '', actions = [], wide = false, onOpen, validate}) {
  return new Promise(resolve => {
    const prev = document.activeElement;
    const back = el(`<div class="modal-back" role="presentation"><div class="modal ${wide ? 'wide' : ''}" role="dialog" aria-modal="true" aria-labelledby="mdl-h">
      <div class="modal-h"><h3 id="mdl-h">${esc(title)}</h3>${text ? `<p>${esc(text)}</p>` : ''}</div>
      ${body ? `<div class="modal-b">${body}</div>` : ''}
      ${actions.length ? `<div class="modal-f">${actions.map((a, i) => `<button class="btn ${a.kind || ''}" data-i="${i}">${esc(a.label)}</button>`).join('')}</div>` : ''}
    </div></div>`);
    const m = back.firstElementChild;
    let done = false;
    const close = v => {
      if (done) return; done = true;
      back.classList.add('leaving'); removeEventListener('keydown', key, true);
      setTimeout(() => { back.remove(); prev?.focus?.(); }, 200);
      resolve(v);
    };
    const pick = async i => {
      const a = actions[i];
      if (a.value !== null && validate && !(await validate(a.value, m))) return;
      close(a.value);
    };
    const key = e => {
      if (e.key === 'Escape') { e.preventDefault(); close(null); }
      if (e.key === 'Enter' && !e.shiftKey && e.target.tagName !== 'TEXTAREA' && e.target.tagName !== 'BUTTON') {
        const i = actions.findIndex(a => a.kind?.includes('primary') || a.kind?.includes('ok') || a.kind?.includes('solid'));
        if (i >= 0) { e.preventDefault(); pick(i); }
      }
      if (e.key === 'Tab') {  // keep focus inside
        const f = [...m.querySelectorAll('button, input, select, textarea, [tabindex]:not([tabindex="-1"])')].filter(x => !x.disabled && x.offsetParent);
        if (!f.length) return;
        if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f.at(-1).focus(); }
        else if (!e.shiftKey && document.activeElement === f.at(-1)) { e.preventDefault(); f[0].focus(); }
      }
    };
    back.addEventListener('pointerdown', e => { if (e.target === back) close(null); });
    m.querySelectorAll('.modal-f [data-i]').forEach(b => (b.onclick = () => pick(+b.dataset.i)));
    addEventListener('keydown', key, true);
    document.body.append(back);
    onOpen?.(m, close);
    (m.querySelector('[autofocus]') || m.querySelector('input, textarea, select') || m.querySelector('.modal-f .btn:last-child'))?.focus();
  });
}

export const confirmBox = (title, text, ok = t('common.confirm'), kind = 'primary') =>
  dialog({title, text, actions: [{label: t('common.cancel'), value: null}, {label: ok, value: true, kind}]});

export const alertBox = (title, text) => dialog({title, text, actions: [{label: t('common.ok'), value: true, kind: 'primary'}]});

// shake an invalid field and focus it
export function invalid(node) { node.classList.remove('invalid'); void node.offsetWidth; node.classList.add('invalid'); node.focus(); }

// ask for text; required = must not be empty. Resolves with the text, or null on cancel.
export async function ask({title, text, label = '', value = '', placeholder = '', multiline = false, ok = t('common.ok'), required = false, type = 'text', chips = []}) {
  const input = multiline ? `<textarea class="textarea" id="mdl-in" placeholder="${esc(placeholder)}" autofocus>${esc(value)}</textarea>`
    : `<input class="input" id="mdl-in" type="${type}" value="${esc(value)}" placeholder="${esc(placeholder)}" autofocus>`;
  let val = '';
  const v = await dialog({title, text, body: `<label class="field">${label ? `<span>${esc(label)}</span>` : ''}${input}</label>${chips.length ? `<div class="chips-row">${chips.map(c => `<button type="button" class="chip click" data-chip="${esc(c)}">${esc(c)}</button>`).join('')}</div>` : ''}`,
    onOpen: m => m.querySelectorAll('[data-chip]').forEach(b => (b.onclick = () => { const i = m.querySelector('#mdl-in'); i.value = i.value.trim() ? i.value.trim() + '. ' + b.dataset.chip : b.dataset.chip; i.focus(); i.setSelectionRange(i.value.length, i.value.length); })),
    actions: [{label: t('common.cancel'), value: null}, {label: ok, value: 'ok', kind: 'primary'}],
    validate: (_, m) => { const i = m.querySelector('#mdl-in'); if (required && !i.value.trim()) { invalid(i); return false; } val = i.value; return true; },
  });
  return v === 'ok' ? val : null;
}
