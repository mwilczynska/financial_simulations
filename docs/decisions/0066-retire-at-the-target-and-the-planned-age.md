# ADR 0066: retire only once both the wealth target and the planned age are reached

Date: 2026-12-06.

Status: accepted; implemented and tested. Extends [ADR 0063](0063-retire-at-a-wealth-target.md), whose rule stays
the default. The user asked for it on 6 December 2026 and chose what a path short of the target does; the rest is
engineering judgement and can be changed.

## Context

Under ADR 0063 a path retires at the wealth target or at the planned retirement age, whichever comes first. The user
found that some paths then retire very early, and that their self-funded share falls: the money has to last longer,
and there are more years before super and the Age Pension can be drawn. They asked for an option under which
retirement happens only once wealth has reached the target **and** the person has reached the minimum age.

ADR 0063 already had `earliest_retirement_age`, which stops the target retiring anyone before a birthday, but the
planned age still retires every path that has not reached the target. What was missing was a rule in which the
planned age is the floor, and a path short of the target keeps working past it.

## Alternatives considered

- **Use the existing boxes.** *Not before age* as the minimum and the planned age set high as a cap gives the same
  window, but the planned age then means "latest age", which is not what the user reads it as.
- **No cap: work until the target, to the end of the plan.** Some paths would never retire, every retirement
  measure would need a case for that, and salary would run to any age.
- **A cap, or 0 for no cap.** The most flexible, with both costs of the previous alternative.
- **A cap the user sets** (the user's choice when asked).

## Decision

- **Rule.** `person.retire_at_wealth_rule` is `either` (the default, ADR 0063) or `both`. Under `both` a path
  retires on the day after its wealth in today's dollars first closes at or above the target, not before the
  planned retirement age (`retirement_age`). A path already at or above the target at the close before that
  birthday retires on it.
- **Cap.** `person.latest_retirement_age` (default 70, 18 to 80) is the latest age under `both`: a path that has
  not reached the target by that birthday retires on it. It may not be before `retirement_age`.
- **One window.** `plan.retirement_window(plan)` gives `(earliest, latest)`: without a target `(0,
  retirement_age)`; `either`, `(earliest_retirement_age, retirement_age)`; `both`, `(retirement_age,
  latest_retirement_age)`. The ledger's `WealthTarget.earliest`, the scenario's retirement date, the run notes, the
  *When you retire* card and plot, the "Retire by" marker, the Markets analysis and the plan-in-brief text all read
  it. The ledger itself is unchanged.
- **Checks.** Each rule's unused age is kept in the file and not checked, and neither is checked without a target
  (the app greys both out then). The app says beside the box when the age in use is on the wrong side of the
  planned age.
- **App.** Plan, You: *Retire when you reach* with *The target or the planned age* and *The target and the planned
  age*. The box beside it is *Not before age (0 = any)* under the first and *Latest age* under the second, in the
  same place and size. The *When you retire* card and plot give the 10th percentile as *one path in ten retired
  by* that age (was *before*): under `both` it is often the planned age itself, which no path retires before.

## Reasons and evidence

- **User requirement:** the AND rule, and a latest age for paths that never reach the target (asked on 6 December
  2026, with no cap and a cap with 0 for none as the other choices).
- **Engineering judgement:** the planned age as the floor, the default of 70, a close at or above the target before
  the planned birthday counting as reached on it, and not checking the unused age.
- **Why no new calculation is needed:** ADR 0063 already runs to the first close in a window of dates and continues
  from the saved state; both rules are windows.

## Consequences

- Under `both` no path retires before the planned age, so the retirement-age spread sits at and above it; a path
  can work well past it in a poor market, up to the latest age.
- A path whose wealth was above the target and dipped below it just before the planned birthday keeps working
  until the next close at or above it.
- A horizon that ends before the latest age leaves a path short of the target working to the end of the run, as for
  a fixed retirement age beyond the horizon.
- *Reached the target early* stays the share of paths that retired before the latest age.

## Implementation and validation

- **Code:** `retirement/plan.py` (`RETIREMENT_RULES`, the two fields and their checks, `retirement_window`,
  `wealth_target`, `build_inputs`), `retirement/default_plan.toml`, `retirement/outcomes.py` (`retirement_ages`
  adds `earliest` and `rule`), `retirement/flows.py` (`milestones`), `retirement/analysis.py`
  (`retirement_start`), `reporting/plan.py` (both retirement-age plots), `ui/inputs.py`, `ui/outcomes_page.py`,
  `ui/results.py` (`strategy_text`), `ui/more_pages.py`, `ui/method_page.py`.
- **Methodology:** [plan-and-app.md](../methodology/plan-and-app.md),
  [retirement-ledger.md](../methodology/retirement-ledger.md).
- **Tests:** `tests/test_plan.py::test_a_wealth_target_and_the_planned_age_must_both_be_reached` (the window for
  each rule and without a target, the check on the latest age, the file round trip, the run note, every path's date
  between the two birthdays, each path's ledger equal to the ordinary ledger for its date, wealth below the target
  from the close before the planned birthday to the close before the date, the summary, marker and plot);
  `::test_app_shows_when_the_paths_retire_for_a_wealth_target` (the rule's box, and the age box that follows it).
- **A run in the app (6 December 2026):** the example plan, 100 paths, a target of $1,500,000, a planned age of 55
  and a latest age of 70: median retirement age 55.6, 10th percentile 55.0 (at least one path in ten retired on
  the planned birthday), 90th percentile 59.0, no path before 55, and 98% reached the target before 70. The card,
  its chart and the run note were inspected.
