// Which money a Portfolio screen shows: practice (Paper) or the owner's real Zerodha account (Real).
// One place, so every Portfolio screen carries exactly one indicator and the wording cannot drift.
// Pure data and functions (tested); TradeMindApp.tsx renders the strip from it.

import { matches } from './menu'

export type BookKind = 'paper' | 'real'
export type Book = { kind: BookKind; name: string; note: string }

const BOOKS: { to: string; book: Book }[] = [
  {
    to: '/trademind/positions',
    book: {
      kind: 'paper',
      name: 'Bot (Paper)',
      note: 'Every figure on this screen is practice money from the bot\u2019s paper trading. No real money is involved.',
    },
  },
  {
    to: '/trademind/testing',
    book: {
      kind: 'paper',
      name: 'Testing (Paper)',
      note: 'Manual practice trades with their own practice money. Not the bot\u2019s book and not real money.',
    },
  },
  {
    to: '/trademind/manual-test',
    book: {
      kind: 'paper',
      name: 'Manual test (Paper)',
      note: 'Your own practice buys, kept in the Testing book. Not the bot\u2019s picks and not real money.',
    },
  },
  {
    to: '/trademind/holdings',
    book: {
      kind: 'real',
      name: 'My Zerodha (Real)',
      note: 'Real money in your Zerodha account. Actions on this screen can place real orders.',
    },
  },
  {
    to: '/trademind/portfolio',
    book: {
      kind: 'paper',
      name: 'Paper Overview',
      note: 'The bot\u2019s paper book only. Real holdings and testing trades are not included in these figures.',
    },
  },
]

/** The book a Portfolio screen shows, or undefined for any other screen. `showsTestTrades`: this viewer's Portfolio
 *  page opens the manual test trades instead of the bot's paper overview (new look: owner and testers). */
export function bookOf(path: string, showsTestTrades = false): Book | undefined {
  const at = path.toLowerCase() // routes ignore upper case, so the label must too
  const to = showsTestTrades && matches(at, '/trademind/portfolio') ? '/trademind/testing' : at
  return BOOKS.find((b) => matches(to, b.to))?.book
}

export type MoneyLabel = { text: string; title: string; real: boolean }

const PRACTICE: MoneyLabel = { text: 'Practice · paper money', title: 'Everything here is paper trading', real: false }

/** The new look's money badge beside the menu. A page that shows real shares must never be called practice, and
 *  followed stocks must never be called real shares: only a Groww account that has been read (`growwRead`: the server
 *  names a last good sync) holds shares really bought there. Until that is known the badge claims neither.
 *  `ownRealTrades`: this viewer's Trading History also lists their own Zerodha trades. */
export function moneyLabel(anyCase: string, growwRead = false, ownRealTrades = false): MoneyLabel {
  const path = anyCase.toLowerCase() // routes ignore upper case, so the label must too
  if (ownRealTrades && matches(path, '/trademind/records')) {
    return { text: 'Practice and real money', title: 'Rows marked Real are your own Zerodha trades. The others are paper trading.', real: true }
  }
  if (matches(path, '/trademind/holdings')) {
    return { text: 'Real money', title: 'This page shows the real Zerodha account', real: true }
  }
  if (matches(path, '/trademind/groww-tracker')) {
    return growwRead
      ? { text: 'Your real Groww shares', title: 'Shares bought in Groww with real money. This app places no Groww orders.', real: true }
      : { text: 'Stocks you follow', title: 'Stocks saved to your list. This page places no orders.', real: false }
  }
  return PRACTICE
}
