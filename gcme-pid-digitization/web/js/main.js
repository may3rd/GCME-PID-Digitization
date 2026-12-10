// App shell: sign-in, app bar, hash router, shared workspace (viewer + panels), global shortcuts and palette.
import {$, ago, avatar, countTo, debounce, delegate, el, enc, esc, icon, ink, menu, store as ls, watchSegs} from './util.js';
import {api, setAuthLost} from './api.js';
import {getLang, initI18n, onLang, setLang, t} from './i18n.js';
import {app, changed, loadJob, on, redo, setConflictHandler, undo} from './store.js';
import {Viewer} from './viewer.js';
import {toast} from './ui/toast.js';
import {alertBox, ask, dialog, invalid} from './ui/modal.js';
import {bind, list as shortcutList} from './ui/shortcuts.js';
import {palette} from './ui/palette.js';
import review from './views/review.js';
import dashboard from './views/dashboard.js';
import packages from './views/packages.js';
import jobsView from './views/jobs.js';
import aiRun, {aiSettings, canAi} from './views/ai.js';

// rarely opened views load on first use; the cached promise keeps the module identity stable for route()'s `same` check
const lazy = load => { let m; return () => (m ??= load().then(x => x.default, e => { m = null; throw e; })); };
const results = lazy(() => import('./views/results.js')), writeback = lazy(() => import('./views/writeback.js'));
const report = lazy(() => import('./views/report.js')), admin = lazy(() => import('./views/admin.js'));
const VIEWS = {review, dashboard, results, packages, writeback};
let routeSeq = 0;
const TABS = ['review', 'dashboard', 'results', 'packages', 'writeback'];
const TAB_ICON = {review: 'check', dashboard: 'grid', results: 'download', packages: 'pkg', writeback: 'rollback'};
const main = $('#main'), bar = $('#appbar');
export const shell = {viewer: null, ws: null, current: null, route: null};

// ---------- routing: #/jobs  #/admin  #/job/<name>/<view>[/<arg>][?k=v]
function parse() {
  const [path, q] = location.hash.replace(/^#\/?/, '').split('?');
  const p = path.split('/').map(decodeURIComponent);
  return {p, q: Object.fromEntries(new URLSearchParams(q || ''))};
}
export const go = (hash, replace) => replace ? history.replaceState(null, '', hash) || route() : (location.hash = hash);
export const jobHash = (view, extra = '') => `#/job/${enc(app.job)}/${view}${extra}`;

async function route() {
  const {p, q} = parse();
  if (!app.me) return;
  const seq = ++routeSeq;
  let next;
  if (p[0] === 'job' && p[1]) {
    if (app.job !== p[1]) {
      unmount(); showLoading();
      try { await loadJob(p[1]); }
      catch (e) { toast(e.message, {kind: 'err'}); return go('#/jobs', true); }
      ensureWorkspace(true);
    }
    const v = p[2] || 'review';
    next = v === 'packages' && p[4] === 'report' ? {mod: report, key: 'report', arg: p[3]} : {mod: VIEWS[v] || review, key: VIEWS[v] ? v : 'review', arg: p[3]};
  } else if (p[0] === 'admin') next = {mod: admin, key: 'admin'};
  else if (p[0] === 'run' && p[1] && canAi()) next = {mod: aiRun, key: 'run', arg: p[1]};
  else next = {mod: jobsView, key: 'jobs'};
  if (typeof next.mod === 'function') {
    try { next.mod = await next.mod(); }
    catch (e) { toast(t('err.offline'), {kind: 'err'}); return; }
    if (seq !== routeSeq) return;   // the user moved on while it loaded
  }
  if (next.key === 'jobs' || next.key === 'admin' || next.key === 'run') { app.es?.close(); app.job = null; }
  const same = shell.current && shell.current.key === next.key && shell.current.mod === next.mod;
  shell.route = {...next, q};
  const swap = () => {
    if (same && next.mod.update) { next.mod.update(shell.route); }
    else { unmount(); shell.current = next; mount(next); }
    drawBar();
  };
  if (!same && document.startViewTransition && !matchMedia('(prefers-reduced-motion: reduce)').matches) document.startViewTransition(swap).ready.catch(() => {});   // skipped while the tab is hidden: swap still runs
  else swap();
}
function unmount() { shell.current?.mod.unmount?.(); shell.current = null; $('.page', main)?.remove(); }
function mount(next) {
  const ctx = {main, shell, route: shell.route, go, jobHash, togglePane, drawStatus};
  if (next.mod.workspace) {
    ensureWorkspace(); shell.ws.hidden = false;
    for (const id of ['rail', 'insp']) { const o = $('#' + id, shell.ws); o.replaceWith(o.cloneNode(false)); }  // drop the previous view's listeners
    if (!shell.viewer.fitted) requestAnimationFrame(() => { shell.viewer.fit(false); shell.viewer.fitted = true; });  // first time the canvas has a size
  }
  else if (shell.ws) shell.ws.hidden = true;
  next.mod.mount(ctx);
}
function showLoading() {
  if (shell.ws) shell.ws.hidden = true;
  main.insertAdjacentHTML('beforeend', `<div class="page"><div class="page-in"><div class="skel" style="height:32px;width:40%"></div>
    <div class="kpis">${'<div class="skel" style="height:96px"></div>'.repeat(4)}</div><div class="skel" style="height:360px"></div></div></div>`);
}

// shared workspace: rail | viewer | inspector (persisted across review and packages so the drawing stays loaded)
function ensureWorkspace(reset) {
  if (!shell.ws) {
    shell.ws = el(`<div class="workspace" hidden>
      <aside class="rail" id="rail" aria-label="${esc(t('ws.rail'))}"></aside><div class="resizer" data-r="rail" role="separator" aria-orientation="vertical"><button class="rz-grip" type="button" data-pane="rail" title="${esc(t('pane.hideRail'))} ( [ )" aria-label="${esc(t('pane.hideRail'))}"></button></div>
      <section id="canvas"></section>
      <div class="resizer" data-r="insp" role="separator" aria-orientation="vertical"><button class="rz-grip" type="button" data-pane="insp" title="${esc(t('pane.hideInsp'))} ( ] )" aria-label="${esc(t('pane.hideInsp'))}"></button></div><aside class="insp" id="insp" aria-label="${esc(t('ws.insp'))}"></aside>
      <footer class="statusbar" id="statusbar"></footer></div>`);
    main.prepend(shell.ws);
    shell.viewer = new Viewer($('#canvas', shell.ws), {files: '', onPick: (x, e) => shell.current?.mod.pick?.(x, e), info: x => shell.current?.mod.info?.(x), onMarkup: m => shell.current?.mod.markup?.(m),
      onView: debounce(() => drawStatus(), 60)});
    resizers();
    delegate($('#statusbar', shell.ws), {pane: w => togglePane(w)});
    peeks();
    const w = ls.get('panes', {}); if (w.rail) document.documentElement.style.setProperty('--rail-w', w.rail + 'px'); if (w.insp) document.documentElement.style.setProperty('--insp-w', w.insp + 'px');
    shell.ws.classList.toggle('no-rail', !!w.noRail); shell.ws.classList.toggle('no-insp', !!w.noInsp);
  }
  else if (!shell.ws.isConnected) main.prepend(shell.ws);   // the sign-in form emptied main (session lost): the workspace must come back with its page
  if (reset && app.D) { shell.viewer.files = `/files/${enc(app.job)}/`; shell.viewer.setJob(app.D); }
}
function resizers() {
  shell.ws.querySelectorAll('.rz-grip').forEach(g => (g.onclick = () => togglePane(g.dataset.pane)));  // "||" on the edge: hide the pane
  shell.ws.querySelectorAll('.resizer').forEach(r => r.addEventListener('pointerdown', e => {
    if (e.target.closest('.rz-grip')) return;
    const which = r.dataset.r, x0 = e.clientX, w0 = (which === 'rail' ? $('#rail') : $('#insp')).getBoundingClientRect().width;
    const MIN = 240, HIDE = MIN - 80, off = which === 'rail' ? 'no-rail' : 'no-insp';   // dragged 80 px past the minimum: hide the pane
    r.classList.add('drag'); r.setPointerCapture(e.pointerId); shell.ws.style.transition = 'none';
    const move = ev => { const w = w0 + (which === 'rail' ? 1 : -1) * (ev.clientX - x0);
      shell.ws.classList.toggle(off, w < HIDE);
      document.documentElement.style.setProperty(`--${which}-w`, Math.max(MIN, Math.min(620, w)) + 'px'); };
    const up = () => { r.classList.remove('drag'); r.removeEventListener('pointermove', move); shell.ws.style.transition = '';
      const v = ls.get('panes', {}); v[which] = parseInt(getComputedStyle(document.documentElement).getPropertyValue(`--${which}-w`));
      v[which === 'rail' ? 'noRail' : 'noInsp'] = shell.ws.classList.contains(off); ls.set('panes', v); if (v[which === 'rail' ? 'noRail' : 'noInsp']) quiet.add(which); drawStatus(); shell.viewer.render(); };
    r.addEventListener('pointermove', move); r.addEventListener('pointerup', up, {once: true});
  }));
}
// Peek: while a pane is hidden, hovering its status-bar button floats the pane over the drawing. It stays while the
// pointer is on the button or the pane, or while focus is inside it (an open dropdown, the search box), then slides away.
const peekT = {}, quiet = new Set();   // quiet: just hidden by the user; no peek until the pointer leaves that side's trigger
function peek(which, on) {
  if (on && quiet.has(which)) return;
  const ws = shell.ws, cls = 'peek-' + which, out = 'peek-out-' + which, pane = $('#' + which, ws);
  clearTimeout(peekT[which]); ws.classList.remove(out);
  if (on) { if (ws.classList.contains(which === 'rail' ? 'no-rail' : 'no-insp')) ws.classList.add(cls); return; }
  if (!ws.classList.contains(cls)) return;
  peekT[which] = setTimeout(() => {
    if (pane.matches(':hover') || pane.contains(document.activeElement)) return peek(which, false);   // still in use: check again
    ws.classList.add(out); peekT[which] = setTimeout(() => ws.classList.remove(cls, out), 120);
  }, 80);   // short grace so a quick wobble across the pane's edge doesn't close it
}
function peeks() {
  const which = e => { const x = e.target.closest?.('#rail, #insp, .statusbar [data-act="pane"]'); return x && (x.dataset.arg || x.id); };
  shell.ws.addEventListener('pointerover', e => { const w = which(e); if (w) peek(w, true); });
  shell.ws.addEventListener('pointerout', e => { const w = which(e); if (w && !e.relatedTarget?.closest?.(w === 'rail' ? '#rail' : '#insp')) peek(w, false); });
  shell.ws.addEventListener('focusout', e => { const w = which(e); if (w === 'rail' || w === 'insp') peek(w, false); });
  // Edge: resting the pointer in the outermost 12 px of the view (not dragging, not on the sheet arrows) also peeks
  // the hidden pane on that side. The short dwell keeps a pan or a quick pass over the edge from opening it.
  const EDGE = 12, DWELL = 120; let armed = null, armT;
  shell.ws.addEventListener('pointermove', e => {
    const r = shell.ws.getBoundingClientRect(), ws = shell.ws.classList;
    for (const w of quiet) {   // re-arm once the pointer is clear of the button and the edge (with some slack)
      const onBtn = e.target.closest?.(`.statusbar [data-act="pane"][data-arg="${w}"]`);
      const nearEdge = w === 'rail' ? e.clientX - r.left <= EDGE * 3 : r.right - e.clientX <= EDGE * 3;
      if (!onBtn && !nearEdge) quiet.delete(w);
    }
    const side = e.buttons || e.target.closest('.v-nav, .rail, .insp') ? null
      : e.clientX - r.left <= EDGE && ws.contains('no-rail') ? 'rail' : r.right - e.clientX <= EDGE && ws.contains('no-insp') ? 'insp' : null;
    if (side === armed) return;
    clearTimeout(armT); armed = side;
    if (side) armT = setTimeout(() => { peek(side, true); peek(side, false); }, DWELL);   // open, then close once the pointer is off it
  });
  shell.ws.addEventListener('pointerleave', () => { clearTimeout(armT); armed = null; quiet.clear(); });
}
export function togglePane(which) {
  const c = which === 'rail' ? 'no-rail' : 'no-insp';
  clearTimeout(peekT[which]); shell.ws.classList.remove('peek-' + which, 'peek-out-' + which);   // clicking the button docks it
  if (shell.ws.classList.toggle(c)) quiet.add(which); else quiet.delete(which);
  const v = ls.get('panes', {}); v[which === 'rail' ? 'noRail' : 'noInsp'] = shell.ws.classList.contains(c); ls.set('panes', v);
  drawStatus();   // the viewer follows the width change itself (ResizeObserver)
}

// ---------- app bar
// installable app: navigator.install() where the browser has it, else the captured beforeinstallprompt; offered in the user menu only when one of them can work
const webInstall = typeof Navigator.prototype.install === 'function';
let installEvt = null;
addEventListener('beforeinstallprompt', e => { e.preventDefault(); installEvt = e; });
addEventListener('appinstalled', () => { installEvt = null; toast(t('app.installed'), {kind: 'ok'}); });
async function install() {
  try {
    if (webInstall) await navigator.install();   // straight from the click: keeps the user activation
    else if (installEvt) { const e = installEvt; installEvt = null; await e.prompt(); }
  } catch (e) { if (e.name !== 'AbortError') toast(t('app.installFail'), {kind: 'err'}); }
}
function drawBar() {
  const key = shell.current?.key, inJob = !!app.job && app.D;
  const g = inJob ? app.M.gate() : null;
  // the tab title and the installed app's icon badge carry the holds still open in this job
  document.title = inJob ? `${g.open ? `(${g.open}) ` : ''}${app.D.job.dwg || app.job} · GCME PID Digitization` : 'GCME PID Digitization';
  if ('setAppBadge' in navigator) (inJob && g.open ? navigator.setAppBadge(g.open) : navigator.clearAppBadge()).catch(() => {});
  const day = new Date().toDateString(), mine = inJob ? app.confirmed.filter(e => e.type === 'decide' && e.by === app.me.user && new Date(e.at).toDateString() === day).length : 0;
  bar.innerHTML = `
    <a class="brand" href="#/jobs" aria-label="${esc(t(inJob ? 'nav.closeJob' : 'nav.home'))}" title="${esc(t(inJob ? 'nav.closeJob' : 'nav.home'))}"><span class="brand-mark">${icon(inJob ? 'x' : 'check')}</span><span>GCME PID Digitization</span></a>
    ${inJob ? `<span class="divider-v"></span>
      <button class="btn ghost" data-act="sheets" title="${esc(t('nav.switchSheet'))}"><span class="ellipsis" style="max-width:220px">${esc(app.D.job.dwg)}</span>${icon('down')}</button>
      <nav class="tabs" role="tablist" aria-label="${esc(t('nav.views'))}">${TABS.map(v => `<a class="tab" role="tab" href="${jobHash(v)}" title="${esc(t('nav.' + v))}" aria-selected="${key === v || (key === 'report' && v === 'packages')}">${icon(TAB_ICON[v])}<span class="tab-l">${esc(t('nav.' + v))}</span>${v === 'review' ? ` <span class="count">${g.open}</span>` : ''}</a>`).join('')}</nav>` : ''}
    <span class="spacer"></span>
    ${inJob ? `<a class="gate ${g.code}" href="${jobHash(g.code === 'open' ? 'review' : 'writeback')}" title="${esc(t(g.code === 'open' ? 'gate.goReview' : 'gate.goWrite'))}">${ringSvg(g)}<span>${esc(t('gate.' + g.code))}</span><span class="num" id="gate-n"></span>${g.code === 'open' ? '' : '<span class="gate-go">→</span>'}</a>
      ${mine ? `<span class="today" title="${esc(t('bar.todayTip'))}">${icon('check')}${esc(t('bar.today', {n: mine}))}</span>` : ''}
      <span class="avatars" id="presence"></span>` : ''}
    ${inJob ? mentionsBtn() : ''}
    <button class="btn ghost" data-act="palette" title="${esc(t('nav.search'))}">${icon('search')}<span class="kbd-hint">Ctrl K</span></button>
    <button class="btn ghost" data-act="user" title="${esc(app.me.name)}">${avatar(app.me.name, 'sm')}<span class="small">${esc(app.me.name)}</span>${icon('down')}</button>
    ${inJob ? `<i class="bar-prog${g.code === 'pass' ? ' done' : ''}" style="--p:${g.total ? (100 * g.closed / g.total).toFixed(1) : 100}%" aria-hidden="true"></i>` : ''}`;
  const tabs = $('.tabs', bar); if (tabs) requestAnimationFrame(() => { ink(tabs); tabs.querySelector('[aria-selected="true"]')?.scrollIntoView({inline: 'nearest', block: 'nearest'}); });   // the current view's tab stays in sight when the tabs scroll
  if (inJob) { countTo($('#gate-n'), g.closed, v => `${v}/${g.total}`); drawPresence(); }
}
// comments that mention me (@user) in this job; "new" until the inbox is opened
function mentions() {
  const re = new RegExp(`(^|\\s)@${app.me.user.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`, 'i'), out = [];
  for (const [target, cs] of Object.entries(app.S.comments || {})) for (const c of cs) if (c.by !== app.me.user && c.by !== app.me.name && re.test(c.text)) out.push({target, ...c});
  return out.sort((a, b) => b.seq - a.seq);
}
function mentionsBtn() {
  const L = mentions(); if (!L.length) return '';
  const fresh = L.filter(m => m.seq > ls.get('mseen:' + app.job, 0)).length;
  return `<button class="btn ghost mbox${fresh ? ' fresh' : ''}" data-act="mentions" title="${esc(t('mn.title'))}"><b>@</b><span class="num">${fresh || L.length}</span></button>`;
}
function ringSvg(g) {
  const r = 6, c = 2 * Math.PI * r, f = g.total ? g.closed / g.total : 1;
  return `<svg class="ring" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="${r}" fill="none" stroke="rgb(255 255 255 / .35)" stroke-width="3"/>
    <circle cx="8" cy="8" r="${r}" fill="none" stroke="#fff" stroke-width="3" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - f)}" transform="rotate(-90 8 8)" stroke-linecap="round" style="transition:stroke-dashoffset var(--dur-3) var(--ease)"/></svg>`;
}
function drawPresence() {
  const p = $('#presence'); if (!p) return;
  const others = Object.entries(app.presence).filter(([u]) => u !== app.me.user);
  p.innerHTML = others.slice(0, 5).map(([u, x]) => avatar(x.name, 'sm')).join('') + (others.length > 5 ? `<span class="chip">+${others.length - 5}</span>` : '');
  p.title = others.map(([, x]) => `${x.name}${x.target ? ' · ' + x.target : ''}`).join('\n');
}
export function drawStatus() {
  const s = $('#statusbar'); if (!s || !app.D || !shell.viewer?.sheet) return;
  const v = shell.viewer.view;
  const railOff = shell.ws.classList.contains('no-rail'), inspOff = shell.ws.classList.contains('no-insp');
  s.innerHTML = `<button class="btn sm ghost icon" data-act="pane" data-arg="rail" aria-pressed="${!railOff}" title="${esc(t(railOff ? 'pane.showRail' : 'pane.hideRail'))} ( [ )">${icon('sidebar')}</button>
    <span class="row"><span class="dot ${app.conn ? 'live' : 'off'}"></span>${esc(app.conn ? t('st.live') : t('st.offline'))}</span>
    <span>${esc(t('st.saved', {t: app.confirmed.length ? ago(app.confirmed.at(-1).at) : '—'}))}</span>
    ${app.pending.length ? `<span class="row"><span class="spinner" style="width:10px;height:10px"></span>${esc(t('st.saving'))}</span>` : ''}
    ${app.busy ? `<span class="chip st-defer">${esc(t('st.busy.' + app.busy))}</span>` : ''}
    <span class="spacer"></span>
    <span>${esc(t('v.sheetN', {s: shell.viewer.sheet.id}))}</span><span class="num">${Math.round(v.k * 100)}%</span>
    <span class="row">${icon('undo')} <kbd>Ctrl Z</kbd></span><span class="row">${icon('keyboard')} <kbd>?</kbd></span>
    <button class="btn sm ghost icon" data-act="pane" data-arg="insp" aria-pressed="${!inspOff}" title="${esc(t(inspOff ? 'pane.showInsp' : 'pane.hideInsp'))} ( ] )">${icon('panel')}</button>`;
}

delegate(bar, {
  sheets: (_, b) => { const cur = shell.viewer?.sheet?.id; menu(b, [{label: t('nav.switchSheet')}, ...app.D.sheets.map(x => ({text: t('v.sheetN', {s: x.id}), icon: x.id === cur ? 'check' : 'layers', act: () => { go(jobHash('review')); setTimeout(() => shell.viewer.setSheet(x.id), 50); }}))]); },
  palette: () => openPalette(),
  mentions: (_, b) => { const L = mentions(); ls.set('mseen:' + app.job, L[0]?.seq || 0);
    menu(b, [{label: t('mn.title')}, ...L.slice(0, 12).map(m => ({text: `${m.by}: ${m.text.slice(0, 70)}`, icon: 'comment',
      act: () => go(jobHash('review', (app.M.holdBy(m.target) ? '?hold=' : '?obj=') + enc(m.target)))}))]); drawBar(); },
  lang: l => setLang(l),
  theme: () => toggleTheme(),
  user: (_, b) => menu(b, [{label: `${app.me.name} · ${t('role.' + app.me.role)}`},
    {text: getLang() === 'th' ? 'English' : 'ภาษาไทย', icon: 'text', hint: getLang() === 'th' ? 'EN' : 'TH', act: () => setLang(getLang() === 'th' ? 'en' : 'th')},
    {text: t('nav.theme'), icon: document.documentElement.dataset.theme === 'dark' ? 'sun' : 'moon', act: toggleTheme}, '-',
    {text: t('user.password'), icon: 'shield', act: changePassword},
    ...(canAi() ? [{text: t('ai.settings'), icon: 'play', act: aiSettings}] : []),
    ...(app.me.role === 'admin' ? [{text: t('nav.admin'), icon: 'user', act: () => go('#/admin')}] : []),
    {text: t('user.motion'), icon: 'eye', act: toggleMotion},
    ...(canAlert ? [{text: t(ls.get('alerts', false) && Notification.permission === 'granted' ? 'al.off' : 'al.on'), icon: 'info', act: toggleAlerts}] : []), {text: t('help.title'), icon: 'keyboard', hint: '?', act: help},
    ...(webInstall || installEvt ? [{text: t('app.install'), icon: 'download', act: install}] : []), '-',
    {text: t('user.logout'), icon: 'logout', act: logout}]),
});
function toggleTheme() {
  const dark = document.documentElement.dataset.theme === 'dark' || (!document.documentElement.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'light' : 'dark'; window.hitlNight?.(); ls.set('theme', dark ? 'light' : 'dark'); localStorage.setItem('hitl.theme', dark ? 'light' : 'dark');
  drawBar();
}
function toggleMotion() {
  const off = document.documentElement.dataset.motion !== 'off';
  document.documentElement.dataset.motion = off ? 'off' : ''; try { localStorage.setItem('hitl.motion', off ? 'off' : 'on'); } catch (e) { /* storage blocked */ }
  toast(t(off ? 'user.motionOff' : 'user.motionOn'));
}
async function changePassword() {
  let vals;
  const r = await dialog({title: t('user.password'), body: `<label class="field"><span>${esc(t('user.oldPw'))}</span><input class="input" type="password" id="pw-old" autocomplete="current-password" autofocus></label>
    <label class="field"><span>${esc(t('user.newPw'))}</span><input class="input" type="password" id="pw-new" autocomplete="new-password" minlength="8"></label>`,
    actions: [{label: t('common.cancel'), value: null}, {label: t('common.save'), value: 1, kind: 'primary'}],
    validate: (_, m) => { const n = m.querySelector('#pw-new'); if (n.value.length < 8) { invalid(n); return false; } vals = {old: m.querySelector('#pw-old').value, new: n.value}; return true; }});
  if (!r) return;
  try { await api('me/password', vals); toast(t('user.pwChanged'), {kind: 'ok'}); } catch (e) { toast(e.message, {kind: 'err'}); }
}
async function logout() { await api('logout', {}).catch(() => {}); app.es?.close(); location.hash = ''; location.reload(); }

// ---------- palette sources
function openPalette() {
  palette(() => {
    const groups = [];
    if (app.D) {
      const M = app.M;
      groups.push({group: t('pal.holds'), items: [...M.allHolds()].sort((x, y) => (M.hstate(x) === 'open' ? 0 : M.hstate(x) === 'defer' ? 1 : 2) - (M.hstate(y) === 'open' ? 0 : M.hstate(y) === 'defer' ? 1 : 2)).map(h => ({label: `${h.id} · ${M.name(h.ref)}`, sub: `${t('st.' + M.hstate(h))} · ${h.category} · ${h.reason}`, icon: 'flag',
        run: () => go(jobHash('review', `?hold=${enc(h.id)}`))}))});
      groups.push({group: t('pal.objects'), items: Object.keys(M.rowOf).map(id => ({label: M.name(id), sub: `${id} · ${M.rowOf[id].type || M.listOf[id]}`, icon: 'grid',
        run: () => go(jobHash('review', `?obj=${enc(id)}`))}))});
      groups.push({group: t('pal.sheets'), items: app.D.sheets.map(s => ({label: t('v.sheetN', {s: s.id}), icon: 'layers', run: () => { go(jobHash('review')); setTimeout(() => shell.viewer.setSheet(s.id), 50); }}))});
      groups.push({group: t('pal.views'), items: TABS.map(v => ({label: t('nav.' + v), icon: 'chevron', run: () => go(jobHash(v))}))});
    }
    groups.unshift({group: t('pal.commands'), items: [
      ...(app.D && app.M.gate().open ? [{label: t('rv.missionGo'), sub: t('rv.nextHold'), icon: 'play', run: () => { const h = app.M.allHolds().find(x => app.M.hstate(x) === 'open'); if (h) go(jobHash('review', `?hold=${enc(h.id)}`)); }}] : []),
      {label: t('nav.allJobs'), icon: 'grid', run: () => go('#/jobs')},
      {label: t('nav.theme'), icon: 'moon', run: toggleTheme},
      {label: getLang() === 'en' ? 'ภาษาไทย' : 'English', icon: 'info', run: () => setLang(getLang() === 'en' ? 'th' : 'en')},
      {label: t('help.title'), icon: 'keyboard', run: help},
      ...(app.me.role === 'admin' ? [{label: t('nav.admin'), icon: 'user', run: () => go('#/admin')}] : []),
    ]});
    return groups;
  });
}

// ---------- help / shortcuts
function help() {
  const g = {};
  // shortcuts bound at module load stored t() results before the dictionaries were loaded (raw keys): translate those again now
  const tr = x => (/^[a-z]+\.[A-Za-z.]+$/.test(x || '') ? t(x) : x);
  for (const b of shortcutList()) if (!b.when || b.when()) { const grp = tr(b.group) || t('help.general'), d = tr(b.desc); (g[grp] ??= new Map()).set(d, (g[grp].get(d) ? g[grp].get(d) + ' / ' : '') + b.k); }
  const fmt = k => k.split(' / ').map(x => x.split('+').map(p => `<kbd>${esc({mod: 'Ctrl', escape: 'Esc', arrowup: '↑', arrowdown: '↓'}[p] || p.toUpperCase())}</kbd>`).join(' ')).join(' ');
  dialog({title: t('help.title'), wide: true, body: `<p class="muted">${esc(t('help.intro'))}</p><div class="shortcuts">${Object.entries(g).map(([grp, m]) =>
    `<div><div class="eyebrow" style="margin-bottom:8px">${esc(grp)}</div>${[...m].map(([d, k]) => `<div class="sc"><span>${esc(d)}</span><span>${fmt(k)}</span></div>`).join('')}</div>`).join('')}</div>
    <div class="stack"><div class="eyebrow">${esc(t('help.workflow'))}</div><ol class="flow">${['1', '2', '3', '4'].map(n => `<li><span class="w-n">${n}</span><b>${esc(t('help.f' + n))}</b><span class="small muted">${esc(t('help.fd' + n))}</span></li>`).join('')}</ol></div>`,
    actions: [{label: t('common.close'), value: true, kind: 'primary'}]});
}

// ---------- conflicts (409): someone changed it first
setConflictHandler(async conflicts => {
  const c = conflicts[0], cur = c.current, n = conflicts.length;
  const what = cur.type === 'decide' ? `${t('dec.' + cur.data.d)}${cur.data.note ? ' — ' + cur.data.note : ''}` : cur.type === 'edit' ? `${cur.data.col} = ${cur.data.value ?? ''}` : cur.type;
  const r = await dialog({title: t('conf.title'), text: t('conf.text', {who: cur.name, when: ago(cur.at), target: c.target, n}),
    body: `<div class="banner info">${icon('info')}<span><b>${esc(cur.name)}</b>: ${esc(what)}</span></div>`,
    actions: [{label: t('conf.keep'), value: null}, {label: t('conf.mine'), value: true, kind: 'danger solid'}]});
  if (!r) toast(t('conf.kept'));
  return !!r;
});

// ---------- desktop alerts (opt-in from the user menu): while this tab is in the background, a comment that mentions me
// or a hold assigned to me raises a system notification; clicking it brings the tab back on that hold
const canAlert = 'Notification' in window;
function alertFor(e) {
  if (!e || !canAlert || !ls.get('alerts', false) || Notification.permission !== 'granted' || document.visibilityState === 'visible' || e.by === app.me?.user || !app.job) return;
  const me = app.me.user.toLowerCase(), job = app.job;
  const body = e.type === 'comment' && [...(e.data?.text || '').matchAll(/(^|\s)@([\w.-]+)/g)].some(m => m[2].toLowerCase() === me) ? t('al.mention', {who: e.name, text: e.data.text.slice(0, 140)})
    : e.type === 'assign' && e.data?.to === app.me.user ? t('al.assign', {who: e.name, h: e.target}) : null;
  if (!body) return;
  const n = new Notification(`${app.D?.job.dwg || job} · GCME PID Digitization`, {body, tag: `hitl-${job}-${e.seq}`, icon: 'icons/app-192.png'});
  n.onclick = () => { focus(); n.close(); if (app.job === job) go(`#/job/${enc(job)}/review?${app.M.holdBy(e.target) ? 'hold' : 'obj'}=${enc(e.target)}`); };
}
async function toggleAlerts() {
  if (ls.get('alerts', false)) { ls.set('alerts', false); return toast(t('al.offDone')); }
  const p = await Notification.requestPermission();   // from the menu click: a user gesture
  if (p === 'granted') { ls.set('alerts', true); toast(t('al.onDone'), {kind: 'ok'}); } else toast(t('al.denied'), {kind: 'err'});
}

// ---------- global events
on((what, d) => {
  if (what === 'event') alertFor(d);
  if (what === 'error') toast(d.status === 423 ? t('err.busy') : d.message, {kind: 'err'});
  if (what === 'rebased') { toast(t('rb.reload')); app.job = null; route(); return; }
  if (['state', 'remote', 'job'].includes(what)) { drawBar(); shell.current?.mod.on?.(what, d); drawStatus(); }
  else if (what === 'presence') { drawPresence(); shell.current?.mod.on?.(what, d); }
  else if (what === 'conn' || what === 'busy' || what === 'history') { drawStatus(); shell.current?.mod.on?.(what, d); }
  else shell.current?.mod.on?.(what, d);
  if (what === 'event' && d.by !== app.me?.user && ['writeback', 'rollback'].includes(d.type)) toast(t('ev.' + d.type, {who: d.name}));
});
onLang(() => { drawBar(); const c = shell.current; if (c) { unmount(); shell.current = c; mount(c); } drawStatus(); });

bind('mod+k', openPalette, {group: t('help.general'), desc: t('nav.search')});
bind('?', help, {group: t('help.general'), desc: t('help.title')});
bind('mod+z', async () => { const u = await undo(); if (u) toast(t('undo.done', {what: u.label || t('undo.change')})); }, {group: t('help.general'), desc: t('undo.undo'), when: () => !!app.job});
bind(['mod+shift+z', 'mod+y'], async () => { const u = await redo(); if (u) toast(t('undo.redone', {what: u.label || t('undo.change')})); }, {group: t('help.general'), desc: t('undo.redo'), when: () => !!app.job});
bind('[', () => togglePane('rail'), {group: t('help.view'), desc: t('help.toggleRail'), when: () => shell.current?.mod.workspace});
bind(']', () => togglePane('insp'), {group: t('help.view'), desc: t('help.toggleInsp'), when: () => shell.current?.mod.workspace});
bind('g', () => go('#/jobs'), {group: t('help.general'), desc: t('nav.allJobs')});

// ---------- sign-in
async function signIn(setup) {
  bar.innerHTML = ''; bar.hidden = true;
  main.innerHTML = `<div class="login"><aside class="login-hero" aria-hidden="true">
    <svg viewBox="0 0 400 220" class="lh-art">
      <rect class="eq" x="20" y="50" width="54" height="120" rx="27"/><text x="22" y="40">V-101</text>
      <circle class="eq" cx="150" cy="170" r="20"/><text x="132" y="205">P-101A</text>
      <rect class="eq" x="226" y="70" width="80" height="34" rx="17"/><text x="230" y="62">E-101</text>
      <rect class="eq" x="346" y="20" width="36" height="180" rx="18"/><text x="342" y="14">C-101</text>
      <path class="ln" d="M74 150H120V170H130M170 170H200V87H226M306 87H346"/><path class="fl" d="M74 150H120V170H130M170 170H200V87H226M306 87H346"/>
      <circle class="eq" cx="104" cy="150" r="9"/><path class="eq" d="M188 120l12 -7v14zM212 120l-12 -7v14z"/>
      <circle class="pin p-done" cx="104" cy="150" r="6"/><circle class="pin p-defer" cx="200" cy="120" r="6"/><circle class="pin p-open" cx="326" cy="87" r="6"/>
    </svg>
    <h2>${esc(t('login.heroTitle'))}</h2>
    <ul>${['1', '2', '3'].map(i => `<li>${icon('check')}${esc(t('login.hero' + i))}</li>`).join('')}</ul></aside>
  <form class="card" autocomplete="on">
    <div class="brand"><span class="brand-mark">${icon('check')}</span>GCME PID Digitization</div>
    <div class="stack"><h2>${esc(t(setup ? 'login.setupTitle' : 'login.title'))}</h2><p class="muted">${esc(t(setup ? 'login.setupText' : 'login.text'))}</p></div>
    <label class="field"><span>${esc(t('login.user'))}</span><input class="input lg" name="user" autocomplete="username" required autofocus></label>
    ${setup ? `<label class="field"><span>${esc(t('login.name'))}</span><input class="input" name="name" autocomplete="name"></label>` : ''}
    <label class="field"><span>${esc(t('login.password'))}</span><input class="input" name="password" type="password" autocomplete="${setup ? 'new-password' : 'current-password'}" required minlength="${setup ? 8 : 1}"></label>
    <div class="err-text" role="alert"></div>
    <button class="btn primary lg" type="submit">${esc(t(setup ? 'login.create' : 'login.signin'))}</button>
    <div class="row between small muted"><span>${esc(t('login.lang'))}</span><div class="seg"><button type="button" data-l="en" aria-pressed="${getLang() === 'en'}">EN</button><button type="button" data-l="th" aria-pressed="${getLang() === 'th'}">ไทย</button></div></div>
  </form></div>`;
  const f = $('form', main);
  f.querySelectorAll('[data-l]').forEach(b => (b.onclick = async () => { await setLang(b.dataset.l); signIn(setup); }));
  f.onsubmit = async e => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(f)), btn = $('button[type=submit]', f);
    btn.disabled = true;
    try {
      const r = await api(setup ? 'setup' : 'login', d);
      app.me = r.user; main.innerHTML = ''; start();
    } catch (err) {
      $('.err-text', f).textContent = err.message; btn.disabled = false;
      f.animate([{transform: 'translateX(-6px)'}, {transform: 'translateX(6px)'}, {transform: 'none'}], {duration: 240});
    }
  };
}

function start() {
  bar.hidden = false;
  if (!location.hash || location.hash === '#/login') history.replaceState(null, '', '#/jobs');
  route();
}
addEventListener('hashchange', route);
setAuthLost(() => { app.me = null; app.es?.close(); { const c = shell.current; shell.current = null; try { c?.mod.unmount?.(); } catch {} }   // the sign-in form replaces the page: a view kept as 'current' would be updated on dead DOM after the next sign-in
  toast(t('login.expired'), {kind: 'err'}); signIn(false); });

(async () => {
  const meP = api('me');   // in flight while the dictionaries load
  meP.catch(() => {});   // its error is shown below, once the strings exist
  await initI18n();
  watchSegs();   // sliding thumb on every button group (.seg)
  try {
    const me = await meP; app.local = me.local;
    if (me.user) { app.me = me.user; start(); }
    else if (me.setup && me.local) signIn(true);
    else if (me.setup) { main.innerHTML = `<div class="login"><div class="card"><h3>${esc(t('login.setupTitle'))}</h3><p class="muted">${esc(t('login.setupRemote'))}</p></div></div>`; }
    else signIn(false);
  } catch (e) {
    main.innerHTML = `<div class="login"><div class="card"><h3>${esc(t('err.server'))}</h3><p class="muted">${esc(e.message)}</p></div></div>`;
  }
})();

export {toast, alertBox, ask, changed};
