// Trading horizons: which time windows can produce a trading idea, and what evidence stands behind each.
// Owner decision 17 Oct (Phase 3a): two separate labels per horizon.
//  - Availability: does a supported trading strategy exist for this window?
//  - Validation: has that strategy shown acceptable evidence? (none has yet; 15 days is experimental)
// One table, so a horizon can later get its own model, evidence and status without redesigning screens.
// Labels only: nothing here changes what the brain decides or trades.

import { fiveDayQuestion, plan, servedValidation, validatedModelsFor } from './tradingRules'

export type HorizonId = '1d' | '5d' | '15d' | '30d' | '90d'
export type Validation = 'experimental' | 'validated'

export type Horizon = {
  id: HorizonId
  days: number
  title: string
  kind: string
  span: string
  available: boolean
  availabilityText: string
  /** null when there is no strategy to validate. */
  validation: Validation | null
  /** Research predictions that exist for this window but are not a trading strategy. */
  research?: string
  /** An owner-selected research experiment runs on this window (simulated, unproven; design rev 3). */
  experiment?: boolean
}

export const VALIDATION_TEXT: Record<Validation, string> = {
  experimental: 'Experimental, unproven',
  validated: 'Validated',
}

/** #697: validation comes from the server (`horizon_validation`, backed by `validated_models`). The hand-coded
 * value on a row is only the fallback text when the server sent nothing, and the fallback is never "validated". */
export function validationOf(days: number, fallback: Validation | null): Validation | null {
  const served = servedValidation(days)
  if (served === 'validated' && validatedModelsFor(days).length > 0) return 'validated'
  if (served === 'validated') return 'experimental' // the server names no model: never show validated without one
  if (served === 'not_validated') return 'experimental'
  return fallback === null ? null : 'experimental'
}

/** The availability text for a window: validated ideas, or research ideas only. */
export function availabilityOf(days: number, fallback: string): string {
  return validationOf(days, null) === 'validated' ? 'Validated trading ideas available' : fallback
}

const NONE = 'No supported trading strategy'

export const HORIZONS: Horizon[] = [
  { id: '1d', days: 1, title: '1 Day', kind: 'Next day', span: '1 trading day', available: false, availabilityText: NONE, validation: null },
  {
    id: '5d',
    days: 5,
    title: '5 Days',
    kind: 'Short swing',
    span: '3 - 7 trading days',
    available: false,
    availabilityText: NONE,
    get validation() {
      return validationOf(5, null)
    },
    // The window's numbers come from the server (read when used, not at import).
    get research() {
      return (
        `The older ML models make research predictions for this window (closes ${fiveDayQuestion()}). ` +
        'They are unvalidated and not a trading plan.'
      )
    },
    experiment: true,
  },
  {
    id: '15d',
    // The 15-day window is the brain's plan: its length comes from the server (read when used, not at import).
    get days() {
      return plan().days
    },
    get title() {
      return `${plan().days} Days`
    },
    kind: 'Medium swing',
    get span() {
      return `up to ${plan().days} trading days`
    },
    available: true,
    get availabilityText() {
      return availabilityOf(plan().days, 'Research ideas only: not a recommendation')
    },
    get validation() {
      return validationOf(plan().days, 'experimental')
    },
  },
  {
    id: '30d',
    days: 30,
    title: '30 Days',
    kind: 'Positional swing',
    span: '3 - 6 weeks',
    available: false,
    availabilityText: NONE,
    validation: null,
    experiment: true,
  },
  { id: '90d', days: 90, title: '3 Months', kind: 'Long swing', span: '6 - 12 weeks', available: false, availabilityText: NONE, validation: null },
]

export const DEFAULT_HORIZON: HorizonId = '15d'

export function horizonById(id: HorizonId): Horizon {
  return HORIZONS.find((h) => h.id === id)!
}
