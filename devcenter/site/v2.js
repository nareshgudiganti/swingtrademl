'use strict';

// V2 tab of the DevCenter (V2-M00-T05).
// Reads docs/ai/v2-tracker/tracker.json from GitHub main and renders the V2 schema.
// V1 is untouched: app.js, intelligence.js and baseline.json keep their own data, progress and task IDs.
// The V2 tracker is not added to docs/ai/devcenter/versions.json on purpose: app.js validates every listed
// version against the V1 schema, so one V2 entry would fail the whole V1 refresh.
// Read-only: no merge, deploy or trading controls.

links.push(['v2', '◈', 'V2 tracker']);

const V2_PATH = 'docs/ai/v2-tracker/tracker.json';
const V2_OPTION = 'v2-tracker';
const V2_STATUSES = [
  ['accepted', 'Accepted', 'All applicable gates confirmed'],
  ['in_progress', 'In progress', 'Work under way or waiting for owner acceptance'],
  ['ready', 'Ready', 'Dependencies met and approved to start'],
  ['blocked', 'Blocked', 'Dependencies or approval missing'],
  ['held', 'Held', 'Accepted, waiting only for deploy'],
  ['deferred', 'Deferred', 'Outside the current plan'],
  ['folded', 'Folded', 'Merged into other work; never scheduled']
];
const v2Known = new Set(V2_STATUSES.map(([id]) => id));

let v2Tracker = null;
let v2Sha = null;
let v2CheckedAt = null;
let v2Error = '';
let v2Loading = false;
let v2Index = new Map();
let v2Filter = {};

// ---------- data ----------

function v2Invalid(x) {
  if (!x || typeof x !== 'object') return 'The V2 tracker is not a JSON object.';
  if (x.schema_version !== 1) return 'Unsupported V2 tracker schema version.';
  if (x.version !== 'V2') return 'The file is not the V2 tracker.';
  if (!Array.isArray(x.tasks) || !Array.isArray(x.releases)) return 'The V2 tracker has no task or milestone list.';
  if (!x.scoring || typeof x.scoring !== 'object') return 'The V2 tracker has no scoring rules.';
  if (x.tasks.some(t => !t || typeof t.id !== 'string')) return 'A V2 task has no ID.';
  if (new Set(x.tasks.map(t => t.id)).size !== x.tasks.length) return 'The V2 tracker repeats a task ID.';
  return '';
}

async function v2Load() {
  if (v2Loading) return;
  v2Loading = true;
  try {
    let ref = 'main';
    let sha = null;
    try {
      const head = await json(api + '/commits/HEAD');
      if (/^[a-f0-9]{40}$/.test(head?.sha)) { sha = head.sha; ref = sha; }
    } catch { /* fall back to the branch name; the commit stays unknown */ }
    const tracker = await json(raw(ref, V2_PATH));
    const problem = v2Invalid(tracker);
    if (problem) throw Error(problem);
    v2Tracker = tracker;
    v2Sha = sha;
    v2Index = new Map(tracker.tasks.map(t => [t.id, t]));
    v2CheckedAt = new Date().toISOString();
    v2Error = '';
  } catch (e) {
    // Keep the last good tracker (if any) and say the refresh failed.
    v2Error = e instanceof TypeError ? 'Network access to GitHub is unavailable.' : e.message;
  } finally {
    v2Loading = false;
    if (data && page === 'v2') render();
  }
}

// ---------- progress (tracker's own method: confirmed gate weight / profile weight, folded excluded) ----------

function v2Status(x) { return v2Known.has(x.status) ? x.status : 'unknown'; }
function v2Profile(x) {
  const p = v2Tracker.scoring[x.gate_profile];
  return Array.isArray(p) && p.length && p.every(g => typeof g.id === 'string' && Number.isFinite(g.weight)) ? p : null;
}
function v2Gate(x, id) {
  const g = x.gates?.[id];
  return g && typeof g === 'object' ? g : null;
}
function v2Score(x) {
  const p = v2Profile(x);
  if (!p) return null;
  const total = p.reduce((n, g) => n + g.weight, 0);
  if (!total) return null;
  return 100 * p.reduce((n, g) => n + (v2Gate(x, g.id)?.state === 'confirmed' ? g.weight : 0), 0) / total;
}
function v2Credit(tasks) {
  const counted = tasks.filter(x => x.status !== 'folded');
  if (!counted.length) return { value: null, reason: 'No counted tasks' };
  const scores = counted.map(v2Score);
  const unknown = scores.filter(n => n === null).length;
  if (unknown) return { value: null, reason: unknown + ' task' + (unknown === 1 ? ' has' : 's have') + ' no known gate profile' };
  return { value: Number((scores.reduce((n, s) => n + s, 0) / scores.length).toFixed(1)), reason: '' };
}
function v2ScopeApproved() { return Boolean(v2Tracker.scope_approval?.date); }
function v2Pct(credit) {
  if (!v2ScopeApproved()) return 'Scope not approved';
  return credit.value === null ? 'Unmeasured' : credit.value + '%';
}

// ---------- small helpers ----------

const v2Ref = () => v2Sha || 'main';
const v2Blob = path => git + '/blob/' + encodeURIComponent(v2Ref()) + '/' + String(path).split('/').map(encodeURIComponent).join('/');
const v2Num = n => Number.isInteger(n) && n > 0;
const v2Links = x => [
  ...(x.prs ?? []).filter(v2Num).map(n => a(git + '/pull/' + n, 'PR #' + n)),
  ...(x.issues ?? []).filter(v2Num).map(n => a(git + '/issues/' + n, 'Issue #' + n))
].join(' · ');
const v2TaskBtn = (x, label) => '<button type="button" data-v2-task="' + esc(x.id) + '">' + esc(label ?? x.id) + '</button>';
const v2StatusPill = x => pill(v2Status(x));
const v2Text = (value, missing = 'Not recorded') => value === undefined || value === null || value === '' ? '<span class="muted">' + esc(missing) + '</span>' : esc(value);
const v2Bar = (n, label) => n === null ? '' : bar(Math.round(n), label);
const v2Tile = (label, value, caption) => '<section class="card"><strong>' + esc(label) + '</strong><span class="metric">' + esc(value) + '</span><span class="sub">' + esc(caption) + '</span></section>';

// ---------- views ----------

function v2SourceCard() {
  const t = v2Tracker;
  const when = v2CheckedAt ? 'checked ' + new Date(v2CheckedAt).toLocaleString() : 'not checked';
  const commit = v2Sha ? '<span class="mono">' + esc(v2Sha.slice(0, 8)) + '</span>' : 'commit unknown';
  const approval = t.scope_approval?.date
    ? pill('approved') + ' by ' + v2Text(t.scope_approval.approved_by) + ' on ' + esc(t.scope_approval.date)
    : pill('unknown') + ' Scope not approved';
  return card('Source and scope', '<div class="rows">' +
    line('Data file', a(v2Blob(V2_PATH), V2_PATH)) +
    line('Branch', 'main · ' + commit + ' · ' + esc(when)) +
    line('Evidence date', v2Text(t.as_of_date, 'Unknown')) +
    line('Scope approval', approval) +
    '</div>' +
    (v2Error ? '<p>' + pill('unknown') + ' Refresh failed: ' + esc(v2Error) + ' Showing the last loaded tracker.</p>' : '') +
    '<p class="sub">' + v2Text(t.scope_state, 'Scope state not recorded') + '</p>');
}

function v2Summary() {
  const t = v2Tracker;
  const counts = new Map(V2_STATUSES.map(([id]) => [id, 0]));
  let unknown = 0;
  for (const x of t.tasks) {
    const s = v2Status(x);
    if (s === 'unknown') unknown++;
    else counts.set(s, counts.get(s) + 1);
  }
  const overall = v2Credit(t.tasks);
  const recorded = t.summary?.overall_percent;
  const tiles = [
    ['Overall progress', v2Pct(overall), overall.reason || 'Confirmed gate evidence only, folded tasks excluded'],
    ['Candidate tasks', String(t.tasks.length), t.releases.length + ' milestones'],
    ...V2_STATUSES.map(([id, label, caption]) => [label, String(counts.get(id)), caption])
  ];
  if (unknown) tiles.push(['Unknown status', String(unknown), 'Status not recognised; not counted as failed']);
  const mismatch = v2ScopeApproved() && overall.value !== null && Number.isFinite(recorded) && recorded !== overall.value
    ? '<p>' + pill('unknown') + ' The tracker records ' + esc(recorded) + '%, but its gate evidence gives ' + esc(overall.value) + '%. Check the tracker.</p>'
    : '';
  return '<div class="grid">' + tiles.map(x => v2Tile(...x)).join('') + '</div>' + mismatch;
}

function v2Milestones() {
  const t = v2Tracker;
  return card('Milestones', '<p class="sub">Progress per milestone uses the same method: confirmed gate weight only, folded tasks excluded.</p>' +
    tbl(['Milestone', 'State', 'Tasks', 'Accepted', 'Progress'], t.releases.map(r => {
      const tasks = t.tasks.filter(x => x.release === r.id);
      const c = v2Credit(tasks);
      return [
        esc(r.id + ' · ' + (r.title ?? '')),
        pill(r.state ?? 'unknown'),
        esc(tasks.length),
        esc(tasks.filter(x => x.status === 'accepted').length),
        esc(v2Pct(c)) + (v2ScopeApproved() ? v2Bar(c.value, r.id + ' progress') : '') +
          '<br><button type="button" data-v2-filter="milestone" data-value="' + esc(r.id) + '">View tasks</button>'
      ];
    })));
}

function v2Continue() {
  const t = v2Tracker;
  const ids = new Set([
    ...(t.next_action?.ready_task_ids ?? []),
    ...(t.next_action?.dependency_ready_task_ids ?? []),
    ...t.tasks.filter(x => x.status === 'ready').map(x => x.id)
  ]);
  const ready = [...ids].map(id => v2Index.get(id) ?? { id, title: 'Not found in the tracker', missing: true });
  const list = ready.length
    ? '<ul>' + ready.map(x => '<li>' + (x.missing ? esc(x.id + ' · ' + x.title) : v2TaskBtn(x, x.id + ' · ' + x.title) +
        ' ' + v2StatusPill(x) + '<br><small>Approval: ' + v2Text(x.approval_gate) + '</small>')).join('') + '</ul>'
    : '<p><strong>No dependency-ready task is recorded.</strong></p>';
  return card('Continue development', list +
    '<h3>Next action</h3><p>' + pill(t.next_action?.type ?? 'unknown') + '</p><p>' + v2Text(t.next_action?.after) + '</p>' +
    '<p class="sub">Read-only. Starting, merging and deploying work need the owner\'s approval in the repository.</p>');
}

function v2Tasks() {
  const t = v2Tracker;
  const opts = (items, label, val) => '<option value="">' + esc(label) + '</option>' +
    items.map(([id, name]) => '<option value="' + esc(id) + '"' + (val === id ? ' selected' : '') + '>' + esc(name) + '</option>').join('');
  const statuses = [...V2_STATUSES.map(([id, label]) => [id, label]), ['unknown', 'Unknown']];
  return card('Tasks', '<form id="v2-filters" class="filters">' +
    '<input name="query" type="search" aria-label="Search V2 tasks" placeholder="Task ID, keyword, PR or issue" value="' + esc(v2Filter.query ?? '') + '">' +
    '<select name="milestone" aria-label="Milestone" style="max-width:100%">' + opts(t.releases.map(r => [r.id, r.id + ' · ' + (r.title ?? '')]), 'All milestones', v2Filter.milestone) + '</select>' +
    '<select name="status" aria-label="Status">' + opts(statuses, 'All statuses', v2Filter.status) + '</select>' +
    '</form><p id="v2-count" class="sub" role="status"></p><div id="v2-tasks"></div>');
}

function v2TaskRows() {
  const box = $('#v2-tasks');
  if (!box) return;
  const q = (v2Filter.query ?? '').trim().toLowerCase();
  const tasks = v2Tracker.tasks.filter(x =>
    (!v2Filter.milestone || x.release === v2Filter.milestone) &&
    (!v2Filter.status || v2Status(x) === v2Filter.status) &&
    (!q || [x.id, x.title, x.requirement, x.next, ...(x.prs ?? []).map(n => '#' + n), ...(x.issues ?? []).map(n => '#' + n)]
      .join(' ').toLowerCase().includes(q)));
  $('#v2-count').textContent = tasks.length + ' of ' + v2Tracker.tasks.length + ' tasks';
  box.innerHTML = tbl(['Task', 'Status', 'Gate credit', 'Depends on', 'Links'], tasks.map(x => {
    const s = v2Score(x);
    return [
      v2TaskBtn(x, x.id + ' · ' + (x.title ?? '')),
      v2StatusPill(x),
      (s === null ? 'Unmeasured' : Math.round(s) + '%') + v2Bar(s, x.id + ' gate credit'),
      esc((x.depends_on ?? []).join(', ') || 'None listed'),
      v2Links(x) || '<span class="muted">None</span>'
    ];
  }));
}

function v2Detail(id) {
  const x = v2Index.get(id);
  if (!x) return;
  const p = v2Profile(x);
  const s = v2Score(x);
  const gates = p
    ? tbl(['Gate', 'Weight', 'State', 'Evidence'], p.map(g => {
        const gate = v2Gate(x, g.id);
        return [esc(g.id), esc(g.weight), pill(gate?.state ?? 'unknown'), v2Text(gate?.evidence)];
      }))
    : '<p>' + pill('unknown') + ' Gate profile "' + esc(x.gate_profile ?? '') + '" is not in the tracker scoring rules.</p>';
  const deps = (x.depends_on ?? []).map(d => v2Index.has(d)
    ? v2TaskBtn(v2Index.get(d), d + ' · ' + human(v2Status(v2Index.get(d))))
    : esc(d + ' · not in tracker')).join(' ');
  const refs = [...(x.source_paths ?? []), ...(x.audit?.existing ?? [])];
  const refLinks = refs.map(r => /^[A-Za-z0-9_.\/-]+$/.test(r) ? a(v2Blob(r), r) : esc(r));
  $('#detail-content').innerHTML = '<p>' + v2StatusPill(x) + '</p><h2>' + esc(x.id + ' · ' + (x.title ?? '')) + '</h2>' +
    '<p class="sub">' + esc([x.release, x.priority, x.lane, x.kind].filter(Boolean).join(' · ')) + '</p>' +
    '<p>Gate credit <strong>' + (s === null ? 'Unmeasured' : Math.round(s) + '%') + '</strong></p>' + v2Bar(s, x.id + ' gate credit') +
    '<h3>Gate checklist</h3>' + gates +
    '<h3>Requirement</h3><p>' + v2Text(x.requirement) + '</p>' +
    '<h3>Dependencies</h3><div class="actions">' + (deps || '<span class="muted">None listed</span>') + '</div>' +
    '<h3>Owner approval</h3><p>' + v2Text(x.approval_gate) + '</p>' +
    '<h3>Acceptance criteria</h3><p>' + v2Text(x.acceptance) + '</p>' +
    '<h3>Next step</h3><p>' + v2Text(x.next) + '</p>' +
    (x.folded_into ? '<p><strong>Folded into:</strong> ' + esc(x.folded_into) + '</p>' : '') +
    '<h3>Existing code and documents</h3>' + (refLinks.length ? '<ul>' + refLinks.map(r => '<li>' + r + '</li>').join('') + '</ul>' : '<p class="muted">Not recorded</p>') +
    (x.audit?.proposed_change ? '<p class="sub">Audit: ' + esc(x.audit.proposed_change) + '</p>' : '') +
    '<h3>Issues and pull requests</h3><p>' + (v2Links(x) || '<span class="muted">None recorded</span>') + '</p>';
  if (!$('#detail').open) $('#detail').showModal();
}

function v2View() {
  if (!v2Tracker) {
    return '<section class="card"><p>' + (v2Loading || !v2Error
      ? 'Loading the V2 tracker from GitHub…'
      : pill('unknown') + ' The V2 tracker could not be loaded: ' + esc(v2Error) + ' Use "Refresh GitHub" to retry.') +
      '</p><p class="sub">Source: ' + a(git + '/blob/main/' + V2_PATH, V2_PATH) + '</p></section>';
  }
  return '<p class="muted">TradeMind V2 · separate data file, progress and task IDs from V1</p>' +
    v2SourceCard() + v2Summary() + '<div class="grid two">' + v2Milestones() + v2Continue() + '</div>' + v2Tasks();
}

// ---------- hooks into app.js / intelligence.js ----------

const existingView = view;
view = function () {
  if (page === 'v2') return v2View();
  const body = existingView();
  return page === 'versions'
    ? card('TradeMind V2', '<p><a href="#v2">Open the V2 tracker</a> (separate data file and progress).</p>') + body
    : body;
};

const existingRender = render;
render = function () {
  existingRender();
  const select = $('#version');
  if (select && !select.querySelector('option[value="' + V2_OPTION + '"]')) {
    select.insertAdjacentHTML('beforeend', '<option value="' + V2_OPTION + '">TradeMind V2</option>');
  }
  if (select) select.value = page === 'v2' ? V2_OPTION : selected;
  if (page === 'v2' && v2Tracker) v2TaskRows();
};

// Capture phase: runs before app.js's own #version handler re-renders and resets the selector.
document.addEventListener('change', e => {
  if (e.target.id !== 'version') return;
  if (e.target.value === V2_OPTION) location.hash = 'v2';
  else if (page === 'v2') location.hash = 'dashboard';
}, true);
$('#refresh').addEventListener('click', v2Load);
document.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.v2Task) v2Detail(b.dataset.v2Task);
  if (b.dataset.v2Filter) {
    v2Filter = { [b.dataset.v2Filter]: b.dataset.value };
    render();
    $('#v2-tasks')?.scrollIntoView({ block: 'start' });
  }
});
document.addEventListener('input', e => {
  const form = e.target.closest?.('#v2-filters');
  if (!form) return;
  const f = new FormData(form);
  v2Filter = { query: f.get('query') ?? '', milestone: f.get('milestone') ?? '', status: f.get('status') ?? '' };
  v2TaskRows();
});
document.addEventListener('submit', e => { if (e.target.id === 'v2-filters') e.preventDefault(); });

v2Load();
