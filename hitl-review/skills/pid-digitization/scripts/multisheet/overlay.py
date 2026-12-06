import json,re
from PIL import Image,ImageDraw,ImageFont
Image.MAX_IMAGE_PIXELS=None
m=json.load(open('model/model.json'))
C={'equipment':(0,90,255),'instrument':(0,170,0),'valve':(255,120,0),'special':(160,0,200),'nozzle':(0,160,160),'offpage':(120,60,0),'junction':(0,0,0)}
try: F=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',28)
except: F=ImageFont.load_default()
for sh in ('0002','0003'):
    im=Image.open(f'pages/{sh}_600dpi.png').convert('RGB'); ov=Image.new('RGBA',im.size,(0,0,0,0)); d=ImageDraw.Draw(ov)
    for L in m['lines']:
        if L.get('sheet')!=sh: continue
        p=[tuple(map(int,x)) for x in re.findall(r'\((\d+),\s*(\d+)\)',str(L.get('path_native_px','')))]
        if len(p)>1:
            col=(220,0,0,150) if L.get('status')=='HOLD' else (0,120,255,140)
            d.line(p,fill=col,width=10)
            d.text((p[0][0]+8,p[0][1]+8),L['line_id'].split('-',1)[1],fill=(0,0,180,255),font=F)
    for n in m['nodes']:
        if n['sheet']!=sh or not n.get('bbox_px'): continue
        b=n['bbox_px']; col=(230,0,0) if n['status']=='HOLD' else C.get(n['kind'],(90,90,90))
        d.rectangle(b,outline=col+(255,),width=5)
        if n['tag']: d.text((b[0],b[1]-30),n['tag'],fill=col+(255,),font=F)
    nb={n['id']:n for n in m['nodes']}
    for e in m['edges']:
        if e['kind']!='signal' or e['sheet']!=sh: continue
        for end in (e['source'],e['target']):
            b=(nb.get(end) or {}).get('bbox_px')
            if not b: continue
            cx,cy=(b[0]+b[2])//2,(b[1]+b[3])//2
            d.ellipse((cx-22,cy-22,cx+22,cy+22),outline=(220,0,220,255),width=6)
            d.text((cx+26,cy-14),e['id'].split('-',1)[-1],fill=(220,0,220,255),font=F)
    out=Image.alpha_composite(im.convert('RGBA'),ov).convert('RGB')
    out.save(f'deliver/overlay_{sh}_600dpi.png',optimize=True)
    out.resize((out.width//4,out.height//4)).save(f'deliver/overlay_{sh}_preview.png')
