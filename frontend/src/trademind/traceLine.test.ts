// #261 S3 (X5): a failed Brain run keeps the steps that finished, with status "finished". The trace line must
// say so plainly, never "did not answer ... the simple built-in rule answered instead".
import { describe, expect, it } from 'vitest'

import type { BrainTraceEvent } from '../api/types'
import { traceLine } from './vocab'

describe('traceLine', () => {
  it('names a step that finished before the run failed', () => {
    const e: BrainTraceEvent = {
      step: 'perceive',
      module_id: '',
      status: 'finished',
      reason: 'step 1 of 8',
      ms: 0,
      version: '',
    }
    const line = traceLine(e)
    expect(line).toContain('perceive')
    expect(line).toContain('finished before the run failed')
    expect(line).not.toMatch(/did not answer|built-in rule/)
  })

  it('keeps the existing wording for a module that answered', () => {
    const e: BrainTraceEvent = { step: 'perceive', module_id: 'M01', status: 'used', reason: '', ms: 3, version: '1.0.0' }
    expect(traceLine(e)).toMatch(/answered$/)
  })
})
