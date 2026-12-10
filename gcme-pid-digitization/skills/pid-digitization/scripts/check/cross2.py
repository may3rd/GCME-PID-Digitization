import io,contextlib
with contextlib.redirect_stdout(io.StringIO()):
    from cover import *
    from ends import dist_seg
def run_from(x,y,px,py,s0,s1=18,maxd=120):
    # find first ink at offset in [s0,s1], then count contiguous run (lateral tol 1)
    def hit(k):
        for lat in (0,1,-1):
            xi=int(round(x+px*k+py*lat)); yi=int(round(y+py*k-px*lat))
            if 0<=xi<W and 0<=yi<H and ink[yi,xi]: return True
        return False
    k=s0
    while k<=s1 and not hit(k): k+=1
    if k>s1: return 0,None
    st=k;miss=0;last=k
    while k<maxd:
        if hit(k): last=k;miss=0
        else:
            miss+=1
            if miss>2: break
        k+=1
    return last-st+1,st
cands=[]
for lid,pts in paths.items():
    th=12 if lid in('L07','L15') else 2
    verts=pts
    for (x0,y0),(x1,y1) in zip(pts,pts[1:]):
        dx,dy=x1-x0,y1-y0; L=(dx*dx+dy*dy)**.5; ux,uy=dx/L,dy/L; px,py=-uy,ux
        prev=None
        for i in range(int(L)+1):
            x=x0+ux*i; y=y0+uy*i
            if min(((x-vx)**2+(y-vy)**2)**.5 for vx,vy in verts)<10: prev=None; continue
            if imask[int(y),int(x)]: prev=None; continue
            a,sa=run_from(x,y,px,py,th//2+2); b,sb=run_from(x,y,-px,-py,th//2+2)
            f=(a>=25)|((b>=25)<<1)
            if f:
                if prev and prev['f']==f and i-prev['i1']<=3: prev['i1']=i; prev['pts'].append((x,y)); prev['sa']=min(prev['sa'] or 99,sa or 99); prev['sb']=min(prev['sb'] or 99,sb or 99)
                else:
                    prev=dict(line=lid,f=f,i0=i,i1=i,pts=[(x,y)],sa=sa,sb=sb); cands.append(prev)
            else:
                if prev and i-prev['i1']>3: prev=None
out=[]
J=[(n,npos(n)) for n in nodes if nodes[n]['kind']=='junction']
for c in cands:
    if len(c['pts'])>25: c['long']=True
    xs=[p[0] for p in c['pts']];ys=[p[1] for p in c['pts']]
    cx,cy=int(sum(xs)/len(xs)),int(sum(ys)/len(ys))
    nj=min(((((cx-p[0])**2+(cy-p[1])**2)**.5),n) for n,p in J)
    op=[o for o,P in paths.items() if o!=c['line'] and min(dist_seg(cx,cy,a,b) for a,b in zip(P,P[1:]))<10]
    out.append(dict(id=len(out),line=c['line'],x=cx,y=cy,n=len(xs),side={1:'A',2:'B',3:'both'}[c['f']],gapA=c['sa'],gapB=c['sb'],junc=(nj[1],round(nj[0])) if nj[0]<25 else None,otherpath=op))
json.dump(out,open('cross2.json','w'),indent=0)
print(len(out))
for o in out: print(o)
