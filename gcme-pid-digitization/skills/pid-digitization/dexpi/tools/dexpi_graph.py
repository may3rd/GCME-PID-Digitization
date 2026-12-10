"""DEXPI 2.0 Plant XML -> connectivity graph (networkx node-link JSON) + one offline HTML viewer,
with an optional round-trip compare against the digitization model.json.
  dexpi_graph.py <dexpi.xml> <outdir> [--compare model.json]    (exit 1 on undocumented mismatch)
  dexpi_graph.py --selftest <dexpi.xml> <model.json>
Positions: DEXPI Plant XML carries no geometry, so x/y come from the model (via PersistentIdentifier) when
--compare is given; nodes without one are placed beside their owner or in a fallback grid.
Documented notes-only items = <xml dir>/unmapped.json ([id, class, reason] rows) if present. Not official DEXPI tooling."""
import sys, json, csv, pathlib
import networkx as nx
from lxml import etree

STRUCT = {'Core/EngineeringModel', 'Plant/PlantModel', 'Plant/Diagram.PlantMetaData', 'Core/Note', 'Core/PersistentIdentifier',
          'Plant/Piping.PipingNetworkSystem', 'Plant/Piping.PipingNetworkSegment'}
EDGEREF = {'Source', 'Target', 'SourceNode', 'TargetNode', 'SourceItem', 'TargetItem'}
OFF = {'N': (0, -1), 'S': (0, 1), 'E': (1, 0), 'W': (-1, 0)}


def refs(o): return {r.get('property'): [x.lstrip('#') for x in r.get('objects', '').split()] for r in o.findall('References')}


def data(o, p):
    e = o.find(f"Data[@property='{p}']")
    if e is None: return None
    s = e.find('String')
    return s.text if s is not None else e.find('DataReference').get('data') if e.find('DataReference') is not None else ''


def mids(o):  # model ids from PersistentIdentifiers; free text values (exporter-created items) are not ids
    v = [data(p, 'Value') for p in o.findall("Components[@property='PersistentIdentifiers']/Object") if (data(p, 'Context') or '').endswith('model.json')]
    return [x for x in v if x and ' ' not in x]


def tag(o):
    g = lambda k: data(o, k) or ''
    pif = g('ProcessInstrumentationFunctionCategory') + g('ProcessInstrumentationFunctions')
    n = g('ProcessInstrumentationFunctionNumber')
    return g('TagName') or (pif + '-' * bool(n) + n + g('ProcessInstrumentationFunctionModifier') if pif else '') or g('PositionNumber') or g('SubTagName')


def parse(path):
    root = etree.parse(str(path)).getroot()
    notes = {o.get('id'): ((data(o, 'NoteClassification') or ''), o.findtext(".//Data[@property='Value']/String") or '')
             for o in root.iter('Object') if o.get('type') == 'Core/Note'}

    def hold(o):
        w = [notes[n][1] for n in refs(o).get('ReferencedNotes', []) if n in notes and 'HOLD' in notes[n][0]]
        return ((data(o, 'OnHold') or '').split('.')[-1] == 'OnHold') or bool(w), '; '.join(w)

    G = nx.MultiDiGraph()
    G.graph['hold_rows'] = sum(any((data(p, 'Context') or '').endswith('holds.csv') for p in o.findall(".//Object[@type='Core/PersistentIdentifier']"))
                               for o in root.iter('Object') if o.get('type') == 'Core/Note')
    edges = []
    for o in root.iter('Object'):
        t = o.get('type')
        if t in STRUCT or not t: continue
        if refs(o).keys() & EDGEREF: edges.append(o); continue
        h, why = hold(o)
        G.add_node(o.get('id'), cls=t.split('/', 1)[1], tag=tag(o), model_ids=mids(o), hold=h, hold_reason=why)
        p = o.getparent().getparent()
        if p.get('id') in G: G.add_edge(p.get('id'), o.get('id'), key='own:' + o.get('id'), kind='ownership',
                                        level='port' if t.endswith('PipingNode') else 'part')
    for o in edges:
        r, eid = refs(o), o.get('id')
        pick = lambda *ks: next((r[k][0] for k in ks if r.get(k)), None)
        s, t = pick('SourceNode', 'Source', 'SourceItem'), pick('TargetNode', 'Target', 'TargetItem')
        if not (s or t): continue
        h, why = hold(o)
        seg = o.getparent().getparent()
        sh, swhy = hold(seg) if seg is not None and seg.get('type', '').endswith('PipingNetworkSegment') else (False, '')
        for end in (s, t):  # open pipe end: synthetic node so the edge keeps both endpoints
            if end is None:
                G.add_node('OPEN_' + eid, cls='OpenEnd', tag='', model_ids=[], hold=False, hold_reason='', synthetic=True, anchor=s or t)
        s, t = s or 'OPEN_' + eid, t or 'OPEN_' + eid
        G.add_edge(s, t, key=eid, kind='signal' if 'Source' in r else 'pipe', id=eid, model_id=(mids(o) or [''])[0],
                   hold=h or sh, hold_reason='; '.join(x for x in (why, swhy) if x), open='OPEN_' + eid in (s, t),
                   seg=data(seg, 'SegmentNumber') or '', seg_id=(mids(seg) or [''])[0] if seg is not None else '',
                   line=next((data(a, 'LineNumber') for a in o.iterancestors() if a.tag == 'Object' and data(a, 'LineNumber')), '') or '')
    return G


def collapse(G):  # drop PipingNodes: pipes join their owning components
    own = {v: u for u, v, d in G.edges(data=True) if d.get('level') == 'port'}
    H = nx.MultiDiGraph()
    H.add_nodes_from((n, d) for n, d in G.nodes(data=True) if d['cls'] != 'Piping.PipingNode')
    for u, v, k, d in G.edges(keys=True, data=True):
        if d.get('level') != 'port': H.add_edge(own.get(u, u), own.get(v, v), key=k, **d)
    return H


def layout(G, model):
    pos = {n['id']: (n['x'] + n.get('w', 0) / 2, n['y'] + n.get('h', 0) / 2) if 'x' in n else tuple(n['xy_px'])
           for n in (model or {}).get('nodes', []) if 'x' in n or 'xy_px' in n}
    own = {v: u for u, v, d in G.edges(data=True) if d['kind'] == 'ownership'}

    def at(n):
        d = G.nodes[n]
        p = next((pos[m] for m in d['model_ids'] if m in pos), None)
        a = own.get(n) or d.get('anchor')
        if p is None and a and a != n:
            x, y = at(a) or (None, None)
            if x is not None:
                dx, dy = OFF.get(n.split('_')[-1], (1, 1))
                p = (x + 22 * dx, y + 22 * dy)
        return p
    out = {n: at(n) for n in G}
    miss = [n for n, p in out.items() if p is None]
    y0 = max([p[1] for p in out.values() if p] or [0]) + 150
    for i, n in enumerate(miss): out[n] = (60 * (i % 25), y0 + 60 * (i // 25))
    for n, (x, y) in out.items(): G.nodes[n].update(x=round(x), y=round(y), placed=n not in miss)
    return len(miss)


def compare(G, C, model, notes_only, hold_lines, hold_csv_rows):
    nodes = {n['id']: n for n in model['nodes']}
    obj = {m: n for n, d in G.nodes(data=True) for m in d['model_ids']}
    par = {v: u for u, v, d in G.edges(data=True) if d['kind'] == 'ownership'}
    ep = lambda n: G.nodes[n]['model_ids'] or (ep(par[n]) if n in par else [])
    R = {k: [] for k in 'matched notes_only_end notes_only merged missing extra synth direction endpoint hold_lost hold_added'.split()}
    dx = {d['model_id']: (u, v, d) for u, v, d in C.edges(data=True) if d['kind'] != 'ownership' and d['model_id']}
    pairs = {frozenset((a, b)) for u, v, d in C.edges(data=True) if d['kind'] == 'ownership' for a in ep(u) for b in ep(v)}
    mpairs = set()
    spairs = {frozenset((e['a'], e['b'])) for e in model['edges'] if e['type'] == 'signal'}  # PIF owns SignalOffPageConnector: its only DEXPI container
    isopen = lambda n: C.nodes[n]['cls'] == 'OpenEnd'

    def eq(m, n):  # model endpoint m vs DEXPI node n -> None no, 'ok', 'doc'
        if isopen(n): return 'ok' if nodes.get(m, {}).get('category') == 'dead_end' else 'doc' if m in notes_only else None
        return 'ok' if m in ep(n) else None
    for e in model['edges']:
        i, a, b = e['id'], e['a'], e['b']
        s, t = e.get('source', a), e.get('target', b)
        if i in dx:
            u, v, d = dx[i]
            f, r = (eq(s, u), eq(t, v)), (eq(s, v), eq(t, u))
            if None not in f: R['notes_only_end' if 'doc' in f else 'matched'].append(i)
            elif None not in r: R['direction'].append(f"{i}: model {s}->{t}, DEXPI {u}->{v}")
            else: R['endpoint'].append(f"{i}: model {s}->{t}, DEXPI {[ep(u), v if isopen(v) else ep(v)]}")
            if bool(d['hold']) != (e.get('line') in hold_lines) and e['type'] == 'pipe':
                R['hold_lost' if e.get('line') in hold_lines else 'hold_added'].append(f"edge {i} (line {e.get('line')})")
            continue
        if e['type'] != 'pipe' and e['type'] != 'signal': mpairs.add(frozenset((a, b)))
        if e['type'] in ('nozzle_of', 'association') and frozenset((a, b)) in pairs: R['matched'].append(i)
        elif i in notes_only: R['notes_only'].append(i)
        elif obj.get(a) and obj.get(a) == obj.get(b): R['merged'].append(f"{i}: {a}+{b} -> {obj[a]}")
        elif a in notes_only or b in notes_only: R['notes_only_end'].append(i)
        else: R['missing'].append(f"{i} ({e['type']}) {a}->{b}")
    mid = {e['id'] for e in model['edges']}
    for k, (u, v, d) in dx.items():
        if k not in mid: R['extra'].append(f"{k} ({d['kind']}) {u}->{v}")
    for u, v, d in C.edges(data=True):
        if d['kind'] != 'ownership': continue
        if not C.nodes[v]['model_ids']: R['synth'].append(f"ownership {u}->{v}")
        elif not any(frozenset((x, y)) in mpairs or C.nodes[v]['cls'].endswith('SignalOffPageConnector') and frozenset((x, y)) in spairs
                     for x in ep(u) for y in ep(v)): R['extra'].append(f"ownership {u}->{v}")
    mh = {n['id'] for n in model['nodes'] if n.get('status') == 'HOLD'}
    for m, n in obj.items():
        if m in nodes and G.nodes[n]['hold'] != (m in mh): R['hold_lost' if m in mh else 'hold_added'].append(f"node {m}")
    if G.graph['hold_rows'] != hold_csv_rows: R['hold_lost'].append(f"holds.csv rows {hold_csv_rows} vs HOLD notes {G.graph['hold_rows']}")
    pm = sum(e['type'] == 'pipe' for e in model['edges'])
    pd = sum(d['kind'] == 'pipe' for _, _, d in C.edges(data=True))
    return R, pm, pd, sum(1 for n in nodes if n not in obj)


GROUPS = [('matched', 'Matched (id/endpoints/direction, or ownership pair)'), ('notes_only', 'Documented notes-only (edge id in unmapped.json)'),
          ('notes_only_end', 'Documented notes-only (an endpoint is notes-only / pipe ends open at one)'),
          ('merged', 'Both endpoints merged into one DEXPI object (PersistentIdentifier lists both ids)'),
          ('synth', 'DEXPI-only ownership to exporter-created nozzles (documented in PersistentIdentifier text)'),
          ('missing', 'UNDOCUMENTED: model edges missing in DEXPI'), ('extra', 'UNDOCUMENTED: DEXPI edges not in model'),
          ('direction', 'UNDOCUMENTED: direction mismatches'), ('endpoint', 'UNDOCUMENTED: endpoint mismatches'),
          ('hold_lost', 'UNDOCUMENTED: HOLD flags lost'), ('hold_added', 'UNDOCUMENTED: HOLD flags added')]


def report(R, pm, pd, nomap, xml, model_path):
    L = [f"# DEXPI round-trip: {xml.name} vs {model_path.name}", '',
         f"Pipe edges: model {pm}, DEXPI {pd} ({'reconciled' if pm == pd else 'DIFFER'}). Model nodes with no DEXPI object (annotations, notes-only): {nomap}.", '',
         '| result | n |', '|---|---|'] + [f"| {t} | {len(R[k])} |" for k, t in GROUPS]
    for k, t in GROUPS:
        if R[k] and k != 'matched': L += ['', f"## {t} ({len(R[k])})"] + [f"- {x}" for x in R[k]]
    bad = sum(len(R[k]) for k in ('missing', 'extra', 'direction', 'endpoint', 'hold_lost', 'hold_added'))
    return '\n'.join(L + ['', f"Undocumented mismatches: {bad} -> {'FAIL' if bad else 'PASS'}"]), bad


HTML = r"""<!doctype html><html><head><meta charset="utf-8"><title>DEXPI connectivity graph</title><style>
body{margin:0;font:13px system-ui,sans-serif;display:flex;height:100vh;color:#222}#side{width:270px;padding:8px;overflow:auto;border-right:1px solid #ccc;box-sizing:border-box}
#v{flex:1;background:#fafafa;cursor:grab}h4{margin:8px 0 4px}.sw{display:inline-block;width:11px;height:11px;margin-right:5px;border-radius:50%}
.lg{cursor:pointer;margin:1px 0;word-break:break-all}.off{opacity:.3}td{padding:1px 4px;vertical-align:top;word-break:break-all}input[type=text]{width:100%;box-sizing:border-box}
text{pointer-events:none;display:none}.z text,text.e{display:block}</style></head><body><div id="side">
<b>DEXPI connectivity graph</b><br><input type="text" id="q" placeholder="search tag / model id (Enter = go to)">
<label><input type="checkbox" id="c" checked> collapse PipingNodes</label><div id="n"></div>
<h4>Edges</h4><div><span class="sw" style="background:#2a6fdb"></span>pipe<br><span class="sw" style="background:#e08a00"></span>signal<br><span class="sw" style="background:#999"></span>ownership<br><span class="sw" style="background:#d62728"></span>HOLD node</div>
<h4>Classes (click to hide)</h4><div id="lg"></div><h4>Selected</h4><table id="i"></table></div>
<svg id="v"><g id="g"></g></svg><script id="d" type="application/json">__D__</script><script>
const D=JSON.parse(document.getElementById('d').textContent),$=id=>document.getElementById(id),NS='http://www.w3.org/2000/svg',svg=$('v'),g=$('g');
const EC={pipe:'#2a6fdb',signal:'#e08a00',ownership:'#999'},cls=[...new Set(D.full.nodes.map(n=>n.cls))].sort(),col=c=>`hsl(${40+cls.indexOf(c)*53%240},60%,48%)`;
let T={k:1,x:0,y:0},k0=1,hid=new Set(),sel=null;const mk=(t,a,p)=>{const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);p&&p.appendChild(e);return e};
const info=o=>{$('i').innerHTML=Object.entries(o).filter(([k,v])=>v!==''&&v!==null&&!['x','y','source','target'].includes(k)).map(([k,v])=>`<tr><td><b>${k}</b></td><td>${Array.isArray(v)?v.join(', '):String(v)}</td></tr>`).join('')};
const ap=()=>{g.setAttribute('transform',`translate(${T.x} ${T.y}) scale(${T.k})`);svg.classList.toggle('z',T.k/k0>2.2)};
function draw(){const V=$('c').checked?D.collapsed:D.full,P={};g.innerHTML='';V.nodes.forEach(n=>P[n.id]=n);
 $('n').textContent=`${V.nodes.length} nodes, ${V.edges.length} edges (${['pipe','signal','ownership'].map(k=>V.edges.filter(e=>e.kind==k).length+' '+k).join(', ')})`;
 V.edges.forEach(e=>{const a=P[e.source],b=P[e.target];if(!a||!b||hid.has(a.cls)||hid.has(b.cls))return;
  const l=mk('line',{x1:a.x,y1:a.y,x2:b.x,y2:b.y,stroke:EC[e.kind],'stroke-width':e.kind=='ownership'?1:2,'stroke-dasharray':e.kind=='signal'?'6 4':'','vector-effect':'non-scaling-stroke',opacity:e.kind=='ownership'?.6:.85},g);l.style.cursor='pointer';l.onclick=ev=>{ev.stopPropagation();info(e)}});
 V.nodes.forEach(n=>{if(hid.has(n.cls))return;const r=/Column|Pump|Mixer/.test(n.cls)?10:n.cls=='Piping.PipingNode'?2.5:6,RS=1/k0,
  c=mk('circle',{cx:n.x,cy:n.y,r:r*RS,fill:n.hold?'#d62728':col(n.cls),stroke:n.hold?col(n.cls):'#fff','stroke-width':2,'vector-effect':'non-scaling-stroke'},g);c.style.cursor='pointer';c.id='n_'+n.id;
  c.onclick=ev=>{ev.stopPropagation();info(n)};const t=mk('text',{x:n.x+(r+2)*RS,y:n.y-r*RS,'font-size':8*RS},g);t.textContent=n.tag||n.model_ids[0]||'';if(r==10)t.setAttribute('class','e')});
 find()}
function find(){const q=$('q').value.toLowerCase(),m=[];D.cur=m;[...g.querySelectorAll('circle')].forEach(c=>{const n=(($('c').checked?D.collapsed:D.full).nodes.find(x=>'n_'+x.id==c.id)),
  hit=q&&(n.tag+' '+n.model_ids.join(' ')+' '+n.id).toLowerCase().includes(q);if(hit)m.push(n);c.setAttribute('opacity',!q||hit?1:.15);c.setAttribute('stroke',hit?'#000':n.hold?col(n.cls):'#fff')})}
function fit(){const N=D.full.nodes,xs=N.map(n=>n.x),ys=N.map(n=>n.y),x0=Math.min(...xs)-40,y0=Math.min(...ys)-40,w=Math.max(...xs)-x0+40,h=Math.max(...ys)-y0+40,
 W=svg.clientWidth,H=svg.clientHeight;k0=T.k=Math.min(W/w,H/h);T.x=-x0*T.k;T.y=-y0*T.k;ap()}
svg.onwheel=e=>{e.preventDefault();const f=e.deltaY<0?1.2:1/1.2,r=svg.getBoundingClientRect(),px=e.clientX-r.left,py=e.clientY-r.top;
 T.x=px-(px-T.x)*f;T.y=py-(py-T.y)*f;T.k*=f;ap()};
let dr=null;svg.onmousedown=e=>dr=[e.clientX-T.x,e.clientY-T.y];window.onmouseup=()=>dr=null;window.onmousemove=e=>{if(dr){T.x=e.clientX-dr[0];T.y=e.clientY-dr[1];ap()}};
$('q').oninput=find;$('q').onkeydown=e=>{if(e.key=='Enter'&&D.cur[0]){T.k=Math.max(T.k,k0*3);T.x=svg.clientWidth/2-D.cur[0].x*T.k;T.y=svg.clientHeight/2-D.cur[0].y*T.k;ap();info(D.cur[0])}};$('c').onchange=draw;
$('lg').innerHTML=cls.map(c=>`<div class="lg" data-c="${c}"><span class="sw" style="background:${col(c)}"></span>${c} (${D.full.nodes.filter(n=>n.cls==c).length})</div>`).join('');
document.querySelectorAll('.lg').forEach(d=>d.onclick=()=>{const c=d.dataset.c;hid.has(c)?hid.delete(c):hid.add(c);d.classList.toggle('off');draw()});
fit();draw();</script></body></html>"""


def build(xml, out, model_path=None):
    xml, out = pathlib.Path(xml), pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    G = parse(xml)
    model = json.load(open(model_path)) if model_path else None
    nfb = layout(G, model)
    C = collapse(G)
    nl = lambda g: nx.node_link_data(g, edges='edges')
    D = {'full': nl(G), 'collapsed': nl(C)}
    (out / 'dexpi_graph.json').write_text(json.dumps({**nl(G), 'collapsed': nl(C)}, indent=1))
    (out / 'dexpi_graph.html').write_text(HTML.replace('__D__', json.dumps(D).replace('</', '<\\/')))
    cnt = lambda g: dict(nodes=g.number_of_nodes(), edges=g.number_of_edges(), **{k: sum(d['kind'] == k for *_, d in g.edges(data=True)) for k in ('pipe', 'signal', 'ownership')})
    print('full', cnt(G), '| collapsed', cnt(C), '| nodes without position (grid fallback):', nfb)
    bad = 0
    if model_path:
        mp = pathlib.Path(model_path)
        un = xml.parent / 'unmapped.json'
        notes_only = {r[0] for r in json.load(open(un))} if un.exists() else set()
        hc = mp.parent / 'holds.csv'
        rows = list(csv.DictReader(open(hc))) if hc.exists() else []
        R, pm, pd, nomap = compare(G, C, model, notes_only, {r['line'] for r in rows if r['line']}, len(rows))
        txt, bad = report(R, pm, pd, nomap, xml, mp)
        (out / 'dexpi_roundtrip.md').write_text(txt + '\n')
        print({k: len(v) for k, v in R.items()}, f'pipe model={pm} dexpi={pd}', 'undocumented:', bad)
    return G, C, bad


def demo(xml, model_path):
    import tempfile
    model = json.load(open(model_path))
    with tempfile.TemporaryDirectory() as d:
        G, C, _ = build(xml, d, model_path)
        for g in (G, C):
            assert all(u in g and v in g for u, v in g.edges()) and all('x' in a for _, a in g.nodes(data=True))
        pm = sum(e['type'] == 'pipe' for e in model['edges'])
        assert sum(x['kind'] == 'pipe' for *_, x in G.edges(data=True)) == pm == sum(x['kind'] == 'pipe' for *_, x in C.edges(data=True)), 'pipe count'
        assert not any(c['cls'] == 'Piping.PipingNode' for _, c in C.nodes(data=True))
        assert (pathlib.Path(d) / 'dexpi_graph.html').stat().st_size > 5000
    print('selfcheck OK')


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['--selftest']: demo(*a[1:3])
    elif len(a) >= 2: sys.exit(1 if build(a[0], a[1], a[a.index('--compare') + 1] if '--compare' in a else None)[2] else 0)
    else: sys.exit(__doc__)
