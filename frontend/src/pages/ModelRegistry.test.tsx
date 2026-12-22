import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import clientSource from '../api/client.ts?raw'
import type { LiveRecordGroup, RegistryEvaluation, RegistryLiveRecord, RegistryModel, RegistrySlot, RegistrySlots } from '../api/types'
import appSource from '../App.tsx?raw'
import pageSource from './ModelRegistry.tsx?raw'
import { forwardText, metricText, RegistryBoard } from './ModelRegistry'

const EMPTY_PRECISION = { precision: null, n_signals: null, interval_95: null }
const EMPTY_EVAL: RegistryEvaluation = {
  n_test: null,
  n_train: null,
  test_start: null,
  test_end: null,
  embargo_days: null,
  asof_cutoff: null,
  threshold: null,
  at_threshold: EMPTY_PRECISION,
  held_out: { accuracy: null, precision: null, recall: null, f1: null, roc_auc: null },
  walk_forward: { n_folds: 0, n_scored: 0, folds: [], spread: { n_test: null, roc_auc: null, precision: null } },
}
const FULL_EVAL: RegistryEvaluation = {
  n_test: 1200,
  n_train: 9000,
  test_start: '2026-01-02T00:00:00',
  test_end: '2026-06-30T00:00:00',
  embargo_days: 15,
  asof_cutoff: '2026-06-30T00:00:00+00:00',
  threshold: 0.6,
  at_threshold: { precision: 0.5, n_signals: 100, interval_95: { low: 0.4038, high: 0.5962 } },
  held_out: { accuracy: 0.7, precision: 0.5, recall: 0.4, f1: 0.44, roc_auc: 0.61 },
  walk_forward: {
    n_folds: 2,
    n_scored: 1,
    folds: [
      { fold: 1, scored: true, skipped_reason: null, test_start: null, test_end: null, n_test: 400, roc_auc: 0.55, precision: 0.4, n_signals: 50, interval_95: { low: 0.27, high: 0.54 } },
      { fold: 2, scored: false, skipped_reason: 'test window has only one class', test_start: null, test_end: null, n_test: 10, roc_auc: null, ...EMPTY_PRECISION },
    ],
    spread: { n_test: { min: 400, median: 400, max: 400 }, roc_auc: { min: 0.55, median: 0.55, max: 0.55 }, precision: { min: 0.4, median: 0.4, max: 0.4 } },
  },
}
const NONE = { value: null, note: 'Not measured' }

function model(over: Partial<RegistryModel> = {}, auc: number | null = null): RegistryModel {
  return {
    slot: '5d-large',
    role: { role: 'prod', recorded: true },
    provenance: {
      model_id: 2,
      name: 'swing_classifier',
      version: 'v2',
      algorithm: 'lightgbm',
      horizon_days: 5,
      target_return_pct: 0.02,
      stop_return_pct: null,
      label_kind: 'endpoint',
      n_inputs: 37,
      inputs_fingerprint: 'abcdef0123456789',
      n_training_symbols: 49,
      training_universe_fingerprint: '0123456789abcdef',
      n_samples: null,
      train_start: null,
      train_end: '2025-10-09T18:30:00+00:00',
      trained_at: null,
      calibration: 'Unknown',
      model_file_fingerprint: 'Unknown',
      card: null,
      evaluation: EMPTY_EVAL,
    },
    registry_status: 'ACTIVE',
    active_strategies: [],
    active_strategies_note: '',
    evidence: {
      historical: {
        held_out_auc: { label: 'Held-out AUC (one historical split; not top-5 performance)', value: auc },
        precision_at_threshold: { label: 'Precision at threshold (historical split)', value: null },
        top5_ranking: { label: 'Top-5 ranking performance', ...NONE },
        net_return_after_costs: { label: 'Net return after costs', ...NONE },
        drawdown: { label: 'Drawdown', ...NONE },
      },
      forward: { label: 'Forward evidence', value: null, note: 'Read from the 5-day test report, not here' },
    },
    ...over,
  }
}

function slot(h: number, tier: RegistrySlot['cap_tier'], rank: number, models: RegistryModel[] = []): RegistrySlot {
  return {
    slot_key: `${h}d-${tier}`,
    horizon_days: h,
    cap_tier: tier,
    research_status: h === 5 ? 'researching' : 'not_started',
    priority: null,
    note: null,
    version: 1,
    updated_at: null,
    updated_by: null,
    rank,
    models,
  }
}

function data(over: Partial<RegistrySlots> = {}): RegistrySlots {
  const tiers: RegistrySlot['cap_tier'][] = ['large', 'midcap', 'smallcap']
  const slots = [15, 10, 5].flatMap((h, i) => tiers.map((t, j) => slot(h, t, i * 3 + j + 1)))
  slots.find((s) => s.slot_key === '5d-large')!.models = [model()]
  return {
    ordering: 'priority 1 first',
    slots,
    unassigned: [],
    statuses: ['not_started', 'researching', 'paused', 'dropped'],
    status_note: 'Research status is a descriptive label. It does not mean validated and starts nothing.',
    ...over,
  }
}

function render(d: RegistrySlots, forward: string | null = null): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // Server rendering puts <!-- --> between adjacent text pieces; drop them so the text reads as the user sees it.
  return renderToString(
    <QueryClientProvider client={client}>
      <RegistryBoard data={d} forward={forward} />
    </QueryClientProvider>,
  ).replace(/<!-- -->/g, '')
}

describe('model registry page', () => {
  it('shows all nine slots', () => {
    const html = render(data())
    for (const h of [15, 10, 5])
      for (const t of ['Large cap', 'Mid cap', 'Small cap']) expect(html).toContain(`${h}-day · ${t}`)
  })

  it('says Not measured for anything nobody measured, and never shows zero for a missing metric', () => {
    expect(metricText({ label: 'x', value: null })).toBe('Not measured')
    expect(metricText({ label: 'x', value: null, note: 'Not measured' })).toBe('Not measured')
    const html = render(data())
    expect(html).toContain('Not measured')
    expect(html).not.toContain('<strong>0</strong>')
    expect(html).not.toContain('<strong>0.000</strong>')
  })

  it('labels AUC as a historical split, not as ranking performance', () => {
    expect(metricText({ label: 'x', value: 0.612 })).toBe('0.612')
    const html = render(data())
    expect(html).toContain('Held-out AUC (one historical split; not top-5 performance)')
    expect(html).toContain('Top-5 ranking performance')
  })

  it('keeps registry status and strategy usage as two separate facts', () => {
    const html = render(data())
    expect(html).toContain('Registry status: ACTIVE')
    expect(html).toContain('Used by strategies')
    expect(html).toContain('None. No switched-on strategy names this model.')
    expect(html).not.toMatch(/Not deployed|Deployed/)
  })

  it('says Unknown when the strategies could not be read', () => {
    const s = data()
    s.slots.find((x) => x.slot_key === '5d-large')!.models = [model({ active_strategies: null })]
    expect(render(s)).toContain('Unknown (strategies could not be read)')
  })

  it('shows the model role the registry returns, and says when it is not recorded', () => {
    const s = data()
    s.slots.find((x) => x.slot_key === '5d-large')!.models = [
      model(),
      model({ role: { role: 'final', recorded: true } }),
      model({ role: { role: 'fold', recorded: true } }),
      model({ role: { role: 'fold', recorded: false } }),
      model({ role: { role: 'unmarked', recorded: false } }),
    ]
    const html = render(s)
    expect(html).toContain('Role: prod (marked as the production model)<')
    expect(html).toContain('Role: final (frozen after a passed history test)<')
    expect(html).toContain('Role: fold (one slice of a history test)<')
    expect(html).toContain('Role: fold (one slice of a history test; from the name, not recorded)<')
    expect(html).toContain('Role: not recorded<')
    expect(html).not.toContain('Role: unmarked')
  })

  it('gives every recorded role a neutral badge (never green), and flags roles that are not recorded', () => {
    const s = data()
    s.slots.find((x) => x.slot_key === '5d-large')!.models = [
      model(),
      model({ role: { role: 'final', recorded: true } }),
      model({ role: { role: 'fold', recorded: true } }),
      model({ role: { role: 'fold', recorded: false } }),
      model({ role: { role: 'unmarked', recorded: false } }),
    ]
    const html = render(s)
    expect(html).toContain('<span class="badge badge-off">Registry status: ACTIVE</span>')
    expect(html).toContain('<span class="badge badge-off">Role: prod (marked as the production model)</span>')
    expect(html).toContain('<span class="badge badge-off">Role: final (frozen after a passed history test)</span>')
    expect(html).toContain('<span class="badge badge-off">Role: fold (one slice of a history test)</span>')
    expect(html).not.toMatch(/<span class="badge badge-on">Role:/) // a recorded role is a fact, never a green "good" badge
    expect(html).toContain(
      '<span class="badge badge-watch">Role: fold (one slice of a history test; from the name, not recorded)</span>',
    )
    expect(html).toContain('<span class="badge badge-watch">Role: not recorded</span>')
  })

  it('shows the model card kept with the model, and says Not recorded for anything it did not record', () => {
    const base = model()
    const carded = (card: RegistryModel['provenance']['card']) =>
      model({ provenance: { ...base.provenance, card } })
    const s = data()
    s.slots.find((x) => x.slot_key === '5d-large')!.models = [
      carded({
        git_sha: '0123456789abcdef0123456789abcdef01234567',
        git_dirty: false,
        feature_code_sha256: 'fc'.repeat(32),
        libraries: { python: '3.12.4', lightgbm: '4.5.0', 'scikit-learn': null },
        seed: 42,
      }),
      carded({ git_sha: 'feedfacecafe', git_dirty: true, feature_code_sha256: null, libraries: null, seed: null }),
      carded({ git_sha: null, git_dirty: null, feature_code_sha256: null, libraries: {}, seed: null }),
      carded({ git_sha: 'abcdef0123456789', git_dirty: null, feature_code_sha256: null, libraries: null, seed: 7 }),
    ]
    const html = render(s)
    expect(html).toContain('<dt class="muted">Code version</dt><dd style="margin:0">0123456789 · no uncommitted changes</dd>')
    expect(html).toContain('feedfaceca · had uncommitted changes')
    expect(html).toContain('<dt class="muted">Code version</dt><dd style="margin:0">Not recorded</dd>')
    expect(html).toContain('abcdef0123 · uncommitted changes not recorded')
    expect(html).toContain('<dt class="muted">Feature code fingerprint</dt><dd style="margin:0">Not recorded</dd>')
    expect(html).toContain('<dt class="muted">Feature code fingerprint</dt><dd style="margin:0">fcfcfcfcfc</dd>')
    expect(html).toContain('python 3.12.4 · lightgbm 4.5.0 · scikit-learn not installed')
    expect(html).toContain('<dt class="muted">Libraries</dt><dd style="margin:0">Not recorded</dd>')
    // both the null list and the empty {} list say Not recorded
    expect(html.split('<dt class="muted">Libraries</dt><dd style="margin:0">Not recorded</dd>').length - 1).toBe(3)
    expect(html).toContain('<dt class="muted">Random seed</dt><dd style="margin:0">42</dd>')
    expect(html).toContain('<dt class="muted">Random seed</dt><dd style="margin:0">Not recorded</dd>')
    // the card section no longer says Unknown; other registry labels are unchanged
    expect(html).not.toMatch(/(Code version|Feature code fingerprint|Libraries|Random seed)<\/dt><dd style="margin:0">Unknown/)
  })

  it('says where a card was kept: the registry record, or a file beside the model', () => {
    const base = model()
    const card = { git_sha: 'abcdef0123456789', git_dirty: false, feature_code_sha256: null, libraries: null, seed: 7 }
    const s = data()
    s.slots.find((x) => x.slot_key === '5d-large')!.models = [
      model({ provenance: { ...base.provenance, card, card_source: 'row' } }),
      model({ provenance: { ...base.provenance, card, card_source: 'file' } }),
      model({ provenance: { ...base.provenance, card } }), // an older backend sends no source
    ]
    const html = render(s)
    expect(html).toContain('<dt class="muted">Model card kept in</dt><dd style="margin:0">The model&#x27;s registry record</dd>')
    expect(html).toContain('<dd style="margin:0">A separate file kept beside the model file</dd>')
    expect(html).toContain('<dt class="muted">Model card kept in</dt><dd style="margin:0">Not recorded</dd>')
  })

  it('lists what the model looks at, in plain English, from the stored input descriptions', () => {
    const base = model()
    const s = data()
    s.slots.find((x) => x.slot_key === '5d-large')!.models = [
      model({
        provenance: {
          ...base.provenance,
          input_descriptions: [
            { name: 'rsi_14', description: 'A 0 to 100 score of up-days.', described: true },
            { name: 'mystery', description: 'No description yet', described: false },
          ],
        },
      }),
    ]
    const html = render(s)
    expect(html).toContain('What the model looks at (2 inputs, 1 without a description yet)')
    expect(html).toContain('A 0 to 100 score of up-days.')
    expect(html).toContain('No description yet')
  })

  it('shows the history test with sample sizes, ranges and limits, and gives no advice', () => {
    const base = model()
    const withEval = (evaluation: RegistryEvaluation) => model({ provenance: { ...base.provenance, evaluation } })
    const partial: RegistryEvaluation = { ...EMPTY_EVAL, n_test: 50, at_threshold: { precision: 0.7, n_signals: null, interval_95: null } }
    const none: RegistryEvaluation = { ...EMPTY_EVAL, at_threshold: { precision: null, n_signals: 0, interval_95: null } }
    const s = data()
    s.slots.find((x) => x.slot_key === '5d-large')!.models = [withEval(FULL_EVAL), withEval(partial), withEval(none), withEval(EMPTY_EVAL)]
    const html = render(s)
    expect((html.match(/data-testid="history-test"/g) ?? []).length).toBe(4)
    expect(html).toContain('50.0% of 100 confident calls were right')
    expect(html).toContain('95% range 40.4% to 59.6%')
    expect(html).toContain('<dt class="muted">Test rows</dt><dd style="margin:0">1,200</dd>')
    expect(html).toContain('<dt class="muted">Gap before test</dt><dd style="margin:0">15 trading days</dd>')
    expect(html).toContain('<dt class="muted">Rolling test windows</dt>')
    expect(html).toMatch(/Precision per window<\/dt><dd style="margin:0">lowest [^<]* \(from 1 window\)</)
    expect(html).toContain('1 of 2 scored')
    expect(html).toContain('not scored (the test period had only one outcome, so no score can be worked out)')
    expect(html).toContain('lowest 0.550 · middle 0.550 · highest 0.550')
    expect(html).toContain('70.0% of an unrecorded number of confident calls were right · range not available')
    expect(html).toContain('<dt class="muted">Test rows</dt><dd style="margin:0">50</dd>')
    expect(html).toContain('No confident calls were made in this test')
    expect(html).toContain('<dt class="muted">Test rows</dt><dd style="margin:0">Not recorded</dd>')
    expect(html).toContain('<dt class="muted">Test period</dt><dd style="margin:0">Not recorded</dd>')
    expect(html.split('one past period, not a live result').length - 1).toBe(4)
    expect(html).toContain('A different version of this model may behave differently')
    // the 95% range treats calls as separate; the caveat says overlapping calls make the true range wider
    expect(html.split('calls on the same days or over overlapping periods tend to move together, so the true range is wider').length - 1).toBe(4)
    // plain numbers, no verdict or advice words in the history test
    const block = html.slice(html.indexOf('data-testid="history-test"'))
    expect(block.toLowerCase()).not.toMatch(/recommend|should|\bgood\b|\bbad\b|\bpass|\bfail|verdict|approved|buy|safe/)
    expect(html).not.toMatch(/color:\s*(red|green)/)
  })

  it('says plainly when a model has no card stored with it', () => {
    const html = render(data())
    expect(html).toContain('<dt class="muted">Model card</dt>')
    expect(html).toContain('Not recorded: no card is stored with this model, in its record or in a file beside it.')
    expect(html).not.toContain('Code version')
  })

  it('lists unassigned models read only, and says they are never guessed', () => {
    const exp = model({
      slot: null,
      provenance: { ...model().provenance, model_id: 77, name: 'wf_h15_20260101', horizon_days: 15 },
    })
    const html = render(data({ unassigned: [exp] }))
    expect(html).toContain('Unassigned models (read only)')
    expect(html).toContain('wf_h15_20260101')
    expect(html).toContain('never guessed')
  })

  it('keeps forward evidence in its own block', () => {
    const html = render(data(), 'Not measured yet: the 5-day test has not recorded a run.')
    expect(html).toContain('Forward evidence (kept separate)')
    expect(html).toContain('the 5-day test has not recorded a run')
  })

  it('has no train, activate or promote control, and tells the owner saving starts nothing', () => {
    const html = render(data())
    expect(html).toContain('Save research notes')
    expect(html).toContain('does not start training, activate a model or change any trading')
    expect(html.toLowerCase()).not.toMatch(/<button[^>]*>\s*(activate|train|promote|deploy)/)
    expect(pageSource).not.toMatch(/activateModel|trainModel|\/ml\/|api\.train|api\.activate/)
  })

  it('offers only descriptive research labels', () => {
    const html = render(data())
    for (const word of ['Not started', 'Researching', 'Paused', 'Dropped']) expect(html).toContain(word)
    expect(html).not.toMatch(/Validated|Approved/)
  })
})

describe('forward text', () => {
  it('is honest about an empty or missing 5-day report', () => {
    expect(forwardText(undefined)).toBeNull()
    expect(forwardText({ runs: [] })).toContain('Not measured yet')
    expect(forwardText({ runs: [{}], verdict: { state: 'not_calculated' } })).toContain('not_calculated')
  })
})

describe('wiring', () => {
  it('writes through the one registry PATCH and nothing else', () => {
    expect(pageSource.match(/api\.\w+/g)?.sort()).toEqual(
      ['h05Report', 'modelRegistryChange', 'modelRegistrySlots'].map((n) => `${'api'}.${n}`).sort(),
    )
    expect(clientSource).toMatch(/patch<RegistrySlot>\(`\/model-registry\/slots\//)
  })

  it('is routed by URL only, with no menu entry', () => {
    expect(appSource).toContain("location.pathname === '/model-registry'")
    expect(appSource).not.toMatch(/to: '\/model-registry'/)
  })
})

// V2-M03-T02 slice 2: a stored AUC or precision is measured, a fill-in (hidden, with the reason) or ambiguous
// (the stored number kept with its label, never a range).
describe('history test: measured values vs stored fill-ins', () => {
  const AUC_FILL = 'Not measured: the test set had only one outcome, so the stored 0.5 is a fill-in.'
  const AUC_UNSURE = 'Stored as 0.500; the row does not show whether this was measured or is the fill-in for a test set with one outcome.'
  const PREC_FILL = 'Not measured: the model made no positive calls in the test, so the stored 0.0 is a fill-in.'
  const LINE_UNSURE = 'Stored as 0.0%; the row does not show whether any confident calls were made, so this may be a fill-in.'
  const ok = { status: 'measured' as const, reason: null }

  function page(evaluation: RegistryEvaluation, over: Partial<RegistryModel> = {}): string {
    const base = model()
    const s = data()
    s.slots.find((x) => x.slot_key === '5d-large')!.models = [model({ provenance: { ...base.provenance, evaluation }, ...over })]
    return render(s)
  }
  const dd = (label: string, html: string) => html.match(new RegExp(`${label}</dt><dd style="margin:0">([^<]*)<`))?.[1]

  it('hides a fill-in AUC and precision and says why, with no number', () => {
    const html = page({
      ...EMPTY_EVAL,
      held_out: { accuracy: 0.9, precision: null, recall: null, f1: null, roc_auc: null },
      checks: {
        held_out_roc_auc: { status: 'placeholder', reason: AUC_FILL },
        held_out_precision: { status: 'placeholder', reason: PREC_FILL },
        at_threshold_precision: null,
      },
    })
    expect(dd('AUC', html)).toBe(AUC_FILL)
    expect(dd('Precision \\(standard cut-off\\)', html)).toBe(PREC_FILL)
    expect(dd('AUC', html)).not.toContain('0.500')
  })

  it('keeps an ambiguous stored number with its label and gives it no range', () => {
    const html = page({
      ...EMPTY_EVAL,
      at_threshold: { precision: 0, n_signals: null, interval_95: null },
      held_out: { accuracy: null, precision: null, recall: null, f1: null, roc_auc: 0.5 },
      checks: {
        held_out_roc_auc: { status: 'ambiguous', reason: AUC_UNSURE },
        held_out_precision: null,
        at_threshold_precision: { status: 'ambiguous', reason: LINE_UNSURE },
      },
    })
    expect(dd('AUC', html)).toBe(`0.500 (${AUC_UNSURE})`)
    expect(dd('Confident calls', html)).toBe(`0.0% (${LINE_UNSURE})`)
    expect(dd('Confident calls', html)).not.toContain('95% range')
  })

  it('shows a measured 0.5 AUC as a plain number', () => {
    const html = page({
      ...EMPTY_EVAL,
      held_out: { accuracy: null, precision: null, recall: null, f1: null, roc_auc: 0.5 },
      checks: { held_out_roc_auc: ok, held_out_precision: null, at_threshold_precision: null },
    })
    expect(dd('AUC', html)).toBe('0.500')
  })

  it('labels ambiguous window values and counts only measured windows in the precision spread', () => {
    const fold = FULL_EVAL.walk_forward.folds[0]!
    const html = page({
      ...FULL_EVAL,
      walk_forward: {
        ...FULL_EVAL.walk_forward,
        n_folds: 2,
        n_scored: 2,
        folds: [
          { ...fold, checks: { roc_auc: ok, precision: ok } },
          { ...fold, fold: 2, roc_auc: 0.5, precision: 0, n_signals: null, interval_95: null,
            checks: { roc_auc: { status: 'ambiguous', reason: AUC_UNSURE }, precision: { status: 'ambiguous', reason: LINE_UNSURE } } },
        ],
      },
    })
    expect(html).toContain(`AUC 0.500 (${AUC_UNSURE})`)
    expect(html).toContain(`0.0% (${LINE_UNSURE})`)
    expect(html).toMatch(/Precision per window<\/dt><dd style="margin:0">lowest [^<]* \(from 1 window\)</)
  })

  it('shows a labelled evidence value with its note, and a measured one alone', () => {
    const labelled = { label: 'Held-out AUC (one historical split; not top-5 performance)', value: 0.5, note: AUC_UNSURE }
    expect(metricText(labelled)).toBe(`0.500 (${AUC_UNSURE})`)
    expect(metricText({ label: 'x', value: 0.61 })).toBe('0.610')
    expect(metricText({ label: 'x', value: null, note: AUC_FILL })).toBe(AUC_FILL)
  })

  it('shows the stored number with its label when the count says no calls but the precision is not zero (ambiguous wins)', () => {
    const html = page({
      ...EMPTY_EVAL,
      at_threshold: { precision: 0.3, n_signals: 0, interval_95: null },
      checks: { held_out_roc_auc: null, held_out_precision: null, at_threshold_precision: { status: 'ambiguous', reason: LINE_UNSURE } },
    })
    expect(dd('Confident calls', html)).toBe(`30.0% (${LINE_UNSURE})`)
  })

  it('still says no confident calls when the count is zero and nothing is flagged', () => {
    const html = page({ ...EMPTY_EVAL, at_threshold: { precision: null, n_signals: 0, interval_95: null } })
    expect(dd('Confident calls', html)).toBe('No confident calls were made in this test')
  })

  it('words an unscored window in plain English, with the one-outcome reason matching the placeholder wording', () => {
    const fold = FULL_EVAL.walk_forward.folds[0]!
    const html = page({
      ...FULL_EVAL,
      walk_forward: {
        ...FULL_EVAL.walk_forward,
        n_folds: 3,
        n_scored: 1,
        folds: [
          fold,
          { ...fold, fold: 2, scored: false, skipped_reason: 'test window has only one class' },
          { ...fold, fold: 3, scored: false, skipped_reason: 'something new' },
        ],
      },
    })
    expect(html).toContain('Window 2: not scored (the test period had only one outcome, so no score can be worked out)')
    expect(html).toContain('Window 3: not scored (something new)')
    expect(html).not.toContain('only one class')
  })

  it('always shows a note next to a stored number, for every ambiguous reason (a fill-in is already null)', () => {
    const reasons = [
      AUC_UNSURE,
      'The stored test-set counts disagree with each other, so it is unclear whether this was measured.',
      'The row says the test set had one outcome, where no AUC can be measured, yet a value is stored.',
      'The row says no confident calls were made, yet a precision is stored.',
      'The row says the model made no positive calls, yet a precision is stored.',
    ]
    for (const note of reasons) expect(metricText({ label: 'x', value: 0.63, note })).toBe(`0.630 (${note})`)
    expect(metricText({ label: 'x', value: 0.61 })).toBe('0.610')
  })

  it('treats a missing check like before (older server) and adds no verdict words or colours', () => {
    const html = page(FULL_EVAL)
    expect(dd('AUC', html)).toBe('0.610')
    const block = html.slice(html.indexOf('data-testid="history-test"'))
    expect(block.toLowerCase()).not.toMatch(/recommend|should|\bgood\b|\bbad\b|\bpass|\bfail|verdict|approved|buy|safe/)
    expect(html).not.toMatch(/color:\s*(red|green)/)
  })
})

describe('Live record (V2-M03-T02)', () => {
  const share = (n: number, k: number, range: { low: number; high: number } | null = null) => ({ n, k, share: n ? k / n : null, range })
  const group = (over: Partial<LiveRecordGroup> = {}): LiveRecordGroup => ({
    label_kind: 'barrier', graded: 40, days: 12, matched: share(40, 30), yes_calls: { ...share(8, 2), days: 7 },
    range_shown: false, waiting: 5, ended_not_graded: 2, ...over,
  })
  const live = (groups: LiveRecordGroup[]): RegistryLiveRecord => ({ min_days: 20, groups })
  function liveHtml(rec: RegistryLiveRecord | null | undefined): string {
    const base = model()
    const s = data()
    s.slots.find((x) => x.slot_key === '5d-large')!.models = [model({ provenance: { ...base.provenance, live_record: rec } })]
    const html = render(s).replace(/<!-- -->/g, '').replace(/&#x27;/g, "'").replace(/&quot;/g, '"')
    return html.slice(html.indexOf('data-testid="live-record"'))
  }
  const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')

  it('says Not recorded when the model has no stored calls, and when an older backend sends nothing', () => {
    for (const rec of [null, undefined, live([])]) expect(text(liveHtml(rec))).toContain('Not recorded: no stored calls for this model yet.')
  })

  it('shows both lines with their exact labels, the day count, and the two pending counts', () => {
    const t = text(liveHtml(live([group()])))
    for (const w of [
      'Live record (the calls this model really made, once their time was up)',
      'Asked: reach the target before the stop',
      '40 on 12 separate prediction days',
      'Calls that matched the outcome (yes and no calls together) 30 of 40 Range',
      'Yes calls that reached the target 2 of 8 Range',
      'Waiting for the horizon to end 5',
      'Horizon ended but not graded yet 2 (a data note, not a model result)',
    ]) expect(t).toContain(w)
  })

  it('shows "Not enough days yet (N of 20)" under the day minimum and no range', () => {
    const t = text(liveHtml(live([group()])))
    expect(t).toContain('Not enough days yet (12 of 20)')
    expect(t).toContain('Not enough days yet (7 of 20)')
    expect(t).not.toContain('at least this uncertain: ')
  })

  it('shows counts only, with no percentage, below the day minimum', () => {
    const t = text(liveHtml(live([group()])))
    expect(t).not.toMatch(/\d%/)
  })

  it('counts the yes line by its own days: 20 days overall shows the matched range, 3 yes-call days does not', () => {
    const g = group({ days: 20, range_shown: true, matched: share(40, 30, { low: 0.6, high: 0.86 }), yes_calls: { ...share(3, 1), days: 3 } })
    const t = text(liveHtml(live([g])))
    expect(t).toContain('Range, at least this uncertain: 60.0% to 86.0%')
    expect(t).toContain('Yes calls that reached the target 1 of 3 Range for that Not enough days yet (3 of 20)')
    expect(t).not.toContain('33.3%')
  })

  it('shows the range, labelled "at least this uncertain", once the days are there', () => {
    const r = { low: 0.6, high: 0.86 }
    const g = group({ days: 20, range_shown: true, matched: share(40, 30, r), yes_calls: { ...share(8, 2, { low: 0.07, high: 0.59 }), days: 20 } })
    const t = text(liveHtml(live([g])))
    expect(t).toContain('Range, at least this uncertain: 60.0% to 86.0%')
    expect(t).toContain('Range, at least this uncertain: 7.0% to 59.0%')
    expect(t).not.toContain('Not enough days yet')
  })

  it('keeps barrier and endpoint answers in separate groups', () => {
    const html = liveHtml(live([group(), group({ label_kind: 'endpoint' })]))
    expect(html.match(/data-testid="live-group"/g)).toHaveLength(2)
    expect(text(html)).toContain('Asked: be at or above the target when the time is up')
  })

  it('shows no share, never 0%, when nothing is graded yet', () => {
    const t = text(liveHtml(live([group({ graded: 0, days: 0, matched: share(0, 0), yes_calls: { ...share(0, 0), days: 0 }, waiting: 3 })])))
    expect(t).toContain('Calls graded Not recorded')
    expect(t).not.toContain('0.0%')
  })

  it('is plain: no single "accuracy" word, no verdict words, no colour, no button', () => {
    const html = liveHtml(live([group()]))
    const block = html.slice(0, html.indexOf('Forward evidence') > 0 ? html.indexOf('Forward evidence') : undefined)
    expect(text(block).toLowerCase()).not.toMatch(/accura|proven|proved|passed|failed|good|bad|recommend|buy|sell/)
    expect(block).not.toMatch(/color|background|<button/)
    expect(text(block)).toContain('the true range is wider; it is not a forecast')
    expect(text(block)).toContain('not the confidence line used for trades')
  })
})
