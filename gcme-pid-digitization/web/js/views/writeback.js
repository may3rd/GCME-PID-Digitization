// Write-back & QA: pre-flight, live step progress, result, DEXPI checks, rollback, history. Lead role to run.
import {$, ago, delegate, enc, esc, icon, safe, store as ls, when} from '../util.js';
import {csvZip, download, xlsx} from '../lib/export.js';
import {t} from '../i18n.js';
import {app} from '../store.js';
import {api} from '../api.js';
import {confirmBox} from '../ui/modal.js';
import {toast} from '../ui/toast.js';

let ctx, root, run = null, qa = null;
const lead = () => ['lead', 'admin'].includes(app.me.role);

export default {
  mount(c) {
    ctx = c; run = app.busy === 'writeback' ? {steps: [], running: true} : null;
    root = document.createElement('div'); root.className = 'page'; c.main.append(root);
    root.innerHTML = `<div class="page-in"><div class="page-h"><div class="grow"><h2>${esc(t(app.D.job.writable ? 'wb.title' : 'ho.title'))}</h2><p>${esc(t(app.D.job.writable ? 'wb.sub' : 'ho.sub'))}</p></div></div><div id="wbody" class="stack lg"></div></div>`;
    delegate(root, {start, rollback, toggle: i => { const p = $(`#log-${i}`); if (p) p.hidden = !p.hidden; }, review: () => c.go(c.jobHash('review')), results: () => c.go(c.jobHash('results')),
      pack: k => { const sh = app.M.resultSheets(ls.get('exRej', true)), f = `${safe(app.job)}_reviewed_lists_${app.M.gate().code === 'open' ? 'DRAFT' : 'FINAL'}`;
        k === 'zip' ? download(f + '_csv.zip', csvZip(sh)) : download(f + '.xlsx', xlsx(sh)); toast(t('ho.saved'), {kind: 'ok'}); }});
    loadQa(); draw();
  },
  unmount() { root?.remove(); },
  on(what, m) {
    if (what === 'wb.step') { run ??= {steps: [], running: true}; run.steps[m.i] = {...(run.steps[m.i] || {lines: []}), title: m.title, status: m.status}; drawRun(); }
    else if (what === 'wb.line') { run ??= {steps: [], running: true}; const s = run.steps[m.i] ??= {title: '', status: 'running', lines: []}; s.lines.push(m.text); if (s.lines.length > 400) s.lines.shift(); appendLine(m.i, m.text); }
    else if (what === 'wb.done') { if (run) { run.running = false; run.result = m.result; } loadQa(); draw(); toast(t(m.result?.ok ? 'wb.doneOk' : 'wb.doneFail'), {kind: m.result?.ok ? 'ok' : 'err'}); }
    else if (['state', 'remote', 'busy', 'job'].includes(what)) draw();
  },
};

async function loadQa() { try { qa = await api(`job/${enc(app.job)}/qa`); } catch (e) { qa = null; } if (root?.isConnected) drawQa(); }

function draw() {
  const b = $('#wbody'); if (!b) return;
  if (!app.D.job.writable) {
    // review-only folder: a handover page (review -> gate -> hand over) with the export right here instead of a dead end
    const g = app.M.gate(), sh = app.M.resultSheets(ls.get('exRej', true)).filter(s => s.rows.length), pc = g.total ? Math.round(100 * g.closed / g.total) : 100;
    const step = (n, st, title, text, extra = '') => `<li class="ho-step ${st}"><span class="ho-n">${st === 'done' ? icon('check') : n}</span><div class="grow"><b>${esc(title)}</b><span class="small muted">${esc(text)}</span>${extra}</div></li>`;
    b.innerHTML = `<section class="card ho"><ol class="ho-steps">
        ${step(1, g.open ? 'now' : 'done', t('ho.s1'), t('ho.t1', {c: g.closed, n: g.total, p: pc}), g.open ? `<button class="btn primary" data-act="review">${icon('play')}${esc(t('rv.missionGo'))}</button>` : '')}
        ${step(2, g.code === 'pass' ? 'done' : g.open ? 'todo' : 'now', t('ho.s2'), t('gate.' + g.code) + (g.defer ? ' · ' + t('ho.t2', {n: g.defer}) : ''))}
        ${step(3, g.open ? 'todo' : 'now', t('ho.s3'), t(g.open ? 'ho.t3draft' : 'ho.t3'))}
      </ol>
      <div class="ho-pack"><div class="row between"><span class="eyebrow">${esc(t('ho.pack'))}</span><span class="chip ${g.code === 'open' ? 'st-defer' : 'st-done'}">${esc(t(g.code === 'open' ? 'rs.draft' : 'rs.final'))}</span></div>
        <div class="row wrap">${sh.map(s => `<span class="chip">${esc(t('list.' + s.key) === 'list.' + s.key ? s.name : t('list.' + s.key))} <b class="num">${s.rows.length}</b></span>`).join('')}</div>
        <div class="row"><button class="btn ${g.open ? '' : 'primary'} lg" data-act="pack" data-arg="xlsx">${icon('download')}${esc(t('rs.xlsx'))}</button><button class="btn lg" data-act="pack" data-arg="zip">${esc(t('rs.zip'))}</button>
          <span class="spacer"></span><button class="btn ghost" data-act="results">${esc(t('nav.results'))} →</button></div></div>
      <p class="small faint">${icon('info')} ${esc(t('wb.noText'))}</p></section><div id="qa"></div>`;
    return drawQa();
  }
  const M = app.M, g = M.gate(), S = app.S, dec = Object.values(S.holds);
  const cnt = d => dec.filter(x => x.d === d).length;
  const pre = [['wb.closing', cnt('accept') + cnt('infer')], ['wb.rejects', cnt('reject')], ['wb.defers', cnt('defer')], ['wb.flags', S.newHolds.length],
    ['wb.edits', Object.keys(S.edits).length], ['wb.remaining', g.total - cnt('accept') - cnt('infer')]];
  const last = app.confirmed.filter(e => e.type === 'writeback' || e.type === 'rollback').slice(-8).reverse();
  b.innerHTML = `
    <section class="card"><div class="card-h"><h4>${esc(t('wb.preflight'))}</h4><span class="spacer"></span><span class="chip st-${g.code === 'pass' ? 'done' : g.code === 'holds' ? 'defer' : 'open'}">${esc(t('gate.' + g.code))}</span></div>
      <div class="result">${pre.map(([k, v]) => `<div class="r-cell"><span class="small muted">${esc(t(k))}</span><b>${v}</b></div>`).join('')}</div>
      ${g.open ? `<div class="banner" style="margin-top:16px">${icon('warn')}<span>${esc(t('wb.openWarn', {n: g.open}))}</span><span class="spacer"></span><button class="btn sm" data-act="review">${esc(t('nav.review'))}</button></div>` : ''}
      <div class="row" style="margin-top:16px"><span class="small muted grow">${esc(t('wb.explain'))}</span>
        ${lead() ? `<button class="btn primary lg" data-act="start" ${app.busy ? 'disabled' : ''}>${app.busy === 'writeback' ? '<span class="spinner"></span>' : icon('play')}${esc(t('wb.run'))}</button>` : `<span class="chip">${esc(t('wb.leadOnly'))}</span>`}</div></section>
    <section class="card" id="run" ${run ? '' : 'hidden'}></section>
    <div id="qa"></div>
    <section class="card"><div class="card-h"><h4>${esc(t('wb.history'))}</h4><span class="spacer"></span>
      ${lead() ? `<button class="btn danger" data-act="rollback" ${app.busy || !last.some(e => e.type === 'writeback') ? 'disabled' : ''}>${icon('rollback')}${esc(t('wb.rollback'))}</button>` : ''}</div>
      ${last.length ? `<div class="timeline">${last.map(e => `<div class="tl-item" style="--tl:${e.type === 'rollback' ? 'var(--st-defer)' : e.data.ok ? 'var(--st-done)' : 'var(--danger)'}">
        <div><b>${esc(t('wb.ev.' + e.type))}</b> ${e.type === 'writeback' ? esc(t('wb.evText', {c: e.data.holds_closed ?? 0, r: e.data.holds_remaining ?? 0, x: e.data.dexpi || ''})) : ''}${e.data.error ? ` <span class="chip st-open">${esc(e.data.error)}</span>` : ''}</div>
        <div class="tl-meta">${esc(e.name)} · ${esc(when(e.at))}</div></div>`).join('')}</div>` : `<p class="muted small">${esc(t('wb.never'))}</p>`}</section>`;
  drawRun(); drawQa();
}

function drawRun() {
  const box = $('#run'); if (!box || !run) return;
  box.hidden = false;
  const r = run.result;
  box.innerHTML = `<div class="card-h"><h4>${esc(t('wb.progress'))}</h4><span class="spacer"></span>${run.running ? `<span class="row small muted"><span class="spinner"></span>${esc(t('wb.running'))}</span>` : ''}</div>
    <div class="steps">${run.steps.map((s, i) => s ? `<div class="step ${s.status}"><div class="step-h" data-act="toggle" data-arg="${i}">
      <span class="s-ico">${s.status === 'running' ? '<span class="spinner"></span>' : s.status === 'ok' ? icon('check') : s.status === 'failed' ? icon('x') : icon('minus')}</span>
      <span class="grow">${esc(s.title)}</span><span class="small faint">${esc(t('wb.st.' + s.status))}</span></div>
      <pre id="log-${i}" ${s.status === 'running' || s.status === 'failed' ? '' : 'hidden'}>${esc((s.lines || []).join('\n'))}</pre></div>` : '').join('')}</div>
    ${r ? `<div class="result" style="margin-top:16px">
      <div class="r-cell"><span class="small muted">${esc(t('wb.outcome'))}</span><b style="color:${r.ok ? 'var(--st-done)' : 'var(--danger)'}">${esc(t(r.ok ? 'wb.ok' : 'wb.failed'))}</b></div>
      <div class="r-cell"><span class="small muted">${esc(t('wb.closed'))}</span><b>${r.holds_closed ?? '—'}</b></div>
      <div class="r-cell"><span class="small muted">${esc(t('wb.left'))}</span><b>${r.holds_remaining ?? '—'}</b></div>
      <div class="r-cell"><span class="small muted">DEXPI</span><b style="font-size:var(--fs-3)">${esc(r.dexpi || '—')}</b></div></div>
      ${r.error ? `<div class="banner" style="margin-top:12px">${icon('warn')}<span>${esc(r.error)}</span></div>` : ''}
      ${r.warning ? `<div class="banner" style="margin-top:12px">${icon('info')}<span>${esc(r.warning)}</span></div>` : ''}
      ${r.edits_not_in_model?.length ? `<div class="banner" style="margin-top:12px">${icon('info')}<span>${esc(t('wb.notInModel', {ids: r.edits_not_in_model.join(', ')}))}</span></div>` : ''}` : ''}`;
}
function appendLine(i, text) {
  const p = $(`#log-${i}`); if (!p) return drawRun();
  p.textContent += (p.textContent ? '\n' : '') + text; p.scrollTop = p.scrollHeight;
}
function drawQa() {
  const box = $('#qa'); if (!box) return;
  if (!qa) { box.innerHTML = ''; return; }
  box.innerHTML = qa.reports.map(rp => `<section class="card"><div class="card-h"><h4>${esc(t('wb.qa'))}</h4><span class="small faint mono">${esc(rp.file)}</span><span class="spacer"></span>
      <span class="chip ${rp.xsd_valid ? 'st-done' : 'st-open'}">${icon(rp.xsd_valid ? 'check' : 'warn')}${esc(t(rp.xsd_valid ? 'wb.xsdOk' : 'wb.xsdBad'))}</span>
      ${qa.graph ? `<a class="btn sm" href="/files/${enc(app.job)}/${qa.graph.split('/').map(enc).join('/')}" target="_blank" rel="noopener">${icon('link')}${esc(t('wb.graph'))}</a>` : ''}</div>
      ${rp.validation.map(v => `<div class="small mono muted">${esc(v)}</div>`).join('')}
      ${rp.counts.length ? `<div class="tablewrap" style="margin-top:12px;max-height:420px"><table class="table"><thead><tr><th>${esc(t('wb.item'))}</th><th>${esc(t('wb.model'))}</th><th>DEXPI</th><th></th></tr></thead><tbody>
      ${rp.counts.map(([a, m, x]) => { const ok = m.split(' ')[0] === x.split(' ')[0]; return `<tr><td>${esc(a)}</td><td class="num">${esc(m)}</td><td class="num">${esc(x)}</td><td>${ok ? `<span class="chip st-done">${icon('check')}</span>` : `<span class="chip st-defer">≠</span>`}</td></tr>`; }).join('')}
      </tbody></table></div>` : ''}</section>`).join('') + (qa.roundtrip ? `<section class="card"><div class="card-h"><h4>${esc(t('wb.roundtrip'))}</h4></div><pre class="small mono muted" style="white-space:pre-wrap;margin:0;max-height:300px;overflow:auto">${esc(qa.roundtrip)}</pre></section>` : '');
}

async function start() {
  const g = app.M.gate();
  if (!await confirmBox(t('wb.confirmTitle'), t('wb.confirmText', {n: Object.keys(app.S.holds).length, e: Object.keys(app.S.edits).length, o: g.open + g.defer}), t('wb.run'))) return;
  run = {steps: [], running: true}; draw();
  try { await api(`job/${enc(app.job)}/apply`, {}); }
  catch (e) { run = null; draw(); toast(e.message, {kind: 'err'}); }
}
async function rollback() {
  if (!await confirmBox(t('wb.rbTitle'), t('wb.rbText'), t('wb.rollback'), 'danger solid')) return;
  try { const r = await api(`job/${enc(app.job)}/rollback`, {}); toast(t('wb.rbDone', {n: r.restored}), {kind: 'ok'}); loadQa(); }
  catch (e) { toast(e.message, {kind: 'err'}); }
}
export {ago};
