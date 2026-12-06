// First-run welcome: three steps, shown once per user per browser on the review screen.
import {store as ls, esc} from '../util.js';
import {t} from '../i18n.js';
import {dialog} from './modal.js';

export async function welcome(user, go) {
  const k = 'welcome:' + user;
  if (ls.get(k, false)) return;
  ls.set(k, true);
  const steps = [['1', 'J / K'], ['2', 'A'], ['3', 'Ctrl Z']];
  const r = await dialog({title: t('welcome.title'), text: t('welcome.sub'), wide: true,
    body: `<ol class="welcome">${steps.map(([n, key]) => `<li><span class="w-n">${n}</span><div><b>${esc(t('welcome.s' + n))}</b><span class="small muted">${esc(t('welcome.t' + n))}</span></div><kbd>${esc(key)}</kbd></li>`).join('')}</ol>`,
    actions: [{label: t('welcome.later'), value: null}, {label: t('rv.missionGo'), value: true, kind: 'primary'}]});
  if (r) go();
}
