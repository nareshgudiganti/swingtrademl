'use strict';

links.push(['v2', '◈', 'V2 requirements and plan']);

const existingView = view;
let v2Plan;
let v2Error = false;

const v2Exit = [
  'Publish the plan and agree on architecture, trade-rule checks, import boundaries and schema checks.',
  'Expose data-quality components and stock readiness. Gate frozen changes and schema migrations.',
  'Use one explanation read path with parity tests and report results by market mode.',
  'Verify drift and parity coverage for live models and provide one research diagnostics page.',
  'Deliver grounded answers with sources after the provider and privacy decisions. Default to off.',
  'Report on matured outcomes weekly and record proposals for review.',
  'Consolidate screen implementations and verify explanations, data labels and phone layouts.',
  'Show a timeline from stored filings and events. Evaluate new feeds after provider and terms approval.',
  'Expose silent gaps, complete cleanup stages and measure performance budgets.',
  'Run release-candidate regression, end-to-end and privacy tests, and submit the owner acceptance packet.'
];

function v2Options(items, label) {
  return '<option value="">' + esc(label) + '</option>' +
    items.map(([id, name]) => '<option value="' + esc(id) + '">' + esc(name) + '</option>').join('');
}

function v2TaskRows() {
  const fields = new FormData($('#v2-filters'));
  const query = fields.get('query').trim().toLowerCase();
  const tasks = v2Plan.tasks.filter(task =>
    (!fields.get('milestone') || task.milestone === fields.get('milestone')) &&
    (!fields.get('gate') || task.gate === fields.get('gate')) &&
    (task.id + ' ' + task.title + ' ' + task.requirement).toLowerCase().includes(query));
  $('#v2-count').textContent = tasks.length + ' of ' + v2Plan.tasks.length + ' tasks';
  $('#v2-tasks').innerHTML = tbl(['Task and requirement', 'Lane', 'Gate', 'Planning state'], tasks.map(task => [
    '<details><summary><strong>' + esc(task.id + ' · ' + task.title) + '</strong></summary>' +
      '<p>' + esc(task.requirement) + '</p><dl class="facts"><dt>Scope</dt><dd>' + esc(task.scope) +
      '</dd><dt>Dependencies</dt><dd>' + esc(task.depends_on.join(', ') || 'None listed') +
      '</dd><dt>Tests</dt><dd>' + esc(task.tests) + '</dd><dt>Evidence required</dt><dd>' + esc(task.evidence) +
      '</dd></dl><p>' + task.issues.map(number => a(git + '/issues/' + encodeURIComponent(number), '#' + number)).join(' ') + '</p></details>',
    esc(task.lane), esc(task.gate === 'none' ? 'Routine' : human(task.gate)),
    esc(task.state === 'in_review_local' ? 'Local draft review' : human(task.state))
  ]));
}

function v2View() {
  if (!v2Plan) return '<p>' + (v2Error ? 'V2 proposal could not be loaded. Reload the page to retry.' : 'Loading V2 proposal…') + '</p>';
  const gated = v2Plan.tasks.filter(task => task.gate !== 'none').length;
  return '<div class="banner warn"><strong>Proposed · awaiting owner scope approval</strong><span>Planning snapshot · ' +
    esc(v2Plan.as_of_date) + '</span></div>' +
    card('Release scope', '<p>V2 extends TradeMind with research, diagnostics and explanations based on stored Brain outputs. The Brain remains the sole decision-maker. Trading stays paper-only.</p>' +
      '<p><strong>' + v2Plan.milestones.length + ' milestones · ' + v2Plan.tasks.length + ' tasks · ' + gated +
      ' gated tasks</strong></p><p>V1 release verification comes first. V2 planning uses V1 release candidate <code>' +
      esc(v2Plan.baseline.v1_release_candidate) + '</code> as its baseline.</p>') +
    card('Milestone plan', tbl(['Milestone', 'Depends on', 'Exit criteria'], v2Plan.milestones.map((milestone, index) => [
      esc(milestone.id + ' · ' + milestone.name), esc(milestone.depends_on.join(', ') || '—'), esc(v2Exit[index])
    ]))) +
    card('Execution order', '<ol><li>Approve V2 scope and the architecture decision.</li><li>Start the foundation checks and prepare data quality, centralized explanations, observability and reliability work according to the milestone dependencies.</li><li>Build the read-only research and application features as their dependencies clear. Schedule gated work after the corresponding decision or evidence is recorded.</li><li>Verify the V2 release candidate and submit the acceptance packet for owner sign-off.</li></ol>') +
    card('Open decisions and gates', '<ul><li>AI assistant provider, data sharing, cost cap and wording.</li><li>External feeds provider and terms, and which application screens to consolidate.</li><li>Separate approvals for trial-frozen files, database migrations and security-sensitive work.</li><li>Research evidence and elapsed time for additional horizons and the five-session verdict.</li></ul>') +
    card('Task requirements', '<form id="v2-filters" class="filters">' +
      '<label>Search <input name="query" type="search" placeholder="Task ID or keyword"></label>' +
      '<label>Milestone <select name="milestone">' + v2Options(v2Plan.milestones.map(m => [m.id, m.id + ' · ' + m.name]), 'All milestones') +
      '</select></label><label>Gate <select name="gate">' + v2Options(Object.keys(v2Plan.gates).map(gate => [gate, gate === 'none' ? 'Routine' : human(gate)]), 'All gates') +
      '</select></label></form><p id="v2-count" role="status"></p><div id="v2-tasks"></div>') +
    '<p class="sub">Source: December 16 V2 kickoff proposal at <code>9f31f118</code>. ' + a('./v2-tracker.json', 'View structured planning data') + '</p>';
}

view = function () {
  if (page === 'v2') return v2View();
  const body = existingView();
  return page === 'versions'
    ? card('V2 proposal', '<p><a href="#v2">View V2 requirements and plan</a></p>') + body
    : body;
};

const existingRender = render;
render = function () {
  existingRender();
  if (page !== 'v2' || !v2Plan) return;
  $('#v2-filters').addEventListener('submit', event => event.preventDefault());
  $('#v2-filters').addEventListener('input', v2TaskRows);
  v2TaskRows();
};

json('./v2-tracker.json').then(plan => {
  v2Plan = plan;
}).catch(() => {
  v2Error = true;
}).finally(() => {
  if (data && page === 'v2') render();
});
