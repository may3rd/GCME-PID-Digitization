// Jobs home: one card per digitization job with review progress; admins load folders and render PDFs.
import {$, ago, avatar, delegate, enc, esc, icon, menu, store as ls} from '../util.js';
const thumb = j => j.preview ? `<img src="/files/${enc(j.name)}/${j.preview.split('/').map(enc).join('/')}" alt="" loading="lazy" decoding="async">` : `<span class="jt-none">${icon('layers')}</span>`;
import {t} from '../i18n.js';
import {app} from '../store.js';
import {api, send, stream} from '../api.js';
import {confirmBox, dialog, invalid} from '../ui/modal.js';
import {toast} from '../ui/toast.js';
import {aiSettings, aiUsable, canAi, newDigitization} from './ai.js';
import {LISTS} from '../lib/rules.js';

let ctx, root, jobs = [], q = '', stopPulse = () => {};
const admin = () => app.me.role === 'admin';

export default {
  mount(c) {
    ctx = c;
    root = document.createElement('div'); root.className = 'page'; c.main.append(root);
    root.innerHTML = `<div class="page-in"><div class="page-h"><div class="grow"><h1>${esc(t('jobs.title'))}</h1><p>${esc(t('jobs.sub'))}</p></div>
      <div class="searchbox" style="width:260px">${icon('search')}<input class="input" id="jq" type="search" placeholder="${esc(t('jobs.search'))}"></div>
      ${canAi() ? `<button class="btn" id="ai-set-btn" data-act="aisettings">⚙ ${esc(t('ai.settings'))}</button><button class="btn" data-act="newai">${icon('play')}${esc(t('ai.new'))}</button>` : ''}
      ${admin() ? `<button class="btn primary" data-act="load">${icon('folder')}${esc(t('jobs.load'))}</button>` : ''}</div>
      <div id="jhero"></div><section class="jfind" id="jfind" hidden aria-live="polite"></section><section class="pulse" id="jpulse" hidden aria-label="${esc(t('pu.title'))}"></section><div class="jobs-grid" id="jgrid">${'<div class="skel" style="height:190px;border-radius:12px"></div>'.repeat(3)}</div></div>`;
    let fq = 0; $('#jq').oninput = e => { q = e.target.value.toLowerCase(); draw(); clearTimeout(fq); fq = setTimeout(find, 220); };
    const syncAiBtn = async () => {
      const b = $('#ai-set-btn'); if (!b) return;
      try { b.classList.toggle('ok', aiUsable(await api('ai/settings'))); } catch (e) {}
    };
    delegate(root, {
      mine: n => { ls.set('qf', {...ls.get('qf', {}), mode: 'holds', mine: true, sheet: '', cat: '', kind: '', group: '', status: 'todo', q: ''}); c.go(`#/job/${enc(n)}/review`); },
      open: n => c.go(jobs.find(j => j.name === n)?.pending ? `#/run/${enc(n)}` : `#/job/${enc(n)}/review`),
      aisettings: async () => { await aiSettings(); syncAiBtn(); },
      newai: async () => { await newDigitization(c.go); syncAiBtn(); },
      wb: n => c.go(`#/job/${enc(n)}/${jobs.find(j => j.name === n)?.writable ? 'writeback' : 'results'}`),
      runs: n => c.go(`#/run/${enc(n)}`),
      more: (n, b) => menu(b, [{text: t('jobs.openDash'), icon: 'grid', act: () => c.go(`#/job/${enc(n)}/dashboard`)},
        ...(canAi() ? [{text: t('ai.runs'), icon: 'play', act: () => c.go(`#/run/${enc(n)}`)}] : []),
        ...(admin() ? [{text: t('jobs.render'), icon: 'layers', act: () => render(n)}, {text: t('jobs.forget'), icon: 'x', act: () => forget(n)}] : [])]),
      load,
      puTog: () => { const b = $('#jpulse'); b.style.setProperty('--h', b.scrollHeight + 'px'); b.offsetHeight; shut(b, !b.classList.contains('shut')); ls.set('puShut', b.classList.contains('shut')); },   // --h: from a real height, so the first frame can animate
    });
    refresh().then(pulse); syncAiBtn(); const pt = setInterval(pulse, 30000); stopPulse = () => clearInterval(pt);
  },
  unmount() { stopPulse(); root?.remove(); },
};

// find: the search box also looks for a tag or line number inside every job; a hit opens the review on that item
async function find() {
  const box = $('#jfind'), term = q.trim(); if (!box) return;
  if (term.length < 2) { box.hidden = true; return; }
  let L; try { L = await api('find?q=' + encodeURIComponent(term)); } catch (e) { return; }
  if (term !== q.trim()) return;   // typed on meanwhile
  box.hidden = false;
  const mark = v => { const i = v.toLowerCase().indexOf(term); return i < 0 ? esc(v) : `${esc(v.slice(0, i))}<mark>${esc(v.slice(i, i + term.length))}</mark>${esc(v.slice(i + term.length))}`; };
  box.innerHTML = `<span class="eyebrow">${esc(t('jf.title', {q: term}))}</span>${L.length ? L.map(x => `<a class="jf-i" href="#/job/${enc(x.job)}/review?obj=${enc(x.id)}">
    <b class="mono">${mark(x.value)}</b><span class="small muted">${esc(LISTS[x.list] || x.list)}${x.col === 'tag' ? '' : ' · ' + esc(x.col)}</span><span class="grow"></span>
    <span class="small">${esc(x.dwg)}${x.sheet ? ' · ' + esc(t('v.sheetN', {s: x.sheet})) : ''}</span>${x.open ? `<span class="chip st-open">${esc(t('jf.open', {n: x.open}))}</span>` : '<span class="chip st-done">✓</span>'}${icon('chevron')}</a>`).join('')
    : `<p class="small muted">${esc(t('jf.none'))}</p>`}`;
}
// team pulse: who is reviewing now (and where), decisions per person today, and the latest activity in every job
async function pulse() {
  const midnight = new Date(); midnight.setHours(0, 0, 0, 0);
  let P; try { P = await api('pulse?since=' + encodeURIComponent(midnight.toISOString())); } catch (e) { return; }
  const box = $('#jpulse'); if (!box) return;
  const dwg = n => jobs.find(j => j.name === n)?.dwg || n, people = Object.entries(P.today).sort((a, b) => b[1].n - a[1].n);
  const nowIn = u => Object.entries(P.here).find(([, w]) => w[u])?.[0];
  for (const [n, w] of Object.entries(P.here)) for (const [u, v] of Object.entries(w)) if (!P.today[u]) people.push([u, {name: v.name, n: 0}]);
  box.hidden = !people.length && !P.feed.length; if (box.hidden) return;
  const top = Math.max(1, ...people.map(p => p[1].n));
  box.innerHTML = `<div class="pu-team"><span class="eyebrow">${esc(t('pu.title'))}</span>${people.map(([u, p]) => { const j = nowIn(u);
      return `<div class="pu-p">${avatar(u, 'sm')}<div class="grow"><div class="row between"><b class="ellipsis">${esc(p.name)}</b><span class="num small">${p.n}</span></div>
        <i class="pu-bar" style="--w:${(100 * p.n / top).toFixed(0)}%"></i>${j ? `<button type="button" class="pu-here" data-act="open" data-arg="${esc(j)}"><span class="dot live"></span>${esc(t('pu.in', {j: dwg(j)}))}</button>` : ''}</div></div>`; }).join('') || `<p class="small muted">${esc(t('pu.quiet'))}</p>`}</div>
    <div class="pu-feed"><span class="eyebrow">${esc(t('pu.latest'))}</span>${P.feed.map(e => `<a class="pu-e" href="#/job/${enc(e.job)}/review?${/^[HR]/.test(e.target || '') ? 'hold' : 'obj'}=${enc(e.target || '')}">
      ${avatar(e.by, 'sm')}<span class="ellipsis grow"><b>${esc(e.name)}</b> ${esc(e.type === 'decide' ? t('dec.' + e.d) : t('pu.' + e.type))} <span class="mono">${esc(e.target || '')}</span> · ${esc(dwg(e.job))}</span><span class="small faint">${esc(ago(e.at))}</span></a>`).join('')}</div>
    <button type="button" class="btn sm icon ghost pu-tog" data-act="puTog">${icon('down')}</button>`;
  shut(box, ls.get('puShut', false));
  box.ontransitionend = e => { if (e.target === box && !box.classList.contains('shut')) box.style.removeProperty('--h'); };   // open: back to its natural height
}
// collapse / expand the team pulse; folded content is skipped by Tab and screen readers
function shut(box, on) {
  box.classList.toggle('shut', on); box.querySelectorAll('.pu-team, .pu-feed').forEach(x => (x.inert = on));
  const b = $('.pu-tog', box); b.setAttribute('aria-expanded', !on); b.title = t(on ? 'pu.show' : 'pu.hide'); b.setAttribute('aria-label', b.title);
}
async function refresh() { try { jobs = await api('jobs'); draw(); } catch (e) { toast(e.message, {kind: 'err'}); } }
// "Continue" hero: the job you touched last that still has holds to decide, one click back into the review
function hero() {
  const left = j => j.holds - j.closed - j.rejected;
  const j = jobs.filter(x => !x.pending && x.holds && left(x) > 0).sort((a, b) => (b.last_at || '').localeCompare(a.last_at || ''))[0];
  const dn = !j && !q ? jobs.filter(x => !x.pending && x.holds && left(x) === 0).sort((a, b) => (b.last_at || '').localeCompare(a.last_at || ''))[0] : null;
  if (dn) { $('#jhero').innerHTML = `<button class="resume done" data-act="wb" data-arg="${esc(dn.name)}"><span class="rs-t"><span class="eyebrow">${esc(t('jobs.allDone'))}</span><b>${esc(dn.dwg)}</b><span class="small">${esc(t('jobs.allDoneText', {n: dn.holds}))}</span></span><span class="rs-go">${esc(t(dn.writable ? 'jobs.toWrite' : 'jobs.toResults'))}${icon('play')}</span></button>`; return; }
  $('#jhero').innerHTML = !j || q ? '' : `<button class="resume" data-act="open" data-arg="${esc(j.name)}">
    <span class="rs-t"><span class="eyebrow">${esc(t(j.last_at ? 'jobs.resume' : 'jobs.start'))}</span><b>${esc(j.dwg)}</b>
    <span class="small">${esc(t('jobs.left', {n: left(j), p: Math.round(100 * (j.holds - left(j)) / j.holds)}))}${j.last_at ? ' · ' + esc(t('jobs.last', {t: ago(j.last_at)})) : ''}</span></span>
    <span class="rs-go">${esc(t(j.last_at ? 'jobs.continue' : 'jobs.begin'))}${icon('play')}</span><span class="rs-sheet" aria-hidden="true">${thumb(j)}</span></button>`;
}
function draw() {
  hero();
  const list = jobs.filter(j => !q || `${j.name} ${j.dwg || ''} ${j.title || ''}`.toLowerCase().includes(q));
  $('#jgrid').innerHTML = list.map((j, i) => {
    const ai = j.ai && (j.ai.status === 'running' || j.pending) ? `<button class="chip click ${j.ai.status === 'running' ? 'st-open running' : 'st-defer'}" data-act="runs" data-arg="${esc(j.name)}">${j.ai.status === 'running' ? '<span class="spinner sm" aria-hidden="true"></span>' : ''}${esc(t('ai.card', {s: t('ai.st.' + j.ai.status), p: j.ai.phase || '…'}))}</button>` : '';
    if (j.pending) return `<div class="job-card" role="button" tabindex="0" data-act="open" data-arg="${esc(j.name)}" style="animation:fade-up var(--dur-3) var(--ease) ${i * 40}ms backwards">
      <div class="stack" style="gap:4px;min-width:0"><span class="eyebrow">${esc(t('ai.pending'))}</span><h4>${esc(j.name)}</h4></div>
      <div class="jc-title">${esc(j.files.join(', ') || t('ai.noFiles'))}</div><div class="row small">${ai || `<span class="chip">${esc(t('ai.notStarted'))}</span>`}</div></div>`;
    const done = j.closed + j.rejected, pct = j.holds ? Math.round(100 * j.closed / j.holds) : 100, r = 22, C = 2 * Math.PI * r;
    const fin = j.holds > 0 && j.holds - j.closed - j.rejected === 0;
    return `<div class="job-card${fin ? ' fin' : ''}" role="button" tabindex="0" data-act="open" data-arg="${esc(j.name)}" style="animation:fade-up var(--dur-3) var(--ease) ${i * 40}ms backwards">
      <div class="jc-thumb">${thumb(j)}</div>
      <div class="jc-top"><div class="stack" style="gap:4px;min-width:0"><span class="eyebrow">${esc(j.name)}</span><h4>${esc(j.dwg)}${j.revision ? ` <span class="chip">${esc(t('jobs.rev', {r: j.revision}))}</span>` : ''}</h4></div>
        <svg class="ring" viewBox="0 0 56 56" width="56" height="56" aria-label="${pct}%"><circle class="r-bg" cx="28" cy="28" r="${r}"/><circle class="r-fg" cx="28" cy="28" r="${r}" stroke-dasharray="${C}" stroke-dashoffset="${C}" data-off="${C * (1 - pct / 100)}" transform="rotate(-90 28 28)"/><text x="28" y="32" text-anchor="middle">${pct}%</text></svg></div>
      <div class="jc-title">${esc(j.title || t('jobs.noTitle'))}</div>
      ${j.assigned?.[app.me.user] ? `<button type="button" class="jc-mine" data-act="mine" data-arg="${esc(j.name)}">${icon('user')}${esc(t('jobs.mine', {n: j.assigned[app.me.user]}))}<span>→</span></button>` : ''}
      <div class="bar"><span class="b-done" style="width:${j.holds ? 100 * j.closed / j.holds : 0}%"></span><span class="b-defer" style="width:${j.holds ? 100 * j.deferred / j.holds : 0}%"></span><span class="b-reject" style="width:${j.holds ? 100 * j.rejected / j.holds : 0}%"></span></div>
      <div class="row small muted"><span>${esc(t('jobs.holds', {c: done, n: j.holds}))}</span>${j.sheets ? `<span>· ${esc(t('jobs.sheets', {n: j.sheets}))}</span>` : ''}<span class="spacer"></span>
        <span class="chip ${j.writable ? 'accent' : ''}">${esc(t(j.writable ? 'jobs.writable' : 'jobs.readonly'))}</span>
        <button class="btn sm ghost icon" data-act="more" data-arg="${esc(j.name)}" aria-label="${esc(t('jobs.more'))}">⋯</button></div>
      <div class="row small jc-stats"><span class="chip st-done">${j.closed} ${esc(t('st.accept'))}</span>${j.deferred ? `<span class="chip st-defer">${j.deferred} ${esc(t('st.defer'))}</span>` : ''}${j.rejected ? `<span class="chip st-reject">${j.rejected} ${esc(t('st.reject'))}</span>` : ''}<span class="chip st-open">${Math.max(0, j.holds - j.closed - j.rejected - (j.deferred || 0))} ${esc(t('st.open'))}</span></div>
      ${ai ? `<div class="row small">${ai}</div>` : ''}<div class="row between"><span class="small faint">${j.last_at ? esc(t('jobs.last', {t: ago(j.last_at)})) : esc(t('jobs.notStarted'))}</span><span class="jc-go">${esc(t(fin ? 'jobs.deliver' : j.last_at ? 'jobs.continue' : 'jobs.begin'))} →</span></div></div>`;
  }).join('') || `<div class="empty" style="grid-column:1/-1"><div class="e-ico">${icon('folder')}</div><h4>${esc(t('jobs.none'))}</h4><p>${esc(t(admin() ? 'jobs.noneAdmin' : 'jobs.noneUser'))}</p></div>`;
  requestAnimationFrame(() => root.querySelectorAll('.r-fg').forEach(c => c.style.strokeDashoffset = c.dataset.off));
  root.querySelectorAll('.job-card').forEach(c => c.onkeydown = e => { if (e.key === 'Enter') c.click(); });
}
// Load folder: drop a folder (or choose one) to upload a copy into the jobs root, or give a path on the server to open it in place.
// Dropping, choosing or browsing starts at once; the drop zone turns into a spinner + progress bar and the dialog closes
// only when the job list has the new job (errors stay in the dialog).
async function load() {
  let start;
  const r = await dialog({title: t('jobs.load'),
    body: `<div class="dropzone" id="dz" role="button" tabindex="0">
        <div class="dz-idle">${icon('folder')}<b>${esc(t('jobs.drop'))}</b><span class="small muted">${esc(t('jobs.dropHint'))}</span></div>
        <div class="dz-busy" aria-hidden="true"><span class="spinner lg"></span><b id="dz-step"></b><div class="dz-bar"><i></i></div></div>
        <span class="small" id="dz-msg" aria-live="polite"></span><input type="file" id="dz-in" webkitdirectory multiple hidden></div>
      <div class="or small faint">${esc(t('jobs.orPath'))}</div>
      <label class="field"><span>${esc(t('jobs.path'))}</span><div class="row"><input class="input" id="mdl-in" placeholder="C:\\Projects\\P&amp;ID\\job-folder">
        ${app.local ? `<button class="btn" type="button" id="dz-browse">${icon('folder')}${esc(t('jobs.browse'))}</button>` : ''}</div></label>
      <p class="small faint">${esc(t('jobs.loadText'))}</p>`,
    actions: [{label: t('common.cancel'), value: null}, {label: t('jobs.loadOk'), value: 'path', kind: 'primary'}],
    validate: (_, m) => { const i = m.querySelector('#mdl-in'); if (!i.value.trim()) invalid(i); else start(() => api('open', {path: i.value.trim()}).then(x => ({jobs: x.jobs, how: 'loaded'}))); return false; },
    onOpen: (m, close) => {
      const dz = m.querySelector('#dz'), inp = m.querySelector('#dz-in'), msg = m.querySelector('#dz-msg'), step = m.querySelector('#dz-step'), bar = m.querySelector('.dz-bar i');
      const busy = () => dz.classList.contains('busy');
      const show = (text, f) => { step.textContent = text; bar.parentNode.hidden = f == null; if (f != null) bar.style.width = Math.round(f * 100) + '%'; };
      start = async job => {
        if (busy()) return;
        dz.classList.add('busy'); dz.setAttribute('aria-busy', 'true'); msg.textContent = ''; msg.classList.remove('err'); show(t('jobs.opening'));
        m.querySelectorAll('.modal-f .primary, #dz-browse, #mdl-in').forEach(b => b.disabled = true);
        try { const res = await job(); show(t('jobs.opening')); await refresh(); close(res); }
        catch (e) { msg.textContent = e.message; msg.classList.add('err'); }
        finally { dz.classList.remove('busy'); dz.removeAttribute('aria-busy'); m.querySelectorAll('.modal-f .primary, #dz-browse, #mdl-in').forEach(b => b.disabled = false); }
      };
      const send = files => files.length ? start(() => upload(files, (i, n) => show(t('jobs.uploading', {i, n}), (i - 1) / n)).then(jobs => ({jobs, how: 'uploaded'})))
        : (msg.textContent = t('jobs.dropNone'));
      dz.onclick = () => busy() || inp.click();
      dz.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); dz.click(); } };
      inp.onchange = () => send([...inp.files].map(f => ({file: f, path: f.webkitRelativePath})));
      // the whole dialog takes the drop, so a folder let go just outside the dashed box still loads
      m.addEventListener('dragover', e => { e.preventDefault(); if (!busy()) dz.classList.add('over'); });
      m.addEventListener('dragleave', e => { if (!m.contains(e.relatedTarget)) dz.classList.remove('over'); });
      m.addEventListener('drop', async e => { e.preventDefault(); dz.classList.remove('over'); if (!busy()) send(await dropped(e.dataTransfer)); });
      m.querySelector('#dz-browse')?.addEventListener('click', async ev => {
        const b = ev.currentTarget; b.disabled = true;
        try { const {path: p} = await api('browse', {}); if (p) { m.querySelector('#mdl-in').value = p; b.disabled = false; return start(() => api('open', {path: p}).then(x => ({jobs: x.jobs, how: 'loaded'}))); } }
        catch (x) { toast(x.message, {kind: 'err'}); }
        b.disabled = false;
      });
    }});
  if (r) toast(t('jobs.' + r.how, {n: r.jobs.length}), {kind: 'ok'});
}
// every file under the dropped folders, as {file, path: '<folder>/<sub>/<name>'}; loose files are ignored
async function dropped(dt) {
  const out = [], roots = [...dt.items].map(i => i.webkitGetAsEntry?.()).filter(e => e?.isDirectory);  // read entries before any await
  const walk = async en => {
    if (en.isFile) return out.push({file: await new Promise((ok, no) => en.file(ok, no)), path: en.fullPath.slice(1)});
    const rd = en.createReader();
    for (let b; (b = await new Promise((ok, no) => rd.readEntries(ok, no))).length;) for (const x of b) await walk(x);
  };
  for (const en of roots) await walk(en);
  return out;
}
async function upload(files, progress) {
  const {id} = await api('upload', {});
  try {
    for (const [i, f] of files.entries()) {
      progress(i + 1, files.length);
      const r = await send(`/api/upload/${id}/file?path=${encodeURIComponent(f.path)}`, {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: f.file});
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `HTTP ${r.status}`);
    }
    return (await api(`upload/${id}/done`, {})).jobs;
  } catch (e) { api(`upload/${id}/cancel`, {}).catch(() => {}); throw e; }
}
async function forget(n) {
  if (!await confirmBox(t('jobs.forgetTitle', {n}), t('jobs.forgetText'), t('jobs.forget'), 'danger solid')) return;
  try { await api('jobs/forget', {name: n}); await refresh(); toast(t('jobs.forgot', {n})); } catch (e) { toast(e.message, {kind: 'err'}); }
}
async function render(n) {
  let pdfs, D;
  try { [pdfs, D] = await Promise.all([api(`job/${enc(n)}/pdfs`), api(`job/${enc(n)}`)]); } catch (e) { return toast(e.message, {kind: 'err'}); }
  if (!pdfs.length) return toast(t('jobs.noPdf'), {kind: 'err'});
  let pick = {};
  const ok = await dialog({title: t('jobs.renderTitle'), text: t('jobs.renderText'), wide: true,
    body: D.sheets.map(s => `<label class="field"><span>${esc(t('v.sheetN', {s: s.id}))}</span><select class="select" data-sheet="${esc(s.id)}"><option value="">${esc(t('jobs.skip'))}</option>${pdfs.map(p => `<option ${p.includes(s.id) ? 'selected' : ''}>${esc(p)}</option>`).join('')}</select></label>`).join(''),
    actions: [{label: t('common.cancel'), value: null}, {label: t('jobs.renderGo'), value: true, kind: 'primary'}],
    validate: (_, m) => { pick = Object.fromEntries([...m.querySelectorAll('[data-sheet]')].filter(x => x.value).map(x => [x.dataset.sheet, x.value])); return Object.keys(pick).length > 0; }});
  if (!ok) return;
  const out = [];
  const close = toast(t('jobs.rendering'), {timeout: 600000});
  const es = stream(n, m => {
    if (m.type === 'render.line') out.push(m.text);
    if (m.type === 'render.done') { es.close(); close(); toast(t(m.ok ? 'jobs.renderOk' : 'jobs.renderFail') + (m.ok ? '' : ': ' + out.slice(-2).join(' ')), {kind: m.ok ? 'ok' : 'err', timeout: 8000}); }
  });
  try { await api(`job/${enc(n)}/render`, {sheets: pick}); } catch (e) { es.close(); close(); toast(e.message, {kind: 'err'}); }
}
