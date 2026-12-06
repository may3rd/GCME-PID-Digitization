// Printable hold sheet: every open and deferred hold as a card with its drawing crop and room to write the answer,
// for a review meeting or a client query list. A3 landscape, six holds a page; drawing crops are the 600 dpi sheet.
import {el, esc, icon} from '../util.js';
import {t} from '../i18n.js';
import {app} from '../store.js';

export async function holdSheet(viewer, close) {
  const M = app.M, g = M.gate(), hs = M.allHolds().filter(h => ['open', 'defer'].includes(M.hstate(h)));
  const root = el(`<div class="report holdprint"><div class="report-bar"><button class="btn" data-x="back">← ${esc(t('common.close'))}</button>
    <b>${esc(t('hp.title'))}</b><span class="small muted">${esc(t('hp.hint', {n: hs.length}))}</span><span class="spacer"></span>
    <button class="btn primary" data-x="print">${icon('print')}${esc(t('rp.print'))}</button></div><div class="hp-pages"><div class="sheetpage"><div class="skel" style="height:300px"></div></div></div></div>`);
  document.querySelector('#main').append(root);
  root.querySelector('[data-x=back]').onclick = () => { root.remove(); close?.(); };
  root.querySelector('[data-x=print]').onclick = () => print();
  addEventListener('hashchange', () => root.remove(), {once: true});   // any navigation closes the sheet
  const crop = async h => {
    if (!h.xy) return '';
    const [x, y] = h.xy, c = await viewer.composite(h.sheet, [x - 600, y - 400, x + 600, y + 400], 560, (g, sc, x0, y0) => {
      g.strokeStyle = 'rgba(163,33,143,.95)'; g.lineWidth = 3; g.beginPath(); g.arc((x - x0) * sc, (y - y0) * sc, 16, 0, 7); g.stroke(); });
    return c ? `<img src="${c.toDataURL('image/png')}" alt="">` : '';
  };
  const cards = [];
  for (const h of hs) {
    const st = M.hstate(h), dec = app.S.holds[h.id];
    cards.push(`<div class="hp-card"><div class="hp-img">${await crop(h)}</div><div class="hp-txt">
      <div class="hp-top"><b>${esc(h.id)}</b><span>${esc(M.name(h.ref))}</span><span class="hp-cat">${esc(h.category)}</span>${app.D.sheets.length > 1 ? `<span>${esc(t('v.sheetN', {s: h.sheet}))}</span>` : ''}
        <span class="hp-st ${st}">${esc(t('st.' + st))}</span></div>
      <p>${esc(h.reason)}</p>${dec?.note ? `<p class="hp-note">${esc(dec.note)} — ${esc(dec.by)}</p>` : ''}
      <div class="hp-ans"><span>${esc(t('hp.answer'))}</span><i></i><i></i></div></div></div>`);
  }
  const pages = [];
  for (let i = 0; i < cards.length; i += 6) pages.push(cards.slice(i, i + 6));
  const head = (n) => `<div class="brand-line"><span>${esc(app.D.job.dwg)} rev ${esc(app.D.job.revision || '')} · ${esc(t('hp.title'))}</span><span>${esc(new Date().toLocaleDateString())} · ${n}/${pages.length || 1}</span></div>`;
  root.querySelector('.hp-pages').innerHTML = pages.length ? pages.map((p, i) => `<div class="sheetpage${g.code === 'open' ? ' draft' : ''}" data-wm="${esc(t('rp.draftMark'))}">${head(i + 1)}
    ${i ? '' : `<h1>${esc(t('hp.title'))}</h1><p>${esc(app.D.job.title || '')} · ${esc(t('hp.count', {n: hs.length}))}</p>`}<div class="hp-grid">${p.join('')}</div></div>`).join('')
    : `<div class="sheetpage">${head(1)}<h1>${esc(t('hp.title'))}</h1><p>${esc(t('hp.none'))}</p></div>`;
}
