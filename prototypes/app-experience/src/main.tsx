import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

// The real app's design system (reused, unchanged), then the prototype's own small additions.
import '../../../frontend/src/trademind/trademind.css'
import '../../../frontend/src/trademind/newlook.css'
import '../../../frontend/src/trademind/newlook-w2.css'
import './proto.css'
import App from './App'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
