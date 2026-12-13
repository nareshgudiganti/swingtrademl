// One wording for "the stored price history still carries a split": used by the corporate-actions block and by the data
// checks' split note, so the page says one thing (#464 step 0). Display only.

const shortDay = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

/** "Price history not adjusted for a split on 20 Nov." */
export const unadjustedSentence = (kind: string, exDate: string) => `Price history not adjusted for a ${kind} on ${shortDay(exDate)}.`

/** The action's kind as the corporate-actions block names it, read from the split note's ratio label ("2-for-1 split",
 *  "1:1 bonus"): a bonus says bonus, everything else says split. */
export const kindFromRatio = (ratio: string | null | undefined) => (/bonus/i.test(ratio ?? '') ? 'bonus' : 'split')
