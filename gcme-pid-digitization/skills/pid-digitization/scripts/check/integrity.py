import json, csv, re, collections, networkx as nx, pandas as pd, sys
B='/workspace/pid-digitization/14780-8120-25-25-0002A/'
m=json.load(open(B+'model/model.json'))
items=json.load(open(B+'symbols/items.json'))
nodes={n['id']:n for n in m['nodes']}
out=[]
P=lambda *a: out.append(' '.join(str(x) for x in a))
P('nodes',len(m['nodes']),collections.Counter(n['kind'] for n in m['nodes']))
P('item nodes',sum(1 for n in m['nodes'] if n['kind']!='junction'),'junctions',sum(1 for n in m['nodes'] if n['kind']=='junction'),'notes',len(m['notes']))
P('edges',len(m['edges']),collections.Counter(e['kind'] for e in m['edges']))
P('items.json',len(items),'item HOLD',[i['id'] for i in items if i['status']=='HOLD'])
ids_items={i['id'] for i in items}; ids_model=set(nodes)|{n['id'] for n in m['notes']}
P('items not in model (nodes+notes):',sorted(ids_items-ids_model)); P('model ids not in items:',sorted(x for x in ids_model-ids_items if not x.startswith('J')))
# endpoint existence
bad=[e for e in m['edges'] if e['source'] not in nodes or e['target'] not in nodes]
P('edges w/ missing endpoint',len(bad),[(e['source'],e['target'],e['line_id']) for e in bad][:20])
# ports
ports=collections.Counter()
for e in m['edges']:
  for s in ('source_port','target_port'):
    if e.get(s): ports[(e['kind'],e[s])]+=1
P('port values',dict(ports))
# status
for coll,name in ((m['nodes'],'node'),(m['edges'],'edge'),(m['lines'],'line')):
  st=collections.Counter(x.get('status') for x in coll); P(name,'status',st)
  P(name,'HOLD w/o reason',[x.get('id',x.get('line_id',(x.get('source'),x.get('target')))) for x in coll if x.get('status')=='HOLD' and not (x.get('hold_reason') or x.get('line_hold_reason'))])
  P(name,'bad status',[x.get('id',x.get('line_id')) for x in coll if x.get('status') not in ('OK','HOLD')])
nob=[n['id'] for n in m['nodes'] if n['kind']!='junction' and not n.get('type_basis')]
P('nodes without type_basis',len(nob),nob[:40])
tb=collections.Counter(n.get('type_basis','') for n in m['nodes']); P('type_basis values',tb.most_common(8))
# port hold
ph=[(n['id'],p['port']) for n in m['nodes'] for p in n.get('attributes',{}).get('ports',[]) or [] if p.get('status')=='HOLD']
pp=[(n['id'],p['port'],p['size']) for n in m['nodes'] for p in n.get('attributes',{}).get('ports',[]) or [] if p.get('status')!='HOLD']
P('ports HOLD',len(ph),'printed',len(pp))
bads=[(n['id'],p['port'],p['size'],p.get('derived_value')) for n in m['nodes'] for p in n.get('attributes',{}).get('ports',[]) or [] if p.get('status')=='HOLD' and p.get('size')!='HOLD']
P('HOLD ports with size not HOLD',bads)
hnr=[(n['id'],p['port']) for n in m['nodes'] for p in n.get('attributes',{}).get('ports',[]) or [] if p.get('status')=='HOLD' and not p.get('hold_reason')]
P('HOLD ports w/o reason',hnr)
# holds.csv
H=list(csv.DictReader(open(B+'model/holds.csv')))
P('holds.csv rows',len(H),collections.Counter(h['category'] for h in H))
hc=collections.defaultdict(set)
for h in H: hc[h['category']].add((h['ref'],h['what']))
mh={'node':{(n['id'],'') for n in m['nodes'] if n['status']=='HOLD' and n['kind']!='junction'},
    'junction':{n['id'] for n in m['nodes'] if n['kind']=='junction' and n['status']=='HOLD'},
    'line':{l['line_id'] for l in m['lines'] if l['status']=='HOLD' or l.get('line_status')=='HOLD'},
    'edge':[(e['source'],e['target'],e['kind'],e['line_id']) for e in m['edges'] if e['status']=='HOLD'],
    'port':set(ph),
    'sb':{s['item_id'] for s in m['spec_breaks'] if s.get('side_to_port')=='HOLD' or s.get('side_map')=='HOLD'},
    'jrs':{n['id'] for n in m['nodes'] if n['kind']=='junction' and 'HOLD' in str(n.get('run_side',''))}}
for k,v in mh.items(): P('model HOLD',k,len(v), sorted(v)[:40] if k!='edge' else collections.Counter((x[2],x[3]) for x in v))
def refs(cat): return {r for r,w in hc[cat]}
P('holds.csv node refs',sorted(hc['node'])); P('holds.csv line refs',sorted(refs('line')))
P('line HOLD in model not in holds.csv',sorted(mh['line']-refs('line')),' in holds.csv not model',sorted(refs('line')-mh['line']))
P('port size holds: csv refs',len(hc['port size']),'model',len(ph))
csvp={(r,w) for r,w in hc['port size']}
P(' port model-not-csv',sorted(set(ph)-csvp)[:10],' csv-not-model',sorted(csvp-set(ph))[:10])
P('holds.csv connectivity',[(h['ref'],h['what'],h['reason']) for h in H if h['category']=='connectivity'])
P('holds.csv signal',[(h['ref'],h['what'],h['reason'][:80]) for h in H if h['category']=='signal'])
P('holds.csv category',[(h['ref'],h['what'],h['reason'][:120]) for h in H if h['category']=='category'])
P('holds.csv small_bore',[h['ref'] for h in H if h['category']=='small_bore'])
P('holds.csv sb',sorted(refs('spec break side')),'model sb',sorted(mh['sb']))
P('holds.csv jrs',sorted(refs('junction run side')))
# graph
df=pd.read_csv(B+'model/edges.csv')
G=nx.from_pandas_edgelist(df,'source','target',edge_attr=True,create_using=nx.MultiDiGraph)
P('edges.csv rows',len(df),'graph nodes',G.number_of_nodes(),'edges',G.number_of_edges())
P('model nodes not in graph (isolated)',sorted(set(nodes)-set(G.nodes())))
U=nx.Graph(G)
comps=sorted(nx.connected_components(U),key=len,reverse=True)
P('components (incl isolated excluded)',len(comps),[len(c) for c in comps])
for c in comps[1:]: P('  comp',sorted(c), 'lines',sorted({d['line_id'] for u,v,d in G.edges(data=True) if u in c and isinstance(d['line_id'],str)}))
# process-only graph
Gp=nx.Graph(); Gp.add_edges_from([(r.source,r.target) for r in df.itertuples() if r.kind in ('process','nozzle','driver')])
cp=sorted(nx.connected_components(Gp),key=len,reverse=True)
P('process+nozzle+driver comps',len(cp),[len(c) for c in cp])
for c in cp[1:]: P('  pcomp',sorted(c))
P('self loops',list(nx.selfloop_edges(G)))
dup=df.groupby(['source','target','kind']).size(); P('dup edges',dup[dup>1].to_dict())
und=collections.Counter(tuple(sorted((r.source,r.target))) for r in df.itertuples()); P('dup undirected',{k:v for k,v in und.items() if v>1})
deg1=[n for n in Gp.nodes() if Gp.degree(n)==1]
P('deg1 process nodes',len(deg1))
for n in deg1:
  nd=nodes.get(n,{}); P('   ',n,nd.get('kind'),nd.get('tag'),nd.get('type'))
json.dump(out,open(B+'check/work/final/integrity_out.json','w'),indent=0)
print('\n'.join(out))
