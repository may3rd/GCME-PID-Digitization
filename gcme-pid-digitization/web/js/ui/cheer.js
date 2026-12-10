// Momentum: counts this session's decisions; every 10th (and the last open hold) gets a confetti burst + toast.
import {reduced} from '../util.js';
import {t} from '../i18n.js';
import {toast} from './toast.js';

let n = 0;
export function cheer(left) {
  n++;
  if (left === 0) { burst(140); toast(t('cheer.done'), {kind: 'ok', timeout: 8000}); }
  else if (n % 10 === 0) { burst(60); toast(t('cheer.n', {n, left}), {kind: 'ok'}); }
}
export function burst(count) {
  if (reduced()) return;
  const c = Object.assign(document.createElement('canvas'), {width: innerWidth, height: innerHeight});
  c.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:90';
  document.body.append(c);
  const g = c.getContext('2d'), col = ['#2563eb', '#16a34a', '#f59e0b', '#db2777', '#7c3aed'];
  const p = Array.from({length: count}, () => ({x: innerWidth / 2, y: innerHeight * .75, vx: (Math.random() - .5) * 16, vy: -8 - Math.random() * 10, s: 4 + Math.random() * 6, r: Math.random() * 6, c: col[Math.random() * 5 | 0]}));
  let f = 0;
  (function tick() {
    g.clearRect(0, 0, c.width, c.height);
    for (const q of p) { q.vy += .35; q.x += q.vx; q.y += q.vy; q.r += .2; g.save(); g.translate(q.x, q.y); g.rotate(q.r); g.fillStyle = q.c; g.globalAlpha = Math.max(0, 1 - f / 90); g.fillRect(-q.s / 2, -q.s / 4, q.s, q.s / 2); g.restore(); }
    if (++f < 90) requestAnimationFrame(tick); else c.remove();
  })();
}
