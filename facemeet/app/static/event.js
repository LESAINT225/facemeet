// Page participant : selfie (caméra ou fichier) → recherche → sélection → téléchargement.
const token = location.pathname.split('/').pop();
const $ = id => document.getElementById(id);
const api = p => '/api/public/events/' + token + p;
let info = null, ticket = null, stream = null;
const selfies = []; // {blob, url}

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') el.className = v; else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid != null) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
}
function show(id, on = true) { $(id).classList.toggle('hide', !on); }
function showError(msg) { $('error').textContent = msg; show('error', !!msg); }

async function init() {
  const r = await fetch(api(''));
  show('loading', false);
  if (!r.ok) return show('notfound');
  info = await r.json();
  $('title').textContent = info.name;
  $('subtitle').textContent = [info.event_date, 'par ' + info.photographer, info.photos + ' photos'].filter(Boolean).join(' · ');
  document.title = info.name + ' — vos photos';
  show('codeBox', info.needs_code);
  show('step1');
}

// ───── selfies
function addSelfie(blob) {
  if (selfies.length >= 3) return;
  selfies.push({ blob, url: URL.createObjectURL(blob) });
  renderSelfies();
}
function renderSelfies() {
  $('selfies').replaceChildren(...selfies.map((s, i) => h('div', { class: 's' }, h('img', { src: s.url, alt: 'selfie ' + (i + 1) }),
    h('button', { class: 'danger', title: 'Retirer', onclick: () => { URL.revokeObjectURL(s.url); selfies.splice(i, 1); renderSelfies(); } }, '×'))));
  updateSearchBtn();
}
function updateSearchBtn() { $('searchBtn').disabled = !(selfies.length && $('consent').checked); }
$('consent').onchange = updateSearchBtn;

async function openCam() {
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 960 } }, audio: false });
    $('video').srcObject = stream; await $('video').play();
    show('camBox'); show('snapBtn'); $('camBtn').textContent = 'Fermer la caméra';
  } catch (e) { showError('Caméra inaccessible. Autorisez-la dans votre navigateur ou utilisez « Choisir une image ».'); }
}
function closeCam() {
  if (stream) stream.getTracks().forEach(t => t.stop()); stream = null;
  show('camBox', false); show('snapBtn', false); $('camBtn').textContent = '📷 Ouvrir la caméra';
}
$('camBtn').onclick = () => { showError(''); stream ? closeCam() : openCam(); };
$('snapBtn').onclick = () => {
  const v = $('video'), c = $('canvas'); c.width = v.videoWidth; c.height = v.videoHeight;
  c.getContext('2d').drawImage(v, 0, 0); // image non miroir, comme la caméra la voit
  c.toBlob(b => { addSelfie(b); if (selfies.length >= 3) closeCam(); }, 'image/jpeg', 0.92);
};
$('fileBtn').onclick = () => $('file').click();
$('file').onchange = e => { [...e.target.files].slice(0, 3 - selfies.length).forEach(addSelfie); e.target.value = ''; };

// ───── recherche
$('searchBtn').onclick = async () => {
  showError('');
  const btn = $('searchBtn'); btn.disabled = true; btn.replaceChildren(h('span', { class: 'spin' }), ' Recherche en cours…');
  const fd = new FormData();
  selfies.forEach((s, i) => fd.append('selfies', s.blob, `selfie${i}.jpg`));
  fd.append('consent', $('consent').checked ? 'true' : 'false');
  if (info.needs_code) fd.append('code', $('code').value);
  try {
    const r = await fetch(api('/search'), { method: 'POST', body: fd });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail?.[0]?.msg || j.detail || 'Erreur');
    closeCam();
    // les selfies sont supprimés côté navigateur dès que la recherche est terminée
    selfies.splice(0).forEach(s => URL.revokeObjectURL(s.url)); renderSelfies();
    showResults(j);
  } catch (e) { showError(e.message); }
  btn.textContent = 'Trouver mes photos'; updateSearchBtn();
};

// ───── résultats
const selected = new Set();
function showResults(res) {
  ticket = res.ticket; selected.clear();
  show('step1', false); show('step2');
  const n = res.photos.length;
  $('resTitle').textContent = n ? `${n} photo${n > 1 ? 's' : ''} trouvée${n > 1 ? 's' : ''}` : 'Aucune photo trouvée';
  $('resHint').textContent = n
    ? `Résultats valables ${res.ttl_hours} h. Cliquez une photo pour l'agrandir. Un visage vous est mal attribué ? Utilisez « Signaler » pour retirer la photo.`
    : 'Les photos sont peut-être encore en cours d\'envoi par le photographe : réessayez plus tard, ou avec un selfie plus net / d\'autres angles.';
  show('resBar', n > 0);
  $('results').replaceChildren(...res.photos.map(p => {
    const tile = h('div', { class: 'ph' });
    const src = `${api('/photos/' + p.id + '/thumb')}?t=${encodeURIComponent(ticket)}`;
    const img = h('img', { src, alt: p.filename, loading: 'lazy' });
    img.onclick = () => { const m = h('div', { class: 'modal' }, h('img', { src })); m.onclick = () => m.remove(); document.body.append(m); };
    const chk = h('input', { type: 'checkbox', class: 'chk', 'aria-label': 'Sélectionner' });
    chk.onchange = () => { chk.checked ? selected.add(p.id) : selected.delete(p.id); tile.classList.toggle('sel', chk.checked); updateSel(res.photos.length); };
    tile.dataset.id = p.id; tile.chk = chk;
    const dl = h('a', { class: 'btn small', href: `${api('/photos/' + p.id + '/download')}?t=${encodeURIComponent(ticket)}`, download: '', title: 'Télécharger' }, '⬇');
    dl.style.padding = '6px 10px'; dl.style.fontSize = '13px';
    const rep = h('button', { class: 'small ghost', title: 'Signaler cette photo / demander son retrait', onclick: async () => {
      if (!confirm('Signaler cette photo ? Elle sera retirée des recherches et soumise à la vérification du photographe.')) return;
      const f = new FormData(); f.append('t', ticket);
      const r = await fetch(api('/photos/' + p.id + '/report'), { method: 'POST', body: f });
      if (r.ok) { tile.remove(); selected.delete(p.id); updateSel(res.photos.length); }
    } }, '⚑');
    tile.append(img, chk, h('div', { class: 'acts' }, rep, dl));
    return tile;
  }));
  updateSel(n);
  window.scrollTo(0, 0);
}
function updateSel() {
  $('selCount').textContent = selected.size ? `${selected.size} sélectionnée(s)` : '';
  const total = $('results').children.length;
  $('dlBtn').disabled = total === 0;
  $('dlBtn').textContent = selected.size ? `⬇ Télécharger la sélection (${selected.size})` : `⬇ Tout télécharger (${total})`;
}
$('selAll').onclick = () => {
  const tiles = [...$('results').children], all = selected.size !== tiles.length;
  tiles.forEach(t => { t.chk.checked = all; t.classList.toggle('sel', all); all ? selected.add(+t.dataset.id) : selected.delete(+t.dataset.id); });
  updateSel();
};
$('dlBtn').onclick = () => { // soumission de formulaire native : le navigateur gère le téléchargement du ZIP en flux
  const f = $('zipForm'); f.action = api('/download');
  f.elements.t.value = ticket;
  f.elements.ids.value = selected.size ? [...selected].join(',') : [...$('results').children].map(t => t.dataset.id).join(',');
  f.submit();
};
$('again').onclick = () => { show('step2', false); show('step1'); };

init();
