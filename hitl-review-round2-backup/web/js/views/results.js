// Results: consolidated lists (delivered + review), review sheets, changes since baseline; exports.
import {$, delegate, enc, esc, icon, ink, safe, store as ls} from '../util.js';
import {t} from '../i18n.js';
import {app} from '../store.js';
import {rid} from '../lib/rules.js';
import {csv, csvZip, download, xlsx} from '../lib/export.js';
import {api} from '../api.js';
import {toast} from '../ui/toast.js';

let ctx, root, tab, q = '', st = '', diff = null;
const LIMIT = 600;

export default {
  mount(c) {
    ctx = c; tab = ls.get('rtab', 'equipment'); q = ''; st = '';
    root = document.createElement('div'); root.className = 'results page'; c.main.append(root);
    root.innerHTML = `<div class="toolbar">
        <div class="grow"><h3>${esc(t('rs.title'))}</h3></div>
        <div class="searchbox" style="width:260px">${icon('search')}<input class="input" id="rs-q" type="search" placeholder="${esc(t('rs.search'))}"></div>
        <label class="check"><input type="checkbox" id="rs-ex" ${ls.get('exRej', true) ? 'checked' : ''}>${esc(t('rs.exclude'))}</label>
        <span class="divider-v"></span>
        <span class="chip ${app.M.gate().code === 'open' ? 'st-open' : 'st-done'}" id="rs-stamp"></span>
        <button class="btn" data-act="csv">${icon('download')}${esc(t('rs.csv'))}</button>
        <button class="btn" data-act="zip">${esc(t('rs.zip'))}</button>
        <button class="btn" data-act="json">JSON</button>
        <button class="btn" data-act="hsheet" title="${esc(t('hp.tip'))}">${icon('print')}${esc(t('hp.btn'))}</button>
        <button class="btn primary" data-act="xlsx">${icon('download')}${esc(t('rs.xlsx'))}</button>
      </div><div id="rs-ready"></div><div class="subtabs tabs" role="tablist" id="rs-tabs"></div><div class="row" id="rs-chips" style="padding:8px 16px;gap:8px;flex-wrap:wrap"></div><div class="tablewrap" id="rs-body"></div>`;
    $('#rs-q').oninput = e => { q = e.target.value.toLowerCase(); body(); };
    $('#rs-ex').onchange = e => { ls.set('exRej', e.target.checked); draw(); };
    delegate(root, {
      hsheet: () => import('../ui/holdsheet.js').then(m => m.holdSheet(c.shell.viewer)),
      tab: k => { tab = k; ls.set('rtab', k); draw(); },
      st: k => { st = k; body(); },
      go: id => c.go(c.jobHash('review', (id.match(/^[HR]\w*\d/) && app.M.holdBy(id) ? '?hold=' : '?obj=') + enc(id))),
      csv: () => { const s = current(); if (s) download(fname(s.name, 'csv'), csv(s)); },
      xlsx: () => download(fname('reviewed_lists', 'xlsx'), xlsx(sheets())),
      zip: () => download(fname('reviewed_lists_csv', 'zip'), csvZip(sheets())),
      json: () => download(fname('reviewed', 'json'), JSON.stringify({job: app.D.job, gate: app.M.gate(), exported_by: app.me.name, exported: new Date().toISOString(),
        lists: Object.fromEntries(sheets().map(s => [s.name, s.rows]))}, null, 1), 'application/json'),
    });
    root.addEventListener('click', e => { const tr = e.target.closest('tr[data-id]'); if (tr && !tr.dataset.id.startsWith('MK')) ctx.go(ctx.jobHash('review', (app.M.holdBy(tr.dataset.id) ? '?hold=' : '?obj=') + enc(tr.dataset.id))); });
    diff = null; api(`job/${enc(app.job)}/diff`).then(d => { diff = d; if (tab === 'diff') draw(); }).catch(() => {});
    draw();
  },
  unmount() { root?.remove(); },
  on(what) { if (['state', 'remote', 'job'].includes(what)) draw(); if (what === 'event') api(`job/${enc(app.job)}/diff`).then(d => { diff = d; if (tab === 'diff') draw(); }).catch(() => {}); },
};

const sheets = () => app.M.resultSheets(ls.get('exRej', true));
const current = () => sheets().find(s => s.key === tab);
const fname = (what, ext) => `${safe(app.job)}_${safe(what)}_${app.M.gate().code === 'open' ? 'DRAFT' : 'FINAL'}.${ext}`;
function draw() {
  const sh = sheets(); if (!sh.some(s => s.key === tab) && tab !== 'diff') tab = sh[0].key;
  $('#rs-tabs').innerHTML = sh.map(s => `<button class="tab" role="tab" data-act="tab" data-arg="${s.key}" aria-selected="${s.key === tab}">${esc(t('list.' + s.key) === 'list.' + s.key ? s.name : t('list.' + s.key))}<span class="count">${s.rows.length}</span></button>`).join('')
    + (app.D.job.writable ? `<button class="tab" role="tab" data-act="tab" data-arg="diff" aria-selected="${tab === 'diff'}">${esc(t('rs.diff'))}</button>` : '');
  requestAnimationFrame(() => ink($('#rs-tabs')));
  const g = app.M.gate(), pc = g.total ? Math.round(100 * g.closed / g.total) : 100;
  $('#rs-ready').innerHTML = `<div class="ready ${g.code}"><div class="grow"><b>${esc(t('rs.ready.' + g.code))}</b><span class="small">${esc(t('rs.readyText.' + g.code, {n: g.open + g.defer}))}</span></div>
    <div class="bar" style="width:160px"><span class="b-done" style="width:${pc}%"></span></div><b>${pc}%</b>
    ${g.open ? `<button class="btn primary" data-act="review">${esc(t('rv.missionGo'))}</button>` : ''}</div>`;
  $('#rs-stamp').textContent = t(g.code === 'open' ? 'rs.draft' : 'rs.final');
  body();
}
function body() {
  const b = $('#rs-body');
  if (tab === 'diff') return diffView(b);
  const s = current(); if (!s) return;
  // status chips: one per distinct status in this list, with counts
  const sts = s.cols.includes('status') ? [...s.rows.reduce((m, r) => m.set(r.status, (m.get(r.status) || 0) + 1), new Map())] : [];
  if (st && !sts.some(x => x[0] === st)) st = '';
  $('#rs-chips').innerHTML = sts.length > 1 ? [['', s.rows.length], ...sts].map(([k, n]) => `<button class="chip click${st === k ? ' on' : ''}" data-act="st" data-arg="${esc(k)}">${esc(k || t('rv.f.all'))} <b>${n}</b></button>`).join('') : '';
  let rows = (st ? s.rows.filter(r => r.status === st) : s.rows);
  rows = q ? rows.filter(r => s.cols.some(c => String(r[c] ?? '').toLowerCase().includes(q))) : rows;
  const more = rows.length - LIMIT; rows = rows.slice(0, LIMIT);
  const cls = r => r.status === 'HOLD' ? 'st-open' : r.status === 'REJECTED' ? 'st-reject' : r.review_status === 'CORRECTED' || r.review_status === 'INFERRED' ? 'st-corrected' : '';
  b.innerHTML = `<table class="table"><thead><tr>${s.cols.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${rows.map(r => {
    const id = rid(r) || r.ref, ed = app.S.edits[id] || {};
    return `<tr class="${id ? 'click' : ''}" ${id ? `data-id="${esc(id)}"` : ''}>${s.cols.map(c => c === 'status' || c === 'review_status' || c === 'decision'
      ? `<td><span class="chip ${c === 'status' ? cls(r) : ''}">${esc(r[c])}</span></td>`
      : `<td class="cut${ed[c] !== undefined ? ' changed' : ''}" title="${esc(r[c])}">${esc(r[c])}</td>`).join('')}</tr>`; }).join('')}</tbody></table>
    ${more > 0 ? `<p class="small muted" style="padding:12px 16px">${esc(t('rs.more', {n: more}))}</p>` : ''}
    ${rows.length ? '' : `<div class="empty"><div class="e-ico">${icon('grid')}</div><p>${esc(t('rs.empty'))}</p></div>`}`;
}
function diffView(b) {
  if (!diff) { b.innerHTML = `<div class="empty"><div class="spinner"></div></div>`; return; }
  if (!diff.available) { b.innerHTML = `<div class="empty"><div class="e-ico">${icon('history')}</div><h4>${esc(t('rs.noDiffTitle'))}</h4><p>${esc(t('rs.noDiff'))}</p></div>`; return; }
  const blocks = Object.entries(diff.lists).filter(([, d]) => d.added.length + d.removed.length + d.changed.length);
  b.innerHTML = `<div class="page-in" style="max-width:none">${blocks.map(([k, d]) => `<section class="card"><div class="card-h"><h4>${esc(k)}</h4><span class="spacer"></span>
      <span class="chip st-done">+${d.added.length}</span><span class="chip st-reject">−${d.removed.length}</span><span class="chip st-corrected">${d.changed.length} ${esc(t('rs.changed'))}</span></div>
      <table class="table"><thead><tr><th>${esc(t('rs.id'))}</th><th>${esc(t('rs.field'))}</th><th>${esc(t('rs.before'))}</th><th>${esc(t('rs.after'))}</th></tr></thead><tbody>
      ${d.changed.flatMap(c => Object.entries(c.fields).map(([f, [a, z]], i) => `<tr>${i ? '<td></td>' : `<td class="mono">${esc(c.id)}</td>`}<td>${esc(f)}</td><td class="cut old">${esc(a)}</td><td class="cut changed">${esc(z)}</td></tr>`)).join('')}
      ${d.added.map(x => `<tr><td class="mono">${esc(x)}</td><td colspan="3"><span class="chip st-done">${esc(t('rs.added'))}</span></td></tr>`).join('')}
      ${d.removed.map(x => `<tr><td class="mono">${esc(x)}</td><td colspan="3" class="cut"><span class="chip st-reject">${esc(t('rs.removed'))}</span></td></tr>`).join('')}
      </tbody></table></section>`).join('') || `<div class="empty"><p>${esc(t('rs.noChanges'))}</p></div>`}</div>`;
}
export {toast};
