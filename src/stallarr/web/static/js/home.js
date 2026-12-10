'use strict';

// --- home: what needs you ------------------------------------------------------
//
// The first screen answers one question: which torrents need me, and what do I
// press? Every problem torrent appears once, in the first group that claims it,
// with a sentence saying what is wrong and the buttons that can act on it. The
// tiles, trends and per-tracker tables that used to fill this page are still
// here, folded under "All numbers" below the queue.

/** What is wrong, in a sentence. The finding's own detail (an announce
 *  message, a client error) goes underneath it. */
const WHY = {
  hit_and_run_risk: 'The site says you still owe seeding on this.',
  unregistered: 'The site no longer has this torrent.',
  missing_files: 'qBittorrent cannot find its files on disk.',
  client_error: 'qBittorrent reports an error on it.',
  tracker_auth: 'The tracker rejected your passkey.',
  tracker_account: 'The site refuses your account or client.',
  tracker_down: 'The tracker is not answering.',
  not_announcing: 'It is not announcing to the tracker.',
  stalled_download: 'The download has stopped receiving data.',
  stalled_upload: 'Peers want it, but nothing is uploading.',
  unexpectedly_paused: 'It was stopped, and not by you.',
  in_moderation: 'The site is holding it in moderation. This clears by itself.',
};

/** Failures retrying cannot fix: the site or the disk has to change first. */
const FAILED = new Set(['unregistered', 'missing_files', 'client_error', 'tracker_auth', 'tracker_account']);

/** In order: a torrent goes in the first group whose test it passes. Hit-and-run
 *  comes first because it costs the account, not just one torrent. */
const HOME_GROUPS = [
  {
    id: 'hnr',
    title: 'Hit-and-run risk',
    blurb: 'A site says you still owe seeding on these.',
    chip: 'hit-and-run risk',
    cls: 'bad',
    test: (item) => item.findings.some((f) => f.ailment === 'hit_and_run_risk'),
  },
  {
    id: 'failed',
    title: 'Failed',
    blurb: 'Deleted on the site, rejected, or missing data. Retrying will not fix these.',
    chip: 'failed',
    cls: 'bad',
    test: (item) => FAILED.has(primaryFinding(item).ailment),
  },
  {
    id: 'stuck',
    title: 'Stuck',
    blurb: 'Downloads with no data, and seeds a tracker is not answering for. stallarr retries these on its own.',
    chip: 'stuck',
    cls: 'warn',
    test: () => true,
  },
];

const HOME_ROWS = 5;

const capitalise = (text) => String(text || '').replace(/^./, (c) => c.toUpperCase());

/** A tracker's display name, falling back to its id. */
function trackerName(id) {
  const t = ((state.lastStatus || {}).trackers || {})[id];
  return (t && t.name) || id;
}

/** The finding that decides the row: hit-and-run first, then the most severe. */
function primaryFinding(item) {
  const hnr = item.findings.find((f) => f.ailment === 'hit_and_run_risk');
  if (hnr) return hnr;
  return [...item.findings].sort((a, b) => (b.severity || 0) - (a.severity || 0))[0]
    || { ailment: '', detail: '' };
}

/** Split the scan's issues into the groups above, adding the debts that match
 *  no torrent in the client to the hit-and-run group. */
function homeGroups(status) {
  const groups = HOME_GROUPS.map((g) => ({ ...g, rows: [] }));
  for (const item of status.issues || []) {
    groups.find((g) => g.test(item)).rows.push({ kind: 'torrent', item });
  }
  for (const debt of status.seeding_unmatched || []) {
    groups[0].rows.push({ kind: 'missing', debt });
  }
  return groups;
}

/** Torrents a repair can be tried on: not failed, and in the client. */
function safeRepairTargets(groups) {
  return groups
    .filter((g) => g.id !== 'failed')
    .flatMap((g) => g.rows)
    .filter((r) => r.kind === 'torrent')
    .map((r) => r.item);
}

function renderHome(status) {
  const groups = homeGroups(status);
  const total = groups.reduce((n, g) => n + g.rows.length, 0);
  renderHomeHero(status, groups, total);
  renderHomeTiles(status);
  const condemned = new Map((status.condemned || []).map((r) => [r.infohash, r]));
  const dead = new Map((status.dead_downloads || []).map((r) => [r.infohash, r]));
  $('#home-queue').innerHTML = groups
    .filter((g) => g.rows.length)
    .map((g) => homeGroupCard(g, condemned, dead))
    .join('');
  wireHomeActions($('#home-queue'));
}

function renderHomeHero(status, groups, total) {
  const scan = status.last_scan || {};
  const trackers = Object.values(status.trackers || {});
  const answering = trackers.filter((t) => t.ok).length;
  const client = status.client || {};
  $('#home-scanline').textContent = [
    scan.finished_at ? `Last scan ${ago(scan.finished_at)}` : 'No scan yet',
    `${scan.total ?? 0} torrents checked`,
    client.connected ? 'qBittorrent connected' : 'qBittorrent not connected',
    trackers.length ? `${answering} of ${trackers.length} tracker sites answering` : '',
  ].filter(Boolean).join(' · ');

  const title = $('#home-title');
  title.textContent = total
    ? `${total} torrent${total === 1 ? '' : 's'} need${total === 1 ? 's' : ''} you`
    : (scan.finished_at ? 'Nothing needs you' : 'Waiting for the first scan');
  $('#home-hero').classList.toggle('all-clear', !total && !!scan.finished_at);

  $('#home-chips').innerHTML = groups
    .filter((g) => g.rows.length)
    .map((g) => `<a href="#home-group-${g.id}" class="pill ${g.cls}">${g.rows.length} ${esc(g.chip)}</a>`)
    .join('');

  const targets = safeRepairTargets(groups);
  const bulk = $('#home-repair-all');
  bulk.hidden = !targets.length;
  bulk.textContent = `Try a repair on ${targets.length}`;
  bulk.dataset.count = targets.length;
  $('#home-repair-note').hidden = !targets.length;
  $('#home-repair-note').textContent = status.recovery && status.recovery.dry_run
    ? 'Dry run is on: this records what each repair would do and changes nothing.'
    : 'Runs the next repair step on each. Nothing is deleted.';
}

function renderHomeTiles(status) {
  const scan = status.last_scan || {};
  const lib = status.library || {};
  const seeding = status.seeding || {};
  const repairs = status.repairs || {};
  const days = repairs.window_days ?? 7;
  const owed = (seeding.outstanding || 0) + (status.seeding_unmatched || []).length;
  const watched = (scan.total ?? 0) - (scan.skipped ?? 0);
  const tiles = [
    {
      label: 'Seeding owed', value: `${owed}`, cls: owed ? 'crit' : 'ok',
      sub: owed ? 'torrents a site says you owe' : 'no site lists a debt',
      hint: 'Torrents a tracker site lists as still owing seeding time, including any that are no longer in your client. Only sites that publish this list count.',
    },
    {
      label: 'Healthy', value: `${scan.healthy ?? 0}`, cls: 'ok',
      sub: `of ${watched} checked at the last scan`,
      hint: 'Torrents with nothing wrong at the last scan. Idle seeds count as healthy: nobody downloading them is normal.',
    },
    {
      label: 'Uploading now', value: rate(lib.upspeed || 0),
      sub: `${lib.uploading ?? 0} of ${lib.seeding ?? 0} seeding torrents`,
      hint: 'Combined upload speed, and how many seeding torrents were sending data, at the last scan.',
    },
    {
      label: 'Recovered', value: `${repairs.recovered ?? 0}`, cls: repairs.recovered ? 'ok' : '',
      sub: `back to healthy after a repair · ${days}d`,
      hint: `Torrents that were sick and came back healthy after stallarr acted on them, in the last ${days} days.`,
    },
  ];
  $('#home-tiles').innerHTML = tiles.map((t) => `
    <div class="glass stat ${t.cls || ''}" title="${esc(t.hint)}">
      <div class="value">${esc(t.value)}</div>
      <div class="label">${esc(t.label)}</div>
      <div class="sub">${esc(t.sub)}</div>
    </div>`).join('');
}

function homeGroupCard(group, condemned, dead) {
  const expanded = (state.homeExpanded || {})[group.id];
  const rows = expanded ? group.rows : group.rows.slice(0, HOME_ROWS);
  const more = group.rows.length - rows.length;
  return `
    <section class="glass card home-group" id="home-group-${group.id}">
      <div class="card-head">
        <h2>${esc(group.title)} <span class="pill ${group.cls}">${group.rows.length}</span></h2>
        <span class="muted">${esc(group.blurb)}</span>
      </div>
      <div class="table-wrap">
        <table class="queue">
          <thead><tr><th>Torrent</th><th>Tracker</th><th>What's wrong</th><th>What you can do</th></tr></thead>
          <tbody>${rows.map((r) => (r.kind === 'missing'
            ? homeMissingRow(r.debt)
            : homeTorrentRow(r.item, condemned.get(r.item.infohash), dead.get(r.item.infohash)))).join('')}</tbody>
        </table>
      </div>
      ${more > 0 || expanded ? `<button class="ghost tiny" data-home-toggle="${group.id}">${
        expanded ? 'Show fewer' : `Show all ${group.rows.length}`}</button>` : ''}
    </section>`;
}

function homeTorrentRow(item, condemned, dead) {
  const primary = primaryFinding(item);
  const others = item.findings.filter((f) => f !== primary);
  let note = primary.detail || '';
  if (condemned) note = `Queued for removal: ${condemned.status}.`;
  else if (dead) note = `No data for ${Math.round(dead.idle_hours)}h. ${capitalise(dead.status)}.`;

  const name = esc(item.name);
  const buttons = [];
  if (condemned) {
    buttons.push(`<button class="tiny primary" data-keep="${esc(item.infohash)}" data-name="${name}"
      title="Never remove this torrent automatically. It is added to the ignore list.">Keep</button>`);
  } else if (primary.ailment !== 'unregistered') {
    buttons.push(`<button class="tiny primary" data-repair="${esc(item.infohash)}"
      title="Run the next repair step for this problem now">Try a repair</button>`);
  }
  buttons.push(`<button class="tiny" data-ignore="${esc(item.infohash)}"
    title="Stop checking this torrent. Undo it from the torrent's details.">Ignore</button>`);
  if (primary.ailment !== 'unregistered') {
    buttons.push(`<button class="tiny ghost" data-reset="${esc(item.infohash)}"
      title="Forget earlier attempts so repairs start again from the first step">Start over</button>`);
  }

  return `
    <tr>
      <td class="name">
        <a href="#" data-detail="${esc(item.infohash)}">${name}</a>
        <div class="muted">${bytes(item.size)} · ratio ${ratioText(item.ratio)}${
          item.progress < 1 ? ` · ${pct(item.progress)} done` : ''}</div>
      </td>
      <td>${item.tracker ? pill(trackerName(item.tracker)) : '<span class="muted">unknown</span>'}</td>
      <td class="text">
        <div>${esc(WHY[primary.ailment] || label(primary.ailment))}</div>
        ${note ? clamp(note) : ''}
        ${others.length ? `<div class="muted">Also: ${others.map((f) => esc(label(f.ailment))).join(', ')}</div>` : ''}
      </td>
      <td class="actions">${buttons.join(' ')}</td>
    </tr>`;
}

function homeMissingRow(debt) {
  const auto = state.config && state.config.recovery && state.config.recovery.redownload_missing;
  return `
    <tr>
      <td class="name">${esc(debt.name)}<div class="muted">not in your client</div></td>
      <td>${pill(trackerName(debt.tracker))}</td>
      <td class="text">
        <div>Owed, but the torrent is gone from qBittorrent.</div>
        ${clamp(debt.detail || '')}
      </td>
      <td class="muted text">${auto
        ? 'stallarr re-downloads these on its own, a few per scan.'
        : 'Turn on “Re-add torrents the tracker wants seeded” in Settings to fetch it back.'}</td>
    </tr>`;
}

function wireHomeActions(root) {
  wireRowActions(root);
  $$('[data-keep]', root).forEach((btn) => btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      const res = await api(`/condemned/${btn.dataset.keep}/keep`, {
        method: 'POST',
        body: JSON.stringify({ name: btn.dataset.name }),
      });
      toast(res.detail, 'good');
    } catch (err) { toast(err.message, 'bad'); }
    refresh();
  }));
  $$('[data-home-toggle]', root).forEach((btn) => btn.addEventListener('click', () => {
    state.homeExpanded = state.homeExpanded || {};
    const id = btn.dataset.homeToggle;
    state.homeExpanded[id] = !state.homeExpanded[id];
    refresh();
  }));
}

$('#home-repair-all').addEventListener('click', async (event) => {
  const btn = event.currentTarget;
  const status = state.lastStatus || {};
  const targets = safeRepairTargets(homeGroups(status));
  if (!targets.length) return;
  const dry = status.recovery && status.recovery.dry_run;
  const ok = await askConfirm(
    `Run the next repair step on ${targets.length} torrent(s)? ${dry
      ? 'Dry run is on, so this only records what would happen.'
      : 'This reannounces, resumes or rechecks. Nothing is deleted.'}`,
    'Run repairs',
  );
  if (!ok) return;
  btn.disabled = true;
  let done = 0;
  let failed = 0;
  for (const item of targets) {
    try {
      const res = await api(`/torrents/${item.infohash}/repair`, { method: 'POST' });
      if (res.ok) done += 1; else failed += 1;
    } catch { failed += 1; }
  }
  btn.disabled = false;
  toast(`${done} repair(s) run${failed ? `, ${failed} skipped (cooling down, exhausted or failed)` : ''}`,
    failed && !done ? 'bad' : 'good');
  refresh();
});

/** The last few things stallarr did, so "it fixed this on its own" is visible
 *  without opening Activity. */
async function loadHomeRecent() {
  let rows = [];
  try { ({ history: rows } = await api('/history?limit=6')); } catch { return; }
  $('#home-recent').hidden = !rows.length;
  $('#home-recent-list').innerHTML = rows.map((r) => `
    <li>
      <span class="${r.ok ? 'ok-text' : 'bad-text'}" aria-label="${r.ok ? 'succeeded' : 'failed'}">${r.ok ? '✓' : '✗'}</span>
      <span class="muted">${ago(r.ts)}</span>
      ${esc(label(r.action))}${r.dry_run ? ' <span class="pill warn">dry run</span>' : ''}
      on <a href="#" data-detail="${esc(r.infohash)}">${esc(r.name || r.infohash.slice(0, 10))}</a>
      ${r.message ? `<span class="muted">· ${esc(r.message)}</span>` : ''}
    </li>`).join('');
}

// "All numbers" stays open or closed across visits.
(() => {
  const more = $('#home-more');
  try { more.open = localStorage.getItem('stallarr-home-more') === 'open'; } catch { /* ignore */ }
  more.addEventListener('toggle', () => {
    try { localStorage.setItem('stallarr-home-more', more.open ? 'open' : 'closed'); } catch { /* ignore */ }
    if (more.open) refresh();
  });
})();
