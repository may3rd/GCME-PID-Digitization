// Printable test package report (A3 landscape): cover, marked-up drawing per sheet, element lists. Save as PDF from the print dialog.
import {$, delegate, esc, icon} from '../util.js';
import {t} from '../i18n.js';
import {app} from '../store.js';
import {COLORS} from './packages.js';
import {paintMarkups} from '../viewer.js';

let root;
const MAXROWS = 28;   // rows per printed table page

export default {
  mount(c) {
    const M = app.M, p = app.S.packages.find(x => x.id === c.route.arg);
    root = document.createElement('div'); root.className = 'report page'; c.main.append(root);
    if (!p) { root.innerHTML = `<div class="page-in"><div class="empty"><h4>${esc(t('pk.notFound'))}</h4></div></div>`; return; }
    const sh = M.pkgSheets(p, {by: app.me.name}), color = p.color || COLORS[0], g = M.gate();
    const wm = g.code !== 'pass' || sh.slice(1).some(x => x.rows.some(r => r.status === 'HOLD'));   // anything still on hold prints with a DRAFT watermark
    const sheetsUsed = [...new Set(p.lines.map(l => M.shapeOf[l]?.sheet).filter(Boolean))];
    const head = n => `<div class="brand-line"><span>${esc(app.D.job.dwg)} rev ${esc(app.D.job.revision || '—')} · ${esc(t('rp.package'))} ${esc(p.name)}</span><span>${esc(t('rp.page'))} ${n}</span></div>`;
    let page = 1;
    const tables = [];
    for (const s of sh.slice(1)) {
      if (!s.rows.length) continue;
      const cols = s.cols.filter(c => !/^(bbox_px|outline_px|source_crop|ports|path_native_px|items_in_path_order|review_note|data|data_box_px|_k)$/.test(c)).slice(0, 12);
      for (let i = 0; i < s.rows.length; i += MAXROWS) tables.push({name: s.name + (s.rows.length > MAXROWS ? ` (${i / MAXROWS + 1})` : ''), cols, rows: s.rows.slice(i, i + MAXROWS)});
    }
    root.innerHTML = `<div class="report-bar"><button class="btn" data-act="back">← ${esc(t('rp.back'))}</button><span class="grow"><b>${esc(p.name)}</b> <span class="muted small">${esc(t('rp.hint'))}</span></span>
        <button class="btn primary" data-act="print">${icon('print')}${esc(t('rp.print'))}</button></div>
      <article class="sheetpage${wm ? ' draft' : ''}" data-wm="${esc(t('rp.draftMark'))}">${head(page++)}
        <div class="stack" style="gap:6px"><span style="font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#666">${esc(t('rp.kind'))}</span><h1>${esc(p.name)}</h1>
          <div style="font-size:14px;color:#333">${esc(app.D.job.title || '')}</div></div>
        <div class="meta">
          ${[['rp.drawing', `${app.D.job.dwg} rev ${app.D.job.revision || '—'}`], ['rp.status', t('pk.st.' + (p.status || 'draft'))], ['rp.owner', p.owner || '—'], ['rp.date', new Date().toLocaleDateString()],
            ['rp.sheets', sheetsUsed.join(', ') || '—'], ['rp.sections', p.lines.length], ['rp.gate', `${t('gate.' + g.code)} · ${g.closed}/${g.total}`], ['rp.by', app.me.name]]
            .map(([k, v]) => `<div><span>${esc(t(k))}</span>${esc(v)}</div>`).join('')}</div>
        <h2>${esc(t('rp.summary'))}</h2>
        <table><thead><tr><th>${esc(t('rp.section'))}</th><th>${esc(t('rp.count'))}</th><th>${esc(t('rp.onHold'))}</th></tr></thead><tbody>
          ${sh.slice(1).map(s => `<tr><td>${esc(s.name)}</td><td>${s.rows.length}</td><td>${s.rows.filter(r => r.status === 'HOLD').length || ''}</td></tr>`).join('')}</tbody></table>
        <div class="keyline"><span><i style="background:${esc(color)}"></i>${esc(t('rp.keyPkg'))}</span><span><i style="background:#c4372d;width:8px;height:8px;transform:rotate(45deg)"></i>${esc(t('rp.keyLimit'))}</span><span><i style="background:#fff4e5;border:1px solid #f0c48a"></i>${esc(t('rp.keyHold'))}</span><span><i style="background:#c4372d;height:3px"></i>${esc(t('rp.keyMarkup'))}</span></div>
      </article>
      ${sheetsUsed.map(s => `<article class="sheetpage${wm ? ' draft' : ''}" data-wm="${esc(t('rp.draftMark'))}">${head(page++)}<h2>${esc(t('rp.drawingOf', {s}))}</h2><div class="drawing" data-sheet="${esc(s)}"><div class="skel" style="height:520px"></div></div></article>`).join('')}
      ${tables.map(tb => `<article class="sheetpage${wm ? ' draft' : ''}" data-wm="${esc(t('rp.draftMark'))}">${head(page++)}<h3>${esc(tb.name)}</h3><table><thead><tr>${tb.cols.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>
        ${tb.rows.map(r => `<tr class="${r.status === 'HOLD' ? 'hold-row' : ''}">${tb.cols.map(c => `<td>${esc(r[c])}</td>`).join('')}</tr>`).join('')}</tbody></table></article>`).join('')}`;
    delegate(root, {back: () => c.go(c.jobHash('packages')), print: () => print()});
    drawings(p, color, c.shell.viewer);
  },
  unmount() { root?.remove(); },
};

// drawing crop per sheet: package extent + margin, package lines and limit markers drawn over the 600 / 300 dpi tiles
async function drawings(p, color, V) {
  const M = app.M, L = new Set(p.lines);
  const {N} = M.pkgNodes(p), lims = M.pkgLimits(p);
  for (const box of root.querySelectorAll('.drawing')) {
    const s = box.dataset.sheet, shapes = [...L, ...N].map(id => M.shapeOf[id]).filter(x => x && x.sheet === s);
    if (!shapes.length) continue;
    const xs = shapes.flatMap(x => x.pts.map(q => q[0])), ys = shapes.flatMap(x => x.pts.map(q => q[1]));
    let [x0, y0, x1, y1] = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
    const pad = Math.max(500, (x1 - x0) * .08); x0 -= pad; y0 -= pad; x1 += pad; y1 += pad;
    const ratio = 1.6; if ((x1 - x0) / (y1 - y0) < ratio) { const w = (y1 - y0) * ratio, cx = (x0 + x1) / 2; x0 = cx - w / 2; x1 = cx + w / 2; } else { const h = (x1 - x0) / ratio, cy = (y0 + y1) / 2; y0 = cy - h / 2; y1 = cy + h / 2; }
    const c = await V.composite(s, [x0, y0, x1, y1], 2400, (ctx, sc, ox, oy) => {
      ctx.lineJoin = ctx.lineCap = 'round';
      for (const sh of shapes) {
        ctx.beginPath();
        if (sh.t === 'box') { ctx.strokeStyle = color; ctx.lineWidth = 3; ctx.strokeRect((sh.pts[0][0] - ox) * sc - 3, (sh.pts[0][1] - oy) * sc - 3, (sh.pts[1][0] - sh.pts[0][0]) * sc + 6, (sh.pts[1][1] - sh.pts[0][1]) * sc + 6); continue; }
        sh.pts.forEach((q, i) => ctx[i ? 'lineTo' : 'moveTo']((q[0] - ox) * sc, (q[1] - oy) * sc));
        if (sh.t === 'poly') { ctx.closePath(); ctx.strokeStyle = color; ctx.lineWidth = 3; ctx.stroke(); continue; }
        ctx.strokeStyle = color + 'aa'; ctx.lineWidth = 9; ctx.stroke();
      }
      ctx.fillStyle = '#c4372d'; ctx.strokeStyle = '#fff'; ctx.lineWidth = 2; ctx.font = 'bold 15px Segoe UI, sans-serif';
      for (const l of lims) {
        const sh = M.shapeOf[l.at]; if (!sh || sh.sheet !== s) continue;
        const cx = (sh.pts.reduce((a, q) => a + q[0], 0) / sh.pts.length - ox) * sc, cy = (sh.pts.reduce((a, q) => a + q[1], 0) / sh.pts.length - oy) * sc;
        ctx.save(); ctx.translate(cx, cy); ctx.rotate(Math.PI / 4); ctx.fillRect(-8, -8, 16, 16); ctx.strokeRect(-8, -8, 16, 16); ctx.restore();
        ctx.fillStyle = '#c4372d'; ctx.fillText(l.tag || l.at, cx + 14, cy - 10);
      }
      paintMarkups(ctx, sc, ox, oy, app.S.markups.filter(m => m.sheet === s));
    });
    if (c && root.isConnected) { const img = new Image(); img.src = c.toDataURL('image/png'); img.alt = t('rp.drawingOf', {s}); box.replaceChildren(img); }
  }
}
