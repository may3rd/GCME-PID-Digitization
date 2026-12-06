// Admin: users and roles.
import {$, avatar, delegate, esc, icon} from '../util.js';
import {t} from '../i18n.js';
import {app} from '../store.js';
import {api} from '../api.js';
import {confirmBox, dialog, invalid} from '../ui/modal.js';
import {toast} from '../ui/toast.js';

let root, users = [];
const ROLES = ['reviewer', 'lead', 'admin'];

export default {
  mount(c) {
    root = document.createElement('div'); root.className = 'page'; c.main.append(root);
    if (app.me.role !== 'admin') { root.innerHTML = `<div class="page-in"><div class="empty"><div class="e-ico">${icon('shield')}</div><h4>${esc(t('ad.denied'))}</h4></div></div>`; return; }
    root.innerHTML = `<div class="page-in"><div class="page-h"><div class="grow"><h2>${esc(t('ad.title'))}</h2><p>${esc(t('ad.sub'))}</p></div>
      <button class="btn primary" data-act="add">${icon('plus')}${esc(t('ad.add'))}</button></div>
      <section class="card" style="padding:0"><div id="ulist"></div></section>
      <section class="card"><div class="card-h"><h4>${esc(t('ad.roles'))}</h4></div><div class="role-cards" id="roles"></div></section></div>`;
    delegate(root, {add: () => edit(), edit: u => edit(users.find(x => x.user === u)), del: u => del(u)});
    root.addEventListener('change', async e => {
      if (!e.target.dataset.role) return;
      try { await api('admin/users', {user: e.target.dataset.role, role: e.target.value}); toast(t('ad.saved'), {kind: 'ok'}); load(); } catch (x) { toast(x.message, {kind: 'err'}); load(); }
    });
    load();
  },
  unmount() { root?.remove(); },
};
async function load() {
  try { users = await api('admin/users'); } catch (e) { return toast(e.message, {kind: 'err'}); }
  $('#roles').innerHTML = ROLES.map((r, i) => `<div class="role-card r${i}"><div class="row between"><b>${esc(t('role.' + r))}</b><span class="chip">${esc(t('ad.nUsers', {n: users.filter(u => u.role === r).length}))}</span></div><p class="small muted">${esc(t('ad.role.' + r))}</p></div>`).join('');
  $('#ulist').innerHTML = `<table class="table"><thead><tr><th>${esc(t('ad.user'))}</th><th>${esc(t('ad.name'))}</th><th>${esc(t('ad.role'))}</th><th></th></tr></thead><tbody>
    ${users.map(u => `<tr><td><span class="row">${avatar(u.name, 'sm')}<span class="mono">${esc(u.user)}</span>${u.user === app.me.user ? `<span class="chip accent">${esc(t('rv.me'))}</span>` : ''}</span></td>
      <td>${esc(u.name)}</td><td><select class="select sm" style="width:auto" data-role="${esc(u.user)}" ${u.user === app.me.user ? 'disabled' : ''}>${ROLES.map(r => `<option value="${r}" ${u.role === r ? 'selected' : ''}>${esc(t('role.' + r))}</option>`).join('')}</select></td>
      <td style="text-align:right"><button class="btn sm ghost" data-act="edit" data-arg="${esc(u.user)}">${icon('edit')}${esc(t('ad.edit'))}</button>
        ${u.user === app.me.user ? '' : `<button class="btn sm ghost danger" data-act="del" data-arg="${esc(u.user)}">${icon('x')}</button>`}</td></tr>`).join('')}</tbody></table>`;
}
async function edit(u) {
  let vals;
  const ok = await dialog({title: u ? t('ad.editTitle', {u: u.user}) : t('ad.add'),
    body: `<label class="field"><span>${esc(t('ad.user'))}</span><input class="input" id="u-user" value="${esc(u?.user || '')}" ${u ? 'disabled' : 'autofocus'} autocomplete="off"></label>
      <label class="field"><span>${esc(t('ad.name'))}</span><input class="input" id="u-name" value="${esc(u?.name || '')}"></label>
      <label class="field"><span>${esc(t('ad.role'))}</span><select class="select" id="u-role">${ROLES.map(r => `<option value="${r}" ${(u?.role || 'reviewer') === r ? 'selected' : ''}>${esc(t('role.' + r))}</option>`).join('')}</select></label>
      <label class="field"><span>${esc(t(u ? 'ad.newPw' : 'ad.pw'))}</span><input class="input" id="u-pw" type="password" autocomplete="new-password" placeholder="${esc(t('ad.pwHint'))}"></label>`,
    actions: [{label: t('common.cancel'), value: null}, {label: t('common.save'), value: true, kind: 'primary'}],
    validate: (_, m) => {
      const user = m.querySelector('#u-user'), pw = m.querySelector('#u-pw');
      if (!user.value.trim()) { invalid(user); return false; }
      if ((!u && pw.value.length < 8) || (pw.value && pw.value.length < 8)) { invalid(pw); return false; }
      vals = {user: user.value.trim(), name: m.querySelector('#u-name').value.trim(), role: m.querySelector('#u-role').value, password: pw.value || undefined};
      return true;
    }});
  if (!ok) return;
  try { await api('admin/users', vals); toast(t('ad.saved'), {kind: 'ok'}); load(); } catch (e) { toast(e.message, {kind: 'err'}); }
}
async function del(u) {
  if (!await confirmBox(t('ad.delTitle', {u}), t('ad.delText'), t('ad.delete'), 'danger solid')) return;
  try { await api('admin/users', {user: u, delete: true}); load(); } catch (e) { toast(e.message, {kind: 'err'}); }
}
