"""Job prep in one command: render sheets, cut tiles, pull the PDF text layer.

  python3 prep.py <input.pdf|image> <job_dir> [--dpi 600] [--tile 1500] [--overlap 300]
  python3 prep.py --selfcheck

Writes <job>/input/<file> (copy, original untouched), pages/sNN.png (the render the readers work in),
pages/sNN_text.json (text lines of the sheet, bbox in render px) and pages/tiles.json
(per tile to read: file, sheet, origin_px, size_px, text = the text lines whose centre is in the tile; blank tiles left out).
Updates job.json keys: sheets, dpi, tiling, text_layer.

Tiles are named the way GCME-PID-Digitization reads them (gcme-pid-digitization/server/jobs.py), sheet id = page number NN:
  pages/tiles/NN_r<R>c<C>_<x0>_<y0>.png        600 dpi, always written (the review app's drawing)
  pages/tiles<dpi>/NN_r<R>c<C>_<x0>_<y0>.png   reading tiles when --dpi is not 600 or a window is set; x0/y0 in 600 dpi px
  pages/NN_150dpi_preview.png
At --dpi 600 with no window the reading tiles are pages/tiles/ themselves. An image (not PDF) is used as supplied, never
re-encoded: its dpi is its long side over the paper's long side (--sheet, default A1) and it is resampled (Lanczos, PNG)
to --dpi like a PDF page, so a 600 dpi A1 scan stays 600 and a screenshot is scaled up to the size the readers are tuned for.
Known limit: ink is anything darker than 224 (small text at 300 dpi only reaches ~140-190 grey), so on a grey-background scan
a shifted text layer could still score as aligned. Vector PDFs, the case the fast path is for, are not affected.

Text layer = exact strings from the PDF (pdftotext), so tags and line numbers need no reading by eye.
It is trusted only when it lines up with the render: text_layer[sheet].aligned is the share of text
boxes that have ink under them. Below 0.9 (or 0 lines: scanned / SHX-outline PDF) readers must ignore
the text and read from the tiles. Exit 1 if nothing was rendered."""
import argparse, json, os, re, shutil, subprocess, sys, xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from PIL import Image

Image.MAX_IMAGE_PIXELS = None


def grid(length, tile, overlap):
    """(tile start offsets, tile size) covering [0, length): fewest tiles of at most `tile` px sharing >= `overlap` px,
    tile shrunk to the smallest size that keeps that count (fewer pixels per read; see prepare_tiles.axis_tiles)."""
    if length <= tile: return [0], length
    n = -(-(length - overlap) // (tile - overlap))  # ceil
    size = min(tile, -(-(length + (n - 1) * overlap) // n))
    return [round(i * (length - size) / (n - 1)) for i in range(n)], size


def text_lines(pdf, page, dpi):
    """Text lines of one page as [{'t': str, 'bbox_px': [x0,y0,x1,y1]}]; [] if no text layer."""
    r = subprocess.run(['pdftotext', '-bbox-layout', '-f', str(page), '-l', str(page), pdf, '-'], capture_output=True)
    if r.returncode: return []
    out, k = [], dpi / 72
    for ln in ET.fromstring(re.sub(rb'<!DOCTYPE[^>]*>', b'', r.stdout)).iter('{http://www.w3.org/1999/xhtml}line'):
        t = ' '.join(w.text or '' for w in ln).strip()
        if t: out.append(dict(t=t, bbox_px=[round(float(ln.get(a)) * k) for a in ('xMin', 'yMin', 'xMax', 'yMax')]))
    return out


def do_sheet(n, png, lines, job, tile, overlap, dpi=600, window=None, whiteout=()):
    im = Image.open(png)
    read, mask, crop = im, [], None
    if window == 'auto':  # OpenCV crop + detection window; title block / data blocks whited out (cv_crop.py)
        from cv_crop import propose, white_out
        cv = propose(im, dpi)
        crop = [int(v) for v in cv['crop']]
        cx, cy = cv['crop'][:2]
        d = cv['detect']
        window = [cx + d[0], cy + d[1], cx + d[2], cy + d[3]]
        mask = [[cx + m[0], cy + m[1], cx + m[2], cy + m[3]] for m in cv['mask']]
        read = white_out(im, mask)
    if whiteout:  # boxes given by the person (--whiteout): data blocks / revision tables cv_crop did not find
        from cv_crop import white_out
        mask = mask + [list(b) for b in whiteout]
        read = white_out(im, mask)
    wx1, wy1, wx2, wy2 = window or (0, 0, im.width, im.height)
    dark = im.convert('L').point(lambda p: 255 if p < 224 else 0)  # ink = anything not paper: small text anti-aliases to ~140-190 grey at 300 dpi
    hit = sum(1 for l in lines if dark.crop(l['bbox_px']).getbbox())
    dark_read = dark if read is im else read.convert('L').point(lambda p: 255 if p < 224 else 0)
    k, tiles = 600 // dpi, []  # tile names carry the origin in 600 dpi px
    folder = 'tiles' if k == 1 and not window else f'tiles{dpi}'
    os.makedirs(os.path.join(job, 'pages', folder), exist_ok=True)
    im.resize((max(1, im.width * 150 // dpi), max(1, im.height * 150 // dpi))).save(os.path.join(job, f'pages/{n:02d}_150dpi_preview.png'))
    (oy, th), (ox, tw) = grid(wy2 - wy1, tile, overlap), grid(wx2 - wx1, tile, overlap)
    for r, y in enumerate(wy1 + o for o in oy):
        for c, x in enumerate(wx1 + o for o in ox):
            box = (x, y, min(x + tw, wx2), min(y + th, wy2))
            blank = not dark_read.crop(box).getbbox()  # a tile wholly inside a white-out box is blank too
            if blank and box[2] < im.width and box[3] < im.height: continue  # nothing to read; edge tiles stay so the review app knows the sheet size
            f = f'pages/{folder}/{n:02d}_r{r}c{c}_{x * k}_{y * k}.png'
            read.crop(box).save(os.path.join(job, f))
            if blank: continue
            inside = [l for l in lines if box[0] <= (l['bbox_px'][0] + l['bbox_px'][2]) / 2 < box[2]
                      and box[1] <= (l['bbox_px'][1] + l['bbox_px'][3]) / 2 < box[3]]
            tiles.append(dict(file=f, sheet=n, origin_px=[x, y], size_px=[box[2] - x, box[3] - y], text=inside))
    json.dump(lines, open(os.path.join(job, f'pages/s{n:02d}_text.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    return tiles, dict(lines=len(lines), aligned=round(hit / len(lines), 3) if lines else 0, px=list(im.size), crop=crop, detect_window=list(window) if window else None, whiteout_px=mask)


SHEET_MM = {'A0': 1189, 'A1': 841, 'A2': 594, 'A3': 420, 'A4': 297}  # long side


def prep(src, job, dpi=600, tile=1500, overlap=300, window=None, sheet='A1', whiteout=()):
    """window = detection area [x1,y1,x2,y2] in render px, or 'auto' (inside the drawing border); only it is tiled for
    reading, origins stay in sheet px. At 600 dpi with a window the reading tiles go to pages/tiles600/."""
    for d in ('input', 'pages/tiles', 'symbols', 'lines', 'model', 'dexpi', 'check', 'deliver'):
        os.makedirs(os.path.join(job, d), exist_ok=True)
    dst = os.path.join(job, 'input', os.path.basename(src))
    if os.path.abspath(src) != os.path.abspath(dst): shutil.copy2(src, dst)
    pdf = src.lower().endswith('.pdf')
    if 600 % dpi: raise SystemExit(f'--dpi {dpi} does not divide 600 (use 600, 300, 200 or 150): coordinates could not be placed on the 600 dpi sheet')
    if pdf:
        npages = int(re.search(r'Pages:\s+(\d+)', subprocess.run(['pdfinfo', dst], capture_output=True, text=True, check=True).stdout).group(1))
    else:
        npages = 1; img = Image.open(dst).convert('RGB')
        native = max(img.size) / (SHEET_MM[sheet] / 25.4)

    def one(n):
        png = os.path.join(job, f'pages/s{n:02d}.png')
        render = (lambda r, out: subprocess.run(['pdftoppm', '-r', str(r), '-thinlinemode', 'solid', '-aaVector', 'no', '-png', '-singlefile', '-f', str(n), '-l', str(n), dst, out], check=True)) if pdf else \
            (lambda r, out: img.resize((round(img.width * r / native), round(img.height * r / native)), Image.LANCZOS).save(out + '.png'))
        render(dpi, png[:-4])
        if dpi != 600 or window:  # the review app always needs the 600 dpi sheet: plain 2500 px tiles, no overlap
            big = png[:-4] if dpi == 600 else os.path.join(job, f'pages/{n:02d}_600tmp')
            if dpi != 600: render(600, big)
            im = Image.open(big + '.png')
            for r, y in enumerate(range(0, im.height, 2500)):
                for c, x in enumerate(range(0, im.width, 2500)):
                    im.crop((x, y, min(x + 2500, im.width), min(y + 2500, im.height))).save(os.path.join(job, f'pages/tiles/{n:02d}_r{r}c{c}_{x}_{y}.png'))
            im.close()
            if dpi != 600: os.remove(big + '.png')
        return do_sheet(n, png, text_lines(dst, n, dpi) if pdf else [], job, tile, overlap, dpi, window, whiteout)

    with ThreadPoolExecutor(os.cpu_count()) as ex: res = list(ex.map(one, range(1, npages + 1)))
    tiles = [t for ts, _ in res for t in ts]
    json.dump(tiles, open(os.path.join(job, 'pages/tiles.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    jp = os.path.join(job, 'job.json')
    j = json.load(open(jp, encoding='utf-8')) if os.path.exists(jp) else dict(job=os.path.basename(os.path.abspath(job)))
    j.update(sheets=npages, dpi=dpi, dpi_basis='render' if pdf else f'image {round(native)} dpi as {sheet}, resampled', tiling=dict(tile_px=tile, overlap_px=overlap, tiles=len(tiles)),
             text_layer={f's{n:02d}': info for n, (_, info) in enumerate(res, 1)})
    json.dump(j, open(jp, 'w', encoding='utf-8'), indent=1, ensure_ascii=False)
    return j


def selfcheck():
    import tempfile
    assert grid(1000, 1500, 300) == ([0], 1000)
    g, sz = grid(9925, 1500, 300)
    assert len(g) == 9 and sz < 1500 and g[0] == 0 and g[-1] + sz == 9925 and all(sz - (b - a) >= 300 for a, b in zip(g, g[1:])), (g, sz)
    # one-page PDF: A4, the string 6"-P-25001-A1A at (100,700)pt and a line; rest of the page blank
    body = b'BT /F1 12 Tf 100 700 Td (6"-P-25001-A1A) Tj ET 100 690 m 300 690 l S'
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
            b'<< /Length %d >>\nstream\n' % len(body) + body + b'\nendstream', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    pdf, offs = b'%PDF-1.4\n', []
    for i, o in enumerate(objs, 1):
        offs.append(len(pdf)); pdf += b'%d 0 obj\n' % i + o + b'\nendobj\n'
    x = len(pdf)
    pdf += b'xref\n0 6\n0000000000 65535 f \n' + b''.join(b'%010d 00000 n \n' % o for o in offs) + b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % x
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, 't.pdf'); open(src, 'wb').write(pdf)
        j = prep(src, os.path.join(d, 'job'), dpi=150, tile=400, overlap=100)
        tl = j['text_layer']['s01']
        assert j['sheets'] == 1 and tl['lines'] == 1 and tl['aligned'] == 1.0, j
        tiles = json.load(open(os.path.join(d, 'job/pages/tiles.json')))
        assert 0 < len(tiles) < 5 * 7, len(tiles)  # blank tiles dropped
        assert {l['t'] for t in tiles for l in t['text']} == {'6"-P-25001-A1A'}, tiles  # exact string (repeats in overlapping tiles)
        jx = prep(src, os.path.join(d, 'jobx'), dpi=150, tile=400, overlap=100, whiteout=[[150, 250, 700, 340]])
        assert jx['text_layer']['s01']['whiteout_px'] == [[150, 250, 700, 340]], jx  # the string and line whited out: nothing left to read
        assert not json.load(open(os.path.join(d, 'jobx/pages/tiles.json')))
        jw = prep(src, os.path.join(d, 'jobw'), dpi=150, tile=400, overlap=100, window=[150, 100, 700, 600])
        tw = json.load(open(os.path.join(d, 'jobw/pages/tiles.json')))
        assert tw and all(150 <= t['origin_px'][0] and t['origin_px'][0] + t['size_px'][0] <= 700 and 100 <= t['origin_px'][1]
                          and t['origin_px'][1] + t['size_px'][1] <= 600 for t in tw), tw  # only the window is tiled, origins in sheet px
        assert all(os.path.exists(os.path.join(d, 'job', t['file'])) for t in tiles) and tiles[0]['file'].startswith('pages/tiles150/01_r0c0_0_0')
        hitl = os.path.join(os.path.dirname(os.path.abspath(__file__)), *['..'] * 4, 'gcme-pid-digitization', 'server')
        if os.path.exists(os.path.join(hitl, 'jobs.py')):  # the review app next to the plugin must find the sheet
            sys.path.insert(0, hitl); import jobs
            t6 = jobs._tiles(os.path.join(d, 'job'), 'tiles', 1)['01']
            w, h = max(t['x'] + t['w'] for t in t6), max(t['y'] + t['h'] for t in t6)
            assert abs(w - tl['px'][0] * 4) < 4 and abs(h - tl['px'][1] * 4) < 4, (w, h, tl['px'])  # 600 dpi sheet = 4 x the 150 dpi read (page size rounds per render)
            assert os.path.exists(os.path.join(d, 'job/pages/01_150dpi_preview.png'))
            j6 = prep(src, os.path.join(d, 'job6'), dpi=600, tile=1500, overlap=300)  # at 600 the reading tiles are the review tiles
            t6 = jobs._tiles(os.path.join(d, 'job6'), 'tiles', 1)['01']
            assert (max(t['x'] + t['w'] for t in t6), max(t['y'] + t['h'] for t in t6)) == tuple(j6['text_layer']['s01']['px'])
            j6w = prep(src, os.path.join(d, 'job6w'), dpi=600, tile=1500, overlap=300, window=[600, 400, 2800, 2400])  # 600 + window: reading tiles apart
            t6w = json.load(open(os.path.join(d, 'job6w/pages/tiles.json')))
            assert t6w and all(t['file'].startswith('pages/tiles600/') for t in t6w), t6w
            t6 = jobs._tiles(os.path.join(d, 'job6w'), 'tiles', 1)['01']
            assert (max(t['x'] + t['w'] for t in t6), max(t['y'] + t['h'] for t in t6)) == tuple(j6w['text_layer']['s01']['px'])
            print('  tiles read by gcme-pid-digitization/server/jobs.py OK')
        im = Image.new('RGB', (1189, 841), 'white'); im.save(os.path.join(d, 'a.png'))  # 1189 px on an A1 long side = 35.9 dpi
        ji = prep(os.path.join(d, 'a.png'), os.path.join(d, 'jobi'), dpi=150, tile=400, overlap=100)
        assert ji['dpi'] == 150 and Image.open(os.path.join(d, 'jobi/pages/s01.png')).size == (4967, 3513), Image.open(os.path.join(d, 'jobi/pages/s01.png')).size
    print('prep selfcheck OK')


if __name__ == '__main__':
    if '--selfcheck' in sys.argv: selfcheck(); sys.exit(0)
    ap = argparse.ArgumentParser()
    ap.add_argument('src'); ap.add_argument('job')
    ap.add_argument('--dpi', type=int, default=600); ap.add_argument('--tile', type=int, default=1500); ap.add_argument('--overlap', type=int, default=300)
    ap.add_argument('--sheet', default='A1', choices=sorted(SHEET_MM), help='paper size of an image input (sets its dpi); ignored for PDF')
    ap.add_argument('--detect-bbox', default=None, help="x1,y1,x2,y2 in render px, or 'auto' (inside the drawing border): only this area is tiled for reading")
    ap.add_argument('--whiteout', action='append', default=[], metavar='X1,Y1,X2,Y2', help='render px box painted white on the reading tiles (repeatable)')
    A = ap.parse_args()
    win = A.detect_bbox if A.detect_bbox in (None, 'auto') else [int(v) for v in A.detect_bbox.split(',')]
    j = prep(A.src, A.job, A.dpi, A.tile, A.overlap, win, A.sheet, [[int(v) for v in b.split(',')] for b in A.whiteout])
    print(json.dumps({k: j[k] for k in ('sheets', 'dpi', 'tiling', 'text_layer')}))
    sys.exit(0 if j['tiling']['tiles'] else 1)
