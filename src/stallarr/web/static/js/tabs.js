'use strict';

// --- navigation ---------------------------------------------------------------
//
// Five sections, each made of one or more views. A view is one of the existing
// panels (#tab-<view>), and `state.activeTab` still holds the view's name, so
// the refresh loop keys off views exactly as before. The URL carries the view
// (#/seeding), which keeps old bookmarks working.

const SECTIONS = [
  { id: 'dashboard', views: [['dashboard', 'Home']] },
  { id: 'library', views: [['torrents', 'All torrents'], ['seeding', 'Seeding']] },
  { id: 'trackers', views: [['trackers', 'Sites'], ['discover', 'Ratio builder']] },
  { id: 'activity', views: [['history', 'Repairs'], ['deletions', 'Removed'], ['logs', 'Log']] },
  { id: 'settings', views: [['settings', 'Settings']] },
];

const sectionOf = (view) => SECTIONS.find((s) => s.views.some(([v]) => v === view));

/** The view each section opens on: the last one used, else its first. */
state.sectionView = {};

function selectTab(name, { focus = false, push = true } = {}) {
  const section = SECTIONS.find((s) => s.id === name) || sectionOf(name);
  if (!section) return;
  const view = section.views.some(([v]) => v === name)
    ? name
    : state.sectionView[section.id] || section.views[0][0];
  state.sectionView[section.id] = view;

  $$('.tab').forEach((t) => {
    const on = t.dataset.section === section.id;
    t.classList.toggle('active', on);
    t.setAttribute('aria-selected', on ? 'true' : 'false');
    t.tabIndex = on ? 0 : -1;
    if (on && focus) t.focus();
  });
  renderSubtabs(section, view);

  state.activeTab = view;
  $$('.panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${view}`));
  if (push && location.hash !== `#/${view}`) history.pushState(null, '', `#/${view}`);
  refresh();
}

/** The section's views as a row of buttons; hidden when there is only one. */
function renderSubtabs(section, view) {
  const bar = $('#subtabs');
  bar.hidden = section.views.length < 2;
  bar.innerHTML = section.views.map(([v, text]) =>
    `<button class="subtab${v === view ? ' active' : ''}" data-view="${v}" aria-current="${v === view ? 'page' : 'false'}">${esc(text)}</button>`,
  ).join('');
  $$('.subtab', bar).forEach((btn) => btn.addEventListener('click', () => selectTab(btn.dataset.view)));
}

$$('.tab').forEach((tab, index, all) => {
  tab.setAttribute('role', 'tab');
  tab.addEventListener('click', () => selectTab(tab.dataset.section));
  tab.addEventListener('keydown', (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault();
      selectTab(all[event.key === 'Home' ? 0 : all.length - 1].dataset.section, { focus: true });
    } else if (step) {
      event.preventDefault();
      selectTab(all[(index + step + all.length) % all.length].dataset.section, { focus: true });
    }
  });
});
document.querySelector('.tabs').setAttribute('role', 'tablist');

/** A view or section name from the URL (#/torrents, #/library, #torrents). */
function tabFromHash() {
  const name = location.hash.replace(/^#\/?/, '').split(/[/?]/)[0];
  return SECTIONS.some((s) => s.id === name) || sectionOf(name) ? name : null;
}
window.addEventListener('popstate', () => {
  const name = tabFromHash();
  if (name && name !== state.activeTab) selectTab(name, { push: false });
});
