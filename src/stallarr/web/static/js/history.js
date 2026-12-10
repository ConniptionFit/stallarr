'use strict';

// --- deletions ----------------------------------------------------------------

async function loadDeletions() {
  const { deletions, totals } = await api('/deletions');
  $('#deletions-meta').textContent = totals.count
    ? `${totals.count} deleted · ${bytes(totals.reclaimed)} reclaimed`
    : '';
  const body = $('#deletions-table tbody');
  if (!deletions.length) {
    body.innerHTML = '<tr><td colspan="7" class="empty">Nothing has been deleted.</td></tr>';
    return;
  }
  body.innerHTML = deletions.map((d) => `
    <tr>
      <td class="muted num">${ago(d.deleted_at)}</td>
      <td class="name">${esc(d.name)}</td>
      <td>${pill(d.tracker)}</td>
      <td class="num">${bytes(d.size)}</td>
      <td>${d.files_deleted
        ? '<span class="pill warn">erased</span>'
        : '<span class="pill">entry only</span>'}</td>
      <td class="text">${clamp(d.reason)}</td>
      <td class="muted text">${d.export_path
        ? `<code title="${esc(d.export_path)}">${esc(d.export_path.split('/').pop())}</code>`
        : '—'}</td>
    </tr>`).join('');
}

// --- history ----------------------------------------------------------------

/** Options come from the ActionKind enum, so a new action type appears in the
 *  filter with no frontend change — the same rule the tracker form follows. */
function renderHistoryFilter() {
  const select = $('#history-action');
  const kinds = state.meta.action_kinds || [];
  select.innerHTML = '<option value="">all actions</option>'
    + kinds.map((k) => `<option value="${esc(k)}">${esc(label(k))}</option>`).join('');
}

function historyQuery() {
  const params = new URLSearchParams({ limit: '200' });
  const action = $('#history-action').value;
  const outcome = $('#history-outcome').value;
  if (action) params.set('action', action);
  if (outcome) params.set('ok', outcome);
  return params.toString();
}

async function loadHistory() {
  const { history } = await api(`/history?${historyQuery()}`);
  const body = $('#history-table tbody');
  const filtered = $('#history-action').value || $('#history-outcome').value;
  $('#history-count').textContent = history.length
    ? `${history.length}${history.length === 200 ? '+' : ''} shown`
    : '';
  if (!history.length) {
    body.innerHTML = `<tr><td colspan="5" class="empty">${
      filtered ? 'Nothing matches those filters.' : 'No recovery actions recorded yet.'
    }</td></tr>`;
    return;
  }
  body.innerHTML = history.map((h) => `
    <tr>
      <td class="muted num">${ago(h.ts)}</td>
      <td class="name">${esc(h.name)}</td>
      <td>${pill(label(h.ailment || '—'))}</td>
      <td>${pill(label(h.action || '—'))}${h.dry_run ? ' <span class="pill warn">dry run</span>' : ''}</td>
      <td class="text"><span class="pill ${h.ok ? 'ok' : 'bad'}">${h.ok ? 'ok' : 'failed'}</span> ${clamp(h.message)}</td>
    </tr>`).join('');
}

$('#history-action').addEventListener('change', loadHistory);
$('#history-outcome').addEventListener('change', loadHistory);
