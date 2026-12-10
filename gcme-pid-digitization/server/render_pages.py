"""Render P&ID PDFs to page tiles for the review app (needs PyMuPDF).

  python -X utf8 gcme-pid-digitization/server/render_pages.py <job_dir> <sheet>=<pdf>[#page] [<sheet>=<pdf> ...]

Writes, per sheet (sheet ids must match the 'sheet' values in the model):
  pages/tiles/<sheet>_r<row>c<col>_<x0>_<y0>.png      600 dpi tiles
  pages/tiles300/<sheet>_r<row>c<col>_<x0>_<y0>.png   300 dpi tiles (x0, y0 still in 600 dpi px) for mid zoom
  pages/<sheet>_150dpi_preview.png
"""
import os, sys

try:
    import pymupdf as fitz
except ImportError:
    import fitz

TILE = 2500
job = sys.argv[1]
for arg in sys.argv[2:]:
    sheet, _, pdf = arg.partition("=")
    pdf, _, pno = pdf.partition("#")
    page = fitz.open(pdf)[int(pno or 1) - 1]
    for dpi, folder in ((600, "tiles"), (300, "tiles300")):
        os.makedirs(os.path.join(job, "pages", folder), exist_ok=True)
        z, k = dpi / 72, 600 // dpi  # k: tile px -> 600 dpi px
        W, H = round(page.rect.width * z), round(page.rect.height * z)
        n = 0
        for r, y in enumerate(range(0, H, TILE)):  # clip renders: one full-sheet pixmap at 600 dpi can come out blank on big sheets
            for c, x in enumerate(range(0, W, TILE)):
                clip = fitz.Rect(x / z, y / z, min(x + TILE, W) / z, min(y + TILE, H) / z)
                page.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip, alpha=False).save(
                    os.path.join(job, "pages", folder, f"{sheet}_r{r}c{c}_{x * k}_{y * k}.png"))
                n += 1
        print(f"sheet {sheet}: {dpi} dpi, {W} x {H} px, {n} tiles", flush=True)
    page.get_pixmap(dpi=150, alpha=False).save(os.path.join(job, "pages", f"{sheet}_150dpi_preview.png"))
    print(f"sheet {sheet}: preview done ({os.path.basename(pdf)})", flush=True)
