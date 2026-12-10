// App state: signed-in user, the open job, its event log (confirmed + pending), presence, undo/redo.
// The review state is always fold(confirmed + pending); the server log is the truth.
import {api, ApiError, stream} from './api.js';
import {model} from './lib/rules.js';

export const app = {
  me: null, job: null, D: null, M: null, S: emptyState(), seq: 0,
  confirmed: [], pending: [], presence: {}, conn: false, busy: null, written: null,
  undo: [], redo: [], es: null,
};
const subs = new Set();
export const on = f => (subs.add(f), () => subs.delete(f));
export const changed = (what, data) => subs.forEach(f => f(what, data));
let conflictHandler = async () => false;
export const setConflictHandler = f => (conflictHandler = f);

function emptyState() { return {holds: {}, edits: {}, newHolds: [], packages: [], comments: {}, assign: {}, verified: {}, checked: {}, markups: [], added: {}, deleted: {}, geom: {}}; }

// keep in step with server/events.py key()
export function key(e) {
  const t = e.target, ty = e.type;
  if (ty === 'decide' || ty === 'clear') return 'h:' + t;
  if (ty === 'edit') return `e:${t}#${e.data?.col}`;
  if (ty === 'assign') return 'a:' + t;
  if (ty === 'verify' || ty === 'unverify') return 'v:' + t;
  if (ty === 'flag' || ty === 'unflag') return 'f:' + t;
  if (ty.startsWith('package.')) return 'p:' + t;
  if (ty === 'check' || ty === 'uncheck') return 'k:' + t;
  if (ty.startsWith('markup.')) return 'm:' + t;
  if (ty === 'obj.add' || ty === 'obj.delete' || ty === 'obj.restore' || ty === 'geom') return 'g:' + t;
  return null;
}

// keep in step with server/events.py fold()
export function fold(evs) {
  const S = emptyState(), pk = new Map(), mk = new Map();
  for (const e of evs) {
    const t = e.target, d = e.data || {}, who = e.name || e.by;
    switch (e.type) {
      case 'decide': S.holds[t] = {d: d.d, note: d.note || '', by: who, at: e.at}; break;
      case 'clear': delete S.holds[t]; break;
      case 'edit': {
        delete S.checked[t];
        const ed = S.edits[t] ??= {};
        if (d.reset) delete ed[d.col]; else ed[d.col] = d.value ?? '';
        if (!Object.keys(ed).length) delete S.edits[t];
        break;
      }
      case 'flag': S.newHolds = S.newHolds.filter(h => h.id !== t).concat({...d, id: t, by: who, at: e.at}); break;
      case 'unflag': S.newHolds = S.newHolds.filter(h => h.id !== t); break;
      case 'comment': (S.comments[t] ??= []).push({text: d.text || '', by: who, at: e.at, seq: e.seq}); break;
      case 'assign': if (d.to) S.assign[t] = d.to; else delete S.assign[t]; break;
      case 'verify': S.verified[t] = {by: who, at: e.at}; break;
      case 'unverify': delete S.verified[t]; break;
      case 'check': S.checked[t] = {by: who, at: e.at}; break;
      case 'uncheck': delete S.checked[t]; break;
      case 'package.save': pk.set(t, {...(pk.get(t) || {}), ...d, id: t, by: who, at: e.at}); break;
      case 'package.delete': pk.delete(t); break;
      case 'markup.save': mk.set(t, {...(mk.get(t) || {}), ...d, id: t, by: who, at: e.at}); break;
      case 'markup.delete': mk.delete(t); break;
      case 'obj.add': S.added[t] = {...d, id: t, by: who, at: e.at}; delete S.deleted[t]; break;
      case 'obj.delete': S.deleted[t] = {into: d.into ?? '', by: who, at: e.at}; delete S.checked[t]; break;   // an added object stays in `added` so undo can restore it
      case 'obj.restore': delete S.deleted[t]; break;
      case 'geom': delete S.checked[t]; if (d.reset) delete S.geom[t]; else S.geom[t] = d; break;   // replaces the geometry as a whole
      case 'rebase': {   // the hold list changed: re-map hold ids (system event)
        const m = new Map(Object.entries(d.map || {})), gone = new Set((d.gone || []).map(g => g.id));
        for (const k of ['holds', 'assign', 'verified', 'comments'])
          S[k] = Object.fromEntries(Object.entries(S[k]).filter(([i]) => !gone.has(i)).map(([i, v]) => [m.has(i) ? m.get(i) : i, v]));
        for (const v of mk.values()) { if (gone.has(v.hold)) v.hold = ''; else if (m.has(v.hold)) v.hold = m.get(v.hold); }
        break;
      }
    }
  }
  S.packages = [...pk.values()];
  S.markups = [...mk.values()];
  return S;
}

function refold(what = 'state') {
  app.S = fold(app.confirmed.concat(app.pending));
  app.M?.sync();
  changed(what);
}
const lastSeq = k => { for (let i = app.confirmed.length - 1; i >= 0; i--) if (key(app.confirmed[i]) === k) return app.confirmed[i].seq; return 0; };
export const lastRebase = () => app.confirmed.findLast(e => e.type === 'rebase');
export const lastEvent = k => { for (let i = app.confirmed.length - 1; i >= 0; i--) if (key(app.confirmed[i]) === k) return app.confirmed[i]; return null; };

function addConfirmed(evs) {
  let added = false;
  const have = new Set(app.confirmed.map(e => e.seq));
  for (const e of evs) if (!have.has(e.seq)) { app.confirmed.push(e); have.add(e.seq); added = true; }
  if (added) { app.confirmed.sort((a, b) => a.seq - b.seq); app.seq = app.confirmed.at(-1)?.seq || 0; }
  return added;
}

// events fetched after a gap: a rebase among them means our hold list (app.D) is stale, so reload instead of folding
function catchUp(evs) {
  const have = new Set(app.confirmed.map(e => e.seq));
  if (evs.some(e => e.type === 'rebase' && !have.has(e.seq))) return changed('rebased');
  if (addConfirmed(evs)) refold('remote');
}

export async function loadJob(name) {
  app.es?.close();
  Object.assign(app, {job: name, D: null, M: null, confirmed: [], pending: [], undo: [], redo: [], presence: {}, S: emptyState()});
  changed('loading');
  const D = await api('job/' + encodeURIComponent(name));
  app.D = D; app.busy = D.busy; app.written = D.written; app.presence = D.presence || {};
  addConfirmed(D.events || []);
  app.S = fold(app.confirmed);
  app.M = model(D, () => app.S);
  app.M.sync();
  app.es = stream(name, onLive);
  changed('job');
}

async function onLive(m) {
  if (m.type === 'conn') {
    const was = app.conn; app.conn = m.ok; changed('conn');
    if (m.ok && !was && app.job && app.D) {  // reconnected: catch up on anything missed
      try { catchUp(await api(`job/${encodeURIComponent(app.job)}/events?since=${app.seq}`)); } catch (e) { /* next reconnect */ }
    }
    return;
  }
  if (m.type === 'event' && m.event.type === 'rebase' && !app.confirmed.some(e => e.seq === m.event.seq)) { changed('rebased'); return; }
  if (m.type === 'event') { if (addConfirmed([m.event])) refold(m.event.by === app.me?.user ? 'state' : 'remote'); changed('event', m.event); return; }
  if (m.type === 'presence') { app.presence = m.users || {}; changed('presence'); return; }
  if (m.type === 'cursor') { if (m.user !== app.me?.user) changed('cursor', m); return; }
  if (m.type === 'busy') { app.busy = m.busy; changed('busy', m); return; }
  if (m.type === 'wb.done') app.written = m.result;
  changed(m.type, m);
}

// inverse of an event against the current state (for undo)
function inverse(e) {
  const S = app.S, t = e.target;
  switch (e.type) {
    case 'decide': case 'clear': { const p = S.holds[t]; return p ? {type: 'decide', target: t, data: {d: p.d, note: p.note}} : {type: 'clear', target: t}; }
    case 'edit': { const p = S.edits[t]?.[e.data.col]; return p === undefined ? {type: 'edit', target: t, data: {col: e.data.col, reset: true}} : {type: 'edit', target: t, data: {col: e.data.col, value: p}}; }
    case 'flag': return {type: 'unflag', target: t};
    case 'unflag': { const p = S.newHolds.find(h => h.id === t); return p ? {type: 'flag', target: t, data: p} : null; }
    case 'assign': return {type: 'assign', target: t, data: {to: S.assign[t] || ''}};
    case 'verify': return {type: 'unverify', target: t};
    case 'unverify': return S.verified[t] ? {type: 'verify', target: t} : null;
    case 'check': return {type: 'uncheck', target: t};
    case 'uncheck': return S.checked[t] ? {type: 'check', target: t} : null;
    case 'package.save': { const p = S.packages.find(x => x.id === t); return p ? {type: 'package.save', target: t, data: strip(p)} : {type: 'package.delete', target: t}; }
    case 'package.delete': { const p = S.packages.find(x => x.id === t); return p ? {type: 'package.save', target: t, data: strip(p)} : null; }
    case 'markup.save': { const p = S.markups.find(x => x.id === t); return p ? {type: 'markup.save', target: t, data: strip(p)} : {type: 'markup.delete', target: t}; }
    case 'markup.delete': { const p = S.markups.find(x => x.id === t); return p ? {type: 'markup.save', target: t, data: strip(p)} : null; }
    case 'geom': { const p = S.geom[t]; return {type: 'geom', target: t, data: p || {reset: true}}; }
    case 'obj.add': return {type: 'obj.delete', target: t};
    case 'obj.delete': return S.deleted[t] ? null : {type: 'obj.restore', target: t};
    case 'obj.restore': return S.deleted[t] ? {type: 'obj.delete', target: t, data: {into: S.deleted[t].into}} : null;
    default: return null;
  }
}
const strip = p => { const {id, by, at, ...d} = p; return d; };

/**
 * Record user actions. Applied at once (optimistic), confirmed by the server, rolled back on error.
 * Returns true when stored. label: shown in Undo toasts; undoable=false for undo/redo themselves.
 */
export async function emit(evs, {label = '', undoable = true, force = false} = {}) {
  if (!app.job || !evs.length) return false;
  if (app.busy === 'writeback') { changed('error', new ApiError(423, {error: 'busy'})); return false; }
  const inv = undoable ? evs.map(inverse).filter(Boolean).reverse() : null;
  const tmp = evs.map((e, i) => ({...e, seq: Infinity, by: app.me.user, name: app.me.name, at: new Date().toISOString(), _tmp: Date.now() + i, base: lastSeq(key(e))}));
  app.pending.push(...tmp); refold();
  try {
    const r = await api(`job/${encodeURIComponent(app.job)}/events`, {events: tmp.map(({seq, by, name, at, _tmp, ...e}) => e), force, seen: app.seq});
    app.pending = app.pending.filter(e => !tmp.includes(e));
    addConfirmed(r.events); refold();
    if (inv && inv.length) { app.undo.push({label, evs, inv}); app.redo = []; if (app.undo.length > 100) app.undo.shift(); changed('history'); }
    return true;
  } catch (err) {
    app.pending = app.pending.filter(e => !tmp.includes(e)); refold();
    if (err.status === 409 && err.body.rebase) { changed('rebased'); return false; }
    if (err.status === 409) {
      if (await conflictHandler(err.body.conflicts || [])) return emit(evs, {label, undoable, force: true});
      await resync();   // keep theirs: make sure we show what the server has
    }
    if (err.status !== 409) changed('error', err);
    return false;
  }
}

export async function resync() {
  try { catchUp(await api(`job/${encodeURIComponent(app.job)}/events?since=0`)); } catch (e) { /* next reconnect */ }
}

export async function undo() {
  const u = app.undo.pop(); if (!u) return null;
  if (await emit(u.inv, {undoable: false})) { app.redo.push(u); changed('history'); return u; }
  app.undo.push(u); return null;
}
export async function redo() {
  const u = app.redo.pop(); if (!u) return null;
  if (await emit(u.evs, {undoable: false})) { app.undo.push(u); changed('history'); return u; }
  app.redo.push(u); return null;
}

let presT = null, presTarget;
export function present(target) {
  if (!app.job || target === presTarget) return;
  presTarget = target;
  const send = () => api(`job/${encodeURIComponent(app.job)}/presence`, {target: presTarget ?? null}).catch(() => {});
  clearInterval(presT); send(); presT = setInterval(send, 25000);
}
export const othersOn = target => Object.entries(app.presence).filter(([u, p]) => u !== app.me?.user && p.target === target).map(([u, p]) => p.name);
