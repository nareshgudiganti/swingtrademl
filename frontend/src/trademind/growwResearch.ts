// #697: how a Groww link to a research experiment is worded. It is never described as following a recommendation.
export const GROWW_RESEARCH_LABEL = 'Research experiment, not a recommendation'

/** The label to show, or null when the link is not a research experiment. */
export const researchLabel = (x: { research_experiment?: boolean; research_label?: string | null } | null | undefined): string | null =>
  x?.research_experiment ? (x.research_label ?? GROWW_RESEARCH_LABEL) : null
