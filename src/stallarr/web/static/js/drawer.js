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

  const findings = t.findings || [];
  const primary = findings.length ? primaryFinding(t) : null;
  const status = primary
    ? `<div class="drawer-status ${primary.severity >= 3 ? 'bad' : 'warn'}">
        <strong>${esc(WHY[primary.ailment] || label(primary.ailment))}</strong>
        ${primary.detail ? `<div>${esc(primary.detail)}</div>` : ''}
        ${findings.filter((f) => f !== primary).map((f) =>
          `<div class="muted">Also: ${esc(label(f.ailment))}${f.detail ? `: ${esc(f.detail)}` : ''}</div>`).join('')}
      </div>`
    : '<div class="drawer-status ok"><strong>Nothing wrong with this one.</strong></div>';
  const terminal = primary && primary.ailment === 'unregistered';

  $('#drawer-body').innerHTML = `
    ${status}
    <div class="card-foot">
      ${primary && !terminal ? `<button class="tiny primary" data-repair="${esc(t.infohash)}"
        title="Run the next repair step for this problem now">Try a repair</button>` : ''}
      <button class="tiny" data-ignore="${esc(t.infohash)}"
        title="Stop checking this torrent">Ignore</button>
      ${primary && !terminal ? `<button class="tiny ghost" data-reset="${esc(t.infohash)}"
        title="Forget earlier attempts so repairs start again from the first step">Start over</button>` : ''}
    </div>
    <h3>What stallarr tried</h3>
    <ul class="drawer-history" id="drawer-history"><li class="muted">Loading…</li></ul>
    <details class="drawer-more">
      <summary>Client details</summary>
      <dl class="detail">${rows.map(([k, v]) =>
        `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
    </details>`;
  wireRowActions($('#drawer-body'));
  loadDrawerHistory(t.infohash);
  $('#drawer').classList.remove('hidden');
}

/** This torrent's repair history, newest first. */
async function loadDrawerHistory(infohash) {
  const list = $('#drawer-history');
  let rows = [];
  try { ({ history: rows } = await api(`/history?infohash=${encodeURIComponent(infohash)}&limit=20`)); } catch (err) {
    list.innerHTML = `<li class="muted">${esc(err.message)}</li>`;
    return;
  }
  if (!list.isConnected) return;
  list.innerHTML = rows.length ? rows.map((r) => `
    <li>
      <span class="muted">${ago(r.ts)}</span>
      <span class="${r.ok ? 'ok-text' : 'bad-text'}">${r.ok ? '✓' : '✗'}</span>
      ${esc(label(r.action))}${r.dry_run ? ' <span class="pill warn">dry run</span>' : ''}
      ${r.message ? `<div class="muted">${esc(r.message)}</div>` : ''}
    </li>`).join('') : '<li class="muted">Nothing yet.</li>';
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
