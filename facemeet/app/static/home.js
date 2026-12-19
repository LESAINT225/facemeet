document.getElementById('go').onclick = () => {
  const v = document.getElementById('link').value.trim();
  const m = v.match(/\/e\/([\w-]+)/) || v.match(/^([\w-]{6,})$/);
  if (!m) { const e = document.getElementById('err'); e.textContent = 'Lien ou code non reconnu.'; e.classList.remove('hide'); return; }
  location.href = '/e/' + m[1];
};
document.getElementById('link').addEventListener('keydown', e => { if (e.key === 'Enter') document.getElementById('go').click(); });
