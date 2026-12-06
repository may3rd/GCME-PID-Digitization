// UI strings in English and Thai. Tags, line numbers, units and data values are never translated.
import {store} from './util.js';

const dicts = {};
let lang = 'en';
const subs = new Set();

export async function initI18n() {
  dicts.en = await fetch('i18n/en.json').then(r => r.json());
  // first visit: follow the browser language (Thai PCs get the Thai UI without having to find the switch)
  const guess = document.documentElement.lang === 'th' || /^th/i.test(navigator.language || '') ? 'th' : 'en';
  await setLang(store.get('lang', guess), false);
}
export async function setLang(l, notify = true) {
  lang = l === 'th' ? 'th' : 'en';
  if (!dicts[lang]) dicts[lang] = await fetch(`i18n/${lang}.json`).then(r => r.json());
  document.documentElement.lang = lang;
  store.set('lang', lang);
  if (notify) subs.forEach(f => f(lang));
}
export const getLang = () => lang;
export const onLang = f => (subs.add(f), () => subs.delete(f));

// t('key', {n: 3}) -> string with {n} filled; falls back to English, then the key
export function t(k, v) {
  const s = dicts[lang]?.[k] ?? dicts.en?.[k] ?? k;
  return v ? s.replace(/\{(\w+)\}/g, (_, x) => v[x] ?? '') : s;
}
