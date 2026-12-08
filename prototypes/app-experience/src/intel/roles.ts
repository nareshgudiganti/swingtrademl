// Who sees which screen in the prototype. This is the visibility the M7 capability registry (TARGET-ARCH §7) would
// serve as one map; the prototype hard-codes it so the screens can show "why can't I see this".

import type { Role } from './types'

export type ScreenId =
  | 'dashboard' | 'today' | 'discover' | 'stock' | 'watchlist' | 'portfolio' | 'groww'
  | 'market' | 'reports' | 'observatory' | 'admin' | 'settings' | 'inventory'

export interface ScreenDef {
  id: ScreenId
  label: string
  /** Shown in the menu (the stock page is reached from other screens). */
  inMenu: boolean
  roles: Role[]
  whyHidden?: string
}

const ALL: Role[] = ['owner', 'tester', 'member', 'free']

export const SCREENS: ScreenDef[] = [
  { id: 'dashboard', label: 'Dashboard', inMenu: true, roles: ALL },
  { id: 'today', label: 'Today', inMenu: true, roles: ALL },
  { id: 'discover', label: 'Discover', inMenu: true, roles: ALL },
  { id: 'stock', label: 'Stock', inMenu: false, roles: ALL },
  { id: 'watchlist', label: 'Watchlist', inMenu: true, roles: ALL },
  { id: 'portfolio', label: 'Portfolio', inMenu: true, roles: ALL },
  { id: 'groww', label: 'Groww Tracker', inMenu: true, roles: ['owner', 'tester', 'member'], whyHidden: 'Groww Tracker is part of the Pro plan.' },
  { id: 'market', label: 'Market', inMenu: true, roles: ALL },
  { id: 'reports', label: 'Reports', inMenu: true, roles: ['owner', 'tester', 'member'], whyHidden: 'Reports are part of the Pro plan.' },
  { id: 'observatory', label: 'Research', inMenu: true, roles: ['owner', 'tester'], whyHidden: 'Research shows models that are still being tested. Only the owner and testers see it.' },
  { id: 'admin', label: 'Admin', inMenu: true, roles: ['owner'], whyHidden: 'Admin is for the owner only.' },
  { id: 'settings', label: 'Settings', inMenu: true, roles: ALL },
  { id: 'inventory', label: 'About this prototype', inMenu: true, roles: ALL },
]

export function canSee(role: Role, id: ScreenId): boolean {
  return SCREENS.find((s) => s.id === id)!.roles.includes(role)
}

export const ROLE_LABEL: Record<Role, string> = {
  owner: 'Owner',
  tester: 'Tester',
  member: 'Member (Pro)',
  free: 'Free plan',
}

/** Smaller limits by plan, shown on the screens that apply them. */
export const LIMITS: Record<Role, { discoverRows: number | null; historySessions: number | null; seesResearch: boolean; seesProvenance: boolean }> = {
  owner: { discoverRows: null, historySessions: null, seesResearch: true, seesProvenance: true },
  tester: { discoverRows: null, historySessions: null, seesResearch: true, seesProvenance: true },
  member: { discoverRows: null, historySessions: null, seesResearch: false, seesProvenance: false },
  free: { discoverRows: 3, historySessions: 3, seesResearch: false, seesProvenance: false },
}
