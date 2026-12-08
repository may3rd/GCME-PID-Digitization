// P&ID viewer: preview image underneath, 300 / 600 dpi tiles for the visible area, SVG overlay in sheet px.
// Smooth wheel / pinch zoom, inertial pan, eased fly-to, minimap, hover card, layer legend.
import {$, clamp, el, esc, icon, menu, reduced, store as ls} from './util.js';
import {toast} from './ui/toast.js';
import {t} from './i18n.js';

const NS = 'http://www.w3.org/2000/svg';
const svg = (tag, a, p) => { const e = document.createElementNS(NS, tag); for (const k in a) e.setAttribute(k, a[k]); p?.append(e); return e; };
const easeOut = x => 1 - Math.pow(1 - x, 3);
const imgCache = new Map();
const loadImg = src => { if (!imgCache.has(src)) { const i = new Image(); i.src = src; imgCache.set(src, i.decode().then(() => i).catch(() => null)); } return imgCache.get(src); };

export function mkPath(m) {   // one geometry for screen (<path d>) and print (Path2D)
  const [[ax, ay], [bx, by]] = m.pts;
  if (m.kind === 'arrow') { const a = Math.atan2(by - ay, bx - ax), L = 60, h = s => `${bx - L * Math.cos(a + s)} ${by - L * Math.sin(a + s)}`;
    return `M${ax} ${ay}L${bx} ${by}M${h(-.45)}L${bx} ${by}L${h(.45)}`; }
  if (m.kind !== 'cloud') return '';
  const x0 = Math.min(ax, bx), x1 = Math.max(ax, bx), y0 = Math.min(ay, by), y1 = Math.max(ay, by), r = 40; let d = `M${x0} ${y0}`;
  const edge = (xa, ya, xb, yb) => { const n = Math.max(1, Math.round(Math.hypot(xb - xa, yb - ya) / (2 * r)));
    for (let i = 1; i <= n; i++) d += `A${r} ${r} 0 0 1 ${xa + (xb - xa) * i / n} ${ya + (yb - ya) * i / n}`; };
  edge(x0, y0, x1, y0); edge(x1, y0, x1, y1); edge(x1, y1, x0, y1); edge(x0, y1, x0, y0); return d + 'Z';
}
export function paintMarkups(ctx, sc, x0, y0, list) {
  ctx.save(); ctx.strokeStyle = ctx.fillStyle = '#c4372d'; ctx.lineJoin = ctx.lineCap = 'round';
  for (const m of list) { const d = mkPath(m), x = (m.pts[0][0] - x0) * sc, y = (m.pts[0][1] - y0) * sc;
    if (d) { ctx.save(); ctx.translate(-x0 * sc, -y0 * sc); ctx.scale(sc, sc); ctx.lineWidth = 3 / sc; ctx.stroke(new Path2D(d)); ctx.restore(); }
    if (m.kind === 'text') { ctx.beginPath(); ctx.arc(x, y, 6, 0, 7); ctx.fill(); }
    if (m.text) { ctx.font = `600 ${Math.max(11, 56 * sc)}px Segoe UI, sans-serif`; ctx.fillText(m.text.slice(0, 80), x + (d ? 0 : 10), y + (d ? -8 : 6)); } }
  ctx.restore();
}

export class Viewer {
  constructor(root, {files, onPick, info, onView, onMarkup} = {}) {
    this.onMarkup = onMarkup || (() => {});
    this.root = root; this.files = files; this.onPick = onPick || (() => {}); this.info = info || (() => null); this.onView = onView || (() => {});
    this.view = {x: 0, y: 0, k: .05}; this.sheet = null; this.shapes = []; this.pins = {}; this.tiles = new Map();
    root.classList.add('viewer'); root.dataset.peek = t('v.ovHidden');
    root.innerHTML = `<div class="v-stage"><img class="v-prev" alt="" draggable="false"><div class="v-tiles"></div></div>
      <svg class="v-ov" aria-label="${esc(t('v.overlay'))}"><path class="gspot" fill-rule="evenodd"></path><g class="gl"></g><g class="gs"></g><g class="gi"></g><g class="gk"></g><g class="gm"></g><g class="gd"></g><g class="gp"></g><g class="ge"></g></svg>
      <div class="v-tools" role="toolbar">
        <button class="btn sm icon ghost v-fold" data-v="fold" aria-expanded="true" title="${esc(t('v.toolsHide'))}">${icon('chevron')}</button>
        <select class="select v-sheet" aria-label="${esc(t('v.sheet'))}"></select>
        <button class="btn sm icon ghost" data-v="thumbs" aria-pressed="false" title="${esc(t('v.thumbs'))} (T)">${icon('grid')}</button>
        <button class="btn sm icon ghost" data-v="fit" title="${esc(t('v.fit'))} (0)">${icon('fit')}</button>
        <button class="btn sm icon ghost" data-v="out" title="${esc(t('v.zoomOut'))} (−)">${icon('minus')}</button>
        <span class="small muted num v-zoom" style="min-width:44px;text-align:center"></span>
        <button class="btn sm icon ghost" data-v="in" title="${esc(t('v.zoomIn'))} (+)">${icon('plus')}</button>
        <button class="btn sm icon ghost" data-v="layers" title="${esc(t('v.layers'))}">${icon('layers')}</button>
        <button class="btn sm icon ghost" data-v="ov" aria-pressed="true" title="${esc(t('v.overlays'))}">${icon('eye')}</button>
        <button class="btn sm icon ghost v-xh-b" data-v="xhair" aria-pressed="false" title="${esc(t('v.xhair'))} (P: ${esc(t('v.xhairCopy'))})">${icon('target')}</button>
        <button class="btn sm icon ghost v-loupe" data-v="loupe" aria-pressed="false" title="${esc(t('v.loupe'))} (L)">${icon('search')}</button>
        <button class="btn sm icon ghost v-night" data-v="night" title="${esc(t('v.night'))}">${icon('moon')}</button>
        <button class="btn sm icon ghost v-diff-b" data-v="diff" aria-pressed="false" hidden title="${esc(t('v.diff'))}">${icon('edit')}<b class="v-diff-n"></b></button>
        <button class="btn sm icon ghost" data-v="share" title="${esc(t('sh.title'))}" aria-haspopup="menu">${icon('share')}</button>
        ${['cloud', 'arrow', 'text'].map(k => `<button class="btn sm icon ghost v-mk" data-v="${k}" aria-pressed="false" title="${esc(t('v.mk.' + k) + ' · ' + t('v.mkHint'))}">${icon(k)}</button>`).join('')}
        <button class="btn sm icon ghost v-mk v-sym" data-v="sym" aria-pressed="false" title="${esc(t('v.sym') + ' · ' + t('v.mkHint'))}">${icon('box')}</button>
        <button class="btn sm icon ghost v-addline" data-v="addline" title="${esc(t('v.addLine'))}">${icon('line')}</button>
      </div>
      <div class="v-mini"><img alt="" draggable="false"><svg class="v-mdots" aria-hidden="true"></svg><div class="vp"></div></div>
      <div class="v-thumbs" hidden><div class="v-thumbs-g" role="listbox" aria-label="${esc(t('v.thumbs'))}"></div></div>
      <button class="v-nav prev" data-step="-1" hidden>${icon('chevron')}</button>
      <button class="v-nav next" data-step="1" hidden>${icon('chevron')}</button>`;
    this.stage = $('.v-stage', root); this.prev = $('.v-prev', root); this.tileBox = $('.v-tiles', root); this.ov = $('.v-ov', root);
    this.G = {line: $('.gl', root), sig: $('.gs', root), item: $('.gi', root), mk: $('.gk', root), mark: $('.gm', root), diff: $('.gd', root), pin: $('.gp', root), edit: $('.ge', root)};
    this.mini = $('.v-mini', root); this.zoomLbl = $('.v-zoom', root); this.sheetSel = $('.v-sheet', root);
    this.layers = {line: true, sig: true, item: true, pin: true, mk: true};
    this.hc = document.body.appendChild(el('<div class="hovercard" role="tooltip"></div>'));
    this.bind();
    // panes opening/closing (or window resize): follow the size every frame. A fitted sheet stays fitted;
    // otherwise the point at the centre of the view stays put, so nothing jumps sideways.
    let last = null;
    new ResizeObserver(() => {
      const r = root.getBoundingClientRect(), s = this.sheet;
      if (last && r.width && last.w && s) {
        const fitK = (w, h) => Math.min((w - 32) / s.w, (h - 32) / s.h), v = this.view;
        if (Math.abs(v.k / fitK(last.w, last.h) - 1) < .02) { v.k = fitK(r.width, r.height); v.x = (s.w - r.width / v.k) / 2; v.y = (s.h - r.height / v.k) / 2; }
        else { v.x += (last.w - r.width) / 2 / v.k; v.y += (last.h - r.height) / 2 / v.k; }
        this._render();
      }
      last = {w: r.width, h: r.height};
    }).observe(root);
  }

  // ---------- content
  setJob(D) {
    this.D = D;
    for (const g of Object.values(this.G)) g.replaceChildren();
    this.shapes = []; this.byId = {}; this.edit = null; this.syncShapes(D.shapes);
    this.sheetSel.innerHTML = D.sheets.map(s => `<option value="${esc(s.id)}">${esc(t('v.sheetN', {s: s.id}))}</option>`).join('');
    this.sheetSel.hidden = $('[data-v="thumbs"]', this.root).hidden = D.sheets.length < 2;
    this.thumbs(false);
    this.pins = {}; this.G.pin.replaceChildren(); this.sheet = null; this.fitted = false;
    this.setSheet(D.sheets[0].id, true);
  }

  // reconcile the drawing with the effective shapes [{id, t, pts, sheet}]: unchanged ones stay, moved / redrawn ones are updated in place
  syncShapes(list) {
    const have = this.byId || (this.byId = {}), keep = new Set();
    for (const d of list) {
      keep.add(d.id); const s = have[d.id], key = d.t + JSON.stringify(d.pts);
      if (s && s.t === d.t) {
        if (s.key !== key) this.setShapeGeom(s, d.pts, key);
        if (s.sheet !== d.sheet) { s.sheet = d.sheet; this.showShape(s); }
      } else { if (s) this.dropShape(s); have[d.id] = this.mkShape(d, key); }
    }
    for (const id in have) if (!keep.has(id)) { this.dropShape(have[id]); delete have[id]; }
    this.shapes = Object.values(have);
    if (this.sheet) { this.miniDots?.(); this.drawEdit(); }
  }
  mkShape(d, key) {
    const g = d.t === 'line' ? this.G.line : d.t === 'sig' ? this.G.sig : this.G.item, base = d.t === 'line' ? 'ln' : d.t === 'sig' ? 'sig' : 'it';
    const s = {id: d.id, t: d.t, sheet: d.sheet, pts: d.pts, key, el: svg(d.t === 'box' ? 'rect' : d.t === 'poly' ? 'polygon' : 'polyline', {}, g)};
    s.el.dataset.id = d.id; s.el.dataset.base = base;
    if (d.t === 'line' || d.t === 'sig') { s.hit = svg('polyline', {class: 'hit'}); s.hit.dataset.id = d.id; g.prepend(s.hit); }
    this.setShapeGeom(s, d.pts, key); this.showShape(s);
    return s;
  }
  setShapeGeom(s, pts, key) {
    s.pts = pts; s.key = key;
    if (s.t === 'box') { for (const [k, v] of Object.entries({x: pts[0][0], y: pts[0][1], width: pts[1][0] - pts[0][0], height: pts[1][1] - pts[0][1]})) s.el.setAttribute(k, v); return; }
    const p = pts.map(q => q.join(',')).join(' '); s.el.setAttribute('points', p); s.hit?.setAttribute('points', p);
  }
  showShape(s) { const v = !this.sheet || s.sheet === this.sheet.id ? '' : 'none'; s.el.style.display = v; if (s.hit) s.hit.style.display = v; }
  dropShape(s) { s.el.remove(); s.hit?.remove(); }

  // geometry edit of one object. spec = {id, sheet, box: [x0, y0, x1, y1], onCommit(box)} for a symbol (body drag moves, 8 handles resize)
  // or {id, sheet, pts: [[x, y]…], onCommit(pts)} for a line (vertex drag, midpoint handle adds a vertex, Alt-click removes one; Alt frees the axis snap)
  setEdit(spec) { this.edit = spec; this.eBox = spec?.box?.slice() || null; this.ePts = spec?.pts?.map(q => q.slice()) || null; this.root.classList.toggle('editing', !!spec); this.drawEdit(); }
  // collect clicked points on the drawing: spec = {many, onDone(pts), onCancel(), from?: [x, y]} or null. Enter / double-click finishes, Esc cancels
  collect(spec) {
    this.col = spec && {...spec, pts: spec.from ? [spec.from.slice()] : [], cur: null, base: spec.from ? 1 : 0}; this.root.classList.toggle('drawing', !!spec || !!this.tool); this.drawEdit();
  }
  colAdd(p, free) {
    const C = this.col, q = C.pts.at(-1);
    if (q && !free) { const dx = Math.abs(p[0] - q[0]), dy = Math.abs(p[1] - q[1]); if (dx < 10 / this.view.k * 2 || dy < 10 / this.view.k * 2) p = dx < dy ? [q[0], p[1]] : [p[0], q[1]]; }
    C.pts.push(p.map(Math.round)); if (!C.many) this.colEnd(true); else this.drawEdit();
  }
  colEnd(ok) {
    const C = this.col; if (!C) return; this.collect(null);
    const pts = C.pts.slice(C.base);
    if (ok && pts.length >= (C.many ? 1 : 1) && (C.pts.length >= 2 || !C.many)) C.onDone(C.pts); else C.onCancel?.();
  }
  drawEdit() {
    const g = this.G.edit; g.replaceChildren(); const E = this.edit, k = this.view.k, r = 6 / k;
    if (E && E.sheet === this.sheet?.id && E.pts) {
      const P = this.ePts;
      svg('polyline', {points: P.map(q => q.join(',')).join(' '), class: 'e-path'}, g);
      P.slice(1).forEach((q, i) => svg('circle', {cx: (q[0] + P[i][0]) / 2, cy: (q[1] + P[i][1]) / 2, r: r * .6, class: 'e-m', 'data-eh': 's' + i}, g));
      P.forEach((q, i) => svg('circle', {cx: q[0], cy: q[1], r, class: 'e-h', 'data-eh': 'v' + i}, g));
    } else if (E && E.sheet === this.sheet?.id) {
      const [x0, y0, x1, y1] = this.eBox, mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
      svg('rect', {x: x0, y: y0, width: x1 - x0, height: y1 - y0, class: 'e-body', 'data-eh': 'move'}, g);
      for (const [n, x, y] of [['nw', x0, y0], ['n', mx, y0], ['ne', x1, y0], ['e', x1, my], ['se', x1, y1], ['s', mx, y1], ['sw', x0, y1], ['w', x0, my]])
        svg('rect', {x: x - r, y: y - r, width: 2 * r, height: 2 * r, class: 'e-h', 'data-eh': n}, g);
    }
    const C = this.col;
    if (C) { const L = [...C.pts, ...(C.cur ? [C.cur] : [])]; if (L.length > 1) svg('polyline', {points: L.map(q => q.join(',')).join(' '), class: 'e-path e-draft'}, g); C.pts.forEach(q => svg('circle', {cx: q[0], cy: q[1], r: r * .8, class: 'e-h'}, g)); }
  }
  dragEdit(p, free) {
    const d = this.eDrag;
    if (this.ePts) {
      const i = +d.h.slice(1), q = p.slice(), nb = [this.ePts[i - 1], this.ePts[i + 1]].filter(Boolean), tol = 8 / this.view.k;
      if (!free) for (const n of nb) { if (Math.abs(q[0] - n[0]) < tol) q[0] = n[0]; if (Math.abs(q[1] - n[1]) < tol) q[1] = n[1]; }
      this.ePts[i] = q.map(Math.round); this.drawEdit(); return;
    }
    const dx = p[0] - d.p[0], dy = p[1] - d.p[1]; let [x0, y0, x1, y1] = d.box; const h = d.h;
    if (h === 'move') { x0 += dx; x1 += dx; y0 += dy; y1 += dy; }
    else { if (h.includes('w')) x0 += dx; if (h.includes('e')) x1 += dx; if (h.includes('n')) y0 += dy; if (h.includes('s')) y1 += dy; }
    if (x1 - x0 < 8) [x0, x1] = [d.box[0], d.box[2]];   // never inside out or vanishing
    if (y1 - y0 < 8) [y0, y1] = [d.box[1], d.box[3]];
    this.eBox = [x0, y0, x1, y1]; this.drawEdit();
  }

  setSheet(id, fit = true) {
    const s = this.D.sheets.find(x => x.id === id) || this.D.sheets[0];
    if (this.sheet === s) { if (fit) this.fit(); return; }
    this.sheet = s;
    for (const [, n] of this.tiles) n.remove(); this.tiles.clear();
    this.miniDots(); const sp = $('.gspot', this.root); if (sp) sp.style.display = this.spotSheet === s.id ? '' : 'none';
    this.sheetSel.value = s.id;
    for (const b of this.root.querySelectorAll('.v-thumb')) b.setAttribute('aria-selected', b.dataset.sheet === s.id);
    this.drawNav();
    this.prev.hidden = !s.preview; this.prev.style.cssText = `width:${s.w}px;height:${s.h}px`;
    if (s.preview) this.prev.src = this.files + s.preview;
    this.stage.style.width = s.w + 'px'; this.stage.style.height = s.h + 'px';
    const mini = $('img', this.mini); this.mini.hidden = !s.preview; if (s.preview) mini.src = this.files + s.preview;
    for (const x of this.shapes) this.showShape(x);
    for (const [hid, p] of Object.entries(this.pins)) p.el.style.display = p.sheet === s.id ? '' : 'none';
    this.drawMarks(); this.drawMarkups(); this.drawDiff?.(); this.drawEdit();
    if (fit) this.fit(false); else this.render();
    this.onView('sheet');
  }

  // thumbnail grid of every sheet's preview; picking one opens it fitted
  thumbs(on = this.root.querySelector('.v-thumbs').hidden) {
    const box = $('.v-thumbs', this.root), g = $('.v-thumbs-g', box);
    box.hidden = !on; this.root.classList.toggle('thumbs-on', on);
    $('[data-v="thumbs"]', this.root).setAttribute('aria-pressed', on);
    if (!on || !this.D) return;
    g.innerHTML = this.D.sheets.map(s => `<button class="v-thumb" role="option" data-sheet="${esc(s.id)}" aria-selected="${s === this.sheet}">
      <span class="v-thumb-i" style="aspect-ratio:${s.w}/${s.h}">${s.preview ? `<img alt="" loading="lazy" draggable="false" src="${esc(this.files + s.preview)}">` : ''}</span>
      <span class="small">${esc(t('v.sheetN', {s: s.id}))}</span>${(() => { const k = this.sheetStats?.(s.id); return k && k.n ? `<span class="v-thumb-p"><i style="width:${(100 * k.done / k.n).toFixed(1)}%"></i></span><span class="small faint">${k.done}/${k.n}</span>` : ''; })()}</button>`).join('');
    ($('[aria-selected="true"]', g) || g.firstElementChild)?.focus({preventScroll: false});
  }

  // edge buttons: previous / next sheet, revealed when the pointer nears the left / right edge
  sheetAt(step) { const L = this.D?.sheets || [], i = L.indexOf(this.sheet); return L[i + step] || null; }
  drawNav() {
    for (const b of this.root.querySelectorAll('.v-nav')) {
      const s = this.sheetAt(+b.dataset.step); b.hidden = !s;
      if (s) { const lbl = t('v.sheetN', {s: s.id}); b.title = t(+b.dataset.step < 0 ? 'v.prevSheet' : 'v.nextSheet') + ': ' + lbl; b.setAttribute('aria-label', b.title); }
    }
  }

  // classFn(shape) -> extra class string (status, package, selection)
  paint(classFn) { for (const s of this.shapes) s.el.setAttribute('class', `${s.el.dataset.base} ${classFn(s)}`); }

  setPins(holds, stateFn, selected) {
    const want = new Set();
    for (const h of holds) {
      if (!h.xy) continue; want.add(h.id);
      let p = this.pins[h.id];
      if (!p) { p = this.pins[h.id] = {sheet: h.sheet, el: svg('circle', {cx: h.xy[0], cy: h.xy[1], r: 8}, this.G.pin)}; p.el.dataset.hold = h.id; }
      p.el.style.display = h.sheet === this.sheet?.id ? '' : 'none';
      p.el.setAttribute('class', `pin s-${stateFn(h)}${selected === h.id ? ' sel' : ''}`);
    }
    for (const id in this.pins) if (!want.has(id)) { this.pins[id].el.remove(); delete this.pins[id]; }
    this.miniDots(holds, stateFn, selected);
    this.sizedK = 0; this.render();   // new pins: size them on the next frame
  }

  // loupe: a round lens that follows the pointer and shows the 600 dpi sheet at 3x the current zoom (tiny tags, smudged digits)
  loupe(on = !this.lensOn) {
    this.lensOn = on; this.root.classList.toggle('lens-on', on);
    this.root.querySelector('.v-loupe')?.setAttribute('aria-pressed', on);
    if (!this.lens) { this.lens = document.createElement('canvas'); this.lens.className = 'v-lens'; this.lens.setAttribute('aria-hidden', 'true'); this.root.append(this.lens); }
    this.lens.hidden = true;
  }
  async lensAt(e) {
    const L = this.lens, s = this.sheet; if (!L || !s) return;
    if (e.target.closest('.v-tools, .v-mini, .v-legend, .v-nav, .v-thumbs, .dock, .fab-row')) { L.hidden = true; return; }
    const r = this.root.getBoundingClientRect(), D = 240, Z = 3, dpr = Math.min(2, devicePixelRatio || 1);
    L.style.transform = `translate(${e.clientX - r.left - D / 2}px, ${e.clientY - r.top - D / 2}px)`; L.hidden = false;
    const [x, y] = this.toSheet(e.clientX, e.clientY), half = D / 2 / (this.view.k * Z), tok = this.lensTok = (this.lensTok || 0) + 1;
    const S = D * dpr / (2 * half), x0 = Math.max(0, x - half), y0 = Math.max(0, y - half), x1 = Math.min(s.w, x + half), y1 = Math.min(s.h, y + half);
    const c = x1 > x0 && y1 > y0 ? await this.composite(s.id, [x0, y0, x1, y1], (x1 - x0) * S) : null;
    if (tok !== this.lensTok || !this.lensOn) return;
    L.width = L.height = D * dpr; const g = L.getContext('2d');
    g.filter = getComputedStyle(L).getPropertyValue('--inv').trim() === '1' ? 'invert(.9) hue-rotate(180deg)' : 'none';   // night drawing
    g.fillStyle = '#fff'; g.fillRect(0, 0, L.width, L.height);
    if (c) g.drawImage(c, (x0 - x + half) * S, (y0 - y + half) * S);   // off-sheet part of the lens stays blank
    g.filter = 'none'; g.strokeStyle = 'rgba(14,165,233,.8)'; g.lineWidth = dpr; g.beginPath(); g.moveTo(L.width / 2 - 10 * dpr, L.height / 2); g.lineTo(L.width / 2 + 10 * dpr, L.height / 2); g.moveTo(L.width / 2, L.height / 2 - 10 * dpr); g.lineTo(L.width / 2, L.height / 2 + 10 * dpr); g.stroke();
  }

  // a ripple at a sheet point (a coordinate quoted in a hold reason, say), gone after the animation
  // spotlight: dims the sheet outside the selection (box in sheet px), or clears it
  spot(sheet, box) {
    const p = $('.gspot', this.root), s = this.D?.sheets.find(x => x.id === sheet);
    if (!box || !s) { p.removeAttribute('d'); p.classList.remove('on'); return; }
    const [x0, y0, x1, y1] = box, r = 24;
    p.setAttribute('d', `M-5000,-5000H${s.w + 5000}V${s.h + 5000}H-5000Z M${x0 + r},${y0}H${x1 - r}Q${x1},${y0} ${x1},${y0 + r}V${y1 - r}Q${x1},${y1} ${x1 - r},${y1}H${x0 + r}Q${x0},${y1} ${x0},${y1 - r}V${y0 + r}Q${x0},${y0} ${x0 + r},${y0}Z`);
    this.spotSheet = sheet; p.style.display = sheet === this.sheet?.id ? '' : 'none'; p.classList.add('on');
  }
  // ghost: a value being typed, previewed on the drawing next to what it describes (g = {sheet, x, y, cap, text} or null)
  ghost(g) {
    let n = this.G.pin.querySelector('.ghost');
    if (!g || g.sheet !== this.sheet?.id) { n?.remove(); return; }
    if (!n) { n = svg('g', {class: 'ghost'}, this.G.pin); svg('rect', {rx: 14}, n); svg('text', {class: 'g-cap'}, n); svg('text', {class: 'g-val'}, n); }
    const [r, cap, val] = n.children; cap.textContent = g.cap; val.textContent = g.text;
    cap.setAttribute('x', g.x); cap.setAttribute('y', g.y - 74); val.setAttribute('x', g.x); val.setAttribute('y', g.y - 14);
    const a = cap.getBBox(), b = val.getBBox(), x0 = Math.min(a.x, b.x) - 18, y0 = a.y - 12;
    r.setAttribute('x', x0); r.setAttribute('y', y0); r.setAttribute('width', Math.max(a.x + a.width, b.x + b.width) + 18 - x0); r.setAttribute('height', b.y + b.height + 12 - y0);
  }
  ping(x, y) { const c = svg('circle', {cx: x, cy: y, r: 60, class: 'ping'}, this.G.pin); setTimeout(() => c.remove(), 1700); }

  // callout: a small label pinned next to a sheet point (the selected hold), kept in place while panning and zooming
  callout(c) {   // c = {sheet, x, y, html} or null
    this.co = c; let n = this.root.querySelector('.v-call');
    if (!c) { n?.remove(); return; }
    if (!n) { n = el('<div class="v-call" aria-hidden="true"></div>'); this.root.append(n); }
    n.innerHTML = c.html; this.placeCallout();
  }
  placeCallout() {
    const n = this.root.querySelector('.v-call'), c = this.co; if (!n || !c) return;
    const {x, y, k} = this.view, sx = (c.x - x) * k, sy = (c.y - y) * k, r = this.root.getBoundingClientRect();
    const on = c.sheet === this.sheet?.id && sx > -40 && sy > -40 && sx < r.width + 40 && sy < r.height + 40 && !this.root.classList.contains('peek');
    n.hidden = !on; if (!on) return;
    const left = sx + 18 + n.offsetWidth > r.width - 8;   // near the right edge: hang it on the other side of the pin
    n.classList.toggle('flip', left); n.style.transform = `translate(${Math.round(left ? sx - 18 - n.offsetWidth : sx + 18)}px, ${Math.round(sy - 18)}px)`;
  }

  // minimap: one dot per hold on this sheet, coloured by state, so what is left shows at a glance
  miniDots(holds = this.dotArgs?.[0] || [], stateFn = this.dotArgs?.[1], selected = this.dotArgs?.[2]) {
    this.dotArgs = [holds, stateFn, selected];
    const g = this.mini.querySelector('.v-mdots'), s = this.sheet; if (!g || !s || !stateFn) return;
    g.setAttribute('viewBox', `0 0 ${s.w} ${s.h}`); const r = Math.max(s.w, s.h) / 90;
    const rt = this.route?.[s.id];   // sweep route through the open holds, under the dots
    g.innerHTML = (rt?.length > 1 ? `<polyline class="mroute" points="${rt.map(p => p.join(',')).join(' ')}" stroke-width="${r * .55}"/>` : '') + holds.filter(h => h.xy && h.sheet === s.id).map(h => `<circle class="md s-${stateFn(h)}${h.id === selected ? ' sel' : ''}" cx="${h.xy[0]}" cy="${h.xy[1]}" r="${h.id === selected ? r * 1.6 : r}"/>`).join('');
  }

  miniRoute(bySheet) { this.route = bySheet; this.miniDots(); }

  // reviewer markups (clouds, arrows, notes) in sheet px; text is set with textContent
  setTool(k) { this.tool = this.tool === k ? null : k; this.root.classList.toggle('drawing', !!this.tool); for (const b of this.root.querySelectorAll('.v-mk')) b.setAttribute('aria-pressed', b.dataset.v === this.tool); }
  setMarkups(list = [], sel = null) { this.mks = list; this.mkSel = sel; this.drawMarkups(); }
  drawMarkups() {
    this.G.mk.replaceChildren();
    for (const m of this.mks || []) if (m.sheet === this.sheet?.id) {
      const g = svg('g', {class: 'mk' + (m.id === this.mkSel ? ' sel' : '')}, this.G.mk), d = mkPath(m), [x, y] = m.pts[0]; g.dataset.markup = m.id;
      if (d) { svg('path', {d, class: 'hit'}, g); svg('path', {d, class: 'mk-s'}, g); }
      if (m.text) svg('text', {x: d ? x : x + 20, y: d ? y - 20 : y + 20, class: 'mk-t'}, g).textContent = m.text;
      if (m.kind === 'text') svg('circle', {cx: x, cy: y, r: 14, class: 'mk-dot'}, g);
    }
  }
  drawDraft() {
    this.G.mk.querySelector('.mk-draft')?.remove();
    if (this.draft?.kind === 'sym') { const [[a, b], [c, d]] = this.draft.pts; svg('rect', {x: Math.min(a, c), y: Math.min(b, d), width: Math.abs(c - a), height: Math.abs(d - b), class: 'mk-s mk-draft'}, this.G.mk); return; }
    const d = this.draft && mkPath(this.draft); if (d) svg('path', {d, class: 'mk-s mk-draft'}, this.G.mk);
  }

  drawLasso() {
    let r = this.ov.querySelector('.lasso'); const L = this.lasso;
    for (const p of Object.values(this.pins)) p.el.classList.remove('in-lasso');
    if (!L) { r?.remove(); return; }
    if (!r) r = svg('rect', {class: 'lasso'}, this.ov);
    const [[a, b], [c, d]] = L.pts, x0 = Math.min(a, c), y0 = Math.min(b, d), x1 = Math.max(a, c), y1 = Math.max(b, d);
    r.setAttribute('x', x0); r.setAttribute('y', y0); r.setAttribute('width', x1 - x0); r.setAttribute('height', y1 - y0); r.setAttribute('stroke-width', 2 / this.view.k);
    for (const p of Object.values(this.pins)) if (p.sheet === this.sheet?.id) { const cx = +p.el.getAttribute('cx'), cy = +p.el.getAttribute('cy'); if (cx >= x0 && cx <= x1 && cy >= y0 && cy <= y1) p.el.classList.add('in-lasso'); }
  }
  // markers (package limits): [{x, y, sheet, label}]
  setMarks(marks = []) { this.marks = marks; this.drawMarks(); }
  drawMarks() {
    this.G.mark.replaceChildren();
    for (const m of this.marks || []) if (m.sheet === this.sheet?.id) {
      const g = svg('g', {class: 'lim', transform: `translate(${m.x} ${m.y})`}, this.G.mark);
      svg('rect', {x: -1, y: -1, width: 2, height: 2, class: 'lim', 'data-mk': 1}, g).dataset.scale = 1;
      svg('title', {}, g).textContent = m.label;
    }
    this.sizedK = 0; this.render();
  }

  // changes on the drawing: each reviewer edit as "col  old -> new" above its object (list = [{sheet, x, y, col, from, to}])
  setDiff(list = []) {
    this.diffs = list; const b = $('[data-v="diff"]', this.root);
    b.hidden = !list.length; b.querySelector('.v-diff-n').textContent = list.length || '';
    if (!list.length) this.diffOn = false;
    this.drawDiff();
  }
  showDiff(on) { this.diffOn = on; $('[data-v="diff"]', this.root).setAttribute('aria-pressed', on); this.drawDiff(); }
  drawDiff() {
    const g = this.G.diff; g.replaceChildren();
    if (!this.diffOn) return;
    const placed = [];
    for (const d of this.diffs || []) if (d.sheet === this.sheet?.id) {
      const n = svg('g', {class: 'df'}, g), r = svg('rect', {rx: 10}, n), cap = svg('text', {x: d.x, y: d.y - 64, class: 'df-c'}, n), tx = svg('text', {x: d.x, y: d.y - 12, class: 'df-t'}, n);
      cap.textContent = d.col; const o = svg('tspan', {class: 'df-o'}, tx); o.textContent = d.from || '—'; svg('tspan', {}, tx).textContent = '  →  '; svg('tspan', {class: 'df-n'}, tx).textContent = d.to;
      const a = cap.getBBox(), b = tx.getBBox(), x0 = Math.min(a.x, b.x) - 14, y0 = a.y - 8;
      const w = Math.max(a.x + a.width, b.x + b.width) + 14 - x0, h = b.y + b.height + 8 - y0;
      r.setAttribute('x', x0); r.setAttribute('y', y0); r.setAttribute('width', w); r.setAttribute('height', h);
      // dense corners: lift a label above any label it would cover (greedy, in drawing order)
      let dy = 0; for (let hit = true, k = 0; hit && k < 20; k++) { hit = false;
        for (const q of placed) if (x0 < q[0] + q[2] && q[0] < x0 + w && y0 + dy < q[1] + q[3] && q[1] < y0 + dy + h) { dy = q[1] - h - 12 - y0; hit = true; } }
      if (dy) n.setAttribute('transform', `translate(0 ${dy})`);
      placed.push([x0, y0 + dy, w, h]);
    }
  }
  // crosshair guides: full-width / full-height lines through the pointer and its sheet coordinates (600 dpi px)
  crosshair(on = !this.xhOn) {
    this.xhOn = on; this.root.classList.toggle('xh-on', on);
    $('[data-v="xhair"]', this.root).setAttribute('aria-pressed', on);
    if (!this.xh) { this.xh = el('<div class="v-xh" aria-hidden="true"><i class="h"></i><i class="v"></i><span></span></div>'); this.root.append(this.xh); }
    this.xh.hidden = true;
  }
  xhAt(e) {
    const r = this.root.getBoundingClientRect(), [x, y] = this.toSheet(e.clientX, e.clientY), s = this.sheet;
    const off = e.target.closest('.v-tools, .v-mini, .v-legend, .v-nav, .v-thumbs, .dock, .fab-row') || !s || x < 0 || y < 0 || x > s.w || y > s.h;
    this.xh.hidden = !!off; if (off) { this.xhPt = null; return; }
    this.xhPt = [Math.round(x), Math.round(y)];
    this.xh.style.setProperty('--x', e.clientX - r.left + 'px'); this.xh.style.setProperty('--y', e.clientY - r.top + 'px');
    this.xh.querySelector('span').textContent = `${this.xhPt[0]}, ${this.xhPt[1]}`;
  }

  // teammates' pointers on the drawing (m = {user, name, sheet, x, y, gone}); each fades out after 6 s without a move
  cursor(m) {
    this.curs ??= new Map(); let c = this.curs.get(m.user);
    if (m.gone) { c?.el.remove(); this.curs.delete(m.user); return; }
    if (!c) { let h = 0; for (const ch of m.user) h = (h * 31 + ch.charCodeAt(0)) % 360;
      c = {el: el(`<div class="v-cur" aria-hidden="true" style="--c:hsl(${h} 70% 46%)"><svg viewBox="0 0 16 16"><path d="M2 1l11 6-5 1.5L6 14z"/></svg><span></span></div>`)};
      this.root.append(c.el); this.curs.set(m.user, c); }
    Object.assign(c, m); c.el.querySelector('span').textContent = m.name; c.el.classList.remove('idle');
    clearTimeout(c.t); c.t = setTimeout(() => c.el.classList.add('idle'), 6000);
    this.placeCursors();
  }
  placeCursors() {
    if (!this.curs?.size) return;
    const {x, y, k} = this.view;
    for (const c of this.curs.values()) { const on = c.sheet === this.sheet?.id; c.el.hidden = !on; if (on) c.el.style.transform = `translate(${Math.round((c.x - x) * k)}px, ${Math.round((c.y - y) * k)}px)`; }
  }

  // ---------- camera
  fit(animate = true) {
    const r = this.root.getBoundingClientRect(), s = this.sheet; if (!s || !r.width) return;
    const k = Math.min((r.width - 32) / s.w, (r.height - 32) / s.h);
    this.go({k, x: (s.w - r.width / k) / 2, y: (s.h - r.height / k) / 2}, animate);
  }
  flyTo(x0, y0, x1, y1, {sheet, maxK = .42, minK = .3} = {}) {
    if (sheet && sheet !== this.sheet?.id) this.setSheet(sheet, false);
    const r = this.root.getBoundingClientRect();
    const k = clamp(Math.min(r.width / ((x1 - x0) * 1.6 + 600), r.height / ((y1 - y0) * 1.6 + 600)), minK, maxK);
    this.go({k, x: (x0 + x1) / 2 - r.width / k / 2, y: (y0 + y1) / 2 - r.height / k / 2}, true);
  }
  focus(id, opt) {
    const s = this.byId?.[id]; if (!s) return false;
    const xs = s.pts.map(p => p[0]), ys = s.pts.map(p => p[1]);
    this.flyTo(Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys), {sheet: s.sheet, ...opt});
    return true;
  }
  // after a click on the drawing: fly to the object. A line gets the test-package fit (the whole line in view); a symbol the usual close-up
  reveal(id) {
    const s = this.byId?.[id]; if (!s || s.sheet !== this.sheet?.id) return;
    this.focus(id, s.t === 'line' ? {minK: .04, maxK: .4} : undefined);
  }
  go(to, animate) {
    cancelAnimationFrame(this.anim); this.vel = null;
    if (!animate || reduced()) { Object.assign(this.view, to); this.render(); return; }
    const from = {...this.view}, t0 = performance.now(), d = 420;
    const r = this.root.getBoundingClientRect(), cx = r.width / 2, cy = r.height / 2;
    // interpolate the screen-centre point and log(k), so the motion feels like one camera move
    const fc = [from.x + cx / from.k, from.y + cy / from.k], tc = [to.x + cx / to.k, to.y + cy / to.k];
    const step = now => {
      const p = easeOut(Math.min(1, (now - t0) / d)), k = Math.exp(Math.log(from.k) + (Math.log(to.k) - Math.log(from.k)) * p);
      const c = [fc[0] + (tc[0] - fc[0]) * p, fc[1] + (tc[1] - fc[1]) * p];
      this.view = {k, x: c[0] - cx / k, y: c[1] - cy / k}; this.render();
      if (p < 1) this.anim = requestAnimationFrame(step);
    };
    this.anim = requestAnimationFrame(step);
  }
  zoomAt(mx, my, f) {
    const k = clamp(this.view.k * f, .02, 2.5);
    this.view.x += mx / this.view.k - mx / k; this.view.y += my / this.view.k - my / k; this.view.k = k; this.render();
  }
  zoomBy(f) { const r = this.root.getBoundingClientRect(); this.smoothZoom(r.width / 2, r.height / 2, f); }
  smoothZoom(mx, my, f) {   // eased wheel zoom toward the pointer
    this.zt = clamp((this.zt ?? this.view.k) * f, .02, 2.5); this.zm = [mx, my];
    if (reduced()) { this.zoomAt(mx, my, this.zt / this.view.k); this.zt = null; return; }
    if (this.zr) return;
    const step = () => {
      const d = this.zt / this.view.k;
      if (Math.abs(d - 1) < .002) { this.zoomAt(...this.zm, d); this.zt = null; this.zr = 0; return; }
      this.zoomAt(...this.zm, Math.pow(d, .28)); this.zr = requestAnimationFrame(step);
    };
    this.zr = requestAnimationFrame(step);
  }
  toSheet(cx, cy) { const r = this.root.getBoundingClientRect(); return [this.view.x + (cx - r.left) / this.view.k, this.view.y + (cy - r.top) / this.view.k]; }

  render() {
    if (!this.sheet) return;
    cancelAnimationFrame(this.rq);
    this.rq = requestAnimationFrame(() => this._render());
  }
  _render() {
    const {x, y, k} = this.view, r = this.root.getBoundingClientRect(), s = this.sheet;
    this.stage.style.transform = `translate(${-x * k}px,${-y * k}px) scale(${k})`;
    this.ov.setAttribute('viewBox', `${x} ${y} ${r.width / k} ${r.height / k}`);
    if (k !== this.sizedK) {   // zoom-scaled pins and marks: only when the zoom changes, not on every pan frame
      this.sizedK = k; if (this.edit) this.drawEdit();
      const pr = 7 / k;
      for (const id in this.pins) this.pins[id].el.setAttribute('r', pr);
      for (const n of this.G.mark.querySelectorAll('[data-mk]')) { const z = 9 / k; n.setAttribute('x', -z); n.setAttribute('y', -z); n.setAttribute('width', 2 * z); n.setAttribute('height', 2 * z); n.setAttribute('transform', 'rotate(45)'); }
    }
    // tile level: preview < 300 dpi < 600 dpi
    const level = !s.preview ? 'full' : k < .11 ? 'prev' : k < .3 && s.mid.length ? 'mid' : 'full';
    const set = level === 'prev' ? [] : level === 'mid' ? s.mid : s.tiles;
    const x1 = x + r.width / k, y1 = y + r.height / k, want = new Set();
    for (const tl of set) if (tl.x < x1 && tl.x + tl.w > x && tl.y < y1 && tl.y + tl.h > y) want.add(tl.src);
    for (const [src, n] of this.tiles) if (!want.has(src)) { n.remove(); this.tiles.delete(src); }
    for (const tl of set) if (want.has(tl.src) && !this.tiles.has(tl.src)) {
      const n = new Image(); n.className = 'tile'; n.decoding = 'async'; n.alt = ''; n.draggable = false;
      n.style.cssText = `left:${tl.x}px;top:${tl.y}px;width:${tl.w}px;height:${tl.h}px`;
      n.onload = () => n.classList.add('loaded'); n.src = this.files + tl.src;
      this.tileBox.append(n); this.tiles.set(tl.src, n);
    }
    this.zoomLbl.textContent = Math.round(k * 100) + '%';
    this.zoomLbl.title = level === 'full' ? '600 dpi' : level === 'mid' ? '300 dpi' : '150 dpi';
    // minimap
    const mw = 200, sc = mw / s.w, vp = $('.vp', this.mini);
    vp.style.cssText = `left:${clamp(x * sc, 0, mw)}px;top:${Math.max(0, y * sc)}px;width:${Math.min(mw, r.width / k * sc)}px;height:${r.height / k * sc}px`;
    this.mini.classList.toggle('hide', k < Math.min((r.width - 32) / s.w, (r.height - 32) / s.h) * 1.15);
    this.placeCallout(); this.placeCursors();
    this.onView('view');
  }

  // ---------- input
  bind() {
    const R = this.root;
    let drag = null, moved = false, pts = new Map(), pinch = null, hist = [];
    R.addEventListener('pointerdown', e => {
      if (e.target.closest('.v-tools, .v-mini, .v-legend, .v-nav, .v-thumbs, .dock, .fab-row, .zen-exit')) return;   // buttons over the drawing: a press must not start a pan (its pointer capture swallows the click)
      const eh = e.target.closest?.('[data-eh]');
      if (eh && this.edit && e.button === 0) {
        let h = eh.dataset.eh;
        if (this.ePts) {
          if (h[0] === 's') { const i = +h.slice(1), a = this.ePts[i], b = this.ePts[i + 1]; this.ePts.splice(i + 1, 0, [Math.round((a[0] + b[0]) / 2), Math.round((a[1] + b[1]) / 2)]); h = 'v' + (i + 1); }
          else if (e.altKey) { if (this.ePts.length > 2) { this.ePts.splice(+h.slice(1), 1); this.edit.onCommit(this.ePts.map(q => q.slice())); } return; }
        }
        this.eDrag = {h, p: this.toSheet(e.clientX, e.clientY), box: this.eBox?.slice()}; R.setPointerCapture(e.pointerId); return;
      }
      if (this.tool && e.button === 0) { const p = this.toSheet(e.clientX, e.clientY); this.draft = {kind: this.tool, pts: [p, p]}; R.setPointerCapture(e.pointerId); this.drawDraft(); return; }
      // lasso: Shift + drag a box; the view picks what is inside it (this.onLasso(box) with box in sheet px)
      if (e.shiftKey && e.button === 0 && this.onLasso) { const p = this.toSheet(e.clientX, e.clientY); this.lasso = {pts: [p, p], at: [e.clientX, e.clientY]}; R.setPointerCapture(e.pointerId); this.drawLasso(); return; }
      cancelAnimationFrame(this.anim); cancelAnimationFrame(this.inert);
      pts.set(e.pointerId, [e.clientX, e.clientY]);
      if (pts.size === 2) { const [a, b] = [...pts.values()]; pinch = {d: Math.hypot(a[0] - b[0], a[1] - b[1]), k: this.view.k}; drag = null; return; }
      drag = {x: e.clientX, y: e.clientY, vx: this.view.x, vy: this.view.y}; moved = false; hist = [[performance.now(), e.clientX, e.clientY]];
      R.setPointerCapture(e.pointerId);
    });
    R.addEventListener('pointermove', e => {
      if (this.eDrag) { this.dragEdit(this.toSheet(e.clientX, e.clientY), e.altKey); return; }
      if (this.col) { this.col.cur = this.toSheet(e.clientX, e.clientY); this.drawEdit(); }
      if (this.draft) { this.draft.pts[1] = this.toSheet(e.clientX, e.clientY); this.drawDraft(); return; }
      if (this.lasso) { this.lasso.pts[1] = this.toSheet(e.clientX, e.clientY); this.drawLasso(); return; }
      if (pts.has(e.pointerId)) pts.set(e.pointerId, [e.clientX, e.clientY]);
      if (pinch && pts.size === 2) {
        const [a, b] = [...pts.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]), r = R.getBoundingClientRect();
        this.zoomAt((a[0] + b[0]) / 2 - r.left, (a[1] + b[1]) / 2 - r.top, (pinch.k * d / pinch.d) / this.view.k); moved = true; return;
      }
      if (drag && this.lens) this.lens.hidden = true;
      if (drag) {
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 4) { moved = true; R.classList.add('panning'); this.hover(null); }
        if (moved) { this.view.x = drag.vx - dx / this.view.k; this.view.y = drag.vy - dy / this.view.k; this.render(); hist.push([performance.now(), e.clientX, e.clientY]); if (hist.length > 6) hist.shift(); }
        return;
      }
      this.hoverAt(e);
      if (this.xhOn) this.xhAt(e);
      if (this.lensOn) { cancelAnimationFrame(this.lensRaf); this.lensRaf = requestAnimationFrame(() => this.lensAt(e)); }
      const r = R.getBoundingClientRect(), edge = Math.min(96, r.width / 6);
      R.classList.toggle('near-l', e.clientX - r.left < edge); R.classList.toggle('near-r', r.right - e.clientX < edge);
    });
    const up = e => {
      if (this.eDrag) {
        const d = this.eDrag; this.eDrag = null;
        if (this.ePts) { this.edit?.onCommit(this.ePts.map(q => q.slice())); return; }
        const b = this.eBox.map(Math.round); if (b.join() !== d.box.join()) this.edit?.onCommit(b); else this.drawEdit(); return;
      }
      if (this.lasso) { const L = this.lasso; this.lasso = null; this.drawLasso();
        if (Math.hypot(e.clientX - L.at[0], e.clientY - L.at[1]) > 8) { const [[a, b], [c, d]] = L.pts; this.onLasso?.([Math.min(a, c), Math.min(b, d), Math.max(a, c), Math.max(b, d)]); return; }
        const n = document.elementFromPoint(e.clientX, e.clientY)?.closest?.('[data-id], [data-hold], [data-markup]');   // a Shift-click, not a box: an ordinary pick
        this.onPick(n ? {id: n.dataset.id, hold: n.dataset.hold, markup: n.dataset.markup} : null, e); return; }
      if (this.draft) { const m = this.draft; this.draft = null; this.drawDraft(); const [[a, b], [c, d]] = m.pts;
        if (m.kind === 'sym') { if (Math.min(Math.abs(c - a), Math.abs(d - b)) > 8) this.onAddBox?.(this.sheet.id, [Math.min(a, c), Math.min(b, d), Math.max(a, c), Math.max(b, d)].map(Math.round)); this.setTool(null); return; }
        if (m.kind === 'text' || Math.hypot(c - a, d - b) > 30) this.onMarkup({kind: m.kind, sheet: this.sheet.id, pts: (m.kind === 'text' ? [m.pts[0], m.pts[0]] : m.pts).map(q => q.map(Math.round))});
        this.setTool(null); return; }
      pts.delete(e.pointerId); if (pts.size < 2) pinch = null;
      if (!drag) return;
      R.classList.remove('panning');
      if (moved && hist.length > 1 && !reduced()) {   // inertia
        const [t0, x0, y0] = hist[0], [t1, x1, y1] = hist.at(-1), dt = Math.max(16, t1 - t0);
        let vx = (x1 - x0) / dt, vy = (y1 - y0) / dt;
        if (performance.now() - t1 < 80 && Math.hypot(vx, vy) > .15) {
          let last = performance.now();
          const step = now => {
            const d = now - last; last = now;
            this.view.x -= vx * d / this.view.k; this.view.y -= vy * d / this.view.k; this.render();
            vx *= Math.pow(.92, d / 16); vy *= Math.pow(.92, d / 16);
            if (Math.hypot(vx, vy) > .02) this.inert = requestAnimationFrame(step);
          };
          this.inert = requestAnimationFrame(step);
        }
      }
      if (!moved && e.type === 'pointerup' && this.col) { drag = null; this.colAdd(this.toSheet(e.clientX, e.clientY), e.altKey); return; }
      if (!moved && e.type === 'pointerup') {
        const n = document.elementFromPoint(e.clientX, e.clientY);
        const hit = n?.closest?.('[data-id], [data-hold], [data-markup]');
        this.onPick(hit ? {id: hit.dataset.id, hold: hit.dataset.hold, markup: hit.dataset.markup} : null, e);
      }
      drag = null;
    };
    R.addEventListener('pointerup', up); R.addEventListener('pointercancel', up);
    R.addEventListener('wheel', e => {
      if (e.target.closest('.v-thumbs')) return;
      e.preventDefault();
      const r = R.getBoundingClientRect(), f = Math.exp(-clamp(e.deltaY, -120, 120) * (e.ctrlKey ? .01 : .0025));
      this.smoothZoom(e.clientX - r.left, e.clientY - r.top, f);
    }, {passive: false});
    R.addEventListener('dblclick', e => { if (this.col?.many) { this.col.pts.pop(); this.colEnd(true); } });
    addEventListener('keydown', e => { if (!this.col || e.target.closest?.('input, textarea, select')) return; if (e.key === 'Enter') { e.preventDefault(); this.colEnd(true); } else if (e.key === 'Escape') { e.stopPropagation(); this.colEnd(false); } }, true);
    R.addEventListener('pointerleave', () => { this.hover(null); R.classList.remove('near-l', 'near-r'); });
    for (const b of R.querySelectorAll('.v-nav')) b.addEventListener('click', () => { const s = this.sheetAt(+b.dataset.step); if (s) this.setSheet(s.id, true); });
    // no native image/selection drag (the "ghost tile"): panning owns the mouse here
    for (const ev of ['dragstart', 'selectstart']) R.addEventListener(ev, e => { if (!e.target.closest?.('.v-tools select')) e.preventDefault(); });
    this.foldTools = (b, on = b ? !$('.v-tools', R).classList.contains('folded') : ls.get('v.fold', false)) => { const bar = $('.v-tools', R); b ||= $('.v-fold', bar); bar.classList.toggle('folded', on); b.setAttribute('aria-expanded', !on); b.title = t(on ? 'v.toolsShow' : 'v.toolsHide'); ls.set('v.fold', on); };
    this.foldTools(null, ls.get('v.fold', false));
    $('.v-tools', R).addEventListener('click', e => {
      const b = e.target.closest('[data-v]'); if (!b) return;
      ({fold: () => this.foldTools(b), diff: () => this.showDiff(!this.diffOn), xhair: () => this.crosshair(), share: () => this.shareMenu(b), fit: () => this.fit(), in: () => this.zoomBy(1.6), out: () => this.zoomBy(1 / 1.6), layers: () => this.legend(b), ov: () => this.toggleOverlays(), thumbs: () => this.thumbs(), loupe: () => this.loupe(), night: () => {
        // night drawing: an explicit day/night choice overrides "follow the theme"
        const R = document.documentElement, next = R.hasAttribute('data-night') ? 'day' : 'night';
        R.dataset.paper = next; try { localStorage.setItem('hitl.paper', next); } catch (e) { /* storage blocked */ }
        window.hitlNight?.();
      }, cloud: () => this.setTool('cloud'), arrow: () => this.setTool('arrow'), text: () => this.setTool('text'), sym: () => this.setTool('sym'), addline: () => this.onAddLine?.()})[b.dataset.v]();
    });
    addEventListener('keyup', e => { if (e.key.toLowerCase() === 'h') this.peek(false); if (e.key === 'Shift') R.classList.remove('shift'); });
    addEventListener('keydown', e => { if (e.key === 'Shift' && this.onLasso && !e.target.closest?.('input, textarea, select')) R.classList.add('shift'); }); addEventListener('blur', () => this.peek(false));
    const tb = $('.v-thumbs', R);
    tb.addEventListener('click', e => { const b = e.target.closest('.v-thumb'); if (b) { this.thumbs(false); this.setSheet(b.dataset.sheet, true); } else if (e.target === tb) this.thumbs(false); });
    tb.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); this.thumbs(false); $('[data-v="thumbs"]', R).focus(); } });
    this.sheetSel.addEventListener('change', () => this.setSheet(this.sheetSel.value, true));
    const miniGo = e => {
      const r = this.mini.getBoundingClientRect(), s = this.sheet, sc = r.width / s.w, rr = R.getBoundingClientRect();
      const cx = (e.clientX - r.left) / sc, cy = (e.clientY - r.top) / sc;
      this.go({...this.view, x: cx - rr.width / this.view.k / 2, y: cy - rr.height / this.view.k / 2}, e.type === 'click');
    };
    this.mini.addEventListener('click', miniGo);
    this.mini.addEventListener('pointermove', e => { if (e.buttons === 1) miniGo(e); });
    new ResizeObserver(() => this.render()).observe(R);
  }

  // compare with the source drawing: hold H to peek, O / eye button to toggle the overlays
  peek(on) { const hide = !!on || !!this.ovOff; if (hide) this.hover(null); this.root.classList.toggle('peek', hide); }
  toggleOverlays() { this.ovOff = !this.ovOff; $('[data-v=ov]', this.root).setAttribute('aria-pressed', !this.ovOff); this.peek(false); }

  hoverAt(e) {
    const n = e.target.closest?.('[data-id], [data-hold], [data-markup]');
    const id = n?.dataset.id || (n?.dataset.hold && 'hold:' + n.dataset.hold) || (n?.dataset.markup && 'mk:' + n.dataset.markup);
    if (id !== this.hid) {
      this.hid = id; clearTimeout(this.ht);
      this.G.line.parentNode.querySelectorAll('.hover').forEach(x => x.classList.remove('hover'));
      if (!id) return this.hover(null);
      (this.byId?.[n.dataset.id]?.el || n).classList.add('hover');
      this.ht = setTimeout(() => this.hover(this.info(n.dataset.id ? {id: n.dataset.id} : n.dataset.hold ? {hold: n.dataset.hold} : {markup: n.dataset.markup})), 140);
    }
    if (this.hc.classList.contains('show')) this.placeHc(e);
    this.lastE = e;
  }
  hover(html) {
    if (!html) { this.hc.classList.remove('show'); this.hid = null; return; }
    this.hc.innerHTML = html; this.placeHc(this.lastE); this.hc.classList.add('show');
  }
  placeHc(e) {
    if (!e) return;
    const w = this.hc.offsetWidth, h = this.hc.offsetHeight;
    this.hc.style.left = Math.min(innerWidth - w - 8, e.clientX + 14) + 'px';
    this.hc.style.top = (e.clientY + 18 + h > innerHeight ? e.clientY - h - 12 : e.clientY + 18) + 'px';
  }

  legend(btn) {
    const old = $('.v-legend', this.root); if (old) { old.remove(); return; }
    const count = t => this.shapes.filter(s => s.sheet === this.sheet.id && (t === 'item' ? s.t === 'box' || s.t === 'poly' : s.t === t)).length;
    const pins = Object.values(this.pins).filter(p => p.sheet === this.sheet.id).length;
    const row = (k, c, label, n) => `<label class="check"><input type="checkbox" data-l="${k}" ${this.layers[k] ? 'checked' : ''}><span class="v-sw" style="background:${c}"></span>${esc(label)}<span class="num">${n}</span></label>`;
    const box = el(`<div class="v-legend"><div class="eyebrow">${esc(t('v.layers'))}</div>
      ${row('line', 'var(--st-none)', t('v.lines'), count('line'))}${row('item', 'var(--st-none)', t('v.items'), count('item'))}
      ${row('sig', 'var(--st-corr)', t('v.signals'), count('sig'))}${row('pin', 'var(--st-open)', t('v.pins'), pins)}${row('mk', 'var(--danger)', t('v.markups'), (this.mks || []).filter(m => m.sheet === this.sheet.id).length)}
      <div class="eyebrow" style="margin-top:4px">${esc(t('v.colours'))}</div>
      ${[['open', 'st-open'], ['defer', 'st-defer'], ['accept', 'st-done'], ['reject', 'st-reject'], ['corrected', 'st-corr'], ['checked', 'st-done'], ['ok', 'st-none']]
        .map(([k, c]) => `<div class="row small"><span class="v-sw" style="background:var(--${c})"></span>${esc(t(k === 'checked' ? 'v.checked' : 'st.' + k))}</div>`).join('')}</div>`);
    box.addEventListener('change', e => {
      const k = e.target.dataset.l; this.layers[k] = e.target.checked;
      this.G[{item: 'item', sig: 'sig', pin: 'pin', mk: 'mk'}[k] || 'line'].style.display = e.target.checked ? '' : 'none';
    });
    this.root.append(box);
    const off = ev => { if (!box.contains(ev.target) && ev.target !== btn && !btn.contains(ev.target)) { box.remove(); removeEventListener('pointerdown', off, true); } };
    setTimeout(() => addEventListener('pointerdown', off, true));
  }

  // ---------- images for the inspector and reports
  /** Composite the drawing for a box (sheet px) into a canvas of width outW; overlay(ctx, scale, x0, y0) draws on top. */
  async composite(sheetId, [x0, y0, x1, y1], outW, overlay) {
    const s = this.D.sheets.find(x => x.id === sheetId); if (!s) return null;
    x0 = Math.max(0, x0); y0 = Math.max(0, y0); x1 = Math.min(s.w, x1); y1 = Math.min(s.h, y1);
    const sc = outW / (x1 - x0), c = document.createElement('canvas');
    c.width = Math.round(outW); c.height = Math.round((y1 - y0) * sc);
    const ctx = c.getContext('2d'); ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height);
    const set = sc < .3 && s.mid.length ? s.mid : s.tiles.length ? s.tiles : [];
    const use = set.filter(tl => tl.x < x1 && tl.x + tl.w > x0 && tl.y < y1 && tl.y + tl.h > y0);
    if (!use.length && s.preview) {
      const im = await loadImg(this.files + s.preview);
      if (im) { const k = im.naturalWidth / s.w; ctx.drawImage(im, x0 * k, y0 * k, (x1 - x0) * k, (y1 - y0) * k, 0, 0, c.width, c.height); }
    }
    for (const tl of use) {
      const im = await loadImg(this.files + tl.src); if (!im) continue;
      const k = im.naturalWidth / tl.w;  // image px per sheet px (0.5 for 300 dpi tiles)
      const ix0 = Math.max(x0, tl.x), iy0 = Math.max(y0, tl.y), ix1 = Math.min(x1, tl.x + tl.w), iy1 = Math.min(y1, tl.y + tl.h);
      ctx.drawImage(im, (ix0 - tl.x) * k, (iy0 - tl.y) * k, (ix1 - ix0) * k, (iy1 - iy0) * k, (ix0 - x0) * sc, (iy0 - y0) * sc, (ix1 - ix0) * sc, (iy1 - iy0) * sc);
    }
    overlay?.(ctx, sc, x0, y0);
    return c;
  }
  // share: a link that reopens this exact view, or a picture of it (drawing + hold pins + markups + a caption strip).
  // this.shareInfo() (set by the view) gives {hash, caption}; the link adds v=sheet,x,y,k to that hash.
  viewLink() {
    const v = this.view, info = this.shareInfo?.() || {}, [path, q = ''] = (info.hash || location.hash).split('?'), p = new URLSearchParams(q);
    p.set('v', [this.sheet.id, Math.round(v.x), Math.round(v.y), v.k.toFixed(4)].join(','));
    return location.origin + location.pathname + path + '?' + p;
  }
  async picture() {
    const r = this.root.getBoundingClientRect(), v = this.view, s = this.sheet, info = this.shareInfo?.() || {};
    const box = [v.x, v.y, v.x + r.width / v.k, v.y + r.height / v.k], css = getComputedStyle(this.root), col = n => css.getPropertyValue('--st-' + n).trim() || '#888';
    const [holds = [], stateFn] = this.dotArgs || [];
    const c = await this.composite(s.id, box, Math.min(2400, r.width * 2), (g, sc, x0, y0) => {
      paintMarkups(g, sc, x0, y0, (this.mks || []).filter(m => m.sheet === s.id));
      for (const h of holds) if (h.xy && h.sheet === s.id && stateFn) { const st = stateFn(h), c2 = {open: 'open', defer: 'defer', reject: 'reject'}[st] || 'done';
        g.beginPath(); g.arc((h.xy[0] - x0) * sc, (h.xy[1] - y0) * sc, Math.max(5, 14 * sc), 0, 7); g.fillStyle = col(c2); g.globalAlpha = .85; g.fill(); g.globalAlpha = 1;
        g.font = `600 ${Math.max(11, 30 * sc)}px Segoe UI, sans-serif`; g.fillText(h.id, (h.xy[0] - x0) * sc + Math.max(8, 20 * sc), (h.xy[1] - y0) * sc + 4); }
    });
    if (!c) return null;
    const out = document.createElement('canvas'), bar = 44; out.width = c.width; out.height = c.height + bar;   // caption strip under the drawing
    const g = out.getContext('2d'); g.drawImage(c, 0, 0); g.fillStyle = '#111827'; g.fillRect(0, c.height, out.width, bar);
    g.fillStyle = '#fff'; g.font = '600 18px Segoe UI, sans-serif'; g.textBaseline = 'middle';
    g.fillText([info.caption, t('v.sheetN', {s: s.id}), new Date().toISOString().slice(0, 16).replace('T', ' ')].filter(Boolean).join('  ·  ').slice(0, 160), 16, c.height + bar / 2);
    return new Promise(res => out.toBlob(res, 'image/png'));
  }
  shareMenu(btn) {
    const done = (ok, msg) => toast(ok ? msg : t('sh.failed'), {kind: ok ? 'ok' : 'err'});
    menu(btn, [{label: t('sh.title')},
      {text: t('sh.link'), icon: 'link', act: async () => { try { await navigator.clipboard.writeText(this.viewLink()); done(true, t('sh.linkDone')); } catch { done(false); } }},
      {text: t('sh.pic'), icon: 'grid', act: async () => {   // the blob promise goes straight into ClipboardItem so the click's user activation still counts
        try { await navigator.clipboard.write([new ClipboardItem({'image/png': this.picture()})]); done(true, t('sh.picDone')); }
        catch { done(false); } }},
      {text: t('sh.save'), icon: 'download', act: async () => { const b = await this.picture(); if (!b) return done(false);
        const a = el(`<a download="${esc((this.shareInfo?.().file || 'view') + '_' + this.sheet.id)}.png"></a>`); a.href = URL.createObjectURL(b); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 4000); }}]);
  }
  setViewParam(s) {   // "sheet,x,y,k" from a shared link
    const [id, x, y, k] = String(s).split(','), v = {x: +x, y: +y, k: +k};
    if (!this.D?.sheets.some(z => z.id === id) || ![v.x, v.y, v.k].every(Number.isFinite) || v.k <= 0) return false;
    if (id !== this.sheet?.id) this.setSheet(id, false);
    this.go(v, true); return true;
  }
  async crop(id, outW = 680) {
    const s = this.byId[id]; if (!s) return null;
    const xs = s.pts.map(p => p[0]), ys = s.pts.map(p => p[1]);
    const pad = s.t === 'line' ? 160 : 260, bw = Math.max(...xs) - Math.min(...xs), bh = Math.max(...ys) - Math.min(...ys);
    const cx = (Math.max(...xs) + Math.min(...xs)) / 2, cy = (Math.max(...ys) + Math.min(...ys)) / 2;
    const half = Math.max(bw + 2 * pad, (bh + 2 * pad) * 1.6, 900) / 2;  // landscape crop
    const box = [cx - half, cy - half / 1.6, cx + half, cy + half / 1.6];
    return this.composite(s.sheet, box, outW, (ctx, sc, x0, y0) => {
      ctx.strokeStyle = 'rgba(14,165,233,.9)'; ctx.lineWidth = 3; ctx.lineJoin = 'round';
      ctx.beginPath();
      if (s.t === 'box') { ctx.strokeRect((s.pts[0][0] - x0) * sc - 4, (s.pts[0][1] - y0) * sc - 4, bw * sc + 8, bh * sc + 8); return; }
      s.pts.forEach((p, i) => ctx[i ? 'lineTo' : 'moveTo']((p[0] - x0) * sc, (p[1] - y0) * sc));
      if (s.t === 'poly') ctx.closePath();
      ctx.globalAlpha = .6; ctx.lineWidth = 6; ctx.stroke();
    });
  }

  destroy() { this.hc.remove(); cancelAnimationFrame(this.anim); cancelAnimationFrame(this.inert); }
}
