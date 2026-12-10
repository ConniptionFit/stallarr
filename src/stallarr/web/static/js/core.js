'use strict';

const SEV = ['ok', 'info', 'warn', 'crit'];
const SENTINEL = '__SET__';
const state = {
  config: null,
  trackerClear: {},
  plugins: [],
  meta: { env_pinned: {} },
  activeTab: 'dashboard',
  timer: null,
  // Unsaved tracker edits, keyed by tracker id. Switching trackers in the
  // dropdown must not throw away what you typed into the previous one.
  trackerDraft: {},
  selectedTracker: null,
  // Torrents are cached so filtering and paging are local: the ten-second
  // refresh replaces the data, not the view you are working in.
  torrents: [],
  issues: [],
  selected: new Set(),
  page: 0,
  // Same caching rationale as torrents: filtering/paging the Seeding tab
  // should not cost a round trip.
  seeding: [],
  seedingPage: 0,
  discover: null,
  trendDays: 7,
};

// --- helpers ----------------------------------------------------------------

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

async function api(path, options = {}) {
  const res = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (res.status === 401) { showLogin(); throw new Error('authentication required'); }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`);
  return body;
}

function toast(message, kind = '') {
  const el = $('#toast');
  el.textContent = message;
  el.className = `toast ${kind}`;
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add('hidden'), 4200);
}

/** In-page confirmation (X-07): names what will happen, traps focus, Escape
 *  cancels, and focus goes back to what opened it. Resolves true or false. */
function askConfirm(message, okLabel = 'Continue') {
  return new Promise((resolve) => {
    const opener = document.activeElement;
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.innerHTML = `
      <div class="modal glass" role="dialog" aria-modal="true" aria-labelledby="modal-msg">
        <p id="modal-msg" class="modal-msg"></p>
        <div class="modal-actions">
          <button type="button" class="ghost" data-act="cancel">Cancel</button>
          <button type="button" class="primary" data-act="ok"></button>
        </div>
      </div>`;
    overlay.querySelector('#modal-msg').textContent = message;
    overlay.querySelector('[data-act="ok"]').textContent = okLabel;
    document.body.appendChild(overlay);
    const buttons = [...overlay.querySelectorAll('button')];
    const done = (value) => {
      document.removeEventListener('keydown', onKey, true);
      overlay.parentNode.removeChild(overlay);
      if (opener && opener.focus) opener.focus();
      resolve(value);
    };
    const onKey = (event) => {
      if (event.key === 'Escape') { event.preventDefault(); done(false); }
      if (event.key === 'Tab') {
        const first = buttons[0];
        const last = buttons[buttons.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener('keydown', onKey, true);
    overlay.querySelector('[data-act="cancel"]').addEventListener('click', () => done(false));
    overlay.querySelector('[data-act="ok"]').addEventListener('click', () => done(true));
    buttons[0].focus();
  });
}

const bytes = (n) => {
  if (!n) return '0 B';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  const i = Math.min(Math.floor(Math.log(n) / Math.log(1024)), units.length - 1);
  return `${(n / 1024 ** i).toFixed(i ? 1 : 0)} ${units[i]}`;
};

const ago = (ts) => {
  if (!ts) return 'never';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
};

const duration = (s) => {
  if (!s) return '—';
  const days = Math.floor(s / 86400);
  const hours = Math.floor((s % 86400) / 3600);
  if (days) return `${days}d ${hours}h`;
  const minutes = Math.floor((s % 3600) / 60);
  if (hours) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
};

/** Plain-language names for ailments and repair steps. The enum values are
 *  stable identifiers, not prose: "Stalled Upload" says less than "Seeding but
 *  not uploading", and "Toggle" says nothing at all. Anything not listed falls
 *  back to title-casing the identifier. */
const FRIENDLY = {
  unregistered: 'Deleted on tracker',
  tracker_down: 'Tracker unreachable',
  tracker_auth: 'Tracker rejected passkey',
  tracker_account: 'Tracker refuses the account or client',
  in_moderation: 'Held in moderation',
  not_announcing: 'Not announcing',
  stalled_download: 'Download stalled',
  stalled_upload: 'Seeding, not uploading',
  missing_files: 'Files missing',
  client_error: 'Client error',
  unexpectedly_paused: 'Stopped unexpectedly',
  hit_and_run_risk: 'Hit-and-run risk',
  resume: 'Resume',
  lift_share_limits: 'Lift share limits',
  reannounce: 'Reannounce',
  refresh_announce: 'Refresh announce URL',
  recheck: 'Recheck files',
  toggle: 'Stop and restart',
  replace_torrent: 'Replace .torrent',
  redownload: 'Re-download',
  delete: 'Delete',
  regrab: 'Re-grab via Sonarr/Radarr',
  purge: 'Remove dead download',
};

const label = (text) => FRIENDLY[text]
  || String(text).replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());

/** A pill with its full text as the tooltip. Pills cut long text with an
 *  ellipsis rather than spill out of their cell, so the title is how the rest
 *  stays readable. */
const pill = (text, cls = '') =>
  `<span class="pill${cls ? ` ${cls}` : ''}" title="${esc(text)}">${esc(text)}</span>`;

/** Long free text (an announce message, a client error) capped at two lines,
 *  with the whole of it on hover. */
const clamp = (text, cls = 'muted') =>
  `<span class="clamp ${cls}" title="${esc(text)}">${esc(text)}</span>`;

const pct = (fraction) => (fraction == null ? '—' : `${Math.round(fraction * 100)}%`);
const rate = (n) => `${bytes(n)}/s`;
const ratioText = (r) => (r == null ? '—' : r.toFixed(2));
