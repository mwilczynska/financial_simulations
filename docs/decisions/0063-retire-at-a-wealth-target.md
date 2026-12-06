# ADR 0063: retire when wealth reaches a target, and at the retirement age at the latest

Date: 2026-12-05.

Status: accepted; implemented and tested. The user asked for it on 5 December 2026; the conventions below are
engineering judgement and can be changed. Extended by [ADR 0066](0066-retire-at-the-target-and-the-planned-age.md)
(6 December 2026): the rule below is now the default, `either`, beside a `both` rule in which the planned age is the
earliest age and `latest_retirement_age` the latest. The *When you retire* card and plot gained a distribution
view in [ADR 0069](0069-retirement-age-distribution-view.md).

## Context

The plan retires on a birthday. The user wants to compare that with retiring when total wealth reaches a target,
which makes the retirement age differ from one market path to the next.

The retirement date reaches into most of the ledger: pay and saving stop, retirement spending and its strategy
start, and super becomes accessible on retirement after preservation age, which moves an account-based pension's
start. Those are set up before the daily loop from one known date.

## Alternatives considered

- **Search over retirement dates with whole ledger runs.** Wealth is not monotonic in time, so a search needs
  many full runs per path.
- **Make every retirement-dependent part of the ledger react to a date that changes mid-run.** It touches
  paydays, the quiet-day calendar, super access, the pension and spending, each a place to get wrong.
- **Check the target at month-ends or each 1 July only.** Closer to how a person decides, but an arbitrary step
  inside a daily model; it would also retire later than the rule states.
- **A target in nominal dollars.** Every other amount the plan enters and reports is in today's dollars.
- **Run to the first close at or above the target, then continue from the saved state with that retirement
  date** ([ADR 0062](0062-skip-quiet-days-and-branch-at-retirement.md) made the state resumable).

## Decision

The last alternative.

- **Rule.** At each calendar day's close, wealth is compared with the target. On the first close at or above it,
  the retirement date is the next day. The target is in today's dollars: on day *n* of the run it is
  `amount x (1 + CPI) ** (n / 365.25)`, the deflator the reports use for balances.
- **Bounds.** `person.retirement_age` stays the latest age: a path that has not reached the target by then retires
  on that birthday, as before. `person.earliest_retirement_age` (0 = none) is the first birthday retirement may
  fall on. The first close is the first day's, so the earliest retirement date is the second day of the plan.
- **Measure.** `person.retire_at_wealth_measure` is `total` (the default: everything less loans, including an
  investment property's equity) or `spendable` (without the property and its loan, the wealth spending rules draw
  on).
- **Off by default.** `person.retire_at_wealth = 0` retires at `retirement_age` on every path, and no result
  changes.
- **One-way.** Retirement is final: wealth falling back below the target does not send the person back to work.
  There is no notice period.
- **Everything else follows the date.** A path that retires on a date through the target has the ledger it would
  have with that date entered directly: the same pay to that date, the same start of retirement spending (a
  percentage start uses wealth on that date), the same super access and pension start.
- **Strategies.** Compared strategies share the days before retirement, so they retire on the same date on each
  path and stay paired.
- **Calculation.** `run_ledger_branches(..., target=, retiring=)` runs the first scenario with the latest
  retirement date until the target is reached, keeps the state at the start of the next day, asks `retiring(day)`
  for the scenarios with that retirement date, and continues each from the kept state. This is exact because a
  ledger's days before retirement do not depend on when retirement falls (tests compare whole ledgers).
- **Results.** Each path's outcome row gains `Retirement date` and `Retirement age` (for every plan). With a
  target, the app's Outcomes page and `retirement_age.png` show the median age, the 10th and 90th percentiles, the
  share of paths that reached the target before the latest age and the share retired by each age; charts across
  paths mark the median retirement date, and a single path's charts mark its own.

## Reasons and evidence

- **User requirement:** a wealth target that makes the retirement age variable.
- **Engineering judgement:** today's dollars, the daily check, the two measures, the one-way rule and the bounds.
- **Why the state can be reused:** pay before retirement, PAYG withholding (1/26 of the tax on a full year's
  salary), contributions, saving, spending before retirement and the Age Pension do not look ahead to the
  retirement date. Super access and the pension start do depend on it, but only from the retirement date on: for
  a day before both candidate dates, access is either at 65 (the same for both) or not yet.

## Consequences

- Retirement at the first touch of the target is the earliest date the rule allows. With volatile portfolios the
  touch is often a peak, so wealth soon after retirement is commonly below the target. A person who waits for
  wealth to stay above it would retire later.
- The last part-fortnight of pay before the retirement date is not paid, as with a fixed date.
- A plan-level statement such as the pension's start date now describes the latest retirement date; each path's
  own dates are in its ledger.
- A path's summary counts full retired years from its own date, so yearly medians across paths mix paths at
  different stages of retirement.
- The portfolio-only charts (Markets) mark the latest retirement age as "Retire by".

## Implementation and validation

- **Code:** `retirement/ledger.py` (`WealthTarget`, `run_ledger_branches`, `_run`, `LedgerResult.retirement_date`),
  `retirement/plan.py` (`wealth_target`, `retiring_on`, the three `person` fields), `retirement/paths.py`
  (`strategy_ledgers`, `plan_ledger`, `retirement_columns`), `retirement/outcomes.py` (`retirement_ages`,
  `retired_by_age`), `retirement/flows.py` (`milestones`, `median_retirement`), `retirement/ledger_store.py`,
  `reporting/plan.py` (`write_retirement_age_plot`), `rules/au/superannuation.py` (`exact_age`),
  `ui/inputs.py`, `ui/outcomes_page.py` (`retirement_card`), `ui/results.py`, `ui/paths_page.py`,
  `ui/method_page.py`.
- **Methodology:** [retirement-ledger.md](../methodology/retirement-ledger.md),
  [plan-and-app.md](../methodology/plan-and-app.md).
- **Tests:** `tests/test_ledger.py::test_a_wealth_target_retires_the_day_after_wealth_first_reaches_it` (both
  measures, two strategies, the earliest date, a target never reached: each result is bit-for-bit the ordinary
  ledger for the date arrived at); `tests/test_plan.py::test_a_wealth_target_sets_each_paths_retirement_date`
  (the plan fields, a pension whose start follows the date, each path's ledger equal to the ordinary ledger for
  its date, wealth below the target on every earlier day, the summary, markers and plot);
  `::test_app_shows_when_the_paths_retire_for_a_wealth_target`; the full suite.
- **Unchanged results:** `scripts/ledger_reference.py check` against the reference written before ADR 0062 found
  every fingerprint equal for plans without a target.
- **A run on the market data (5 December 2026):** the invented default plan over 40 years with a target of
  $2,000,000 and a latest age of 65, 200 paths and two strategies: median retirement age 57.8, one path in ten
  before 55.9 and one in ten after 61.1; 99% reached the target before 65. The plot was inspected.
