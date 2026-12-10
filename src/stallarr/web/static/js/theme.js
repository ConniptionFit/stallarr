'use strict';
// Loaded in <head>, before the stylesheet paints, so a light-theme user never
// sees a dark flash. The choice is per browser (localStorage), not a server
// setting: two people on one instance can want different themes.
(function () {
  const KEY = 'stallarr-theme';
  const media = window.matchMedia('(prefers-color-scheme: light)');

  function choice() {
    try { return localStorage.getItem(KEY) || 'system'; } catch (e) { return 'system'; }
  }

  function apply() {
    const pick = choice();
    const light = pick === 'light' || (pick === 'system' && media.matches);
    document.documentElement.dataset.theme = light ? 'light' : 'dark';
  }

  window.stallarrTheme = {
    choice,
    set(value) {
      try { localStorage.setItem(KEY, value); } catch (e) { /* private mode: this page only */ }
      apply();
    },
  };
  media.addEventListener('change', apply);
  apply();
})();
