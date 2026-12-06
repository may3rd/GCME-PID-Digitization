from lxml import etree
import collections,re,json,sys
S='/workspace/dexpi/schema/dexpi-xml-models-2.0.1/'
classes={};
for f,p in [('Core.xml','Core'),('Plant.xml','Plant')]:
  t=etree.parse(S+f)
  for c in t.getroot().iter('ConcreteClass','AbstractClass'):
    par=c.getparent();pk=par.get('name') if par.tag=='Package' else None
    full=f"{p}/{pk}.{c.get('name')}" if pk else f"{p}/{c.get('name')}"
    props={ch.get('name') for ch in c if ch.tag in('DataProperty','CompositionProperty','ReferenceProperty')}
    sup=[]
    for x in (c.get('superTypes') or '').split():
      sup.append(p+x if x.startswith('/') else x)
    classes[full]=dict(kind=c.tag,sup=sup,props=props)
def allprops(c,seen=None):
  seen=seen or set()
  if c in seen or c not in classes: return set()
  seen.add(c);r=set(classes[c]['props'])
  for s in classes[c]['sup']: r|=allprops(s,seen)
  return r
doc=etree.parse(sys.argv[1]);R=doc.getroot()
ids={o.get('id') for o in R.iter('Object') if o.get('id')}
cnt=collections.Counter(o.get('type') for o in R.iter('Object'))
bad_type=[t for t in cnt if t not in classes]; abstract=[t for t in cnt if t in classes and classes[t]['kind']!='ConcreteClass']
badprop=collections.Counter()
for o in R.iter('Object'):
  t=o.get('type');ap=allprops(t)
  for ch in o:
    p=ch.get('property')
    if p and '/' not in p and p not in ap: badprop[(t,p)]+=1
badref=[]
for r in R.iter('References'):
  for x in r.get('objects','').split():
    if x.startswith('#') and x[1:] not in ids: badref.append(x)
print('objects',sum(cnt.values()),'types',len(cnt));print('unknown types',bad_type);print('abstract',abstract)
print('bad props',dict(list(badprop.items())[:20]),len(badprop));print('dangling refs',len(badref),badref[:10])
for k,v in sorted(cnt.items()): print(v,k)
