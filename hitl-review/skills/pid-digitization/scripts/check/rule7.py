import json,math
from geom import m,paths,nodes
L={l['line_id']:l for l in m['lines']}
B={b['branch_id']:b for b in m['branches']}
def legs_at(p,tol=14):
    out=[]
    for lid,pl in paths.items():
        for i in range(len(pl)-1):
            a,b=pl[i],pl[i+1]
            dx,dy=b[0]-a[0],b[1]-a[1];ln=math.hypot(dx,dy) or 1
            t=((p[0]-a[0])*dx+(p[1]-a[1])*dy)/ln**2
            if -0.02<=t<=1.02:
                q=(a[0]+t*dx,a[1]+t*dy)
                if math.hypot(q[0]-p[0],q[1]-p[1])<=tol:
                    u=(dx/ln,dy/ln)
                    if t*ln>tol: out.append((lid,(-u[0],-u[1]),i))
                    if (1-t)*ln>tol: out.append((lid,u,i))
    # dedupe same line same direction
    s=[];seen=set()
    for lid,u,i in out:
        k=(lid,round(u[0],1),round(u[1],1))
        if k not in seen: seen.add(k);s.append((lid,u))
    return s
def info(lid):
    x=L.get(lid) or {}
    return f"{lid}[{x.get('line_weight','?')}|{x.get('line_no_assigned')}]"
J=[n for n in m['nodes'] if n['kind']=='junction']
for n in J:
    p=n['attributes']['point_px']; lg=legs_at(p)
    pairs=[(a,b) for i,a in enumerate(lg) for b in lg[i+1:] if a[1][0]*b[1][0]+a[1][1]*b[1][1]<-0.97]
    flag=''
    for a,b in pairs:
        if a[0]!=b[0]:
            wa=L[a[0]].get('line_weight');wb=L[b[0]].get('line_weight')
            na=L[a[0]].get('line_no_assigned');nb=L[b[0]].get('line_no_assigned')
            flag+=f" STRAIGHT-THROUGH {info(a[0])} <-> {info(b[0])}"+(' SAMEWEIGHT' if wa==wb else ' diffweight')+(' SAMENO' if na==nb else ' DIFFNO')
    print(n['id'],p,[ (x[0],tuple(round(v) for v in x[1])) for x in lg], flag)
