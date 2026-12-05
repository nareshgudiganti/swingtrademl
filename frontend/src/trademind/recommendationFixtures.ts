// Test fixtures for #697: the server's `recommendation` block on a Brain idea.
import type { IdeaRecommendation } from '../api/types'

export const ACTIONABLE: IdeaRecommendation = {
  status: 'recommendation',
  actionable: true,
  reasons: [],
  experiment: null,
  validated_model: { model_name: 'm', model_version: 'v1', policy_code: 'p', evidence_path: 'e' },
}

export const EXPERIMENT: IdeaRecommendation = {
  status: 'research_experiment',
  actionable: false,
  reasons: [
    { code: 'HORIZON_MISMATCH', text: 'The score looks a shorter window ahead than the plan runs.' },
    { code: 'MODEL_NOT_VALIDATED', text: 'No model is validated for this plan.' },
  ],
  experiment: 'five-day score under a fifteen-day plan',
  validated_model: null,
}

export const HOLDING_REC: IdeaRecommendation = {
  status: 'not_applicable',
  actionable: false,
  reasons: [],
  experiment: null,
  validated_model: null,
}
