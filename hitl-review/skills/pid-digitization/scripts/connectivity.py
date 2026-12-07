"""Connectivity graph viewer (offline-capable HTML, Cytoscape) from the merged model.

Usage, from anywhere:
  python -X utf8 connectivity.py <job_dir> [--short PI-005] [--relief FLARE] [--out deliver/connectivity_<job>.html]

Reads <job>/model/model.json (merge output: nodes/edges/lines/off_page_connectors/notes) and <job>/job.json,
fills ../templates/connectivity_template.html (replaces __DATA__) and writes deliver/connectivity_<job>.html.
Mapping: nozzles become names on pipe edges (not nodes); valve tag bubbles with attributes.body_item merge into the
valve body; flags/markers ('other') are not drawn; HOLD lines get the amber halo, HOLD items a dashed red border.
--relief: regex matched against outgoing off-page connector number + text to list where PSVs discharge."""
import argparse, collections, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
TPL = os.path.join(HERE, '..', 'templates', 'connectivity_template.html')
PALETTE = ['#e0531f', '#1f6fd1', '#0f9488', '#8a4fc4', '#c79a00', '#5aa9c9', '#7d8b99', '#b8327a', '#4f8a2b', '#a0522d']

ap = argparse.ArgumentParser()
ap.add_argument('job'); ap.add_argument('--short'); ap.add_argument('--relief', default='FLARE'); ap.add_argument('--out')
A = ap.parse_args()
J = lambda *p: os.path.join(A.job, *p)
m = json.load(open(J('model', 'model.json'), encoding='utf-8'))
job = json.load(open(J('job.json'), encoding='utf-8'))
name = job.get('job') or os.path.basename(os.path.abspath(A.job))
SH = A.short or job.get('short') or name
NB = {n['id']: n for n in m['nodes']}
LN = {l['line_id']: l for l in m['lines']}


def as_read(a, skip=()):
    return [f"[AS-READ] {k}: {v}" for k, v in a.items() if k not in skip and not k.endswith('_bbox_px') and v not in (None, '', [])]


def kind_of(n):
    k, t = n['kind'], n['type'].lower()
    if k == 'equipment': return 'equip'
    if k == 'junction': return 'tee'
    if k == 'offpage': return 'opc_out'  # refined below from the Line Reader direction
    if k == 'valve':
        if 'safety valve' in t or 'relief valve' in t: return 'psv'
        if 'check valve' in t: return 'check'
        if 'control valve' in t or 'on-off valve' in t or 'solenoid' in t: return 'cv'
        return 'valve'
    if k == 'special': return 'blind' if 'blind' in t else 'fitting'
    if k == 'instrument': return 'inst'
    return None


opc_dir = {o['id']: o.get('direction', '') for o in m.get('off_page_connectors', [])}
proc_ends = collections.Counter(x for e in m['edges'] if e['kind'] == 'process' for x in (e['source'], e['target']))
bubble_of = {n['attributes']['body_item']: n for n in m['nodes'] if n['attributes'].get('body_item')}
eq_of_nozzle = {e['source']: e['target'] for e in m['edges'] if e['kind'] == 'nozzle'}

nodes, alias = [], {}
for n in m['nodes']:
    k = kind_of(n); a = n['attributes']
    if n['kind'] == 'offpage':
        dr = opc_dir.get(n['id']) or a.get('arrow', '')
        k = 'opc_in' if str(dr).startswith('in') else 'opc_out'
    if n['kind'] == 'instrument' and a.get('body_item'):
        alias[n['id']] = a['body_item']; continue
    if n['kind'] == 'nozzle':
        alias[n['id']] = eq_of_nozzle.get(n['id'], n['id']); continue
    if k is None: continue
    if k == 'inst' and proc_ends[n['id']]: k = 'sensor'
    d = dict(id=n['id'], kind=k, sheet=SH, label=n['tag'] or a.get('position_text') or '', cls=n['type'])
    b = bubble_of.get(n['id'])
    if b:
        d['label'] = b['tag']; d['isa'] = b['attributes'].get('function_letters', ''); d['loc'] = b['attributes'].get('location', '')
    notes = []
    if k == 'equip':
        d['desc'] = a.get('name', '') or a.get('service', '') or a.get('dimension', '') or a.get('DIMENSION', '')
        d['eq_d'] = n['type']
        notes = as_read(a, ('name', 'data_basis', 'type_basis'))
        nz = [x['tag'] for x in m['nodes'] if x['kind'] == 'nozzle' and eq_of_nozzle.get(x['id']) == n['id']]
        if nz: notes.append('[AS-READ] nozzles: ' + ', '.join(nz))
    elif k == 'tee':
        d['label'] = ''
    elif k.startswith('opc'):
        d['label'] = a.get('connector_number', n['tag']); d['desc'] = a.get('text', '')
        d['boundary'] = f"{'from' if k == 'opc_in' else 'to'} drawing {d['label']} (not linked)"
    elif k in ('inst', 'sensor'):
        d['isa'] = a.get('function_letters', ''); d['loc'] = a.get('location', '')
        notes = as_read(a, ('function_letters', 'loop_number', 'location', 'location_basis', 'bubble_style', 'full_tag_basis'))
    else:
        if a.get('position_text'): d['pos'] = a['position_text']
        if a.get('fail_position'): d['fail'] = a['fail_position']
        if a.get('set_pressure'): d['set'] = a['set_pressure']
        if a.get('key_interlock_valves'): d['interlock'] = a['key_interlock_valves']
        notes = as_read(a, ('orientation', 'body_fill', 'candidate', 'tag_bubble', 'size_basis', 'type_basis'))
    if n['status'] == 'HOLD': d['flag'] = f"HOLD: {n['hold_reason']}"
    elif any('HOLD' in str(v) for v in a.values()):
        d['flag'] = 'attribute HOLD: ' + '; '.join(f"{k_}={v}" for k_, v in a.items() if 'HOLD' in str(v))
    d['notes'] = notes + [f"[SOURCE] {n['id']} · {n.get('source_crop', '')} · confidence {n.get('confidence', '')}"]
    nodes.append(d)

ids = {d['id'] for d in nodes}
res = lambda x: alias.get(x, x)
edges = []
for e in m['edges']:
    if e['kind'] == 'nozzle': continue
    s, t = res(e['source']), res(e['target'])
    if e['kind'] == 'process':
        l = LN.get(e['line_id'], {})
        for x in (s, t):
            if x not in ids and str(x).startswith('OPEN@'):
                nodes.append(dict(id=x, kind='end', sheet=SH, label='open end', cls='open pipe end', flag='HOLD: pipe end in open space (rule 1)', notes=[])); ids.add(x)
        nz = [NB[x]['tag'] for x in (e['source'], e['target']) if NB.get(x, {}).get('kind') == 'nozzle']
        nz += [p for p in (e.get('source_port'), e.get('target_port')) if p and '@' in str(p)]
        ln = l.get('line_no', '')
        edges.append(dict(s=s, t=t, kind='tap' if l.get('kind') == 'instrument-tap' else 'process', nozzle=', '.join(nz),
                          line=ln if ln and 'HOLD' not in ln else 'unnumbered',
                          size=f"{l['size']}\"" if l.get('size') and 'HOLD' not in l['size'] else '', fluid=l.get('service_code', ''),
                          pclass=l.get('spec', ''), ins=l.get('insulation', ''), seg=f"{e['line_id']} ({l.get('kind', '')})",
                          hold=l.get('status') == 'HOLD' or e['status'] == 'HOLD',
                          seg_notes=[x for x in (l.get('hold_reason') and f"[HOLD] {l['hold_reason']}", l.get('notes') and f"[AS-READ] {l['notes']}") if x],
                          flow=e.get('flow_status') in ('OK', 'DRAWN', 'ARROW_CONFIRMED') and e.get('flow') != 'bidirectional', flow_basis=l.get('flow_basis', '') or e.get('direction_basis', ''), note=e.get('hold_reason', '')))
    else:
        st = e.get('signal_type', '')
        edges.append(dict(s=s, t=t, kind='sense' if 'capillary' in st or 'impulse' in st else 'signal', line=e['id'],
                          sig=f"{st} · {e.get('meaning', '')}".strip(' ·'), note=e.get('note', ''), hold=e['status'] == 'HOLD', flow=False))
lost = [x for x in edges if x['s'] not in ids or x['t'] not in ids]
edges = [x for x in edges if x not in lost]

codes = sorted({x['fluid'] for x in edges if x.get('fluid')})
lg = job.get('legend') or {}
G = dict(sheets=[dict(DrawingNumber=job.get('drawing_no') or job.get('gc_dwg_no') or name, DrawingName='Piping and Instrument Diagram - ' + (job.get('title', '').split(' - ', 1)[-1] or name),
                      RevisionNumber=job.get('revision', ''), ProjectNumber=job.get('job_number') or job.get('project', ''), EnterpriseName=job.get('client', ''), short=SH)],
         general_notes={SH: [n['text'] for n in m.get('notes', []) if n.get('type') == 'drawing note']},
         nodes=nodes, edges=edges, links=[], source='model.json (round-trip-checked against DEXPI XML)',
         fluid_colors={c: PALETTE[i % len(PALETTE)] for i, c in enumerate(codes)}, relief_pattern=A.relief,
         legend=dict(_source=dict(A=lg.get('A', 'no legend sheet supplied: service codes as printed in line numbers'), B=lg.get('B', 'instrument symbols per ISA 5.1')),
                     fluid=lg.get('fluid', {}), fluid_prefix=lg.get('fluid_prefix', {}), phase=lg.get('phase', {}),
                     legend_defects=lg.get('defects', ['No legend sheet supplied: service codes, piping classes and insulation codes are not decoded.'])
                     + [f"{sum(1 for l in m['lines'] if l.get('status') == 'HOLD')} of {len(m['lines'])} lines carry a HOLD; see model/holds.csv."]))

html = open(TPL, encoding='utf-8').read().replace('const G=__DATA__;', 'const G=' + json.dumps(G, ensure_ascii=False, separators=(',', ':')) + ';')
out = A.out or J('deliver', f'connectivity_{name}.html')
os.makedirs(os.path.dirname(out), exist_ok=True)
open(out, 'w', encoding='utf-8').write(html)
print(out, dict(collections.Counter(n['kind'] for n in nodes)), dict(collections.Counter(e['kind'] for e in edges)), 'edges not drawn:', len(lost))
