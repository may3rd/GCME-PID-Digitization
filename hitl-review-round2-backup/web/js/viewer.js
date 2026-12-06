// P&ID viewer: preview image underneath, 300 / 600 dpi tiles for the visible area, SVG overlay in sheet px.
// Smooth wheel / pinch zoom, inertial pan, eased fly-to, minimap, hover card, layer legend.
import {$, clamp, el, esc, icon, reduced} from './util.js';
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
      <svg class="v-ov" aria-label="${esc(t('v.overlay'))}"><path class="gspot" fill-rule="evenodd"></path><g class="gl"></g><g class="gs"></g><g class="gi"></g><g class="gk"></g><g class="gm"></g><g class="gp"></g></svg>
      <div class="v-tools" role="toolbar">
        <select class="select v-sheet" aria-label="${esc(t('v.sheet'))}"></select>
        <button class="btn sm icon ghost" data-v="thumbs" aria-pressed="false" title="${esc(t('v.thumbs'))} (T)">${icon('grid')}</button>
        <button class="btn sm icon ghost" data-v="fit" title="${esc(t('v.fit'))} (0)">${icon('fit')}</button>
        <button class="btn sm icon ghost" data-v="out" title="${esc(t('v.zoomOut'))} (−)">${icon('minus')}</button>
        <span class="small muted num v-zoom" style="min-width:44px;text-align:center"></span>
        <button class="btn sm icon ghost" data-v="in" title="${esc(t('v.zoomIn'))} (+)">${icon('plus')}</button>
        <button class="btn sm icon ghost" data-v="layers" title="${esc(t('v.layers'))}">${icon('layers')}</button>
        <button class="btn sm icon ghost" data-v="ov" aria-pressed="true" title="${esc(t('v.overlays'))}">${icon('eye')}</button>
        <button class="btn sm icon ghost v-loupe" data-v="loupe" aria-pressed="false" title="${esc(t('v.loupe'))} (L)">${icon('search')}</button>
        <button class="btn sm icon ghost v-night" data-v="night" title="${esc(t('v.night'))}">${icon('moon')}</button>
        ${['cloud', 'arrow', 'text'].map(k => `<button class="btn sm icon ghost v-mk" data-v="${k}" aria-pressed="false" title="${esc(t('v.mk.' + k) + ' · ' + t('v.mkHint'))}">${icon(k)}</button>`).join('')}
      </div>
      <div class="v-mini"><img alt="" draggable="false"><svg class="v-mdots" aria-hidden="true"></svg><div class="vp"></div></div>
      <div class="v-thumbs" hidden><div class="v-thumbs-g" role="listbox" aria-label="${esc(t('v.thumbs'))}"></div></div>
      <button class="v-nav prev" data-step="-1" hidden>${icon('chevron')}</button>
      <button class="v-nav next" data-step="1" hidden>${icon('chevron')}</button>`;
    this.stage = $('.v-stage', root); this.prev = $('.v-prev', root); this.tileBox = $('.v-tiles', root); this.ov = $('.v-ov', root);
    this.G = {line: $('.gl', root), sig: $('.gs', root), item: $('.gi', root), mk: $('.gk', root), mark: $('.gm', root), pin: $('.gp', root)};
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
    this.shapes = D.shapes.map(s => {
      const pts = s.pts.map(p => p.join(',')).join(' ');
      const g = s.t === 'line' ? this.G.line : s.t === 'sig' ? this.G.sig : this.G.item;
      const base = s.t === 'line' ? 'ln' : s.t === 'sig' ? 'sig' : 'it';
      const n = s.t === 'box' ? svg('rect', {x: s.pts[0][0], y: s.pts[0][1], width: s.pts[1][0] - s.pts[0][0], height: s.pts[1][1] - s.pts[0][1]}, g)
        : svg(s.t === 'poly' ? 'polygon' : 'polyline', {points: pts}, g);
      n.dataset.id = s.id; n.dataset.base = base; s.el = n;
      if (s.t === 'line' || s.t === 'sig') { const h = svg('polyline', {points: pts, class: 'hit'}); h.dataset.id = s.id; g.prepend(h); s.hit = h; }
      return s;
    });
    this.byId = Object.fromEntries(this.shapes.map(s => [s.id, s]));
    this.sheetSel.innerHTML = D.sheets.map(s => `<option value="${esc(s.id)}">${esc(t('v.sheetN', {s: s.id}))}</option>`).join('');
    this.sheetSel.hidden = $('[data-v="thumbs"]', this.root).hidden = D.sheets.length < 2;
    this.thumbs(false);
    this.pins = {}; this.G.pin.replaceChildren(); this.sheet = null; this.fitted = false;
    this.setSheet(D.sheets[0].id, true);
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
    for (const x of this.shapes) { const v = x.sheet === s.id ? '' : 'none'; x.el.style.display = v; if (x.hit) x.hit.style.display = v; }
    for (const [hid, p] of Object.entries(this.pins)) p.el.style.display = p.sheet === s.id ? '' : 'none';
    this.drawMarks(); this.drawMarkups();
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
    g.innerHTML = holds.filter(h => h.xy && h.sheet === s.id).map(h => `<circle class="md s-${stateFn(h)}${h.id === selected ? ' sel' : ''}" cx="${h.xy[0]}" cy="${h.xy[1]}" r="${h.id === selected ? r * 1.6 : r}"/>`).join('');
  }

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
    const d = this.draft && mkPath(this.draft); if (d) svg('path', {d, class: 'mk-s mk-draft'}, this.G.mk);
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
      this.sizedK = k;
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
    this.placeCallout();
    this.onView('view');
  }

  // ---------- input
  bind() {
    const R = this.root;
    let drag = null, moved = false, pts = new Map(), pinch = null, hist = [];
    R.addEventListener('pointerdown', e => {
      if (e.target.closest('.v-tools, .v-mini, .v-legend, .v-nav, .v-thumbs')) return;
      if (this.tool && e.button === 0) { const p = this.toSheet(e.clientX, e.clientY); this.draft = {kind: this.tool, pts: [p, p]}; R.setPointerCapture(e.pointerId); this.drawDraft(); return; }
      cancelAnimationFrame(this.anim); cancelAnimationFrame(this.inert);
      pts.set(e.pointerId, [e.clientX, e.clientY]);
      if (pts.size === 2) { const [a, b] = [...pts.values()]; pinch = {d: Math.hypot(a[0] - b[0], a[1] - b[1]), k: this.view.k}; drag = null; return; }
      drag = {x: e.clientX, y: e.clientY, vx: this.view.x, vy: this.view.y}; moved = false; hist = [[performance.now(), e.clientX, e.clientY]];
      R.setPointerCapture(e.pointerId);
    });
    R.addEventListener('pointermove', e => {
      if (this.draft) { this.draft.pts[1] = this.toSheet(e.clientX, e.clientY); this.drawDraft(); return; }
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
      if (this.lensOn) { cancelAnimationFrame(this.lensRaf); this.lensRaf = requestAnimationFrame(() => this.lensAt(e)); }
      const r = R.getBoundingClientRect(), edge = Math.min(96, r.width / 6);
      R.classList.toggle('near-l', e.clientX - r.left < edge); R.classList.toggle('near-r', r.right - e.clientX < edge);
    });
    const up = e => {
      if (this.draft) { const m = this.draft; this.draft = null; this.drawDraft(); const [[a, b], [c, d]] = m.pts;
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
    R.addEventListener('pointerleave', () => { this.hover(null); R.classList.remove('near-l', 'near-r'); });
    for (const b of R.querySelectorAll('.v-nav')) b.addEventListener('click', () => { const s = this.sheetAt(+b.dataset.step); if (s) this.setSheet(s.id, true); });
    // no native image/selection drag (the "ghost tile"): panning owns the mouse here
    for (const ev of ['dragstart', 'selectstart']) R.addEventListener(ev, e => { if (!e.target.closest?.('.v-tools select')) e.preventDefault(); });
    $('.v-tools', R).addEventListener('click', e => {
      const b = e.target.closest('[data-v]'); if (!b) return;
      ({fit: () => this.fit(), in: () => this.zoomBy(1.6), out: () => this.zoomBy(1 / 1.6), layers: () => this.legend(b), ov: () => this.toggleOverlays(), thumbs: () => this.thumbs(), loupe: () => this.loupe(), night: () => {
        // night drawing: an explicit day/night choice overrides "follow the theme"
        const R = document.documentElement, next = R.hasAttribute('data-night') ? 'day' : 'night';
        R.dataset.paper = next; try { localStorage.setItem('hitl.paper', next); } catch (e) { /* storage blocked */ }
        window.hitlNight?.();
      }, cloud: () => this.setTool('cloud'), arrow: () => this.setTool('arrow'), text: () => this.setTool('text')})[b.dataset.v]();
    });
    addEventListener('keyup', e => { if (e.key.toLowerCase() === 'h') this.peek(false); }); addEventListener('blur', () => this.peek(false));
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
