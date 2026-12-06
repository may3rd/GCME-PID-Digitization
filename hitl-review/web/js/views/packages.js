// Test packages: pick pipe sections (line numbers or clicks on the drawing), see limits on the P&ID, export, report.
import {$, avatar, debounce, delegate, enc, esc, icon, safe, store as ls} from '../util.js';
import {t} from '../i18n.js';
import {app, emit} from '../store.js';
import {csvZip, download, xlsx} from '../lib/export.js';
import {confirmBox} from '../ui/modal.js';
import {toast} from '../ui/toast.js';
import {addMarkup} from './review.js';

export const COLORS = ['#0f8a7e', '#2f5bea', '#c2410c', '#7c3aed', '#be185d', '#15803d'];
const STATUS = ['draft', 'ready', 'issued'];
let ctx, M, V, cur = null, lq = '';
const seen = {};   // package id -> status last drawn, so a changed status chip can pop
// a status change redraws twice (local emit, then the server's echo): skip markup that did not change, so a running
// slide / pop is not replaced mid-flight (and the panel is not rebuilt under the cursor). pop-in marks do not count.
const put = (node, html) => { const k = html.replace(/\s?pop-in/g, ''); if (node._k === k) return; node._k = k; node.innerHTML = html; };
const swap = (...nodes) => nodes.forEach(n => { if (!n) return; n.classList.remove('swap'); void n.offsetWidth; n.classList.add('swap'); });   // replay the fade-in

export default {
  workspace: true,
  mount(c) {
    ctx = c; M = app.M; V = c.shell.viewer; cur = ls.get('pkg:' + app.job, null); lq = '';
    if (!pk() && app.S.packages.length) cur = app.S.packages[0].id;
    $('#rail').innerHTML = `<div class="rail-h"><div class="row between"><h4>${esc(t('pk.title'))}</h4><button class="btn sm primary" data-act="new">${icon('plus')}${esc(t('pk.new'))}</button></div></div><div id="pk-rail" style="flex:1;overflow:auto"></div>`;
    $('#insp').innerHTML = `<div class="insp-b" id="pk-insp"></div>`;
    delegate($('#rail'), {
      new: create, pick: id => { if (id === cur) return; cur = id; ls.set('pkg:' + app.job, id); draw(); swap($('#pk-edit'), $('#pk-insp')); fitPkg(); },
      status: s => save({status: s}), color: c => save({color: c}), grow, clear: () => save({lines: []}),
      del: async () => { const p = pk(); if (p && await confirmBox(t('pk.delTitle', {n: p.name}), t('pk.delText'), t('pk.delete'), 'danger solid')) { await emit([{type: 'package.delete', target: p.id}], {label: t('pk.delete')}); cur = app.S.packages[0]?.id || null; draw(); } },
    });
    $('#rail').addEventListener('change', e => {
      if (e.target.dataset.no !== undefined) setGroup(e.target.dataset.no, e.target.checked);
      if (e.target.id === 'pk-name') save({name: e.target.value.trim() || pk().name});
      if (e.target.id === 'pk-owner') save({owner: e.target.value.trim()});
    });
    $('#rail').addEventListener('input', debounce(e => { if (e.target.id === 'pk-lq') { lq = e.target.value.toLowerCase(); drawLines(); } }, 100));
    delegate($('#insp'), {
      xlsx: () => exp('xlsx'), zip: () => exp('zip'), json: () => exp('json'),
      report: () => ctx.go(ctx.jobHash('packages', `/${enc(cur)}/report`)),
      go: id => ctx.go(ctx.jobHash('review', `?obj=${enc(id)}`)),
      goLine: id => ctx.go(ctx.jobHash('review', `?line=${enc(id)}`)),
      goLineNo: no => ctx.go(ctx.jobHash('review', `?lineNo=${enc(no)}`)),
    });
    draw(); fitPkg();
  },
  markup: m => addMarkup(m),
  unmount() { V.setMarks([]); V.ov.style.removeProperty('--pk'); },
  on(what) { if (['state', 'remote', 'job'].includes(what)) { M = app.M; draw(); } },
  pick(x) {
    if (!x?.id || !M.D.runs[x.id]) return;
    if (!pk()) return toast(t('pk.createFirst'), {kind: 'err'});
    toggle(x.id);
  },
  info(x) {
    if (!x.id) return null;
    const p = pk(), inP = p?.lines.includes(x.id), other = owner(x.id);
    return `<b>${esc(M.name(x.id))}</b><div class="muted">${esc(x.id)}</div>${M.D.runs[x.id] ? `<div class="small" style="margin-top:4px">${esc(inP ? t('pk.clickRemove') : t('pk.clickAdd'))}${other && other.id !== p?.id ? ' · ' + esc(t('pk.inOther', {n: other.name})) : ''}</div>` : ''}`;
  },
};

const pk = () => app.S.packages.find(p => p.id === cur);
const owner = l => app.S.packages.find(p => p.id !== cur && (p.lines || []).includes(l));
const data = p => ({name: p.name, lines: p.lines || [], status: p.status || 'draft', color: p.color || COLORS[0], owner: p.owner || ''});
async function save(patch) { const p = pk(); if (!p) return; return emit([{type: 'package.save', target: p.id, data: {...data(p), ...patch}}], {label: t('pk.edit', {n: p.name})}); }

async function create() {
  const n = app.S.packages.length + 1, id = 'P' + Date.now().toString(36).toUpperCase();
  if (await emit([{type: 'package.save', target: id, data: {name: `TP-${String(n).padStart(3, '0')}`, lines: [], status: 'draft', color: COLORS[(n - 1) % COLORS.length], owner: app.me.name}}], {label: t('pk.new')})) {
    cur = id; ls.set('pkg:' + app.job, id); draw();
    setTimeout(() => $('#pk-name')?.select(), 50);
  }
}
function toggle(l) {
  const p = pk(), lines = [...(p.lines || [])], i = lines.indexOf(l);
  if (i >= 0) lines.splice(i, 1);
  else { lines.push(l); const o = owner(l); if (o) toast(t('pk.overlap', {l: M.name(l), n: o.name}), {kind: 'err'}); }
  save({lines});
}
function setGroup(no, on) {
  const p = pk(); if (!p) return;
  const ids = Object.keys(M.D.runs).filter(l => M.eff(l, 'line_no') === no);
  const lines = (p.lines || []).filter(l => !ids.includes(l)).concat(on ? ids : []);
  const clash = on ? ids.map(owner).find(Boolean) : null;
  if (clash) toast(t('pk.overlap', {l: no, n: clash.name}), {kind: 'err'});
  save({lines}).then(ok => ok && on && fitPkg());
}
function grow() {   // add every line touching the selection; does not pass through equipment
  const p = pk(); if (!p) return;
  const add = new Set(p.lines);
  for (const l of p.lines) for (const n of M.D.runs[l] || []) if (M.listOf[n] !== 'equipment') for (const m of M.linesAt[n] || []) add.add(m);
  const n = add.size - p.lines.length;
  save({lines: [...add]}).then(ok => { if (ok) { toast(t('pk.grown', {n})); fitPkg(); } });
}

// ---------- drawing
function limitMarks(p) {
  const L = new Set(p.lines), marks = [];
  const pathOf = id => M.shapeOf[id];
  const pkgPts = sheet => [...L].map(pathOf).filter(s => s && s.sheet === sheet).flatMap(s => s.pts);
  for (const lim of M.pkgLimits(p)) {
    if (lim.limit.startsWith('adjoining')) {
      for (const part of lim.detail.split(', ')) {
        const s = pathOf(part.split(' ')[0]); if (!s) continue;
        const pts = pkgPts(s.sheet), ends = [s.pts[0], s.pts.at(-1)];
        const d = e => Math.min(...pts.map(q => Math.hypot(q[0] - e[0], q[1] - e[1])), 1e9);
        const e = d(ends[0]) <= d(ends[1]) ? ends[0] : ends[1];
        marks.push({x: e[0], y: e[1], sheet: s.sheet, label: `${t('pk.limit')}: ${part}`});
      }
    } else {
      const s = pathOf(lim.at); if (!s) continue;
      const xs = s.pts.map(q => q[0]), ys = s.pts.map(q => q[1]);
      marks.push({x: (Math.min(...xs) + Math.max(...xs)) / 2, y: (Math.min(...ys) + Math.max(...ys)) / 2, sheet: s.sheet, label: `${t('pk.limit')}: ${lim.tag || lim.at} (${lim.limit})`});
    }
  }
  return marks;
}
function paint() {
  const p = pk(), {L, N} = p ? M.pkgNodes(p) : {L: new Set(), N: new Set()}, other = new Set(app.S.packages.filter(x => x.id !== cur).flatMap(x => x.lines || []));
  V.ov.style.setProperty('--pk', p?.color || COLORS[0]);
  V.paint(s => L.has(s.id) || (N.has(s.id) && M.listOf[s.id] !== 'equipment') ? 'pk' : other.has(s.id) ? 'pk-other' : '');
  V.setPins([], () => 'ok');
  V.setMarks(p ? limitMarks(p) : []);
  V.setMarkups(app.S.markups);
}
function fitPkg() {
  const p = pk(); if (!p?.lines.length) return;
  const sh = M.shapeOf[p.lines[0]]?.sheet;
  const pts = p.lines.map(l => M.shapeOf[l]).filter(s => s && s.sheet === sh).flatMap(s => s.pts);
  if (pts.length) V.flyTo(Math.min(...pts.map(q => q[0])), Math.min(...pts.map(q => q[1])), Math.max(...pts.map(q => q[0])), Math.max(...pts.map(q => q[1])), {sheet: sh, minK: .04, maxK: .4});
}

// ---------- panels
function draw() {
  paint();
  const p = pk(), list = app.S.packages;
  const st = x => x.status || 'draft', pop = x => seen[x.id] && seen[x.id] !== st(x) ? ' pop-in' : '';   // the selected row's highlight slides (data-slide, util.watchSegs)
  put($('#pk-rail'), `<div class="stack pk-list" id="pk-list" data-slide style="padding:12px">${list.map(x => `<button class="btn ghost" style="height:auto;padding:8px 12px;justify-content:flex-start" aria-pressed="${x.id === cur}" data-act="pick" data-arg="${esc(x.id)}">
      <span class="dot" style="background:${esc(x.color || COLORS[0])}"></span><span class="grow ellipsis" style="text-align:left"><b>${esc(x.name)}</b><span class="small faint"> · ${t('pk.sections', {n: (x.lines || []).length})}</span></span>
      <span class="chip ${x.status === 'issued' ? 'st-done' : x.status === 'ready' ? 'accent' : ''}${pop(x)}">${esc(t('pk.st.' + st(x)))}</span></button>`).join('')
    || `<div class="empty"><div class="e-ico">${icon('pkg')}</div><h4>${esc(t('pk.noneTitle'))}</h4><p>${esc(t('pk.none'))}</p></div>`}</div>
    ${p ? `<div class="stack lg" id="pk-edit" style="padding:12px;border-top:1px solid var(--border)">
      <label class="field"><span>${esc(t('pk.name'))}</span><input class="input" id="pk-name" value="${esc(p.name)}"></label>
      <div class="field"><span>${esc(t('pk.status'))}</span><div class="seg">${STATUS.map(s => `<button data-act="status" data-arg="${s}" aria-pressed="${(p.status || 'draft') === s}">${esc(t('pk.st.' + s))}</button>`).join('')}</div></div>
      <div class="field"><span>${esc(t('pk.colour'))}</span><div class="swatches">${COLORS.map(c => `<button class="swatch" style="background:${c}" data-act="color" data-arg="${c}" aria-pressed="${(p.color || COLORS[0]) === c}" aria-label="${c}"></button>`).join('')}</div></div>
      <label class="field"><span>${esc(t('pk.owner'))}</span><input class="input" id="pk-owner" value="${esc(p.owner || '')}"></label>
      <div class="row"><button class="btn sm" data-act="grow" title="${esc(t('pk.growTip'))}">${icon('plus')}${esc(t('pk.grow'))}</button><button class="btn sm" data-act="clear">${esc(t('pk.clear'))}</button><span class="spacer"></span><button class="btn sm ghost danger" data-act="del">${esc(t('pk.delete'))}</button></div>
      <div class="stack"><span class="eyebrow">${esc(t('pk.lines'))}</span><p class="small muted">${esc(t('pk.howto'))}</p>
        <div class="searchbox">${icon('search')}<input class="input sm" id="pk-lq" type="search" value="${esc(lq)}" placeholder="${esc(t('pk.lineSearch'))}"></div><div id="pk-lines" class="stack" style="gap:2px"></div></div></div>` : ''}`);
  drawLines(); drawInsp();
  for (const x of list) seen[x.id] = x.status || 'draft';
}
function drawLines() {
  const box = $('#pk-lines'), p = pk(); if (!box || !p) return;
  const L = new Set(p.lines), g = {};
  for (const l in M.D.runs) (g[M.eff(l, 'line_no') || 'HOLD'] ??= []).push(l);
  box.innerHTML = Object.keys(g).sort().filter(no => !lq || no.toLowerCase().includes(lq)).map(no => {
    const n = g[no].filter(l => L.has(l)).length, other = g[no].map(owner).find(Boolean);
    return no === 'HOLD' ? `<div class="small faint" style="padding:4px 0">${esc(t('pk.unnumbered', {a: n, b: g[no].length}))}</div>`
      : `<label class="check" style="padding:3px 0"><input type="checkbox" data-no="${esc(no)}" ${n === g[no].length ? 'checked' : ''} ${n && n < g[no].length ? 'data-partial="1"' : ''}>
        <span class="grow ellipsis mono" style="font-size:12px">${esc(no)}</span>${other ? `<span class="dot" style="background:${esc(other.color)}" title="${esc(t('pk.inOther', {n: other.name}))}"></span>` : ''}<span class="small faint num">${n}/${g[no].length}</span></label>`;
  }).join('');
  box.querySelectorAll('[data-partial]').forEach(x => (x.indeterminate = true));
}
function drawInsp() {
  const box = $('#pk-insp'), p = pk();
  if (!p) { box._k = null; box.innerHTML = `<div class="empty"><div class="e-ico">${icon('pkg')}</div><p>${esc(t('pk.pick'))}</p></div>`; return; }
  const sh = M.pkgSheets(p, {by: app.me.name}), lim = sh.at(-1).rows;
  if (!p.lines.length) { put(box, `<div class="stack"><span class="eyebrow">${esc(t('pk.title'))}</span><h3 class="row"><span class="dot" style="width:12px;height:12px;background:${esc(p.color)}"></span>${esc(p.name)}</h3></div><div class="empty pk-start"><div class="e-ico">${icon('pkg')}</div><h4>${esc(t('pk.startTitle'))}</h4><p>${esc(t('pk.startText'))}</p></div>`); return; }
  const holds = sh.slice(1).reduce((a, s) => a + s.rows.filter(r => r.status === 'HOLD').length, 0);
  const chips = s => s.rows.map(r => {
    const grouped = r.segments && r.line_no && !r.id && !r.line_id;
    const id = r.id || r.line_id || r.ref || '';
    const line = !grouped && M.listOf[id] === 'line';
    const act = grouped ? 'goLineNo' : line && r.line_id ? 'goLine' : 'go';
    const arg = grouped ? r.line_no : line ? (r.line_id || id) : id;
    const label = (line || grouped) ? (r.line_no || r.tag || id) : (r.tag || id);
    return `<button class="chip click" data-act="${act}" data-arg="${esc(arg)}" title="${esc(r.type || '')}">${esc(label)}${r.status === 'HOLD' ? ' ⚠' : ''}</button>`;
  }).join(' ');
  put(box, `<div class="stack"><span class="eyebrow">${esc(t('pk.title'))}</span><h3 class="row"><span class="dot" style="width:12px;height:12px;background:${esc(p.color)}"></span>${esc(p.name)}</h3>
      <div class="row small muted">${avatar(p.owner || p.by || '?', 'sm')}${esc(p.owner || '—')} · <span class="${seen[p.id] && seen[p.id] !== (p.status || 'draft') ? 'pop-in' : ''}">${esc(t('pk.st.' + (p.status || 'draft')))}</span> · ${esc(t('pk.sections', {n: p.lines.length}))}</div></div>
    ${(() => { const n = sh.slice(1, -1).reduce((a, x) => a + x.rows.length, 0), pc = n ? Math.round(100 * (n - holds) / n) : 0;
      return n ? `<div class="pk-meter"><div class="m-top"><span class="small muted">${esc(t('pk.meter'))}</span><b>${pc}%</b></div><div class="bar"><span class="b-done" style="width:${pc}%"></span></div><span class="small faint">${esc(t('pk.meterText', {c: n - holds, n}))}</span></div>` : ''; })()}
    ${holds ? `<div class="banner">${icon('warn')}<span>${esc(t('pk.holdsWarn', {n: holds}))}</span></div>` : ''}
    <div class="acts"><button class="btn primary" data-act="report" ${p.lines.length ? '' : 'disabled'}>${icon('print')}${esc(t('pk.report'))}</button>
      <button class="btn" data-act="xlsx" ${p.lines.length ? '' : 'disabled'}>${icon('download')}.xlsx</button><button class="btn" data-act="zip" ${p.lines.length ? '' : 'disabled'}>.csv</button><button class="btn" data-act="json" ${p.lines.length ? '' : 'disabled'}>.json</button></div>
    ${sh.slice(1, -1).map(s => `<div class="stack"><span class="eyebrow">${esc(s.name)} · ${s.rows.length}</span><div class="row wrap" style="gap:4px">${chips(s) || `<span class="small faint">—</span>`}</div></div>`).join('')}
    <div class="stack"><span class="eyebrow">${esc(t('pk.limits'))} · ${lim.length}</span>${lim.map(l => `<div class="row small"><span style="width:8px;height:8px;background:var(--danger);transform:rotate(45deg);flex:none"></span><b>${esc(l.tag || l.at)}</b><span class="muted ellipsis">${esc(l.limit)} · ${esc(l.detail)}</span></div>`).join('') || `<span class="small faint">—</span>`}</div>`);
}
function exp(kind) {
  const p = pk(), sh = M.pkgSheets(p, {by: app.me.name}), n = `${safe(app.job)}_${safe(p.name)}`;
  if (kind === 'xlsx') download(n + '.xlsx', xlsx(sh));
  if (kind === 'zip') download(n + '_csv.zip', csvZip(sh));
  if (kind === 'json') download(n + '.json', JSON.stringify({package: p.name, status: p.status, owner: p.owner, drawing: app.D.job.dwg, revision: app.D.job.revision, line_ids: p.lines,
    ...Object.fromEntries(sh.slice(1).map(s => [s.name, s.rows]))}, null, 1), 'application/json');
}
