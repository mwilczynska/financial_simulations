# ADR 0075: every split of a couple's wealth in one chart

Date: 2026-12-26.

Status: accepted; implemented and tested. Adds a view to the two of [ADR 0072](0072-couple-results-in-stages.md).

## Context

**User request** (26 December 2026): "one other option i'd like added is to the wealth pots. I'd like to add a plot that has all
the splits. person1 super, person2 super, person1 investments, person2 investments etc..."

ADR 0072 let a couple's wealth be stacked by account or by person, one at a time, because eight bands for each person's
accounts could not be told apart in the colours of the time. The request is for exactly those bands.

## Alternatives considered

- **A panel for each person.** Fewer bands in each, but the two cannot be compared at one date and the total is lost.
- **Lines instead of a stack.** Easier to follow one account, but they no longer add up to the household's wealth.
- **One stack with each person's hue in shades** (teal and orange, as by person). Three shades of one hue for each person are
  closer together than two.
- **One stack with each kind of account's hue in two shades** (chosen): investments blue, super purple and the pension green, as
  everywhere else in the app, darker for the first person and lighter for the second.

## Decision

The wealth panel on the Paths page, for one path and for a group, gets a third view, *By person and account*. So does *Who
holds what* on the Outcomes page, which had only the view by person. The two views of ADR 0072 stay, and stay the ones shown
first. One person's results are unchanged: by account is every split they have.

**The bands, from the bottom:** shared cash; the home loan's offset account; each person's investments, then joint ones; the
first person's super, then their pension; the second person's super, then theirs. An investment property and a home moved into
come above, and loans below zero, as in the other views. An account that stays empty is left out. In this order a person's super
turns into their pension in place.

**Medians.** For a group of paths each account's median is taken on its own, as in the view by account, so a person's bands need
not add up to their band in the view by person.

**Colours** (`palette.SPLIT_COLOURS`). Every two bands that touch in an ordinary plan differ enough for colour-blind and for other
readers, by the limits the app's other colours were checked against, whichever bands between them are empty: a partner with no
investments, no joint portfolio, and before and after each pension starts. A few bands that lie far apart are too close in
colour, such as the first person's investments and the second's super. They touch only if every band between them is empty, and
a white line separates all bands.

**A loan that is repaid** no longer draws a line through the stack. The charting library stacks an exact zero above zero, so in
the month a loan ended its band jumped to the top of the stack. A repaid loan is now drawn as a trace below zero, in all views.

## Reasons and evidence

- **User requirement:** each person's super and investments apart, in one plot.
- **Computed:** the colour differences above, with the palette checker used for ADR 0059.
- **Engineering judgement:** splitting super from the pension as the view by account does; the order; keeping the simpler views
  first.

## Consequences

- Up to nine bands above zero for accounts, with a legend of two lines. Clicking a legend item hides or shows that account.
- Small accounts are thin beside large ones, as in every stack; the hover box gives every balance.

## Implementation and validation

Code: `reporting/palette.py`, `ui/charts.py` (`own_accounts`, `accounts`, `wrapped_legend`), `ui/paths_page.py`, `ui/people.py`.
Methodology: [couples.md](../methodology/couples.md#results).

`tests/test_couple_plan.py`: the three views add up to the same total on one path, and the two views of *Who holds what* to the
household's accounts; the order and names of the bands, with unused ones left out; a colour of its own for each; a repaid loan
below zero; and the couple's app test opens both charts in the new view. In the browser (26 December 2026), an invented couple
with a joint portfolio, a home loan and an offset account: both pages, one path and all paths.
