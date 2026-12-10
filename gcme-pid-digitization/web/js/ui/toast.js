// Toasts: short confirmations with an optional action (e.g. Undo). Newest at the bottom, max 3 visible.
import {$, el, esc, icon} from '../util.js';

export function toast(msg, {action, kind = '', timeout = 5000} = {}) {
  const box = $('#toasts');
  const n = el(`<div class="toast ${kind}" role="status"><span class="t-ico">${icon(kind === 'err' || kind === 'warn' ? 'warn' : kind === 'ok' ? 'check' : 'info')}</span>
    <span class="t-msg">${esc(msg)}</span>${action ? `<button class="btn sm">${esc(action.label)}</button>` : ''}
    <button class="btn sm icon" aria-label="Close">${icon('x')}</button></div>`);
  const close = () => { if (n.classList.contains('leaving')) return; n.classList.add('leaving'); setTimeout(() => n.remove(), 220); };
  const btns = n.querySelectorAll('button');
  if (action) btns[0].onclick = () => { close(); action.fn(); };
  btns[btns.length - 1].onclick = close;
  box.append(n);
  while (box.children.length > 3) box.firstElementChild.remove();
  let t = setTimeout(close, timeout);
  n.onmouseenter = () => clearTimeout(t);
  n.onmouseleave = () => (t = setTimeout(close, 2000));
  return close;
}
