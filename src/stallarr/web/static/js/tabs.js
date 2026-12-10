'use strict';

// --- tabs -------------------------------------------------------------------

function selectTab(name, { focus = false, push = true } = {}) {
  const tab = $$('.tab').find((t) => t.dataset.tab === name);
  if (!tab) return;
  $$('.tab').forEach((t) => {
    const on = t === tab;
    t.classList.toggle('active', on);
    t.setAttribute('aria-selected', on ? 'true' : 'false');
    t.tabIndex = on ? 0 : -1;
  });
  state.activeTab = name;
  $$('.panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${name}`));
  if (push && location.hash !== `#/${name}`) history.pushState(null, '', `#/${name}`);
  if (focus) tab.focus();
  refresh();
}

$$('.tab').forEach((tab, index, all) => {
  tab.setAttribute('role', 'tab');
  tab.addEventListener('click', () => selectTab(tab.dataset.tab));
  tab.addEventListener('keydown', (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault();
      selectTab(all[event.key === 'Home' ? 0 : all.length - 1].dataset.tab, { focus: true });
    } else if (step) {
      event.preventDefault();
      selectTab(all[(index + step + all.length) % all.length].dataset.tab, { focus: true });
    }
  });
});
document.querySelector('.tabs').setAttribute('role', 'tablist');

/** The tab is in the URL (#/torrents), so reload, bookmarks and Back work. */
function tabFromHash() {
  const name = location.hash.replace(/^#\/?/, '').split(/[/?]/)[0];
  return $$('.tab').some((t) => t.dataset.tab === name) ? name : null;
}
window.addEventListener('popstate', () => {
  const name = tabFromHash();
  if (name && name !== state.activeTab) selectTab(name, { push: false });
});
