"""Deliverables from the frozen files only (model/freeze.json), for a model built by scripts/merge_pipes.py.
Run from the job root:  python3 <plugin>/skills/pid-digitization/scripts/build_pipes.py
model/freeze.json = {"job", "verdict", "md5": {path: md5}} written at the md5 freeze (skill step 8).
Refuses to run if any frozen file's md5 changed. Values are copied as drawn: where an item has size_as_drawn it is used."""
import json, csv, hashlib, shutil, collections, sys
import openpyxl
from openpyxl.styles import Font, PatternFill
from PIL import Image, ImageDraw, ImageFont
Image.MAX_IMAGE_PIXELS = None
fr = json.load(open('model/freeze.json'))
bad = [f for f, h in fr['md5'].items() if hashlib.md5(open(f, 'rb').read()).hexdigest() != h]
if bad: sys.exit(f'frozen files changed, re-open the check: {bad}')
JOB = fr['job']; m = json.load(open('model/model.json')); SHEET = m['sheets'][0]
N = {n['id']: n for n in m['nodes']}
on_line = collections.defaultdict(list)
for L in m['lines']:
    for x in L['nodes']: on_line[x].append(L)
def lines_of(i): return '; '.join(L['line_id'] for L in on_line[i])
LN_BASIS = {L['line_id']: L.get('line_no_basis') or '' for L in m['lines']}
SEG_LN = collections.defaultdict(set)  # an item takes the number printed on its own stretch (class/size/insulation breaks)
for e in m['edges']:
    if e['kind'] == 'process':
        stub = str(LN_BASIS.get(e['line_id'], '')).startswith('R39')  # valve stub: no number by rule, not a HOLD
        for x in (e['source'], e['target']): SEG_LN[x].add(e['line_no'] or ('N/A (R39 valve stub)' if stub else 'HOLD'))
def lnos_of(i): return '; '.join(sorted(SEG_LN.get(i) or {L['line_no'] or 'HOLD' for L in on_line[i]}))
def sz(a): return a.get('size_as_drawn') or a.get('size', '')
def lbl(x): n = N.get(x); return f"{x} {n['tag'] or n['type']}" if n else x
J = lambda v: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else (v if v is not None else '')
base = lambda n: dict(id=n['id'], sheet=SHEET, tag=n['tag'], type=n['type'], status=n['status'], hold_reason=n['hold_reason'], confidence=n.get('confidence', ''), type_basis=n.get('type_basis', ''), bbox_px=J(n['bbox_px']), source_tile=n.get('source_tile', ''))
S = {}
def _equip_data(n):
    a = n.get('attributes') or {}
    if isinstance(a.get('data'), dict):
        return json.dumps(a['data'], ensure_ascii=False)
    dd = a.get('design_data', '')
    if isinstance(dd, dict):
        return json.dumps(dd, ensure_ascii=False)
    parsed = {}
    for line in str(dd).splitlines():
        if ':' in line:
            k, v = line.split(':', 1)
            k, v = k.strip(), v.strip()
            if k and v:
                parsed[k] = v
    return json.dumps(parsed, ensure_ascii=False) if parsed else '{}'

eq = [n for n in m['nodes'] if n['kind'] == 'equipment']
S['equipment_list'] = [dict(base(n), name=n['attributes'].get('name', n['attributes'].get('text', '')), design_data=n['attributes'].get('design_data', ''),
    data=_equip_data(n), nozzles=', '.join(str(p.get('name') or p.get('tag') or '') for p in n.get('ports', []) if isinstance(p, dict) and (p.get('name') or p.get('tag'))),
    drives=n['attributes'].get('drives', ''), ports=J(n.get('ports', [])), outline_px=J(n.get('outline_px', '')), lines=lines_of(n['id'])) for n in eq]
anno = collections.defaultdict(list)
for e in m['edges']:
    if e['kind'] == 'annotates': anno[e['source']].append(e['target'])
S['instrument_list'] = [dict(base(n), function_letters=n['attributes'].get('function_letters', ''), loop_no=n['attributes'].get('loop_no', ''),
    location=n['attributes'].get('location', ''), marks=n['attributes'].get('marks', ''), text=n['attributes'].get('text', ''),
    linked_to='; '.join(lbl(t) for t in anno[n['id']]), on_signal_between=n['attributes'].get('on_signal_between', ''),
    unit_prefix_note=n['attributes'].get('unit_prefix_note', ''), lines=lines_of(n['id'])) for n in m['nodes'] if n['kind'] == 'instrument']
S['valve_list'] = [dict(base(n), size_as_drawn=sz(n['attributes']), fail_action=n['attributes'].get('fail_action', ''), set_pressure=n['attributes'].get('set_pressure', ''),
    marks=n['attributes'].get('marks', n['attributes'].get('lock', '')), line_id=lines_of(n['id']), line_no=lnos_of(n['id']), attributes=J(n['attributes'])) for n in m['nodes'] if n['kind'] == 'valve']
S['special_items_list'] = [dict(base(n), category=n['kind'], size_as_drawn=sz(n['attributes']), line_id=lines_of(n['id']), line_no=lnos_of(n['id']), attributes=J(n['attributes']))
    for n in m['nodes'] if n['kind'] in ('special', 'reducer', 'spec_break')]
S['line_list'] = [dict(line_id=L['line_id'], sheet=SHEET, line_no=L['line_no'] or '', line_no_status=L['line_no_status'], line_no_basis=L.get('line_no_basis', ''),
    line_no_segments=' | '.join(f"{g['line_no']} ({lbl(g['from'])} -> {lbl(g['to'])})" for g in L.get('segments') or []) if any(g['line_no'] != L['line_no'] for g in L.get('segments') or []) else '',
    size=L.get('size', ''), stretch_sizes=' | '.join(z['size'] or ('N/A' if z['status'] == 'N/A' else 'HOLD') for z in L['edge_sizes']), fluid=L.get('fluid', ''), spec=L.get('spec', ''),
    insulation=L.get('insulation', ''), thickness_class=L.get('thickness_class', ''), service=L.get('service', ''), **{'from': lbl(L['from'])}, to=lbl(L['to']),
    inline_items_in_order=' > '.join(lbl(x) for x in L['run']), flow=L.get('flow', ''), flow_status=L.get('flow_status', ''), direction_basis=L.get('direction_basis', ''),
    status=L.get('status', ''), hold_reason=L.get('hold_reason', '')) for L in m['lines']]
S['hold_list'] = list(csv.DictReader(open('model/holds.csv')))
S['offpage_list'] = [dict(o, tag=N.get(o['item_id'], {}).get('tag', '') or o.get('destination', ''), line_id=lines_of(o['item_id']) or o.get('line_id', ''), text=N.get(o['item_id'], {}).get('attributes', {}).get('text', '')) for o in m['off_page_connectors']]
wb = openpyxl.Workbook(); wb.remove(wb.active)
for name, rows in S.items():
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with open(f'deliver/{name}.csv', 'w', newline='', encoding='utf-8-sig') as fh:
        w = csv.DictWriter(fh, cols); w.writeheader(); w.writerows(rows)
    ws = wb.create_sheet(name[:31]); ws.append(cols)
    for c in ws[1]: c.font = Font(bold=True)
    for r in rows:
        ws.append([str(r.get(c, '')) for c in cols])
        if 'HOLD' in (str(r.get('status', '')) + str(r.get('line_no_status', '')) + str(r.get('flow_status', ''))) or name == 'hold_list':
            for c in ws[ws.max_row]: c.fill = PatternFill('solid', fgColor='FFF2CC')
    ws.freeze_panes = 'A2'
    for col in ws.columns: ws.column_dimensions[col[0].column_letter].width = min(50, max(10, max(len(str(c.value or '')) for c in col) + 2))
ws = wb.create_sheet('README', 0)
for r in [('job', JOB), ('drawing', m['drawing'].get('drawing_no', '')), ('revision', m['drawing'].get('revision', '')), ('verdict', fr['verdict']),
          ('model md5', fr['md5']['model/model.json']), ('rule', 'values as drawn; HOLD = not readable or not drawn, never filled in; yellow rows carry a HOLD')]: ws.append(r)
wb.save(f'deliver/{JOB}_lists.xlsx')
cm_out = json.loads(json.dumps(m))
existing_nz = {(e.get('source') or e.get('from'), e.get('target') or e.get('to')) for e in cm_out.get('edges', []) if e.get('kind') == 'nozzle'}
eq_by_tag = {str(e.get('tag') or '').strip().upper(): e['id'] for e in eq if e.get('tag')}
for n in m['nodes']:
    if n['kind'] == 'equipment':
        continue
    a = n.get('attributes') or {}
    eq_id = a.get('parent_equipment') or a.get('equipment_id') or eq_by_tag.get(str(a.get('equipment') or '').strip().upper())
    if not eq_id and (n.get('type') == 'nozzle' or n['kind'] == 'special') and n.get('bbox_px'):
        cx = (n['bbox_px'][0] + n['bbox_px'][2]) * 0.5
        cy = (n['bbox_px'][1] + n['bbox_px'][3]) * 0.5
        for e in eq:
            eb = e.get('bbox_px')
            if eb and (eb[0] - 45 <= cx <= eb[2] + 45) and (eb[1] - 45 <= cy <= eb[3] + 45):
                eq_id = e['id']
                break
    if eq_id and (n['id'], eq_id) not in existing_nz:
        existing_nz.add((n['id'], eq_id))
        cm_out.setdefault('edges', []).append({'id': f"NZ-{n['id']}", 'kind': 'nozzle', 'source': n['id'], 'target': eq_id})
with open(f'deliver/{JOB}_connectivity_model.json', 'w', encoding='utf-8') as fh:
    json.dump(cm_out, fh, indent=2, ensure_ascii=False)
shutil.copy('model/edges.csv', f'deliver/{JOB}_connectivity_edges.csv')
import os
_jb = json.load(open('job.json')) if os.path.isfile('job.json') else {}
XML = f"dexpi/{(_jb.get('title_block') or {}).get('drawing_no') or _jb.get('drawing_no') or JOB}.xml"  # name pipes_export.py writes
if not os.path.isfile(XML) and os.path.isfile(f'dexpi/{JOB}.xml'):
    XML = f'dexpi/{JOB}.xml'
if os.path.isfile(XML):  # DEXPI is gated; absent when its export is HOLD
    shutil.copy(XML, f'deliver/{os.path.basename(XML)}')
    for f in ('dexpi_graph.html', 'dexpi_roundtrip.md'):
        if os.path.isfile(f'dexpi/graph/{f}'): shutil.copy(f'dexpi/graph/{f}', f'deliver/{f}')
        else: print(f'dexpi/graph/{f} missing (dexpi_graph.py failed?): not delivered')
else:
    print(f'DEXPI not exported ({XML} absent): deliver/ carries no DEXPI files')
# overlays
try: font = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial Bold.ttf', 30)
except Exception: font = ImageFont.load_default()
COL = dict(equipment=(0, 90, 255), instrument=(0, 160, 0), valve=(230, 120, 0), special=(160, 0, 200), reducer=(0, 150, 150), offpage=(120, 80, 0), spec_break=(200, 0, 120))
def overlay(out, numbers):
    img = Image.open(f'pages/s{SHEET}.png').convert('RGB'); d = ImageDraw.Draw(img)
    for L in m['lines']:
        if numbers and str(L.get('line_no_basis') or '').startswith('R39'): continue  # R39 dead-end stub: no number by rule
        p = [tuple(q) for q in L['path_px']]; main = L.get('thickness_class') == 'main'
        c = (255, 0, 0) if (L['line_no_status'] == 'HOLD' if numbers else L.get('status') == 'HOLD') else ((0, 0, 255) if main else (0, 150, 255))
        d.line(p, fill=c, width=12 if main else 6, joint='curve')
        if numbers:
            segs = L.get('segments') or []
            if segs and (len(segs) > 1 or segs[0]['line_no'] != L['line_no']):  # one label per stretch, at its middle: the number changes at a class/size/insulation break
                for g in segs:
                    a_, b_ = N[g['from']]['xy_px'], N[g['to']]['xy_px']
                    d.text(((a_[0] + b_[0]) // 2 + 10, (a_[1] + b_[1]) // 2 + 10), f"{L['line_id'][4:]} {g['line_no']}", fill=c, font=font)
                continue
            x, y = p[len(p) // 2]; d.text((x + 10, y + 10), f"{L['line_id'][4:]} {L['line_no'] or ('UNNUMBERED' if L.get('line_no_status') == 'UNNUMBERED' or L.get('bypass') or L.get('stub') else 'LINE No. HOLD')}", fill=c, font=font)
    if not numbers:
        for s in m['edges']:
            if s['kind'] == 'signal':
                p = [tuple(q) for q in s['path_px']]
                for a, b in zip(p, p[1:]):  # dashed
                    n_ = max(1, int(((b[0]-a[0])**2 + (b[1]-a[1])**2) ** .5 // 40))
                    for k in range(0, n_, 2): d.line([(a[0]+(b[0]-a[0])*k/n_, a[1]+(b[1]-a[1])*k/n_), (a[0]+(b[0]-a[0])*(k+1)/n_, a[1]+(b[1]-a[1])*(k+1)/n_)], fill=(0, 170, 90), width=5)
        for n in m['nodes']:
            if n['kind'] == 'junction':
                x, y = n['attributes']['point_px']; d.ellipse([x-16, y-16, x+16, y+16], outline=(255, 0, 255), width=5); continue
            c = (255, 0, 0) if n['status'] == 'HOLD' else COL.get(n['kind'], (0, 0, 0)); w = 8 if n['status'] == 'HOLD' else 4
            if n.get('outline_px'): d.line([tuple(q) for q in n['outline_px']] + [tuple(n['outline_px'][0])], fill=c, width=w)
            else: d.rectangle(n['bbox_px'], outline=c, width=w)
            d.text((n['bbox_px'][0], max(0, n['bbox_px'][1] - 34)), n['id'][5:] + (' HOLD' if n['status'] == 'HOLD' else ''), fill=c, font=font)
    leg = ([('pipe main', (0, 0, 255)), ('pipe aux', (0, 150, 255)), ('line No. HOLD', (255, 0, 0))] if numbers else
           list(COL.items()) + [('signal', (0, 170, 90)), ('tee', (255, 0, 255)), ('HOLD', (255, 0, 0)), ('pipe main', (0, 0, 255)), ('pipe aux', (0, 150, 255))])
    d.rectangle([60, 60, 760, 90 + 45 * len(leg)], fill=(255, 255, 255), outline=(0, 0, 0), width=3)
    for k, (t, c) in enumerate(leg): d.rectangle([80, 80 + 45*k, 120, 110 + 45*k], outline=c, width=6); d.text((140, 78 + 45*k), t, fill=c, font=font)
    img.save(out + '.png', optimize=True); img.resize((img.width // 4, img.height // 4), Image.LANCZOS).save(out + '_preview.png')
overlay(f'deliver/overlay_s{SHEET}', False); overlay(f'deliver/lineno_overlay_s{SHEET}', True)
# guard: no normalized fraction outside the raw attributes JSON column (values must be as drawn)
import re
FR = re.compile(r'(?<![\d/])(\d-)?\d/\d+"')
# a slash fraction is legitimate where the sheet itself prints it that way: whitelist fractions read verbatim in line-number labels
# ponytail: sheet-wide whitelist; once a label prints 3/4" a normalized 3/4" elsewhere on the same sheet also passes. Per-field provenance if that matters.
PRINTED = {f.group(0) for i in json.load(open('symbols/items.json')) if i.get('category') == 'line_label' for f in FR.finditer(i.get('tag') or '')}
hits = [(k, r.get('id', r.get('line_id', r.get('ref'))), c, v) for k, rows in S.items() for r in rows for c, v in r.items()
        if c not in ('attributes', 'reason', 'hold_reason', 'line_no_basis', 'direction_basis', 'basis')
        and any(f.group(0) not in PRINTED for f in FR.finditer(str(v)))]
if hits: sys.exit(f'normalized fractions in deliverables: {hits[:10]}')
print({k: len(v) for k, v in S.items()})
