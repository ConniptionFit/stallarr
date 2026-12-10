'use strict';

// --- settings ---------------------------------------------------------------

const SETTINGS_SCHEMA = [
  { group: 'Torrent client' },
  { path: 'qbittorrent.url', label: 'qBittorrent URL' },
  { path: 'qbittorrent.username', label: 'Username' },
  { path: 'qbittorrent.password', label: 'Password', type: 'password' },
  { path: 'qbittorrent.verify_ssl', label: 'Verify SSL', type: 'checkbox' },

  { group: 'Scanning' },
  { path: 'scan_interval_minutes', label: 'Scan interval (minutes)', type: 'number' },
  { path: 'log_level', label: 'Log level', type: 'select', options: ['DEBUG', 'INFO', 'WARNING', 'ERROR'] },
  { path: 'history_retention_days', label: 'History retention (days)', type: 'number' },

  { group: 'Detection thresholds' },
  { path: 'rules.stalled_download_minutes', label: 'Stalled download after (min)', type: 'number' },
  { path: 'rules.stalled_upload_minutes', label: 'Stalled upload after (min)', type: 'number' },
  { path: 'rules.new_torrent_grace_minutes', label: 'New torrent grace (min)', type: 'number' },
  { path: 'rules.announce_timeout_minutes', label: 'Announce timeout (min)', type: 'number' },
  { path: 'rules.flag_user_paused', label: 'Treat user-paused as a fault', type: 'checkbox' },
  { path: 'rules.recheck_escalated_days', label: 'Re-check given-up torrents after (days, 0 = never)', type: 'number' },
  { path: 'rules.recheck_escalated_max_per_scan', label: 'Max re-checks per scan', type: 'number' },
  { path: 'rules.ignore_categories', label: 'Ignore categories', type: 'list' },
  { path: 'rules.only_categories', label: 'Only these categories', type: 'list' },
  { path: 'rules.ignore_tags', label: 'Ignore tags', type: 'list' },

  { group: 'Recovery' },
  { path: 'recovery.enabled', label: 'Auto-recovery enabled', type: 'checkbox' },
  { path: 'recovery.dry_run', label: 'Dry run (log only)', type: 'checkbox' },
  { path: 'recovery.max_attempts_per_step', label: 'Attempts per step', type: 'number' },
  { path: 'recovery.toggle_pause_seconds', label: 'Pause/resume gap (s)', type: 'number' },
  { path: 'recovery.tagging_enabled', label: 'Tag torrents in client', type: 'checkbox' },

  { group: 'Re-download missing torrents' },
  { path: 'recovery.redownload_missing', label: 'Re-add torrents the tracker wants seeded', type: 'checkbox' },
  { path: 'recovery.redownload_max_per_scan', label: 'Max re-downloads per scan', type: 'number' },
  { path: 'recovery.redownload_category', label: 'Category for re-added torrents' },
  { path: 'recovery.redownload_use_auto_tmm', label: 'Place by category (finds existing files)', type: 'checkbox' },
  { path: 'recovery.redownload_save_path', label: 'Save path override (blank = by category)' },
  { path: 'recovery.redownload_tag', label: 'Tag for re-added torrents' },

  { group: 'Delete torrents the tracker has deleted' },
  { path: 'recovery.delete_unregistered', label: 'Auto-delete unregistered torrents', type: 'checkbox' },
  { path: 'recovery.delete_unregistered_files', label: '…and their files (irreversible)', type: 'checkbox' },
  { path: 'recovery.delete_min_age_hours', label: 'Only after unregistered for (hours)', type: 'number' },
  { path: 'recovery.delete_max_per_scan', label: 'Max deletions per scan', type: 'number' },
  { path: 'recovery.delete_max_tracker_fraction', label: 'Abort if this fraction of a tracker is unregistered', type: 'number' },
  { path: 'recovery.delete_export_torrents', label: 'Keep the .torrent file before deleting', type: 'checkbox' },
  { path: 'recovery.delete_export_dir', label: 'Keep them in (these files contain your announce passkey)' },
  { path: 'recovery.delete_export_retention_days', label: 'Remove kept .torrent files after (days, 0 = never)', type: 'number' },

  { group: 'Downloads that never finish' },
  { path: 'recovery.stalled_dead_hours', label: 'Dead after no data for (hours)', type: 'number' },
  { path: 'recovery.stalled_regrab', label: 'Ask Sonarr/Radarr to blocklist it and grab another release', type: 'checkbox' },
  { path: 'recovery.stalled_purge', label: 'Remove dead downloads that owe nothing', type: 'checkbox' },
  { path: 'recovery.stalled_purge_files', label: '…and their partial data', type: 'checkbox' },
  { path: 'recovery.stalled_purge_max_downloaded_pct', label: 'Owes nothing if downloaded ≤ (% of size; trackers can override)', type: 'number' },
  { path: 'recovery.stalled_max_per_scan', label: 'Max dead downloads handled per scan', type: 'number' },
  { path: 'arr.sonarr.url', label: 'Sonarr URL' },
  { path: 'arr.sonarr.api_key', label: 'Sonarr API key', type: 'password' },
  { path: 'arr.radarr.url', label: 'Radarr URL' },
  { path: 'arr.radarr.api_key', label: 'Radarr API key', type: 'password' },

  { group: 'Ratio builder' },
  { path: 'discovery.enabled', label: 'Find torrents worth seeding long-term', type: 'checkbox' },
  { path: 'discovery.trackers', label: 'Trackers to browse (ids, e.g. darkpeers)', type: 'list' },
  { path: 'discovery.interval_minutes', label: 'Browse every (minutes)', type: 'number' },
  { path: 'discovery.freeleech_only', label: 'Freeleech only', type: 'checkbox' },
  { path: 'discovery.min_size_gb', label: 'Min size (GB)', type: 'number' },
  { path: 'discovery.max_size_gb', label: 'Max size (GB, 0 = any)', type: 'number' },
  { path: 'discovery.max_disk_gb', label: 'Disk budget (GB, 0 = no grabbing)', type: 'number' },
  { path: 'discovery.min_free_gb', label: 'Always keep free (GB)', type: 'number' },
  { path: 'discovery.max_grabs_per_day', label: 'Max grabs per tracker per day', type: 'number' },
  { path: 'discovery.category', label: 'Category for grabs' },
  { path: 'discovery.save_path', label: 'Save path override (blank = by category)' },
  { path: 'discovery.tags', label: 'Tags for grabs', type: 'list' },
  { path: 'discovery.unlimited_share_limits', label: 'Set unlimited share limits on grabs', type: 'checkbox' },

  { group: 'Metrics' },
  { path: 'web.metrics_enabled', label: 'Expose Prometheus /metrics (unauthenticated)', type: 'checkbox' },

  { group: 'Notifications' },
  { path: 'notify.discord_enabled', label: 'Discord enabled', type: 'checkbox' },
  { path: 'notify.discord_webhook_url', label: 'Discord webhook URL', type: 'password' },
  { path: 'notify.telegram_enabled', label: 'Telegram enabled', type: 'checkbox' },
  { path: 'notify.telegram_bot_token', label: 'Telegram bot token', type: 'password' },
  { path: 'notify.telegram_chat_id', label: 'Telegram chat ID' },
  { path: 'notify.ntfy_enabled', label: 'ntfy enabled', type: 'checkbox' },
  { path: 'notify.ntfy_url', label: 'ntfy server' },
  { path: 'notify.ntfy_topic', label: 'ntfy topic (hidden while no token protects it)', type: 'password' },
  { path: 'notify.ntfy_token', label: 'ntfy access token (optional)', type: 'password' },
  { path: 'notify.ntfy_username', label: 'ntfy username (optional)' },
  { path: 'notify.ntfy_password', label: 'ntfy password (optional)', type: 'password' },
  { path: 'notify.seeding_digest_enabled', label: 'Digest of torrents needing seeding', type: 'checkbox' },
  { path: 'notify.min_severity', label: 'Minimum severity to notify', type: 'severity' },
  { path: 'notify.dedupe_hours', label: 'Repeat alert after (hours)', type: 'number' },

  { group: 'Web' },
  { path: 'web.password', label: 'WebUI password (blank keeps it; Clear removes it and opens the dashboard)', type: 'password' },
  { path: 'web.base_url', label: 'External base URL' },
  { path: 'web.allowed_hosts', label: 'Other host names this is reached on (needed only while open)', type: 'list' },
  { path: 'web.trusted_proxies', label: 'Reverse proxy addresses whose X-Forwarded-For is trusted', type: 'list' },
  { path: 'web.session_hours', label: 'Login lasts (hours; 0 = 720 password, 12 SSO)', type: 'number' },
  { path: 'web.metrics_token', label: 'Bearer token required at /metrics (blank = open)', type: 'password' },

  { group: 'Single sign-on (OIDC)' },
  { path: 'web.oidc_enabled', label: 'SSO enabled', type: 'checkbox' },
  { path: 'web.oidc_display_name', label: 'Sign-in button text' },
  { path: 'web.oidc_issuer', label: 'Issuer URL' },
  { path: 'web.oidc_client_id', label: 'Client ID' },
  { path: 'web.oidc_client_secret', label: 'Client secret', type: 'password' },
  { path: 'web.oidc_scopes', label: 'Scopes' },
  { path: 'web.oidc_redirect_url', label: 'Redirect URL override (blank = from base URL)' },
  { path: 'web.oidc_allowed_groups', label: 'Allowed groups (blank = any)', type: 'list' },
  { path: 'web.oidc_auto_redirect', label: 'Skip the sign-in page', type: 'checkbox' },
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

function renderSettings() {
  const pinned = state.meta.env_pinned || {};

  $('#settings-form').innerHTML = SETTINGS_SCHEMA.map((item) => {
    if (item.group) return `<div class="settings-group"><h3>${esc(item.group)}</h3></div>`;
    const value = dig(state.config, item.path);
    // A field pinned by an env var cannot be changed here: config.load()
    // reapplies the env value over anything saved. Show it locked and name the
    // variable, rather than accepting an edit that silently reverts.
    const env = pinned[item.path];
    const lock = env
      ? `<span class="muted hint">locked by <code>${esc(env)}</code> — change it in your compose file</span>`
      : '';
    const dis = env ? 'disabled' : '';

    if (item.type === 'checkbox') {
      return `<div class="field ${env ? 'pinned' : ''}"><label>&nbsp;</label>
        <label class="inline"><input type="checkbox" data-path="${item.path}" ${value ? 'checked' : ''} ${dis}> ${esc(item.label)}</label>
        ${lock}
      </div>`;
    }
    if (item.type === 'severity') {
      const opts = [[1, 'Info and above'], [2, 'Warning and above'], [3, 'Critical only']]
        .map(([n, text]) => `<option value="${n}" ${Number(value) === n ? 'selected' : ''}>${text}</option>`).join('');
      return `<div class="field ${env ? 'pinned' : ''}"><label for="s-${item.path}">${esc(item.label)}</label>
        <select id="s-${item.path}" data-path="${item.path}" data-kind="int" ${dis}>${opts}</select>${lock}</div>`;
    }
    if (item.type === 'select') {
      const opts = item.options.map((o) => `<option ${o === value ? 'selected' : ''}>${o}</option>`).join('');
      return `<div class="field ${env ? 'pinned' : ''}"><label for="s-${item.path}">${esc(item.label)}</label>
        <select id="s-${item.path}" data-path="${item.path}" ${dis}>${opts}</select>${lock}</div>`;
    }
    const isSecret = item.type === 'password';
    const shown = isSecret ? (value === SENTINEL ? '' : value ?? '')
      : item.type === 'list' ? (value || []).join(', ') : value ?? '';
    const type = item.type === 'number' ? 'number' : isSecret ? 'password' : 'text';
    const placeholder = isSecret && value === SENTINEL ? 'saved — leave blank to keep' : '';
    const clearBtn = isSecret && value === SENTINEL && !env
      ? `<button type="button" class="ghost small" data-clear-path="${item.path}">Clear saved value</button>` : '';
    return `<div class="field ${env ? 'pinned' : ''}"><label for="s-${item.path}">${esc(item.label)}</label>
      <input id="s-${item.path}" type="${type}" data-path="${item.path}" data-kind="${item.type || 'text'}"
             value="${esc(shown)}" placeholder="${placeholder}" ${dis}>${clearBtn}${lock}</div>`;
  }).join('');

  $$('#settings-form [data-clear-path]').forEach((btn) => btn.addEventListener('click', () => {
    const input = $(`#settings-form input[data-path="${btn.dataset.clearPath}"]`);
    input.dataset.clear = '1';
    input.value = '';
    input.placeholder = 'will be cleared when you save';
    btn.hidden = true;
  }));
}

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
    $('#settings-saved').textContent = 'Saved — service reloaded.';
  } catch (err) {
    toast(err.message, 'bad');
  }
  setTimeout(() => { $('#settings-saved').textContent = ''; }, 4000);
});

$('#test-notify').addEventListener('click', async () => {
  try {
    const res = await api('/notify/test', { method: 'POST' });
    toast(res.error ? res.error : `Sent via ${Object.keys(res).join(', ')}`, res.error ? 'bad' : 'good');
  } catch (err) {
    toast(err.message, 'bad');
  }
});
