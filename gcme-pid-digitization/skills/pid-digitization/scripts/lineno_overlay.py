# Line-number overlay: every run labelled with its assigned line number, coloured by basis.
import json, re, csv
from PIL import Image, ImageDraw, ImageFont
c = json.load(open('lines/connections.json')); items = {i['id']: i for i in json.load(open('symbols/items.json'))['items']} if isinstance(json.load(open('symbols/items.json')), dict) else {i['id']: i for i in json.load(open('symbols/items.json'))}
base = Image.open('pages/sheet01_600dpi.png').convert('RGB')
img = Image.blend(base, Image.new('RGB', base.size, (255,255,255)), 0.55); d = ImageDraw.Draw(img)
F = lambda s: ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', s)
f, fs, fl = F(34), F(26), F(40)
COL = {'read': (0,150,0), 'inherited': (230,120,0), 'hold': (220,0,0), 'none': (90,90,90)}
def cls(x):
    m = (x.get('line_no_method') or '').lower(); a = (x.get('line_no_assigned') or '').upper()
    if a in ('N/A','NA'): return 'none'
    if m.startswith('hold') or a.startswith(('HOLD','NONE')) or not a: return 'hold'
    return 'read' if m == 'read' else 'inherited'
def label(xy, text, colr, font):
    x, y = xy; bb = d.textbbox((x, y), text, font=font)
    d.rectangle([bb[0]-6, bb[1]-4, bb[2]+6, bb[3]+4], fill=(255,255,255), outline=colr, width=3); d.text((x, y), text, fill=colr, font=font)
for i_ in items.values():
    if i_.get('outline_px'): d.line([tuple(q) for q in i_['outline_px']] + [tuple(i_['outline_px'][0])], fill=(0,90,255), width=6)
key = []
for p in c['process_lines']:
    pts = [tuple(map(int, t)) for t in re.findall(r'\((\d+),\s*(\d+)\)', p.get('path_native_px') or '')]
    k = cls(p); colr = COL[k]
    if len(pts) >= 2: d.line(pts, fill=colr, width=16 if 'main' in (p.get('line_weight') or '') else 10, joint='curve')
    segs = list(zip(pts, pts[1:])); a, b = max(segs, key=lambda s: abs(s[0][0]-s[1][0])+abs(s[0][1]-s[1][1])) if segs else (pts[0], pts[0])
    mx, my = (a[0]+b[0])//2, (a[1]+b[1])//2
    txt = f"{p['line_id']}  {p['line_no_assigned'] if k!='hold' else 'HOLD'}" + ('  [segment HOLD]' if (p.get('segment_holds') or '').strip() else '')
    label((mx+20, my+20), txt, colr, f)
    key.append([p['line_id'], 'process line', p.get('line_no_assigned'), k, p.get('line_no_basis'), p.get('segment_holds','')])
def run_box(ids):
    bs = [items[i]['bbox_px'] for i in ids if i in items and items[i].get('bbox_px')]
    return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)] if bs else None
for kind, xs, idk in (('branch', c.get('branches', []), 'branch_id'), ('vessel small-bore', c.get('unnumbered_small_bore', []), 'id')):
    for x in xs:
        k = cls(x); colr = COL[k]; ids = list(x.get('run') or [])
        if kind != 'branch': ids += [x.get('to_item')] if x.get('to_item') else []
        bx = run_box(ids)
        if bx:
            d.rectangle([bx[0]-15, bx[1]-15, bx[2]+15, bx[3]+15], outline=colr, width=8)
            seq = re.search(r'\d{2}-\d{6}', x.get('line_no_assigned') or '')
            label((bx[2]+20, bx[1]-10), f"{x[idk]} {seq.group(0) if (seq and k!='hold') else 'HOLD'}", colr, fs)
        key.append([x[idk], kind, x.get('line_no_assigned'), k, x.get('line_no_basis'), ''])
# segment HOLDs from the model: red dashed box on every item inside the HOLD part of a line
M = json.load(open('model/model.json')); NB = {n['id']: n.get('bbox_px') for n in M['nodes']}
SEG = {}
for e in M['edges']:
    if e.get('segment_status') == 'HOLD':
        s_ = SEG.setdefault(e['segment_id'], dict(cand=e.get('segment_candidate',''), ids=[]))
        for i in (e['source'], e['target']):
            if i not in s_['ids']: s_['ids'].append(i)
def dbox(b, colr, w=6, dash=30):
    x0, y0, x1, y1 = b[0]-25, b[1]-25, b[2]+25, b[3]+25
    for (xa, ya, xb, yb) in ((x0,y0,x1,y0),(x1,y0,x1,y1),(x1,y1,x0,y1),(x0,y1,x0,y0)):
        L_ = max(abs(xb-xa), abs(yb-ya)); n_ = max(1, L_//(2*dash))
        for t in range(n_+1):
            t0, t1 = 2*t*dash/L_ if L_ else 0, min(1, (2*t+1)*dash/L_) if L_ else 0
            if t0 < 1: d.line([xa+(xb-xa)*t0, ya+(yb-ya)*t0, xa+(xb-xa)*t1, ya+(yb-ya)*t1], fill=colr, width=w)
for sid, s_ in SEG.items():
    bs = [NB[i] for i in s_['ids'] if NB.get(i) and i in items and items[i].get('kind') not in ('equipment',)]
    bs = [b for b in bs if (b[2]-b[0]) < 400 and (b[3]-b[1]) < 400]
    for b in bs: dbox(b, COL['hold'])
    if bs:
        b = bs[len(bs)//2]; label((b[2]+35, b[3]+35), f"{sid} No. HOLD (cand. {s_['cand']})", COL['hold'], fs)
# r16: flow arrows (black) on lines whose flow is read from a drawn arrow; path order checked against from/to items
import csv as _csv, math
LC_ = {r['line_id']: r for r in _csv.DictReader(open('lines/lines.csv'))}
PBI = {x['line_id']: x for x in c.get('process_lines_by_item', [])}
def _c(iid):
    b = (items.get(iid) or {}).get('bbox_px') or NB.get(iid)
    if b: return ((b[0]+b[2])/2, (b[1]+b[3])/2)
    pp = (NA.get(iid) or {}).get('point_px'); return tuple(pp) if pp else None
FLOWCHK = []
NA = {n['id']: (n.get('attributes') or {}) for n in M['nodes']}
SYMB = [n.get('bbox_px') for n in M['nodes'] if n.get('bbox_px') and n.get('kind') != 'junction'] + [n.get('bbox_px') for n in M.get('notes', []) if n.get('bbox_px')]
SYMB += [[2832, 1700, 2840, 1800]]  # NOTE 1 leader + FREE DRAINING arrowhead keep-out (r17b Low 1)
ARROW_MOVED = []; ARROW_CNT = {}
def arrow(p0, p1, colr=(0,0,0), L=70, W=34):
    dx, dy = p1[0]-p0[0], p1[1]-p0[1]; n = math.hypot(dx, dy) or 1; ux, uy = dx/n, dy/n
    def _hit(cx_, cy_, r_=max(L, W) / 2 + 12):
        return any(b[0]-r_ < cx_ < b[2]+r_ and b[1]-r_ < cy_ < b[3]+r_ for b in SYMB)
    t_ok = None
    for t_ in [0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8, 0.15, 0.85]:
        if L/2 / n < t_ < 1 - L/2 / n and not _hit(p0[0]+dx*t_, p0[1]+dy*t_): t_ok = t_; break
    if t_ok is None:
        for t_ in [x/40 for x in range(4, 37)]:
            if L/2 / n < t_ < 1 - L/2 / n and not _hit(p0[0]+dx*t_, p0[1]+dy*t_, L/2 + 2): t_ok = t_; break
    if t_ok is None: ARROW_MOVED.append(('skipped', p0, p1)); return
    if t_ok != 0.5: ARROW_MOVED.append((t_ok, p0, p1))
    mx_, my_ = p0[0]+dx*t_ok, p0[1]+dy*t_ok
    tip = (mx_ + ux*L/2, my_ + uy*L/2); bx, by = tip[0]-ux*L, tip[1]-uy*L
    d.polygon([tip, (bx-uy*W, by+ux*W), (bx+uy*W, by-ux*W)], fill=colr)
for p in c['process_lines']:
    fo__ = (LC_.get(p['line_id'], {}).get('flow_oriented') or '').upper()
    if not (fo__.startswith('FORWARD') or fo__.startswith('INFERRED FORWARD')): continue
    acol = (0,90,255) if fo__.startswith('INFERRED') else (0,0,0)
    pts = [tuple(map(int, t)) for t in re.findall(r'\((\d+),\s*(\d+)\)', p.get('path_native_px') or '')]
    if len(pts) < 2: continue
    pb = PBI.get(p['line_id'], {}); fi = (pb.get('from') or {}).get('item'); ti = (pb.get('to') or {}).get('item')
    if not (fi and ti):  # fall back on the model's flow-oriented edges: upstream end = source with no incoming edge on this line
        es_ = [e for e in M['edges'] if e.get('line_id')==p['line_id'] and e.get('flow_status') in ('OK','INFERRED')]
        tg_ = {e['target'] for e in es_}; sc_ = {e['source'] for e in es_}
        fi = fi or next((e['source'] for e in es_ if e['source'] not in tg_), None); ti = ti or next((e['target'] for e in es_ if e['target'] not in sc_), None)
    cf, ct = _c(fi), _c(ti); rev = False
    if cf and ct:
        dist = lambda a_, b_: math.hypot(a_[0]-b_[0], a_[1]-b_[1])
        rev = dist(pts[0], ct) + dist(pts[-1], cf) < dist(pts[0], cf) + dist(pts[-1], ct)
    if rev: pts = pts[::-1]
    FLOWCHK.append((p['line_id'], fi, ti, 'reversed' if rev else 'as traced', 'checked' if (cf and ct) else 'unchecked'))
    _segs = sorted(zip(pts, pts[1:]), key=lambda q_: -math.hypot(q_[1][0]-q_[0][0], q_[1][1]-q_[0][1]))
    for p0, p1 in zip(pts, pts[1:]):
        if math.hypot(p1[0]-p0[0], p1[1]-p0[1]) >= 250: _n0=len(ARROW_MOVED); (p['line_id']=='L05') or arrow(p0, p1, acol); ARROW_CNT[p['line_id']]=ARROW_CNT.get(p['line_id'],0)+(0 if len(ARROW_MOVED)>_n0 and ARROW_MOVED[-1][0]=='skipped' else 1)
    if not ARROW_CNT.get(p['line_id']):  # second pass: no arrow placed yet, try shorter segments (>=100 px), longest first
        for p0, p1 in _segs:
            if math.hypot(p1[0]-p0[0], p1[1]-p0[1]) < 100: break
            _n0 = len(ARROW_MOVED); arrow(p0, p1, acol, L=56, W=28)
            if not (len(ARROW_MOVED) > _n0 and ARROW_MOVED[-1][0] == 'skipped'): ARROW_CNT[p['line_id']] = 1; break
    if p['line_id'] == 'L05':  # r17b Low 1: fixed slim triangle on the clear stretch of the riser (below PSV-bypass label, left of NOTE 1 leader)
        _ux = (pts[-1][1] < pts[0][1]) and -1 or 1; _cy = 1695
        d.polygon([(2811, _cy + _ux*20), (2799, _cy - _ux*20), (2823, _cy - _ux*20)], fill=acol); ARROW_CNT['L05'] = 1
    if False:  # third pass disabled (would touch the leader on L29): slim triangle for tight spots (r17b Low 1)
        for p0, p1 in _segs:
            if math.hypot(p1[0]-p0[0], p1[1]-p0[1]) < 100: break
            _n0 = len(ARROW_MOVED); arrow(p0, p1, acol, L=40, W=12)
            if not (len(ARROW_MOVED) > _n0 and ARROW_MOVED[-1][0] == 'skipped'): ARROW_CNT[p['line_id']] = 1; break
print('flow arrows', FLOWCHK); print('arrows moved off symbols', ARROW_MOVED); print('arrows per line', ARROW_CNT)
d.rectangle([60, 60, 2300, 680], fill=(255,255,255), outline=(0,0,0), width=4)
for n, (t, colr) in enumerate([('Line number READ from drawing', COL['read']), ('Line number INHERITED (convention, see basis)', COL['inherited']), ('Line number HOLD (not shown / ambiguous)', COL['hold']), ('Grey: no line number on drawing (e.g. sampling line, per Maetee)', COL['none']), ('Dashed red box: item inside a segment whose No. is HOLD', COL['hold']), ('Black arrow: flow direction from a drawn arrow (no arrow = flow HOLD)', (0,0,0)), ('Blue arrow: flow INFERRED from check valve / pump / PSV inlet-outlet (not drawn)', (0,90,255)), ('L29: flow INFERRED (to PSV-0201B inlet), no triangle: no clear room beside notes SR-0216/SR-0228', (0,90,255))]):
    d.rectangle([90, 95+n*70, 160, 140+n*70], fill=colr); d.text((180, 95+n*70), t, fill=colr, font=fl)
img.save('deliver/overlay_line_numbers_600dpi.png', optimize=True)
img.resize((img.width//3, img.height//3), Image.LANCZOS).save('deliver/overlay_line_numbers_preview.png')
with open('deliver/line_number_key.csv', 'w', newline='', encoding='utf-8-sig') as fh:
    seen_ = set(); key = [r for r in key if not (r[0] in seen_ or seen_.add(r[0]))]
    w = csv.writer(fh); w.writerow(['id', 'kind', 'line_no_assigned', 'basis_class', 'line_no_basis', 'segment_holds']); w.writerows(key)
from collections import Counter; print(Counter((r[1], r[3]) for r in key))
