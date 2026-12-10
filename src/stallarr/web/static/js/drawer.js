'use strict';

// --- detail drawer ------------------------------------------------------------

function openDrawer(infohash) {
  const t = (state.torrents || []).find((x) => x.infohash === infohash)
    || (state.issues || []).find((x) => x.infohash === infohash);
  if (!t) return;

  $('#drawer-title').textContent = t.name;
  const rows = [
    ['Infohash', t.infohash],
    ['State', `${t.raw_state}${t.skipped ? ` (skipped: ${t.skipped})` : ''}`],
    ['Size', bytes(t.size)],
    ['Progress', `${((t.progress || 0) * 100).toFixed(1)}%`],
    ['Ratio', (t.ratio ?? 0).toFixed(2)],
    ['Tracker', t.tracker || (t.tracker_hosts || []).join(', ') || 'unmatched'],
    ['Announce hosts', (t.tracker_hosts || []).join(', ') || '—'],
    ['Category', t.category || '—'],
    ['Tags', (t.tags || []).join(', ') || '—'],
  ];

  const findings = (t.findings || []).map((f) => `
    <div class="finding">
      ${pill(label(f.ailment))}
      <span class="muted">${esc(f.detail)}</span>
    </div>`).join('') || '<p class="muted">Nothing wrong with this one.</p>';

  $('#drawer-body').innerHTML = `
    <dl class="detail">${rows.map(([k, v]) =>
      `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
    <h3>Findings</h3>${findings}
    <div class="card-foot">
      <button class="tiny" data-repair="${esc(t.infohash)}">Repair</button>
      <button class="tiny" data-reset="${esc(t.infohash)}">Reset ladder</button>
      <button class="tiny" data-ignore="${esc(t.infohash)}">Ignore</button>
    </div>`;
  wireRowActions($('#drawer-body'));
  $('#drawer').classList.remove('hidden');
}

const closeDrawer = () => $('#drawer').classList.add('hidden');
$('#drawer-close').addEventListener('click', closeDrawer);
$('#drawer').addEventListener('click', (e) => { if (e.target.id === 'drawer') closeDrawer(); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawer(); });

document.addEventListener('click', (event) => {
  const link = event.target.closest('[data-detail]');
  if (!link) return;
  event.preventDefault();
  openDrawer(link.dataset.detail);
});
