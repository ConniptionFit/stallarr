'use strict';

// --- settings ---------------------------------------------------------------

/** Settings, in the sections the page shows down its side. Every field says in
 *  plain words what it does; `help` is the sentence under its name. The
 *  `danger` section holds everything that can remove torrents or files, so
 *  none of it sits next to a harmless switch. */
const SETTINGS_SECTIONS = [
  {
    id: 'client', title: 'qBittorrent',
    intro: 'Where stallarr finds your torrent client.',
    fields: [
      { path: 'qbittorrent.url', label: 'Web UI address', help: 'The address you open qBittorrent\'s Web UI at, such as http://qbittorrent:8080.' },
      { path: 'qbittorrent.username', label: 'Username' },
      { path: 'qbittorrent.password', label: 'Password', type: 'password' },
      { path: 'qbittorrent.verify_ssl', label: 'Check its HTTPS certificate', type: 'checkbox', help: 'Turn off only for a self-signed certificate on your own network.' },
    ],
  },
  {
    id: 'checks', title: 'Checks and timing',
    intro: 'How often stallarr looks, and how long a torrent may sit still before it counts as a problem.',
    fields: [
      { path: 'scan_interval_minutes', label: 'Scan every', unit: 'minutes', type: 'number' },
      { path: 'rules.stalled_download_minutes', label: 'A download is stuck after', unit: 'minutes', type: 'number', help: 'With no progress at all for this long.' },
      { path: 'rules.stalled_upload_minutes', label: 'A seed is stuck after', unit: 'minutes', type: 'number', help: 'Only when the tracker reports people downloading it and you have no peers. Seeds nobody wants are healthy.' },
      { path: 'rules.new_torrent_grace_minutes', label: 'Leave new torrents alone for', unit: 'minutes', type: 'number' },
      { path: 'rules.announce_timeout_minutes', label: 'Not announcing after', unit: 'minutes', type: 'number', help: 'When the last announce to the tracker is older than this.' },
      { path: 'rules.flag_user_paused', label: 'Treat torrents I paused as problems', type: 'checkbox', help: 'Off: stallarr only acts on pauses it caused itself.' },
      { path: 'rules.recheck_escalated_days', label: 'Ask again about given-up torrents every', unit: 'days', type: 'number', help: 'Finds torrents the site deleted after stallarr stopped trying. 0 never asks again.' },
      { path: 'rules.recheck_escalated_max_per_scan', label: 'At most this many of those per scan', type: 'number' },
      { path: 'rules.only_categories', label: 'Only check these categories', type: 'list', help: 'Comma-separated. Blank checks every category.' },
      { path: 'rules.ignore_categories', label: 'Never check these categories', type: 'list' },
      { path: 'rules.ignore_tags', label: 'Never check torrents with these tags', type: 'list' },
      { path: 'history_retention_days', label: 'Keep repair history for', unit: 'days', type: 'number', help: 'The record of removed torrents is kept for good, whatever this says.' },
      { path: 'log_level', label: 'Log detail', type: 'select', options: ['DEBUG', 'INFO', 'WARNING', 'ERROR'] },
    ],
  },
  {
    id: 'repairs', title: 'Automatic repairs',
    intro: 'stallarr tries one repair step per torrent per scan, cheapest first, and gives up after a few tries.',
    fields: [
      { path: 'recovery.enabled', label: 'Repair problems automatically', type: 'checkbox', help: 'Off: stallarr still finds problems and lists them on Home, and the buttons there still work.' },
      { path: 'recovery.dry_run', label: 'Dry run', type: 'checkbox', help: 'Records what each step would do and changes nothing in qBittorrent. Removal is held too.' },
      { path: 'recovery.max_attempts_per_step', label: 'Tries per step before the next one', type: 'number' },
      { path: 'recovery.toggle_pause_seconds', label: 'Wait between stop and start', unit: 'seconds', type: 'number', help: 'For the "stop and restart" step.' },
      { path: 'recovery.tagging_enabled', label: 'Tag torrents in qBittorrent', type: 'checkbox', help: 'Marks torrents being repaired and ones stallarr gave up on, so you can see them in the client.' },
    ],
  },
  {
    id: 'hnr', title: 'Hit-and-run protection',
    intro: 'When a site says you owe seeding on a torrent that is no longer in qBittorrent, stallarr can fetch it back.',
    fields: [
      { path: 'recovery.redownload_missing', label: 'Re-add torrents a site wants seeded', type: 'checkbox', help: 'Puts data back on your disk. If the files are still there, qBittorrent checks them and seeds straight away.' },
      { path: 'recovery.redownload_max_per_scan', label: 'At most this many per scan', type: 'number' },
      { path: 'recovery.redownload_category', label: 'Category for re-added torrents', help: 'Use the category the originals had, so qBittorrent finds the existing files.' },
      { path: 'recovery.redownload_use_auto_tmm', label: 'Place them by category', type: 'checkbox', help: 'This is what makes a re-add free when the data is still on disk.' },
      { path: 'recovery.redownload_save_path', label: 'Save path override', help: 'Blank uses the category\'s path.' },
      { path: 'recovery.redownload_tag', label: 'Tag re-added torrents with' },
    ],
  },
  {
    id: 'removing', title: 'Removing torrents', danger: true,
    intro: 'Everything here can remove torrents, and some of it deletes files. Each switch asks you to confirm before it takes effect. While dry run is on, nothing is removed.',
    fields: [
      { path: 'recovery.delete_unregistered', label: 'Remove torrents the site has deleted', type: 'checkbox', help: 'Only after the site has reported one gone without a break for the waiting time below, and a healthy torrent on the same site still checks out.' },
      { path: 'recovery.delete_unregistered_files', label: 'Also delete their files', type: 'checkbox', help: 'Cannot be undone. Files another torrent still uses (cross-seeds) are always kept.' },
      { path: 'recovery.delete_min_age_hours', label: 'Wait this long first', unit: 'hours', type: 'number', help: 'If the site has a bad minute, the clock restarts as soon as the torrent shows up again.' },
      { path: 'recovery.delete_max_per_scan', label: 'At most this many per scan', type: 'number' },
      { path: 'recovery.delete_max_tracker_fraction', label: 'Stop if this share of one site looks deleted', type: 'number', help: 'From 0 to 1. A broken tracker makes everything look deleted at once; past this share stallarr removes nothing from that site and says so on Home.' },
      { path: 'recovery.delete_export_torrents', label: 'Keep each .torrent file first', type: 'checkbox', help: 'So a wrong removal is a re-add, not a re-download. If the copy fails, that removal is cancelled.' },
      { path: 'recovery.delete_export_dir', label: 'Keep them in', help: 'These files contain your announce passkey. A relative path is inside the data folder.' },
      { path: 'recovery.delete_export_retention_days', label: 'Delete kept .torrent files after', unit: 'days', type: 'number', help: '0 keeps them for good.' },
      { path: 'recovery.stalled_purge', label: 'Remove downloads that will never finish', type: 'checkbox', help: 'Only when nothing could count as a hit-and-run: not owed, not tagged stallarr-keep, and the site allows it.' },
      { path: 'recovery.stalled_purge_files', label: 'Also delete their partial data', type: 'checkbox' },
      { path: 'recovery.stalled_purge_max_downloaded_pct', label: 'Counts as owing nothing up to', unit: '% downloaded', type: 'number', help: '0 means only downloads that received nothing. Raise it per site, under Trackers, to match that site\'s rules.' },
    ],
  },
  {
    id: 'dead', title: 'Sonarr and Radarr',
    intro: 'A download nobody seeds will never finish. Sonarr or Radarr can swap it for another release.',
    fields: [
      { path: 'recovery.stalled_dead_hours', label: 'A download is dead after no data for', unit: 'hours', type: 'number', help: 'Only while its tracker answers and reports no seeders, so a dropped VPN never counts.' },
      { path: 'recovery.stalled_regrab', label: 'Ask Sonarr or Radarr for another release', type: 'checkbox', help: 'They blocklist the dead one and search again. They are always told to leave the torrent in qBittorrent.' },
      { path: 'recovery.stalled_max_per_scan', label: 'At most this many dead downloads per scan', type: 'number' },
      { path: 'arr.sonarr.url', label: 'Sonarr address' },
      { path: 'arr.sonarr.api_key', label: 'Sonarr API key', type: 'password', help: 'In Sonarr: Settings, General.' },
      { path: 'arr.radarr.url', label: 'Radarr address' },
      { path: 'arr.radarr.api_key', label: 'Radarr API key', type: 'password', help: 'In Radarr: Settings, General.' },
    ],
  },
  {
    id: 'ratio', title: 'Ratio builder',
    intro: 'Finds torrents likely to keep earning upload and can add them for you. Off until you give it a disk budget.',
    fields: [
      { path: 'discovery.enabled', label: 'Look for torrents worth seeding', type: 'checkbox' },
      { path: 'discovery.trackers', label: 'Sites to browse', type: 'list', help: 'Site ids, comma-separated, such as darkpeers. Some sites forbid browsing: check their rules first.' },
      { path: 'discovery.interval_minutes', label: 'Browse every', unit: 'minutes', type: 'number' },
      { path: 'discovery.freeleech_only', label: 'Freeleech only', type: 'checkbox', help: 'Downloads that cost your ratio nothing.' },
      { path: 'discovery.min_size_gb', label: 'Smallest size', unit: 'GB', type: 'number' },
      { path: 'discovery.max_size_gb', label: 'Largest size', unit: 'GB', type: 'number', help: '0 means no limit.' },
      { path: 'discovery.max_disk_gb', label: 'Disk budget', unit: 'GB', type: 'number', help: 'Total space grabs may use. 0 grabs nothing.' },
      { path: 'discovery.min_free_gb', label: 'Always keep free', unit: 'GB', type: 'number' },
      { path: 'discovery.max_grabs_per_day', label: 'Grabs per site per day', type: 'number' },
      { path: 'discovery.category', label: 'Category for grabs', help: 'Their own category keeps Sonarr and Radarr cleanup away from them.' },
      { path: 'discovery.save_path', label: 'Save path override', help: 'Blank uses the category\'s path.' },
      { path: 'discovery.tags', label: 'Tags for grabs', type: 'list', help: 'stallarr-keep tells cleanup tools to leave them alone.' },
      { path: 'discovery.unlimited_share_limits', label: 'Never stop grabs for share limits', type: 'checkbox', help: 'qBittorrent\'s own ratio and time limits ignore tags and categories; this sets them to never on each grab.' },
    ],
  },
  {
    id: 'notify', title: 'Notifications',
    intro: 'Where alerts go. Each alert is sent once, then not again for the same torrent and problem for a while.',
    test: true,
    fields: [
      { path: 'notify.min_severity', label: 'Send alerts for', type: 'severity' },
      { path: 'notify.seeding_digest_enabled', label: 'One summary of everything sites say you owe', type: 'checkbox', help: 'Sent when the list changes, not every scan.' },
      { path: 'notify.dedupe_hours', label: 'Repeat an alert after', unit: 'hours', type: 'number' },
      { path: 'notify.discord_enabled', label: 'Discord', type: 'checkbox' },
      { path: 'notify.discord_webhook_url', label: 'Discord webhook URL', type: 'password' },
      { path: 'notify.telegram_enabled', label: 'Telegram', type: 'checkbox' },
      { path: 'notify.telegram_bot_token', label: 'Telegram bot token', type: 'password' },
      { path: 'notify.telegram_chat_id', label: 'Telegram chat ID' },
      { path: 'notify.ntfy_enabled', label: 'ntfy', type: 'checkbox' },
      { path: 'notify.ntfy_url', label: 'ntfy server' },
      { path: 'notify.ntfy_topic', label: 'ntfy topic', type: 'password', help: 'Hidden on this page: on a public server, anyone who knows the topic can read it.' },
      { path: 'notify.ntfy_token', label: 'ntfy access token', type: 'password', help: 'Optional. Wins over a username and password.' },
      { path: 'notify.ntfy_username', label: 'ntfy username', help: 'Optional.' },
      { path: 'notify.ntfy_password', label: 'ntfy password', type: 'password', help: 'Optional.' },
    ],
  },
  {
    id: 'access', title: 'Sign-in and access',
    intro: 'Who can open this page. Without a password or single sign-on, anyone who can reach the port can change everything.',
    fields: [
      { path: 'web.password', label: 'Password', type: 'password', help: 'Leave blank to keep the current one. Clearing it opens the page to anyone unless single sign-on is on.' },
      { path: 'web.session_hours', label: 'Stay signed in for', unit: 'hours', type: 'number', help: '0 uses the default: 30 days with a password, 12 hours with single sign-on.' },
      { path: 'web.base_url', label: 'Address you reach stallarr at', help: 'Needed for single sign-on behind a reverse proxy.' },
      { path: 'web.allowed_hosts', label: 'Other host names', type: 'list', help: 'Only matters while no sign-in is set.' },
      { path: 'web.trusted_proxies', label: 'Reverse proxies to trust', type: 'list', help: 'Their X-Forwarded-For is used for the sign-in throttle and the log.' },
      { path: 'web.oidc_enabled', label: 'Single sign-on (OIDC)', type: 'checkbox' },
      { path: 'web.oidc_display_name', label: 'Sign-in button text' },
      { path: 'web.oidc_issuer', label: 'Issuer URL', help: 'For Authentik: https://<host>/application/o/<slug>/' },
      { path: 'web.oidc_client_id', label: 'Client ID' },
      { path: 'web.oidc_client_secret', label: 'Client secret', type: 'password' },
      { path: 'web.oidc_scopes', label: 'Scopes' },
      { path: 'web.oidc_redirect_url', label: 'Redirect URL override', help: 'Blank builds it from the address above.' },
      { path: 'web.oidc_allowed_groups', label: 'Only these groups', type: 'list', help: 'Blank lets in anyone your identity provider admits.' },
      { path: 'web.oidc_auto_redirect', label: 'Skip the sign-in page', type: 'checkbox', help: 'Go straight to your identity provider.' },
      { path: 'web.metrics_enabled', label: 'Prometheus metrics at /metrics', type: 'checkbox', help: 'The labels name the sites you are on. Add a token below if this port is reachable from outside.' },
      { path: 'web.metrics_token', label: 'Metrics bearer token', type: 'password', help: 'Blank leaves /metrics open.' },
    ],
  },
];

const dig = (obj, path) => path.split('.').reduce((acc, key) => (acc == null ? acc : acc[key]), obj);

function put(obj, path, value) {
  const keys = path.split('.');
  let cursor = obj;
  keys.slice(0, -1).forEach((key) => { cursor = cursor[key] = cursor[key] || {}; });
  cursor[keys.at(-1)] = value;
}

async function loadConfig() {
  state.config = await api('/config');
  renderSettings();
  renderProwlarrSettings();
}

/** One field as a row: name and help on the left, the control on the right.
 *  The <label> comes first so the save handler can name a bad field by it. */
function settingRow(item, pinned) {
  const value = dig(state.config, item.path);
  // A field pinned by an env var cannot be changed here: config.load()
  // reapplies the env value over anything saved. Show it locked and name the
  // variable, rather than accepting an edit that silently reverts.
  const env = pinned[item.path];
  const id = `s-${item.path}`;
  const dis = env ? 'disabled' : '';
  const help = item.help ? `<span class="setting-help">${esc(item.help)}</span>` : '';
  const lock = env
    ? `<span class="setting-help lock">Locked by <code>${esc(env)}</code>. Change it in your compose file.</span>`
    : '';
  const unit = item.unit ? `<span class="setting-unit">${esc(item.unit)}</span>` : '';
  let control;

  if (item.type === 'checkbox') {
    control = `<label class="switch"><input type="checkbox" id="${id}" data-path="${item.path}" ${value ? 'checked' : ''} ${dis}><span class="sr">${esc(item.label)}</span></label>`;
  } else if (item.type === 'severity') {
    const opts = [[1, 'Info and above'], [2, 'Warnings and above'], [3, 'Critical only']]
      .map(([n, text]) => `<option value="${n}" ${Number(value) === n ? 'selected' : ''}>${text}</option>`).join('');
    control = `<select id="${id}" data-path="${item.path}" data-kind="int" ${dis}>${opts}</select>`;
  } else if (item.type === 'select') {
    const opts = item.options.map((o) => `<option ${o === value ? 'selected' : ''}>${o}</option>`).join('');
    control = `<select id="${id}" data-path="${item.path}" ${dis}>${opts}</select>`;
  } else {
    const isSecret = item.type === 'password';
    const shown = isSecret ? (value === SENTINEL ? '' : value ?? '')
      : item.type === 'list' ? (value || []).join(', ') : value ?? '';
    const type = item.type === 'number' ? 'number' : isSecret ? 'password' : 'text';
    const placeholder = isSecret && value === SENTINEL ? 'Saved. Leave blank to keep it.' : '';
    const clearBtn = isSecret && value === SENTINEL && !env
      ? `<button type="button" class="ghost small" data-clear-path="${item.path}">Clear saved value</button>` : '';
    control = `<input id="${id}" type="${type}" data-path="${item.path}" data-kind="${item.type || 'text'}"
      value="${esc(shown)}" placeholder="${placeholder}" ${dis}>${unit}${clearBtn}`;
  }
  const kind = item.type === 'checkbox' ? 'is-switch' : item.type === 'number' ? 'is-number' : '';
  return `<div class="field setting-row ${kind} ${env ? 'pinned' : ''}">
    <div class="setting-text"><label for="${id}">${esc(item.label)}</label>${help}${lock}</div>
    <div class="setting-control">${control}</div>
  </div>`;
}

function renderSettings() {
  const pinned = state.meta.env_pinned || {};
  if (!SETTINGS_SECTIONS.some((s) => s.id === state.settingsSection)) {
    const saved = localStorage.getItem('stallarr-settings-section');
    state.settingsSection = SETTINGS_SECTIONS.some((s) => s.id === saved) ? saved : 'client';
  }

  $('#settings-nav').innerHTML = SETTINGS_SECTIONS.map((s) => `
    <button type="button" class="settings-nav-item ${s.danger ? 'danger' : ''}" data-section-id="${s.id}"
      aria-current="${s.id === state.settingsSection ? 'true' : 'false'}">${esc(s.title)}<span class="dirty-dot" title="Unsaved changes" hidden></span></button>`).join('');

  // Every section is in the page, only one is shown: Save collects every
  // field, so a change made in one section survives moving to another.
  $('#settings-form').innerHTML = SETTINGS_SECTIONS.map((s) => `
    <section class="settings-section ${s.danger ? 'danger' : ''}" data-section-id="${s.id}" ${s.id === state.settingsSection ? '' : 'hidden'}>
      <h3>${esc(s.title)}</h3>
      <p class="settings-intro">${esc(s.intro)}</p>
      <div class="setting-rows">${s.fields.map((f) => settingRow(f, pinned)).join('')}</div>
      ${s.test ? '<div class="settings-section-foot"><button type="button" id="test-notify" class="ghost">Send a test notification</button><span class="muted hint">Uses the saved settings, so save first.</span></div>' : ''}
    </section>`).join('');

  $$('#settings-nav [data-section-id]').forEach((btn) => btn.addEventListener('click', () => showSettingsSection(btn.dataset.sectionId)));

  $$('#settings-form [data-clear-path]').forEach((btn) => btn.addEventListener('click', () => {
    const input = $(`#settings-form input[data-path="${btn.dataset.clearPath}"]`);
    input.dataset.clear = '1';
    input.value = '';
    input.placeholder = 'Will be cleared when you save.';
    btn.hidden = true;
    updateSettingsDirty();
  }));

  const test = $('#test-notify');
  if (test) test.addEventListener('click', sendTestNotification);

  // What each control held when drawn, to count unsaved changes against.
  $$('#settings-form [data-path]').forEach((el) => { el.dataset.initial = controlValue(el); });
  updateSettingsDirty();
}

function showSettingsSection(id) {
  state.settingsSection = id;
  localStorage.setItem('stallarr-settings-section', id);
  $$('#settings-nav [data-section-id]').forEach((btn) => btn.setAttribute('aria-current', String(btn.dataset.sectionId === id)));
  $$('#settings-form .settings-section').forEach((sec) => { sec.hidden = sec.dataset.sectionId !== id; });
}

function controlValue(el) {
  if (el.type === 'checkbox') return el.checked ? '1' : '0';
  return (el.dataset.clear ? '\u0000clear' : '') + el.value;
}

function updateSettingsDirty() {
  const dirty = $$('#settings-form [data-path]').filter((el) => !el.disabled && controlValue(el) !== el.dataset.initial);
  const sections = new Set(dirty.map((el) => el.closest('.settings-section')?.dataset.sectionId));
  $$('#settings-nav [data-section-id]').forEach((btn) => {
    btn.querySelector('.dirty-dot').hidden = !sections.has(btn.dataset.sectionId);
  });
  $('#settings-bar').classList.toggle('dirty', dirty.length > 0);
  $('#settings-dirty').textContent = dirty.length
    ? `${dirty.length} unsaved change${dirty.length === 1 ? '' : 's'}`
    : 'No unsaved changes';
  $('#discard-settings').disabled = dirty.length === 0;
}

$('#settings-form').addEventListener('input', updateSettingsDirty);
$('#settings-form').addEventListener('change', updateSettingsDirty);
$('#discard-settings').addEventListener('click', () => { renderSettings(); toast('Changes discarded', 'good'); });

/** Drop from `patch` every leaf equal to the saved value, and emptied groups. */
function pruneUnchanged(patch, saved) {
  Object.keys(patch).forEach((key) => {
    const value = patch[key];
    const was = saved ? saved[key] : undefined;
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      pruneUnchanged(value, was);
      if (!Object.keys(value).length) delete patch[key];
    } else if (was !== SENTINEL && JSON.stringify(value) === JSON.stringify(was)) {
      delete patch[key];
    }
  });
}

async function saveConfig(patch) {
  // The revision this page was loaded at: a save made against an older file is
  // refused instead of overwriting what changed since (A-06).
  const sent = state.config && state.config.revision ? { ...patch, _revision: state.config.revision } : patch;
  let body;
  try {
    body = await api('/config', { method: 'PUT', body: JSON.stringify(sent) });
  } catch (err) {
    if (/changed since this page loaded/.test(err.message)) {
      await loadConfig();
      renderSettings();
    }
    throw err;
  }
  state.config = body.config;
  await loadPlugins();
  return body;
}

/**
 * Switching deletion on, or loosening a guard on it, is the one settings change
 * that can lose data. Say what is queued before it takes effect, and make the
 * irreversible switch (delete the files too) need a typed word.
 */
async function confirmDeletionChange(patch) {
  const now = patch.recovery || {};
  const old = (state.config && state.config.recovery) || {};
  const turnedOn = now.delete_unregistered === true && !old.delete_unregistered;
  const filesOn = now.delete_unregistered_files === true && !old.delete_unregistered_files;
  const loosened =
    (now.delete_min_age_hours != null && now.delete_min_age_hours < old.delete_min_age_hours) ||
    (now.delete_max_per_scan != null && now.delete_max_per_scan > old.delete_max_per_scan) ||
    (now.delete_max_tracker_fraction != null && now.delete_max_tracker_fraction > old.delete_max_tracker_fraction);
  if (!turnedOn && !filesOn && !loosened) return true;

  let queued = [];
  try { ({ condemned: queued } = await api('/condemned')); } catch { /* shown below as unknown */ }
  const perTracker = {};
  queued.forEach((row) => { perTracker[row.tracker_name || row.tracker || 'unknown'] = (perTracker[row.tracker_name || row.tracker || 'unknown'] || 0) + 1; });
  const lines = Object.entries(perTracker).map(([name, n]) => `  ${name}: ${n} torrent(s)`);
  const soonest = queued.length ? Math.min(...queued.map((row) => row.eligible_at || Infinity)) : null;
  const when = soonest && Number.isFinite(soonest)
    ? `The first becomes eligible ${new Date(soonest * 1000).toLocaleString()}.`
    : 'None is eligible yet.';
  const summary = queued.length
    ? `Currently condemned:\n${lines.join('\n')}\n${when}`
    : 'Nothing is condemned right now.';
  const what = filesOn ? 'DELETE TORRENTS AND THEIR FILES' : turnedOn ? 'delete unregistered torrents' : 'loosen the deletion guards';
  if (!(await askConfirm(`You are about to ${what}.\n\n${summary}`, 'Continue'))) return false;
  if (filesOn) {
    const typed = window.prompt('Deleted files cannot be recovered. Type DELETE to switch this on.');
    return typed === 'DELETE';
  }
  return true;
}

$('#save-settings').addEventListener('click', async () => {
  const patch = {};
  const emptied = [];
  $$('#settings-form [data-path]').forEach((el) => {
    el.classList.remove('invalid');
    el.removeAttribute('aria-invalid');
    // Env-pinned fields are rendered disabled. Sending them would bake the env
    // value into config.json, so it would linger after the var was removed.
    if (el.disabled) return;
    const path = el.dataset.path;
    if (el.type === 'checkbox') return put(patch, path, el.checked);
    if (el.tagName === 'SELECT') return put(patch, path, el.dataset.kind === 'int' ? Number(el.value) : el.value);
    if (el.dataset.kind === 'number') {
      // Number('') is 0, and 0 can wipe history or escalate every torrent.
      // An emptied box is refused, never sent as 0.
      if (el.value.trim() === '' || !Number.isFinite(Number(el.value))) {
        el.classList.add('invalid');
        el.setAttribute('aria-invalid', 'true');
        emptied.push(el.closest('.field')?.querySelector('label')?.textContent?.trim() || path);
        return undefined;
      }
      return put(patch, path, Number(el.value));
    }
    if (el.dataset.kind === 'list') {
      return put(patch, path, el.value.split(',').map((s) => s.trim()).filter(Boolean));
    }
    if (el.dataset.kind === 'password' && el.value === '') {
      // Blank means "leave it alone"; only the Clear button sends an empty value.
      return el.dataset.clear ? put(patch, path, '') : undefined;
    }
    return put(patch, path, el.value);
  });
  // Only what actually changed goes out, so a stale tab cannot overwrite
  // settings it never touched.
  pruneUnchanged(patch, state.config);

  if (emptied.length) {
    toast(`Not saved: enter a number for ${emptied.join(', ')}`, 'bad');
    return;
  }

  if (!(await confirmDeletionChange(patch))) {
    toast('Not saved: deletion change not confirmed', 'bad');
    return;
  }

  try {
    const res = await saveConfig(patch);
    renderSettings();
    if (res.ignored && res.ignored.length) {
      const names = res.ignored.map((i) => i.env).join(', ');
      toast(`Saved, but ${names} still overrides that setting`, 'bad');
    } else {
      toast('Settings saved', 'good');
    }
    $('#settings-saved').textContent = 'Saved. The service reloaded.';
  } catch (err) {
    toast(err.message, 'bad');
  }
  setTimeout(() => { $('#settings-saved').textContent = ''; }, 4000);
});

async function sendTestNotification() {
  try {
    const res = await api('/notify/test', { method: 'POST' });
    toast(res.error ? res.error : `Sent via ${Object.keys(res).join(', ')}`, res.error ? 'bad' : 'good');
  } catch (err) {
    toast(err.message, 'bad');
  }
}
