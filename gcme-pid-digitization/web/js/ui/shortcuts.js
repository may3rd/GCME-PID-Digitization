// Keyboard shortcuts. bind('a', fn, {group, desc, when}) ; keys: 'a', 'shift+a', 'mod+k' (Ctrl or Cmd), '?', 'Escape'.
const binds = [];
export function bind(keys, fn, opt = {}) {
  for (const k of [].concat(keys)) binds.push({k: k.toLowerCase(), fn, ...opt});
  return () => keys && [].concat(keys).forEach(k => { const i = binds.findIndex(b => b.k === k.toLowerCase() && b.fn === fn); if (i >= 0) binds.splice(i, 1); });
}
export const list = () => binds.filter(b => b.desc);

const typing = t => t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
addEventListener('keydown', e => {
  if (document.querySelector('.modal-back')) return;  // dialogs own the keyboard
  const k = [(e.ctrlKey || e.metaKey) && 'mod', e.altKey && 'alt', e.shiftKey && e.key.length > 1 && 'shift', e.key.toLowerCase()].filter(Boolean).join('+');
  if (typing(e.target) && !k.startsWith('mod+') && e.key !== 'Escape') return;
  for (let i = binds.length - 1; i >= 0; i--) {   // latest binding wins (views override globals)
    const b = binds[i];
    if (b.k === k && (!b.when || b.when())) { e.preventDefault(); b.fn(e); return; }
  }
});
