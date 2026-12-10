// Review rules over one job: indexes, object/hold state, consolidated rows, gate, test package contents.
// The same decision rules live in server/apply.py (write-back). Change both together.

export const LISTS = {equipment: 'Equipment', line: 'Lines', instrument: 'Instruments', valve: 'Valves', nozzle: 'Nozzles',
  special_items: 'Special items', offpage: 'Off-page connectors', other: 'Other items', signal: 'Signals'};
// stable English labels written into exports and deliverables (display text comes from i18n)
export const LBL = {ok: 'OK', open: 'HOLD', defer: 'HOLD (DEFERRED)', reject: 'REJECTED', infer: 'INFERRED', corrected: 'CORRECTED', accept: 'ACCEPTED'};
// read-only: identity, geometry, topology and columns derived from other objects
export const NOEDIT = ['id', 'line_id', 'sheet', 'bbox_px', 'outline_px', 'data_box_px', 'source_crop', 'status', 'hold_reason', 'source', 'target',
  'from_id', 'to_id', 'from', 'to', 'nozzles', 'ports', 'path_native_px', 'items_in_path_order'];
// "class" of a symbol = its list: the node kind <-> the list it is shown in
export const LIST_OF_KIND = {equipment: 'equipment', valve: 'valve', instrument: 'instrument', special: 'special_items', offpage: 'offpage'};
export const KIND_OF_LIST = Object.fromEntries(Object.entries(LIST_OF_KIND).map(([k, v]) => [v, k]));
const DEFAULT_COLS = ['id', 'sheet', 'tag', 'type', 'status', 'hold_reason', 'bbox_px'];
const box = pts => [Math.min(...pts.map(p => p[0])), Math.min(...pts.map(p => p[1])), Math.max(...pts.map(p => p[0])), Math.max(...pts.map(p => p[1]))].map(Math.round);
// nearest point of a polyline to p: {d: distance to the path, s: arc-length position of that point}
export function along(path, p) {
  let best = {d: Infinity, s: 0}, acc = 0;
  for (let i = 0; i < path.length - 1; i++) {
    const [ax, ay] = path[i], [bx, by] = path[i + 1], dx = bx - ax, dy = by - ay, L2 = dx * dx + dy * dy;
    const u = L2 ? Math.max(0, Math.min(1, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2)) : 0, d = Math.hypot(p[0] - ax - u * dx, p[1] - ay - u * dy);
    if (d < best.d) best = {d, s: acc + u * Math.sqrt(L2)};
    acc += Math.sqrt(L2);
  }
  return best;
}
export const boxOf = box;
export const editable = (list, c) => !NOEDIT.includes(c) && !(list !== 'line' && c === 'line_no');
export const rid = r => r.id || r.line_id || r.ref;
const uniq = a => [...new Set(a.filter(Boolean))].join(' / ');

export function model(D, S) {
  const rowOf = {}, listOf = {}, linesAt = {}, shapeOf = {}, holdsByRef = {};
  const link = {}; for (const [a, b] of D.links || []) { link[a] = b; link[b] = a; }
  // as delivered. sync() rebuilds D.lists / D.shapes / D.runs / D.points (in place, so every reader sees them) from this plus the review state:
  // added, deleted and moved objects, and objects moved to another list
  const P = {lists: Object.fromEntries(Object.entries(D.lists).map(([k, l]) => [k, {cols: l.cols.slice(), rows: l.rows.slice()}])), shapes: D.shapes.slice(),
    runs: Object.fromEntries(Object.entries(D.runs).map(([k, v]) => [k, v.slice()])), points: {...(D.points || {})}};
  const addedRows = new Map();

  const M = {
    D, rowOf, listOf, linesAt, shapeOf, link,
    get S() { return S(); },
    allHolds: () => D.holds.concat(S().newHolds || []),
    holdBy: id => M.allHolds().find(h => h.id === id),
    holdsOf: id => M.allHolds().filter(h => h.ref === id),
    hstate: h => S().holds[h.id]?.d || 'open',
    eff: (id, col) => S().edits[id]?.[col] ?? (col === 'kind' ? M.kindOf(id) : rowOf[id]?.[col]),
    kindOf: id => S().added?.[id]?.kind || D.kinds?.[id] || '',
    hasEdit: id => !!S().edits[id] && Object.keys(S().edits[id]).length > 0 || !!S().geom?.[id] || !!S().added?.[id],
    // the delivered value of a column (what an edit is measured against)
    base: (id, col) => col === 'kind' ? S().added?.[id]?.kind || D.kinds?.[id] || '' : rowOf[id]?.[col],
    centreOf(id) { const s = shapeOf[id]; if (s) { const b = box(s.pts); return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]; } return D.points?.[id]?.xy || null; },
    // a line as the events carry it: its path, its two ends and the items between them (in order)
    lineGeom(l) {
      const g = S().geom?.[l] || S().added?.[l] || {}, list = D.runs[l] || [], ends = g.from !== undefined ? [g.from, g.to] : D.ends?.[l] || [list[0] || '', list.at(-1) || ''];
      return {path: shapeOf[l]?.pts || [], from: ends[0] || '', to: ends[1] || '', run: list.filter(n => n !== ends[0] && n !== ends[1])};
    },
    // "OPEN@x,y" end in model px (what the model files use)
    openAt: p => `OPEN@${Math.round(p[0] / (D.job.coord_scale || 1))},${Math.round(p[1] / (D.job.coord_scale || 1))}`,
    // the line on this sheet that passes closest to p, within tol
    nearLine(p, sheet, tol, skip) {
      let best = null;
      for (const s of D.shapes) if (s.t === 'line' && s.sheet === sheet && s.id !== skip) { const a = along(s.pts, p); if (a.d <= tol && (!best || a.d < best.d)) best = {id: s.id, ...a}; }
      return best;
    },
    // line l with node `id` (at p) inserted into its run at its position along the path
    insertInto(l, id, p) {
      const g = M.lineGeom(l), s = along(g.path, p).s, pos = g.run.map(n => { const c = M.centreOf(n); return c ? along(g.path, c).s : null; });
      let i = pos.findIndex(x => x !== null && x > s); if (i < 0) i = g.run.length;
      return {...g, run: [...g.run.slice(0, i), id, ...g.run.slice(i)]};
    },
    // line l without node `id`; an end that was that node becomes an open end where the node was
    dropFrom(l, id) {
      const g = M.lineGeom(l), at = M.centreOf(id) || [0, 0];
      return {...g, run: g.run.filter(n => n !== id), from: g.from === id ? M.openAt(at) : g.from, to: g.to === id ? M.openAt(at) : g.to};
    },
    sync() {
      const st = S(), del = st.deleted || {}, add = st.added || {}, geo = st.geom || {}, ed = st.edits || {};
      const lists = {};
      const place = (id, k0, r) => { const kd = ed[id]?.kind, k = kd && LIST_OF_KIND[kd] ? LIST_OF_KIND[kd] : k0; (lists[k] ??= []).push(r); };
      for (const k in P.lists) for (const r of P.lists[k].rows) { const id = rid(r); if (!del[id]) place(id, k, r); }
      for (const [id, a] of Object.entries(add)) {
        if (del[id] || a.kind === 'junction') continue;
        const k0 = a.kind === 'line' ? 'line' : LIST_OF_KIND[a.kind], g = geo[id] || a;
        const cols = P.lists[k0]?.cols || DEFAULT_COLS, r = addedRows.get(id) || {};
        for (const c of cols) r[c] ??= '';
        Object.assign(r, a.kind === 'line' ? {line_id: id, sheet: a.sheet, status: 'OK', hold_reason: '', from: g.from || '', to: g.to || ''}
          : {id, sheet: a.sheet, status: 'OK', hold_reason: '', source: 'HITL ' + (a.by || ''), bbox_px: g.bbox ? '[' + g.bbox.join(', ') + ']' : ''});
        addedRows.set(id, r); place(id, k0, r);
      }
      for (const k in lists) {
        const L = D.lists[k] ??= {cols: DEFAULT_COLS.slice(), rows: []};
        L.rows = lists[k];
        L.cols = (P.lists[k]?.cols || DEFAULT_COLS).slice();
        if (!L.cols.includes('description') && L.rows.some(r => ed[rid(r)]?.description)) L.cols.push('description');
      }
      for (const k in D.lists) if (!lists[k]) D.lists[k].rows = [];
      for (const o of [rowOf, listOf, linesAt, shapeOf]) for (const k in o) delete o[k];
      for (const k in D.lists) for (const r of D.lists[k].rows) { rowOf[rid(r)] = r; listOf[rid(r)] = k; }
      // shapes: delivered, minus deleted, with moved boxes / redrawn lines, plus added ones
      const shapes = [], done = new Set();
      for (const s of P.shapes) {
        if (del[s.id]) continue; const g = geo[s.id]; done.add(s.id);
        shapes.push(g?.bbox ? {id: s.id, t: 'box', pts: [[g.bbox[0], g.bbox[1]], [g.bbox[2], g.bbox[3]]], sheet: s.sheet} : g?.path && s.t === 'line' ? {...s, pts: g.path} : s);
      }
      for (const [id, g0] of Object.entries({...Object.fromEntries(Object.entries(add).map(([i, a]) => [i, {...a, ...geo[i]}])), ...Object.fromEntries(Object.entries(geo).filter(([i]) => !add[i]).map(([i, g]) => [i, {...g, sheet: rowOf[i]?.sheet}]))})) {
        if (del[id] || done.has(id)) continue;
        if (g0.bbox && g0.kind !== 'line' && g0.kind !== 'junction') shapes.push({id, t: 'box', pts: [[g0.bbox[0], g0.bbox[1]], [g0.bbox[2], g0.bbox[3]]], sheet: g0.sheet});
        else if (g0.path && g0.kind === 'line') shapes.push({id, t: 'line', pts: g0.path, sheet: g0.sheet});
      }
      D.shapes.length = 0; D.shapes.push(...shapes); for (const s of shapes) shapeOf[s.id] = s;
      // runs: the reader's run, unless a reviewer changed the line (then exactly what the reviewer confirmed)
      const clean = a => [...new Set(a.filter(n => n && !String(n).startsWith('OPEN@') && !del[n]))];
      for (const k in D.runs) delete D.runs[k];
      for (const l in P.runs) if (!del[l]) D.runs[l] = geo[l]?.run ? clean([geo[l].from, ...geo[l].run, geo[l].to]) : clean(P.runs[l]);
      for (const [id, a] of Object.entries(add)) if (a.kind === 'line' && !del[id]) { const g = {...a, ...geo[id]}; D.runs[id] = clean([g.from, ...(g.run || []), g.to]); }
      for (const l in D.runs) for (const n of D.runs[l]) (linesAt[n] ??= []).push(l);
      const pts = {};
      for (const [id, p] of Object.entries(P.points)) if (!del[id]) pts[id] = geo[id]?.bbox ? {...p, xy: [(geo[id].bbox[0] + geo[id].bbox[2]) / 2, (geo[id].bbox[1] + geo[id].bbox[3]) / 2]} : p;
      for (const [id, a] of Object.entries(add)) if (a.kind === 'junction' && !del[id] && (geo[id]?.bbox || a.bbox)) { const b = geo[id]?.bbox || a.bbox; pts[id] = {xy: [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2], sheet: a.sheet, type: ed[id]?.type || 'branch tee'}; }
      D.points = pts;
    },
    name(id) {
      const no = M.eff(id, 'line_no');   // reviewed values: an edited or inferred tag / line number names the item everywhere
      return M.eff(id, 'tag') || (listOf[id] === 'line' && no && no !== 'HOLD' && no) || id;
    },
    sheetOf: id => shapeOf[id]?.sheet || rowOf[id]?.sheet || M.holdBy(id)?.sheet,
    objState(id) {
      const hs = M.holdsOf(id).map(M.hstate);
      if (!hs.length) return M.hasEdit(id) ? 'corrected' : rowOf[id]?.status === 'HOLD' ? 'open' : 'ok';
      for (const s of ['open', 'defer', 'reject', 'infer']) if (hs.includes(s)) return s;
      return M.hasEdit(id) ? 'corrected' : 'accept';
    },
    coveredSet() {  // checked, or every hold on it decided
      const st = S(), byRef = {}; for (const h of M.allHolds()) (byRef[h.ref] ??= []).push(M.hstate(h));
      return new Set(Object.keys(rowOf).filter(id => st.checked?.[id] || (byRef[id] && byRef[id].every(s => s === 'accept' || s === 'infer' || s === 'reject'))));
    },
    coverage() {
      const cov = M.coveredSet(), out = {done: 0, total: 0, sheets: {}, lists: {}};
      for (const id in rowOf) { const d = cov.has(id) ? 1 : 0, s = M.sheetOf(id) || '—', k = listOf[id];
        out.done += d; out.total++; (out.sheets[s] ??= [0, 0]); out.sheets[s][0] += d; out.sheets[s][1]++; (out.lists[k] ??= [0, 0]); out.lists[k][0] += d; out.lists[k][1]++; }
      return out;
    },
    // consolidated row = delivered row + reviewer edits + review outcome
    finalRow(id) {
      const st = S(), r = {...rowOf[id], ...(st.edits[id] || {})}, s = M.objState(id), hs = M.holdsOf(id);
      const openH = hs.filter(h => ['open', 'defer'].includes(M.hstate(h))), closed = s !== 'open' && s !== 'defer';
      if (closed) for (const k in r) if (r[k] === 'HOLD') r[k] = '';
      r.status = closed ? (s === 'reject' ? 'REJECTED' : 'OK') : 'HOLD';
      r.hold_reason = closed ? '' : openH.map(h => h.reason).join(' | ') || r.hold_reason;
      r.review_status = LBL[s];
      const ck = st.checked?.[id]; r.review_checked = ck ? `${ck.by} ${String(ck.at).slice(0, 10)}` : '';
      r.review_note = hs.filter(h => st.holds[h.id]).map(h => { const x = st.holds[h.id];
        return `${h.id} ${x.d}${x.note ? ': ' + x.note : ''} (${x.by || '?'} ${String(x.at).slice(0, 10)})`; }).join(' | ');
      return r;
    },
    gate() {
      const hs = M.allHolds().map(M.hstate), open = hs.filter(s => s === 'open').length, defer = hs.filter(s => s === 'defer').length;
      const reject = hs.filter(s => s === 'reject').length, total = hs.length;
      return {open, defer, reject, closed: total - open - defer - reject, total, code: open ? 'open' : defer ? 'holds' : 'pass'};
    },
    // line numbers of lines that touch this one: the usual basis for an unnumbered branch
    neighbours(id) {
      const seen = new Set(), out = [];
      for (const n of D.runs[id] || []) for (const l of linesAt[n] || []) {
        const no = M.eff(l, 'line_no');
        if (l !== id && no && no !== 'HOLD' && !seen.has(no)) { seen.add(no); out.push([l, no]); }
      }
      return out;
    },
    lineSummary(rows) {
      const g = {}; for (const r of rows) if (r.line_no) (g[r.line_no] ??= []).push(r);
      const extra = ['sheet', 'size', 'service_code', 'fluid', 'spec', 'insulation', 'kind', 'line_class'].filter(c => D.lists.line?.cols.includes(c));
      return {cols: ['line_no', ...extra, 'segments', 'status'],
        rows: Object.keys(g).sort().map(no => ({line_no: no, ...Object.fromEntries(extra.map(c => [c, uniq(g[no].map(r => r[c]))])),
          segments: g[no].map(r => r.line_id).join(', '), status: g[no].some(r => r.status === 'HOLD') ? 'HOLD' : 'OK'}))};
    },
    // all consolidated lists + review sheets (for Results and exports)
    resultSheets(excludeRejected = true) {
      const st = S();
      const out = Object.keys(D.lists).map(k => ({key: k, name: LISTS[k] || k, cols: [...D.lists[k].cols, 'review_status', 'review_note', 'review_checked'],
        rows: D.lists[k].rows.map(r => M.finalRow(rid(r))).filter(r => !excludeRejected || r.status !== 'REJECTED')}));
      const li = out.findIndex(s => s.key === 'line');
      if (li >= 0) out.splice(li + 1, 0, {key: 'line_numbers', name: 'Line numbers', ...M.lineSummary(out[li].rows)});
      const hr = h => ({id: h.id, sheet: h.sheet, category: h.category, ref: h.ref, tag: rowOf[h.ref]?.tag || rowOf[h.ref]?.line_no || '', reason: h.reason, source: h.source,
        decision: LBL[M.hstate(h)], note: st.holds[h.id]?.note || '', by: st.holds[h.id]?.by || '', at: st.holds[h.id]?.at || '', assigned: st.assign?.[h.id] || '',
        verified: st.verified?.[h.id] ? `${st.verified[h.id].by} ${String(st.verified[h.id].at).slice(0, 10)}` : ''});
      const hc = ['id', 'sheet', 'category', 'ref', 'tag', 'reason', 'source', 'decision', 'note', 'by', 'at', 'assigned', 'verified'];
      out.push({key: 'open', name: 'Open holds', cols: hc, rows: M.allHolds().filter(h => ['open', 'defer'].includes(M.hstate(h))).map(hr)});
      out.push({key: 'rework', name: 'Rework (rejected)', cols: hc, rows: M.allHolds().filter(h => M.hstate(h) === 'reject').map(hr)});
      out.push({key: 'markups', name: 'Markups', cols: ['id', 'sheet', 'kind', 'text', 'ref', 'tag', 'hold', 'x', 'y', 'by', 'at'],
        rows: (st.markups || []).map(m => ({id: m.id, sheet: m.sheet, kind: m.kind, text: m.text || '', ref: m.ref || '', tag: m.ref ? M.name(m.ref) : '', hold: m.hold || '', x: m.pts[0][0], y: m.pts[0][1], by: m.by, at: m.at}))});
      out.push({key: 'log', name: 'Review log', cols: hc, rows: M.allHolds().filter(h => st.holds[h.id]).map(hr)});
      out.push({key: 'edits', name: 'Edits', cols: ['ref', 'tag', 'field', 'delivered', 'reviewed'], rows: Object.keys(st.edits).filter(id => rowOf[id]).flatMap(id =>
        Object.keys(st.edits[id]).map(f => ({ref: id, tag: rowOf[id].tag || rowOf[id].line_no || '', field: f, delivered: M.base(id, f), reviewed: st.edits[id][f]})))
        .concat(Object.entries(st.geom || {}).filter(([id]) => rowOf[id] && !st.added?.[id]).flatMap(([id, g]) => { const o = P.shapes.find(s => s.id === id), was = o ? JSON.stringify(o.t === 'line' ? o.pts : box(o.pts)) : '';
          return [g.bbox && {ref: id, tag: M.name(id), field: 'bbox_px', delivered: was, reviewed: JSON.stringify(g.bbox)}, g.path && {ref: id, tag: M.name(id), field: 'path_px', delivered: was, reviewed: JSON.stringify(g.path)},
            g.run && {ref: id, tag: M.name(id), field: 'run', delivered: (P.runs[id] || []).join(' > '), reviewed: [g.from, ...g.run, g.to].filter(Boolean).join(' > ')}].filter(Boolean); }))});
      out.push({key: 'added', name: 'Added objects', cols: ['id', 'kind', 'list', 'sheet', 'tag', 'type', 'description', 'line_no', 'bbox_or_path', 'by', 'at'],
        rows: Object.entries(st.added || {}).filter(([id]) => !st.deleted?.[id]).map(([id, a]) => ({id, kind: a.kind, list: listOf[id] || '', sheet: a.sheet, tag: M.eff(id, 'tag') || '', type: M.eff(id, 'type') || '', description: M.eff(id, 'description') || '',
          line_no: M.eff(id, 'line_no') || '', bbox_or_path: JSON.stringify(st.geom?.[id]?.path || st.geom?.[id]?.bbox || a.path || a.bbox || ''), by: a.by, at: a.at}))});
      out.push({key: 'deleted', name: 'Deleted objects', cols: ['id', 'kind', 'tag', 'into', 'by', 'at'], rows: Object.entries(st.deleted || {}).map(([id, d]) => {
        const r = P.lists && Object.values(P.lists).flatMap(l => l.rows).find(x => rid(x) === id) || addedRows.get(id) || {};
        return {id, kind: D.kinds?.[id] || st.added?.[id]?.kind || '', tag: r.tag || r.line_no || '', into: d.into || '', by: d.by, at: d.at}; })});
      return out;
    },

    // ---- test packages
    pkgNodes(p) {
      const L = new Set(p.lines || []), N = new Set();
      for (const l of L) for (const n of D.runs[l] || []) N.add(n);
      for (const id in rowOf) if (listOf[id] !== 'line' && L.has(rowOf[id].line_id)) N.add(id);
      for (const [a, b] of D.bubbles) { if (N.has(b)) N.add(a); else if (N.has(a)) N.add(b); }  // tag bubble <-> valve body
      for (const s of D.lists.signal?.rows || []) {
        if (N.has(s.source) && listOf[s.source] !== 'equipment' && listOf[s.target] !== 'equipment') N.add(s.target);
        else if (N.has(s.target) && listOf[s.target] !== 'equipment' && listOf[s.source] !== 'equipment') N.add(s.source);
      }
      for (const n of [...N]) if (D.nz[n]) N.add(D.nz[n]);                                        // nozzle -> its equipment
      return {L, N};
    },
    pkgLimits(p) {
      const {L, N} = M.pkgNodes(p), out = [];
      for (const n of N) {
        const isEq = listOf[n] === 'equipment';
        const adj = isEq ? [] : (linesAt[n] || []).filter(l => !L.has(l)), r = rowOf[n] || {}, base = {at: n, tag: r.tag || '', type: r.type || 'junction'};
        if (adj.length) out.push({...base, limit: 'adjoining line (not in package)', detail: adj.map(l => `${l} ${M.eff(l, 'line_no') || ''}`).join(', ')});
        if (listOf[n] === 'offpage' || /off-?page/i.test(r.type || '')) out.push({...base, limit: 'off-page connector', detail: `${r.connector_number || ''} ${r.text || ''}`.trim()});
        if (D.nz[n]) out.push({...base, limit: 'equipment nozzle', detail: rowOf[D.nz[n]]?.tag || D.nz[n]});
      }
      return out;
    },
    pkgSheets(p, meta = {}) {
      const {L, N} = M.pkgNodes(p), take = k => (D.lists[k]?.rows || []).filter(r => k === 'line' ? L.has(r.line_id) : N.has(r.id)).map(r => M.finalRow(rid(r)));
      const C = k => D.lists[k] ? [...D.lists[k].cols, 'review_status', 'review_note', 'review_checked'] : [];
      const lines = take('line'), eq = take('equipment').map(r => { let d = {}; try { d = JSON.parse(r.data || '{}'); } catch (e) { /* not JSON */ } return {...r, ...d, _k: Object.keys(d)}; });
      const eqCols = D.lists.equipment?.cols.includes('data') ? ['id', 'tag', 'name', 'type', ...new Set(eq.flatMap(r => r._k)), 'nozzles', 'status', 'review_status']
        : C('equipment').filter(c => !['bbox_px', 'data_box_px', 'ports'].includes(c));
      const sh = [
        {name: 'Line numbers', ...M.lineSummary(lines)},
        {name: 'Line segments', cols: C('line'), rows: lines},
        {name: 'Equipment datasheet', cols: eqCols, rows: eq},
        ...Object.keys(D.lists).filter(k => !['line', 'equipment', 'other', 'signal'].includes(k)).map(k => ({name: LISTS[k] || k, cols: C(k), rows: take(k)})),
        {name: 'Package limits', cols: ['at', 'tag', 'type', 'limit', 'detail'], rows: M.pkgLimits(p)}];
      const holds = sh.reduce((a, s) => a + s.rows.filter(r => r.status === 'HOLD').length, 0), g = M.gate();
      sh.unshift({name: 'Package', cols: ['item', 'value'], rows: [['Test package', p.name], ['Status', p.status || 'draft'], ['Owner', p.owner || ''],
        ['Drawing', `${D.job.dwg} rev ${D.job.revision}`], ['Title', D.job.title], ['Sheets', [...new Set([...L].map(l => shapeOf[l]?.sheet).filter(Boolean))].join(', ')],
        ['Exported', new Date().toLocaleString()], ['Exported by', meta.by || ''], ['Review gate', `${g.code.toUpperCase()} ${g.closed}/${g.total} closed`],
        ['Rows still on HOLD in this package', holds], ...sh.map(s => [s.name, s.rows.length])].map(([item, value]) => ({item, value}))});
      return sh;
    },
  };
  return M;
}
