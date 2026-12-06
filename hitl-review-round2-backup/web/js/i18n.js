// UI strings in English and Thai. Tags, line numbers, units and data values are never translated.
import {store} from './util.js';

const dicts = {};
let lang = 'en';
const subs = new Set();

export async function initI18n() {
  // first visit: follow the browser language (Thai PCs get the Thai UI without having to find the switch)
  const guess = document.documentElement.lang === 'th' || /^th\b/i.test(navigator.language || '') ? 'th' : 'en';
  const l = store.get('lang', guess) === 'th' ? 'th' : 'en';
  const get = x => fetch(`i18n/${x}.json`).then(r => r.json());
  [dicts.en, dicts.th] = await Promise.all([get('en'), l === 'th' ? get('th') : undefined]);   // both at once, not one after the other
  await setLang(l, false);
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
