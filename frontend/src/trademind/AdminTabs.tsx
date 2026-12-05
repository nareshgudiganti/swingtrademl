// Admin's two rows (design 2026-12-05): the six entries, and the pages inside the current one. Data comes from
// menu.ts (ADMIN_GROUPS). Display only: every page keeps its own owner check and the server enforces access.
import { Fragment, useEffect, useRef } from 'react'
import { Link, NavLink } from 'react-router-dom'

import { ADMIN_GROUPS, adminGroupFor, matches } from './menu'

/** On a narrow screen the rows scroll sideways: centre the current link. Only the row moves, never the page. */
function centreInRow(link: HTMLElement | null | undefined) {
  const row = link?.parentElement
  if (!link || !row) return
  const a = link.getBoundingClientRect()
  const b = row.getBoundingClientRect()
  row.scrollLeft += a.left - b.left - (b.width - a.width) / 2
}

/** The six entries. The current one is the group holding this path, not only its first page. */
export function AdminEntries({ path }: { path: string }) {
  const current = adminGroupFor(path)?.id
  const currentLink = useRef<HTMLAnchorElement>(null)
  useEffect(() => centreInRow(currentLink.current), [path])
  return (
    <>
      {ADMIN_GROUPS.map((g) => {
        const on = g.id === current
        const first = g.pages[0]!.to
        return (
          <Link
            key={g.id}
            to={first}
            ref={on ? currentLink : undefined}
            className={on ? 'active' : ''}
            // "page" when the link is the page on screen, otherwise "the current one of this set".
            aria-current={on ? (matches(path, first, true) ? 'page' : 'true') : undefined}
          >
            {g.label}
          </Link>
        )
      })}
    </>
  )
}

/** The pages of the current entry. Nothing when the entry has one page. */
export default function AdminTabs({ path }: { path: string }) {
  const group = adminGroupFor(path)
  const nav = useRef<HTMLElement>(null)
  useEffect(() => centreInRow(nav.current?.querySelector<HTMLElement>('a.active')), [path])
  if (!group || group.pages.length < 2) return null
  return (
    <nav ref={nav} className="tm-subnav" aria-label={`${group.label} pages`} data-testid="admintabs">
      {group.pages.map((pg) => (
        <Fragment key={pg.to}>
          {group.heading?.before === pg.to && <span className="tm-subnav-head">{group.heading.text}:</span>}
          <NavLink to={pg.to} className={({ isActive }) => (isActive ? 'active' : '')}>
            {pg.label}
          </NavLink>
        </Fragment>
      ))}
    </nav>
  )
}
