'use strict';

// --- auth -------------------------------------------------------------------

// `status` is omitted when a mid-session 401 sends us here, so fall back to
// what boot() already learned rather than rendering a login page with no way in.
function showLogin(status = state.auth || {}) {
  const sso = status.sso || {};
  const failed = new URLSearchParams(location.search).get('sso_error');

  // Never auto-redirect after a failure: the IdP would send the browser
  // straight back into the same error, in a loop, with the reason flashing past
  // too fast to read.
  if (sso.auto_redirect && !failed) { location.href = '/api/auth/sso/start'; return; }

  $('#login-error').textContent = failed || '';
  $('#sso-button').classList.toggle('hidden', !sso.enabled);
  $('#sso-label').textContent = sso.name || 'Single sign-on';
  $('#login-form').classList.toggle('hidden', !status.password_login);
  $('#login-or').classList.toggle('hidden', !(sso.enabled && status.password_login));

  $('#login').classList.remove('hidden');
  $('#app').classList.add('hidden');
  clearInterval(state.timer);
}

async function boot() {
  const status = await fetch('/api/auth/status').then((r) => r.json());
  state.auth = status;
  if (status.auth_required && !status.authenticated) { showLogin(status); return; }
  $('#login').classList.add('hidden');
  $('#app').classList.remove('hidden');
  $('#logout').hidden = !status.auth_required;
  $('#logout-all').hidden = !status.auth_required;
  // Open instances say so on every page: anything that can reach the port has
  // the whole API.
  $('#open-banner').hidden = status.auth_required;
  $('#whoami').textContent = status.user && status.user !== 'local' ? status.user : '';
  $('#whoami').hidden = !$('#whoami').textContent;
  // meta first: renderSettings needs env_pinned to know what to lock.
  state.meta = await api('/meta');
  renderHistoryFilter();
  // In order: the tracker form reads state.config, and rendering it before
  // the config arrived threw on first load ("reading 'trackers'").
  await loadConfig();
  await loadPlugins();
  const initialTab = tabFromHash();
  if (initialTab) selectTab(initialTab, { push: false });
  await refresh();
  state.timer = setInterval(tick, 10000);
}

$('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  try {
    await api('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ password: $('#login-password').value }),
    });
    $('#login-error').textContent = '';
    location.reload();
  } catch (err) {
    $('#login-error').textContent = err.message;
  }
});

$('#logout').addEventListener('click', async () => {
  await api('/auth/logout', { method: 'POST' });
  location.reload();
});

$('#logout-all').addEventListener('click', async () => {
  if (!(await askConfirm('Sign out every browser, including this one?', 'Sign out everywhere'))) return;
  await api('/auth/logout-all', { method: 'POST' });
  location.reload();
});
