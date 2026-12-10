"""Test-package read: merge the per-sheet reads, check them, link off-page connectors, write the lists.
The deliverables are a GCME-PID-Digitization job (gcme-pid-digitization/server/jobs.py reads them as they are).

  python3 testpack.py <job_dir> [--quiet]      exit 0 = no errors, 1 = errors (list in testpack/check.md)
  python3 testpack.py --selfcheck

Input  <job>/testpack/sNN.json, one per sheet (testpack-reader), px in pages/sNN.png (job.json "dpi"):
  {"sheet": 1, "drawing_no": "...",
   "equipment": [{"id": "E1", "tag": "V-2501", "type": "...", "name": "...", "bbox_px": [x0,y0,x1,y1]}],
   "items":     [{"id": "I1", "tag": "FV-0201", "kind": "control valve", "size": "", "bbox_px": [...]}],
   "opcs":      [{"id": "C1", "direction": "in|out|HOLD", "to_drawing": "...", "text": "...", "bbox_px": [...]}],
   "lines":     [{"id": "L1", "line_no": "as written", "size": "", "spec": "", "thickness": "main|aux",
                  "route": ["E1@N3", "I1", "L2", "C1"], "spec_breaks": [{"after": "I1", "specs_as_read": "A1A/B1A"}],
                  "flow": "forward|reverse|HOLD", "path_px": [[x,y], ...]}]}
  Every object may carry "status": "HOLD" + "hold_reason". bbox_px / path_px are required (the review app draws them).
  route = what the pipe meets, in order, end to end: an id on the same sheet, optional "@nozzle". A line id means a tee
  with that line: at an end = this line starts/ends on it, in the middle = that line branches off here; both lines must
  list each other. A junction id "T<n>" (T1, T2 ...) is one shared tee for every line that lists it: use it where three
  or more lines meet, and for a bypass or any branch that leaves and rejoins the same line, e.g. parent
  [C1, T1, I5, T2, C2] and bypass [T1, I6, T2] with the same line_no. An unknown end is "HOLD".
Output (ids become <sheet>-<id>, e.g. 01-L1; px scaled to 600 dpi, the review app's coordinate system):
  deliver/<job>_connectivity_model.json   nodes / edges / lines
  deliver/{equipment,line,valve,special_items,offpage,hold}_list.csv, deliver/<job>_lists.xlsx (if openpyxl)
  deliver/testpack_overlay_NN.png (if pages/sNN.png exists), testpack/check.md
Nothing is corrected here: values are copied as read, problems are reported."""
import csv, glob, hashlib, json, os, re, sys

norm = lambda s: re.sub(r'\s+', '', str(s or ''))
KINDS = ('equipment', 'items', 'opcs', 'lines')
JUNCTION = re.compile(r'T\d+$')


O_kind = lambda objs, r: objs.get(r, ('',))[0]


def check(sheets, texts=None, line_re=None):
    """sheets: list of per-sheet dicts. texts: {sheet: [{'t': str, 'bbox_px': [..]}]} for sheets with a trusted text layer.
    Returns (errors, warnings, links, ends). errors / warnings = [{'sheet', 'ref', 'msg', 'xy'}];
    links = {(sheet, opc_id): (sheet, opc_id) | 'external' | 'UNMATCHED'}."""
    err, warn, ends, texts = [], [], {}, texts or {}
    M = lambda lst, n, ref, msg, xy=None: lst.append(dict(sheet=n, ref=ref, msg=f"s{n:02d} {ref}: {msg}".replace(' :', ':'), xy=xy))
    dwg = {s['sheet']: norm(s.get('drawing_no')) for s in sheets}
    for s in sheets:
        n, objs = s['sheet'], {}
        for k in KINDS:
            for o in s.get(k, []):
                if o['id'] in objs: M(err, n, o['id'], 'duplicate id')
                objs[o['id']] = (k, o)
                if o.get('status') == 'HOLD' and not o.get('hold_reason'): M(err, n, o['id'], 'HOLD without hold_reason')
                if k == 'lines' and len(o.get('path_px') or []) < 2: M(err, n, o['id'], 'no path_px (two points or more)')
                if k != 'lines' and len(o.get('bbox_px') or []) != 4: M(err, n, o['id'], 'no bbox_px [x0,y0,x1,y1]')
        used, junc, lists = set(), {}, {}
        for l in s.get('lines', []):
            hold, route = l.get('status') == 'HOLD', l.get('route') or []
            if not norm(l.get('line_no')) and not hold: M(err, n, l['id'], 'no line_no and not HOLD')
            if len(route) < 2: M(err, n, l['id'], 'route needs two ends'); continue
            refs = [r.split('@')[0] for r in route if r != 'HOLD']
            for r in sorted({r for r in refs if refs.count(r) > 1}): M(err, n, l['id'], f'{r} twice in one route: use junction ids T<n> where a branch leaves and rejoins')
            lists[l['id']] = {r for r in refs if O_kind(objs, r) == 'lines'}
            for r in refs:
                if JUNCTION.match(r) and r not in objs: junc.setdefault(r, set()).add(l['id'])
            for i, r in enumerate(route):
                ref, end = r.split('@')[0], i in (0, len(route) - 1)
                if ref == 'HOLD':
                    if not (end and hold): M(err, n, l['id'], 'open end must be an end of a HOLD line (rule 1)')
                elif JUNCTION.match(ref) and ref not in objs: pass
                elif ref not in objs or ref == l['id']: M(err, n, l['id'], f'route ref {r!r} not on this sheet')
                else:
                    used.add(ref)
                    if objs[ref][0] == 'opcs':
                        if end: ends.setdefault((n, ref), []).append(l)
                        else: M(err, n, l['id'], f'off-page connector {ref} in the middle of a route')
                    elif objs[ref][0] == 'equipment' and not end: M(err, n, l['id'], f'equipment {ref} in the middle of a route')
            for b in l.get('spec_breaks', []):
                if b.get('after', '').split('@')[0] not in [r.split('@')[0] for r in route]: M(err, n, l['id'], f"spec break 'after' {b.get('after')!r} not in route")
        for j, ls in sorted(junc.items()):
            if len(ls) < 2: M(err, n, j, f'junction on one line only ({", ".join(sorted(ls))}): every line that meets here must list it')
        for a, bs in sorted(lists.items()):
            for b in sorted(bs):
                if a not in lists.get(b, ()): M(err, n, a, f'tee with {b} is one-sided: {b} must list {a} where they meet (or use a junction id T<n>)')
        for i, (k, o) in objs.items():
            if k == 'opcs' and (n, i) not in ends: M(err, n, i, 'off-page connector not at the end of any line')
            if k in ('equipment', 'items') and i not in used: M(warn, n, i, f"{o.get('tag', '')}: {k} on no line")
        if n in texts:  # exact strings from the PDF: anything read differently is suspect
            T = [(norm(t['t']), t.get('bbox_px')) for t in texts[n]]
            bare = lambda v: re.sub(r'[\s\-]', '', v)
            # a tag is often split over two text lines: bubble letters above the loop number, a line number wrapped
            found = {bare(t) for t, _ in T} | {bare(a + b) for i, (a, p) in enumerate(T) for j, (b, q) in enumerate(T)
                                               if p and q and i != j and 0 <= q[1] - p[3] < (p[3] - p[1]) * 2 and abs(q[0] - p[0]) < (p[3] - p[1]) * 4}
            blob = '\n'.join(found)
            for k, f in (('equipment', 'tag'), ('items', 'tag'), ('lines', 'line_no')):
                for o in s.get(k, []):
                    v = bare(norm(o.get(f)))
                    if v and v not in blob and o.get('status') != 'HOLD': M(warn, n, o['id'], f"{f} {o.get(f)!r} not in the PDF text layer, verify by eye")
            if line_re:
                have, seen = {norm(l.get('line_no')) for l in s.get('lines', [])}, set()
                for t, b in T:
                    for m in re.finditer(line_re, t):
                        if m.group(0) not in have | seen:
                            seen.add(m.group(0)); M(warn, n, '', f"line number {m.group(0)!r} is on the drawing but not in the line list", b and [(b[0] + b[2]) // 2, (b[1] + b[3]) // 2])
    links = {}
    for s in sheets:
        for o in s.get('opcs', []):
            a, to = (s['sheet'], o['id']), norm(o.get('to_drawing'))
            dest = [n for n, d in dwg.items() if to and d and d.endswith(to) and n != s['sheet']]
            if not dest: links[a] = 'external'; continue
            me = dwg[s['sheet']]
            cand = [(t['sheet'], p['id']) for t in sheets if t['sheet'] in dest for p in t.get('opcs', [])
                    if norm(p.get('to_drawing')) and me.endswith(norm(p.get('to_drawing'))) and {o.get('direction'), p.get('direction')} != {o.get('direction')}]
            ln = lambda key: {norm(l.get('line_no')) for l in ends.get(key, [])}
            if len(cand) > 1: cand = [c for c in cand if ln(c) & ln(a)]
            links[a] = cand[0] if len(cand) == 1 else 'UNMATCHED'
            if links[a] == 'UNMATCHED': M(warn, a[0], a[1], f"off-page connector to {o.get('to_drawing')!r} has {len(cand)} matches on that sheet")
            elif not (ln(links[a]) & ln(a)): M(warn, a[0], a[1], f"line number differs across the connector ({sorted(ln(a))} / {sorted(ln(links[a]))})")
    for a, b in links.items():
        if isinstance(b, tuple) and links.get(b) != a: M(warn, a[0], a[1], f"connector match is not mutual (s{b[0]:02d} {b[1]})")
    return err, warn, links, ends


def run(job, quiet=False):
    J = lambda *p: os.path.join(job, *p)
    files = sorted(glob.glob(J('testpack', 's[0-9]*.json')))
    sheets = sorted((json.load(open(f, encoding='utf-8')) for f in files), key=lambda s: s['sheet'])
    if not sheets: print('no testpack/sNN.json'); return 1
    jj = json.load(open(J('job.json'), encoding='utf-8')) if os.path.exists(J('job.json')) else {}
    dpi = jj.get('dpi') if isinstance(jj.get('dpi'), int) else 600  # images "as supplied" are taken as 600 dpi
    if 600 % dpi: print(f'job.json dpi {dpi} does not divide 600: cannot place the read on the 600 dpi sheet'); return 1
    K = 600 // dpi  # read px -> 600 dpi px (the review app's coordinates); geometry only, no drawing data is scaled
    texts = {}
    for s in sheets:
        tf = J('pages', f"s{s['sheet']:02d}_text.json")
        if (jj.get('text_layer', {}).get(f"s{s['sheet']:02d}", {}).get('aligned', 0)) >= 0.9 and os.path.exists(tf):
            texts[s['sheet']] = json.load(open(tf, encoding='utf-8'))
    err, warn, links, ends = check(sheets, texts, jj.get('line_no_regex'))
    name = jj.get('job') or os.path.basename(os.path.abspath(job))
    os.makedirs(J('deliver'), exist_ok=True)

    T = {k: [] for k in ('equipment', 'line', 'valve', 'special_items', 'offpage', 'hold')}
    nodes, edges, lines, centre = [], [], [], {}
    for s in sheets:
        n, sid = s['sheet'], f"{s['sheet']:02d}"
        G = lambda i: f'{sid}-{i}'
        O = {o['id']: (k, o) for k in KINDS for o in s.get(k, [])}
        box = lambda o: [round(v * K) for v in o['bbox_px']] if len(o.get('bbox_px') or []) == 4 else None
        tee = lambda a, b: G('T-' + '-'.join(sorted((a, b))))

        def show(r):
            ref, _, noz = r.partition('@'); k, o = O.get(ref, (None, {}))
            t = {'opcs': f"OPC {o.get('to_drawing', '')} {o.get('text', '')}".strip(), 'lines': f"tee on {o.get('line_no') or ref}"}.get(k) or o.get('tag') or o.get('kind') \
                or (f"junction {ref}" if JUNCTION.match(ref) else ref)
            return t + (f" ({noz})" if noz else '')

        def node(o, kind, tag, typ, **attrs):
            b = box(o)
            if b: centre[G(o['id'])] = [(b[0] + b[2]) // 2, (b[1] + b[3]) // 2]
            nodes.append(dict(id=G(o['id']), sheet=sid, kind=kind, tag=tag, type=typ, attributes={k: v for k, v in attrs.items() if v}, bbox_px=b,
                              status=o.get('status', 'OK'), hold_reason=o.get('hold_reason', ''), confidence=o.get('confidence', '')))
        on_line, tees = {}, set()
        for l in s.get('lines', []):
            route = l.get('route') or []
            path = [[round(x * K), round(y * K)] for x, y in l.get('path_px') or []]
            if path: centre[G(l['id'])] = path[0]
            run_ = []
            for r in route:
                ref = r.split('@')[0]
                if JUNCTION.match(ref) and ref not in O: tees.add(G(ref)); run_.append(G(ref))
                elif O.get(ref, ('',))[0] == 'lines': tees.add(tee(l['id'], ref)); run_.append(tee(l['id'], ref))
                elif ref in O: run_.append(G(ref)); on_line.setdefault(ref, []).append(l)
            ends_id = [run_[0] if route and route[0] != 'HOLD' and run_ else '', run_[-1] if route and route[-1] != 'HOLD' and run_ else '']
            row = dict(line_id=G(l['id']), sheet=sid, line_no=l.get('line_no', ''), size=l.get('size', ''), spec=l.get('spec', ''), thickness_class=l.get('thickness', ''),
                       **{'from': show(route[0]) if route else '', 'to': show(route[-1]) if route else ''}, from_id=ends_id[0], to_id=ends_id[1],
                       inline_items=' > '.join(show(x) for x in route[1:-1]),
                       spec_breaks='; '.join(f"{b.get('specs_as_read', '')} after {show(b.get('after', ''))}" for b in l.get('spec_breaks', [])),
                       flow=l.get('flow', ''), status=l.get('status', 'OK'), hold_reason=l.get('hold_reason', ''))
            T['line'].append(row)
            lines.append(dict(row, kind='process', run=run_, path_px=path))
            for a, b in zip(run_, run_[1:]):
                edges.append(dict(id=f'E{len(edges) + 1:04d}', sheet=sid, kind='process', source=a, target=b, line_id=G(l['id']), line_no=l.get('line_no', ''), status=l.get('status', 'OK')))
        for j in sorted(tees): nodes.append(dict(id=j, sheet=sid, kind='junction', tag='', type='tee', attributes={}, status='OK', hold_reason='', confidence=''))
        lno = lambda i, f: '; '.join(dict.fromkeys(G(l['id']) if f == 'id' else l.get('line_no', '') for l in on_line.get(i, [])))
        for e in s.get('equipment', []):
            node(e, 'equipment', e.get('tag', ''), e.get('type', ''), name=e.get('name', ''))
            T['equipment'].append(dict(id=G(e['id']), sheet=sid, tag=e.get('tag', ''), type=e.get('type', ''), name=e.get('name', ''), line_no=lno(e['id'], 'no'), status=e.get('status', 'OK'), hold_reason=e.get('hold_reason', ''), bbox_px=json.dumps(box(e))))
        for i in s.get('items', []):
            v = 'valve' in i.get('kind', '').lower()
            node(i, 'valve' if v else 'special', i.get('tag', ''), i.get('kind', ''), size=i.get('size', ''))
            T['valve' if v else 'special_items'].append(dict(id=G(i['id']), sheet=sid, tag=i.get('tag', ''), type=i.get('kind', ''), line_id=lno(i['id'], 'id'), line_no=lno(i['id'], 'no'), size=i.get('size', ''), status=i.get('status', 'OK'), hold_reason=i.get('hold_reason', ''), bbox_px=json.dumps(box(i))))
        for c in s.get('opcs', []):
            m = links[(n, c['id'])]
            m = f'{m[0]:02d}-{m[1]}' if isinstance(m, tuple) else m
            node(c, 'offpage', c.get('to_drawing', ''), 'off-page connector', text=c.get('text', ''), direction=c.get('direction', ''), match=m)
            T['offpage'].append(dict(id=G(c['id']), sheet=sid, tag=c.get('to_drawing', ''), type='off-page connector', line_id=lno(c['id'], 'id'), line_no=lno(c['id'], 'no'), text=c.get('text', ''),
                                     direction=c.get('direction', ''), match=m, status=c.get('status', 'OK'), hold_reason=c.get('hold_reason', ''), bbox_px=json.dumps(box(c))))
        for k in KINDS:
            for o in s.get(k, []):
                if o.get('status') == 'HOLD':
                    x, y = centre.get(G(o['id']), ('', ''))
                    T['hold'].append(dict(sheet=sid, category={'items': 'item', 'opcs': 'offpage', 'lines': 'line'}.get(k, k), ref=G(o['id']), x_px=x, y_px=y, reason=o.get('hold_reason', ''), source=f'testpack/s{sid}.json'))
    for lst, cat in ((err, 'check error'), (warn, 'check warning')):
        for m in lst:
            ref = f"{m['sheet']:02d}-{m['ref']}" if m['ref'] else ''
            x, y = [v * K for v in m['xy']] if m['xy'] else centre.get(ref, ('', ''))
            T['hold'].append(dict(sheet=f"{m['sheet']:02d}", category=cat, ref=ref, x_px=x, y_px=y, reason=m['msg'], source='testpack.py'))
    for k, rows in T.items():
        p = J('deliver', f'{k}_list.csv')
        if not rows and k != 'hold':
            if os.path.exists(p): os.remove(p)  # a list from an earlier run that is now empty
            continue
        with open(p, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, list(rows[0]) if rows else ['sheet', 'category', 'ref', 'x_px', 'y_px', 'reason', 'source']); w.writeheader(); w.writerows(rows)
    try:
        import openpyxl
        wb = openpyxl.Workbook(); wb.remove(wb.active)
        for k, rows in T.items():
            ws = wb.create_sheet(k)
            if rows: ws.append(list(rows[0])); [ws.append([str(v) for v in r.values()]) for r in rows]  # str: nothing re-typed by Excel
        wb.save(J('deliver', f'{name}_lists.xlsx'))
    except ImportError: pass

    md5 = {os.path.basename(f): hashlib.md5(open(f, 'rb').read()).hexdigest() for f in files}
    json.dump(dict(job=name, scope='test package: pipe routing, equipment, major inline items, off-page connectors', units='px at 600 dpi', sources=md5,
                   nodes=nodes, edges=edges, lines=lines, errors=[m['msg'] for m in err], warnings=[m['msg'] for m in warn]),
              open(J('deliver', f'{name}_connectivity_model.json'), 'w', encoding='utf-8'), indent=1, ensure_ascii=False)
    cnt = {k: len(v) for k, v in T.items()}
    rep = [f'# Test-package check, {name}', '', f"Verdict: {'FAIL' if err else 'PASS WITH HOLDS' if T['hold'] else 'PASS'} (automated checks only)", '',
           'Counts: ' + ', '.join(f'{k} {v}' for k, v in cnt.items()), f"Text-layer cross-check on sheets: {sorted(texts) or 'none (no trusted text layer)'}", '',
           '## Inputs (md5)', *[f'- {f} {h}' for f, h in md5.items()], '',
           f'## Errors ({len(err)})', *[f"- {m['msg']}" for m in err], '', f'## Warnings ({len(warn)})', *[f"- {m['msg']}" for m in warn], '']
    open(J('testpack', 'check.md'), 'w', encoding='utf-8').write('\n'.join(rep))
    overlay(job, sheets)
    if not quiet: print('\n'.join(rep))
    return 1 if err else 0


def overlay(job, sheets):
    from PIL import Image, ImageDraw
    Image.MAX_IMAGE_PIXELS = None
    PAL = [(31, 111, 209), (15, 148, 136), (138, 79, 196), (199, 154, 0), (224, 83, 31), (79, 138, 43), (184, 50, 122)]
    for s in sheets:
        png = os.path.join(job, 'pages', f"s{s['sheet']:02d}.png")
        if not os.path.exists(png): continue
        im = Image.open(png).convert('RGB'); d = ImageDraw.Draw(im, 'RGBA'); w = max(4, im.width // 1200); fs = max(14, im.width // 300)
        for i, l in enumerate(s.get('lines', [])):
            p = [tuple(x) for x in l.get('path_px') or []]
            col = (220, 0, 0) if l.get('status') == 'HOLD' else PAL[i % len(PAL)]
            if len(p) > 1: d.line(p, fill=col + (150,), width=w); d.text((p[0][0] + w, p[0][1] + w), f"{l['id']} {l.get('line_no', '')}", fill=col + (255,), font_size=fs)
        for k, col in (('equipment', (0, 90, 255)), ('items', (255, 120, 0)), ('opcs', (120, 60, 0))):
            for o in s.get(k, []):
                if len(o.get('bbox_px') or []) == 4: d.rectangle(o['bbox_px'], outline=((220, 0, 0) if o.get('status') == 'HOLD' else col) + (255,), width=w)
        im.save(os.path.join(job, 'deliver', f"testpack_overlay_{s['sheet']:02d}.png"))


def selfcheck():
    import copy, tempfile
    B = [10, 10, 60, 90]
    s1 = dict(sheet=1, drawing_no='25-0002', equipment=[dict(id='E1', tag='V-2501', bbox_px=B)],
              items=[dict(id='I1', tag='FV-0201', kind='control valve', bbox_px=[90, 40, 110, 60])], opcs=[dict(id='C1', direction='out', to_drawing='25-0003', text='TO P-2502', bbox_px=[150, 40, 200, 60])],
              lines=[dict(id='L1', line_no='6"-P-25001-A1A', route=['E1@N3', 'I1', 'L2', 'C1'], spec_breaks=[dict(after='I1', specs_as_read='A1A/B1A')], path_px=[[60, 50], [150, 50]]),
                     dict(id='L2', line_no='2"-P-25002-A1A', route=['L1', 'HOLD'], status='HOLD', hold_reason='end hidden by text', path_px=[[120, 50], [120, 90]])])
    s2 = dict(sheet=2, drawing_no='25-0003', equipment=[dict(id='E1', tag='P-2502', bbox_px=B)], opcs=[dict(id='C1', direction='in', to_drawing='25-0002', bbox_px=B)],
              lines=[dict(id='L1', line_no='6"-P-25001-A1A', route=['C1', 'E1'], path_px=[[0, 0], [9, 9]])])
    tx = [dict(t=t, bbox_px=[300, 300, 400, 320]) for t in ('V-2501', 'FV-0201', '6"-P-25001-A1A', '2"-P-25002-A1A', '3"-P-25009-A1A')]
    err, warn, links, _ = check([s1, s2], {1: tx}, r'\d+"-[A-Z]+-\d+-\w+')
    assert not err, err
    assert links == {(1, 'C1'): (2, 'C1'), (2, 'C1'): (1, 'C1')}, links
    assert len(warn) == 1 and '3"-P-25009-A1A' in warn[0]['msg'] and warn[0]['xy'] == [350, 310], warn  # line on the drawing, missing from the list
    bad = copy.deepcopy(s1)
    bad['lines'][1].pop('status'); bad['lines'][0]['route'][1] = 'I9'; bad['lines'][0]['line_no'] = '6"-P-25007-A1A'; bad['opcs'].append(dict(id='C2', direction='in')); bad['lines'][1].pop('path_px')
    split = [dict(t='XV', bbox_px=[100, 100, 140, 136]), dict(t='002', bbox_px=[95, 150, 160, 186]), dict(t='846-ML-0028-', bbox_px=[0, 400, 280, 436]), dict(t='2-150B01-W-40', bbox_px=[0, 450, 300, 486])]
    w2 = check([dict(sheet=1, items=[dict(id='I1', tag='XV-002', bbox_px=B), dict(id='I2', tag='XV-003', bbox_px=B)],
                     lines=[dict(id='L1', line_no='846-ML-0028-2-150B01-W-40', route=['I1', 'I2'], path_px=[[0, 0], [1, 1]])])], {1: split})[1]
    assert [w['ref'] for w in w2 if 'text layer' in w['msg']] == ['I2'], w2  # split bubble and wrapped line number found; XV-003 is not there
    jx = dict(sheet=1, items=[dict(id=i, tag=i, kind='valve', bbox_px=B) for i in ('I1', 'I2', 'I3')], opcs=[dict(id=c, direction='in', bbox_px=B) for c in ('C1', 'C2')],
              equipment=[dict(id='E1', tag='E-1', bbox_px=B), dict(id='E2', tag='E-2', bbox_px=B)],
              lines=[dict(id='L1', line_no='A', route=['C1', 'T1', 'I1', 'T2', 'C2'], path_px=[[0, 0], [1, 1]]), dict(id='L2', line_no='A', route=['T1', 'I2', 'T2'], path_px=[[0, 0], [1, 1]]),
                     dict(id='L3', line_no='B', route=['T3', 'E1'], path_px=[[0, 0], [1, 1]]), dict(id='L4', line_no='B', route=['T3', 'E2'], path_px=[[0, 0], [1, 1]]),
                     dict(id='L5', line_no='C', route=['T3', 'I3'], path_px=[[0, 0], [1, 1]])])
    assert not check([jx])[0], check([jx])[0]  # bypass and three-way junction
    jb = copy.deepcopy(jx); jb['lines'][1]['route'] = ['L1', 'I2', 'L1']; jb['lines'][4]['route'] = ['T9', 'I3']; jb['lines'][3]['route'] = ['L3', 'E2']
    e = [x['msg'] for x in check([jb])[0]]
    assert any('L1 twice in one route' in x for x in e) and any('T9: junction on one line only' in x for x in e) and any('L4: tee with L3 is one-sided' in x for x in e), e
    err, warn, links, _ = check([bad, s2], {1: tx[2:3]})
    for want in ('open end', "'I9' not on this sheet", 'C2: off-page connector not at the end', "spec break 'after' 'I1'", 'C2: no bbox_px', 'L2: no path_px'): assert any(want in e['msg'] for e in err), (want, err)
    assert any('25007' in w['msg'] and 'text layer' in w['msg'] for w in warn) and any('line number differs' in w['msg'] for w in warn), warn
    assert links[(1, 'C2')] == 'external'
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, 'testpack'))
        json.dump(dict(job='TP', dpi=300), open(os.path.join(d, 'job.json'), 'w'))
        for s in (s1, s2): json.dump(s, open(os.path.join(d, 'testpack', f"s{s['sheet']:02d}.json"), 'w'))
        assert run(d, quiet=True) == 0
        R = lambda k: list(csv.DictReader(open(os.path.join(d, f'deliver/{k}_list.csv'), encoding='utf-8-sig')))
        rows = R('line')
        assert rows[0]['line_id'] == '01-L1' and rows[0]['line_no'] == '6"-P-25001-A1A' and rows[0]['from'] == 'V-2501 (N3)' and rows[0]['to'] == 'OPC 25-0003 TO P-2502', rows[0]
        assert rows[0]['inline_items'] == 'FV-0201 > tee on 2"-P-25002-A1A' and rows[1]['from'] == 'tee on 6"-P-25001-A1A' and rows[1]['status'] == 'HOLD' and rows[1]['to_id'] == ''
        assert R('offpage')[0]['match'] == '02-C1' and R('offpage')[0]['line_no'] == '6"-P-25001-A1A' and R('valve')[0]['line_id'] == '01-L1'
        assert [(h['ref'], h['x_px'], h['y_px']) for h in R('hold')] == [('01-L2', '240', '100')], R('hold')  # 300 dpi read -> 600 dpi px
        m = json.load(open(os.path.join(d, 'deliver/TP_connectivity_model.json')))
        assert m['lines'][0]['run'] == ['01-E1', '01-I1', '01-T-L1-L2', '01-C1'] and m['lines'][1]['run'] == ['01-T-L1-L2'] and m['lines'][0]['path_px'] == [[120, 100], [300, 100]]
        assert next(n for n in m['nodes'] if n['id'] == '01-E1')['bbox_px'] == [20, 20, 120, 180] and len(m['edges']) == 4
        json.dump(jx, open(os.path.join(d, 'testpack/s01.json'), 'w')); os.remove(os.path.join(d, 'testpack/s02.json')); assert run(d, quiet=True) == 0
        mj = json.load(open(os.path.join(d, 'deliver/TP_connectivity_model.json')))
        assert [l['run'] for l in mj['lines']][:2] == [['01-C1', '01-T1', '01-I1', '01-T2', '01-C2'], ['01-T1', '01-I2', '01-T2']] and sum(n['id'] == '01-T3' for n in mj['nodes']) == 1
        json.dump(s1, open(os.path.join(d, 'testpack/s01.json'), 'w')); json.dump(s2, open(os.path.join(d, 'testpack/s02.json'), 'w')); run(d, quiet=True)
        hitl = os.path.join(os.path.dirname(os.path.abspath(__file__)), *['..'] * 4, 'gcme-pid-digitization', 'server')
        if os.path.exists(os.path.join(hitl, 'jobs.py')):  # the review app next to the plugin must read the result as a job
            sys.path.insert(0, hitl); import jobs
            assert jobs.is_job(d)
            p = jobs.job_data(d, 'TP')
            assert [s['id'] for s in p['sheets']] == ['01', '02'] and set(p['lists']) == {'equipment', 'line', 'valve', 'offpage'}, (p['sheets'], list(p['lists']))
            assert {s['id'] for s in p['shapes']} == {n['id'] for n in m['nodes'] if n['kind'] != 'junction'} | {l['line_id'] for l in m['lines']}
            assert all(h['xy'] and h['ref'] for h in p['holds']) and p['holds'][0]['sheet'] == '01' and p['links'] == [['01-C1', '02-C1']], (p['holds'], p['links'])
            assert p['runs']['01-L1'] == m['lines'][0]['run']
            print('  read by gcme-pid-digitization/server/jobs.py OK')
        json.dump(bad, open(os.path.join(d, 'testpack/s01.json'), 'w')); assert run(d, quiet=True) == 1
    print('testpack selfcheck OK')


if __name__ == '__main__':
    if '--selfcheck' in sys.argv: selfcheck(); sys.exit(0)
    a = [x for x in sys.argv[1:] if not x.startswith('--')]
    if len(a) != 1: sys.exit(__doc__)
    sys.exit(run(a[0], '--quiet' in sys.argv))
