// Espace photographe : connexion, événements, upload par lots, galerie.
const app = document.getElementById('app');
const $who = document.getElementById('who'), $logout = document.getElementById('logout');

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
}
async function api(path, opts = {}) {
  const r = await fetch('/api' + path, { credentials: 'same-origin', ...opts });
  let data = null; try { data = await r.json(); } catch (_) {}
  if (!r.ok) { const e = new Error((data && (data.detail?.[0]?.msg || data.detail)) || r.statusText); e.status = r.status; throw e; }
  return data;
}
const jpost = (p, body, method = 'POST') => api(p, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const fmtDate = ts => new Date(ts * 1000).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' });
function copy(text, btn) { navigator.clipboard.writeText(text).then(() => { const o = btn.textContent; btn.textContent = 'Copié ✓'; setTimeout(() => btn.textContent = o, 1200); }); }

let pollTimer = null;
function route() {
  clearTimeout(pollTimer);
  const m = location.hash.match(/^#\/event\/(\d+)/);
  api('/me').then(me => {
    $who.textContent = me.name; $logout.classList.remove('hide');
    m ? viewEvent(+m[1]) : viewEvents();
  }).catch(() => { $who.textContent = ''; $logout.classList.add('hide'); viewAuth(); });
}
window.addEventListener('hashchange', route);
$logout.onclick = async () => { await api('/auth/logout', { method: 'POST' }); location.hash = ''; route(); };

// ───────── connexion / inscription
function viewAuth() {
  let mode = 'login';
  const msg = h('div');
  const email = h('input', { type: 'email', id: 'email', autocomplete: 'email' });
  const pw = h('input', { type: 'password', id: 'pw', autocomplete: 'current-password' });
  const name = h('input', { type: 'text', id: 'nm' });
  const nameRow = h('div', { class: 'hide' }, h('label', { for: 'nm' }, 'Nom affiché aux participants'), name);
  const title = h('h2', {}, 'Connexion photographe');
  const submit = h('button', {}, 'Se connecter');
  const toggle = h('button', { class: 'ghost', type: 'button' }, 'Créer un compte');
  toggle.onclick = () => {
    mode = mode === 'login' ? 'register' : 'login';
    title.textContent = mode === 'login' ? 'Connexion photographe' : 'Créer un compte photographe';
    submit.textContent = mode === 'login' ? 'Se connecter' : 'Créer mon compte';
    toggle.textContent = mode === 'login' ? 'Créer un compte' : 'J\'ai déjà un compte';
    nameRow.classList.toggle('hide', mode === 'login');
    pw.autocomplete = mode === 'login' ? 'current-password' : 'new-password';
  };
  const form = h('form', {}, title, h('label', { for: 'email' }, 'E-mail'), email, h('label', { for: 'pw' }, 'Mot de passe (8 caractères min.)'), pw, nameRow, msg, h('p'), h('div', { class: 'row' }, submit, toggle));
  form.onsubmit = async e => {
    e.preventDefault(); msg.replaceChildren();
    try {
      await jpost('/auth/' + mode, { email: email.value, password: pw.value, name: name.value || null });
      route();
    } catch (err) { msg.replaceChildren(h('div', { class: 'msg err' }, err.message)); }
  };
  app.replaceChildren(h('div', { class: 'card', style: 'max-width:440px;margin:40px auto' }, form));
}

// ───────── liste des événements
async function viewEvents() {
  const events = await api('/events');
  const name = h('input', { type: 'text', id: 'en', placeholder: 'Mariage de Léa & Tom' });
  const date = h('input', { type: 'date', id: 'ed' });
  const code = h('input', { type: 'text', id: 'ec', value: Math.random().toString(36).slice(2, 8).toUpperCase() });
  const ret = h('input', { type: 'number', id: 'er', value: 30, min: 1, max: 365 });
  const msg = h('div');
  const form = h('form', {}, h('h3', {}, 'Nouvel événement'),
    h('label', { for: 'en' }, 'Nom'), name, h('div', { class: 'grid2' }, h('div', {}, h('label', { for: 'ed' }, 'Date'), date),
      h('div', {}, h('label', { for: 'er' }, 'Conservation (jours)'), ret)),
    h('label', { for: 'ec' }, 'Code d\'accès participants (laisser vide = lien seul, déconseillé)'), code, msg, h('p'), h('button', {}, 'Créer l\'événement'));
  form.onsubmit = async e => {
    e.preventDefault();
    try { const ev = await jpost('/events', { name: name.value, event_date: date.value || null, retention_days: +ret.value, access_code: code.value }); location.hash = '#/event/' + ev.id; }
    catch (err) { msg.replaceChildren(h('div', { class: 'msg err' }, err.message)); }
  };
  const list = events.length ? events.map(ev => h('a', { href: '#/event/' + ev.id, style: 'text-decoration:none;color:inherit' },
    h('div', { class: 'card row' }, h('div', {}, h('h3', { style: 'margin:0' }, ev.name), h('div', { class: 'muted' }, `${ev.event_date || ''} · ${ev.photos} photos · ${ev.faces} visages · ${ev.searches} recherches`)),
      h('span', { class: 'sp' }), h('span', { class: 'muted' }, 'expire le ' + fmtDate(ev.expires_at))))) : [h('p', { class: 'muted' }, 'Aucun événement pour le moment.')];
  app.replaceChildren(h('div', { class: 'grid2' }, h('div', {}, h('h2', {}, 'Mes événements'), ...list), h('div', { class: 'card' }, form)));
}

// ───────── détail d'un événement
async function viewEvent(id) {
  let ev;
  try { ev = await api('/events/' + id); } catch (e) { location.hash = ''; return; }
  const link = location.origin + '/e/' + ev.token;
  const $stats = h('div', { class: 'stats' });
  const $grid = h('div', { class: 'photos' });
  const $prog = h('div', { class: 'hide' }), $bar = h('i'), $progTxt = h('div', { class: 'muted' });
  $prog.append(h('div', { class: 'bar' }, $bar), $progTxt);
  const $report = h('div');
  const input = h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp', multiple: true, class: 'hide' });
  const drop = h('div', { class: 'drop' }, h('div', { style: 'font-size:34px' }, '📸'), h('b', {}, 'Glissez vos photos ici ou cliquez pour choisir'), h('div', { class: 'muted' }, 'JPEG, PNG, WebP · envoi par lots · les doublons sont ignorés'));
  drop.onclick = () => input.click();
  ['dragenter', 'dragover'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', e => upload([...e.dataTransfer.files]));
  input.onchange = () => { upload([...input.files]); input.value = ''; };

  function sendBatch(batch, onProgress) {
    return new Promise((resolve, reject) => {
      const fd = new FormData(); batch.forEach(f => fd.append('files', f));
      const x = new XMLHttpRequest(); x.open('POST', `/api/events/${id}/photos`);
      x.upload.onprogress = e => e.lengthComputable && onProgress(e.loaded);
      x.onload = () => { try { const j = JSON.parse(x.responseText); x.status < 300 ? resolve(j.results) : reject(new Error(j.detail || x.statusText)); } catch (e) { reject(e); } };
      x.onerror = () => reject(new Error('Erreur réseau'));
      x.send(fd);
    });
  }
  async function upload(files) {
    files = files.filter(f => /^image\//.test(f.type) || /\.(jpe?g|png|webp)$/i.test(f.name));
    if (!files.length) return;
    $prog.classList.remove('hide');
    const total = files.reduce((s, f) => s + f.size, 0); let done = 0, ok = 0; const rejected = [];
    for (let i = 0; i < files.length; i += 5) {
      const batch = files.slice(i, i + 5), bsize = batch.reduce((s, f) => s + f.size, 0);
      try {
        const res = await sendBatch(batch, loaded => { const p = (done + Math.min(loaded, bsize)) / total; $bar.style.width = (p * 100) + '%'; });
        res.forEach(r => r.ok ? ok++ : rejected.push(`${r.name} : ${r.reason}`));
      } catch (e) { batch.forEach(f => rejected.push(`${f.name} : ${e.message}`)); }
      done += bsize; $bar.style.width = (done / total * 100) + '%';
      $progTxt.textContent = `${Math.min(i + 5, files.length)} / ${files.length} fichiers envoyés`;
      refresh();
    }
    $progTxt.textContent = `${ok} photo(s) envoyée(s)${rejected.length ? `, ${rejected.length} refusée(s)` : ''}. L'indexation des visages continue en arrière-plan.`;
    $report.replaceChildren(...(rejected.length ? [h('div', { class: 'msg err' }, h('b', {}, 'Refusées :'), h('ul', {}, ...rejected.slice(0, 20).map(r => h('li', {}, r))))] : []));
    refresh();
  }

  async function refresh() {
    clearTimeout(pollTimer);
    try {
      ev = await api('/events/' + id);
      const photos = await api(`/events/${id}/photos?limit=300`);
      $stats.replaceChildren(...[['Photos', ev.photos], ['Indexées', ev.done], ['Visages', ev.faces], ['Recherches', ev.searches]].map(([l, v]) => h('div', { class: 'stat' }, h('b', {}, v), l)),
        ev.pending ? h('div', { class: 'stat' }, h('b', {}, h('span', { class: 'spin' })), `${ev.pending} en cours`) : null,
        ev.errors ? h('div', { class: 'stat' }, h('b', { class: 'err' }, ev.errors), h('button', { class: 'small ghost', onclick: async () => { await api(`/events/${id}/retry`, { method: 'POST' }); refresh(); } }, 'Relancer')) : null,
        ev.reported ? h('div', { class: 'stat' }, h('b', { style: 'color:#b99bff' }, ev.reported), 'signalées') : null);
      $grid.replaceChildren(...photos.map(p => {
        const tag = p.hidden ? h('span', { class: 'tag hidden' }, 'Signalée') : p.status === 'pending' ? h('span', { class: 'tag pending' }, 'Analyse…') : p.status === 'error' ? h('span', { class: 'tag error', title: p.error || '' }, 'Erreur') : h('span', { class: 'tag' }, `${p.n_faces} visage${p.n_faces > 1 ? 's' : ''}`);
        const acts = h('div', { class: 'acts' });
        if (p.hidden) acts.append(h('button', { class: 'small', onclick: async () => { await api(`/events/${id}/photos/${p.id}/restore`, { method: 'POST' }); refresh(); } }, 'Rétablir'));
        acts.append(h('button', { class: 'small danger', title: 'Supprimer', onclick: async () => { if (confirm('Supprimer cette photo ?')) { await api(`/events/${id}/photos/${p.id}`, { method: 'DELETE' }); refresh(); } } }, '🗑'));
        const img = h('img', { loading: 'lazy', alt: p.filename, src: `/api/events/${id}/photos/${p.id}/thumb?v=${p.status}` });
        img.onclick = () => lightbox(img.src);
        return h('div', { class: 'ph' }, img, tag, acts);
      }));
    } catch (_) {}
    if (ev && ev.pending > 0) pollTimer = setTimeout(refresh, 2000);
  }

  const copyLink = h('button', { class: 'small' }, 'Copier'); copyLink.onclick = () => copy(link, copyLink);
  const copyCode = h('button', { class: 'small' }, 'Copier'); copyCode.onclick = () => copy(ev.access_code, copyCode);
  const del = h('button', { class: 'danger small' }, 'Supprimer l\'événement');
  del.onclick = async () => { if (confirm('Supprimer définitivement l\'événement, toutes ses photos et les données faciales ?')) { await api('/events/' + id, { method: 'DELETE' }); location.hash = ''; } };

  app.replaceChildren(
    h('div', { class: 'row' }, h('a', { href: '#' }, '← Mes événements'), h('span', { class: 'sp' }), del),
    h('h2', { style: 'margin-top:10px' }, ev.name, h('span', { class: 'muted', style: 'font-size:16px;font-weight:400' }, ev.event_date ? ' · ' + ev.event_date : '')),
    h('div', { class: 'card' }, h('b', {}, 'À partager avec les participants'),
      h('label', {}, 'Lien'), h('div', { class: 'copybox' }, h('span', {}, link), copyLink),
      ev.access_code ? [h('label', {}, 'Code d\'accès'), h('div', { class: 'copybox' }, h('span', {}, ev.access_code), copyCode)] : h('div', { class: 'msg info' }, 'Cet événement n\'a pas de code : toute personne possédant le lien peut lancer une recherche.'),
      h('p', { class: 'muted' }, `Les photos et données faciales seront supprimées automatiquement le ${fmtDate(ev.expires_at)}.`)),
    $stats,
    h('div', { class: 'card' }, drop, input, $prog, $report),
    $grid);
  refresh();
}

function lightbox(src) {
  const m = h('div', { class: 'modal' }, h('img', { src }));
  m.onclick = () => m.remove(); document.body.append(m);
}

route();
