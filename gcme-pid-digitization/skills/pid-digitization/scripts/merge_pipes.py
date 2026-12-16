"""Merge symbols/items.json + lines/connections.json (reader schema in agents/symbol-reader.md and
agents/line-reader.md, "connections.json schema") into model/model.json, model/edges.csv, model/holds.csv.
Run with cwd = job root:  python3 <plugin>/skills/pid-digitization/scripts/merge_pipes.py
Deterministic, no data changed: tags/sizes/line numbers are copied as read. Exits 1 naming the missing key
when the reader output does not follow the schema: fix the reader output, do not write a job-local merge.
ponytail: one sheet per job folder (first used on 14780-8120-25-21-0008); multi-sheet = one run per sheet, then scripts/multisheet/pack_hitl.py."""
import json, csv, hashlib, collections, sys
md5 = lambda p: hashlib.md5(open(p, 'rb').read()).hexdigest()
it = json.load(open('symbols/items.json')); c = json.load(open('lines/connections.json')); job = json.load(open('job.json'))
if isinstance(it, dict): it = it['items']
REQ = dict(top=('sheet', 'pipes', 'tees', 'signals', 'off_page_connectors', 'spec_breaks', 'holds'),
           pipe=('line_id', 'line_no', 'line_no_status', 'nodes', 'edge_sizes', 'path_px', 'flow', 'flow_status'),
           edge_size=('size', 'status', 'basis'), tee=('tee_id', 'px', 'run_line', 'branch_lines'),
           signal=('id', 'from_item', 'to_item', 'path_px'), item=('id', 'category', 'bbox_px'), hold=('id', 'reason'))
def need(obj, kind, where):
    miss = [k for k in REQ[kind] if k not in obj]
    if miss: sys.exit(f'merge_pipes: {where} lacks {miss} (schema: agents/line-reader.md / symbol-reader.md)')
need(c, 'top', 'lines/connections.json')
for p in c['pipes']:
    need(p, 'pipe', f"pipe {p.get('line_id')}")
    for z in p['edge_sizes']: need(z, 'edge_size', f"pipe {p['line_id']} edge_sizes")
for t in c['tees']: need(t, 'tee', f"tee {t.get('tee_id')}")
for x in c['signals']: need(x, 'signal', f"signal {x.get('id')}")
for h in c['holds']: need(h, 'hold', 'connections.json holds row')
for i in it: need(i, 'item', f"item {i.get('id')}")
SHEET = c['sheet']
byid = {i['id']: i for i in it}
NOTEKIND = ('note', 'line_label', 'other')
used = {n for p in c['pipes'] for n in p['nodes']} | {x for s in c['signals'] for x in (s['from_item'], s['to_item'])}
nodes, notes = [], []
for i in it:
    if i['category'] in NOTEKIND and i['id'] not in used:
        notes.append(dict(id=i['id'], sheet=SHEET, kind=i['category'], text=(i.get('attributes') or {}).get('text', i.get('tag', '')),
                          bbox_px=i['bbox_px'], status=i.get('status', 'OK'), hold_reason=i.get('hold_reason', ''))); continue
    n = dict(id=i['id'], sheet=SHEET, kind=i['category'], tag=i.get('tag', ''), type=i.get('type', ''), attributes=i.get('attributes') or {},
             bbox_px=i['bbox_px'], status=i.get('status', 'OK'), hold_reason=i.get('hold_reason', ''), type_basis=i.get('type_basis', ''),
             confidence=i.get('confidence', ''), source_tile=i.get('source_tile', ''))
    if i.get('outline_px'): n['outline_px'] = i['outline_px']
    if i.get('ports'): n['ports'] = i['ports']
    nodes.append(n)
for t in c['tees']:
    nodes.append(dict(id=t['tee_id'], sheet=SHEET, kind='junction', tag='', type='branch tee', bbox_px=[t['px'][0]-6, t['px'][1]-6, t['px'][0]+6, t['px'][1]+6],
                      attributes=dict(point_px=t['px'], run_line=t['run_line'], branch_lines=t['branch_lines']),
                      status=t.get('status', 'OK'), hold_reason=t.get('hold_reason', ''), type_basis='Line Reader tees (lines/connections.json)', confidence='high'))
for o in c.get('open_ends', []):
    nodes.append(dict(id=o['id'], sheet=SHEET, kind='line_end', tag='', type='open end', bbox_px=[o['px'][0]-6, o['px'][1]-6, o['px'][0]+6, o['px'][1]+6],
                      attributes=dict(point_px=o['px'], description=o.get('description', '')), status=o.get('status', 'OK'), hold_reason=o.get('hold_reason', '')))
for n in nodes: b_ = n['bbox_px']; n['xy_px'] = [(b_[0] + b_[2]) // 2, (b_[1] + b_[3]) // 2]  # layout alias for dexpi_graph.py (bbox centre)
ids = {n['id'] for n in nodes}
missing = sorted({x for x in used if x not in ids})
if missing: sys.exit(f'merge: node ids used by lines but not found: {missing}')
edges, lines = [], []
for p in c['pipes']:
    seq = p['nodes']; ports = p.get('ports') or {}
    es = p['edge_sizes']; assert len(es) == len(seq) - 1, p['line_id']
    rev = p.get('flow') == 'reverse'
    for k, (a, b) in enumerate(zip(seq, seq[1:])):
        s, t = (b, a) if rev else (a, b)
        edges.append(dict(id=f"{p['line_id']}-E{k+1:02d}", sheet=SHEET, kind='process', source=s, target=t,
                          source_port=ports.get(s, ''), target_port=ports.get(t, ''), line_id=p['line_id'], line_no=es[k].get('line_no') or p['line_no'],
                          line_no_status=es[k].get('line_no_status') or p['line_no_status'], line_no_basis=es[k].get('line_no_basis', ''), size=es[k]['size'], size_status=es[k]['status'], size_basis=es[k]['basis'], spec=es[k].get('spec') or p.get('spec', ''), spec_basis=es[k].get('spec_basis', ''), insulation=es[k].get('insulation') or p.get('insulation', ''), thickness_class=p.get('thickness_class', ''),
                          flow='directed' if p.get('flow') in ('forward', 'reverse') else ('bidirectional' if p.get('flow') == 'bidirectional' else 'HOLD'), flow_status=p.get('flow_status', 'HOLD'),
                          direction_basis=p.get('direction_basis', ''), status=p.get('status', 'OK'), hold_reason=p.get('hold_reason', '')))
    L = {k: v for k, v in p.items() if k not in ('nodes', 'path_px', 'ports')}
    L.update(sheet=SHEET, kind='pipe', **{'from': seq[0], 'to': seq[-1]}, run=seq[1:-1], nodes=seq, ports=ports, path_px=p['path_px'])
    lines.append(L)
for s in c['signals']:
    edges.append(dict(id=s['id'], sheet=SHEET, kind='signal', source=s['from_item'], target=s['to_item'], source_port='', target_port='',
                      line_id=s['id'], line_no='', signal_type=s.get('signal_type', 'HOLD'), source_tag=byid.get(s['from_item'], {}).get('tag', ''),
                      target_tag=byid.get(s['to_item'], {}).get('tag', ''), flow='from->to', flow_status='DRAWN' if s.get('status') == 'OK' else 'HOLD',
                      status=s.get('status', 'OK'), hold_reason=s.get('hold_reason', ''), path_px=s['path_px']))
tagged = {(i['tag']): i['id'] for i in it if i['category'] == 'equipment' and i.get('tag')}
for i in it:
    d = (i.get('attributes') or {}).get('drives')
    if d:
        if d not in tagged: sys.exit(f'merge: motor {i["id"]} drives unknown {d}')
        edges.append(dict(id=f"DRV-{i['id']}", sheet=SHEET, kind='driver', source=i['id'], target=tagged[d], source_port='', target_port='shaft',
                          line_id='', line_no='', flow='', flow_status='', status='OK', hold_reason='', basis='Symbol Reader attributes.drives (motor beside pump)'))
# annotation links, by exact tag only: bubble -> body with the same tag; flag -> instrument named in attributes.associated_instrument
inst_by_tag = collections.defaultdict(list); body_by_tag = collections.defaultdict(list)
for n in nodes:
    if n['tag']: (inst_by_tag if n['kind'] == 'instrument' else body_by_tag)[n['tag']].append(n['id'])
for n in nodes:
    if n['kind'] != 'instrument': continue
    tg = None
    if n['tag'] and len(inst_by_tag[n['tag']]) == 1 and len(body_by_tag[n['tag']]) == 1: tg, why = body_by_tag[n['tag']][0], 'same tag on bubble and body'
    ai = n['attributes'].get('associated_instrument', '')
    if not n['tag'] and ai in inst_by_tag and len(inst_by_tag[ai]) == 1: tg, why = inst_by_tag[ai][0], 'attributes.associated_instrument ' + ai
    if tg: edges.append(dict(id=f"AN-{n['id']}", sheet=SHEET, kind='annotates', source=n['id'], target=tg, source_port='', target_port='',
                             line_id='', line_no='', flow='', flow_status='', status='OK', hold_reason='', basis=why))
bad = [e['id'] for e in edges if e['source'] not in ids or e['target'] not in ids]
if bad: sys.exit(f'merge: dangling edges {bad}')
# alias keys read by skills/dexpi/tools/dexpi_graph.py compare() (a, b, type, line); values unchanged
TYPE = dict(process='pipe', signal='signal', driver='association', annotates='association')
for e in edges: e.update(a=e['source'], b=e['target'], type=TYPE[e['kind']], line=e['line_id'] if e['kind'] == 'process' else '')
# holds: one row per item; category/ref/what is the DEXPI exporter's key, the rest is for people
H = []
def hold(cat, ref, what, loc, reason, src): H.append(dict(category=cat, ref=ref, what=what, line=ref if cat == 'line' else '', sheet=SHEET, location=str(loc), reason=reason, source=src))
for n in nodes:
    if n['status'] == 'HOLD': hold('item', n['id'], n['tag'] or n['type'], n['bbox_px'], n['hold_reason'], 'symbols' if n['kind'] != 'junction' else 'lines')
for n in notes:
    if n['status'] == 'HOLD': hold('note', n['id'], n['text'][:60], n['bbox_px'], n['hold_reason'], 'symbols')
for L in lines:
    px = L['path_px'][0]
    dup_ln = L.get('line_no_status') == 'HOLD' and 'line number' in str(L.get('hold_reason', '')).lower()  # same fact as the line_no row
    if L.get('status') == 'HOLD' and not dup_ln: hold('line', L['line_id'], 'line status', px, L.get('hold_reason', ''), 'lines')
    if L.get('line_no_status') == 'HOLD': hold('line', L['line_id'], 'line_no', px, 'no line number drawn / not readable for this pipe (' + L.get('line_no_basis', '') + ')', 'lines')
    for k, z in enumerate(L['edge_sizes']):
        if z['status'] == 'HOLD': hold('line', L['line_id'], f"size {L['nodes'][k]}->{L['nodes'][k+1]}", px, z['basis'], 'lines')
    if L.get('flow_status') == 'HOLD': hold('line', L['line_id'], 'flow', px, L['direction_basis'] if str(L.get('direction_basis', '')).startswith('pump discharge check') else 'no flow arrow drawn and no pump/check/PSV basis', 'lines')
    inf = [f"{L['nodes'][k]}->{L['nodes'][k+1]} {z['size']}" for k, z in enumerate(L['edge_sizes']) if z['status'] == 'INFERRED']
    if inf: hold('inferred', L['line_id'], 'size (confirm)', px, 'INFERRED, confirm: ' + '; '.join(inf) + ' | ' + L['edge_sizes'][next(k for k, z in enumerate(L['edge_sizes']) if z['status'] == 'INFERRED')]['basis'], 'lines')
    for fld in ('spec', 'insulation'):
        infc = [f"{L['nodes'][k]}->{L['nodes'][k+1]} {z[fld]}" for k, z in enumerate(L['edge_sizes']) if z.get(f'{fld}_status') == 'INFERRED']
        if infc: hold('inferred', L['line_id'], f'{fld} (confirm)', px, 'INFERRED, confirm: ' + '; '.join(infc) + ' | ' + next(z[f'{fld}_basis'] for z in L['edge_sizes'] if z.get(f'{fld}_status') == 'INFERRED'), 'lines')
    if L.get('flow_status') == 'INFERRED': hold('inferred', L['line_id'], 'flow (confirm)', px, 'INFERRED, confirm: ' + str(L.get('direction_basis', '')), 'lines')
    if L.get('line_no_status') == 'INFERRED': hold('inferred', L['line_id'], 'line_no (confirm)', px, 'INFERRED, confirm: ' + str(L.get('line_no_basis', '')), 'lines')
for s in c['signals']:
    if s.get('status') == 'HOLD': hold('signal', s['id'], 'signal', s['path_px'][0], s.get('hold_reason', ''), 'lines')
# reader holds (lines/connections.json "holds", ids H001..): a pipe_size / pipe_flow / pipe_identity hold whose px lies on exactly
# one final line is that line's fact. Still HOLD there -> its reason is added to the line's row; settled -> archived, not a row.
def _d(q, a, b):
    (x, y), (x1, y1), (x2, y2) = q, a, b; L2 = (x2 - x1) ** 2 + (y2 - y1) ** 2
    t = 0 if not L2 else max(0, min(1, ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / L2))
    return ((x - x1 - t * (x2 - x1)) ** 2 + (y - y1 - t * (y2 - y1)) ** 2) ** 0.5
FIELD = {'pipe_size': 'size', 'pipe_flow': 'flow', 'pipe_identity': 'line_no', 'Unlabeled pipe run': 'line_no'}  # last: run_pipeline's no-number hold
superseded, appended = [], 0
BLANKET = {'parsed_from_line_no', 'parsed_from_600dpi_line_no', 'size pending review'}  # a whole-line fill does not settle a reader's size doubt
for h in c['holds']:
    f = FIELD.get(h['reason'].split(':')[0].strip()); q = h.get('px')
    on = [L for L in lines if f and q and len(L['path_px']) >= 2 and min(_d(q, a, b) for a, b in zip(L['path_px'], L['path_px'][1:])) <= 12]
    if len(on) != 1 or (f == 'size' and all(z.get('basis') in BLANKET for z in on[0]['edge_sizes'])):
        hold('reader', h['id'], 'line reader hold', q or '', h['reason'], 'lines'); continue
    L = on[0]
    rows = [r for r in H if r['ref'] == L['line_id'] and r['category'] == 'line' and r['what'].split(' ')[0] == f]
    if rows: rows[0]['reason'] += f" | reader {h['id']}: {h['reason']}"; appended += 1; continue
    st = {'size': ','.join(sorted({z['status'] for z in L['edge_sizes']})), 'flow': L.get('flow_status', ''), 'line_no': L.get('line_no_status', '')}[f]
    superseded.append(dict(reader_hold=h['id'], px=q, reason=h['reason'], line_id=L['line_id'], field=f, final_status=st,
                           final_basis={'size': '; '.join(sorted({z['basis'] for z in L['edge_sizes']}))[:300], 'flow': L.get('direction_basis', ''), 'line_no': L.get('line_no_basis', '')}[f]))
with open('model/reader_holds_superseded.csv', 'w', newline='') as f_:
    w = csv.DictWriter(f_, ['reader_hold', 'px', 'reason', 'line_id', 'field', 'final_status', 'final_basis']); w.writeheader(); w.writerows(superseded)
deg = collections.Counter(x for e in edges for x in (e['source'], e['target']))
isolated = [n['id'] for n in nodes if deg[n['id']] == 0]
sig_ann = [x for x in isolated if next(n for n in nodes if n['id'] == x)['attributes'].get('on_signal_between')]
for x in isolated:
    if x in sig_ann: continue
    n = next(n for n in nodes if n['id'] == x)
    hold('isolated', x, n['tag'] or n['type'], n['bbox_px'], 'node has no edge in the model (annotation/flag or not traced)', 'merge')
from PIL import Image
_W, _H = Image.open(f'pages/s{SHEET}.png').size
model = dict(job=job['job'], drawing=job.get('title_block', {}), sheets=[SHEET], render_dpi=job['dpi'], px_basis=f"pages/s{SHEET}.png ({_W}x{_H}, {job['dpi']} dpi)",
             inputs={f: md5(f) for f in ('symbols/items.json', 'lines/connections.json', 'lines/lines.csv')},
             nodes=nodes, edges=edges, lines=lines, off_page_connectors=c['off_page_connectors'], spec_breaks=c['spec_breaks'],
             leaders_not_pipes=c.get('leaders_not_pipes', []), notes=notes, isolated_nodes=isolated, signal_annotations=sig_ann, conventions=c.get('conventions', {}))
json.dump(model, open('model/model.json', 'w'), indent=1, ensure_ascii=False)
with open('model/edges.csv', 'w', newline='') as f:
    w = csv.writer(f); w.writerow(['source', 'target', 'id', 'kind', 'line_id', 'line_no', 'flow', 'flow_status', 'source_port', 'target_port', 'status'])
    for e in edges: w.writerow([e['source'], e['target'], e['id'], e['kind'], e['line_id'], e['line_no'], e['flow'], e.get('flow_status', ''), e['source_port'], e['target_port'], e['status']])
with open('model/holds.csv', 'w', newline='') as f:
    w = csv.DictWriter(f, ['category', 'ref', 'what', 'line', 'sheet', 'location', 'reason', 'source']); w.writeheader(); w.writerows(H)
C = collections.Counter
print('nodes', len(nodes), dict(C(n['kind'] for n in nodes))); print('edges', len(edges), dict(C(e['kind'] for e in edges)))
print('lines', len(lines), 'notes', len(notes), 'holds', len(H), dict(C(h['category'] + '/' + h['what'] if h['category'] == 'line' else h['category'] for h in H)))
print('isolated', isolated)
if __name__ == '__main__':
    # self-check: every edge resolves, every pipe chain is reproduced edge for edge
    assert sum(len(p['nodes']) - 1 for p in c['pipes']) == sum(1 for e in edges if e['kind'] == 'process')
    # every reader hold is a row, evidence on a line row, or archived as superseded: none dropped
    assert sum(1 for h in H if h['category'] == 'reader') + appended + len(superseded) == len(c['holds']), 'reader hold conservation'
    print('reader holds:', len(c['holds']), '-> rows', sum(1 for h in H if h['category'] == 'reader'), 'on line rows', appended, 'superseded', len(superseded))
    assert len(set(e['id'] for e in edges)) == len(edges)
