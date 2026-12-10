'use strict';

// --- trackers ---------------------------------------------------------------

// `always` fields apply to every tracker; the rest are rendered only when the
// plugin lists them in `credential_fields`, so a UNIT3D site shows an API token
// and nothing else.
const TRACKER_FIELDS = [
  { name: 'url', label: 'Site URL', always: true },
  { name: 'api_key', label: 'API token', secret: true,
    hint: 'On UNIT3D sites: Settings → Security → API Tokens.' },
  { name: 'passkey', label: 'Announce passkey', secret: true,
    hint: 'Never supplied by Prowlarr. Copy it out of any existing announce URL in qBittorrent — the segment between the host and /announce.' },
  { name: 'rsskey', label: 'RSS key', secret: true,
    hint: 'UNIT3D only, and a different secret from the announce passkey. Used for .torrent download links. Find it under your profile → Settings → Security → RID / RSS key.' },
  { name: 'cookie_uid', label: 'Cookie · uid', secret: true,
    hint: 'Firefox: Shift+F9 → Cookies → the site → value of the "uid" row.' },
  { name: 'cookie_pass', label: 'Cookie · pass', secret: true,
    hint: 'Same panel, value of the "pass" row. Not visible via document.cookie — it is HttpOnly, so the storage inspector is the only place to read it.' },
  { name: 'cookie', label: 'Raw cookie header', secret: true, placeholder: 'uid=…; pass=…',
    hint: 'Optional. Paste a whole Cookie header here instead — it overrides the two fields above.' },
  { name: 'extra_hosts', label: 'Extra announce hosts', kind: 'list', always: true },
  { name: 'min_ratio', label: 'Warn below ratio', kind: 'number', always: true,
    hint: 'The site’s own requirement, not a global one. 0 disables the check.' },
  { name: 'max_hit_and_runs', label: 'Warn at hit-and-runs', kind: 'number', always: true,
    hint: 'Most sites tolerate a couple, so the useful alarm is "approaching", not "any". 0 disables.' },
  { name: 'purge_stalled', label: 'Allow removing dead downloads', kind: 'checkbox', always: true, default: true,
    hint: 'Only matters with "Remove dead downloads" on in Settings. Untick to never remove a dead download from this site.' },
  { name: 'hnr_free_download_pct', label: 'Hit-and-run buffer (%)', kind: 'optnumber', always: true,
    placeholder: 'global default',
    hint: 'How much of a torrent this site lets you download before a hit-and-run can count, from its rules page. A dead download that took more than this is kept, never removed. Blank uses the global setting.' },
];

/** Fields to render for one plugin, per its declared credential_fields. */
function fieldsFor(plugin) {
  const creds = plugin.credential_fields || ['api_key', 'passkey', 'rsskey'];
  return TRACKER_FIELDS.filter((f) => f.always || creds.includes(f.name));
}

async function loadPlugins() {
  const { plugins } = await api('/plugins');
  state.plugins = plugins;
  if (!state.plugins.some((p) => p.id === state.selectedTracker)) {
    state.selectedTracker = state.plugins.length ? state.plugins[0].id : null;
  }
  renderPlugins();
}

/** Config for one tracker, with any unsaved edits layered on top. */
function trackerValues(id) {
  const saved = (state.config && state.config.trackers && state.config.trackers[id]) || {};
  return { ...saved, ...(state.trackerDraft[id] || {}) };
}

function renderPlugins(status) {
  const trackerStatus = (status && status.trackers) || {};
  const picker = $('#tracker-picker');

  picker.innerHTML = state.plugins.map((p) => {
    const cfg = trackerValues(p.id);
    const mark = cfg.enabled ? '●' : '○';
    return `<option value="${esc(p.id)}" ${p.id === state.selectedTracker ? 'selected' : ''}>${mark} ${esc(p.name)}</option>`;
  }).join('') || '<option>No trackers</option>';

  renderTrackerDetail(trackerStatus);
}

function renderTrackerDetail(trackerStatus = {}) {
  const plugin = state.plugins.find((p) => p.id === state.selectedTracker);
  const host = $('#plugin-detail');
  if (!plugin) {
    host.innerHTML = '<p class="muted">No tracker plugins are registered.</p>';
    return;
  }

  const cfg = trackerValues(plugin.id);
  const live = trackerStatus[plugin.id] || plugin.status;
  const badge = live
    ? `<span class="pill wrap ${live.ok ? 'ok' : 'bad'}">${esc(live.detail || (live.ok ? 'ok' : 'error'))}</span>`
    : '<span class="pill">not connected</span>';
  const caps = (live && live.capabilities ? live.capabilities : plugin.capabilities)
    .map((c) => `${pill(label(c))}`).join(' ')
    || '<span class="muted">no capabilities — add credentials below</span>';
  const origin = plugin.builtin
    ? `<span class="muted">plugin file · ${esc(plugin.hosts.join(', ') || 'no hosts')}</span>`
    : `<span class="pill warn">added from config</span> <span class="muted">${
      (cfg.plugin || 'unit3d') === 'generic'
        ? 'torrents only, no site calls'
        : 'stock UNIT3D site'} · ${esc((cfg.hosts || []).join(', '))}</span>`;

  const saved = (state.config.trackers && state.config.trackers[plugin.id]) || {};
  const draft = state.trackerDraft[plugin.id] || {};

  const fields = fieldsFor(plugin).map((field) => {
    const value = cfg[field.name];
    const isSet = saved[field.name] === SENTINEL;
    // A *stored* secret never round-trips through the DOM — the server sends a
    // sentinel and a blank box means "keep what is stored". But a secret the
    // user has typed and not yet saved has to survive a re-render, or it
    // vanishes the moment they click away and the save writes back an empty
    // string. That value is already on screen; echoing it leaks nothing.
    const pending = field.secret && typeof draft[field.name] === 'string'
      && draft[field.name] !== '' && draft[field.name] !== SENTINEL;
    if (field.kind === 'checkbox') {
      const on = value ?? field.default;
      return `
      <div class="field">
        <label>&nbsp;</label>
        <label class="inline" title="${esc(field.hint || '')}">
          <input type="checkbox" data-field="${field.name}" data-kind="checkbox" ${on ? 'checked' : ''}> ${esc(field.label)}
        </label>
        ${field.hint ? `<span class="muted hint">${esc(field.hint)}</span>` : ''}
      </div>`;
    }
    const shown = field.secret
      ? (pending ? draft[field.name] : '')
      : field.kind === 'list' ? (value || []).join(', ')
        : field.kind === 'optnumber' ? (value ?? '') : (value || '');
    const clearing = field.secret && (state.trackerClear[plugin.id] || new Set()).has(field.name);
    const placeholder = field.secret
      ? (clearing ? 'will be cleared when you save' : isSet ? 'saved — leave blank to keep' : 'not set')
      : (field.placeholder || (field.name === 'url' ? plugin.default_url : '') || '');
    return `
      <div class="field">
        <label for="f-${field.name}" title="${esc(field.hint || '')}">${esc(field.label)}</label>
        <input id="f-${field.name}" data-field="${field.name}" data-kind="${field.kind || (field.secret ? 'secret' : 'text')}"
               type="${field.secret ? 'password' : 'text'}" title="${esc(field.hint || '')}"
               value="${esc(shown)}" placeholder="${esc(placeholder)}">
        ${field.secret && isSet && !clearing
          ? `<button type="button" class="ghost small" data-clear="${field.name}">Clear saved value</button>` : ''}
        ${field.hint ? `<span class="muted hint">${esc(field.hint)}</span>` : ''}
      </div>`;
  }).join('');

  host.innerHTML = `
    <div class="plugin" data-plugin="${esc(plugin.id)}">
      <div class="plugin-head">
        <div>
          <strong>${esc(plugin.name)}</strong>
          <div>${origin}</div>
        </div>
        <div class="caps">${caps} ${badge}</div>
        <label class="inline">
          <input type="checkbox" data-field="enabled" ${cfg.enabled ? 'checked' : ''}> enabled
        </label>
        ${state.config.trackers && state.config.trackers[plugin.id]
          ? '<button type="button" class="ghost small" id="remove-tracker">Remove</button>' : ''}
      </div>
      <div class="plugin-fields">${fields}</div>
    </div>`;

  host.querySelectorAll('[data-clear]').forEach((btn) => btn.addEventListener('click', () => {
    captureTrackerDraft();
    (state.trackerClear[plugin.id] ||= new Set()).add(btn.dataset.clear);
    captureTrackerDraft();
    renderTrackerDetail(trackerStatus);
  }));
  const removeBtn = host.querySelector('#remove-tracker');
  if (removeBtn) {
    removeBtn.addEventListener('click', async () => {
      if (!(await askConfirm(`Remove ${plugin.name} and its saved credentials? A tracker imported from Prowlarr will not be imported again.`, 'Remove'))) return;
      try {
        await api(`/trackers/${encodeURIComponent(plugin.id)}`, { method: 'DELETE' });
        delete state.trackerDraft[plugin.id];
        await loadConfig();
        await loadPlugins();
        renderPlugins();
        toast('Tracker removed', 'good');
      } catch (err) {
        toast(err.message, 'bad');
      }
    });
  }

  host.querySelectorAll('[data-field]').forEach((el) => {
    el.addEventListener('input', captureTrackerDraft);
    el.addEventListener('change', () => {
      captureTrackerDraft();
      // Only the enabled toggle changes anything outside this form (the ●/○ in
      // the picker). Re-rendering on every blur rebuilds the inputs under the
      // user's cursor for no reason.
      if (el.dataset.field === 'enabled') renderPlugins();
    });
  });
}

/** A form box's value in the shape the config stores, for comparison. */
function trackerFieldValue(field, raw) {
  if (field.kind === 'list') return raw.split(',').map((s) => s.trim()).filter(Boolean);
  if (field.kind === 'optnumber') {
    // Blank means "inherit the global setting", which is null, not 0: a
    // tracker-level 0 is a real and stricter value.
    const text = raw.trim();
    if (text === '') return null;
    const num = Number(text);
    return Number.isFinite(num) ? num : text;
  }
  if (field.kind === 'number') {
    // Blank means "off", which the config stores as 0. Anything unparseable is
    // passed through as typed so the server can say what is wrong with it.
    const text = raw.trim();
    if (text === '') return 0;
    const num = Number(text);
    return Number.isFinite(num) ? num : text;
  }
  return raw.trim();
}

function sameValue(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

/**
 * Read the visible form back into the draft for the selected tracker.
 *
 * Only fields that differ from the saved config go into the draft. Merely
 * looking at a tracker must not queue it for saving: a draft full of unchanged
 * values is how editing one site's API key ended up re-sending (and failing to
 * validate) every tracker that had been opened along the way.
 */
function captureTrackerDraft() {
  const node = $('#plugin-detail .plugin');
  if (!node) return;
  const id = node.dataset.plugin;
  const saved = (state.config.trackers && state.config.trackers[id]) || {};
  const draft = {};

  const enabled = $('[data-field="enabled"]', node).checked;
  if (enabled !== Boolean(saved.enabled)) draft.enabled = enabled;

  TRACKER_FIELDS.forEach((field) => {
    const el = $(`[data-field="${field.name}"]`, node);
    if (!el) return;
    if (field.secret) {
      // A stored secret never reaches the browser, so a blank box means
      // "keep what is stored" and only a typed value is a change.
      if (el.value !== '') draft[field.name] = el.value;
      else if ((state.trackerClear[id] || new Set()).has(field.name)) draft[field.name] = '';
      return;
    }
    if (field.kind === 'checkbox') {
      if (el.checked !== (saved[field.name] ?? field.default)) draft[field.name] = el.checked;
      return;
    }
    const value = trackerFieldValue(field, el.value);
    const current = field.kind === 'list' ? (saved[field.name] || [])
      : field.kind === 'optnumber' ? (saved[field.name] ?? null)
      : field.kind === 'number' ? (saved[field.name] ?? 0)
      : (saved[field.name] ?? '');
    if (!sameValue(value, current)) draft[field.name] = value;
  });

  if (Object.keys(draft).length) state.trackerDraft[id] = draft;
  else delete state.trackerDraft[id];
}

$('#tracker-picker').addEventListener('change', (event) => {
  captureTrackerDraft();
  state.selectedTracker = event.target.value;
  renderPlugins();
});

$('#save-trackers').addEventListener('click', async () => {
  captureTrackerDraft();
  // Drafts hold only changed fields, so this patch is exactly the edits: other
  // trackers, and other fields of this one, are left as stored.
  const trackers = {};
  Object.entries(state.trackerDraft).forEach(([id, draft]) => {
    if (Object.keys(draft).length) trackers[id] = { ...draft };
  });

  if (!Object.keys(trackers).length) {
    $('#trackers-saved').textContent = 'Nothing changed.';
    setTimeout(() => { $('#trackers-saved').textContent = ''; }, 3000);
    return;
  }

  try {
    await saveConfig({ trackers });
    state.trackerDraft = {};
    state.trackerClear = {};
    renderPlugins();
    $('#trackers-saved').textContent = 'Saved.';
    toast('Tracker settings saved', 'good');
  } catch (err) {
    toast(err.message, 'bad');
  }
  setTimeout(() => { $('#trackers-saved').textContent = ''; }, 3000);
});

/** Per-site account numbers, as labelled rows rather than one dotted line.
 *
 *  Two kinds of figure sit on each card and are kept visibly apart: what the
 *  *site* says about your account (above the rule) and what your *client* is
 *  doing with that site's torrents (below it). */
async function loadUnmatchedHosts() {
  const { hosts } = await api('/unmatched-hosts');
  $('#unmatched-card').hidden = !hosts.length;
  $('#unmatched-hosts').innerHTML = hosts.length
    ? `<table class="table"><thead><tr><th>Announce host</th><th>Torrents</th></tr></thead><tbody>${
      hosts.map((h) => `<tr><td><code>${esc(h.host)}</code></td><td class="num">${h.torrents}</td></tr>`).join('')
    }</tbody></table>`
    : '';
}

async function loadTrackerStats() {
  const stats = await api('/tracker-stats');
  const entries = Object.entries(stats);
  if (!entries.length) {
    $('#tracker-stats').innerHTML = '<span class="muted">No sites are enabled yet. Pick one under Site settings, or add them from Prowlarr below.</span>';
    return;
  }
  $('#tracker-stats').innerHTML = `<div class="stat-grid">${entries.map(([id, s]) => {
    if (s.error) {
      return `<div class="stat site-card crit">${siteHead(id, s.name)}
        <div class="value">!</div>
        <div class="sub">${esc(s.error)}</div>${siteFoot(id)}</div>`;
    }
    // Seeding locally but not counted by the tracker: those announces are not
    // landing, so the torrents earn nothing. Worth surfacing loudly.
    const unseen = s.unseen_seeds;
    const warnings = s.warnings || [];
    // An account heading for trouble outranks announces that are not landing:
    // one is a threshold you set, the other is an inference.
    const cls = warnings.length ? 'crit' : unseen ? 'warn' : s.hit_and_runs ? 'crit' : 'ok';
    const rows = [];
    const row = (k, v, title = '') => rows.push(
      `<dt${title ? ` title="${esc(title)}"` : ''}>${esc(k)}</dt><dd>${v}</dd>`);

    if (s.uploaded != null) row('Uploaded', esc(bytes(s.uploaded)));
    if (s.downloaded != null) row('Downloaded', esc(bytes(s.downloaded)));
    if (s.buffer != null) {
      row('Buffer', `${s.buffer < 0 ? '−' : ''}${esc(bytes(Math.abs(s.buffer)))}`,
        'Uploaded minus downloaded.');
    }
    if (s.headroom != null) {
      const floor = (s.ratio_floor ?? 1).toFixed(2);
      row(`Room to ${floor}`,
        s.headroom < 0
          ? `<strong>${esc(bytes(-s.headroom))} short</strong>`
          : esc(bytes(s.headroom)),
        s.ratio_floor_configured
          ? `How much more you can download before your ratio falls to your ${floor} floor.`
          : 'How much more you can download before your ratio falls to 1.00. Set a minimum ratio on this tracker to measure against your own floor.');
    }
    if (s.bonus != null) row('Bonus points', esc(Number(s.bonus).toLocaleString()));
    if (s.hit_and_runs != null) {
      row('Hit-and-runs', s.hit_and_runs ? `<strong>${s.hit_and_runs}</strong>` : '0',
        'Hit-and-runs the site currently counts against your account.');
    }
    if (s.seeding != null) {
      row('Site counts seeding', `${s.seeding}`,
        'How many torrents the tracker believes you are seeding.');
    }
    rows.push('<span class="rule"></span>');
    row('Seeding in client', `${s.local_seeding}`,
      'Complete, not-stopped torrents from this site in qBittorrent.');
    if (unseen) {
      row('Not announcing', `<strong>${unseen}</strong>`,
        'Seeding in your client but not counted by the site, so they earn nothing. Usually a passkey or announce problem.');
    }
    const local = s.local || null;
    if (local) {
      row('Uploading now', `${local.uploading}`);
      row('Upload speed', esc(rate(local.upspeed)));
    }

    const alarms = warnings.map((w) => `<div class="warn-line">⚠ ${esc(w)}</div>`).join('');
    return `
      <div class="stat site-card ${cls}">
        ${siteHead(id, s.name)}
        <div class="value">${s.ratio != null ? s.ratio.toFixed(2) : '—'}</div>
        <div class="label">account ratio</div>
        <dl class="kv">${rows.join('')}</dl>
        ${alarms}
        ${siteFoot(id)}
      </div>`;
  }).join('')}</div>`;
  wireSiteCards($('#tracker-stats'));
}

/** A site card's title row: its name, then what needs attention on it. */
function siteHead(id, name) {
  const status = state.lastStatus || {};
  const problems = (status.issues || []).filter((i) => i.tracker === id).length;
  const owedRow = ((status.seeding || {}).by_tracker || []).find((r) => r.tracker === id);
  const owed = owedRow ? owedRow.outstanding || 0 : 0;
  const chips = [
    owed ? `<span class="pill bad">${owed} seeding owed</span>` : '',
    problems ? `<span class="pill warn">${problems} with problems</span>` : '',
  ].join(' ');
  return `<div class="site-head"><h3>${esc(name || id)}</h3>${chips}</div>`;
}

/** Whether stallarr can reach the site's API, and the card's buttons. */
function siteFoot(id) {
  const t = ((state.lastStatus || {}).trackers || {})[id];
  let line = '';
  if (t) {
    line = t.ok
      ? `<span class="ok-text">●</span> Site API answering${t.latency_ms != null ? ` (${t.latency_ms} ms)` : ''}`
      : `<span class="muted">○</span> ${esc(t.detail || 'Site API not reachable')}`;
  }
  return `
    <div class="site-status">${line}</div>
    <div class="site-actions">
      <button class="tiny" data-site-settings="${esc(id)}">Settings</button>
      <button class="tiny ghost" data-site-torrents="${esc(id)}">Show its torrents</button>
    </div>`;
}

function wireSiteCards(root) {
  $$('[data-site-settings]', root).forEach((btn) => btn.addEventListener('click', () => {
    captureTrackerDraft();
    state.selectedTracker = btn.dataset.siteSettings;
    renderPlugins(state.lastStatus);
    $('#site-settings').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }));
  $$('[data-site-torrents]', root).forEach((btn) => btn.addEventListener('click', () => {
    state.pendingTrackerFilter = btn.dataset.siteTorrents;
    selectTab('torrents');
  }));
}

// --- prowlarr ---------------------------------------------------------------

function prowlarrPayload() {
  return {
    url: $('#prowlarr-url').value.trim(),
    api_key: $('#prowlarr-key').value || SENTINEL,
  };
}

function renderProposals(proposals) {
  const rows = proposals.map((p) => {
    // Generic-driver trackers are imported but cannot be looked up, so they
    // read as a warning rather than as fully connected.
    const cls = !p.supported ? 'bad' : (p.provides.length && p.plugin !== 'generic' ? 'ok' : 'warn');
    const provides = p.provides.length
      ? p.provides.map((f) => `<span class="pill ok">${esc(label(f))}</span>`).join(' ')
      : '<span class="pill warn">no credentials available</span>';
    return `
      <tr>
        <td>${pill(p.tracker_id, cls)}</td>
        <td class="name">${esc(p.name)}<div class="muted">${esc(p.url)}</div></td>
        <td>${provides}</td>
        <td class="text">${clamp(p.detail)}</td>
      </tr>`;
  }).join('');

  $('#prowlarr-result').innerHTML = `
    <div class="table-wrap">
      <table>
        <thead><tr><th>Tracker</th><th>Indexer</th><th>Provides</th><th>Notes</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="4" class="empty">No torrent indexers found.</td></tr>'}</tbody>
      </table>
    </div>`;
}

async function prowlarrCall(path, label_) {
  $('#prowlarr-status').textContent = `${label_}…`;
  try {
    const res = await api(path, { method: 'POST', body: JSON.stringify(prowlarrPayload()) });
    $('#prowlarr-status').textContent = '';
    return res;
  } catch (err) {
    $('#prowlarr-status').textContent = '';
    toast(err.message, 'bad');
    return null;
  }
}

$('#prowlarr-test').addEventListener('click', async () => {
  const res = await prowlarrCall('/prowlarr/test', 'Testing');
  if (res) toast(res.detail, res.ok ? 'good' : 'bad');
});

$('#prowlarr-preview').addEventListener('click', async () => {
  const res = await prowlarrCall('/prowlarr/preview', 'Checking trackers');
  if (res) renderProposals(res.proposals);
});

$('#prowlarr-import').addEventListener('click', async () => {
  const res = await prowlarrCall('/prowlarr/import', 'Syncing');
  if (!res) return;
  renderProposals(res.proposals);
  const added = (res.added || []).length;
  const updated = (res.updated || []).length;
  toast(added || updated
    ? `Added ${added}, updated ${updated} tracker(s)`
    : 'Everything was already up to date', 'good');
  if ((res.gone_from_prowlarr || []).length) {
    toast(`No longer in Prowlarr (kept): ${res.gone_from_prowlarr.join(', ')}`, 'warn');
  }
  state.trackerDraft = {};
  await Promise.all([loadConfig(), loadPlugins()]);
  await saveProwlarrSettings();
  refresh();
});

async function saveProwlarrSettings() {
  const payload = prowlarrPayload();
  const fields = {
    enabled: true,
    url: payload.url,
    api_key: payload.api_key,
    auto_sync: $('#prowlarr-autosync').checked,
    enable_new_trackers: $('#prowlarr-enable-new').checked,
    sync_interval_minutes: prowlarrInterval(),
  };
  // Same rule as the settings form: an env-pinned value sent from here would be
  // baked into config.json and outlive the variable.
  const pinned = state.meta.env_pinned || {};
  const prowlarr = {};
  Object.entries(fields).forEach(([key, value]) => {
    if (!pinned[`prowlarr.${key}`]) prowlarr[key] = value;
  });
  await saveConfig({ prowlarr });
}

function prowlarrInterval() {
  const value = parseInt($('#prowlarr-interval').value, 10);
  // The server floors this anyway; clamping here keeps the box honest.
  return Number.isFinite(value) ? Math.max(value, 15) : 60;
}

function renderProwlarrLast(info) {
  const last = (info && info.last) || {};
  const el = $('#prowlarr-last');
  if (!last.at) {
    el.textContent = info && info.auto_sync ? `Syncs every ${info.interval_minutes} min` : '';
    return;
  }
  const when = new Date(last.at * 1000).toLocaleString();
  const how = last.trigger === 'auto' ? 'Auto-synced' : 'Synced';
  el.textContent = last.ok
    ? `${how} ${when}: ${last.added.length} added, ${last.updated.length} updated of ${last.total}`
    : `${how} ${when} failed: ${last.error}`;
  el.title = last.added.length ? `Added: ${last.added.join(', ')}` : '';
}

$('#prowlarr-interval').addEventListener('change', async () => {
  try {
    await saveProwlarrSettings();
    toast('Prowlarr settings saved', 'good');
  } catch (err) { toast(err.message, 'bad'); }
});

$('#prowlarr-enable-new').addEventListener('change', () => $('#prowlarr-autosync').dispatchEvent(new Event('change')));
$('#prowlarr-autosync').addEventListener('change', async () => {
  try {
    await saveProwlarrSettings();
    toast('Prowlarr settings saved', 'good');
  } catch (err) { toast(err.message, 'bad'); }
});

function renderProwlarrSettings() {
  const cfg = (state.config && state.config.prowlarr) || {};
  $('#prowlarr-url').value = cfg.url || '';
  $('#prowlarr-key').value = '';
  $('#prowlarr-key').placeholder = cfg.api_key === SENTINEL ? 'saved — leave blank to keep' : 'Settings → General';
  $('#prowlarr-autosync').checked = !!cfg.auto_sync;
  $('#prowlarr-enable-new').checked = !!cfg.enable_new_trackers;
  $('#prowlarr-interval').value = cfg.sync_interval_minutes || 60;

  const pinned = state.meta.env_pinned || {};
  [['url', '#prowlarr-url'], ['api_key', '#prowlarr-key'],
   ['auto_sync', '#prowlarr-autosync'], ['sync_interval_minutes', '#prowlarr-interval']]
    .forEach(([key, sel]) => {
      const env = pinned[`prowlarr.${key}`];
      $(sel).disabled = !!env;
      $(sel).title = env ? `locked by ${env}, change it in your compose file` : '';
    });
}
