'use strict';

// --- logs -------------------------------------------------------------------

$('#log-level').addEventListener('change', loadLogs);

async function loadLogs() {
  const level = $('#log-level').value;
  const { logs } = await api(`/logs?limit=300${level ? `&level=${level}` : ''}`);
  const el = $('#log-console');
  // Selecting text to copy an error out is the main thing people do here, and
  // replacing the content every ten seconds threw the selection away.
  const selection = window.getSelection();
  if (selection && !selection.isCollapsed && el.contains(selection.anchorNode)) return;
  const html = logs.map((l) => {
    const time = new Date(l.ts * 1000).toLocaleTimeString();
    return `<span class="log-${esc(l.level)}">${time}  ${esc(l.level.padEnd(7))} ${esc(l.logger)}: ${esc(l.message)}</span>`;
  }).join('\n') || '<span class="muted">No log entries yet.</span>';
  if (el._html === html) return;
  el._html = html;
  // Newest is at the top. Someone scrolled down reading older lines keeps
  // their place instead of being thrown back to the top on every refresh.
  const { scrollTop } = el;
  el.innerHTML = html;
  el.scrollTop = scrollTop;
}
