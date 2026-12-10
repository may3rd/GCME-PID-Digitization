"""Merge symbols/items.json + lines/connections.json (0002/0003) into model/model.json, edges.csv, holds.csv."""
import json, csv, collections, hashlib, re
md5=lambda p: hashlib.md5(open(p,'rb').read()).hexdigest()
it=json.load(open('symbols/items.json')); c=json.load(open('lines/connections.json'))
byid={i['id']:i for i in it}
bytag=collections.defaultdict(list)
for i in it:
    if i.get('tag'): bytag[(i['sheet'],i['tag'])].append(i['id'])
lines={}
for p in c['process_lines']: lines[p['line_id']]=dict(p,kind='process_line')
for p in c['branches']: lines[p['branch_id']]=dict(p,line_id=p['branch_id'],kind='branch')
for p in c['unnumbered_small_bore']: lines[p['id']]=dict(p,line_id=p['id'],kind='small_bore')
for p in c['drains_vents']: lines[p['id']]=dict(p,line_id=p['id'],kind=p.get('kind','drain_vent'))
nodes=[]; notes=[]
for i in it:
    if i['category']=='note': notes.append(dict(id=i['id'],sheet=i['sheet'],text=i.get('attributes',{}).get('text',i.get('tag','')),bbox_px=i.get('bbox_px'),status=i.get('status'),hold_reason=i.get('hold_reason',''))); continue
    nodes.append(dict(id=i['id'],sheet=i['sheet'],kind=i['category'],tag=i.get('tag',''),type=i.get('type',''),attributes=i.get('attributes') or {},bbox_px=i.get('bbox_px'),**({'outline_px':i['outline_px']} if i.get('outline_px') else {}),status=i.get('status','OK'),hold_reason=i.get('hold_reason',''),confidence=i.get('confidence','')))
ids={n['id'] for n in nodes}
for tp in c.get('impulse_taps',[]): c['tees'].append(dict(tee_id=tp['tap_id'],sheet=tp['sheet'],px=tp['px'],lines=[tp['run_line']],note=f"impulse tap {tp['instrument']}: {tp['basis']}",tap_status=tp['status']))
for t in c['tees']:
    nodes.append(dict(id=t['tee_id'],sheet=t['sheet'],kind='junction',tag='',type='impulse tap' if t.get('tap_status') else 'tee',attributes=dict(point_px=t['px'],lines=t['lines'],note=t.get('note',''),location_status=t.get('tap_status','')),status='OK',hold_reason='')); ids.add(t['tee_id'])
def term(ref):
    if ref in ids: return
    lid,_,end=ref.partition(':'); L=lines.get(lid,{})
    if end=='tee':
        nodes.append(dict(id=ref,sheet=lid[:4],kind='junction',tag='',type='tee',attributes=dict(lines=[L.get('parent',''),lid],note=f"branch tee for {lid}: {L.get('from','')}"),status='OK',hold_reason='')); ids.add(ref); return
    desc=L.get(end,'') if end in('from','to') else 'tee on parent line'
    st='HOLD'
    nodes.append(dict(id=ref,sheet=lid[:4],kind='line_end',tag='',type='open end' if 'open end' in str(desc) else ('blind end' if 'BLANKOFF' in str(desc) else 'line terminal'),attributes=dict(line_id=lid,end=end,description=desc),status='OK' if ('open end' in str(desc) or 'BLANKOFF' in str(desc)) else st,hold_reason='' if ('open end' in str(desc) or 'BLANKOFF' in str(desc)) else 'line end not tied to an item id; see description'))
    ids.add(ref)
ALIAS={'0002-L01:from':'0002-SR-0001','0002-B01:from':'0002-SR-0002','0003-L05:from':'0003-SR-0001','0003-B01:from':'0003-SR-0002',
 '0003-L06:to':'0003-SB02','0003-L07:from':'0003-SB02','0003-L17:from':'0003-SB05','0003-L18:to':'0003-SB05',
 '0003-L10:to':'0003-J-L10L11','0003-L11:from':'0003-J-L10L11','0003-D03:from':'0003-J-L10L11',
 '0003-B06:to':'0003-SR-0147','0003-B07:to':'0003-SR-0145','0003-B10:to':'0003-SR-0053','0003-U02:to':'0003-SR-0104','0003-U03:to':'0003-SR-0104','0003-U04:to':'0003-SR-0105'}
ALIAS_BASIS={'0002-L01:from':'pump discharge nozzle per line from-text','0002-B01:from':'pump discharge per branch from-text','0003-L05:from':'pump discharge nozzle per line from-text','0003-B01:from':'pump discharge per branch from-text'}
for e in c['inline_edges']:
    for k in ('from','to'):
        r=e[k]; lid,_,end=r.partition(':')
        if end=='from' and str(lines.get(lid,{}).get('from','')).startswith('tee on') and f"{lid}:tee" in {x[kk] for x in c['inline_edges'] for kk in('from','to')}: ALIAS[r]=f"{lid}:tee"
for sb in c['spec_breaks']:
    if sb['id'] in ('0003-SB02','0003-SB05'):
        nodes.append(dict(id=sb['id'],sheet=sb['sheet'],kind='spec_break',tag='',type='piping spec break',attributes=dict(point_text=sb['tick_point_px'],specs=sb.get('specs_as_read','')),status=sb.get('status','OK'),hold_reason='')); ids.add(sb['id'])
nodes.append(dict(id='0003-J-L10L11',sheet='0003',kind='junction',tag='',type='elbow/tee',attributes=dict(point_px=[5009,3012],lines=['0003-L10','0003-L11','0003-D03'],note='L10 elbow up into L11 with drain D03 tee'),status='OK',hold_reason='')); ids.add('0003-J-L10L11')
for e in c['inline_edges']:
    e['from']=ALIAS.get(e['from'],e['from']); e['to']=ALIAS.get(e['to'],e['to'])
asg={a['item_id']:a for a in c['item_assignments']}
ALIAS_INV={v:k for k,v in ALIAS.items()}
import re, math
def pts(L): return [tuple(map(int,m)) for m in re.findall(r'\((\d+),\s*(\d+)\)', str(L.get('path_native_px','')))]
def proj(poly,q):
    best=(1e18,0); acc=0
    for (x1,y1),(x2,y2) in zip(poly,poly[1:]):
        dx,dy=x2-x1,y2-y1; L2=dx*dx+dy*dy or 1; t=max(0,min(1,((q[0]-x1)*dx+(q[1]-y1)*dy)/L2))
        d=math.hypot(q[0]-x1-t*dx,q[1]-y1-t*dy)
        if d<best[0]: best=(d,acc+t*math.sqrt(L2))
        acc+=math.sqrt(L2)
    return best[1],best[0]
teepx={t['tee_id']:t['px'] for t in c['tees']}
def pos(ref,lid,poly):
    if ref in teepx: return proj(poly,teepx[ref])[0]
    if ref==f"{lid}:from" or ALIAS.get(f"{lid}:from")==ref: return 0
    if ref==f"{lid}:to" or ALIAS.get(f"{lid}:to")==ref: return 1e9
    a=asg.get(ref)
    if a and a.get('assigned_to')==lid and a.get('arc_px') is not None: return a['arc_px']
    b=byid.get(ref,{}).get('bbox_px')
    if b: return proj(poly,((b[0]+b[2])/2,(b[1]+b[3])/2))[0]
    return None
splice_log=[]
on=collections.defaultdict(set)
for e in c['inline_edges']:
    for k in('from','to'): on[e[k]].add(e['line_id'])
for t in c['tees']:
    for lid in t['lines']:
        if lid in on[t['tee_id']]: continue
        poly=pts(lines.get(lid,{})); 
        if not poly: splice_log.append((t['tee_id'],lid,'no path')); continue
        a,d=proj(poly,t['px'])
        if d>15: splice_log.append((t['tee_id'],lid,f'tee {d:.0f}px off path')); continue
        done=False
        for e in [e for e in c['inline_edges'] if e['line_id']==lid]:
            p1,p2=pos(e['from'],lid,poly),pos(e['to'],lid,poly)
            if p1 is None or p2 is None: continue
            if min(p1,p2)<=a<=max(p1,p2):
                i=c['inline_edges'].index(e); e2=dict(e,**{'from':t['tee_id']}); e['to']=t['tee_id']
                c['inline_edges'].insert(i+1,e2); done=True; splice_log.append((t['tee_id'],lid,f'spliced at arc {a:.0f}')); break
        if not done: splice_log.append((t['tee_id'],lid,'no bracketing edge'))
open('model/junction_splices.log','w').write('\n'.join(map(str,splice_log))+'\n')

edges=[]
for k,e in enumerate(c['inline_edges']):
    for r in (e['from'],e['to']): term(r)
    L=lines.get(e['line_id'],{})
    ln=L.get('line_no') or L.get('line_no_assigned') or 'HOLD'
    edges.append(dict(id=f"E{k+1:03d}",sheet=e['sheet'],source=e['from'],target=e['to'],kind='pipe',line_id=e['line_id'],line_no=ln,line_kind=L.get('kind',''),size=L.get('size',''),spec=L.get('spec',''),flow=e['flow'],flow_status=L.get('flow_status') or ('INFERRED' if str(L.get('flow','')).startswith('INFERRED') else ('HOLD' if L.get('flow') else '')),flow_basis=L.get('flow_basis') or (L.get('flow','') if str(L.get('flow','')).startswith('INFERRED') else ''),line_weight=L.get('line_weight','')))
for i in it:
    if i.get('body_id'): edges.append(dict(id=f"TB-{i['id']}",sheet=i['sheet'],source=i['id'],target=i['body_id'],kind='tag_to_body',line_id='',line_no='',flow=''))
sig_hold=[]
for s in c['signals']:
    def res(x):
        if x in ids: return x
        cand=bytag.get((s['sheet'],x.split(' ')[0]),[])
        return cand[0] if len(cand)==1 else None
    a=s.get('from_id') if s.get('from_id') in ids else res(s['from']); b=s.get('to_id') if s.get('to_id') in ids else res(s['to'])
    edges.append(dict(id=s['id'],sheet=s['sheet'],source=a or f"{s['id']}:from",target=b or f"{s['id']}:to",kind='signal',line_id=s['id'],line_no='',signal_type=s['type'],from_text=s['from'],to_text=s['to'],flow='from->to'))
    for r,x,w in ((a,s['from'],'from'),(b,s['to'],'to')):
        if not r and f"{s['id']}:{w}" not in ids:
            nodes.append(dict(id=f"{s['id']}:{w}",sheet=s['sheet'],kind='signal_end',tag='',type='signal terminal',attributes=dict(text=x),status='OK',hold_reason='')); ids.add(f"{s['id']}:{w}")
eqid={(i['sheet'],i['tag']):i['id'] for i in it if i['category']=='equipment'}
for i in it:
    if i['category']=='nozzle':
        eq=(i.get('attributes') or {}).get('equipment','')
        if (i['sheet'],eq) in eqid: edges.append(dict(id=f"NZ-{i['id']}",sheet=i['sheet'],source=i['id'],target=eqid[(i['sheet'],eq)],kind='nozzle',line_id='',line_no='',flow=''))
for m in c['mechanical_couplings']:
    edges.append(dict(id=f"MC-{m['pump']}",sheet=m['sheet'],source=m['pump'],target=m['motor'],kind='mechanical',line_id='',line_no='',flow=''))
_tb={(e['source'],e['target']) for e in edges if e['kind']=='tag_to_body'}
_bodycat=('valve','equipment','special_item','special')
for (sh,tg),idl in bytag.items():
    bub=[x for x in idl if byid[x]['category']=='instrument']; bod=[x for x in idl if byid[x]['category'] in _bodycat]
    if len(bub)==1 and len(bod)==1 and (bub[0],bod[0]) not in _tb:
        edges.append(dict(id=f"TB-{bub[0]}",sheet=sh,source=bub[0],target=bod[0],kind='tag_to_body',line_id='',line_no='',flow='',basis='same tag on sheet'))
for i in it:
    t=i.get('link_target_id') or i.get('annotates')
    if t and t!='HOLD' and t in ids: edges.append(dict(id=f"AN-{i['id']}",sheet=i['sheet'],source=i['id'],target=t,kind='annotates',line_id='',line_no='',flow='',basis=i.get('link_basis','')))
_ln=len(edges); loops=[e['id'] for e in edges if e['source']==e['target']]; edges=[e for e in edges if e['source']!=e['target']]
open('model/self_loops_dropped.log','w').write('\n'.join(loops)+'\n')
for e in edges:
    if e['kind']=='pipe' and len(set(re.findall(r'(\d+(?:½|¼|¾)?|½|¼|¾)"',str(e.get('size','')))))>1: _sz=str(e['size']); e['size_note']=f"line carries reducer {_sz}; side of reducer not split per edge"; _m=re.match(r'^\s*([0-9½¼¾]+")\s*\(',_sz); e['size']=_m.group(1) if _m else ''
bad=[e for e in edges if e['source'] not in ids or e['target'] not in ids]
assert not bad, bad[:3]
holds=[dict(id=h['id'],sheet=h['sheet'],location=h['location'],reason=h['reason'],source='lines') for h in c['holds']]
if not any('002007' in h['id'] or '002007' in h['reason'] for h in holds): holds.append(dict(id='0003-H-002007-SIZE',sheet='0003',location='0003-OPC01 / 0002A L15 (25-002007)',reason='HOLD: size mismatch at off-page connector, 0003 shows 3" (before 3"x4" reducer), 0002A shows 4" - not resolved',source='merge'))
for n in nodes:
    if n['status']=='HOLD' and n['kind'] not in('line_end','signal_end'):
        b=n.get('bbox_px'); holds.append(dict(id=n['id'],sheet=n['sheet'],location=str(b),reason=f"{n['tag'] or n['type']}: {n['hold_reason']}",source='symbols'))
    for p in n['attributes'].get('ports',[]) if isinstance(n['attributes'],dict) else []:
        if p.get('status')=='HOLD': holds.append(dict(id=f"{n['id']}/{p['port']}",sheet=n['sheet'],location=str(p.get('px')),reason=f"{n['tag']} port {p['port']}: {p.get('hold_reason','')}",source='symbols'))
for L in lines.values():
    if str(L.get('status','')).upper()=='HOLD' and not any(h['id']==L['line_id'] or L['line_id'] in h['location'] for h in holds):
        holds.append(dict(id=L['line_id'],sheet=L['line_id'][:4],location=L['line_id'],reason=L.get('hold_reason','line status HOLD'),source='lines'))
_deg=collections.Counter(x for e in edges for x in (e['source'],e['target']))
for n in nodes:
    if _deg[n['id']]==0 and n['kind'] not in('note','line_end','signal_end') and n['status']!='HOLD':
        holds.append(dict(id=n['id'],sheet=n['sheet'],location=str(n.get('bbox_px')),reason=f"{n['tag'] or n['type']}: no connecting line traced; annotation/tag only",source='merge'))
_seen=set(); _h=[]
for h in holds:
    k=(h['id'],h['reason'])
    if k not in _seen: _seen.add(k); _h.append(h)
holds=_h
_g={}
for h in holds:
    if h['id'] in _g:
        g=_g[h['id']]
        if h['reason'] not in g['reason']: g['reason']+=' ; '+h['reason']
        if h['source'] not in g['source']: g['source']+='+'+h['source']
    else: _g[h['id']]=dict(h)
holds=list(_g.values())
_mh={h['id'] for h in holds if h['source']=='merge'}
for n in nodes:
    if n['id'] in _mh: n['status']='HOLD'; n['hold_reason']=n['hold_reason'] or 'no connecting line traced; annotation/tag only'
model=dict(job='14780-8120-25-25-0002_0003',sheets=['14780-8120-25-25-0002 Z1','14780-8120-25-25-0003 Z1'],
  inputs={'symbols/items.json':md5('symbols/items.json'),'lines/lines.csv':md5('lines/lines.csv'),'lines/connections.json':md5('lines/connections.json')},
  legend=c['legend'],nodes=nodes,edges=edges,lines=list(lines.values()),off_page_connectors=c['off_page_connectors'],connector_matches=c['connector_matches'],
  alias=ALIAS,signal_connectors=c['signal_connectors'],spec_breaks=c['spec_breaks'],off_pipe_items=c['off_pipe_items'],notes=notes,holds=holds)
json.dump(model,open('model/model.json','w'),indent=1,ensure_ascii=False)
with open('model/edges.csv','w',newline='') as f:
    w=csv.writer(f); w.writerow(['source','target','id','kind','sheet','line_id','line_no','flow'])
    for e in edges: w.writerow([e['source'],e['target'],e['id'],e['kind'],e['sheet'],e['line_id'],e['line_no'],e['flow']])
with open('model/holds.csv','w',newline='') as f:
    w=csv.DictWriter(f,['id','sheet','location','reason','source']); w.writeheader(); w.writerows(holds)
C=collections.Counter
print('nodes',len(nodes),C(n['kind'] for n in nodes)); print('edges',len(edges),C(e['kind'] for e in edges)); print('holds',len(holds),C(h['source'] for h in holds))
print('by sheet', C((n['sheet'],n['kind']) for n in nodes if n['kind'] in('equipment','instrument','valve')))
