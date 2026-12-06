import csv,json,re
import numpy as np
from PIL import Image
Image.MAX_IMAGE_PIXELS=None
im=np.array(Image.open('pages/sheet01_600dpi.png').convert('L'))
dark=im<128
S='check/work/snapshot/'
items=list(csv.DictReader(open(S+'items.csv')))
out=[]
for it in items:
    b=json.loads(it['bbox_px'])
    x0,y0,x1,y1=b
    sub=dark[y0:y1,x0:x1]
    frac=sub.mean() if sub.size else 0
    # ink distribution: check border-shrunk interior has ink too
    out.append((it['id'],it['category'],it['tag'],b,round(float(frac),4)))
with open('check/work/bbox_ink.csv','w') as f:
    w=csv.writer(f); w.writerow(['id','category','tag','bbox','dark_frac'])
    for r in out: w.writerow(r)
low=[r for r in out if r[4]<0.01]
print('bbox with <1% ink:',low)
# path points
lines=list(csv.DictReader(open(S+'lines.csv')))
pts=[]
for l in lines:
    for m in re.finditer(r'\((\d+),(\d+)\)',l['path_native_px']):
        x,y=int(m.group(1)),int(m.group(2))
        win=dark[max(0,y-8):y+9,max(0,x-8):x+9]
        # also nearest dark within 40px
        big=dark[max(0,y-40):y+41,max(0,x-40):x+41]
        ys,xs=np.nonzero(big)
        d=min(((xs-40)**2+(ys-40)**2)**0.5) if len(xs) else 999
        pts.append((l['line_id'],x,y,int(win.any()),round(float(d),1)))
with open('check/work/path_points.csv','w') as f:
    w=csv.writer(f); w.writerow(['line_id','x','y','ink_within_8px','dist_to_nearest_ink_px(<=40)'])
    for p in pts: w.writerow(p)
print(len(pts),'points; no ink within 8px:',[p for p in pts if not p[3]])
