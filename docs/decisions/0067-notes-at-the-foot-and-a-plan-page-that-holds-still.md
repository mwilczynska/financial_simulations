# ADR 0067: notes at the foot of the page, a Plan page that holds still, and all paths first on Paths

Date: 2026-12-06.

Status: accepted; implemented and tested. Refines the app layout of
[ADR 0047](0047-app-layout-and-one-visual-system.md).

## Context

**User requests** (6 December 2026):

- the Paths page should open on all paths;
- the yellow warning boxes should not sit at the top of the pages, but at the bottom;
- on the Plan page, boxes popping in and out move the user around the page; entering portfolio weights that do not
  total 100% makes the screen jump, and adding a portfolio to compare jumps the screen to the top.

**Measured** in the in-app browser on 6 December 2026, at 1,500 by 950, with the scroll position of the page's
scrolling element logged on each scroll event. On the Investments tab, scrolled so that *Other portfolios to
compare* was 837 px from the top (scroll 753, page 1,703 px tall), raising it from 0 to 1 moved the scroll to 284
while the page shrank to 1,235 px, then to 858 as it grew to 2,065 px.

The cause: the new portfolio starts with both "same mix" boxes ticked, which the plan rejects, so the app drew again
with the list of problems **above** the inputs. Streamlit knows each element by its position, so every element of
the page moved to a new position and was redrawn; while it was redrawn the page was shorter and the browser moved
the scroll position up. A weight off 100% did the same, and any message that appears beside an input moves the
elements after it in the same way, on a smaller scale.

The yellow boxes at the top were on the Outcomes page: the run's notes (such as the return currency), paths left
out as unsupported, and, under the outcome tiers, a horizon that stops before age 90. Paths, Markets and Method had
none.

## Alternatives considered

- **Keep the problems at the top in a placeholder that is always drawn.** Positions stay, but the inputs still move
  down by the list's height when it appears.
- **Problems only in the top bar.** The bar is narrow; a list of field names does not fit.
- **Drop the messages beside inputs.** They say what is wrong where it is entered.
- **Notes collapsed in an expander at the top.** Still above the results, and easy to miss.

## Decision

- **Plan page.** The list of problems is drawn at the foot of the page, after the tabs; the bar's status still reads
  *Plan has problems to fix* and *Run plan* stays disabled. A message beside an input is drawn by `theme.notice`,
  which always draws a placeholder and fills it only when there is a message, so nothing after it changes position.
  The total of a portfolio's weights is one line either way: grey when it is 100%, orange with a warning sign when it
  is not.
- **Outcomes page.** The run's notes, the unsupported paths and the short-horizon warning are gathered by
  `run_notes` and drawn in a *Notes on this run* card at the foot of the page, after the open tab. The line under
  the title ends with how many notes there are.
- **Paths page.** The picker lists the all-paths group first, then the median-ending path, then the other groups and
  every path, and opens on all paths.

## Reasons and evidence

- **User requirements:** all three requests above.
- **Measured cause:** the scroll log above; the same steps after the change are under *Implementation and
  validation*.
- **Engineering judgement:** keeping the messages beside their inputs, the line under the Outcomes title that
  points to the notes, and the one-line weights total.

## Consequences

- What is wrong with a plan is at the foot of the Plan page, which may be off screen; the bar's status and the
  disabled *Run plan* show that there is something to fix, and the message beside the input says what.
- A note that qualifies the headline (paths left out, a short horizon) is no longer next to it; the line under the
  title says notes exist.
- A message beside an input still pushes what is below it down by its own height when it appears, without redrawing
  it.
- Conditional captions on the Plan page (for example under *Where your pay goes*) are unchanged; they are a line
  each.

## Implementation and validation

- **Code:** `ui/theme.py` (`notice`), `ui/app.py` (the problems at the foot), `ui/inputs.py` (`weights_editor` and
  the messages beside inputs), `ui/outcomes_page.py` (`run_notes` and the notes card), `ui/paths_page.py`
  (`choices_for`).
- **Methodology:** [plan-and-app.md](../methodology/plan-and-app.md) (*App layout*, *One path in full, or a group*).
- **Tests:** `tests/test_plan.py` (the Paths picker opens on all paths with the median path second, and each
  strategy keeps its own choice; the messages beside inputs are still warnings); the full suite.
- **In the browser (6 December 2026),** the same steps as above: raising *Other portfolios to compare* to 1 left the
  scroll at 753 and the box 837 px from the top, with the problems below the new portfolio; a weight raised from
  40% to 45% fired no scroll event, turned the total line orange in place and listed the problem at the foot.
  The Outcomes page showed its four notes in the card at the foot; the Paths page opened on *Group: all paths*.
