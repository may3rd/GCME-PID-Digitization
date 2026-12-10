// Review: hold queue (left), drawing (centre), inspector (right). Keyboard-first: J/K, A/I/R/D, U, F, E, X.
import {$, $$, ago, avatar, debounce, delegate, el, enc, esc, icon, ink, menu, reduced, store as ls, when} from '../util.js';
import {t} from '../i18n.js';
import {app, emit, lastEvent, lastRebase, othersOn, present} from '../store.js';
import {boxOf, editable, KIND_OF_LIST, LIST_OF_KIND, LISTS} from '../lib/rules.js';
import {vlist} from '../ui/vlist.js';
import {combine, extend, redraw, runOf, split, trim} from '../lib/lineops.js';
import {along} from '../lib/rules.js';
import {api} from '../api.js';
import {bind} from '../ui/shortcuts.js';
import {toast} from '../ui/toast.js';
import {burst, cheer} from '../ui/cheer.js';
import {ask, confirmBox, dialog, invalid} from '../ui/modal.js';

let ctx, M, V, vl, unbinds = [], picked = new Set(), drafts = new Map(), anchor = null, leaving = new Set();
let selHold = null, selObj = null, focusObj = null, selMk = null, keepMk = false, tab = 'review', zen = false, traced = null, editing = false;
const F = () => ({status: 'todo', sheet: '', cat: '', kind: '', mine: false, q: '', group: '', mode: 'holds', order: '', cstatus: 'unchecked', ...ls.get('qf', {})});
const setF = f => { ls.set('qf', {...F(), ...f}); refreshQueue(); };
// mode change: the status buttons differ per mode, so save first and rebuild the rail (refreshing on the old rail would count holds by 'checked'/'unchecked')
const setMode = f => {
  picked.clear(); ls.set('qf', {...F(), ...f});
  if (!document.startViewTransition || reduced()) return buildRail();
  const R = document.documentElement; R.classList.add('vt-qmode');   // names the queue only for this swap (see .vt-qmode in components.css)
  const vt = document.startViewTransition(buildRail); vt.ready.catch(() => {}); vt.finished.finally(() => R.classList.remove('vt-qmode'));
};
const crops = new Map();
// rubber-stamp nudge: a run of accepts each made within 2 s of the hold appearing gets one reminder to look at the drawing.
// ponytail: in-memory, per tab; a reminder at most every 10 minutes
let selAt = 0, quick = 0, nudged = 0;
function pace(d) {
  if (d !== 'accept') { quick = 0; return; }
  quick = performance.now() - selAt < 2000 ? quick + 1 : 0;
  if (quick >= 3 && Date.now() - nudged > 6e5) { nudged = Date.now(); quick = 0; toast(t('rv.tooFast'), {kind: 'warn', timeout: 9000, action: {label: t('rv.tooFastUndo'), fn: undoLast}}); }
}
// first-run coachmark on the active hold card; gone for good after "Got it" or the user's first decision
const coach = () => { const k = 'welcome:' + app.me.user; if (ls.get(k, false)) return false; if (Object.values(app.S.holds).some(h => h.by === app.me.user)) { ls.set(k, true); return false; } return true; };
const coachHtml = () => `<div class="coach" role="note"><div class="row between"><b>${esc(t('welcome.s2'))}</b><button class="btn sm ghost" data-act="coachOff">${esc(t('welcome.got'))}</button></div>
  <ul>${[['A', 'welcome.t2'], ['J', 'welcome.t1'], ['Ctrl Z', 'welcome.t3']].map(([k, s]) => `<li><kbd>${esc(k)}</kbd><span>${esc(t(s))}</span></li>`).join('')}</ul></div>`;
const isLead = () => ['lead', 'admin'].includes(app.me.role);
const ST_FILTER = {todo: s => s === 'open' || s === 'defer', open: s => s === 'open', defer: s => s === 'defer', closed: s => ['accept', 'infer', 'reject'].includes(s), all: () => true, new: () => true};  // new: membership is checked in passFor()
const passFor = s => { if (s !== 'new') return h => ST_FILTER[s](M.hstate(h)); const a = new Set(lastRebase()?.data.added || []); return h => a.has(h.id); };
const effStatus = () => F().status === 'new' && !lastRebase() ? 'todo' : F().status;   // 'new' only exists after a rebase

export default {
  workspace: true,
  mount(c) {
    ctx = c; M = app.M; V = c.shell.viewer; picked.clear(); if (pv.job !== app.job) { pv.clear(); thumbs.clear(); pv.job = app.job; selHold = selObj = focusObj = selMk = null; if (F().sheet && !app.D.sheets.some(x => x.id === F().sheet)) ls.set('qf', {...F(), sheet: ''}); }  // another job: its own sheets, no carried-over selection or sheet filter
    V.sheetStats = id => { const hs = M.allHolds().filter(h => h.sheet === id); return {n: hs.length, done: hs.filter(h => M.hstate(h) !== 'open').length}; }; tab = ls.get('itab', 'review');
    V.onAddBox = addSymbol; V.onAddLine = () => addLine(); editing = false;
    buildRail(); buildInsp();
    if (F().sheet && V.sheet?.id !== F().sheet && app.D.sheets.some(x => x.id === F().sheet)) V.setSheet(F().sheet);   // the queue's sheet filter decides the sheet shown
    unbinds = keys();
    apply(c.route.q);
    // the viewer is still loading its sheet on a fresh load, so a deep link's first fly-to is lost: repeat it once the sheet is up
    V.onLasso = box => {   // Shift + drag on the drawing: pick every hold inside the box (on this sheet), for the bulk bar
      const [x0, y0, x1, y1] = box, hs = M.allHolds().filter(h => h.xy && h.sheet === V.sheet?.id && ['open', 'defer'].includes(M.hstate(h)) && h.xy[0] >= x0 && h.xy[0] <= x1 && h.xy[1] >= y0 && h.xy[1] <= y1);
      if (F().mode === 'check') setMode({mode: 'holds'});
      if (!hs.length) return toast(t('rv.lassoNone'));
      const vis = new Set(visibleHolds().map(h => h.id)), hidden = hs.filter(h => !vis.has(h.id)).length;
      hs.forEach(h => picked.add(h.id)); refreshQueue();
      toast(t('rv.lassoN', {n: hs.length}) + (hidden ? ' ' + t('rv.lassoHidden', {n: hidden}) : ''), {kind: 'ok', action: {label: t('rv.clearPick'), fn: () => { picked.clear(); refreshQueue(); }}});
    };
    // my pointer on the drawing, for teammates in this job: only while someone else is here, at most ~8 a second
    let curT = 0; const others = () => Object.keys(app.presence).some(u => u !== app.me.user), url = `job/${enc(app.job)}/cursor`;
    const mv = e => { if (!others() || performance.now() - curT < 120 || e.target.closest('.v-tools, .v-mini, .dock, .fab-row')) return; curT = performance.now();
      const [x, y] = V.toSheet(e.clientX, e.clientY); api(url, {sheet: V.sheet?.id, x, y}).catch(() => {}); };
    const lv = () => others() && api(url, {x: 0, y: 0, gone: true}).catch(() => {});
    V.root.addEventListener('pointermove', mv); V.root.addEventListener('pointerleave', lv);
    unbinds.push(() => { V.root.removeEventListener('pointermove', mv); V.root.removeEventListener('pointerleave', lv); lv(); for (const c of V.curs?.values() || []) c.el.remove(); V.curs?.clear(); });
    V.shareInfo = () => { const h = selHold && M.holdBy(selHold); return {hash: ctx.jobHash('review', selHold ? `?hold=${enc(selHold)}` : selObj ? `?obj=${enc(selObj)}` : ''),
      caption: [app.D.job.dwg || app.job, h ? `${h.id} ${M.name(h.ref)}` : selObj ? M.name(selObj) : ''].filter(Boolean).join('  ·  '), file: app.job}; };
    if (c.route.q.v) setTimeout(() => ctx === c && V.setViewParam(c.route.q.v), 700);   // shared link: that exact view wins over the fly-to
    else if (selHold || selObj) setTimeout(() => { if (ctx !== c) return; const h = selHold && M.holdBy(selHold); if (h?.xy && !focusObj) V.flyTo(h.xy[0] - 220, h.xy[1] - 220, h.xy[0] + 220, h.xy[1] + 220, {sheet: h.sheet}); else if (focusObj || selObj) V.focus(focusObj || selObj); }, 1600);
    const fr = el(`<div class="fab-row" id="fab-row"><button class="fab-next" id="fab-next"></button><button class="fab-fold" id="fab-fold" aria-expanded="true">${icon('chevron')}</button><button class="fab-sprint" id="fab-sprint" aria-haspopup="menu"></button><button class="fab-zen" id="fab-zen" title="${esc(t('zen.on'))} (Z)" aria-label="${esc(t('zen.on'))}">${icon('fit')}<span>${esc(t('zen.short'))}</span><kbd>Z</kbd></button></div>`);
    $('#fab-next', fr).onclick = () => step(1);
    const fold = (on, save) => { fr.classList.toggle('folded', on); const b = $('#fab-fold', fr); b.setAttribute('aria-expanded', !on); b.title = b.ariaLabel = t(on ? 'fab.show' : 'fab.hide'); if (save) ls.set('fab.fold', on); };
    fold(ls.get('fab.fold', false)); $('#fab-fold', fr).onclick = () => fold(!fr.classList.contains('folded'), true);
    $('#fab-sprint', fr).onclick = e => sprintMenu(e.currentTarget);
    sprintTick(); const st = setInterval(sprintTick, 1000); unbinds.push(() => clearInterval(st));
    // hover: a peek at the next hold before going there
    $('#fab-next', fr).onmouseenter = async () => {
      if (F().mode === 'check') return;
      const list = visibleHolds(), i = list.findIndex(h => h.id === selHold), h = list[i < 0 ? 0 : (i + 1) % list.length]; if (!h) return;
      const u = await thumbOf(h); if (!fr.matches(':hover')) return;
      $('.fab-peek', fr)?.remove();
      fr.append(el(`<div class="fab-peek" aria-hidden="true">${u ? `<img src="${u}" alt="">` : ''}<div><div class="row"><b class="mono">${esc(h.id)}</b>${tagHtml(h.ref, 'ellipsis')}<span class="chip">${esc(h.category)}</span></div><p>${esc(h.reason)}</p></div></div>`));
    };
    fr.onmouseleave = () => $('.fab-peek', fr)?.remove();
    const dg = awayDigest(); if (dg) setTimeout(() => ctx === c && showAway(dg), 900);   // after the first fly-to has settled
    $('#fab-next', fr).addEventListener('click', () => $('.fab-peek', fr)?.remove()); $('#fab-zen', fr).onclick = () => setZen(true); $('#canvas').append(fr);
    paint();
  },
  update(route) { apply(route.q); },
  unmount() { V?.setDiff([]); if (V) { V.onLasso = null; V.onAddBox = null; V.onAddLine = null; V.collect(null); V.setEdit(null); } editing = false; $('#away')?.remove(); if (app.job) ls.set('seen:' + app.job, app.seq); if (V) V.shareInfo = null; V?.miniRoute(null); traced = null; V?.root.classList.remove('tracing'); unbinds.forEach(f => f()); unbinds = []; present(null); if (V) V.sheetStats = null; setZen(false); V?.spot(null); V?.callout(null); $('#fab-row')?.remove(); },
  on(what, d) {
    if (what === 'state' || what === 'remote') ls.set('seen:' + app.job, app.seq);   // seen live: not news next time
    if (what === 'state' || what === 'remote' || what === 'job') { M = app.M; if (selObj && !M.rowOf[selObj]) { selObj = focusObj = null; editing = false; if (selHold && !M.holdBy(selHold)) selHold = null; }   // deleted (here, by a teammate, or by an undo)
      refreshQueue(); paint(); renderInsp(true); }
    if (what === 'presence') { refreshQueue(); renderBanner(); }
    if (what === 'busy' || what === 'history') renderInsp(true);
    if (what === 'cursor') V.cursor(d);
    if (what === 'state') sprintTick();
  },
  pick(x, e) {
    if (!x) { if (e && document.elementFromPoint(e.clientX, e.clientY)?.closest('.v-stage, .v-ov')) clearSel(); return; }   // empty drawing, not an overlay button: deselect
    if (x.markup) return selectMarkup(x.markup);
    if (x.hold) selectHold(x.hold, false); else if (x.id) selectObj(x.id, false);
    if (focusObj) V.reveal(focusObj);   // clicked on the drawing: pan only if the object is not fully in view
  },
  markup: m => addMarkup(m, {ref: selObj || '', hold: selHold || ''}),
  info(x) {
    if (x.markup) { const m = app.S.markups.find(k => k.id === x.markup); return m && `<b>${esc(t('v.mk.' + m.kind))}</b> · ${esc(m.by)}<div class="muted">${esc(m.text || '')}</div>`; }
    if (x.hold) { const h = M.holdBy(x.hold); return h && `<b>${esc(h.id)} · ${esc(M.name(h.ref))}</b><span class="chip st-${M.hstate(h)}">${esc(t('st.' + M.hstate(h)))}</span><div class="muted" style="margin-top:4px">${esc(h.reason.slice(0, 160))}</div>`; }
    const r = M.rowOf[x.id], st = M.objState(x.id), n = M.holdsOf(x.id).length;
    return `<b>${esc(M.name(x.id))}</b><div class="muted">${esc(r?.type || r?.kind || LISTS[M.listOf[x.id]] || x.id)}</div>
      <div class="row" style="margin-top:4px"><span class="chip st-${st}">${esc(t('st.' + st))}</span>${n ? `<span class="small muted">${esc(t('rv.holdsN', {n}))}</span>` : ''}</div>`;
  },
};

function apply(q) {
  if (q.hold && M.holdBy(q.hold)) selectHold(q.hold, true, false);
  else if (q.lineNo) { if (!selectLineNo(q.lineNo)) { selHold = selObj = focusObj = null; after(false, true); } }
  else if (q.line && M.shapeOf[q.line]) selectObj(q.line, true, false);
  else if (q.obj && M.rowOf[q.obj]) selectObj(q.obj, true, false);
  else if (q.hold || q.lineNo || q.line || q.obj) { selHold = selObj = focusObj = null; after(false, true); }
  else if (selHold && M.holdBy(selHold)) selectHold(selHold, false, false);   // remount (language switch) keeps the selection on screen
  else if (selObj && M.rowOf[selObj]) selectObj(selObj, false, false);
  else { selHold = selObj = focusObj = null; renderInsp(); }
}

// ---------- queue
function buildRail() {
  const f = F(), rail = $('#rail');
  const cats = [...new Set(M.allHolds().map(h => h.category))].sort();
  const chk = f.mode === 'check', kinds = chk ? Object.keys(app.D.lists) : [...new Set(M.allHolds().map(h => M.listOf[h.ref]).filter(Boolean))];
  rail.innerHTML = `<div class="rail-h">
      <div id="q-rb"></div><div id="q-old"></div><div class="shp" id="q-shp" role="group" aria-label="${esc(t('v.sheet'))}"></div>
      <div class="seg" id="q-mode" role="group">${['holds', 'check'].map(m => `<button data-m="${m}" aria-pressed="${f.mode === m}">${esc(t('rv.mode.' + m))}</button>`).join('')}</div>
      <div class="row" style="gap:8px"><div class="searchbox grow">${icon('search')}<input class="input" id="q-search" type="search" placeholder="${esc(t('rv.search'))}" value="${esc(f.q)}" aria-label="${esc(t('rv.search'))}"></div>
        <button class="btn icon-t" id="q-ftog" aria-expanded="${!!ls.get('fopen', false)}" title="${esc(t('rv.filters'))}">${icon('layers')}<span class="fbadge" id="q-fb"></span></button></div>
      <div class="seg" id="q-status" role="group" style="width:100%">${(chk ? ['unchecked', 'checked', 'all'] : ['todo', 'defer', 'closed', 'all', ...(lastRebase() ? ['new'] : [])]).map(s => `<button data-s="${s}" style="flex:1" aria-pressed="${(chk ? f.cstatus : effStatus()) === s}">${esc(t('rv.f.' + s))}<span class="count"></span></button>`).join('')}</div>
      ${chk ? '' : '<div class="lens" id="q-lens" role="group"></div>'}
      <div class="q-filters" id="q-fbox" ${ls.get('fopen', false) ? '' : 'hidden'}>
        ${app.D.sheets.length > 1 ? `<select class="select" id="q-sheet" aria-label="${esc(t('v.sheet'))}"><option value="">${esc(t('rv.allSheets'))}</option>${app.D.sheets.map(s => `<option ${f.sheet === s.id ? 'selected' : ''}>${esc(s.id)}</option>`).join('')}</select>` : ''}
        ${chk ? '' : `<select class="select" id="q-cat" aria-label="${esc(t('rv.category'))}"><option value="">${esc(t('rv.allCats'))}</option>${cats.map(c => `<option ${f.cat === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select>`}
        <select class="select" id="q-kind" aria-label="${esc(t('rv.kind'))}"><option value="">${esc(t('rv.allKinds'))}</option>${kinds.map(k => `<option value="${esc(k)}" ${f.kind === k ? 'selected' : ''}>${esc(LISTS[k] || k)}</option>`).join('')}</select>
        ${chk ? '' : `<select class="select" id="q-group" aria-label="${esc(t('rv.group'))}"><option value="">${esc(t('rv.noGroup'))}</option><option value="sheet" ${f.group === 'sheet' ? 'selected' : ''}>${esc(t('rv.bySheet'))}</option><option value="category" ${f.group === 'category' ? 'selected' : ''}>${esc(t('rv.byCat'))}</option></select>`}
      </div>
      <div class="row between">${chk ? '<span></span>' : `<span class="row" style="gap:12px"><label class="check"><input type="checkbox" id="q-mine" ${f.mine ? 'checked' : ''}>${esc(t('rv.mine'))}</label>
        <button type="button" class="btn sm ghost sweep-b" id="q-sweep" aria-pressed="${f.order === 'sweep'}" title="${esc(t('rv.sweepTip'))}">${icon('route')}${esc(t('rv.sweep'))}</button></span>`}
        <span class="small muted" id="q-count"></span></div>
    </div>
    <div class="qlist" id="qlist" role="listbox" aria-label="${esc(t('rv.queue'))}"></div>
    <div class="q-empty" id="q-empty" hidden></div>
    <div class="rail-foot"><div class="bulkbar" id="bulk"></div></div>`;
  delegate($('#q-empty'), {qTodo: () => setMode({[F().mode === 'check' ? 'cstatus' : 'status']: F().mode === 'check' ? 'unchecked' : 'todo'}), qClear: () => setMode({sheet: '', cat: '', kind: '', group: '', mine: false, q: ''})});
  delegate($('#q-lens') || el('<i></i>'), {lens: c => { setF({cat: F().cat === c ? '' : c}); const s = $('#q-cat'); if (s) s.value = F().cat; fb(); }});
  delegate($('#q-shp'), {shp: s => { const on = F().sheet === s ? '' : s; setF({sheet: on}); if (on) { V.setSheet(on); paint(); } }});
  delegate($('#q-old'), {oldDefer: () => setMode({mode: 'holds', status: 'defer', sheet: '', cat: '', kind: '', mine: false, q: ''}), oldHide: () => { ls.set('oldSeen:' + app.job, Date.now()); drawOld(); }});
  delegate($('#q-rb'), {rbNew: () => setMode({mode: 'holds', status: 'new'}), rbDetails: rebaseDetails, rbHide: () => { ls.set('rbSeen:' + app.job, lastRebase().seq); drawRb(); }});
  drawRb();
  const fb = () => { const g = F(), n = [g.sheet, g.cat, g.kind, g.group, g.mine].filter(Boolean).length; const e = $('#q-fb'); if (e) { e.textContent = n || ''; e.hidden = !n; } };
  fb();
  $('#q-sweep')?.addEventListener('click', () => setF({order: F().order === 'sweep' ? '' : 'sweep'}));
  $('#q-ftog').onclick = ev => { const open = $('#q-fbox').hidden; $('#q-fbox').hidden = !open; ev.currentTarget.setAttribute('aria-expanded', open); ls.set('fopen', open); };
  vl = vlist($('#qlist'), {rowHeight: 68, key: it => it.header ? 'hdr:' + it.label : it.id, render: rowHtml, after: fillThumbs});
  $('#q-search').addEventListener('input', debounce(e => setF({q: e.target.value}), 120));
  $('#q-mode').addEventListener('click', e => { const b = e.target.closest('[data-m]'); if (b && b.dataset.m !== F().mode) setMode({mode: b.dataset.m}); });
  $('#q-status').addEventListener('click', e => { const b = e.target.closest('[data-s]'); if (b) { setF({[F().mode === 'check' ? 'cstatus' : 'status']: b.dataset.s}); $$('#q-status button').forEach(x => x.setAttribute('aria-pressed', x === b)); } });
  rail.onchange = e => {
    const id = e.target.id;
    if (id === 'q-sheet') setF({sheet: e.target.value});
    if (id === 'q-cat') setF({cat: e.target.value});
    if (id === 'q-kind') setF({kind: e.target.value});
    if (id === 'q-group') setF({group: e.target.value});
    if (id === 'q-mine') setF({mine: e.target.checked});
    fb();
  };
  $('#qlist').addEventListener('click', e => {
    const row = e.target.closest('[data-h],[data-o]'); if (!row) return;
    const id = row.dataset.h || row.dataset.o;
    if (e.target.matches('input[type=checkbox]') || e.ctrlKey || e.metaKey || e.shiftKey) { togglePick(id, e.shiftKey); if (!e.target.matches('input')) e.preventDefault(); return; }
    if (id === (row.dataset.o ? selObj : selHold)) return clearSel();   // the selected row again: deselect
    row.dataset.o ? selectObj(id) : selectHold(id);
    if (matchMedia('(max-width: 1100px)').matches) { ctx.shell.ws.classList.add('no-rail'); ctx.drawStatus(); }   // compact: the drawer gets out of the way (not saved: desktop keeps its layout)
  });
  delegate($('#bulk'), {bulk: a => bulk(a), clearPick: () => { picked.clear(); refreshQueue(); }});
  refreshQueue();
}

function queueItems() {
  const f = F(), q = f.q.trim().toLowerCase();
  if (f.mode === 'check') { const cov = M.coveredSet();
    return Object.keys(M.rowOf).filter(id => (!f.kind || M.listOf[id] === f.kind) && (!f.sheet || M.sheetOf(id) === f.sheet)
      && (f.cstatus === 'all' || (f.cstatus === 'checked') === cov.has(id))
      && (!q || `${id} ${M.name(id)} ${M.rowOf[id].type || ''}`.toLowerCase().includes(q))).map(id => ({id, obj: true})); }
  const pass = passFor(effStatus());
  let hs = M.allHolds().filter(h => (pass(h) || leaving.has(h.id))
    && (!f.sheet || h.sheet === f.sheet) && (!f.cat || h.category === f.cat) && (!f.kind || M.listOf[h.ref] === f.kind)
    && (!f.mine || app.S.assign[h.id] === app.me.user)
    && (!q || `${h.id} ${h.ref} ${M.name(h.ref)} ${h.reason} ${h.category}`.toLowerCase().includes(q)));
  if (f.order === 'sweep') hs = sweep(hs);
  if (!f.group) return hs;
  const by = f.group === 'sheet' ? h => t('v.sheetN', {s: h.sheet}) : h => h.category || '—', g = new Map();
  for (const h of hs) (g.get(by(h)) || g.set(by(h), []).get(by(h))).push(h);
  return [...g].flatMap(([label, list]) => [{header: true, label, n: list.length}, ...list]);
}
// sweep order: each sheet in five horizontal bands, left to right then right to left (a snake), so the next hold is
// always close to the last one and the drawing never jumps across the sheet. Holds without a point go last.
function sweep(hs) {
  const si = id => app.D.sheets.findIndex(x => x.id === id), key = h => { const s = app.D.sheets[si(h.sheet)];
    if (!h.xy || !s) return [si(h.sheet), 9, 0]; const b = Math.min(4, Math.floor(h.xy[1] / (s.h / 5))); return [si(h.sheet), b, b % 2 ? -h.xy[0] : h.xy[0]]; };
  return hs.map(h => [key(h), h]).sort((a, b) => a[0][0] - b[0][0] || a[0][1] - b[0][1] || a[0][2] - b[0][2]).map(x => x[1]);
}
function drawRoute() {
  if (F().order !== 'sweep' || F().mode === 'check') return V.miniRoute(null);
  const by = {}; for (const h of visibleHolds()) if (h.xy && M.hstate(h) === 'open') (by[h.sheet] ??= []).push(h.xy);
  V.miniRoute(by);
}
function rowHtml(h) {
  if (h.header) return `<div class="qhead">${esc(h.label)} · ${h.n}</div>`;
  if (h.obj) { const id = h.id, r = M.rowOf[id], ck = app.S.checked[id];
    return `<div class="qrow${id === selObj ? ' on' : ''}${picked.has(id) ? ' picked' : ''}" data-st="${M.objState(id)}" data-o="${esc(id)}" role="option" aria-selected="${id === selObj}">
    <div class="q-check"><span class="dot st-${M.objState(id)}"></span><input type="checkbox" tabindex="-1" aria-label="${esc(t('rv.pick'))}" ${picked.has(id) ? 'checked' : ''}></div>
    <div style="min-width:0"><div class="q-l1"><b class="ellipsis">${esc(M.name(id))}</b>${app.D.sheets.length > 1 && M.sheetOf(id) ? `<span class="chip">${esc(M.sheetOf(id))}</span>` : ''}</div>
      <div class="q-l2">${esc(LISTS[M.listOf[id]] || M.listOf[id])}${r.type ? ' · ' + esc(r.type) : ''}</div></div>
    <div class="q-side">${ck ? `<span class="chip st-done" title="${esc(t('rv.checkedBy', {who: ck.by, when: ago(ck.at)}))}">✓</span>` : ''}</div></div>`; }
  const st = M.hstate(h), others = othersOn(h.id), as = app.S.assign[h.id], nc = (app.S.comments[h.id] || []).length;
  return `<div class="qrow${h.id === selHold ? ' on' : ''}${picked.has(h.id) ? ' picked' : ''}" data-st="${st}" data-h="${esc(h.id)}" role="option" aria-selected="${h.id === selHold}">
    <div class="q-check"><span class="dot st-${st}"></span><input type="checkbox" tabindex="-1" aria-label="${esc(t('rv.pick'))}" ${picked.has(h.id) ? 'checked' : ''}></div>
    <div style="min-width:0"><div class="q-l1"><b>${esc(h.id)}</b>${tagHtml(h.ref, 'q-tag ellipsis')}${app.D.sheets.length > 1 ? `<span class="chip">${esc(h.sheet)}</span>` : ''}</div>
      <div class="q-l2">${esc(h.category ? h.category + ' · ' : '')}${esc(h.reason)}</div></div>
    <div class="q-side">${others.length ? `<span class="avatars">${others.map(n => avatar(n, 'sm')).join('')}</span>` : ''}
      ${as ? `<span title="${esc(t('rv.assignedTo', {who: as}))}">${avatar(as, 'sm')}</span>` : ''}${app.S.verified[h.id] ? `<span class="chip st-done" title="${esc(t('rv.verified'))}">✓✓</span>` : ''}
      ${nc ? `<span class="small faint row">${icon('comment')}${nc}</span>` : ''}${st === 'defer' && app.S.holds[h.id] ? `<span class="age${waited(h) >= OLD ? ' old' : ''}" title="${esc(t('rv.deferredAgo', {t: ago(app.S.holds[h.id].at)}))}">${esc(short(waited(h)))}</span>` : ''}</div><span class="q-th" data-th="${esc(h.id)}" aria-hidden="true"></span></div>`;
}
// a placeholder tag ("HOLD") is a status, not a name: show the object id and say it has no tag yet
const reasonHtml = (s, sheet) => xyLinks(esc(s), sheet);
const xyLinks = (html, sheet) => { const sh = app.D.sheets.find(x => x.id === sheet) || app.D.sheets[0];   // 600 dpi sheet px, as the plugin writes them; out-of-sheet pairs stay text
  return html.replace(/\(\s*(\d{3,6})\s*,\s*(\d{3,6})\s*\)/g, (m, x, y) => +x > sh.w || +y > sh.h ? m : `<button type="button" class="xy-link" data-act="xy" data-arg="${x},${y}" data-sheet="${esc(sheet || '')}" title="${esc(t('rv.xyGo'))}">${m}</button>`); };
const untagged = id => M.name(id) === 'HOLD';
const tagHtml = (id, cls) => untagged(id) ? `<span class="${cls} untagged">${esc(id)} <i>${esc(t('rv.untagged'))}</i></span>` : `<span class="${cls}">${esc(M.name(id))}</span>`;
// queue thumbnails: the hold's spot cut from the sheet preview (small, fast, works for holds without a shape)
const pv = new Map(), thumbs = new Map();
const sheetImg = id => { if (!pv.has(id)) { const s = app.D.sheets.find(x => x.id === id);
  pv.set(id, s?.preview ? new Promise(r => { const i = new Image(); i.onload = () => r(i); i.onerror = () => r(null); i.src = V.files + s.preview; }) : Promise.resolve(null)); } return pv.get(id); };
async function thumbOf(h) {
  const key = `${h.sheet}|${h.xy}`; if (thumbs.has(key)) return thumbs.get(key);   // by spot: hold ids move on a rebase
  const s = app.D.sheets.find(x => x.id === h.sheet), im = h.xy && s && await sheetImg(h.sheet); if (!im) { thumbs.set(key, ''); return ''; }
  const k = im.naturalWidth / s.w, W = 128, H = 96, half = 520, c = document.createElement('canvas'); c.width = W; c.height = H;
  const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, W, H);
  g.drawImage(im, (h.xy[0] - half) * k, (h.xy[1] - half * .75) * k, 2 * half * k, 1.5 * half * k, 0, 0, W, H);
  g.fillStyle = 'rgba(163,33,143,.9)'; g.beginPath(); g.arc(W / 2, H / 2, 4, 0, 7); g.fill();
  const url = c.toDataURL('image/png'); thumbs.set(key, url); return url;
}
function fillThumbs(root) {
  for (const sp of root.querySelectorAll('.q-th:empty')) {
    const h = M.holdBy(sp.dataset.th); if (!h) continue;
    const put = u => { if (u && !sp.firstChild) sp.innerHTML = `<img src="${u}" alt="">`; else if (!u) sp.classList.add('none'); };
    const k = `${h.sheet}|${h.xy}`; thumbs.has(k) ? put(thumbs.get(k)) : thumbOf(h).then(put);
  }
}
// deferred holds age: a defer is a promise to come back; after OLD days the queue says so
const OLD = 2, DAY = 864e5;   // ponytail: fixed 2-day threshold, make it a config value if teams differ
const waited = h => (Date.now() - Date.parse(app.S.holds[h.id]?.at || Date.now())) / DAY;
const short = d => d < 1 / 24 ? '<1h' : d < 1 ? Math.round(d * 24) + 'h' : Math.round(d) + 'd';
function drawOld() {
  const b = $('#q-old'); if (!b) return;
  const old = M.allHolds().filter(h => M.hstate(h) === 'defer' && waited(h) >= OLD), seen = ls.get('oldSeen:' + app.job, 0);
  b.innerHTML = old.length && Date.now() - seen > DAY ? `<div class="banner warn">${icon('history')}<span class="grow">${esc(t('rv.oldDefer', {n: old.length, d: OLD}))}</span>
    <button class="btn sm ghost" data-act="oldDefer">${esc(t('rv.oldGo'))}</button><button class="btn sm ghost icon" data-act="oldHide" aria-label="${esc(t('common.close'))}">${icon('x')}</button></div>` : '';
}
// multi-sheet jobs: one pill per sheet with its progress; click filters the queue to that sheet (again: all sheets)
function drawSheets() {
  const b = $('#q-shp'); if (!b) return;
  if (app.D.sheets.length < 2) { b.innerHTML = ''; return; }
  const cur = F().sheet;
  b.innerHTML = app.D.sheets.map(s => { const hs = M.allHolds().filter(h => h.sheet === s.id), done = hs.filter(h => !['open', 'defer'].includes(M.hstate(h))).length, p = hs.length ? done / hs.length : 1;
    return `<button type="button" class="shp-b${cur === s.id ? ' on' : ''}${p === 1 ? ' fin' : ''}" data-act="shp" data-arg="${esc(s.id)}" aria-pressed="${cur === s.id}" title="${esc(t('v.sheetN', {s: s.id}))}">
      <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7.5" class="r-bg"/><circle cx="10" cy="10" r="7.5" class="r-fg" stroke-dasharray="47.1" stroke-dashoffset="${(47.1 * (1 - p)).toFixed(1)}" transform="rotate(-90 10 10)"/></svg>
      <b>${esc(s.id)}</b><span class="num">${done}/${hs.length}</span></button>`; }).join('');
}
// category lenses: one chip per hold category with its count under the current status and sheet filters (busiest first); click filters, again clears
function drawLens() {
  const b = $('#q-lens'); if (!b) return;
  const f = F(), pass = passFor(effStatus()), n = new Map();
  for (const h of M.allHolds()) if (pass(h) && (!f.sheet || h.sheet === f.sheet)) n.set(h.category, (n.get(h.category) || 0) + 1);
  const L = [...n].sort((a, c) => c[1] - a[1] || a[0].localeCompare(c[0]));
  if (f.cat && !n.has(f.cat)) L.push([f.cat, 0]);
  b.hidden = L.length < 2 && !f.cat;
  b.innerHTML = L.map(([c, k]) => `<button type="button" class="lens-c" data-act="lens" data-arg="${esc(c)}" aria-pressed="${f.cat === c}">${esc(c || '—')}<span class="num">${k}</span></button>`).join('');
}
function updateFab() {
  const fab = $('#fab-next'); if (!fab) return;
  const chk = F().mode === 'check', n = chk ? (() => { const c = M.coveredSet(); return Object.keys(M.rowOf).filter(id => !c.has(id)).length; })() : M.gate().open;
  fab.title = fab.ariaLabel = `${t(chk ? 'rv.nextObj' : 'rv.nextHold')} (J)`;
  fab.innerHTML = `${esc(t(chk ? 'rv.nextObj' : 'rv.nextHold'))}<span class="fab-n">${n}</span><kbd>J</kbd>${icon('down')}`;
}
function refreshQueue() {
  if (!vl) return; const f0 = F();
  updateFab(); drawOld(); drawSheets(); drawLens();
  const items = queueItems(); vl.set(items); drawRoute();
  $('#q-sweep')?.setAttribute('aria-pressed', f0.order === 'sweep');
  const all = M.allHolds(), f = F();
  const cov = f.mode === 'check' && M.coveredSet();
  const cnt = cov ? s => Object.keys(M.rowOf).filter(id => (!f.sheet || M.sheetOf(id) === f.sheet) && (s === 'all' || (s === 'checked') === cov.has(id))).length
    : s => all.filter(h => passFor(s)(h) && (!f.sheet || h.sheet === f.sheet)).length;
  $$('#q-status button').forEach(b => { b.querySelector('.count').textContent = ' ' + cnt(b.dataset.s); });
  $('#q-count').textContent = t('rv.shown', {n: items.filter(i => !i.header).length});
  const none = !items.some(i => !i.header), st = cov ? f.cstatus : effStatus(), E = $('#q-empty');
  E.hidden = !none; $('#qlist').hidden = none;
  if (none) E.innerHTML = `<div class="e-ico">${icon(st === 'todo' && !f.q && !f.cat && !f.kind && !f.sheet ? 'check' : 'search')}</div><h4>${esc(t('rv.none.' + (['todo', 'defer', 'closed'].includes(st) ? st : 'x')))}</h4>
    <div class="row" style="justify-content:center">${st !== 'todo' ? `<button class="btn primary" data-act="qTodo">${esc(t('rv.f.todo'))}</button>` : ''}<button class="btn" data-act="qClear">${esc(t('rv.clearF'))}</button></div>`;
  $('#qlist').classList.toggle('picking', picked.size > 0);
  const bulk = $('#bulk');
  bulk.classList.toggle('show', picked.size > 0);
  if (picked.size) bulk.innerHTML = `<b class="num">${picked.size}</b><span class="grow small">${esc(t('rv.selected'))}</span>
    ${cov ? `<button class="btn sm" data-act="bulk" data-arg="check">${esc(t('rv.check'))}</button><button class="btn sm" data-act="bulk" data-arg="uncheck">${esc(t('rv.uncheck'))}</button>`
    : `<button class="btn sm" data-act="bulk" data-arg="accept">${esc(t('dec.accept'))}</button><button class="btn sm" data-act="bulk" data-arg="defer">${esc(t('dec.defer'))}</button>
    <button class="btn sm" data-act="bulk" data-arg="assign">${esc(t('rv.assign'))}</button>`}<button class="btn sm icon" data-act="clearPick" title="${esc(t('rv.clearPick'))}">${icon('x')}</button>`;
}
function drawRb() {
  const b = $('#q-rb'), r = lastRebase(); if (!b) return;
  if (!r || r.seq <= ls.get('rbSeen:' + app.job, 0)) { b.innerHTML = ''; return; }
  const d = r.data;
  b.innerHTML = `<div class="banner info rb">${icon('info')}<span class="grow">${esc(t('rb.title'))}: ${esc(t('rb.text', {c: d.carried, n: (d.added || []).length, g: (d.gone || []).length}))}</span>
    <button class="btn sm ghost" data-act="rbNew">${esc(t('rb.showNew'))}</button><button class="btn sm ghost" data-act="rbDetails">${esc(t('rb.details'))}</button>
    <button class="btn sm ghost icon" data-act="rbHide" aria-label="${esc(t('common.close'))}">${icon('x')}</button></div>`;
}
function rebaseDetails() {
  const r = lastRebase(); if (!r) return;
  const n = Object.keys(app.S.edits).filter(id => !M.rowOf[id]).length, gone = r.data.gone || [];
  dialog({title: t('rb.goneTitle'), text: t('rb.goneText'), wide: true, actions: [{label: t('common.close'), value: null}],
    body: `<table class="table"><thead><tr>${['id', 'ref', 'category', 'reason', 'decision', 'note'].map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>
      ${gone.map(g => `<tr><td class="mono">${esc(g.id)}</td><td>${esc(g.ref)}</td><td>${esc(g.category)}</td><td>${esc(g.reason)}</td><td>${esc(g.d ? t('dec.' + g.d) : '—')}</td><td>${esc(g.note)}</td></tr>`).join('')}</tbody></table>
      ${n ? `<p class="small muted">${esc(t('rb.orphans', {n}))}</p>` : ''}`});
}
function togglePick(id, range) {
  const list = vl.items().filter(i => !i.header).map(i => i.id);
  if (range && anchor && list.includes(anchor)) {
    const [a, b] = [list.indexOf(anchor), list.indexOf(id)].sort((x, y) => x - y);
    list.slice(a, b + 1).forEach(x => picked.add(x));
  } else { picked.has(id) ? picked.delete(id) : picked.add(id); anchor = id; }
  refreshQueue();
}
async function bulk(kind) {
  const ids = [...picked];
  if (kind === 'check' || kind === 'uncheck') return toggleCheck(ids, kind === 'check');
  if (kind === 'assign') return assignMenu($('#bulk [data-arg=assign]'), ids);
  const note = await ask({title: t('rv.bulkTitle', {d: t('dec.' + kind), n: ids.length}), label: t(kind === 'defer' ? 'rv.noteReq' : 'rv.noteOpt'), multiline: true, required: kind === 'defer', ok: t('dec.' + kind)});
  if (note === null) return;
  if (await emit(ids.map(id => ({type: 'decide', target: id, data: {d: kind, note}})), {label: t('rv.bulkLabel', {d: t('dec.' + kind), n: ids.length})})) {
    picked.clear(); refreshQueue();
    toast(t('rv.bulkDone', {d: t('dec.' + kind), n: ids.length}), {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}});
  }
}

// ---------- selection
function selectHold(id, fly = true, push = true) {
  const h = M.holdBy(id); if (!h) return;
  if (id !== selHold) selAt = performance.now();
  if (!keepMk) selMk = null;
  const objChanged = (M.rowOf[h.ref] ? h.ref : null) !== selObj;
  selHold = id; selObj = M.rowOf[h.ref] ? h.ref : null; focusObj = selObj;
  const pad = zen ? 150 : 220;
  if (fly && h.xy) V.flyTo(h.xy[0] - pad, h.xy[1] - pad, h.xy[0] + pad, h.xy[1] + pad, {sheet: h.sheet});
  else if (fly && selObj) V.focus(selObj);
  if (objChanged) tab = tab === 'data' || tab === 'history' ? tab : 'review';
  after(push, objChanged);
  const i = vl.items().findIndex(x => x.id === id); if (i >= 0) vl.scrollTo(i);
}
function flyPoint({xy: [x, y], sheet}) {
  V.flyTo(x - 220, y - 220, x + 220, y + 220, {sheet});
  setTimeout(() => V.ping(x, y), 450);
}
function selectObj(id, fly = true, push = true) {
  if (!keepMk) selMk = null;
  const line = M.D.lists.line?.rows.find(r => r.line_id === id || M.rowOf[id] && r === M.rowOf[id]);
  const rowId = M.rowOf[id] ? id : line ? (line.id || line.line_id) : id;
  focusObj = line?.line_id || id;
  selObj = rowId; selHold = M.holdsOf(focusObj).find(h => ['open', 'defer'].includes(M.hstate(h)))?.id || M.holdsOf(focusObj)[0]?.id || null;
  if (fly) V.focus(focusObj, V.byId[focusObj]?.t === 'line' ? {minK: .04, maxK: .4} : undefined);
  after(push, true);
  const i = vl.items().findIndex(x => x.id === rowId); if (i >= 0) vl.scrollTo(i);
}
function selectLineNo(no) {
  const rows = M.D.lists.line?.rows.filter(r => M.eff(r.id || r.line_id, 'line_no') === no) || [];
  if (!rows.length) return false;
  const ids = rows.map(r => r.line_id).filter(id => M.shapeOf[id]), first = rows[0].line_id || rows[0].id;
  selectObj(first, false, false);
  const shapes = ids.map(id => M.shapeOf[id]), sheet = shapes[0]?.sheet, pts = shapes.filter(s => s.sheet === sheet).flatMap(s => s.pts);
  if (pts.length) V.flyTo(Math.min(...pts.map(p => p[0])), Math.min(...pts.map(p => p[1])), Math.max(...pts.map(p => p[0])), Math.max(...pts.map(p => p[1])), {sheet});
  return true;
}
function clearSel() { if (!selHold && !selObj && !selMk) return; selHold = selObj = focusObj = selMk = null; after(true, true); }
function selectMarkup(id) {
  const m = app.S.markups.find(k => k.id === id); if (!m) return;
  selMk = id; keepMk = true;   // selectHold / selectObj otherwise drop the markup selection
  if (m.hold && M.holdBy(m.hold)) selectHold(m.hold, false); else if (m.ref && M.rowOf[m.ref]) selectObj(m.ref, false); else { selHold = selObj = null; after(true, true); }
  keepMk = false;
}
function after(push, objChanged) {
  if (objChanged) editing = false;
  present(selHold || selObj);
  if (push) history.replaceState(null, '', ctx.jobHash('review', selHold ? `?hold=${enc(selHold)}` : focusObj && focusObj !== selObj ? `?line=${enc(focusObj)}` : selObj ? `?obj=${enc(selObj)}` : ''));
  refreshQueue(); paint(); renderInsp(!objChanged);
}
function visibleHolds() { return vl.items().filter(i => !i.header); }
function step(d) {
  const list = visibleHolds(); if (!list.length) return;
  const chk = F().mode === 'check', i = list.findIndex(h => h.id === (chk ? selObj : selHold));
  (chk ? selectObj : selectHold)(list[i < 0 ? 0 : (i + d + list.length) % list.length].id);
}
async function toggleCheck(ids, on = !app.S.checked[ids[0]]) {
  const evs = ids.filter(id => !!app.S.checked[id] !== on).map(id => ({type: on ? 'check' : 'uncheck', target: id})); if (!evs.length) return;
  const list = visibleHolds(), i = list.findIndex(x => x.id === ids[0]), next = F().mode === 'check' && on && ids.length === 1 ? list[i + 1] : null;
  if (await emit(evs, {label: t(on ? 'rv.checkedN' : 'rv.uncheckedN', {n: evs.length})})) {
    picked.clear(); refreshQueue(); toast(t(on ? 'rv.checkedN' : 'rv.uncheckedN', {n: evs.length}), {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}});
    if (next && ls.get('autoNext', true)) selectObj(next.id);
  }
}
// holds like this one: same category on the same kind of object, still open. Shift+J walks them in queue order,
// so a run of "tag missing on valves" is reviewed together (each one still decided on its own).
const similar = h => M.allHolds().filter(x => x.id !== h.id && M.hstate(x) === 'open' && x.category === h.category && M.listOf[x.ref] === M.listOf[h.ref]);
function stepSimilar() {
  const h = selHold && M.holdBy(selHold); if (!h) return step(1);
  const sim = new Set(similar(h).map(x => x.id)), all = M.allHolds(), i = all.indexOf(h);
  const next = all.slice(i + 1).concat(all.slice(0, i)).find(x => sim.has(x.id));
  if (next) selectHold(next.id); else toast(t('rv.simNone', {c: h.category}));
}
// precedent: how the team already decided holds of this category (same kind of item first), grouped by decision and note.
// Clicking one fills in the note and highlights that decision's button; the reviewer still makes the call.
function precedents(h) {
  const g = new Map();
  for (const x of M.allHolds()) { const d = app.S.holds[x.id]; if (x.id === h.id || x.category !== h.category || !d?.d) continue;
    const k = d.d + '|' + (d.note || '').trim().toLowerCase(), e = g.get(k) || g.set(k, {d: d.d, note: (d.note || '').trim(), n: 0, by: new Set(), same: 0, ids: []}).get(k);
    e.n++; e.by.add(d.by); e.ids.push(x.id); if (M.listOf[x.ref] === M.listOf[h.ref]) e.same++; }
  return [...g.values()].sort((a, b) => b.same - a.same || b.n - a.n).slice(0, 3);
}
const precedentHtml = h => { const P = precedents(h); if (!P.length) return '';
  return `<div class="prec"><span class="small muted">${icon('history')}${esc(t('rv.prec', {c: h.category}))}</span>${P.map(p => `<button type="button" class="prec-i" data-act="prec" data-arg="${esc(p.d)}" data-note="${esc(p.note)}" data-h="${esc(h.id)}" title="${esc(p.ids.join(', '))}">
    <span class="chip st-${p.d === 'infer' ? 'infer' : p.d}">${esc(t('dec.' + p.d))} ×${p.n}</span><span class="ellipsis grow">${p.note ? `“${esc(p.note)}”` : `<i>${esc(t('rv.precNoNote'))}</i>`}</span><span class="small faint">${esc([...p.by].join(', '))}</span></button>`).join('')}</div>`; };
const simHtml = h => { const n = similar(h).length; return n ? `<button type="button" class="sim" data-act="sim">${icon('layers')}<span>${esc(t('rv.sim', {n, c: h.category}))}</span><kbd>⇧J</kbd></button>` : ''; };
function nextOpenAfter(id) {
  if (F().mode === 'check') return null;
  const list = visibleHolds(), i = list.findIndex(h => h.id === id);
  return list.slice(i + 1).concat(list.slice(0, Math.max(0, i))).find(h => h.id !== id && M.hstate(h) === 'open');
}

// ---------- drawing
function paint() {
  V.syncShapes(M.D.shapes);
  updateFab();
  const selected = focusObj || selObj;
  const runHi = new Set(selected && M.D.runs[selected] ? [] : (M.linesAt[selected] || []));
  V.paint(s => `s-${M.objState(s.id)}${app.S.checked[s.id] ? ' ck' : ''}${s.id === selObj || s.id === focusObj ? ' sel' : ''}${runHi.has(s.id) ? ' run' : ''}${traced?.lines.has(s.id) || traced?.items.has(s.id) ? ' tr' : ''}${traced?.ends.includes(s.id) ? ' tr-end' : ''}`);
  V.root.classList.toggle('tracing', !!traced);
  V.setPins(M.allHolds(), M.hstate, selHold);
  // spotlight on what is being reviewed: the object's shape (+ margin) or the hold's point
  const sh = selected && M.shapeOf[selected], h = selHold && M.holdBy(selHold), pad = 140;
  if (traced) V.spot(null);   // the trace dims everything else itself
  else if (sh) { const xs = sh.pts.map(p => p[0]), ys = sh.pts.map(p => p[1]); V.spot(sh.sheet, [Math.min(...xs) - pad, Math.min(...ys) - pad, Math.max(...xs) + pad, Math.max(...ys) + pad]); }
  else if (h?.xy) V.spot(h.sheet, [h.xy[0] - 200, h.xy[1] - 200, h.xy[0] + 200, h.xy[1] + 200]);
  else V.spot(null);
  // the selected hold, labelled on the drawing itself
  V.callout(h?.xy ? {sheet: h.sheet, x: h.xy[0], y: h.xy[1], html: `<b>${esc(h.id)}</b><span class="chip">${esc(h.category)}</span><span class="vc-r">${esc(h.reason.slice(0, 90))}${h.reason.length > 90 ? '…' : ''}</span>`} : null);
  V.setMarks([]);
  V.setMarkups(app.S.markups, selMk);
  V.setDiff(diffs());
  ghost(selHold);
  syncEdit();
}
// reviewer edits, for the drawing's "changes" layer: one label per changed column, above the object's top-left corner
function diffs() {
  const out = [];
  for (const [id, cols] of Object.entries(app.S.edits || {})) { const sh = M.shapeOf[id], h = M.holdsOf(id)[0], at = sh ? [Math.min(...sh.pts.map(p => p[0])), Math.min(...sh.pts.map(p => p[1]))] : h?.xy;
    if (!at || !M.rowOf[id]) continue;
    Object.entries(cols).forEach(([col, to], i) => out.push({sheet: sh?.sheet || h.sheet, x: at[0], y: at[1] - i * 120, col, from: String(M.rowOf[id][col] ?? ''), to: String(to)})); }
  return out;
}
// the value being inferred, previewed on the drawing at the hold's spot (or above the object) until applied or closed
function ghost(hid) {
  const h = hid && M.holdBy(hid), v = h && $(`#v-${CSS.escape(hid)}`), box = h && $(`#i-${CSS.escape(hid)}`), sh = h && M.shapeOf[h.ref];
  const at = h?.xy || (sh && [Math.min(...sh.pts.map(p => p[0])), Math.min(...sh.pts.map(p => p[1]))]);
  if (!v || !box || box.hidden || !v.value.trim() || !at) return V.ghost(null);
  V.ghost({sheet: h.xy ? h.sheet : sh.sheet, x: at[0] - 20, y: at[1] - 140, cap: t('rv.ghost', {c: $(`#f-${CSS.escape(hid)}`)?.value || t('rv.value')}), text: v.value.trim()});
}

// ---------- symbol geometry (add / move / resize / delete / class)
const isSym = k => !!KIND_OF_LIST[k] || k === 'other';
const canLine = id => !!(id && M.listOf[id] === 'line' && M.shapeOf[id]?.t === 'line');
const canDel = id => !!(id && M.rowOf[id] && M.listOf[id] !== 'signal');
const canGeom = id => canDel(id) && M.shapeOf[id] && !['line', 'sig'].includes(M.shapeOf[id].t);
function toggleEdit() { if (!canGeom(selObj) && !canLine(selObj)) return; editing = !editing; paint(); renderInsp(true); }
function syncEdit() {
  const id = editing && selObj, ln = id && canLine(id), s = id && (ln || canGeom(id)) && M.shapeOf[id];
  if (!s) { if (V.edit) V.setEdit(null); editing = false; return; }
  if (V.eDrag) return;   // a remote change must not reset a drag in progress
  const b = ln ? s.pts : boxOf(s.pts), key = JSON.stringify(b);
  if (V.edit?.id === id && V.edit.key === key) return;
  const spec = {id, key, sheet: s.sheet};
  if (ln) V.setEdit({...spec, pts: s.pts, onCommit: pts => redrawLine(id, pts)});
  else V.setEdit({...spec, box: b, onCommit: box => emit([{type: 'geom', target: id, data: {bbox: box}}], {label: t('ge.moved')})
    .then(ok => ok && toast(t('ge.moved'), {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}}))});
}
function kindRow() {
  const cur = M.eff(selObj, 'kind'), ch = app.S.edits[selObj]?.kind !== undefined;
  return `<dt title="kind">${esc(t('ge.class'))}</dt><dd><div class="row"><select class="select sm${ch ? ' changed' : ''}" data-col="kind" aria-label="${esc(t('ge.class'))}">${Object.keys(LIST_OF_KIND).map(x => `<option value="${x}"${x === cur ? ' selected' : ''}>${esc(LISTS[LIST_OF_KIND[x]])}</option>`).join('')}${LIST_OF_KIND[cur] ? '' : `<option value="${esc(cur)}" selected>${esc(cur || '—')}</option>`}</select>${ch ? `<button class="btn sm ghost icon" data-act="reset" data-arg="kind" title="${esc(t('rv.resetTo', {v: M.base(selObj, 'kind')}))}">${icon('undo')}</button>` : ''}</div></dd>`;
}
async function addSymbol(sheet, box) {
  const types = k => [...new Set((M.D.lists[LIST_OF_KIND[k]]?.rows || []).map(r => r.type).filter(Boolean))].sort();
  let v = null;
  const r = await dialog({title: t('ge.addTitle'), body: `<label class="field"><span>${esc(t('ge.class'))}</span><select class="select" id="ga-k">${Object.keys(LIST_OF_KIND).map(k => `<option value="${k}">${esc(LISTS[LIST_OF_KIND[k]])}</option>`).join('')}</select></label>
    <label class="field"><span>${esc(t('ge.type'))}</span><input class="input" id="ga-t" list="ga-tl" autocomplete="off"><datalist id="ga-tl"></datalist></label>
    <label class="field"><span>${esc(t('ge.tag'))}</span><input class="input" id="ga-tag" autocomplete="off"></label>
    <label class="field"><span>${esc(t('ge.desc'))}</span><input class="input" id="ga-d" autocomplete="off"></label>`,
    onOpen: m => { const k = $('#ga-k', m), fill = () => { $('#ga-tl', m).innerHTML = types(k.value).map(x => `<option value="${esc(x)}">`).join(''); }; k.onchange = fill; fill(); $('#ga-t', m).focus(); },
    actions: [{label: t('common.cancel'), value: null}, {label: t('ge.add'), value: 'ok', kind: 'primary'}],
    validate: (_, m) => { const ty = $('#ga-t', m); if (!ty.value.trim()) { invalid(ty); return false; }
      v = {kind: $('#ga-k', m).value, type: ty.value.trim(), tag: $('#ga-tag', m).value.trim(), d: $('#ga-d', m).value.trim()}; return true; }});
  if (r !== 'ok') return;
  const id = 'A-' + app.me.user.replace(/[^\w]/g, '') + '-' + Date.now().toString(36), cx = (box[0] + box[2]) / 2, cy = (box[1] + box[3]) / 2;
  const evs = [{type: 'obj.add', target: id, data: {kind: v.kind, sheet, bbox: box}}, {type: 'edit', target: id, data: {col: 'type', value: v.type}}];
  if (v.tag) evs.push({type: 'edit', target: id, data: {col: 'tag', value: v.tag}});
  if (v.d) evs.push({type: 'edit', target: id, data: {col: 'description', value: v.d}});
  // an inline symbol (valve, special item) drawn on a pipe joins that pipe's run at its place along the path
  const on = ['valve', 'special'].includes(v.kind) && M.nearLine([cx, cy], sheet, Math.max(12, Math.min(box[2] - box[0], box[3] - box[1]) / 2 + 6));
  if (on) { const g = M.insertInto(on.id, id, [cx, cy]); if (g.path.length > 1) evs.push({type: 'geom', target: on.id, data: {path: g.path, run: g.run, from: g.from, to: g.to}}); }
  if (!await emit(evs, {label: t('ge.added')})) return;
  toast(on ? t('ge.addedOn', {l: M.name(on.id)}) : t('ge.added'), {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}});
  selectObj(id, false); editing = true; paint(); renderInsp(true);
}
async function deleteObject(id) {
  if (!canDel(id)) return;
  const holds = M.holdsOf(id).filter(h => ['open', 'defer', 'reject'].includes(M.hstate(h))), lines = M.linesAt[id] || [];
  const sig = (M.D.lists.signal?.rows || []).filter(s => s.source === id || s.target === id).length;
  const li = x => `<li>${x}</li>`;
  const body = `<ul class="small stack">${[holds.length && li(esc(t('ge.dHolds', {n: holds.length}))), lines.length && li(esc(t('ge.dLines', {l: lines.map(l => M.name(l)).join(', ')}))), sig && li(esc(t('ge.dSig', {n: sig})))].filter(Boolean).join('') || li(esc(t('ge.dNone')))}</ul>`;
  if (await dialog({title: t('ge.deleteTitle', {o: M.name(id)}), text: t('ge.deleteText'), body, actions: [{label: t('common.cancel'), value: null}, {label: t('ge.delete'), value: 'ok', kind: 'danger'}]}) !== 'ok') return;
  const evs = [{type: 'obj.delete', target: id}, ...holds.map(h => ({type: 'decide', target: h.id, data: {d: 'accept', note: t('ge.deletedNote')}}))], at = M.centreOf(id), sheet = M.sheetOf(id);
  lines.forEach((l, i) => { const g = M.lineGeom(l); if (g.from === id || g.to === id)   // the pipe now stops short: an open end for a reviewer to look at
    evs.push({type: 'flag', target: 'R' + Date.now().toString(36).toUpperCase() + i, data: {category: 'reviewer flag', ref: l, xy: at && at.map(Math.round), sheet, reason: t('ge.endGone', {o: M.name(id)}), source: 'HITL ' + app.me.name}}); });
  if (M.listOf[id] === 'line' && M.shapeOf[id]) {   // a branch that started on a tee of this pipe no longer has a pipe to join
    const path = M.shapeOf[id].pts;
    for (const o of Object.keys(M.D.runs)) if (o !== id) { const g = M.lineGeom(o);
      for (const e of [g.from, g.to]) { const q = M.D.points?.[e]; if (q && along(path, q.xy).d <= 14) evs.push({type: 'flag', target: 'R' + Date.now().toString(36).toUpperCase() + o, data: {category: 'reviewer flag', ref: o, xy: q.xy.map(Math.round), sheet: q.sheet, reason: t('ge.teeGone', {o: M.name(id)}), source: 'HITL ' + app.me.name}}); } }
  }
  const name = M.name(id);
  if (!await emit(evs, {label: t('ge.deleted')})) return;
  editing = false; selHold = selObj = focusObj = null; after(true, true);
  toast(t('ge.deletedN', {o: name}), {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}});
}

// ---------- line geometry (redraw / trim / extend / split / combine / add). Pure geometry in lib/lineops.js; the events carry the confirmed run.
const TOL = 12;
const newId = () => 'A-' + app.me.user.replace(/[^\w]/g, '') + '-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 4);
const LINE_ATTRS = () => ['line_no', 'size', 'spec', 'insulation'].filter(c => (M.D.lists.line?.cols || []).includes(c));
function lctx(sheet) {
  const near = (path, id) => { const c = M.centreOf(id), s = M.shapeOf[id]; if (!c) return false; const b = s?.t === 'box' ? boxOf(s.pts) : null;
    return along(path, c).d <= Math.max(TOL, b ? Math.min(b[2] - b[0], b[3] - b[1]) / 2 : 0); };
  return {centreOf: M.centreOf, openAt: M.openAt,
    endAt(p) {
      let best = null;   // junctions / line ends first, then the smallest symbol box around the point
      for (const [id, q] of Object.entries(M.D.points || {})) if (q.sheet === sheet) { const d = Math.hypot(q.xy[0] - p[0], q.xy[1] - p[1]); if (d <= TOL + 2 && (!best || d < best.d)) best = {id, d}; }
      if (best) return best.id;
      for (const x of M.D.shapes) if (x.t === 'box' && x.sheet === sheet) { const b = boxOf(x.pts), a = (b[2] - b[0]) * (b[3] - b[1]);
        if (p[0] >= b[0] - TOL && p[0] <= b[2] + TOL && p[1] >= b[1] - TOL && p[1] <= b[3] + TOL && (!best || a < best.a)) best = {id: x.id, a}; }
      return best?.id || null;
    },
    hits: path => [...M.D.shapes.filter(x => x.t === 'box' && x.sheet === sheet && ['valve', 'special_items', 'offpage'].includes(M.listOf[x.id])).map(x => x.id),
      ...Object.entries(M.D.points || {}).filter(([, q]) => q.sheet === sheet).map(([id]) => id)].filter(id => near(path, id))};
}
const lgeom = id => ({...M.lineGeom(id), path: M.shapeOf[id].pts});
const nm = x => String(x).startsWith('OPEN@') ? t('ge.open') : M.name(x);
// confirm strip: from -> to, the run as a checklist (pre-ticked), extra fields. Resolves {run, vals} or null
async function confirmRun(title, r, {note = '', fields = []} = {}) {
  const body = `<p class="small">${esc(nm(r.from))} → ${esc(nm(r.to))}</p>${note}
    ${fields.map(f => `<label class="field"><span>${esc(f)}</span><input class="input" data-f="${esc(f)}" autocomplete="off"></label>`).join('')}
    <ul class="stack small" aria-label="${esc(t('ge.run'))}">${r.items.map((x, i) => `<li><label class="row"><input type="checkbox" data-i="${i}"${x.keep ? ' checked' : ''}>${esc(M.name(x.id))}${x.gained ? ` <span class="chip">${esc(t('ge.gained'))}</span>` : ''}</label></li>`).join('') || `<li class="faint">${esc(t('ge.noItems'))}</li>`}</ul>`;
  let out = null;
  const v = await dialog({title, body, actions: [{label: t('common.cancel'), value: null}, {label: t('ge.apply'), value: 'ok', kind: 'primary'}],
    validate: (_, m) => { out = {run: runOf(r.items.filter((x, i) => $(`[data-i="${i}"]`, m).checked)), vals: Object.fromEntries(fields.map(f => [f, $(`[data-f="${CSS.escape(f)}"]`, m).value.trim()])), picks: Object.fromEntries($$('[data-pick]', m).map(x => [x.dataset.pick, x.value]))}; return true; }});
  return v === 'ok' ? out : null;
}
const lineGeomEv = (id, r, run) => ({type: 'geom', target: id, data: {path: r.path, run, from: r.from, to: r.to}});
async function lineEmit(evs, label) {
  if (!await emit(evs, {label})) return false;
  toast(label, {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}}); return true;
}
// a vertex drag, an added or removed vertex
async function redrawLine(id, pts) {
  const g = lgeom(id), r = redraw(g, pts, lctx(M.shapeOf[id].sheet));
  if (pts[0].join() === g.path[0].join()) r.from = g.from;   // an end that did not move keeps its end
  if (pts.at(-1).join() === g.path.at(-1).join()) r.to = g.to;
  // no confirm dialog: the proposed run (old items kept, newly passed ones added) is applied at once; Undo is on the toast
  await lineEmit([lineGeomEv(id, r, runOf(r.items))], t('ge.redrawn'));
  V.setEdit(null); syncEdit();   // back to the drawing as it now is (also when cancelled)
}
function pick(hint, many, done, from) {
  V.collect({many, from, onDone: pts => { done(pts); }, onCancel: () => renderInsp(true)});
  toast(t(hint), {kind: 'ok'});
}
const cutPoint = (fn) => pick('ge.pickCut', false, ([p]) => fn(p));
function lineTools() {
  return `<span class="row wrap">${[['trim', 'ge.trim'], ['extend', 'ge.extend'], ['split', 'ge.split'], ['combine', 'ge.combine']].map(([k, l]) => `<button class="btn sm ghost" data-act="lineTool" data-arg="${k}">${esc(t(l))}</button>`).join('')}</span>`;
}
function lineTool(k, id = selObj) {
  if (!canLine(id)) return;
  const sheet = M.shapeOf[id].sheet, ctx = lctx(sheet);
  V.setEdit(null); editing = false;
  if (k === 'trim') cutPoint(async p => {
    const r = trim(lgeom(id), p, ctx), c = await confirmRun(t('ge.trimTitle', {l: M.name(id)}), r);
    if (c) await lineEmit([lineGeomEv(id, r, c.run)], t('ge.trimmed'));
  });
  else if (k === 'extend') pick('ge.pickExtend', true, async pts => {
    const g = lgeom(id), [a, ...rest] = pts, which = Math.hypot(a[0] - g.path[0][0], a[1] - g.path[0][1]) < Math.hypot(a[0] - g.path.at(-1)[0], a[1] - g.path.at(-1)[1]) ? 'from' : 'to';
    if (!rest.length) return;
    const r = extend(g, which, rest, ctx), evs = [], tl = r.tail, hit = !String(r[which]).startsWith('OPEN@') ? null : M.nearLine(tl, sheet, TOL);
    if (hit && hit.id !== id) {   // ends on another pipe: a branch tee there, in both runs
      const j = newId(), h = M.insertInto(hit.id, j, tl); r[which] = j;
      evs.push({type: 'obj.add', target: j, data: {kind: 'junction', sheet, bbox: [tl[0] - 4, tl[1] - 4, tl[0] + 4, tl[1] + 4]}}, {type: 'edit', target: j, data: {col: 'type', value: 'branch tee'}},
        {type: 'geom', target: hit.id, data: {path: h.path, run: h.run, from: h.from, to: h.to}});
    }
    const c = await confirmRun(t('ge.extendTitle', {l: M.name(id)}), r, {note: hit && hit.id !== id ? `<p class="small">${esc(t('ge.teeOn', {l: M.name(hit.id)}))}</p>` : ''});
    if (c) await lineEmit([...evs, lineGeomEv(id, r, c.run)], t('ge.extended'));
  }, lgeom(id).path.at(-1));
  else if (k === 'split') cutPoint(async p => {
    const g = lgeom(id), s = split(g, p, ctx), j = newId(), n = newId(), at = s.at;
    const ok = await dialog({title: t('ge.splitTitle', {l: M.name(id)}), text: t('ge.splitText', {a: s.a.run.length, b: s.b.run.length}), actions: [{label: t('common.cancel'), value: null}, {label: t('ge.split'), value: 'ok', kind: 'primary'}]});
    if (ok !== 'ok') return;
    const evs = [{type: 'obj.add', target: j, data: {kind: 'junction', sheet, bbox: [at[0] - 4, at[1] - 4, at[0] + 4, at[1] + 4]}}, {type: 'edit', target: j, data: {col: 'type', value: 'line break'}},
      {type: 'geom', target: id, data: {path: s.a.path, run: s.a.run, from: g.from, to: j}},
      {type: 'obj.add', target: n, data: {kind: 'line', sheet, path: s.b.path, run: s.b.run, from: j, to: g.to}}];
    for (const c of [...LINE_ATTRS(), 'fluid', 'thickness_class', 'service', 'flow']) { const v = M.eff(id, c); if (editable('line', c) && v && v !== 'HOLD' && (M.D.lists.line?.cols || []).includes(c)) evs.push({type: 'edit', target: n, data: {col: c, value: v}}); }
    if (await lineEmit(evs, t('ge.splitDone'))) selectObj(n, false);
  });
  else if (k === 'combine') pick('ge.pickOther', false, async ([p]) => {
    const o = M.nearLine(p, sheet, 24, id);
    if (!o) return void toast(t('ge.noLine'), {kind: 'err'});
    const A = lgeom(id), B = lgeom(o.id), c = combine(A, B, 40);
    if (!c) return void toast(t('ge.noMeet'), {kind: 'err'});
    const diff = LINE_ATTRS().filter(a => M.eff(id, a) !== M.eff(o.id, a));
    const r = {...c, items: c.run.map(x => ({id: x, keep: true, gained: B.run.includes(x)}))};
    const sel = diff.map(a => `<label class="field"><span>${esc(a)}</span><select class="select" data-pick="${esc(a)}"><option value="a">${esc(M.eff(id, a) || '–')} (${esc(M.name(id))})</option><option value="b">${esc(M.eff(o.id, a) || '–')} (${esc(M.name(o.id))})</option></select></label>`).join('');
    const v = await confirmRun(t('ge.combineTitle', {a: M.name(id), b: M.name(o.id)}), r, {note: sel});
    if (!v) return;
    const evs = [lineGeomEv(id, r, v.run), {type: 'obj.delete', target: o.id, data: {into: id}},
      ...M.holdsOf(o.id).filter(h => ['open', 'defer', 'reject'].includes(M.hstate(h))).map(h => ({type: 'decide', target: h.id, data: {d: 'accept', note: t('ge.combinedNote', {l: M.name(id)})}}))];
    for (const a of diff) if (v.picks[a] === 'b') evs.push({type: 'edit', target: id, data: {col: a, value: M.eff(o.id, a)}});
    await lineEmit(evs, t('ge.combined'));
  });
}
function addLine() {
  const sheet = V.sheet?.id; if (!sheet) return;
  editing = false; V.setEdit(null);
  pick('ge.pickLine', true, async pts => {
    const fields = LINE_ATTRS(), g = {path: pts, run: [], from: '', to: ''}, r = redraw(g, pts, lctx(sheet));
    const c = await confirmRun(t('ge.addLineTitle'), r, {fields});
    if (!c) return;
    const id = newId(), evs = [{type: 'obj.add', target: id, data: {kind: 'line', sheet, path: r.path, run: c.run, from: r.from, to: r.to}}];
    for (const f of fields) if (c.vals[f]) evs.push({type: 'edit', target: id, data: {col: f, value: c.vals[f]}});
    if (await lineEmit(evs, t('ge.lineAdded'))) selectObj(id, false);
  });
}

// ---------- markup
export async function addMarkup(m, attach = {}) {
  const text = await ask({title: t('mk.title'), label: t('mk.label'), multiline: true, required: m.kind === 'text', ok: t('common.save')});
  if (text === null) return;
  const id = 'MK' + Date.now().toString(36).toUpperCase(), on = attach.ref || attach.hold || '';
  if (await emit([{type: 'markup.save', target: id, data: {...m, text: text.trim().slice(0, 500), ref: attach.ref || '', hold: attach.hold || ''}}], {label: t('mk.added')}))
    toast(on ? t('mk.addedOn', {o: app.M.name(attach.ref) || attach.hold}) : t('mk.added'), {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}});
}
async function delMarkup(id) {
  if (await emit([{type: 'markup.delete', target: id}], {label: t('mk.deleted')})) {
    if (selMk === id) selMk = null;
    toast(t('mk.deleted'), {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}});
  }
}
function markupsBlock() {
  const hs = selObj ? M.holdsOf(selObj).map(h => h.id) : [];
  const L = app.S.markups.filter(m => (selObj && m.ref === selObj) || (m.hold && (m.hold === selHold || hs.includes(m.hold))) || m.id === selMk);
  if (!L.length) return '';
  return `<div class="stack"><span class="eyebrow">${esc(t('mk.list'))} · ${L.length}</span>${L.map(m => `<div class="mk-item">${icon(m.kind)}<span class="ellipsis">${esc(m.text || t('v.mk.' + m.kind))}</span>
    <span class="small faint">${esc(m.by)} · ${esc(ago(m.at))}</span><span class="row"><button class="btn sm ghost icon" data-act="mkGo" data-arg="${esc(m.id)}" title="${esc(t('mk.go'))}">${icon('eye')}</button>
    <button class="btn sm ghost icon" data-act="mkDel" data-arg="${esc(m.id)}" title="${esc(t('mk.delete'))}">${icon('x')}</button></span></div>`).join('')}</div>`;
}

// ---------- decisions
async function decide(hid, d, noteArg) {
  const h = M.holdBy(hid), box = zen ? $('#dock-n') : $(`#n-${CSS.escape(hid)}`), note = noteArg ?? box?.value.trim() ?? '';
  if ((d === 'reject' || d === 'defer') && !note) {
    if (box) {
      invalid(box); toast(t('rv.noteNeeded'), {kind: 'err'});
      // offer one-click reasons: picking one fills the note and submits the decision
      let row = $(`#c-${CSS.escape(hid)}`);
      if (!row) { row = el('<div class="chips-row" id="c-' + esc(hid) + '"></div>'); box.after(row); }
      row.innerHTML = [1, 2, 3].map(i => `<button type="button" class="chip click" data-r="${esc(t('rv.why.' + d + i))}">${esc(t('rv.why.' + d + i))}</button>`).join('');
      row.querySelectorAll('[data-r]').forEach(b => (b.onclick = () => { box.value = b.dataset.r; decide(hid, d); }));
      return;
    }
    const n = await ask({title: t('dec.' + d), label: t('rv.noteReq'), multiline: true, required: true, ok: t('dec.' + d), chips: [1, 2, 3].map(i => t('rv.why.' + d + i))});
    if (n === null) return;
    return decide(hid, d, n);
  }
  const willLeave = !ST_FILTER[effStatus()](d);
  const next = nextOpenAfter(hid);
  if (willLeave) { leaving.add(hid); vl.leave(hid); }
  drafts.delete(hid);
  const ok = await emit([{type: 'decide', target: hid, data: {d, note}}], {label: `${hid} ${t('dec.' + d)}`});
  if (willLeave) setTimeout(() => { leaving.delete(hid); refreshQueue(); }, 220);
  if (!ok) return;
  toast(t('rv.decided', {h: hid, d: t('dec.' + d)}), {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}});
  pace(d);
  if (ls.get('autoNext', true) && next && selHold === hid) setTimeout(() => selectHold(next.id), willLeave ? 160 : 0);
}
async function redoLast() { const {redo} = await import('../store.js'); const u = await redo(); if (u) toast(t('undo.redone', {what: u.label || t('undo.change')})); }
async function undoLast() { const {undo} = await import('../store.js'); const u = await undo(); if (u) toast(t('undo.done', {what: u.label})); }
async function infer(hid) {
  const h = M.holdBy(hid), f = $(`#f-${CSS.escape(hid)}`)?.value, v = $(`#v-${CSS.escape(hid)}`), basis = $(`#n-${CSS.escape(hid)}`)?.value.trim() || '';
  if (!v.value.trim()) { invalid(v); return; }
  const evs = [];
  if (f && M.rowOf[h.ref]) evs.push(v.value.trim() === String(M.rowOf[h.ref][f] ?? '') ? {type: 'edit', target: h.ref, data: {col: f, reset: true}} : {type: 'edit', target: h.ref, data: {col: f, value: v.value.trim()}});
  evs.push({type: 'decide', target: hid, data: {d: 'infer', note: `${f || 'value'} = ${v.value.trim()}${basis ? '; basis: ' + basis : ''}`}});
  const next = nextOpenAfter(hid), willLeave = !ST_FILTER[effStatus()]('infer');
  if (willLeave) { leaving.add(hid); vl.leave(hid); }
  const ok = await emit(evs, {label: `${hid} ${t('dec.infer')}`});
  if (willLeave) setTimeout(() => { leaving.delete(hid); refreshQueue(); }, 220);
  if (ok) {
    toast(t('rv.decided', {h: hid, d: t('dec.infer')}), {kind: 'ok', action: {label: t('undo.undo'), fn: undoLast}});
    if (ls.get('autoNext', true) && next) setTimeout(() => selectHold(next.id), 160);
  }
}
async function flag(ref) {
  const r = await ask({title: t('rv.flagTitle', {o: M.name(ref)}), label: t('rv.flagLabel'), multiline: true, required: true, ok: t('rv.flag')});
  if (!r) return;
  const s = M.shapeOf[ref], xy = s ? [Math.round((s.pts[0][0] + s.pts.at(-1)[0]) / 2), Math.round((s.pts[0][1] + s.pts.at(-1)[1]) / 2)] : null;
  const id = 'R' + Date.now().toString(36).toUpperCase();
  if (await emit([{type: 'flag', target: id, data: {category: 'reviewer flag', ref, xy, sheet: s?.sheet || V.sheet.id, reason: r, source: 'HITL ' + app.me.name}}], {label: t('rv.flagLabelU', {o: M.name(ref)})}))
    { toast(t('rv.flagged'), {kind: 'ok'}); selectHold(id, false); }
}
function assignMenu(btn, ids) {
  const names = new Set([app.me.user, ...app.confirmed.map(e => e.by).filter(b => b && b !== 'import' && b !== 'system'), ...Object.keys(app.presence)]);
  menu(btn, [{label: t('rv.assignTo')}, ...[...names].map(u => ({text: u === app.me.user ? `${u} (${t('rv.me')})` : u, icon: 'user',
    act: () => emit(ids.map(id => ({type: 'assign', target: id, data: {to: u}})), {label: t('rv.assign')}).then(ok => ok && (picked.clear(), refreshQueue()))})),
    '-', {text: t('rv.unassign'), icon: 'x', act: () => emit(ids.map(id => ({type: 'assign', target: id, data: {to: ''}})), {label: t('rv.unassign')})}]);
}

// ---------- inspector
function buildInsp() {
  $('#insp').innerHTML = `<div class="insp-h" id="ih"></div><div class="insp-tabs"><div class="subtabs tabs" role="tablist" id="itabs"></div></div><div class="insp-b" id="ib"></div>`;
  // unsent notes survive moving to another hold and coming back (until a decision is made)
  $('#insp').addEventListener('input', e => { if (e.target.id === 'cmt') atChips(e.target); const f = /^v-(.+)$/.exec(e.target.id || ''); if (f) fmtCheck(f[1]); if (f) ghost(f[1]); const m = /^n-(.+)$/.exec(e.target.id || ''); if (m) { if (e.target.value) drafts.set(m[1], e.target.value); else drafts.delete(m[1]); } });
  delegate($('#insp'), {
    tab: x => { tab = x; ls.set('itab', x); renderInsp(); },
    xy: (a, b) => flyXY(a, b.dataset.sheet),
    sim: () => stepSimilar(),
    prec: (d, b) => { const h = b.dataset.h, box = $(`#n-${CSS.escape(h)}`); if (box && b.dataset.note) { box.value = b.dataset.note; drafts.set(h, box.value); }
      if (d === 'infer') { const ib = $(`#i-${CSS.escape(h)}`); if (ib) ib.hidden = false; }
      const btn = d === 'infer' ? $(`[data-hcard="${CSS.escape(h)}"] [data-act="inferOpen"]`) : $(`[data-hcard="${CSS.escape(h)}"] [data-act="decide"][data-arg="${d}"]`);
      btn?.classList.remove('nudge'); void btn?.offsetWidth; btn?.classList.add('nudge'); btn?.focus(); },
    coachOff: () => { ls.set('welcome:' + app.me.user, true); $('.coach')?.remove(); },
    finish: () => ctx.go(ctx.jobHash(app.D.job.writable ? 'writeback' : 'results')),
    startNext: () => { const h = visibleHolds().find(x => M.hstate(x) === 'open') || M.allHolds().find(x => M.hstate(x) === 'open'); if (h) selectHold(h.id); },
    decide: (a, b) => decide(b.dataset.h, a),
    inferOpen: (h) => { const box = $(`#i-${CSS.escape(h)}`); box.hidden = !box.hidden; if (!box.hidden) $(`#v-${CSS.escape(h)}`).focus(); ghost(h); },
    infer: h => infer(h),
    guess: (v, b) => { const h = b.dataset.h, box = $(`#i-${CSS.escape(h)}`); box.hidden = false;
      $(`#f-${CSS.escape(h)}`).value = b.dataset.col; const inp = $(`#v-${CSS.escape(h)}`); inp.value = v;
      $(`#n-${CSS.escape(h)}`).value = t('rv.guessBasis', {v, why: b.dataset.why}); fmtCheck(h); ghost(h); inp.focus(); inp.select(); },
    suggest: (no, b) => { const h = b.dataset.h; $(`#f-${CSS.escape(h)}`).value = 'line_no'; $(`#v-${CSS.escape(h)}`).value = no; $(`#n-${CSS.escape(h)}`).value = t('rv.fromLine', {l: b.dataset.l}); fmtCheck(h); ghost(h); },
    reopen: h => emit([{type: 'clear', target: h}], {label: `${h} ${t('rv.reopen')}`}),
    verify: h => emit([{type: app.S.verified[h] ? 'unverify' : 'verify', target: h}], {label: t('rv.verify')}),
    assign: (h, b) => assignMenu(b, [h]),
    flag: id => flag(id),
    check: id => toggleCheck([id]),
    go: id => { const q = !M.shapeOf[id] && M.D.points?.[id]; q ? flyPoint(q) : selectObj(id); },   // a tee or corner has no box: jump the drawing to it, keep the selection
    geom: () => toggleEdit(), undo: () => undoLast(), redo: () => redoLast(),
    lineTool: k => lineTool(k),
    objDel: () => selObj && deleteObject(selObj),
    mkGo: id => { const m = app.S.markups.find(k => k.id === id); if (!m) return; const xs = m.pts.map(p => p[0]), ys = m.pts.map(p => p[1]); V.flyTo(Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys), {sheet: m.sheet}); },
    mkDel: id => delMarkup(id),
    goHold: id => selectHold(id),
    link: id => selectObj(id),
    follow: () => follow(),
    trace: () => { trace(); renderInsp(true); },
    untrace: () => { trace(false); renderInsp(true); },
    reset: (col) => emit([{type: 'edit', target: selObj, data: {col, reset: true}}], {label: t('rv.editLabel', {c: col})}),
    comment: target => comment(target),
    unflag: id => confirmBox(t('rv.unflagTitle'), t('rv.unflagText')).then(ok => ok && emit([{type: 'unflag', target: id}], {label: t('rv.unflag')})),
  });
  $('#insp').addEventListener('change', e => {
    const fc = /^f-(.+)$/.exec(e.target.id || ''); if (fc) { ghost(fc[1]); return fmtCheck(fc[1]); }
    const c = e.target.dataset.col; if (!c || !selObj) return;
    const v = e.target.value, orig = String(M.base(selObj, c) ?? ''), had = !!app.S.checked[selObj];
    emit([v === orig ? {type: 'edit', target: selObj, data: {col: c, reset: true}} : {type: 'edit', target: selObj, data: {col: c, value: v}}], {label: t('rv.editLabel', {c})})
      .then(ok => ok && toast(t(had ? 'rv.checkCleared' : 'rv.edited', {c}), {action: {label: t('undo.undo'), fn: undoLast}}));
  });
  $('#insp').addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.matches('[id^="v-"]')) { e.preventDefault(); infer(e.target.id.slice(2)); }
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && e.target.id === 'cmt') { e.preventDefault(); comment(e.target.dataset.target); }
  });
}
async function comment(target) {
  const box = $('#cmt'); const text = box?.value.trim(); if (!text) { if (box) invalid(box); return; }
  if (await emit([{type: 'comment', target, data: {text}}], {undoable: false})) box.value = '';
}

function renderInsp(keep) {
  const ih = $('#ih'), ib = $('#ib'); if (!ih) return;
  const scroll = ib.scrollTop;
  if (!selObj && !selHold) {
    renderDock();
    ih.innerHTML = ''; $('#itabs').innerHTML = '';
    const g = M.gate();
    const pct = g.total ? Math.round(100 * g.closed / g.total) : 100, R = 42, C = 2 * Math.PI * R;
    ib.innerHTML = selMk ? markupsBlock() : `<div class="empty mission"><svg class="ring big" viewBox="0 0 100 100" width="120" height="120" aria-label="${pct}%"><circle class="r-bg" cx="50" cy="50" r="${R}"/><circle class="r-fg" cx="50" cy="50" r="${R}" stroke-dasharray="${C}" stroke-dashoffset="${C * (1 - pct / 100)}" transform="rotate(-90 50 50)"/><text x="50" y="58" text-anchor="middle">${pct}%</text></svg>
      <h4>${esc(t(g.open ? 'rv.missionTitle' : 'rv.doneTitle'))}</h4><p>${esc(g.open ? t('rv.emptyText', {n: g.open}) : t('rv.doneText'))}</p>
      ${g.open ? `<button class="btn primary lg" data-act="startNext">${icon('play')}${esc(t('rv.missionGo'))}</button>` : `<button class="btn primary lg" data-act="finish">${icon('download')}${esc(t(app.D.job.writable ? 'jobs.toWrite' : 'jobs.toResults'))}</button>`}
      <div class="row" style="margin-top:8px"><kbd>J</kbd><kbd>K</kbd><span class="small">${esc(t('rv.emptyKeys'))}</span></div>
      <div class="tips">${[['Z', 'zen.on'], ['L', 'v.loupe'], ['⇧J', 'k.sim'], ['W', 'k.follow'], ['H', 'k.peek'], ['?', 'help.title']].map(([k, s]) => `<span><kbd>${esc(k)}</kbd>${esc(t(s))}</span>`).join('')}</div>${myStats()}</div>`;
    return;
  }
  const o = selObj && M.rowOf[selObj], h0 = selHold && M.holdBy(selHold);
  const st = o ? M.objState(selObj) : M.hstate(h0);
  const sheet = o ? M.sheetOf(selObj) : h0?.sheet;
  ih.innerHTML = `<div class="row between"><span class="eyebrow">${esc(o ? LISTS[M.listOf[selObj]] || M.listOf[selObj] : t('rv.holdOnly'))}</span><span class="chip st-${st}">${esc(t('st.' + st))}</span></div>
    <h3>${o ? tagHtml(selObj, '') : esc(h0.ref)}</h3>
    <div class="meta">${esc([selObj, o?.type || o?.kind, app.D.sheets.length > 1 && sheet ? t('v.sheetN', {s: sheet}) : ''].filter(Boolean).join(' · '))}</div>
    ${o ? (ck => ck ? `<div class="row small ck-row"><span class="chip st-done">✓ ${esc(t('rv.checkedBy', {who: ck.by, when: ago(ck.at)}))}</span><button class="btn sm ghost" data-act="check" data-arg="${esc(selObj)}" title="M">${esc(t('rv.uncheck'))}</button></div>`
      : `<button class="btn sm" data-act="check" data-arg="${esc(selObj)}" title="M">${icon('check')}${esc(t('rv.check'))}</button>`)(app.S.checked[selObj]) : ''}
    ${selObj || focusObj ? `<button class="btn sm ghost${traced ? ' on' : ''}" data-act="trace" title="${esc(t('k.trace'))} (B)" aria-pressed="${!!traced}">${icon('link')}${esc(t('rv.trace'))}<kbd>B</kbd></button>` : ''}
    ${canLine(selObj) ? lineTools() : ''}${canDel(selObj) ? `<span class="row">${canGeom(selObj) || canLine(selObj) ? `<button class="btn sm ghost${editing ? ' on' : ''}" data-act="geom" aria-pressed="${editing}" title="${esc(t('k.geom'))} (G)">${icon('edit')}${esc(t('ge.edit'))}<kbd>G</kbd></button>` : ''}${canGeom(selObj) || canLine(selObj) ? `<button class="btn sm ghost icon" data-act="undo" title="${esc(t('undo.undo'))} (Ctrl+Z)" aria-label="${esc(t('undo.undo'))}"${app.undo.length ? '' : ' disabled'}>${icon('undo')}</button><button class="btn sm ghost icon" data-act="redo" title="${esc(t('undo.redo'))} (Ctrl+Shift+Z)" aria-label="${esc(t('undo.redo'))}"${app.redo.length ? '' : ' disabled'}>${icon('redo')}</button>` : ''}<button class="btn sm ghost" data-act="objDel">${icon('trash')}${esc(t('ge.delete'))}</button></span>` : ''}
    <div id="ibanner"></div>`;
  renderBanner();
  const tabs = [['review', t('rv.tabReview')], ...(o ? [['data', t('rv.tabData')]] : []), ['history', t('rv.tabHistory')]];
  if (!tabs.some(x => x[0] === tab)) tab = 'review';
  $('#itabs').innerHTML = tabs.map(([k, l]) => `<button class="tab" role="tab" data-act="tab" data-arg="${k}" aria-selected="${tab === k}">${esc(l)}</button>`).join('');
  requestAnimationFrame(() => ink($('#itabs')));
  ib.classList.remove('swap'); if (!keep) { void ib.offsetWidth; ib.classList.add('swap'); }
  ib.innerHTML = tab === 'data' ? dataTab() : tab === 'history' ? historyTab() : reviewTab();
  if (keep) ib.scrollTop = scroll;
  if (tab === 'review' && selObj) drawCrop();
  for (const c of ib.querySelectorAll('.chain')) { const on = c.querySelector('.ch-n.on'); if (on) c.scrollLeft = on.offsetLeft - c.clientWidth / 2 + on.offsetWidth / 2; }   // selection in the middle
  if (!keep && selHold) $(`[data-hcard="${CSS.escape(selHold)}"]`)?.classList.add('flash');
  renderDock();
}
function renderBanner() {
  const b = $('#ibanner'); if (!b) return;
  const others = [...new Set([...othersOn(selHold), ...othersOn(selObj)])];
  b.innerHTML = [
    others.length ? `<div class="banner">${icon('eye')}<span>${esc(t('rv.othersHere', {who: others.join(', ')}))}</span></div>` : '',
    app.busy === 'writeback' ? `<div class="banner">${icon('warn')}<span>${esc(t('err.busy'))}</span></div>` : '',
    traceHtml(),
    (p => p ? `<button class="banner info btn ghost cont" style="justify-content:flex-start;height:auto" data-act="follow">${icon('link')}<span class="grow">${esc(t('rv.follow', {s: M.sheetOf(p), l: M.name(lineThrough(p) || p)}))}</span><kbd>W</kbd></button>` : '')(contOf(focusObj || selObj)),
  ].join('');
}

// line chain: each line the selection sits on, drawn as its run in order (equipment boxes, instrument circles, valve
// bow-ties, off-page arrows) with state dots and open-hold counts; any node is a jump. An off-page end names its partner sheet.
function chainHtml() {
  const id = focusObj || selObj; if (!id) return '';
  const lines = (M.D.runs[id] ? [id] : M.linesAt[id] || []).filter(l => (M.D.runs[l] || []).length > 1).slice(0, 3);
  if (!lines.length) return '';
  const node = n => { const k = M.listOf[n] || 'other', st = M.rowOf[n] ? M.objState(n) : 'ok', open = M.holdsOf(n).filter(h => M.hstate(h) === 'open').length, p = M.link[n];
    return `<button type="button" class="ch-n${n === id ? ' on' : ''}" data-k="${esc(k)}" data-act="go" data-arg="${esc(n)}" title="${esc(LISTS[k] || k)}"><i aria-hidden="true"></i><span class="ellipsis">${esc(untagged(n) ? n : M.name(n))}</span>${p ? `<small>→ ${esc(t('v.sheetN', {s: M.sheetOf(p)}))}</small>` : ''}<span class="dot st-${st}"></span>${open ? `<b class="ch-h">${open}</b>` : ''}</button>`; };
  return `<div class="chains"><span class="eyebrow">${esc(t('rv.chain'))}</span>${lines.map(l => `<div class="chain-row"><button type="button" class="ch-line${l === id ? ' on' : ''}" data-act="go" data-arg="${esc(l)}"><span class="dot st-${M.objState(l)}"></span>${esc(M.name(l))}</button>
    <div class="chain" role="list">${M.D.runs[l].map(node).join('<i class="ch-pipe" aria-hidden="true"></i>')}</div></div>`).join('')}</div>`;
}
function reviewTab() {
  const hs = selObj ? M.holdsOf(selObj) : [M.holdBy(selHold)];
  return `${selObj ? `<div class="crop" id="crop"><div class="skel"></div></div>` : ''}${chainHtml()}
    <div class="stack"><div class="row between"><span class="eyebrow">${esc(t('rv.holdsN', {n: hs.length}))}</span>
      ${selObj ? `<button class="btn sm ghost" data-act="flag" data-arg="${esc(selObj)}" title="F">${icon('flag')}${esc(t('rv.flag'))}</button>` : ''}</div>
    ${hs.map(holdCard).join('') || `<p class="muted small">${esc(t('rv.noHolds'))}</p>`}</div>
    ${markupsBlock()}${commentsBlock(selHold || selObj)}`;
}
function holdCard(h) {
  const st = M.hstate(h), dec = app.S.holds[h.id], o = M.rowOf[h.ref], H = esc(h.id);
  const ver = app.S.verified[h.id], as = app.S.assign[h.id];
  const top = `<div class="h-top"><b>${H}</b><span class="chip">${esc(h.category)}</span><span class="chip st-${st}">${esc(t('st.' + st))}</span>
    ${ver ? `<span class="chip st-done" title="${esc(t('rv.verifiedBy', {who: ver.by}))}">✓✓ ${esc(ver.by)}</span>` : ''}
    <span class="spacer"></span>${as ? avatar(as, 'sm') : ''}<button class="btn sm ghost icon" data-act="assign" data-arg="${H}" title="${esc(t('rv.assign'))}">${icon('user')}</button></div>
    <div class="h-reason">${reasonHtml(h.reason, h.sheet)}</div>${h.id.startsWith('R') ? `<div class="small faint">${esc(t('rv.flaggedBy', {who: h.by || h.source}))} · <a href="#" data-act="unflag" data-arg="${H}">${esc(t('rv.unflag'))}</a></div>` : ''}`;
  if (dec && st !== 'defer') return `<div class="hold st-${st}" data-hcard="${H}">${top}
    <div class="h-dec">${esc(t('rv.decidedBy', {d: t('dec.' + dec.d), who: dec.by, when: ago(dec.at)}))}${dec.note ? ` — <i>${esc(dec.note)}</i>` : ''}</div>
    <div class="acts"><button class="btn sm" data-act="reopen" data-arg="${H}" title="U">${icon('undo')}${esc(t('rv.reopen'))}</button>
    ${isLead() ? `<button class="btn sm ${ver ? '' : 'ok'}" data-act="verify" data-arg="${H}" title="V">${esc(t(ver ? 'rv.unverify' : 'rv.verify'))}</button>` : ''}</div></div>`;
  // only the active hold carries the decision controls; the object's other open holds fold to one line (click to make one active)
  if (selHold && h.id !== selHold && M.holdBy(selHold)?.ref === h.ref) return `<button class="hold hold-fold st-${st}" data-act="goHold" data-arg="${H}" data-hcard="${H}">
    <b>${H}</b><span class="chip">${esc(h.category)}</span><span class="ellipsis grow small">${esc(h.reason)}</span>${icon('down')}</button>`;
  const cols = o ? app.D.lists[M.listOf[h.ref]].cols.filter(c => editable(M.listOf[h.ref], c)) : [];
  // the hold's category names a column of the object (tag, line_no, spec, ...): that is the field in question
  const qcol = cols.includes(h.category) ? h.category : null;
  const def = qcol || (M.listOf[h.ref] === 'line' && cols.includes('line_no') && M.eff(h.ref, 'line_no') === 'HOLD' ? 'line_no' : cols.includes('type') ? 'type' : cols[0]);
  const qv = qcol && String(M.eff(h.ref, qcol) ?? '');
  const nb = M.D.runs[h.ref] ? M.neighbours(h.ref) : [];
  return `<div class="hold st-${st}" data-hcard="${H}">${top}
    ${dec ? `<div class="h-dec">${esc(t('rv.decidedBy', {d: t('dec.defer'), who: dec.by, when: ago(dec.at)}))}</div>` : ''}
    ${qcol ? `<div class="h-val"><span class="small muted">${esc(t('rv.nowValue', {c: qcol}))}</span><b class="mono${!qv || qv === 'HOLD' ? ' none' : ''}">${esc(qv || '—')}</b>
      <span class="spacer"></span><button type="button" class="btn sm ghost" data-act="inferOpen" data-arg="${H}">${icon('edit')}${esc(t('rv.setValue'))}</button></div>${guessHtml(h, qcol)}` : ''}
    <textarea class="textarea" id="n-${H}" rows="2" placeholder="${esc(t('rv.notePh'))}">${esc(dec?.note || drafts.get(H) || '')}</textarea>${h.id === selHold ? precedentHtml(h) : ''}
    <div class="acts pad">
      <button class="btn ok accept" data-act="decide" data-arg="accept" data-h="${H}" title="${esc(t('rv.acceptTip'))} (A)">${icon('check')}${esc(t('dec.accept'))}<kbd>A</kbd></button>
      <button class="btn" data-act="inferOpen" data-arg="${H}" title="${esc(t('rv.inferTip'))} (I)">${esc(t('dec.infer'))}…<kbd>I</kbd></button>
      <button class="btn danger" data-act="decide" data-arg="reject" data-h="${H}" title="${esc(t('rv.rejectTip'))} (R)">${esc(t('dec.reject'))}<kbd>R</kbd></button>
      <button class="btn" data-act="decide" data-arg="defer" data-h="${H}" title="${esc(t('rv.deferTip'))} (D)">${esc(t('dec.defer'))}<kbd>D</kbd></button>
    </div>${h.id === selHold ? simHtml(h) : ''}${h.id === selHold && coach() ? coachHtml() : ''}
    <div class="infer-box" id="i-${H}" hidden>
      ${cols.length ? `<label class="field"><span>${esc(t('rv.field'))}</span><select class="select sm" id="f-${H}">${cols.map(c => `<option${c === def ? ' selected' : ''}>${esc(c)}</option>`).join('')}</select></label>` : ''}
      <label class="field"><span>${esc(t('rv.value'))}</span><input class="input sm" id="v-${H}" placeholder="${esc(t('rv.valuePh'))}" autocomplete="off"></label>
      <div class="fmt" id="vh-${H}" aria-live="polite"></div>
      ${nb.length ? `<div class="stack"><span class="small muted">${esc(t('rv.suggest'))}</span><div class="row wrap">${nb.map(([l, no]) => `<button class="chip click" data-act="suggest" data-arg="${esc(no)}" data-h="${H}" data-l="${esc(l)}">${esc(no)}</button>`).join('')}</div></div>` : ''}
      <div class="row"><span class="spacer"></span><button class="btn sm ok" data-act="infer" data-arg="${H}">${esc(t('rv.applyInfer'))}</button></div>
    </div></div>`;
}
// @mentions: "@user" in a comment is highlighted (stronger when it is you) and lands in that user's inbox in the app bar
export const people = () => [...new Set([app.me.user, ...app.confirmed.map(e => e.by).filter(b => b && b !== 'import' && b !== 'system'), ...Object.keys(app.presence)])];
const mentionHtml = s => esc(s).replace(/(^|\s)@([\w.-]+)/g, (m, sp, u) => `${sp}<mark class="mention${u.toLowerCase() === app.me.user.toLowerCase() ? ' me' : ''}">@${u}</mark>`);
function atChips(box) {
  const row = $('#at-chips'); if (!row) return;
  const m = /(^|\s)@([\w.-]*)$/.exec(box.value.slice(0, box.selectionStart));
  const hits = m ? people().filter(u => u.toLowerCase().startsWith(m[2].toLowerCase())).slice(0, 6) : [];
  row.innerHTML = hits.map(u => `<button type="button" class="chip click" data-u="${esc(u)}">@${esc(u)}</button>`).join('');
  row.onclick = e => { const b = e.target.closest('[data-u]'); if (!b) return;
    const pos = box.selectionStart, before = box.value.slice(0, pos).replace(/@[\w.-]*$/, '@' + b.dataset.u + ' ');
    box.value = before + box.value.slice(pos); box.focus(); box.selectionStart = box.selectionEnd = before.length; row.innerHTML = ''; };
}
function commentsBlock(target) {
  if (!target) return '';
  const cs = app.S.comments[target] || [];
  return `<div class="stack"><span class="eyebrow">${esc(t('rv.comments'))} · ${cs.length}</span>
    ${cs.map(c => `<div class="comment"><div class="row small"><b>${esc(c.by)}</b><span class="faint">${esc(ago(c.at))}</span></div><div>${xyLinks(mentionHtml(c.text), M.holdBy(target)?.sheet || M.sheetOf(target))}</div></div>`).join('')}
    <textarea class="textarea" id="cmt" rows="2" data-target="${esc(target)}" placeholder="${esc(t('rv.commentPh'))}"></textarea><div class="row wrap at-chips" id="at-chips"></div>
    <div class="row"><span class="small faint">Ctrl Enter</span><span class="spacer"></span><button class="btn sm" data-act="comment" data-arg="${esc(target)}">${icon('comment')}${esc(t('rv.addComment'))}</button></div></div>`;
}
function dataTab() {
  const k = M.listOf[selObj], sym = isSym(k), lc = app.D.lists[k].cols, cols = sym ? [...lc.filter(c => c !== 'kind'), ...(lc.includes('description') ? [] : ['description'])] : lc, ed = app.S.edits[selObj] || {};
  const run = M.D.runs[selObj], on = M.linesAt[selObj] || [];
  const conn = (run || on).filter(n => M.rowOf[n] && n !== selObj);
  const why = String(M.eff(selObj, 'hold_reason') || '').trim();
  return `${why ? `<div class="why">${icon('warn')}<div><b>${esc(t('rv.why'))}</b><span>${esc(why)}</span></div></div>` : ''}<dl class="kv">${sym ? kindRow() : ''}${cols.map(c => {
    const v = M.eff(selObj, c), changed = ed[c] !== undefined;
    if (!v && !editable(k, c)) return '';
    return `<dt title="${esc(c)}">${esc(c)}</dt><dd>${editable(k, c)
      ? `<div class="row"><input class="input sm${changed ? ' changed' : ''}" data-col="${esc(c)}" value="${esc(v)}" aria-label="${esc(c)}">${changed ? `<button class="btn sm ghost icon" data-act="reset" data-arg="${esc(c)}" title="${esc(t('rv.resetTo', {v: M.base(selObj, c)}))}">${icon('undo')}</button>` : ''}</div>${changed ? `<div class="small faint">${esc(t('rv.delivered'))}: <span class="mono">${esc(M.base(selObj, c))}</span></div>` : ''}`
      : `<span class="small muted ellipsis" style="display:block" title="${esc(v)}">${esc(v) || '—'}</span>`}</dd>`; }).join('')}</dl>
    ${conn.length ? `<div class="stack"><span class="eyebrow">${esc(t(run ? 'rv.run' : 'rv.onLines'))}</span>${conn.map(n => `<button class="btn ghost sm" style="justify-content:flex-start" data-act="go" data-arg="${esc(n)}"><span class="dot st-${M.objState(n)}"></span>${esc(M.name(n))}<span class="faint small">${esc(n)}</span></button>`).join('')}</div>` : ''}`;
}
function historyTab() {
  const ids = new Set([selObj, selHold, ...(selObj ? M.holdsOf(selObj).map(h => h.id) : [])].filter(Boolean));
  const evs = app.confirmed.filter(e => ids.has(e.target) || (e.type === 'flag' && ids.has(e.data?.ref)) || (e.type === 'markup.save' && (ids.has(e.data?.ref) || ids.has(e.data?.hold)))).slice().reverse();
  const col = {decide: 'var(--st-done)', clear: 'var(--st-open)', edit: 'var(--st-corr)', flag: 'var(--st-open)', comment: 'var(--accent)', verify: 'var(--st-done)', check: 'var(--st-done)', assign: 'var(--text-3)'};
  if (!evs.length) return `<div class="empty"><div class="e-ico">${icon('history')}</div><p>${esc(t('rv.noHistory'))}</p></div>`;
  return `<div class="timeline">${evs.map(e => `<div class="tl-item" style="--tl:${col[e.type] || 'var(--text-3)'}">
    <div>${esc(describe(e))}</div><div class="tl-meta">${esc(e.name)} · ${esc(when(e.at))}</div></div>`).join('')}</div>`;
}
export function describe(e) {
  const d = e.data || {};
  switch (e.type) {
    case 'decide': return `${e.target}: ${t('dec.' + d.d)}${d.note ? ' — ' + d.note : ''}`;
    case 'clear': return `${e.target}: ${t('rv.reopened')}`;
    case 'edit': return d.reset ? `${t('rv.resetField')} ${d.col}` : `${d.col} → ${d.value}`;
    case 'flag': return `${t('rv.flagged')}: ${d.reason || ''}`;
    case 'unflag': return `${e.target}: ${t('rv.unflag')}`;
    case 'comment': return `💬 ${d.text}`;
    case 'assign': return d.to ? t('rv.assignedTo', {who: d.to}) : t('rv.unassign');
    case 'rebase': return t('rb.log', {c: d.carried, n: (d.added || []).length, g: (d.gone || []).length});
    case 'check': return `${e.target}: ${t('rv.checked')}`;
    case 'uncheck': return `${e.target}: ${t('rv.uncheck')}`;
    case 'markup.save': return `${t('mk.added')}: ${d.text || t('v.mk.' + d.kind)}`;
    case 'markup.delete': return `${e.target}: ${t('mk.deleted')}`;
    case 'obj.add': return `${t('ge.added')}: ${d.kind}`;
    case 'obj.delete': return d.into ? t('ge.combined', {l: d.into}) : t('ge.deleted');
    case 'obj.restore': return t('ge.restored');
    case 'geom': return d.reset ? t('ge.geomReset') : d.bbox ? `${t('ge.geom')}: [${d.bbox.join(', ')}]` : t('ge.geomLine');
    case 'verify': return `${e.target}: ${t('rv.verified')}`;
    case 'unverify': return `${e.target}: ${t('rv.unverify')}`;
    case 'package.save': return t('ev.pkgSave', {n: d.name || e.target});
    case 'package.delete': return t('ev.pkgDel', {n: d.name || e.target});
    case 'writeback': case 'rollback': return t('ev.' + e.type, {who: e.name});
    default: return `${e.type} ${e.target}`;
  }
}

async function drawCrop() {
  const box = $('#crop'), id = selObj; if (!box) return;
  const w = Math.round(box.clientWidth * Math.min(2, devicePixelRatio || 1)) || 680;
  const sh = V.byId[id]?.pts, ck = id + '@' + w + '@' + (sh ? sh.join(';') : '');   // geometry in the key: a redrawn line must not show its old crop
  let c = crops.get(ck);
  if (!c) { try { c = await V.crop(id, w); } catch (e) { c = null; } if (c) crops.set(ck, c); if (crops.size > 40) crops.delete(crops.keys().next().value); }
  if (selObj !== id || !document.contains(box)) return;
  if (!c) { box.classList.add('nocrop'); box.innerHTML = `<button class="btn sm" data-act="showObj">${icon('search')}${esc(t('rv.noCrop'))}</button>`; box.firstChild.onclick = () => V.focus(id); return; }
  box.replaceChildren(c); c.style.animation = 'fade-in var(--dur-2) var(--ease)';
  c.title = t('rv.cropTip'); c.style.cursor = 'zoom-in'; c.onclick = () => V.focus(id);
}

// smart read: a partly legible value ("TI-10?7") gets ranked readings. Each ? is filled with a digit; fills that would
// duplicate an existing value in the column are dropped; the rest rank by a loop number another item already uses
// (strong), then by how close the number sits to numbers used on the same sheet. Only ever offered: the reviewer applies it.
function guesses(h, col) {
  const v = String(M.eff(h.ref, col) ?? '').trim(), q = (v.match(/\?/g) || []).length;
  if (!q || q > 2 || !/\d/.test(v.replace(/\?/g, ''))) return [];
  const list = M.listOf[h.ref], sheet = M.sheetOf(h.ref) || h.sheet, taken = new Set(), loops = new Map(), near = [];
  for (const id in M.rowOf) {
    const x = String(M.eff(id, col) ?? M.name(id) ?? '').trim(), n = /(\d{2,})\D*$/.exec(x)?.[1];
    if (M.listOf[id] === list && id !== h.ref) taken.add(x);
    if (n && id !== h.ref && !x.includes('?')) { loops.has(n) || loops.set(n, x); if (M.sheetOf(id) === sheet) near.push([+n, n.length, x]); }
  }
  const out = [];
  for (let i = 0; i < 10 ** q; i++) {
    const d = String(i).padStart(q, '0'); let k = 0; const c = v.replace(/\?/g, () => d[k++]);
    if (taken.has(c)) continue;
    const n = /(\d{2,})\D*$/.exec(c)?.[1]; if (!n) continue;
    const loop = loops.get(n), best = near.filter(z => z[1] === n.length).sort((a, b) => Math.abs(a[0] - n) - Math.abs(b[0] - n))[0];
    const dist = best ? Math.abs(best[0] - n) : 1e9;
    out.push({v: c, score: (loop ? 0 : 1e6) + dist, why: loop ? t('rv.guessLoop', {t: loop}) : best && dist <= 5 ? t('rv.guessNear', {t: best[2]}) : t('rv.guessFree')});
  }
  return out.sort((a, b) => a.score - b.score).slice(0, 3);
}
const guessHtml = (h, col) => { const g = guesses(h, col); return g.length ? `<div class="guesses"><span class="small muted">${icon('search')}${esc(t('rv.guess'))}</span>
  ${g.map((x, i) => `<button type="button" class="guess${i ? '' : ' top'}" data-act="guess" data-arg="${esc(x.v)}" data-h="${esc(h.id)}" data-col="${esc(col)}" data-why="${esc(x.why)}"><b class="mono">${esc(x.v)}</b><span>${esc(x.why)}</span></button>`).join('')}</div>` : ''; };

// format check for an inferred value: compare its shape (digit -> 9, letter -> A) with the shapes the same column already
// uses in that list. Only a warning: the value is never changed and the decision is never blocked.
const shape = v => String(v).trim().replace(/[0-9]/g, '9').replace(/[A-Za-z]/g, 'A');
function fmtCheck(hid) {
  const h = M.holdBy(hid), out = $(`#vh-${CSS.escape(hid)}`), v = $(`#v-${CSS.escape(hid)}`)?.value.trim(), col = $(`#f-${CSS.escape(hid)}`)?.value;
  if (!out) return; out.className = 'fmt'; out.textContent = '';
  const list = M.listOf[h?.ref]; if (!v || !col || !list) return;
  const seen = new Map();
  for (const r of app.D.lists[list].rows) { const x = String(r[col] ?? '').trim(); if (x && x !== 'HOLD') { const s = shape(x); seen.has(s) || seen.set(s, x); } }
  if (seen.size < 1 || seen.size > 12) return;   // nothing to compare with, or a free-text column
  const dup = app.D.lists[list].rows.some(r => (r.id || r.line_id) !== h.ref && String(M.eff(r.id || r.line_id, col) ?? '').trim() === v) && col !== 'line_no';
  if (seen.has(shape(v)) && !dup) { out.className = 'fmt ok'; out.textContent = t('rv.fmtOk'); return; }
  out.className = 'fmt warn';
  out.textContent = dup ? t('rv.fmtDup', {v, c: col}) : t('rv.fmtOdd', {c: col, ex: [...seen.values()].slice(0, 3).join(', ')});
}

function flyXY(a, sheet) {
  const [x, y] = a.split(',').map(Number), r = 260;
  V.flyTo(x - r, y - r, x + r, y + r, {sheet: sheet || V.sheet?.id}); setTimeout(() => V.ping(x, y), 420);
}

// your day so far: decisions today, time on them, pace, and how many days in a row you have decided something here
function myStats() {
  const mine = app.confirmed.filter(e => e.type === 'decide' && e.by === app.me.user), day = d => new Date(d).toDateString(), today = day(Date.now());
  const td = mine.filter(e => day(e.at) === today); if (!td.length) return '';
  const mins = Math.max(1, Math.round((Date.parse(td.at(-1).at) - Date.parse(td[0].at)) / 6e4)), pace = Math.round(td.length / mins * 60);
  const days = new Set(mine.map(e => day(e.at))); let streak = 0; for (let d = new Date(); days.has(d.toDateString()); d.setDate(d.getDate() - 1)) streak++;
  const hrs = Array(24).fill(0); td.forEach(e => hrs[new Date(e.at).getHours()]++); const top = Math.max(...hrs);
  return `<div class="mystats"><span class="eyebrow">${esc(t('ms.title'))}</span>
    <div class="ms-row"><div><b class="num">${td.length}</b><span>${esc(t('ms.decided'))}</span></div><div><b class="num">${mins}</b><span>${esc(t('ms.min'))}</span></div>
      <div><b class="num">${mins >= 10 ? pace : '—'}</b><span>${esc(t('ms.pace'))}</span></div><div><b class="num">${streak}</b><span>${esc(t('ms.streak'))}</span></div></div>
    <div class="ms-hours" aria-hidden="true">${hrs.map((n, h) => `<i style="--h:${n ? Math.max(12, 100 * n / top) : 4}%" class="${n ? 'on' : ''}" title="${h}:00 · ${n}"></i>`).join('')}</div></div>`;
}

// off-page continuation: the partner connector of this connector, or of a connector on this object's line;
// W follows it to the other sheet and selects the line that carries on there
function contOf(id) {
  if (!id) return null;
  if (M.link[id]) return M.link[id];
  const on = M.linesAt[id] || [], run = M.D.runs[id] || (on.length === 1 ? M.D.runs[on[0]] || [] : []);
  return run.map(n => M.link[n]).find(Boolean) || null;
}
const lineThrough = p => Object.keys(M.D.runs).find(l => M.D.runs[l].includes(p));
function follow() {
  const p = contOf(focusObj || selObj); if (!p) return;
  const l = lineThrough(p); selectObj(l && M.shapeOf[l] ? l : p);
  const sh = M.shapeOf[p]; if (!sh) return;
  const cx = Math.round(sh.pts.reduce((a, q) => a + q[0], 0) / sh.pts.length), cy = Math.round(sh.pts.reduce((a, q) => a + q[1], 0) / sh.pts.length);
  setTimeout(() => V.ping(cx, cy), 500);   // mark where the line arrives
}

// ---------- trace: the piping system around the selection. Lines and the inline items on them (valves, instruments,
// off-page connectors and their partners on other sheets) are followed; equipment ends the walk, so a trace from a
// valve stops at the vessels and pumps around it, like a test-package boundary. Review aid only: nothing is changed.
function traceFrom(id) {
  const lines = new Set(), items = new Set(), ends = new Set(), todo = [];
  const node = n => { if (items.has(n)) return; items.add(n);
    if (M.listOf[n] === 'equipment' && n !== id) { ends.add(n); return; }
    for (const l of M.linesAt[n] || []) todo.push(l); if (M.link[n]) node(M.link[n]); };
  if (M.D.runs[id]) todo.push(id); else { node(id); if (!todo.length) { const l = nearLine(id); if (l) todo.push(l); } }
  while (todo.length) { const l = todo.pop(); if (lines.has(l)) continue; lines.add(l); for (const n of M.D.runs[l] || []) node(n); }
  return {from: id, lines, items, ends: [...ends]};
}
// an item tied in by position only (an instrument bubble on a line): the line passing within 120 px of its centre
function nearLine(id) {
  const s = M.shapeOf[id]; if (!s) return null;
  const cx = s.pts.reduce((a, p) => a + p[0], 0) / s.pts.length, cy = s.pts.reduce((a, p) => a + p[1], 0) / s.pts.length;
  const seg = (p, q) => { const dx = q[0] - p[0], dy = q[1] - p[1], L = dx * dx + dy * dy || 1, u = Math.max(0, Math.min(1, ((cx - p[0]) * dx + (cy - p[1]) * dy) / L)); return Math.hypot(p[0] + u * dx - cx, p[1] + u * dy - cy); };
  let best = null, bd = 120;
  for (const l in M.D.runs) { const ls = M.shapeOf[l]; if (!ls || ls.sheet !== s.sheet) continue;
    for (let i = 1; i < ls.pts.length; i++) { const d = seg(ls.pts[i - 1], ls.pts[i]); if (d < bd) { bd = d; best = l; } } }
  return best;
}
function trace(on = !traced) {
  const id = focusObj || selObj;
  if (!on || !id) { traced = null; paint(); renderBanner(); return; }
  traced = traceFrom(id);
  if (!traced.lines.size) { traced = null; toast(t('rv.traceNone', {o: M.name(id)})); return; }
  paint(); renderBanner();
  const pts = [...traced.lines, ...traced.items].map(x => M.shapeOf[x]).filter(s => s && s.sheet === V.sheet?.id).flatMap(s => s.pts);
  if (pts.length) V.flyTo(Math.min(...pts.map(p => p[0])), Math.min(...pts.map(p => p[1])), Math.max(...pts.map(p => p[0])), Math.max(...pts.map(p => p[1])), {maxK: .3, minK: .04});
}
const traceHtml = () => { if (!traced) return '';
  const other = [...new Set([...traced.lines].map(l => M.shapeOf[l]?.sheet).filter(s => s && s !== V.sheet?.id))];
  const open = [...traced.items, ...traced.lines].reduce((n, x) => n + M.holdsOf(x).filter(h => M.hstate(h) === 'open').length, 0);
  return `<div class="banner trace">${icon('link')}<div class="grow"><b>${esc(t('rv.traced', {l: traced.lines.size, i: traced.items.size - traced.ends.length}))}</b>
    <span class="small">${esc(t('rv.traceOpen', {n: open}))}${other.length ? ' · ' + esc(t('rv.traceOther', {s: other.join(', ')})) : ''}</span>
    ${traced.ends.length ? `<div class="row wrap"><span class="small muted">${esc(t('rv.traceEnds'))}</span>${traced.ends.map(e => `<button type="button" class="chip click" data-act="go" data-arg="${esc(e)}">${esc(M.name(e))}</button>`).join('')}</div>` : ''}</div>
    <button class="btn sm ghost icon" data-act="untrace" aria-label="${esc(t('common.close'))}" title="${esc(t('common.close'))} (B)">${icon('x')}</button></div>`; };

// ---------- while you were away: what teammates did in this job since your last visit, grouped by person, on arrival.
// First visit: nothing (no baseline). Decisions you were there to see live are not news (seen is kept up to date).
function awayDigest() {
  const k = 'seen:' + app.job, last = ls.get(k, null); ls.set(k, app.seq);
  if (last === null) return null;
  const evs = app.confirmed.filter(e => e.seq > last && e.by && e.by !== app.me.user && !['import', 'system'].includes(e.by) && !['rebase', 'writeback', 'rollback'].includes(e.type));
  if (!evs.length) return null;
  const people = new Map(), me = app.me.user.toLowerCase();
  for (const e of evs) { const p = people.get(e.by) || people.set(e.by, {name: e.name || e.by, n: {}}).get(e.by), k2 = e.type === 'decide' ? 'decide' : e.type;
    p.n[k2] = (p.n[k2] || 0) + 1; }
  const holds = [...new Set(evs.map(e => e.type === 'flag' ? e.target : M.holdBy(e.target) ? e.target : null).filter(Boolean))];
  const mentions = evs.filter(e => e.type === 'comment' && [...(e.data?.text || '').matchAll(/(^|\s)@([\w.-]+)/g)].some(m => m[2].toLowerCase() === me));   // same rule as mentionHtml
  return {since: evs[0].at, people: [...people.entries()], holds, mentions};
}
function showAway(dg) {
  $('#away')?.remove();
  const KEYS = ['decide', 'comment', 'flag', 'edit', 'verify', 'assign', 'markup.save', 'check'];
  const d = el(`<section class="away" id="away" role="region" aria-label="${esc(t('aw.title'))}">
    <div class="row between"><div><b>${esc(t('aw.title'))}</b><span class="small muted"> · ${esc(t('aw.since', {t: ago(dg.since)}))}</span></div>
      <button class="btn sm ghost icon" data-act="awOff" aria-label="${esc(t('common.close'))}">${icon('x')}</button></div>
    ${dg.people.map(([u, p]) => `<div class="aw-p">${avatar(u, 'sm')}<b>${esc(p.name)}</b><span class="aw-n">${KEYS.filter(k => p.n[k]).map(k => `<span class="chip">${esc(t('aw.' + k, {n: p.n[k]}))}</span>`).join('')}</span></div>`).join('')}
    ${dg.mentions.map(e => `<button type="button" class="aw-m" data-act="awGo" data-arg="${esc(e.target)}"><mark class="mention me">@${esc(app.me.user)}</mark><span class="ellipsis">${esc(e.name)}: ${esc(e.data.text)}</span>${icon('chevron')}</button>`).join('')}
    <div class="row"><span class="spacer"></span>${dg.holds.length ? `<button class="btn sm primary" data-act="awShow">${icon('eye')}${esc(t('aw.show', {n: dg.holds.length}))}</button>` : ''}<button class="btn sm" data-act="awOff">${esc(t('aw.ok'))}</button></div></section>`);
  delegate(d, {awOff: () => d.remove(),
    awGo: id => { d.remove(); M.holdBy(id) ? selectHold(id) : M.rowOf[id] && selectObj(id); },
    awShow: () => {   // ripple every affected hold on the sheet in view, one after another
      const hs = dg.holds.map(id => M.holdBy(id)).filter(h => h?.xy && h.sheet === V.sheet?.id);
      if (hs.length) { const xs = hs.map(h => h.xy[0]), ys = hs.map(h => h.xy[1]); V.flyTo(Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys), {maxK: .25, minK: .04}); }
      hs.forEach((h, i) => setTimeout(() => V.ping(...h.xy), 500 + i * 160));
      const other = dg.holds.length - hs.length; if (other) toast(t('aw.other', {n: other}));
      d.remove(); }});
  $('#canvas').append(d);
}

// ---------- sprint: a timed goal (N decisions in M minutes) with a live ring and countdown; kept per job across reloads.
// Counts your own decisions in this job since the start; celebrates the goal, summarises honestly when time runs out.
const SPRINTS = [[10, 15], [20, 30], [40, 60]];
const sprint = () => { const s = ls.get('sprint:' + app.job, null); return s && s.user === app.me.user ? s : null; };
const sprintDone = s => app.confirmed.filter(e => e.type === 'decide' && e.by === app.me.user && Date.parse(e.at) >= s.start).length;
function sprintMenu(btn) {
  const s = sprint();
  menu(btn, s ? [{label: t('sp.running', {n: sprintDone(s), g: s.goal})}, {text: t('sp.stop'), icon: 'x', act: () => { ls.set('sprint:' + app.job, null); sprintTick(); }}]
    : [{label: t('sp.title')}, ...SPRINTS.map(([g, m]) => ({text: t('sp.preset', {g, m}), icon: 'play', act: () => { ls.set('sprint:' + app.job, {user: app.me.user, start: Date.now(), goal: g, mins: m}); sprintTick(); toast(t('sp.go', {g, m}), {kind: 'ok'}); }}))]);
}
function sprintTick() {
  const b = $('#fab-sprint'); if (!b || !app.job) return;
  const s = sprint();
  const put = (cls, title) => { if (b.className !== cls) b.className = cls; if (b.title !== title) b.title = title; };   // write only what changed: a rewrite every second restarts hover and drops clicks
  if (!s) { const h = `${icon('play')}<span>${esc(t('sp.short'))}</span>`; put('fab-sprint', t('sp.title')); b.style.removeProperty('--fill'); if (b.dataset.h !== h) { b.dataset.h = h; b.innerHTML = h; } return; }
  const n = sprintDone(s), left = s.start + s.mins * 6e4 - Date.now(), p = Math.min(1, n / s.goal), C = 2 * Math.PI * 9;
  if (n >= s.goal || left <= 0) {   // finished: one summary, then back to idle
    ls.set('sprint:' + app.job, null);
    const mins = Math.max(1, Math.round((Math.min(Date.now(), s.start + s.mins * 6e4) - s.start) / 6e4));
    if (n >= s.goal) { burst(120); toast(t('sp.won', {n, m: mins}), {kind: 'ok', timeout: 9000}); } else toast(t('sp.timeUp', {n, g: s.goal, m: s.mins, p: Math.round(n / s.mins * 60)}), {timeout: 9000});
    return sprintTick();
  }
  const mm = Math.floor(left / 6e4), ss = Math.floor(left / 1000) % 60;
  put('fab-sprint on' + (left < 6e4 ? ' late' : '') + (Date.now() - s.start < 1500 ? ' go' : ''), t('sp.running', {n, g: s.goal}));   // 'go': the fill sweeps in from the left once, at the start
  b.style.setProperty('--fill', (1 - left / (s.mins * 6e4)).toFixed(4));   // the primary-colour fill grows left to right with the time used
  const h = `<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" class="r-bg"/><circle cx="12" cy="12" r="9" class="r-fg" stroke-dasharray="${C}" stroke-dashoffset="${(C * (1 - p)).toFixed(1)}" transform="rotate(-90 12 12)"/></svg>
    <b class="num">${n}/${s.goal}</b><span class="num">${mm}:${String(ss).padStart(2, '0')}</span>`;
  if (b.dataset.h !== h) { b.dataset.h = h; b.innerHTML = h; }
}

// ---------- focus mode: panes away, drawing fills the screen, one hold at a time in a dock at the bottom
function setZen(on) {
  if (zen === on) return;
  const ws = ctx?.shell.ws; if (!ws) return;
  zen = on; ws.classList.toggle('zen', on);
  $('#zen-exit')?.remove();
  if (on) { const b = el(`<button type="button" class="zen-exit" id="zen-exit">${icon('x')}<span>${esc(t('zen.off'))}</span><kbd>Esc</kbd></button>`); b.onclick = () => setZen(false); $('#canvas').append(b); }   // always in view, whatever the window height
  if (on) toast(t('zen.hint'), {kind: 'ok', timeout: 3500});
  renderDock();
  if (!on) return;   // leaving: nothing scheduled (an open Infer box or the next view must not be disturbed)
  const h = selHold && ['open', 'defer'].includes(M.hstate(M.holdBy(selHold))) ? M.holdBy(selHold) : visibleHolds().find(x => M.hstate(x) === 'open') || M.allHolds().find(x => M.hstate(x) === 'open');
  setTimeout(() => { if (zen && (h || selHold)) selectHold(h ? h.id : selHold); }, 60);   // after the canvas has taken the panes' width
}
function renderDock() {
  let d = $('#dock');
  if (!zen) { d?.remove(); return; }
  if (!d) { d = el('<div class="dock" id="dock" role="region"></div>'); $('#canvas').append(d);
    delegate(d, {xy: (a, b) => flyXY(a, b.dataset.sheet), sim: () => stepSimilar(), dk: a => a === 'infer' ? (setZen(false), $(`#i-${CSS.escape(selHold)}`) && ($(`#i-${CSS.escape(selHold)}`).hidden = false, $(`#v-${CSS.escape(selHold)}`).focus())) : decide(selHold, a), zenOff: () => setZen(false), zenNext: () => step(1)});
    d.addEventListener('input', e => { if (e.target.id === 'dock-n' && selHold) { if (e.target.value) drafts.set(selHold, e.target.value); else drafts.delete(selHold); } }); }
  d.setAttribute('aria-label', t('zen.on'));
  const g = M.gate(), h = selHold && M.holdBy(selHold), st = h && M.hstate(h), live = h && (st === 'open' || st === 'defer'), dec = h && app.S.holds[h.id];
  const bar = `<div class="dock-prog" style="--p:${g.total ? (100 * g.closed / g.total).toFixed(1) : 100}%"></div>`;
  const close = `<button class="btn sm ghost icon" data-act="zenOff" title="${esc(t('zen.off'))} (Z)" aria-label="${esc(t('zen.off'))}">${icon('x')}</button>`;
  if (!g.open && !live) { d.innerHTML = `${bar}<div class="dock-h"><b>${esc(t('rv.doneTitle'))}</b><span class="spacer"></span>${close}</div><p class="small muted">${esc(t('rv.doneText'))}</p>`; return; }
  if (!h) { const o = selObj && M.rowOf[selObj]; d.innerHTML = `${bar}<div class="dock-h">${o ? tagHtml(selObj, 'dock-tag ellipsis') : `<span class="small muted">${esc(t('zen.none'))}</span>`}<span class="spacer"></span>${close}</div>
    <div class="dock-row"><span class="small muted grow">${esc(o ? t('zen.objNote', {n: M.holdsOf(selObj).filter(x => ['open', 'defer'].includes(M.hstate(x))).length}) : t('zen.pick'))}</span><button class="btn primary" data-act="zenNext">${esc(t('rv.nextHold'))}<kbd>J</kbd></button></div>`; return; }
  d.innerHTML = `${bar}<div class="dock-h"><b class="mono">${esc(h.id)}</b>${tagHtml(h.ref, 'dock-tag ellipsis')}<span class="chip">${esc(h.category)}</span><span class="chip st-${st}">${esc(t('st.' + st))}</span>
      <span class="spacer"></span><span class="small muted num">${esc(t('zen.left', {n: g.open}))}</span>${close}</div>
    <div class="dock-reason">${reasonHtml(h.reason, h.sheet)}</div>${live ? simHtml(h) : ''}
    ${live ? `<div class="dock-row"><input class="input" id="dock-n" placeholder="${esc(t('rv.notePh'))}" value="${esc(dec?.note || drafts.get(h.id) || '')}" autocomplete="off">
      <button class="btn ok" data-act="dk" data-arg="accept">${icon('check')}${esc(t('dec.accept'))}<kbd>A</kbd></button>
      <button class="btn" data-act="dk" data-arg="infer">${esc(t('dec.infer'))}…<kbd>I</kbd></button>
      <button class="btn danger" data-act="dk" data-arg="reject">${esc(t('dec.reject'))}<kbd>R</kbd></button>
      <button class="btn" data-act="dk" data-arg="defer">${esc(t('dec.defer'))}<kbd>D</kbd></button></div>`
    : `<div class="dock-row"><span class="small muted grow">${esc(t('rv.decidedBy', {d: t('dec.' + dec.d), who: dec.by, when: ago(dec.at)}))}</span><button class="btn primary" data-act="zenNext">${esc(t('rv.nextHold'))}<kbd>J</kbd></button></div>`}`;
}

// ---------- keyboard
function keys() {
  const G = t('help.review'), W = () => ctx.shell.current?.key === 'review';
  const curHold = () => selHold && M.holdBy(selHold);
  const open = () => { const h = curHold(); return h && (M.hstate(h) === 'open' || M.hstate(h) === 'defer') ? h : null; };
  return [
    bind('j', e => e.shiftKey ? stepSimilar() : step(1), {group: G, desc: t('k.next'), when: W}),
    bind('k', () => step(-1), {group: G, desc: t('k.prev'), when: W}),
    bind('a', () => open() && decide(selHold, 'accept'), {group: G, desc: t('dec.accept'), when: W}),
    bind('r', () => open() && decide(selHold, 'reject'), {group: G, desc: t('dec.reject'), when: W}),
    bind('d', () => open() && decide(selHold, 'defer'), {group: G, desc: t('dec.defer'), when: W}),
    bind('z', () => setZen(!zen), {group: G, desc: t('zen.on'), when: W}),
    bind('w', () => follow(), {group: G, desc: t('k.follow'), when: W}),
    bind('b', () => { trace(); renderInsp(true); }, {group: G, desc: t('k.trace'), when: W}),
    bind('i', () => { if (!open()) return; if (zen) setZen(false); tab = 'review'; renderInsp(true); const b = $(`#i-${CSS.escape(selHold)}`); if (b) { b.hidden = false; $(`#v-${CSS.escape(selHold)}`).focus(); } }, {group: G, desc: t('dec.infer'), when: W}),
    bind('u', () => curHold() && app.S.holds[selHold] && emit([{type: 'clear', target: selHold}], {label: `${selHold} ${t('rv.reopen')}`}), {group: G, desc: t('rv.reopen'), when: W}),
    bind('v', () => isLead() && curHold() && emit([{type: app.S.verified[selHold] ? 'unverify' : 'verify', target: selHold}], {label: t('rv.verify')}), {group: G, desc: t('rv.verify'), when: () => W() && isLead()}),
    bind('e', () => { if (!selObj) return; tab = 'data'; renderInsp(); $('#ib input[data-col]')?.focus(); }, {group: G, desc: t('k.edit'), when: W}),
    bind('f', () => selObj && flag(selObj), {group: G, desc: t('rv.flag'), when: W}),
    bind('g', () => toggleEdit(), {group: G, desc: t('k.geom'), when: W}),
    bind('delete', () => editing && selObj && deleteObject(selObj), {group: G, desc: t('k.delObj'), when: () => W() && !selMk && editing && selObj}),
    bind('c', () => { tab = 'review'; renderInsp(true); $('#cmt')?.focus(); }, {group: G, desc: t('rv.addComment'), when: W}),
    bind('n', () => { (zen ? $('#dock-n') : $(`#n-${CSS.escape(selHold || '')}`))?.focus(); }, {group: G, desc: t('k.note'), when: W}),
    bind('m', () => selObj && toggleCheck([selObj]), {group: G, desc: t('k.check'), when: W}),
    bind('x', () => { const id = F().mode === 'check' ? selObj : selHold; id && togglePick(id); }, {group: G, desc: t('rv.pick'), when: W}),
    bind('/', () => $('#q-search')?.focus(), {group: G, desc: t('rv.search'), when: W}),
    bind('shift+j', () => {}, {group: G, desc: t('k.sim'), when: () => false}),
    bind('shift+drag', () => {}, {group: G, desc: t('k.lasso'), when: () => false}),   // help-sheet entry only   // help-sheet entry only; Shift+J arrives as 'j'
    bind(['delete', 'backspace'], () => selMk && delMarkup(selMk), {group: G, desc: t('k.mkDelete'), when: () => W() && selMk}),
    bind('escape', () => { if (V.tool) return V.setTool(null); if (zen) return setZen(false); if (editing) { editing = false; paint(); return renderInsp(true); } if (traced) { trace(false); return renderInsp(true); } if (picked.size) { picked.clear(); refreshQueue(); } else { selHold = selObj = focusObj = selMk = null; present(null); history.replaceState(null, '', ctx.jobHash('review')); refreshQueue(); paint(); renderInsp(); } }, {group: G, desc: t('k.clear'), when: W}),
    bind(['+', '='], () => V.zoomBy(1.6), {group: t('help.view'), desc: t('v.zoomIn'), when: () => ctx.shell.current?.mod.workspace}),
    bind('-', () => V.zoomBy(1 / 1.6), {group: t('help.view'), desc: t('v.zoomOut'), when: () => ctx.shell.current?.mod.workspace}),
    bind('0', () => V.fit(), {group: t('help.view'), desc: t('v.fit'), when: () => ctx.shell.current?.mod.workspace}),
    bind('h', () => V.peek(true), {group: t('help.view'), desc: t('k.peek'), when: () => ctx.shell.current?.mod.workspace}),
    bind('t', () => app.D.sheets.length > 1 && V.thumbs(), {group: t('help.view'), desc: t('v.thumbs'), when: () => ctx.shell.current?.mod.workspace}),
    bind('p', async () => { if (!V.xhOn) return V.crosshair(true); const p = V.xhPt; if (!p) return;   // P: guides on; again: copy the point
      const s = `(${p[0]},${p[1]})`; try { await navigator.clipboard.writeText(s); toast(t('v.xhCopied', {p: s}), {kind: 'ok'}); } catch { toast(t('sh.failed'), {kind: 'err'}); } },
      {group: t('help.view'), desc: t('v.xhair'), when: () => ctx.shell.current?.mod.workspace}),
    bind('l', () => V.loupe(), {group: t('help.view'), desc: t('v.loupe'), when: () => ctx.shell.current?.mod.workspace}),
    bind('o', () => V.toggleOverlays(), {group: t('help.view'), desc: t('k.overlays'), when: () => ctx.shell.current?.mod.workspace}),
    ...app.D.sheets.slice(0, 9).map((s, i) => bind(String(i + 1), () => { V.setSheet(s.id); paint(); }, {group: t('help.view'), desc: i ? null : t('k.sheet'), when: () => ctx.shell.current?.mod.workspace})),
  ];
}
