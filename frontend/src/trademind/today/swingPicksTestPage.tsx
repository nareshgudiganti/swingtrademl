// TEST ONLY. The old Swing Picks page (pages/Dashboard.tsx, no longer routed since oa5) was removed in cleanup S2 (#395).
// Two test files still check its moved parts together, so they render them through this small page, composed
// exactly as the old page did. Nothing in the app imports it.

import { useState } from 'react'

import { DEFAULT_HORIZON, type HorizonId } from '../horizons'
import { useLatestRun } from '../live'
import { BrainGate } from '../ui'
import { HowItWorks, SwingPicksHero, SwingPicksList } from './SwingPicks'

export default function SwingPicksTestPage({ initialHorizon = DEFAULT_HORIZON }: { initialHorizon?: HorizonId } = {}) {
  return (
    <BrainGate>
      <Body initialHorizon={initialHorizon} />
    </BrainGate>
  )
}

function Body({ initialHorizon }: { initialHorizon: HorizonId }) {
  const run = useLatestRun().data!
  const [win, setWin] = useState<HorizonId>(initialHorizon)
  return (
    <div className="tm-page tm-grid">
      <div className="tm-dash-top">
        <SwingPicksHero run={run} win={win} onWin={setWin} />
        <HowItWorks />
      </div>
      <SwingPicksList run={run} win={win} onWin={setWin} />
    </div>
  )
}
