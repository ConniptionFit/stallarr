'use strict';

// --- seeding ------------------------------------------------------------------

const SEEDING_SORTS = {
  tracker: (a, b) =>
    (a.tracker_name || a.tracker).localeCompare(b.tracker_name || b.tracker)
      || a.name.localeCompare(b.name),
  name: (a, b) => a.name.localeCompare(b.name),
  ratio: (a, b) => a.ratio - b.ratio,
  uploaded: (a, b) => b.uploaded - a.uploaded,
  seeding_time: (a, b) => b.seeding_time - a.seeding_time,
};

/** Fetch, then render from the cache — same split as loadTorrents, so the
 *  refresh timer doesn't cost a round trip while you're filtering. */
async function loadSeeding() {
  const data = await api('/seeding');
  state.seeding = Object.values(data.trackers || {}).flat();
  refreshSeedingFilterOptions(state.seeding);
  renderSeeding();
}

function refreshSeedingFilterOptions(rows) {
  const trackers = [...new Set(rows.map((r) => r.tracker_name || r.tracker))]
    .filter(Boolean).sort();
  syncOptions($('#seeding-tracker'), trackers, 'all trackers');
}

function visibleSeeding() {
  const needle = $('#seeding-search').value.trim().toLowerCase();
  const tracker = $('#seeding-tracker').value;
  return (state.seeding || []).filter((r) => {
    if (needle && !r.name.toLowerCase().includes(needle)) return false;
    if (tracker && (r.tracker_name || r.tracker) !== tracker) return false;
    return true;
  }).sort(SEEDING_SORTS[$('#seeding-sort').value] || SEEDING_SORTS.tracker);
}

function renderSeeding() {
  const rows = visibleSeeding();
  const pages = Math.max(Math.ceil(rows.length / PAGE_SIZE), 1);
  state.seedingPage = Math.min(state.seedingPage, pages - 1);
  const page = rows.slice(state.seedingPage * PAGE_SIZE, (state.seedingPage + 1) * PAGE_SIZE);
  const body = $('#seeding-table tbody');

  $('#seeding-count').textContent = rows.length === (state.seeding || []).length
    ? `${rows.length} torrent(s)`
    : `${rows.length} of ${(state.seeding || []).length} torrent(s)`;

  $('#seeding-pager').hidden = pages < 2;
  $('#seeding-page-label').textContent = `page ${state.seedingPage + 1} of ${pages}`;
  $('#seeding-page-prev').disabled = state.seedingPage === 0;
  $('#seeding-page-next').disabled = state.seedingPage >= pages - 1;

  if (!page.length) {
    body.innerHTML = '<tr><td colspan="7" class="empty">Nothing is actively seeding.</td></tr>';
    return;
  }

  // A sub-header row per tracker, inserted whenever it changes — only
  // meaningful under the default tracker sort, since any other sort
  // interleaves trackers and a group heading would misdescribe its rows.
  const grouped = ($('#seeding-sort').value || 'tracker') === 'tracker';
  const html = [];
  let lastTracker = null;
  for (const r of page) {
    if (grouped && r.tracker !== lastTracker) {
      lastTracker = r.tracker;
      html.push(`<tr class="group-row"><td colspan="7">${esc(r.tracker_name || r.tracker)}</td></tr>`);
    }
    html.push(seedingRow(r));
  }
  body.innerHTML = html.join('');
}

function seedingRow(r) {
  const tagPills = (r.tags || [])
    .filter((t) => t.startsWith('stallarr:'))
    .map((t) => `${pill(label(t.replace('stallarr:', '')))}`);
  const notes = [
    r.recently_recovered ? '<span class="pill ok">recovered</span>' : '',
    ...tagPills,
  ].filter(Boolean).join(' ') || '<span class="muted">—</span>';

  const freeleech = r.freeleech === true ? '<span class="pill ok">freeleech</span>'
    : r.freeleech === false ? '<span class="muted">no</span>'
    : '<span class="muted">—</span>';

  return `
    <tr>
      <td class="name">${esc(r.name)}</td>
      <td>${pill(r.tracker_name || r.tracker)}</td>
      <td class="num">${r.ratio.toFixed(2)}</td>
      <td class="num">${bytes(r.uploaded)}</td>
      <td class="num">${duration(r.seeding_time)}</td>
      <td>${freeleech}</td>
      <td>${notes}</td>
    </tr>`;
}

['#seeding-search', '#seeding-tracker', '#seeding-sort'].forEach((sel) => {
  $(sel).addEventListener('input', () => { state.seedingPage = 0; renderSeeding(); });
});
$('#seeding-page-prev').addEventListener('click', () => { state.seedingPage -= 1; renderSeeding(); });
$('#seeding-page-next').addEventListener('click', () => { state.seedingPage += 1; renderSeeding(); });
