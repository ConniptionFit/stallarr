'use strict';

// Theme picker in the header; theme.js owns the choice and applies it.
const themePick = $('#theme-pick');
themePick.value = window.stallarrTheme.choice();
themePick.addEventListener('change', () => window.stallarrTheme.set(themePick.value));

/** First load. A service that is starting (HTTP 503) or unreachable is not a
 *  sign-in problem: say so and keep trying (X-06). */
async function bootWithRetry() {
  for (let attempt = 0; ; attempt += 1) {
    try {
      await boot();
      $('#boot-status').hidden = true;
      return;
    } catch (err) {
      console.error(err);
      if (err.message === 'authentication required') return;
      const status = $('#boot-status');
      status.hidden = false;
      status.textContent = `stallarr is not ready yet (${err.message}). Retrying...`;
      await new Promise((resolve) => setTimeout(resolve, Math.min(2000 + attempt * 1000, 10000)));
    }
  }
}
bootWithRetry();
