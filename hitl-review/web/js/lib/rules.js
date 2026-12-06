// Review rules over one job: indexes, object/hold state, consolidated rows, gate, test package contents.
// The same decision rules live in server/apply.py (write-back). Change both together.

export const LISTS = {equipment: 'Equipment', line: 'Lines', instrument: 'Instruments', valve: 'Valves', nozzle: 'Nozzles',
  special_items: 'Special items', offpage: 'Off-page connectors', other: 'Other items', signal: 'Signals'};
// stable English labels written into exports and deliverables (display text comes from i18n)
export const LBL = {ok: 'OK', open: 'HOLD', defer: 'HOLD (DEFERRED)', reject: 'REJECTED', infer: 'INFERRED', corrected: 'CORRECTED', accept: 'ACCEPTED'};
// read-only: identity, geometry, topology and columns derived from other objects
export const NOEDIT = ['id', 'line_id', 'sheet', 'bbox_px', 'outline_px', 'data_box_px', 'source_crop', 'status', 'hold_reason', 'source', 'target',
  'from_id', 'to_id', 'from', 'to', 'nozzles', 'ports', 'path_native_px', 'items_in_path_order'];
export const editable = (list, c) => !NOEDIT.includes(c) && !(list !== 'line' && c === 'line_no');
export const rid = r => r.id || r.line_id || r.ref;
const uniq = a => [...new Set(a.filter(Boolean))].join(' / ');

export function model(D, S) {
  const rowOf = {}, listOf = {}, linesAt = {}, shapeOf = {}, holdsByRef = {};
  for (const k in D.lists) for (const r of D.lists[k].rows) { rowOf[rid(r)] = r; listOf[rid(r)] = k; }
  for (const l in D.runs) for (const n of D.runs[l]) (linesAt[n] ??= []).push(l);
  for (const s of D.shapes) shapeOf[s.id] = s;
  const link = {}; for (const [a, b] of D.links || []) { link[a] = b; link[b] = a; }

  const M = {
    D, rowOf, listOf, linesAt, shapeOf, link,
    get S() { return S(); },
    allHolds: () => D.holds.concat(S().newHolds || []),
    holdBy: id => M.allHolds().find(h => h.id === id),
    holdsOf: id => M.allHolds().filter(h => h.ref === id),
    hstate: h => S().holds[h.id]?.d || 'open',
    eff: (id, col) => S().edits[id]?.[col] ?? rowOf[id]?.[col],
    hasEdit: id => !!S().edits[id] && Object.keys(S().edits[id]).length > 0,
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
        Object.keys(st.edits[id]).map(f => ({ref: id, tag: rowOf[id].tag || rowOf[id].line_no || '', field: f, delivered: rowOf[id][f], reviewed: st.edits[id][f]})))});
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
