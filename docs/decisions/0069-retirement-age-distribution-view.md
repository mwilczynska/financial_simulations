# ADR 0069: a distribution view of when the paths retire

Date: 2026-12-06.

Status: accepted; implemented and tested. Extends the *When you retire* card and plot of
[ADR 0063](0063-retire-at-a-wealth-target.md) and [ADR 0066](0066-retire-at-the-target-and-the-planned-age.md).

## Context

**User request** (6 December 2026): the *When you retire* card on the Outcomes page draws the share of paths
retired by each age, a cumulative distribution function; the user asked for a toggle to a probability distribution
plot as well.

The retirement ages are an empirical sample of n calculated paths with two lumps: with an earliest age, every path
at or above the target at the close before that birthday retires on it; and every path that has not reached the
target retires on the latest birthday. Between them the ages spread with the markets.

## Alternatives considered

- **A smoothed density (kernel density estimate).** A smooth curve, but it spreads each lump into ages no path
  retired at, including ages before the earliest and after the latest, and its look depends on a bandwidth
  that cannot be read from the chart.
- **A histogram with the lumps folded into the end bars, all one colour.** Simple, but the first bar would mix
  paths that waited for their birthday with paths that reached the target in that band, and the bar of paths short
  of the target would look like ordinary retirements.
- **The lumps as separate marks (spikes) beside a histogram of the rest.** Exact, but two kinds of mark on one axis
  with different meanings of height.
- **A histogram whose bars are split by how the paths retired.**
- **Both views at once instead of a toggle.** Doubles the card's height at the top of the Outcomes page; the PNG,
  which cannot toggle, does draw both.

## Decision

The histogram with split bars, behind a two-way control.

- **Control.** *Cumulative* (the stepped line, as before, and the default) and *Distribution*, at the top right of
  the card. The choice is kept for every result (one sticky key, `retirement_view`). The card is a Streamlit
  fragment, so switching redraws only the card; each view's chart is kept once built (ADR 0065).
- **Bands.** `retirement_bands(summary, width)` counts the paths whose age falls in [k·w, (k+1)·w), so a path
  retiring on a birthday counts in the band that starts there, and gives each band's share of all n paths. The
  width w (`band_width`) is the narrowest of 0.25, 0.5, 1 and 2 years that gives at most √n bars, with that limit
  kept between 8 and 40, over the ages from the first retirement to the latest age.
- **Kinds.** `retirement_kinds` splits each band: *At the target on turning* the earliest age (only with an earliest
  age), *Reached the target*, and *Short of the target at* the latest age. A path exactly on the latest birthday is
  short of it, as for the card's *Reached the target early*. Colours (`palette.RETIREMENT_COLOURS`): dark and series
  blue for the two ways of reaching the target, told apart by lightness; neutral grey for short of it.
- **Plot.** `retirement_age.png` draws both views, cumulative above and distribution below, on the same ages, from
  the same functions.

## Reasons and evidence

- **User requirement:** a toggle to a probability distribution view of the retirement ages.
- **Engineering judgement:** a histogram over a density for the two lumps; the band-width rule (the square root of
  the sample size is a common default bin count; rounded widths keep band edges on birthdays and readable); the
  split by kind; the names, colours and default view.

## Consequences

- The bars' heights depend on the band width and edges: with few paths a shape can change with the width. The
  cumulative view has no such choice and stays the default.
- The first bar can be tall when many paths are already at the target on turning the earliest age; its dark part
  says how much of it is that lump.
- The Compare page's *When you retire* card, one line for each portfolio, still has only the cumulative view.

## Implementation and validation

- **Code:** `retirement/outcomes.py` (`BAND_WIDTHS`, `band_width`, `retirement_kinds`, `retirement_bands`),
  `reporting/palette.py` (`RETIREMENT_COLOURS`), `ui/outcomes_page.py` (`retirement_card`,
  `retirement_distribution_chart`), `reporting/plan.py` (`write_retirement_age_plot`).
- **Methodology:** [plan-and-app.md](../methodology/plan-and-app.md).
- **Tests:** `tests/test_outcomes.py::test_retirement_bands_split_the_birthdays_at_each_end_from_the_target_reached_between`
  (band edges, the two lumps, shares adding to one, no earliest age, the band widths);
  `tests/test_plan.py::test_app_compares_portfolios_strategies_and_a_wealth_target` (switching to the distribution
  draws a different chart in the same place without an error);
  `tests/test_plan.py::test_a_wealth_target_sets_each_paths_retirement_date` (the plot is written).
- **Inspected (6 December 2026):** in the app, the invented default plan with a target of $1,600,000, not before
  55 and no later than 65, 100 calculated paths: one-year bands, 12% of paths at the target on turning 55, 3% short
  of it at 65, and hover boxes with each kind's paths and share. The PNG on synthetic ages under both rules (100 and
  1,000 paths: one-year and half-year bands).
