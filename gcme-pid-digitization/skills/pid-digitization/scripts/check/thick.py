import numpy as np, json
from scipy import ndimage as nd

import geom
a=np.load('ink.npy')
H=nd.binary_opening(nd.binary_opening(a,np.ones((9,1),bool)),np.ones((1,120),bool))
V=nd.binary_opening(nd.binary_opening(a,np.ones((1,9),bool)),np.ones((120,1),bool))
T=H|V
lab,n=nd.label(T); objs=nd.find_objects(lab)
# mask of thick paths
from PIL import Image, ImageDraw
mk=Image.new('L',(a.shape[1],a.shape[0]),0); d=ImageDraw.Draw(mk)
for lid in ['L07','L15']:
    d.line(geom.paths[lid],fill=255,width=30)
mk=np.array(mk)>0
out=[]
for i,s in enumerate(objs):
    comp=lab[s]==i+1; area=comp.sum()
    inpath=(mk[s]&comp).sum()/area
    y0,y1,x0,x1=s[0].start,s[0].stop,s[1].start,s[1].stop
    # median thickness
    if (x1-x0)>(y1-y0): th=np.median(a[s].sum(0)[comp.any(0)]) 
    else: th=np.median(a[s].sum(1)[comp.any(1)])
    out.append(dict(bbox=[x0,y0,x1,y1],len=max(x1-x0,y1-y0),inpath=round(float(inpath),2),thick=float(th)))
out.sort(key=lambda o:-o['len'])
json.dump(out,open('thick.json','w'))
for o in out:
    if o['inpath']<0.5: print(o)
print('total',len(out),'in L07/L15',sum(o['inpath']>=0.5 for o in out), 'len in path',sum(o['len'] for o in out if o['inpath']>=0.5))
