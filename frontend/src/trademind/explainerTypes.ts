// What POST /assistant/ask returns. On its own so the browser tests can use the shape without the API client.
export interface ExplainerSource {
  id: string
  label: string
  as_of: string | null
}

export interface ExplainerAnswer {
  status: 'answered' | 'refused' | 'unsupported' | 'limit' | 'unavailable'
  kind: string | null
  answer: string
  sentences: { text: string; source: string }[]
  sources: ExplainerSource[]
  as_of: string | null
  note: string | null
  disclaimer: string
}
