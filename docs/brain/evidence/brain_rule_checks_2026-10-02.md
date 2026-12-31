# Four checks of simple Brain rules (2 October 2026)

Written on 31 December 2026 (IST) for the register of past tests. These four checks had a script and a note in
`docs/brain/BUILD_NOTES.md`, and no report of their own. **Nothing was run again for this page.** Every quoted line below is copied
from those notes, which stay the record.

All four ask about the same trade: did a watch-list stock reach +8% before −4% within 15 trading days?

## Market labels (M04)

Script: `m04_labels_vs_outcomes.py`. Question: after a day with a cautious market label, did stocks do worse?

> **M04 (2026-10-02): the spec's caution goes AGAINST this data.** Watch-list stocks, +8% before −4% in 15 trading days, by market
> label (Aug 2021–Sep 2026): up-trend 16.9% (−0.05 R), correction 16.9%, bear phase 29.2% (+0.12 R), recovery 10.1% (−0.29 R),
> unknown 29.6% (+0.37 R), crash 55.1% (+1.0 R).

The notes keep the cautious rule all the same: there were few separate events, and the stock list favours buying after a fall.

## Similar past cases (M05)

Script: `m05_memory_walk_forward.py`. Question: does looking up similar past cases say what happens next?

> **M05 (2026-10-02): similar-case memory does not predict on unseen months.** 46 months, 46,109 stock-days, walk-forward (only cases
> known before each month): AUC 0.520, Brier 0.1491 vs 0.1457 for the plain average; matches scored 40%+ came true 22.5%.

## Chart setups (M12)

Script: `m12_setups_vs_any_day.py`. Question: does a chart setup beat any other day?

> any day 17.6%: pullback 16.7%, breakout 16.4%, tight base 13.0%, **breakdown 20.4%**

## Delivery rule (M12)

Script: `m12_delivery_rules.py`. Question: does high delivery come before a rise?

> the build book's delivery rule ("above average 3 of 5 days") fired on 53% of days with no edge (18.8%), 1.2× fired on 6% and
> reached 22.3%

## Limits

- The stocks are today's watch list, so stocks that were dropped earlier are missing.
- The scripts read the local database as it was on the day they ran. A new run may give other figures.
- The notes record no code version and no costs for these checks.
