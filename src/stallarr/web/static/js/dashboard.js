'use strict';

// --- dashboard --------------------------------------------------------------

/** One refresh at a time. The timer fires every ten seconds whatever happens,
 *  so a slow qBittorrent or tracker used to stack refreshes on top of each
 *  other, each re-rendering the page under the one before. A request made
 *  while one is running (a tab click, say) is queued and runs once after it. */
let refreshing = null;
let refreshQueued = false;

function refresh() {
  if (refreshing) {
    refreshQueued = true;
    return refreshing;
  }
  refreshing = refreshOnce().finally(() => {
    refreshing = null;
    if (refreshQueued) {
      refreshQueued = false;
      refresh();
    }
  });
  return refreshing;
}

/** The timer's refresh: nothing while the browser tab is in the background.
 *  Every refresh asks qBittorrent for its whole torrent list on the Torrents
 *  and Seeding tabs; a dashboard left open in a hidden tab did that all day. */
function tick() {
  if (document.hidden) return;
  // Rebuilding a table under the pointer or the keyboard loses selection and
  // focus and moves rows (X-08). Skip while someone is using one.
  const active = document.activeElement;
  const inTable = active && active.closest
    && active.closest('table, #plugin-detail, #settings-form, .modal');
  if (inTable || document.querySelector('table:hover, .modal')) return;
  // Torrents and Seeding sweep the whole client: every third tick (30 s).
  state.ticks = (state.ticks || 0) + 1;
  if (['torrents', 'seeding'].includes(state.activeTab) && state.ticks % 3) return;
  refresh();
}
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && state.timer) refresh();
});

async function refreshOnce() {
  try {
    const status = await api('/status');
    state.issues = status.issues || [];
    $('#dry-run-pill').hidden = !status.recovery.dry_run;
    const configBanner = $('#config-error-banner');
    configBanner.hidden = !status.config_error;
    configBanner.textContent = status.config_error
      ? `Settings file not loaded: ${status.config_error}. Fix or restore the file (a config.json.bak may exist) and restart. Nothing will be saved until then.`
      : '';

    const connBanner = $('#connection-banner');
    const conn = status.connection;
    connBanner.hidden = !(conn === 'disconnected' || conn === 'firewalled');
    connBanner.textContent = conn === 'disconnected'
      ? 'qBittorrent reports no network connection (VPN or port forward down?). Repairs are paused until it reconnects.'
      : conn === 'firewalled'
        ? 'qBittorrent reports it is firewalled: it can download but cannot accept incoming connections, so seeding will be slow.'
        : '';
    connBanner.classList.toggle('danger-card', conn === 'disconnected');

    // Rebuilding the dashboard's tables while another tab is showing is pure
    // DOM churn: clicking back to it calls refresh() first anyway.
    if (state.activeTab === 'dashboard') {
      renderStats(status);
      renderProblems(status);
      renderRepairs(status.repairs || {});
      renderLibrary(status.library || {});
      renderIssues(state.issues);
      renderSeedingMetrics(status.seeding || {});
      renderSeedingUnmatched(status.seeding_unmatched || []);
      renderBreakers(status.deletion_blocks || []);
      renderCondemned(status.condemned || []);
      renderDeadDownloads(status.dead_downloads || []);
      await loadTrend();
    }
    if (state.activeTab === 'torrents') await loadTorrents();
    if (state.activeTab === 'history') await loadHistory();
    if (state.activeTab === 'deletions') await loadDeletions();
    if (state.activeTab === 'logs') await loadLogs();
    if (state.activeTab === 'trackers') {
      // Rebuilding the form under someone typing into it steals focus and the
      // caret, and rebuilding the picker closes it mid-choice. The live status
      // badge can wait for the next refresh.
      const editing = document.activeElement
        && document.activeElement.closest('#plugin-detail, #tracker-picker');
      if (!editing) renderPlugins(status);
      renderProwlarrLast(status.prowlarr);
      await loadTrackerStats();
      await loadUnmatchedHosts();
    }
    if (state.activeTab === 'seeding') await loadSeeding();
    if (state.activeTab === 'discover') await loadDiscover();
    state.lastOk = Date.now();
    setConnection(true);
  } catch (err) {
    if (err.message !== 'authentication required') {
      setConnection(false, err.message);
    }
  }
}

/** Header chip: whether the page can reach stallarr, and how old its data is
 *  (X-06). Replaces a toast every ten seconds over data of unknown age. */
function setConnection(ok, detail = '') {
  const chip = $('#conn-chip');
  if (ok) { chip.hidden = true; return; }
  const when = state.lastOk ? new Date(state.lastOk).toLocaleTimeString() : 'never';
  chip.hidden = false;
  chip.textContent = `Cannot reach stallarr (${detail}). Data from ${when}. Retrying.`;
}

/** What each tracker is owed, and what stallarr did about it.
 *
 *  "Averted" is an inference and the wording says so: the tracker never
 *  announces that a hit-and-run was avoided, so the honest claim is that it
 *  stopped asking after a repair landed. Debts that cleared with no
 *  intervention get their own column rather than being folded in.
 */
function renderSeedingMetrics(metrics) {
  const rows = metrics.by_tracker || [];
  $('#seeding-metrics-card').hidden = !rows.length;
  if (!rows.length) return;

  $('#seeding-window').textContent = `counts cover the last ${metrics.window_days} days`;
  $('#seeding-metrics-body').innerHTML = rows.map((r) => `
    <tr>
      <td>${pill(r.tracker_name || r.tracker)}</td>
      <td>${r.outstanding ? `<strong>${r.outstanding}</strong>` : '0'}</td>
      <td class="muted">${r.working}</td>
      <td class="muted">${r.seen}</td>
      <td>${r.averted ? `<span class="pill ok">${r.averted}</span>` : '<span class="muted">0</span>'}</td>
      <td class="muted">${r.self_cleared}</td>
    </tr>`).join('');

  const recent = metrics.recent || [];
  $('#seeding-recent').innerHTML = recent.length
    ? 'Averted = the tracker stopped asking after stallarr repaired it. Most recent: '
      + recent.slice(0, 4).map((r) =>
        `<strong>${esc(r.name)}</strong> (${esc(label(r.last_action))}, ${ago(r.cleared_at)})`).join(' · ')
    : 'Averted = the tracker stopped asking after stallarr repaired it. Nothing has qualified yet.';
}

/** Trackers whose deletions are currently refused, and the evidence.
 *
 *  A circuit breaker that only writes to the log is indistinguishable from
 *  having nothing to delete, so it gets a card of its own rather than a line in
 *  a status pill.
 */
function renderBreakers(blocks) {
  $('#breaker-card').hidden = !blocks.length;
  if (!blocks.length) return;

  $('#breaker-body').innerHTML = blocks.map((b) => `
    <tr>
      <td>${pill(b.tracker)}</td>
      <td>${b.condemned}${b.total ? ` of ${b.total}` : ''}</td>
      <td><strong>${b.fraction === null ? '—' : `${(b.fraction * 100).toFixed(0)}%`}</strong></td>
      <td class="muted">${(b.limit * 100).toFixed(0)}%</td>
      <td class="text">${clamp(b.reason)}</td>
    </tr>`).join('');
}

/** What is queued for deletion, and why it has not happened yet. */
function renderCondemned(rows) {
  $('#condemned-card').hidden = !rows.length;
  if (!rows.length) return;

  const bytesAtRisk = rows.reduce((sum, r) => sum + (r.size || 0), 0);
  $('#condemned-meta').textContent =
    `${rows.length} torrent(s) · ${bytes(bytesAtRisk)}`;

  $('#condemned-body').innerHTML = rows.map((r) => `
    <tr>
      <td class="name">${esc(r.name)}</td>
      <td>${pill(r.tracker_name || r.tracker)}</td>
      <td class="num">${bytes(r.size)}</td>
      <td class="muted num">${ago(r.first_at)}</td>
      <td class="muted text">${esc(r.status)}</td>
      <td class="actions">
        <button class="tiny" data-keep="${esc(r.infohash)}" data-name="${esc(r.name)}">Keep</button>
      </td>
    </tr>`).join('');

  $$('[data-keep]', $('#condemned-body')).forEach((btn) => btn.addEventListener('click', async () => {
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
}

/** Downloads that will never finish, with what was done or why nothing was.
 *
 *  "Held" and "kept" rows are the point of this card: a dead download left in
 *  place because removing it could cost a hit-and-run must be visible, or it
 *  reads as stallarr not noticing.
 */
function renderDeadDownloads(rows) {
  $('#dead-card').hidden = !rows.length;
  if (!rows.length) return;

  $('#dead-meta').textContent = `${rows.length} download(s)`;
  $('#dead-body').innerHTML = rows.map((r) => `
    <tr>
      <td class="name">${esc(r.name)}</td>
      <td>${pill(r.tracker_name || r.tracker)}</td>
      <td class="num">${pct(r.progress)}</td>
      <td class="num">${bytes(r.downloaded)}</td>
      <td class="muted num">${r.idle_hours}h</td>
      <td class="muted">${r.managed_by ? esc(r.managed_by) : '—'}</td>
      <td class="muted text">${clamp(r.status)}</td>
    </tr>`).join('');
}

/** Small inline sparklines. No chart library: these are polylines over a fixed
 *  viewBox, and pulling in a dependency for that would be the tail wagging.
 *
 *  Each series says what its headline number means. Counts show the latest
 *  value and the change across the window; "Uploaded" and "Recovered" are
 *  totals *earned within* the window, which is the figure someone watching
 *  their ratio actually wants. */
async function loadTrend() {
  const days = state.trendDays;
  let snapshots = [];
  try { ({ snapshots } = await api(`/snapshots?days=${days}`)); } catch { return; }

  $('#trend-card').hidden = snapshots.length < 2;
  if (snapshots.length < 2) return;

  const window_ = days === 1 ? '24h' : `${days}d`;
  $('#trend-meta').textContent = `${snapshots.length} scans · ${ago(snapshots[0].ts)} to now`;

  // Upload earned per scan interval. Library totals fall when a torrent is
  // removed, so only increases count; a row from before these columns existed
  // reads 0 and must not turn the whole library into "uploaded this week".
  const gains = snapshots.map((row, i) => {
    if (!i) return 0;
    const prev = snapshots[i - 1].uploaded || 0;
    return prev > 0 ? Math.max((row.uploaded || 0) - prev, 0) : 0;
  });
  let running = 0;
  const cumulative = gains.map((g) => (running += g));

  const series = [
    {
      label: 'Uploaded', cls: 'ok', values: cumulative,
      value: bytes(running), sub: `earned in the last ${window_}`,
    },
    { key: 'seeding', label: 'Seeding', cls: 'ok', sub: 'complete and not stopped' },
    { key: 'uploading', label: 'Uploading', cls: '', sub: 'sending data at scan time' },
    { key: 'sick', label: 'Problems', cls: 'warn', sub: 'torrents with a finding' },
    {
      label: 'Recovered', cls: 'ok',
      values: (() => { let n = 0; return snapshots.map((r) => (n += r.recovered || 0)); })(),
      sub: `came back healthy in the last ${window_}`,
    },
    { key: 'owed', label: 'Seeding owed', cls: '', sub: 'listed by a tracker as owed' },
    { key: 'condemned', label: 'Queued for deletion', cls: 'crit', sub: 'deleted on tracker, soaking' },
    { key: 'total', label: 'Library size', cls: '', sub: 'torrents in the client' },
  ];

  $('#trend-charts').innerHTML = series.map((s) => {
    const values = s.values || snapshots.map((row) => row[s.key] || 0);
    const last = values[values.length - 1];
    let headline = s.value ?? last;
    let sub = s.sub;
    if (s.key) {
      const delta = last - values[0];
      sub += ` · ${delta === 0 ? 'no change' : (delta > 0 ? `+${delta}` : `${delta}`)} over ${window_}`;
    }
    return `
      <div class="trend">
        <div class="trend-head">
          <span class="label">${esc(s.label)}</span>
          <span class="value ${s.cls}">${esc(headline)}</span>
          <span class="muted sub">${esc(sub)}</span>
        </div>
        ${sparkline(values)}
      </div>`;
  }).join('');
}

$$('#trend-window button').forEach((btn) => btn.addEventListener('click', () => {
  state.trendDays = Number(btn.dataset.days);
  $$('#trend-window button').forEach((b) => b.classList.toggle('active', b === btn));
  loadTrend();
}));

function sparkline(values) {
  const width = 240;
  const height = 40;
  const max = Math.max(...values, 1);
  const min = Math.min(...values, 0);
  const span = max - min || 1;
  const step = values.length > 1 ? width / (values.length - 1) : width;
  const points = values
    .map((v, i) => `${(i * step).toFixed(1)},${(height - ((v - min) / span) * height).toFixed(1)}`)
    .join(' ');
  return `<svg class="spark" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none"
    role="img" aria-hidden="true"><polyline points="${points}"/></svg>`;
}

/** Seeding the tracker wants that no local torrent satisfies. */
function renderSeedingUnmatched(rows) {
  $('#seeding-unmatched-card').hidden = !rows.length;
  if (!rows.length) return;
  $('#seeding-unmatched-body').innerHTML = rows.map((r) => `
    <tr>
      <td>${pill(r.tracker)}</td>
      <td class="name">${esc(r.name)}</td>
      <td class="text">${clamp(r.detail)}</td>
    </tr>`).join('');
}

/** The headline tiles, grouped by the question each group answers.
 *
 *  Every tile carries a `hint` (shown on hover) saying exactly what is
 *  counted. The old single grid mixed "right now", "last scan", "last 7 days"
 *  and "all time" figures side by side with nothing to tell them apart; each
 *  group and sub-line now states its time frame. */
function renderStats(status) {
  const scan = status.last_scan || {};
  const critical = (status.issues || []).filter((i) => i.severity >= 3).length;
  const trackers = Object.values(status.trackers || {});
  const trackersUp = trackers.filter((t) => t.ok).length;
  const seeding = status.seeding || {};
  const lib = status.library || {};
  const repairs = status.repairs || {};
  const days = seeding.window_days ?? repairs.window_days ?? 7;
  const condemned = (status.condemned || []).length;
  const blocks = (status.deletion_blocks || []).length;
  const deletions = status.deletions || {};
  const watched = (scan.total ?? 0) - (scan.skipped ?? 0);

  const groups = [
    {
      title: 'Upload & ratio', note: 'torrents in your client right now',
      cards: [
        {
          label: 'Uploaded', value: bytes(lib.uploaded || 0), cls: 'ok',
          sub: `↓ ${bytes(lib.downloaded || 0)} downloaded`,
          hint: 'Total uploaded by the torrents currently in qBittorrent. Removed torrents no longer count, so this is lower than your tracker account totals.',
        },
        {
          label: 'Client ratio', value: ratioText(lib.ratio),
          cls: lib.ratio == null ? '' : lib.ratio >= 1 ? 'ok' : 'warn',
          sub: 'uploaded ÷ downloaded',
          hint: 'Uploaded divided by downloaded across the torrents in your client. Not your account ratio on any site; see the Trackers tab for those.',
        },
        {
          label: 'Upload speed', value: rate(lib.upspeed || 0),
          sub: `↓ ${rate(lib.dlspeed || 0)} at last scan`,
          hint: 'Combined upload speed of every torrent, measured when the last scan ran.',
        },
        {
          label: 'Uploading now', value: `${lib.uploading ?? 0}`,
          cls: lib.uploading ? 'ok' : '',
          sub: `of ${lib.seeding ?? 0} seeding`,
          hint: 'Seeding torrents that were sending data at the last scan. Idle seeds are normal: nobody is downloading them right now.',
        },
      ],
    },
    {
      title: 'Health', note: 'last scan',
      cards: [
        {
          label: 'Checked', value: watched,
          sub: scan.skipped ? `${scan.skipped} skipped by your filters` : `of ${scan.total ?? 0} in client`,
          hint: 'Torrents stallarr diagnosed on the last scan. Skipped ones are ignored, in an excluded category or tag, queued, or busy checking/moving.',
        },
        {
          label: 'Healthy', value: scan.healthy ?? 0, cls: 'ok',
          sub: watched ? `${pct((scan.healthy ?? 0) / watched)} of checked` : 'passing every check',
          hint: 'Torrents with no findings at all.',
        },
        {
          label: 'Problems', value: scan.sick ?? 0, cls: scan.sick ? 'warn' : 'ok',
          sub: `${critical} critical`,
          hint: 'Torrents with at least one finding. Critical means deleted on tracker, files missing, passkey rejected or hit-and-run risk.',
        },
        {
          label: 'Recovered', value: repairs.recovered ?? 0, cls: repairs.recovered ? 'ok' : '',
          sub: `came back healthy · ${days}d`,
          hint: `Torrents that had a problem and then passed every check, over the last ${days} days. This is the outcome; repair counts below are only the attempts.`,
        },
      ],
    },
    {
      title: 'Repairs', note: `last ${days} days`,
      cards: [
        {
          label: 'Repairs tried', value: repairs.attempts ?? 0,
          sub: `${scan.actions ?? 0} on the last scan · ${repairs.torrents ?? 0} torrents`,
          hint: 'Recovery steps stallarr ran (resume, reannounce, recheck and so on). Dry runs are not counted.',
        },
        {
          label: 'Accepted', value: pct(repairs.success_rate),
          cls: repairs.success_rate == null ? '' : repairs.success_rate >= 0.8 ? 'ok' : 'warn',
          sub: `${repairs.succeeded ?? 0} of ${repairs.attempts ?? 0} carried out`,
          hint: 'Share of repair steps the client carried out without an error. A step can be accepted and still not fix the torrent.',
        },
        {
          label: 'Failed', value: repairs.failed ?? 0, cls: repairs.failed ? 'warn' : 'ok',
          sub: repairs.dry_run ? `${repairs.dry_run} dry-run step(s) not counted` : 'errored when run',
          hint: 'Repair steps that returned an error. The History tab has the messages.',
        },
      ],
    },
    {
      title: 'Hit-and-run protection', note: `last ${days} days`,
      cards: [
        {
          label: 'Seeding owed', value: seeding.outstanding ?? 0,
          cls: seeding.outstanding ? 'warn' : 'ok',
          sub: seeding.outstanding
            ? `${seeding.working ?? 0} being repaired`
            : `${seeding.seen ?? 0} seen in ${days}d`,
          hint: 'Torrents a tracker currently lists as still owing seed time or ratio. Only sites that publish this list are counted.',
        },
        {
          label: 'H&R averted', value: seeding.averted ?? 0, cls: seeding.averted ? 'ok' : '',
          sub: `${seeding.self_cleared ?? 0} cleared on their own`,
          hint: 'Obligations the tracker stopped listing after stallarr repaired the torrent. Ones that cleared with no repair are shown separately and not claimed.',
        },
      ],
    },
    {
      title: 'Housekeeping', note: 'deletion and disk',
      cards: [
        {
          label: 'Queued for deletion', value: condemned, cls: condemned ? 'warn' : 'ok',
          sub: blocks ? `${blocks} tracker(s) held back` : 'awaiting the soak period',
          hint: 'Torrents the tracker has deleted, waiting out the soak period before removal.',
        },
        {
          label: 'Reclaimed', value: bytes(deletions.reclaimed || 0),
          sub: `${deletions.count || 0} deleted · all time`,
          hint: 'Disk space freed by deleting torrents together with their files, since stallarr was installed.',
        },
        {
          label: 'Free space',
          value: status.disk && status.disk.free != null ? bytes(status.disk.free) : '—',
          sub: 'where the client writes',
          hint: 'Free space on the client\'s default save path, as qBittorrent reports it.',
        },
      ],
    },
    {
      title: 'System', note: '',
      cards: [
        {
          label: 'Client',
          value: status.client.connected ? 'Up' : 'Down',
          cls: status.client.connected ? 'ok' : 'crit',
          sub: status.client.detail || '',
          hint: 'Whether qBittorrent answered on the last scan.',
        },
        {
          label: 'Trackers',
          value: `${trackersUp}/${trackers.length}`,
          cls: trackers.length && trackersUp === trackers.length ? 'ok' : trackers.length ? 'warn' : '',
          sub: 'site APIs reachable',
          hint: 'Configured trackers whose API answered the last connection check.',
        },
        {
          label: 'Last scan',
          value: status.scanning ? '…' : ago(scan.finished_at),
          sub: `took ${scan.duration ?? 0}s · every ${status.scan_interval_minutes}m`,
          hint: 'When the last full scan finished, how long it took, and how often scans run.',
        },
      ],
    },
  ];

  $('#stat-sections').innerHTML = groups.map((g) => `
    <section class="stat-section">
      <h3>${esc(g.title)}${g.note ? `<span class="muted">${esc(g.note)}</span>` : ''}</h3>
      <div class="stat-grid">${g.cards.map((c) => `
        <div class="stat ${c.cls || ''}"${c.hint ? ` title="${esc(c.hint)}"` : ''}>
          <div class="value">${esc(c.value)}</div>
          <div class="label">${esc(c.label)}</div>
          <div class="sub">${esc(c.sub)}</div>
        </div>`).join('')}
      </div>
    </section>`).join('');
}

/** One bar per problem type, worst-severity colour, primary finding only. */
function renderProblems(status) {
  const rows = status.problems_by_ailment || [];
  const total = rows.reduce((n, r) => n + r.count, 0);
  $('#problems-meta').textContent = total ? `${total} torrent(s)` : '';
  if (!rows.length) {
    $('#problems-bars').innerHTML = '<p class="muted">Nothing wrong on the last scan.</p>';
    return;
  }
  const max = Math.max(...rows.map((r) => r.count));
  $('#problems-bars').innerHTML = rows.map((r) => `
    <div class="bar-row" title="${esc(r.ailment)}">
      <span>${esc(label(r.ailment))}</span>
      <span class="track"><span class="fill ${SEV[r.severity] || ''}" style="width:${(r.count / max) * 100}%"></span></span>
      <span class="count">${r.count}</span>
    </div>`).join('');
}

/** Which repair steps ran, and how often the client carried them out. */
function renderRepairs(repairs) {
  const rows = repairs.by_action || [];
  $('#repairs-meta').textContent = `last ${repairs.window_days ?? 7} days`;
  $('#repairs-body').innerHTML = rows.length
    ? rows.map((r) => `
      <tr>
        <td>${pill(label(r.action))}</td>
        <td>${r.attempts}</td>
        <td>${r.succeeded} <span class="muted">(${pct(r.success_rate)})</span></td>
        <td>${r.failed ? `<strong>${r.failed}</strong>` : '<span class="muted">0</span>'}</td>
        <td class="muted">${r.torrents}</td>
      </tr>`).join('')
    : '<tr><td colspan="5" class="muted">No repairs in this window.</td></tr>';
}

/** Where upload is coming from, per tracker, from the client's own numbers. */
function renderLibrary(lib) {
  const rows = lib.by_tracker || [];
  $('#library-card').hidden = !rows.length;
  if (!rows.length) return;
  const totalUp = lib.uploaded || 0;
  $('#library-body').innerHTML = rows.map((r) => `
    <tr>
      <td>${pill(r.tracker_name || r.tracker)}</td>
      <td>${r.torrents}</td>
      <td>${r.seeding}${r.stopped ? ` <span class="muted">· ${r.stopped} stopped</span>` : ''}</td>
      <td>${r.uploading ? `<strong>${r.uploading}</strong>` : '<span class="muted">0</span>'}</td>
      <td class="num">${bytes(r.uploaded)}</td>
      <td class="muted num">${bytes(r.downloaded)}</td>
      <td class="num">${ratioText(r.ratio)}</td>
      <td class="muted num">${rate(r.upspeed)}</td>
      <td>${totalUp ? pct(r.uploaded / totalUp) : '—'}</td>
    </tr>`).join('');
}

function renderIssues(issues) {
  const body = $('#issues-table tbody');
  $('#issues-meta').textContent = issues.length ? `${issues.length} torrent(s) need attention` : '';

  if (!issues.length) {
    body.innerHTML = '<tr><td colspan="5" class="empty">Nothing wrong — everything is seeding happily.</td></tr>';
    return;
  }
  body.innerHTML = issues.map(rowForIssue).join('');
  wireRowActions(body);
}

function rowForIssue(item) {
  const findings = item.findings.map((f) =>
    `<div class="finding-line">${pill(label(f.ailment))} ${clamp(f.detail)}</div>`).join('');
  return `
    <tr>
      <td><span class="dot ${SEV[item.severity] || 'info'}" title="${esc(item.severity_name)}"></span></td>
      <td class="name"><a href="#" data-detail="${esc(item.infohash)}">${esc(item.name)}</a></td>
      <td class="text">${findings}</td>
      <td>${item.tracker ? `${pill(item.tracker)}` : '<span class="muted">unmatched</span>'}</td>
      <td class="actions">
        <button class="tiny" data-repair="${esc(item.infohash)}">Repair</button>
        <button class="tiny" data-reset="${esc(item.infohash)}">Reset</button>
        <button class="tiny" data-ignore="${esc(item.infohash)}">Ignore</button>
      </td>
    </tr>`;
}

function wireRowActions(root) {
  $$('[data-repair]', root).forEach((btn) => btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      const res = await api(`/torrents/${btn.dataset.repair}/repair`, { method: 'POST' });
      toast(`${res.action ? label(res.action) + ': ' : ''}${res.message}`, res.ok ? 'good' : 'bad');
    } catch (err) { toast(err.message, 'bad'); }
    btn.disabled = false;
    refresh();
  }));

  // These used to await with no catch: a failed call left an unhandled
  // rejection in the console and no word to the user.
  $$('[data-reset]', root).forEach((btn) => btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      await api(`/torrents/${btn.dataset.reset}/reset`, { method: 'POST' });
      toast('Recovery ladder reset', 'good');
    } catch (err) { toast(err.message, 'bad'); }
    btn.disabled = false;
    refresh();
  }));

  $$('[data-ignore]', root).forEach((btn) => btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      await api(`/torrents/${btn.dataset.ignore}/ignore`, { method: 'POST', body: JSON.stringify({}) });
      toast('Torrent ignored', 'good');
    } catch (err) { toast(err.message, 'bad'); }
    btn.disabled = false;
    refresh();
  }));
}

$('#scan-now').addEventListener('click', async () => {
  try {
    const res = await api('/scan', { method: 'POST' });
    toast(res.detail, 'good');
    setTimeout(refresh, 1500);
  } catch (err) {
    if (err.message !== 'authentication required') toast(err.message, 'bad');
  }
});
