// Pure line-editing geometry for the review: redraw / trim / extend / split / combine.
// A line is {path: [[x,y]…], run: [ids], from, to}. Coordinates are 600 dpi sheet px. Runs are never recomputed from geometry:
// every op keeps the reader's run and returns `items` [{id, keep, gained}] for the reviewer to confirm.
// ctx = {centreOf(id) -> [x,y]|null, endAt(p) -> node id|null, hits(path) -> ids near it, openAt(p) -> "OPEN@x,y"}
import {along} from './rules.js';

export const length = p => p.slice(1).reduce((s, q, i) => s + Math.hypot(q[0] - p[i][0], q[1] - p[i][1]), 0);
// the part of a path between arc positions s0 and s1 (end points interpolated)
export function slice(path, s0, s1) {
  const out = []; let acc = 0;
  const at = (a, b, u) => [Math.round(a[0] + (b[0] - a[0]) * u), Math.round(a[1] + (b[1] - a[1]) * u)];
  for (let i = 0; i < path.length - 1; i++) {
    const a = path[i], b = path[i + 1], L = Math.hypot(b[0] - a[0], b[1] - a[1]), e = acc + L;
    if (e > s0 && acc < s1 || (L === 0 && acc >= s0 && acc <= s1)) {
      if (!out.length) out.push(s0 > acc && L ? at(a, b, (s0 - acc) / L) : a.slice());
      out.push(s1 < e && L ? at(a, b, (s1 - acc) / L) : b.slice());
    }
    acc = e;
  }
  return out.length > 1 ? out : [path[0].slice(), path.at(-1).slice()];
}
const pos = (path, ctx, id) => { const c = ctx.centreOf(id); return c ? along(path, c).s : null; };
// old run items keep their order; gained items go in where their position along the path puts them
export function mergeRun(old, gained, path, ctx) {
  const run = old.slice();
  for (const id of gained) {
    const s = pos(path, ctx, id); let i = run.findIndex(n => { const q = pos(path, ctx, n); return q !== null && s !== null && q > s; });
    run.splice(i < 0 ? run.length : i, 0, id);
  }
  return run;
}
const end = (p, ctx, keep) => keep || ctx.endAt(p) || ctx.openAt(p);
const items = (run, gained, dropped = []) => run.map(id => ({id, keep: !dropped.includes(id), gained: gained.includes(id)}));

// new path for the whole line; ends come from what the new ends touch, items from what the new path passes
export function redraw(g, path, ctx) {
  const gained = ctx.hits(path).filter(n => !g.run.includes(n) && n !== g.from && n !== g.to);
  const run = mergeRun(g.run, gained, path, ctx);
  return {path, from: end(path[0], ctx), to: end(path.at(-1), ctx), items: items(run, gained)};
}
// remove the part between the cut and the nearer end
export function trim(g, cut, ctx) {
  const L = length(g.path), s = along(g.path, cut).s, fromEnd = s > L / 2;   // true: the removed part is at the `to` end
  const path = fromEnd ? slice(g.path, 0, s) : slice(g.path, s, L), probe = n => { const q = pos(g.path, ctx, n); return q === null ? false : fromEnd ? q > s : q < s; };
  const dropped = g.run.filter(probe);
  const r = {path, from: g.from, to: g.to, side: fromEnd ? 'to' : 'from', items: items(g.run, [], dropped)};
  r[r.side] = end(fromEnd ? path.at(-1) : path[0], ctx);
  return r;
}
// add points at one end of the line
export function extend(g, which, pts, ctx) {
  const path = which === 'to' ? [...g.path, ...pts] : [...pts].reverse().concat(g.path), tail = which === 'to' ? path.at(-1) : path[0];
  const added = which === 'to' ? [g.path.at(-1), ...pts] : [...pts, g.path[0]];
  const gained = ctx.hits(added).filter(n => !g.run.includes(n) && n !== g.from && n !== g.to);
  return {path, from: g.from, to: g.to, [which]: end(tail, ctx), tail, items: items(mergeRun(g.run, gained, path, ctx), gained)};
}
// cut in two at a point: {a: first part, b: second part, at}; the shared end is for the caller to create or pick
export function split(g, cut, ctx) {
  const L = length(g.path), s = along(g.path, cut).s, a = slice(g.path, 0, s), b = slice(g.path, s, L);
  const before = g.run.filter(n => { const q = pos(g.path, ctx, n); return q === null || q <= s; });
  return {at: a.at(-1), a: {path: a, run: before, from: g.from}, b: {path: b, run: g.run.filter(n => !before.includes(n)), to: g.to}};
}
// join two lines at the closest pair of ends (within tol); null when they do not meet
export function combine(A, B, tol) {
  const ends = g => [g.path[0], g.path.at(-1)];
  let best = null;
  for (const ia of [0, 1]) for (const ib of [0, 1]) { const d = Math.hypot(...ends(A)[ia].map((v, k) => v - ends(B)[ib][k])); if (!best || d < best.d) best = {d, ia, ib}; }
  if (best.d > tol) return null;
  const rev = g => ({path: g.path.slice().reverse(), run: g.run.slice().reverse(), from: g.to, to: g.from});
  const a = best.ia === 1 ? A : rev(A), b = best.ib === 0 ? B : rev(B), real = n => n && !String(n).startsWith('OPEN@');
  const run = [...new Set([...a.run, a.to, b.from, ...b.run].filter(real))].filter(n => n !== a.from && n !== b.to);
  return {path: [...a.path, ...(a.path.at(-1).join() === b.path[0].join() ? b.path.slice(1) : b.path)], from: a.from, to: b.to, run, gap: best.d};
}
export const runOf = items => items.filter(x => x.keep).map(x => x.id);

if (typeof process !== 'undefined' && process.argv[1]?.endsWith('lineops.js') && process.argv.includes('--selfcheck')) {
  const assert = (await import('node:assert')).default;
  const C = {x: {V1: [10, 0], V2: [20, 0], V3: [35, 0]}, centreOf: id => C.x[id] || null, endAt: p => p[0] === 0 ? 'N1' : p[0] === 40 ? 'N2' : null,
    hits: path => Object.keys(C.x).filter(id => along(path, C.x[id]).d <= 3), openAt: p => `OPEN@${p[0]},${p[1]}`};
  const g = {path: [[0, 0], [40, 0]], run: ['V1', 'V2', 'V3'], from: 'N1', to: 'N2'};
  assert.deepEqual(slice(g.path, 10, 30), [[10, 0], [30, 0]]);
  const t = trim(g, [30, 0], C);   // cut at 30: the part to the nearer (right) end goes
  assert.deepEqual([t.path, t.to, t.side, runOf(t.items)], [[[0, 0], [30, 0]], 'OPEN@30,0', 'to', ['V1', 'V2']]);
  assert.equal(t.items.find(x => x.id === 'V3').keep, false);
  const t2 = trim(g, [5, 0], C); assert.deepEqual([t2.path[0], t2.from, runOf(t2.items)], [[5, 0], 'OPEN@5,0', ['V1', 'V2', 'V3']]);
  const s = split(g, [15, 0], C); assert.deepEqual([s.a.run, s.b.run, s.a.path.at(-1), s.b.path[0]], [['V1'], ['V2', 'V3'], [15, 0], [15, 0]]);
  const e = extend({...g, path: [[0, 0], [30, 0]], run: ['V1', 'V2'], to: 'OPEN@30,0'}, 'to', [[40, 0]], C); assert.deepEqual([e.to, runOf(e.items), e.path.length], ['N2', ['V1', 'V2', 'V3'], 3]);
  assert.equal(e.items.find(x => x.id === 'V3').gained, true);
  const A = {path: [[0, 0], [20, 0]], run: ['V1'], from: 'N1', to: 'OPEN@20,0'}, B = {path: [[40, 0], [22, 0]], run: ['V3'], from: 'N2', to: 'OPEN@22,0'};
  const c = combine(A, B, 5); assert.deepEqual([c.from, c.to, c.run, c.path.length], ['N1', 'N2', ['V1', 'V3'], 4]);
  assert.equal(combine(A, {...B, path: [[90, 0], [80, 0]]}, 5), null);
  assert.equal(combine({...A, path: [[0, 0], [20, 0]]}, {...B, path: [[20, 0], [40, 0]]}, 5).path.length, 3);
  const r = redraw({...g, run: ['V1']}, [[0, 0], [40, 0]], C); assert.deepEqual([r.from, r.to, runOf(r.items)], ['N1', 'N2', ['V1', 'V2', 'V3']]);
  console.log('lineops ok');
}
