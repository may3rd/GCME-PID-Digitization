from cover import *
def dist_box(x,y,b): 
    dx=max(b[0]-x,0,x-b[2]); dy=max(b[1]-y,0,y-b[3]); return (dx*dx+dy*dy)**.5
def dist_seg(x,y,a,b):
    ax,ay=a;bx,by=b; vx,vy=bx-ax,by-ay; L=vx*vx+vy*vy
    t=0 if L==0 else max(0,min(1,((x-ax)*vx+(y-ay)*vy)/L)); px,py=ax+t*vx,ay+t*vy
    return ((x-px)**2+(y-py)**2)**.5
def ink_run(x,y,ux,uy,maxd=300):
    # how far ink continues from (x,y) along (ux,uy), allowing 3px lateral tolerance and gaps<=3
    last=0;miss=0
    for k in range(1,maxd):
        hit=False
        for o in (0,1,-1,2,-2,3,-3):
            xi=int(round(x+ux*k-uy*o)); yi=int(round(y+uy*k+ux*o))
            if 0<=xi<W and 0<=yi<H and ink[yi,xi]: hit=True;break
        if hit: last=k;miss=0
        else:
            miss+=1
            if miss>3: break
    return last
out={}
for lid,pts in paths.items():
    for end,(p,q) in (('start',(pts[0],pts[1])),('end',(pts[-1],pts[-2]))):
        x,y=p; dx,dy=p[0]-q[0],p[1]-q[1]; L=(dx*dx+dy*dy)**.5; ux,uy=dx/L,dy/L
        near=sorted((dist_box(x,y,b),k,cats[k],[i['tag'] for i in items if i['id']==k][0]) for k,b in allbox)[:3]
        nl=sorted((min(dist_seg(x,y,a,b) for a,b in zip(P,P[1:])),o) for o,P in paths.items() if o!=lid)[:2]
        nj=sorted(( ((x-npos(n)[0])**2+(y-npos(n)[1])**2)**.5,n) for n in nodes if nodes[n]['kind']=='junction')[:1]
        out[(lid,end)]=dict(pt=p,beyond=ink_run(x,y,ux,uy),near=[(round(a),b,c,d) for a,b,c,d in near],nl=[(round(a),b) for a,b in nl],nj=[(round(a),b) for a,b in nj])
        print(lid,end,p,'ink beyond',out[(lid,end)]['beyond'],'| items',out[(lid,end)]['near'][:2],'| lines',out[(lid,end)]['nl'],'| junc',out[(lid,end)]['nj'])
