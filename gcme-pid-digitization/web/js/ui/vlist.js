// Virtual list with keyed rows: only visible rows exist; rows that move slide to their new place (CSS transform transition).
export function vlist(root, {rowHeight, render, key, after}) {
  root.classList.add('vlist');
  const inner = document.createElement('div'); inner.className = 'vlist-inner'; root.append(inner);
  let items = [], nodes = new Map(), raf = 0;
  const draw = () => {
    raf = 0;
    // hidden (workspace hidden while another job loads, or detached): nothing to show, and the data behind the rows may
    // already be gone. Showing it again resizes it, so the ResizeObserver below redraws.
    if (!root.offsetParent) return;
    const top = root.scrollTop, h = root.clientHeight || 600;
    const a = Math.max(0, Math.floor(top / rowHeight) - 6), b = Math.min(items.length, Math.ceil((top + h) / rowHeight) + 6);
    inner.style.height = items.length * rowHeight + 'px';
    const keep = new Set();
    for (let i = a; i < b; i++) {
      const it = items[i], k = key(it); keep.add(k);
      let n = nodes.get(k);
      const html = render(it, i);
      if (!n) {
        n = document.createElement('div'); n.className = 'vrow enter'; n.style.height = rowHeight + 'px';
        n.style.transform = `translateY(${i * rowHeight}px)`; n.innerHTML = html; n._html = html; n.dataset.key = k;
        inner.append(n); nodes.set(k, n);
        requestAnimationFrame(() => n.classList.remove('enter'));
      } else {
        if (n._html !== html) { n.innerHTML = html; n._html = html; }
        n.style.transform = `translateY(${i * rowHeight}px)`;
      }
    }
    for (const [k, n] of nodes) if (!keep.has(k)) { n.remove(); nodes.delete(k); }
    after?.(inner);
  };
  const schedule = () => { if (!raf) raf = requestAnimationFrame(draw); };
  root.addEventListener('scroll', schedule, {passive: true});
  new ResizeObserver(schedule).observe(root);
  return {
    set(list) { items = list; draw(); },
    items: () => items,
    // fade a row out before the list re-renders without it
    leave(k) { const n = nodes.get(k); if (n) n.classList.add('leaving'); },
    scrollTo(i, smooth = true) {
      const y = i * rowHeight, top = root.scrollTop, h = root.clientHeight;
      if (y < top || y + rowHeight > top + h) root.scrollTo({top: Math.max(0, y - h / 3), behavior: smooth ? 'smooth' : 'auto'});
    },
  };
}
