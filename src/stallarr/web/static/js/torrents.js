'use strict';

// --- torrents ---------------------------------------------------------------

$('#only-issues').addEventListener('change', loadTorrents);

const PAGE_SIZE = 100;

const SORTS = {
  severity: (a, b) => b.severity - a.severity || a.name.localeCompare(b.name),
  name: (a, b) => a.name.localeCompare(b.name),
  size: (a, b) => b.size - a.size,
  ratio: (a, b) => a.ratio - b.ratio,
  progress: (a, b) => a.progress - b.progress,
};

/** Fetch, then render from the cache. Split so that the ten-second refresh can
 *  update the data without a filter change costing a round trip. */
async function loadTorrents() {
  const onlyIssues = $('#only-issues').checked;
  const { torrents } = await api(`/torrents?only_issues=${onlyIssues}`);
  state.torrents = torrents;
  refreshTorrentFilterOptions(torrents);
  renderTorrents();
}

/** Populate the tracker and problem dropdowns from what is actually present.
 *  Rebuilt only when the set of values changes, because replacing a <select>'s
 *  options while it is open closes it. */
function refreshTorrentFilterOptions(torrents) {
  const trackers = [...new Set(torrents.map((t) => t.tracker || t.tracker_hosts[0] || ''))]
    .filter(Boolean).sort();
  const ailments = [...new Set(torrents.flatMap((t) => t.findings.map((f) => f.ailment)))].sort();

  syncOptions($('#torrent-tracker'), trackers, 'all trackers');
  // "Show its torrents" on a Trackers card lands here with a site to filter by.
  if (state.pendingTrackerFilter && trackers.includes(state.pendingTrackerFilter)) {
    $('#torrent-tracker').value = state.pendingTrackerFilter;
    state.pendingTrackerFilter = null;
  }
  syncOptions($('#torrent-ailment'), ailments, 'all problems');
}

function syncOptions(select, values, allLabel) {
  const wanted = JSON.stringify(values);
  if (select.dataset.values === wanted) return;
  const current = select.value;
  select.dataset.values = wanted;
  select.innerHTML = `<option value="">${esc(allLabel)}</option>`
    + values.map((v) => `<option value="${esc(v)}">${esc(label(v))}</option>`).join('');
  // Keep the user's choice if it still exists; otherwise fall back to "all"
  // rather than silently filtering by something no longer on screen.
  select.value = values.includes(current) ? current : '';
}

function visibleTorrents() {
  const needle = $('#torrent-search').value.trim().toLowerCase();
  const tracker = $('#torrent-tracker').value;
  const ailment = $('#torrent-ailment').value;

  return (state.torrents || []).filter((t) => {
    if (needle && !t.name.toLowerCase().includes(needle)) return false;
    if (tracker && (t.tracker || t.tracker_hosts[0] || '') !== tracker) return false;
    if (ailment && !t.findings.some((f) => f.ailment === ailment)) return false;
    return true;
  }).sort(SORTS[$('#torrent-sort').value] || SORTS.severity);
}

function renderTorrents() {
  const rows = visibleTorrents();
  const pages = Math.max(Math.ceil(rows.length / PAGE_SIZE), 1);
  // A filter that shrinks the list can strand you past the end.
  state.page = Math.min(state.page, pages - 1);
  const page = rows.slice(state.page * PAGE_SIZE, (state.page + 1) * PAGE_SIZE);
  const body = $('#torrents-table tbody');

  $('#torrents-count').textContent = rows.length === (state.torrents || []).length
    ? `${rows.length} torrent(s)`
    : `${rows.length} of ${(state.torrents || []).length} torrent(s)`;

  $('#torrents-pager').hidden = pages < 2;
  $('#page-label').textContent = `page ${state.page + 1} of ${pages}`;
  $('#page-prev').disabled = state.page === 0;
  $('#page-next').disabled = state.page >= pages - 1;

  if (!page.length) {
    body.innerHTML = '<tr><td colspan="9" class="empty">No torrents match.</td></tr>';
    renderBulkBar();
    return;
  }

  body.innerHTML = page.map(torrentRow).join('');
  wireRowActions(body);
  wireSelection(body);
  renderBulkBar();
}

function torrentRow(t) {
  const notes = t.skipped
    ? clamp(`skipped: ${t.skipped}`)
    : t.findings.map((f) => `${pill(label(f.ailment))}`).join(' ')
      || '<span class="pill ok">healthy</span>';
  const checked = state.selected.has(t.infohash) ? ' checked' : '';
  return `
    <tr>
      <td class="tight"><input type="checkbox" data-select="${esc(t.infohash)}"${checked}></td>
      <td><span class="dot ${SEV[t.severity] || 'ok'}"></span></td>
      <td class="name"><a href="#" data-detail="${esc(t.infohash)}">${esc(t.name)}</a>
          <div class="muted">${bytes(t.size)}</div></td>
      <td>${pill(t.raw_state)}</td>
      <td><div class="bar"><i style="width:${(t.progress * 100).toFixed(1)}%"></i></div>
          <span class="muted">${(t.progress * 100).toFixed(1)}%</span></td>
      <td class="num">${t.ratio.toFixed(2)}</td>
      <td class="text">${t.tracker ? esc(t.tracker) : `<span class="muted">${esc(t.tracker_hosts[0] || '—')}</span>`}</td>
      <td>${notes}</td>
      <td class="actions"><button class="tiny" data-repair="${esc(t.infohash)}">Repair</button></td>
    </tr>`;
}

// --- selection and bulk actions ---------------------------------------------

function wireSelection(root) {
  $$('[data-select]', root).forEach((box) => box.addEventListener('change', () => {
    if (box.checked) state.selected.add(box.dataset.select);
    else state.selected.delete(box.dataset.select);
    renderBulkBar();
  }));
}

function renderBulkBar() {
  const count = state.selected.size;
  $('#bulk-bar').classList.toggle('hidden', !count);
  $('#bulk-count').textContent = `${count} selected`;
  // Reflects only what is on screen, so it cannot claim "all" while filtered.
  const shown = $$('[data-select]').map((b) => b.dataset.select);
  $('#select-page').checked = shown.length > 0 && shown.every((h) => state.selected.has(h));
}

$('#select-page').addEventListener('change', (event) => {
  $$('[data-select]').forEach((box) => {
    box.checked = event.target.checked;
    if (box.checked) state.selected.add(box.dataset.select);
    else state.selected.delete(box.dataset.select);
  });
  renderBulkBar();
});

$('#bulk-clear').addEventListener('click', () => {
  state.selected.clear();
  renderTorrents();
});

$$('[data-bulk]').forEach((btn) => btn.addEventListener('click', async () => {
  const kind = btn.dataset.bulk;
  const hashes = [...state.selected];
  if (!hashes.length) return;
  if (!(await askConfirm(`${label(kind)} ${hashes.length} torrent(s)?`, label(kind)))) return;

  btn.disabled = true;
  let ok = 0;
  let failed = 0;
  // Sequential on purpose: these each hit qBittorrent, and firing a hundred
  // at once is how you get rate-limited by your own client.
  for (const infohash of hashes) {
    try {
      if (kind === 'repair') await api(`/torrents/${infohash}/repair`, { method: 'POST' });
      if (kind === 'reset') await api(`/torrents/${infohash}/reset`, { method: 'POST' });
      if (kind === 'ignore') {
        await api(`/torrents/${infohash}/ignore`, { method: 'POST', body: JSON.stringify({}) });
      }
      ok += 1;
    } catch { failed += 1; }
  }
  btn.disabled = false;
  state.selected.clear();
  toast(`${label(kind)}: ${ok} done${failed ? `, ${failed} failed` : ''}`, failed ? 'bad' : 'good');
  await loadTorrents();
}));

['#torrent-search', '#torrent-tracker', '#torrent-ailment', '#torrent-sort'].forEach((sel) => {
  $(sel).addEventListener('input', () => { state.page = 0; renderTorrents(); });
});
$('#page-prev').addEventListener('click', () => { state.page -= 1; renderTorrents(); });
$('#page-next').addEventListener('click', () => { state.page += 1; renderTorrents(); });
