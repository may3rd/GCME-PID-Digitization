// AI digitization: settings dialog (provider, key, model, thinking), "New digitization" dialog, and the run page (#/run/<job>).
import {$, ago, delegate, enc, esc, icon} from '../util.js';
import {t} from '../i18n.js';
import {app} from '../store.js';
import {api, send, stream} from '../api.js';
import {dialog, invalid} from '../ui/modal.js';
import {toast} from '../ui/toast.js';

export const canAi = () => ['lead', 'admin'].includes(app.me?.role);
const DRAWING = /\.(pdf|png|jpe?g|tiff?)$/i;
const num = v => Number(v || 0).toLocaleString(document.documentElement.lang);

// ---------- settings: the key goes to the server once and is never sent back
export async function aiSettings() {
  let s;
  try { s = await api('ai/settings'); } catch (e) { toast(e.message, {kind: 'err'}); return null; }
  const read = m => {
    const key = m.querySelector('#ai-key').value.trim();
    const tsKey = m.querySelector('#ai-ts-key').value.trim();
    return {provider: m.querySelector('#ai-prov').value, model: m.querySelector('#ai-model').value.trim(), thinking: m.querySelector('#ai-think').value, stepModels: Object.fromEntries([...m.querySelectorAll('.ai-step')].map(i => [i.dataset.step, i.value.trim()])), ...(key ? {key} : {}), ...(tsKey ? {typesafeKey: tsKey} : {})};
  };
  const provOf = id => s.providers.find(p => p.id === id);
  const syncKeyField = (m, id, hasKey) => {
    const p = provOf(id), keyRow = m.querySelector('#ai-key-row'), keyIn = m.querySelector('#ai-key'), forget = m.querySelector('#ai-forget');
    const needsKey = !p || p.needs_key !== false;
    keyRow.hidden = !needsKey; forget.hidden = !needsKey;
    keyIn.placeholder = t(hasKey ? 'ai.keySaved' : 'ai.keyNone');
  };
  const save = async m => { s = await api('ai/settings', read(m)); m.querySelector('#ai-key').value = ''; m.querySelector('#ai-ts-key').value = ''; m.querySelector('#ai-ts-key').placeholder = t(s.hasTypesafeKey ? 'ai.keySaved' : 'ai.tsKeyNone'); syncKeyField(m, s.provider, s.hasKey); return s; };
  const ok = await dialog({title: t('ai.settings'), text: t('ai.settingsText'),
    body: `${s.secure ? '' : `<div class="banner warn">${icon('warn')}<span>${esc(t('ai.insecure'))}</span></div>`}
      <label class="field"><span>${esc(t('ai.provider'))}</span><select class="select" id="ai-prov">${s.providers.map(p =>
        `<option value="${esc(p.id)}" ${p.id === s.provider ? 'selected' : ''} ${p.ready ? '' : 'disabled'}>${esc(p.label)}${p.ready ? '' : ' · ' + esc(t('ai.soon'))}</option>`).join('')}</select></label>
      <label class="field" id="ai-key-row"><span>${esc(t('ai.key'))}</span><input class="input" id="ai-key" type="password" autocomplete="off" spellcheck="false" placeholder="${esc(t(s.hasKey ? 'ai.keySaved' : 'ai.keyNone'))}"></label>
      <label class="field"><span>${esc(t('ai.tsKey'))}</span><input class="input" id="ai-ts-key" type="password" autocomplete="off" spellcheck="false" placeholder="${esc(t(s.hasTypesafeKey ? 'ai.keySaved' : 'ai.tsKeyNone'))}"></label>
      <label class="field"><span>${esc(t('ai.model'))}</span><div class="row"><input class="input" id="ai-model" list="ai-models" value="${esc(s.model)}" placeholder="${esc(t('ai.modelDefault'))}" spellcheck="false"><datalist id="ai-models"></datalist>
        <button class="btn" type="button" id="ai-list">${esc(t('ai.listModels'))}</button></div></label>
      <details class="field" ${Object.keys(s.stepModels || {}).length ? 'open' : ''}><summary>${esc(t('ai.steps'))}</summary>
        ${s.steps.map(k => `<label class="field"><span>${esc(t('ai.step.' + k))}</span><input class="input ai-step" data-step="${esc(k)}" list="ai-models" value="${esc((s.stepModels || {})[k] || '')}" placeholder="${esc(t('ai.stepDefault'))}" spellcheck="false"></label>`).join('')}
        <p class="small faint">${esc(t('ai.stepsNote'))}</p></details>
      <label class="field"><span>${esc(t('ai.thinking'))}</span><select class="select" id="ai-think">${s.thinkingModes.map(k => `<option value="${k}" ${k === s.thinking ? 'selected' : ''}>${esc(t('ai.think.' + k))}</option>`).join('')}</select></label>
      <div class="row"><button class="btn" type="button" id="ai-test">${icon('play')}${esc(t('ai.test'))}</button><button class="btn ghost" type="button" id="ai-forget">${esc(t('ai.forget'))}</button>
        <span class="small muted grow" id="ai-msg" aria-live="polite"></span></div>
      <p class="small faint">${esc(t('ai.keyNote'))}</p>`,
    actions: [{label: t('common.cancel'), value: null}, {label: t('common.save'), value: true, kind: 'primary'}],
    validate: async (_, m) => { try { await save(m); return true; } catch (e) { m.querySelector('#ai-msg').textContent = e.message; return false; } },
    onOpen: m => {
      const testBtn = m.querySelector('#ai-test');
      const resetTest = () => testBtn.classList.remove('ok');
      syncKeyField(m, s.provider, s.hasKey);
      m.querySelector('#ai-prov').onchange = e => {   // another provider: its own key and model
        m.querySelector('#ai-model').value = provOf(e.target.value)?.default_model || '';
        m.querySelectorAll('.ai-step').forEach(i => { i.value = ''; });
        m.querySelector('#ai-models').innerHTML = ''; syncKeyField(m, e.target.value, false); resetTest();
      };
      m.querySelector('#ai-key').oninput = resetTest;
      m.querySelector('#ai-model').oninput = resetTest;
      const msg = m.querySelector('#ai-msg'), run = async (b, fn) => { b.disabled = true; msg.textContent = '…'; try { msg.textContent = await fn(); } catch (e) { msg.textContent = e.message; } b.disabled = false; };
      m.querySelector('#ai-list').onclick = e => run(e.currentTarget, async () => {
        await save(m); const ids = await api('ai/models');
        m.querySelector('#ai-models').innerHTML = ids.map(i => `<option value="${esc(i)}">`).join(''); return t('ai.modelsN', {n: ids.length});
      });
      testBtn.onclick = e => run(e.currentTarget, async () => { resetTest(); await save(m); const r = await api('ai/test', {}); testBtn.classList.add('ok'); return t('ai.testOk', {r: r.reply || 'OK'}); });
      m.querySelector('#ai-forget').onclick = e => run(e.currentTarget, async () => { s = await api('ai/settings', {key: '', typesafeKey: ''}); m.querySelector('#ai-key').placeholder = t('ai.keyNone'); m.querySelector('#ai-ts-key').placeholder = t('ai.tsKeyNone'); resetTest(); return t('ai.forgot'); });
    }});
  return ok ? s : null;
}
export const aiUsable = x => {
  if (!x) return false;
  if (x.provider === 'mock') return true;
  const p = (x.providers || []).find(q => q.id === x.provider);
  return Boolean(p && p.ready && (p.needs_key === false || x.hasKey));
};
async function ready() {   // settings ready to run (API key for API providers, or installed CLI harness)
  let s = await api('ai/settings');
  if (!aiUsable(s)) s = await aiSettings();
  return aiUsable(s) ? s : null;
}
const limitsHtml = s => `<div class="row"><label class="field grow"><span>${esc(t('ai.maxTurns'))}</span><input class="input" id="ai-turns" type="number" min="1" max="5000" value="400"></label>
    <label class="field grow"><span>${esc(t('ai.maxTokens'))}</span><input class="input" id="ai-tokens" type="number" min="1" max="500" value="20"></label></div>
  <div class="banner info">${icon('info')}<span>${esc(t('ai.costNote', {m: s.model || s.provider}))}</span></div>`;
const limitsOf = m => ({max_turns: +m.querySelector('#ai-turns').value || 400, max_tokens: Math.round((+m.querySelector('#ai-tokens').value || 20) * 1e6)});

// ---------- new digitization: drawings in, one job (or one per drawing), run started
export async function newDigitization(go) {
  let s;
  try { s = await ready(); } catch (e) { return toast(e.message, {kind: 'err'}); }
  if (!s) return;
  let files = [], out = null;
  const r = await dialog({title: t('ai.new'), text: t('ai.newText'),
    body: `<div class="dropzone" id="dz" role="button" tabindex="0">${icon('folder')}<b>${esc(t('ai.drop'))}</b><span class="small muted">${esc(t('ai.dropHint'))}</span>
        <span class="small" id="dz-msg" aria-live="polite"></span><input type="file" id="dz-in" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" multiple hidden></div>
      <label class="field"><span>${esc(t('ai.jobName'))}</span><input class="input" id="ai-name" maxlength="80"></label>
      <label class="row small"><input type="checkbox" id="ai-each"> ${esc(t('ai.each'))}</label>
      ${limitsHtml(s)}`,
    actions: [{label: t('common.cancel'), value: null}, {label: t('ai.start'), value: true, kind: 'primary'}],
    onOpen: m => {
      const dz = m.querySelector('#dz'), inp = m.querySelector('#dz-in'), msg = m.querySelector('#dz-msg'), name = m.querySelector('#ai-name');
      const add = list => {
        files = files.concat([...list].filter(f => DRAWING.test(f.name) && !files.some(x => x.name === f.name)));
        msg.textContent = files.length ? files.map(f => f.name).join(', ') : t('ai.dropNone');
        if (files.length && !name.value) name.value = files[0].name.replace(/\.[^.]+$/, '');
      };
      dz.onclick = () => dz.classList.contains('busy') || inp.click();
      dz.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); dz.click(); } };
      inp.onchange = () => add(inp.files);
      dz.ondragover = e => { e.preventDefault(); dz.classList.add('over'); };
      dz.ondragleave = () => dz.classList.remove('over');
      dz.ondrop = e => { e.preventDefault(); dz.classList.remove('over'); add(e.dataTransfer.files); };
    },
    validate: async (_, m) => {
      const dz = m.querySelector('#dz'), msg = m.querySelector('#dz-msg'), name = m.querySelector('#ai-name');
      if (!files.length) { msg.textContent = t('ai.dropNone'); invalid(dz); return false; }
      const each = m.querySelector('#ai-each').checked && files.length > 1;
      if (!each && !name.value.trim()) { invalid(name); return false; }
      const groups = each ? files.map(f => [f.name.replace(/\.[^.]+$/, ''), [f]]) : [[name.value.trim(), files]];
      dz.classList.add('busy');
      try {
        out = [];
        for (const [jobName, fs] of groups) {
          const {name: n} = await api('ai/new', {name: jobName});
          for (const [i, f] of fs.entries()) {
            msg.textContent = t('jobs.uploading', {i: i + 1, n: fs.length});
            const up = await send(`/api/ai/new/${enc(n)}/file?name=${enc(f.name)}`, {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: f});
            if (!up.ok) throw new Error((await up.json().catch(() => ({}))).error || `HTTP ${up.status}`);
          }
          await api(`job/${enc(n)}/ai/start`, {limits: limitsOf(m)});
          out.push(n);
        }
        return true;
      } catch (e) { dz.classList.remove('busy'); msg.textContent = e.message; return false; }
    }});
  if (!r || !out) return;
  toast(t('ai.started', {n: out.length}), {kind: 'ok'});
  go(out.length === 1 ? `#/run/${enc(out[0])}` : '#/jobs');
}

// ---------- run page
let ctx, root, name, runs = [], cur = null, es = null, pending = false;
const ST = {running: 'st-open', done: 'st-accept', failed: 'st-reject', refused: 'st-reject', limit: 'st-defer', cancelled: 'st-defer', interrupted: 'st-defer'};

export default {
  mount(c) {
    ctx = c; name = c.route.arg;
    root = document.createElement('div'); root.className = 'page run-page'; c.main.append(root);
    root.innerHTML = `<div class="page-in"><div class="ar-prog" id="ar-prog" hidden></div><div class="page-h"><div class="grow"><span class="eyebrow">${esc(t('ai.run'))}</span><h1>${esc(name)}</h1></div>
        <select class="select" id="ar-pick" style="width:auto" aria-label="${esc(t('ai.history'))}" hidden></select><span id="ar-acts" class="row"></span></div>
      <div class="kpis" id="ar-k"></div><p class="small" id="ar-err"></p>
      <section class="card run-card"><div class="card-h"><h4>${esc(t('ai.log'))}</h4><span class="spacer"></span><span class="small muted" id="ar-n"></span></div><div class="runlog" id="ar-log" tabindex="0"></div></section></div>`;
    delegate(root, {start, cancel, review: () => c.go(`#/job/${enc(name)}/review`), jobs: () => c.go('#/jobs')});
    $('#ar-pick').onchange = e => show(e.target.value);
    es = stream(name, live);
    refresh();
  },
  unmount() { es?.close(); es = null; root?.remove(); },
};

async function refresh(keep) {
  try {
    const [rs, js] = await Promise.all([api(`job/${enc(name)}/ai/runs`), api('jobs')]);
    runs = rs; pending = !!js.find(j => j.name === name)?.pending;
    const pick = $('#ar-pick'); pick.hidden = runs.length < 2;
    pick.innerHTML = runs.map(r => `<option value="${esc(r.id)}">${esc(r.id)} · ${esc(t('ai.st.' + r.status))}</option>`).join('');
    await show(keep && runs.some(r => r.id === cur?.id) ? cur.id : runs[0]?.id);
  } catch (e) { toast(e.message, {kind: 'err'}); ctx.go('#/jobs'); }
}
async function show(id) {
  cur = id ? await api(`job/${enc(name)}/ai/runs/${enc(id)}?tail=1000`) : null;
  if (cur) $('#ar-pick').value = cur.id;
  const log = $('#ar-log'); log.innerHTML = cur ? cur.log.map(line).join('') : `<div class="empty"><p>${esc(t('ai.noRun'))}</p></div>`;
  log.scrollTop = log.scrollHeight;
  head();
}
// the pipeline's steps, in the order the skill reports them (skill_runner.PHASE_HINTS); any other phase text shows as a moving bar
const PHASES = ['render', 'symbols', 'topology', 'recovery', 'merge', 'labels', 'flow', 'qa', 'deliver'];
function progress() {
  const r = cur, box = $('#ar-prog'); if (!box) return;
  box.hidden = !r || (r.status !== 'running' && r.status !== 'done' && !PHASES.includes(r.phase));
  if (box.hidden) return;
  const live = r.status === 'running', i = r.status === 'done' || r.phase === 'done' ? PHASES.length : PHASES.indexOf(r.phase), known = i >= 0;
  const txt = live ? (known ? t('ai.stepOf', {n: i + 1, m: PHASES.length, s: t('ai.ph.' + r.phase)}) : r.phase ? t('ai.stepNow', {s: r.phase}) : t('ai.stepWait')) : r.status === 'done' ? t('ai.stepDone') : known ? t('ai.stepStopped', {s: t('ai.ph.' + r.phase)}) : '';
  const sig = [r.status, r.phase, i, txt].join('|'); if (box.dataset.sig === sig) return;   // usage ticks call head() often: rebuilding would restart the animation
  box.dataset.sig = sig;
  box.className = 'ar-prog' + (live ? ' live' : '') + (live && !known ? ' wait' : '') + (r.status === 'done' ? ' ok' : '') + (!live && r.status !== 'done' ? ' stopped' : '');
  box.innerHTML = `<div class="ar-steps" role="progressbar" aria-valuemin="0" aria-valuemax="${PHASES.length}" aria-valuenow="${known ? Math.min(i, PHASES.length) : 0}" aria-valuetext="${esc(txt)}">${PHASES.map((p, k) => `<span class="ar-step${k < i ? ' done' : k === i ? ' cur' : ''}" title="${esc(t('ai.ph.' + p))}"></span>`).join('')}</div>
    <div class="ar-names">${PHASES.map((p, k) => `<span class="${k < i ? 'done' : k === i ? 'cur' : ''}">${esc(t('ai.ph.' + p))}</span>`).join('')}</div><p class="small ar-now">${esc(txt)}</p>`;
}
function head() {
  const r = cur, live = r?.status === 'running';
  progress();
  $('#ar-k').innerHTML = !r ? '' : [['ai.k.status', `<span class="chip ${ST[r.status] || ''}${live ? ' running' : ''}">${live ? '<span class="spinner sm" aria-hidden="true"></span>' : ''}${esc(t('ai.st.' + r.status))}</span>`], ['ai.k.phase', esc(r.phase || '—')],
    ['ai.k.turns', `${num(r.usage.turns)} / ${num(r.limits.max_turns)}`], ['ai.k.tokens', `${num(r.usage.in + r.usage.out)}`], ['ai.k.model', esc(r.model || r.provider)]]
    .map(([k, v]) => `<div class="kpi"><span class="k-l">${esc(t(k))}</span><span class="k-v sm">${v}</span></div>`).join('');
  $('#ar-err').textContent = r ? [r.error, r.status !== 'running' && r.started ? t('ai.by', {who: r.name, when: ago(r.started)}) : ''].filter(Boolean).join(' · ') : '';
  $('#ar-n').textContent = r ? t('ai.lines', {n: $('#ar-log').children.length}) : '';
  $('#ar-acts').innerHTML = `<button class="btn ghost" data-act="jobs">${esc(t('nav.allJobs'))}</button>
    ${live ? `<button class="btn danger" data-act="cancel">${icon('x')}${esc(t('ai.cancel'))}</button>` : `<button class="btn ${pending ? 'primary' : ''}" data-act="start">${icon('play')}${esc(t(runs.length ? 'ai.again' : 'ai.start'))}</button>`}
    ${pending ? '' : `<button class="btn primary" data-act="review">${esc(t('ai.openReview'))}</button>`}`;
}
const hhmm = at => new Date(at).toLocaleTimeString(document.documentElement.lang, {hour12: false});
function line(l) {
  const text = l.kind === 'tool' ? `${l.name}  ${l.input ?? ''}` : l.kind === 'result' ? `${l.name} → ${l.text ?? ''}` : l.kind === 'end' ? t('ai.agentEnd') : l.text ?? '';
  return `<div class="rl k-${esc(l.kind)}${l.error ? ' err' : ''}"><span class="rl-t">${esc(hhmm(l.at))}</span><span class="rl-a">${esc(l.agent || '')}</span><span class="rl-x">${esc(text)}</span></div>`;
}
function live(m) {
  if (!cur || !root?.isConnected) return;
  const on = cur.status === 'running';
  if (m.type === 'ai.line' && on) {
    const log = $('#ar-log'), stick = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
    log.insertAdjacentHTML('beforeend', line(m.line));
    while (log.children.length > 1500) log.firstElementChild.remove();
    if (stick) log.scrollTop = log.scrollHeight;
    $('#ar-n').textContent = t('ai.lines', {n: log.children.length});
  }
  if (m.type === 'ai.phase' && on) { cur.phase = m.phase; head(); }
  if (m.type === 'ai.usage' && on) { cur.usage = m.usage; head(); }
  if (m.type === 'ai.done' || (m.type === 'busy' && m.busy === 'ai' && !on)) refresh(m.type === 'ai.done');
}
async function start() {
  let s;
  try { s = await ready(); } catch (e) { return toast(e.message, {kind: 'err'}); }
  if (!s) return;
  let lim;
  const ok = await dialog({title: t(pending ? 'ai.start' : 'ai.again'), text: t(pending ? 'ai.startText' : 'ai.againText'), body: limitsHtml(s),
    actions: [{label: t('common.cancel'), value: null}, {label: t('ai.start'), value: true, kind: 'primary'}], validate: (_, m) => { lim = limitsOf(m); return true; }});
  if (!ok) return;
  try { await api(`job/${enc(name)}/ai/start`, {limits: lim}); await refresh(); } catch (e) { toast(e.message, {kind: 'err', timeout: 8000}); }
}
async function cancel() {
  try { await api(`job/${enc(name)}/ai/cancel`, {}); toast(t('ai.cancelling')); } catch (e) { toast(e.message, {kind: 'err'}); }
}
