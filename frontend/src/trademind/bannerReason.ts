// The market banner's own reason, in plain English: the stored `banner.headline` of the brain run (the first reason
// the market judge or the safety layer wrote, e.g. "The market looks better today, but the brain waits for a second
// day to confirm before relaxing."). ONE source for every screen that shows the banner: no wording is made up here.
// When the run stored no reason the screen says so, instead of leaving the mode unexplained.

import type { BrainBanner } from '../api/types'

export const NO_BANNER_REASON = 'The brain did not store a reason for this market mode.'

/** The reason to show beside a market mode; null only when the run has no mode at all (the mode line says that). */
export function bannerReason(banner: BrainBanner): string | null {
  if (!banner.mode) return null
  const stored = banner.headline?.trim()
  return stored ? stored : NO_BANNER_REASON
}
