// Dashboard: progress per sheet and category, decisions per day and per reviewer, live feed, blockers; plus the audit log.
import {$, ago, avatar, countTo, delegate, enc, esc, icon, ink, store as ls, when} from '../util.js';
import {t} from '../i18n.js';
import {app} from '../store.js';
import {csv, download} from '../lib/export.js';
import {describe} from './review.js';
import {LISTS} from '../lib/rules.js';

let ctx, root, tab = 'overview', feedSeen = 0, af = {user: '', type: '', q: '', from: '', to: ''};

export default {
  mount(c) {
    ctx = c; tab = ls.get('dtab', 'overview');
    root = document.createElement('div'); root.className = 'page'; c.main.append(root);
    root.innerHTML = `<div class="page-in"><div class="page-h"><div class="grow"><h2>${esc(t('db.title'))}</h2><p>${esc(app.D.job.dwg)} · ${esc(app.D.job.title || '')}</p></div></div>
      <div class="subtabs tabs" role="tablist" id="dtabs"></div><div id="dbody" class="stack lg"></div></div>`;
    delegate(root, {
      tab: k => { tab = k; ls.set('dtab', k); draw(); },
      review: q => c.go(c.jobHash('review', q)),
      replay: () => play(),
      mapSheet: s => { ls.set('qf', {...ls.get('qf', {}), mode: 'holds', sheet: s, mine: false, cat: '', kind: '', group: '', status: 'todo', q: ''}); c.go(c.jobHash('review')); },
      blocker: cat => { ls.set('qf', {...ls.get('qf', {}), cat, status: 'todo', q: ''}); c.go(c.jobHash('review')); },
      checkq: k => { ls.set('qf', {...ls.get('qf', {}), mode: 'check', kind: k, sheet: '', cstatus: 'unchecked', q: ''}); c.go(c.jobHash('review')); },
      checkqs: s => { ls.set('qf', {...ls.get('qf', {}), mode: 'check', kind: '', sheet: s, cstatus: 'unchecked', q: ''}); c.go(c.jobHash('review')); },
      atype: k => { af.type = af.type === k ? '' : k; drawAuditShell(); drawAudit(); },
      export: () => download(`${app.job}_activity_log.csv`, csv(auditSheet())),
    });
    root.addEventListener('input', e => { if (e.target.id === 'rp-r') { clearInterval(playT); replayTo(+e.target.value); return; } if (e.target.dataset.af) { af[e.target.dataset.af] = e.target.value; drawAudit(); } });
    feedSeen = app.seq; draw();
  },
  unmount() { root?.remove(); },
  on(what) { if (['state', 'remote', 'event', 'job'].includes(what)) draw(true); },
};

function draw(live) {
  $('#dtabs').innerHTML = [['overview', t('db.overview')], ['audit', t('db.audit')]].map(([k, l]) => `<button class="tab" role="tab" data-act="tab" data-arg="${k}" aria-selected="${tab === k}">${esc(l)}</button>`).join('');
  requestAnimationFrame(() => ink($('#dtabs')));
  if (tab === 'audit') { if (!live || !$('#audit')) drawAuditShell(); drawAudit(); return; }
  const M = app.M, g = M.gate(), pct = g.total ? Math.round(100 * g.closed / g.total) : 100;
  const cv = M.coverage(), cpct = cv.total ? Math.round(100 * cv.done / cv.total) : 100;
  const body = $('#dbody');
  const first = !live || !$('#kpis');
  if (first) body.innerHTML = `<div id="dhero"></div><div class="kpis" id="kpis"></div><div class="dash-grid" id="dgrid"></div>`;
  const k = [['total', g.total], ['closed', g.closed], ['open', g.open], ['defer', g.defer], ['reject', g.reject], ['pct', pct], ['cov', cpct]];
  if (first) $('#kpis').innerHTML = k.map(([id]) => `<div class="kpi kpi-${id}"><span class="k-l">${esc(t('db.k.' + id))}</span><span class="k-v" id="k-${id}">0</span></div>`).join('');
  k.forEach(([id, v]) => countTo($('#k-' + id), v, x => id === 'pct' || id === 'cov' ? x + '%' : x));

  const holds = M.allHolds(), by = f => { const m = new Map(); for (const h of holds) { const key = f(h) || '—'; const r = m.get(key) || {open: 0, defer: 0, reject: 0, closed: 0, n: 0}; const s = M.hstate(h); r[s === 'accept' || s === 'infer' ? 'closed' : s]++; r.n++; m.set(key, r); } return m; };
  const sheets = by(h => t('v.sheetN', {s: h.sheet})), cats = [...by(h => h.category)].sort((a, b) => (b[1].open + b[1].defer) - (a[1].open + a[1].defer));
  const days = {}, people = {};
  for (const e of app.confirmed) if (e.type === 'decide' && e.by !== 'import') { const d = e.at.slice(0, 10); days[d] = (days[d] || 0) + 1; people[e.name] = (people[e.name] || 0) + 1; }
  const dv = Object.values(days), pace = dv.length ? dv.reduce((a, b) => a + b, 0) / dv.length : 0, left = g.open + g.defer, R = 54, C = 2 * Math.PI * R;
  const eta = !left ? t('db.heroDone') : pace ? t('db.heroEta', {n: Math.ceil(left / pace), p: Math.round(pace)}) : t('db.heroNoPace');
  $('#dhero').innerHTML = `<div class="dhero"><svg class="ring big" viewBox="0 0 130 130" width="130" height="130" aria-label="${pct}%"><circle class="r-bg" cx="65" cy="65" r="${R}"/><circle class="r-fg" cx="65" cy="65" r="${R}" stroke-dasharray="${C}" stroke-dashoffset="${C * (1 - pct / 100)}" transform="rotate(-90 65 65)"/><text x="65" y="74" text-anchor="middle">${pct}%</text></svg>
    <div class="stack" style="gap:6px;flex:1 1 220px"><h3>${esc(t('db.heroLeft', {n: left}))}</h3><p class="muted">${esc(eta)}</p></div>
    ${burn(left, pace, M)}
    ${left ? `<button class="btn primary lg" data-act="review" data-arg="">${icon('play')}${esc(t('rv.missionGo'))}</button>` : ''}</div>`;
  const feed = app.confirmed.filter(e => e.by !== 'import').slice(-30).reverse();
  const blockers = cats.filter(([, r]) => r.open).slice(0, 8);
  $('#dgrid').innerHTML = `${holdMap(M)}
    <section class="card"><div class="card-h"><h4>${esc(t('db.coverage'))}</h4><span class="spacer"></span><span class="chip">${cpct}%</span></div>
      <p class="small muted">${esc(t('db.coverageHint'))}</p>
      <div class="eyebrow">${esc(t('db.bySheet'))}</div><div class="bars">${covRows(cv.sheets, s => t('v.sheetN', {s}), 'checkqs')}</div>
      <div class="eyebrow">${esc(t('db.byList'))}</div><div class="bars">${covRows(cv.lists, k => LISTS[k] || k, 'checkq')}</div></section>
    <section class="card"><div class="card-h"><h4>${esc(t('db.bySheet'))}</h4></div>${legend()}<div class="bars" style="margin-top:12px">${[...sheets].map(([l, r]) => barRow(l, r)).join('')}</div></section>
    <section class="card"><div class="card-h"><h4>${esc(t('db.byCat'))}</h4></div>${legend()}<div class="bars" style="margin-top:12px">${cats.slice(0, 10).map(([l, r]) => barRow(l, r)).join('')}</div></section>
    <section class="card"><div class="card-h"><h4>${esc(t('db.perDay'))}</h4><span class="spacer"></span><span class="small muted">${esc(t('db.last14'))}</span></div><div class="chart" id="perday">${dayChart(days)}</div></section>
    <section class="card"><div class="card-h"><h4>${esc(t('db.perReviewer'))}</h4></div><div class="bars">${Object.entries(people).sort((a, b) => b[1] - a[1]).map(([n, v]) => {
      const max = Math.max(...Object.values(people));
      return `<div class="b-row"><span class="row ellipsis">${avatar(n, 'sm')}${esc(n)}</span><div class="bar"><span style="width:${100 * v / max}%;background:var(--accent)"></span></div><span class="num">${v}</span></div>`; }).join('') || `<p class="muted small">${esc(t('db.noDecisions'))}</p>`}</div></section>
    <section class="card"><div class="card-h"><h4>${esc(t('db.blockers'))}</h4><span class="spacer"></span><span class="chip st-${g.code === 'pass' ? 'done' : g.code === 'holds' ? 'defer' : 'open'}">${esc(t('gate.' + g.code))}</span></div>
      ${blockers.length ? `<div class="stack">${blockers.map(([c, r]) => `<button class="btn ghost" style="justify-content:space-between" data-act="blocker" data-arg="${esc(c)}">${esc(c)}<span class="chip st-open">${r.open}</span></button>`).join('')}</div>` : `<div class="empty"><div class="e-ico">${icon('check')}</div><p>${esc(t('db.noBlockers'))}</p></div>`}</section>
    <section class="card"><div class="card-h"><h4>${esc(t('db.feed'))}</h4><span class="spacer"></span><span class="row small muted"><span class="dot ${app.conn ? 'live' : 'off'}"></span>${esc(t(app.conn ? 'st.live' : 'st.offline'))}</span></div>
      <div class="feed">${feed.map(e => `<div class="feed-item ev-${esc(e.type.split('.')[0])}${e.type === 'decide' ? ' ev-' + esc(e.data?.d || '') : ''}${e.seq > feedSeen ? ' new' : ''}">${avatar(e.name, 'sm')}<div><div>${esc(describe(e))}</div><div class="small faint">${esc(e.name)} · ${esc(ago(e.at))}</div></div></div>`).join('') || `<p class="muted small">${esc(t('db.noActivity'))}</p>`}</div></section>`;
  feedSeen = app.seq;
  hover();
}
// burndown: holds still to decide over time, replayed from the log, plus a dashed projection to zero at the current pace.
// ponytail: replay ignores rebase re-mapping, so a re-run's points are approximate; the last point is always the live count
function burn(left, pace, M) {
  const closed = d => d === 'accept' || d === 'infer' || d === 'reject', st = {}, pts = [];
  let r = M.allHolds().filter(h => !h.id.startsWith('R')).length;
  for (const e of app.confirmed) {
    const was = closed(st[e.target]);
    if (e.type === 'decide') { st[e.target] = e.data?.d; r += (was ? 1 : 0) - (closed(e.data?.d) ? 1 : 0); }
    else if (e.type === 'clear') { if (was) r++; st[e.target] = null; }
    else if (e.type === 'flag') r++;
    else if (e.type === 'unflag') { if (!was) r--; }
    else continue;
    pts.push([Date.parse(e.at), r]);
  }
  if (pts.length < 2) return '';
  const now = Date.now(); pts.push([now, left]);
  const days = left && pace ? left / pace : 0, end = now + Math.min(days, 60) * 864e5;
  const t0 = pts[0][0], t1 = Math.max(end, now), top = Math.max(...pts.map(p => p[1]), 1), W = 320, H = 96;
  const x = v => ((v - t0) / Math.max(1, t1 - t0)) * W, y = v => 6 + (1 - v / top) * (H - 12);
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join('');
  const fin = left && pace ? new Date(end).toLocaleDateString(undefined, {month: 'short', day: 'numeric'}) : '';
  return `<figure class="burn" aria-label="${esc(t('db.burn'))}"><figcaption class="eyebrow">${esc(t('db.burn'))}</figcaption><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    <path class="bn-area" d="${line}L${x(now).toFixed(1)},${H}L0,${H}Z"/><path class="bn-line" d="${line}" vector-effect="non-scaling-stroke"/>
    ${left && pace ? `<path class="bn-proj" d="M${x(now).toFixed(1)},${y(left).toFixed(1)}L${x(end).toFixed(1)},${y(0).toFixed(1)}" vector-effect="non-scaling-stroke"/>` : ''}
    <circle class="bn-now" cx="${x(now).toFixed(1)}" cy="${y(left).toFixed(1)}" r="3.5" vector-effect="non-scaling-stroke"/></svg>
    <div class="row between small faint"><span>${esc(new Date(t0).toLocaleDateString(undefined, {month: 'short', day: 'numeric'}))}</span>${fin ? `<span>${esc(t('db.burnEnd', {d: fin}))}</span>` : `<span>${esc(t('st.live'))}</span>`}</div></figure>`;
}
// where the holds are: each sheet's preview with one dot per hold (open, deferred, closed); click a sheet to review it
function holdMap(M) {
  const sh = app.D.sheets.filter(s => s.preview); if (!sh.length) return '';
  const cls = h => { const s = M.hstate(h); return s === 'accept' || s === 'infer' ? 'done' : s; };
  return `<section class="card dmap"><div class="card-h"><h4>${esc(t('db.map'))}</h4><span class="spacer"></span><div class="legend">${[['st-open', 'open'], ['st-defer', 'defer'], ['st-done', 'accept']].map(([c, k]) => `<span><i style="background:var(--${c})"></i>${esc(t('st.' + k))}</span>`).join('')}</div></div>
    <div class="dmap-g">${sh.map(s => { const hs = M.allHolds().filter(h => h.sheet === s.id && h.xy), left = hs.filter(h => ['open', 'defer'].includes(M.hstate(h))).length;
      return `<button type="button" class="dmap-s" data-act="mapSheet" data-arg="${esc(s.id)}" title="${esc(t('db.mapGo'))}"><span class="dmap-i" style="aspect-ratio:${s.w}/${s.h}">
        <img src="/files/${enc(app.job)}/${s.preview.split('/').map(enc).join('/')}" alt="" loading="lazy">
        ${hs.map(h => `<i class="${cls(h)}" data-h="${esc(h.id)}" style="left:${(100 * h.xy[0] / s.w).toFixed(2)}%;top:${(100 * h.xy[1] / s.h).toFixed(2)}%"></i>`).join('')}</span>
        <span class="row between small"><b>${esc(t('v.sheetN', {s: s.id}))}</b><span class="muted">${esc(t('db.mapLeft', {n: left}))}</span></span></button>`; }).join('')}</div>
    ${replayEvents().length > 1 ? `<div class="replay"><button type="button" class="btn sm" data-act="replay">${icon('play')}${esc(t('db.replay'))}</button>
      <input type="range" class="grow" id="rp-r" min="0" max="${replayEvents().length}" value="${replayEvents().length}" aria-label="${esc(t('db.replay'))}"><span class="small muted num" id="rp-t"></span></div>` : ''}</section>`;
}
// replay: the map as it stood after the first n decisions (decide / clear events in log order)
const replayEvents = () => app.confirmed.filter(e => e.type === 'decide' || e.type === 'clear' || e.type === 'rebase');
function replayTo(n) {
  const evs = replayEvents(), st = {};
  for (const e of evs.slice(0, n)) { if (e.type === 'rebase') { for (const k in st) delete st[k]; continue; } st[e.target] = e.type === 'decide' ? e.data?.d : null; }   // ponytail: a rebase resets the replay
  const live = n >= evs.length;
  for (const i of document.querySelectorAll('.dmap-i i[data-h]')) {
    const d = live ? app.M.hstate(app.M.holdBy(i.dataset.h) || {}) : st[i.dataset.h] || 'open';
    i.className = d === 'accept' || d === 'infer' ? 'done' : d;
  }
  const at = n ? evs[n - 1].at : evs[0]?.at, rt = $('#rp-t'); if (rt) rt.textContent = at ? `${n}/${evs.length} · ${when(at)}` : '';
}
let playT;
function play() {
  const r = $('#rp-r'); if (!r) return; clearInterval(playT);
  let n = 0; r.value = 0; replayTo(0);
  playT = setInterval(() => { if (!r.isConnected || ++n > +r.max) return clearInterval(playT); r.value = n; replayTo(n); }, Math.max(60, Math.min(400, 6000 / +r.max)));
}
const covRows = (o, label, act) => Object.entries(o).map(([k, [d, n]]) => `<button class="b-row cov" data-act="${act}" data-arg="${esc(k)}"><span class="ellipsis">${esc(label(k))}</span><div class="bar"><span class="b-done" style="width:${(100 * d / n).toFixed(2)}%"></span></div><span class="num">${d}/${n}</span></button>`).join('');
const legend = () => `<div class="legend"><span><i style="background:var(--st-done)"></i>${esc(t('st.accept'))}</span><span><i style="background:var(--st-defer)"></i>${esc(t('st.defer'))}</span><span><i style="background:var(--st-reject)"></i>${esc(t('st.reject'))}</span><span><i style="background:var(--surface-3)"></i>${esc(t('st.open'))}</span></div>`;
function barRow(label, r) {
  const p = x => (100 * x / r.n).toFixed(2) + '%';
  const tip = `${label}: ${t('st.accept')} ${r.closed} · ${t('st.defer')} ${r.defer} · ${t('st.reject')} ${r.reject} · ${t('st.open')} ${r.open}`;
  return `<div class="b-row" title="${esc(tip)}"><span class="ellipsis">${esc(label)}</span><div class="bar">${[['b-done', r.closed], ['b-defer', r.defer], ['b-reject', r.reject]].filter(x => x[1]).map(([c, v]) => `<span class="${c}" style="width:${p(v)}"></span>`).join('')}</div>
    <span class="num">${r.n - r.open}/${r.n}</span></div>`;
}
// single-series column chart, last 14 days, hover shows the value
function dayChart(days) {
  const d = [...Array(14)].map((_, i) => { const x = new Date(Date.now() - (13 - i) * 864e5).toISOString().slice(0, 10); return [x, days[x] || 0]; });
  const max = Math.max(4, ...d.map(x => x[1])), W = 360, H = 200, pb = 22, pl = 26, bw = (W - pl) / 14;
  const nice = Math.ceil(max / 4) * 4, y = v => H - pb - (H - pb - 8) * v / nice;
  const fmt = s => new Date(s + 'T00:00').toLocaleDateString(document.documentElement.lang, {day: 'numeric', month: 'short'});
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(t('db.perDay'))}">
    ${[0, nice / 2, nice].map(v => `<line x1="${pl}" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="var(--border)" stroke-width="1"/><text x="${pl - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`).join('')}
    ${d.map(([day, v], i) => { const x = pl + i * bw + bw * .2, w = bw * .6, h = H - pb - y(v);
      return `<g class="col" data-tip="${esc(fmt(day))}: ${v}"><rect x="${pl + i * bw}" y="0" width="${bw}" height="${H - pb}" fill="transparent"/>
        ${v ? `<path d="M${x},${H - pb} v${-(h - 4)} q0,-4 4,-4 h${w - 8} q4,0 4,4 v${h - 4} z" fill="var(--accent)"/>` : ''}
        ${i % 3 === 1 ? `<text x="${x + w / 2}" y="${H - 6}" text-anchor="middle">${esc(fmt(day))}</text>` : ''}</g>`; }).join('')}
  </svg>`;
}
function hover() {
  const c = $('#perday'); if (!c) return;
  const tip = document.querySelector('.hovercard') || document.body.appendChild(Object.assign(document.createElement('div'), {className: 'hovercard'}));
  c.onmousemove = e => { const g = e.target.closest('[data-tip]'); if (!g) { tip.classList.remove('show'); return; } tip.innerHTML = `<b>${esc(g.dataset.tip)}</b>`; tip.style.left = e.clientX + 12 + 'px'; tip.style.top = e.clientY + 12 + 'px'; tip.classList.add('show'); };
  c.onmouseleave = () => tip.classList.remove('show');
}

// ---------- audit log
function drawAuditShell() {
  const users = [...new Set(app.confirmed.map(e => e.name))].sort(), types = [...new Set(app.confirmed.map(e => e.type))].sort();
  const cnt = {}; for (const e of app.confirmed) cnt[e.type] = (cnt[e.type] || 0) + 1;
  $('#dbody').innerHTML = `<div class="card" style="padding:0"><div class="row wrap" style="padding:12px 16px 0;gap:8px">${Object.entries(cnt).sort((x, y) => y[1] - x[1]).map(([k, n]) => `<button class="chip click ${chipOf({type: k, data: {}})}${af.type === k ? ' on' : ''}" data-act="atype" data-arg="${esc(k)}">${esc(k)} <b>${n}</b></button>`).join('')}</div><div class="row wrap" style="padding:12px 16px;border-bottom:1px solid var(--border)">
      <div class="searchbox" style="flex:1 1 220px">${icon('search')}<input class="input" data-af="q" type="search" placeholder="${esc(t('db.auditSearch'))}" value="${esc(af.q)}"></div>
      <select class="select" style="width:auto" data-af="user"><option value="">${esc(t('db.allUsers'))}</option>${users.map(u => `<option ${af.user === u ? 'selected' : ''}>${esc(u)}</option>`).join('')}</select>
      <select class="select" style="width:auto" data-af="type"><option value="">${esc(t('db.allTypes'))}</option>${types.map(u => `<option ${af.type === u ? 'selected' : ''}>${esc(u)}</option>`).join('')}</select>
      <label class="row small muted">${esc(t('db.from'))}<input class="input" style="width:auto" type="date" data-af="from" value="${esc(af.from)}"></label>
      <label class="row small muted">${esc(t('db.to'))}<input class="input" style="width:auto" type="date" data-af="to" value="${esc(af.to)}"></label>
      <button class="btn" data-act="export">${icon('download')}${esc(t('db.exportCsv'))}</button></div>
    <div class="tablewrap" style="max-height:calc(100vh - 300px)" id="audit"></div></div>`;
}
const filtered = () => app.confirmed.filter(e => (!af.user || e.name === af.user) && (!af.type || e.type === af.type)
  && (!af.from || e.at.slice(0, 10) >= af.from) && (!af.to || e.at.slice(0, 10) <= af.to)
  && (!af.q || `${e.target} ${describe(e)} ${e.name}`.toLowerCase().includes(af.q.toLowerCase()))).slice().reverse();
function drawAudit() {
  const rows = filtered().slice(0, 1000);
  $('#audit').innerHTML = `<table class="table"><thead><tr><th>#</th><th>${esc(t('db.when'))}</th><th>${esc(t('db.who'))}</th><th>${esc(t('db.type'))}</th><th>${esc(t('db.target'))}</th><th>${esc(t('db.detail'))}</th></tr></thead><tbody>
    ${rows.map(e => `<tr class="click" data-act="review" data-arg="${e.target.match(/^[HR]/) ? '?hold=' + enc(e.target) : '?obj=' + enc(e.target)}"><td class="num faint">${e.seq}</td><td class="num">${esc(when(e.at))}</td><td>${esc(e.name)}</td><td><span class="chip ${chipOf(e)}">${esc(e.type)}</span></td><td class="mono">${esc(e.target)}</td><td class="cut">${esc(describe(e))}</td></tr>`).join('')}
    </tbody></table>${rows.length ? '' : `<div class="empty"><p>${esc(t('db.noActivity'))}</p></div>`}`;
}
const chipOf = e => e.type === 'decide' ? ({accept: 'st-done', infer: 'st-done', reject: 'st-reject', defer: 'st-defer'}[e.data?.d] || '')
  : ({flag: 'st-open', clear: 'st-open', comment: 'accent', verify: 'st-done', writeback: 'st-done', rollback: 'st-defer'}[e.type] || '');
function auditSheet() {
  return {name: 'Activity', cols: ['seq', 'at', 'by', 'name', 'type', 'target', 'detail'], rows: filtered().map(e => ({...e, detail: describe(e)}))};
}
