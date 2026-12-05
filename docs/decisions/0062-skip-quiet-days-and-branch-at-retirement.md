# ADR 0062: keep the daily ledger; skip quiet days, branch at retirement, check against recorded fingerprints

Date: 2026-12-05.

Status: accepted by the user on 5 December 2026; implemented and tested.

## Context

The user wants to compare portfolios, spending strategies and a wealth target that sets the retirement date, and
finds that a run after changing an input already takes too long. They asked whether the ledger could switch to
monthly data, and what else is possible.

Measured on 5 December 2026 (the invented default plan extended to 50 years, one core, Python 3.14):

- the daily ledger took about 1.5 s per path and the path summary about 0.5 s;
- 2,168 of the path's 18,263 calendar days had a logged event. On every other day the ledger only credits interest,
  applies the day's returns and values the accounts, but it still ran every check in the loop and built a row of 40
  named values;
- strategies compared on the same draws repeat the years before retirement, which are identical for each of them
  ([ADR 0044](0044-run-every-strategy-on-shared-paths.md) did not split them because the default plan retires after
  one year in fifty). The user's own saved plans spend 21% and 41% of their horizon before retirement;
- the gigabytes on disk come only from the optional tick box that saves every path's daily ledger
  ([ADR 0050](0050-saved-run-results.md)): 1.3 GB and 1.6 GB for two 1,000-path runs. This record does not change it.

## Alternatives considered

- **A monthly ledger on month-end returns compounded from the daily paths.** Possible: a leveraged fund's daily
  reset is already inside its return series, so holding it for a month loses nothing. It would move fortnightly pay
  and Age Pension, business-day contribution lags, daily interest and CGT dates to month boundaries, measure the
  largest fall at month-ends only, need its own conventions and validation, and set aside the requirement for daily
  account evolution ([ADR 0001](0001-daily-returns-throughout.md)). The estimated gain is about three times, because
  sales, parcels and assessments remain.
- **Rewrite the ledger to carry every path at once in arrays, or compile it.** Perhaps twenty times faster, but it
  rewrites about 1,500 lines of validated tax logic.
- **Replace the day-by-day arithmetic between events with closed forms** (compound interest over a gap, vectorised
  valuations). Faster on quiet days, but results would differ in the last bits and need a tolerance for every
  comparison.
- **Keep the daily ledger and do the same arithmetic in the same order, without the work that cannot matter on a
  quiet day.**

## Decision

The last alternative, in these parts.

- **Quiet days.** Before the loop the ledger marks every calendar day on which something is scheduled: the first
  day, each 1 July and 30 June, the first and last day of each month, paydays, Age Pension paydays, loan repayment
  days, quarter and month closes, rebalancing days and each dated one-off. A day is *quiet* when it is not marked,
  no contribution arrives, and, if it is an observation day, nothing is waiting for one (spending, costs, a loan
  repayment or scheduled saving), no tax is due and cash after the day's interest is not above the buffer when all
  spare cash is invested. On a quiet day the ledger runs only the statements the full day would have run: loan and
  cash interest, the day's returns, the valuations and the wealth totals. The reconciliation check is not run on
  quiet days, where the two sides are the same sum arranged twice. A day wrongly treated as busy costs time only,
  because the full day's code is unchanged.
- **Rows.** Daily values are written to one list per column, in place of a named row per day.
- **Sales.** Profiling the user's own plans during this work showed that ranking parcels at each sale, not the
  quiet days, took 60% to 75% of their ledger time: with cash interest, a little spare cash is invested on most
  observation days, and each purchase is a parcel, so a sale late in the run ranked about a thousand of them one at
  a time. The ledger now keeps arrays of each parcel's figures beside the list of parcels and ranks them in one
  array calculation with a stable sort. The list of parcels stays the record, and every amount of a sale is still
  calculated from the parcel sold.
- **Branching.** `run_ledger_branches` runs scenarios that differ only in their spending rule: the days before the
  branch date once, then each scenario from a copy of the state at the start of that date. The planner branches at
  the retirement date when a plan compares several strategies.
- **Summaries.** The path summary is made faster only by changes that keep every figure: month-ends and
  financial years are taken by position in the daily arrays, and the yearly flows no longer pass through a frame
  and a pivot table.
- **Checking.** `scripts/ledger_reference.py` records a fingerprint of every output column and record for a set of
  invented plans, any plan files given, and every ledger the test suite calculates, and later reports each part
  that differs. Every change under this record must leave every fingerprint equal.

## Reasons and evidence

- **User requirements:** faster runs; daily returns and daily account evolution throughout (ADR 0001).
- **Engineering judgement:** identical results need no new validation of any tax figure, and no judgement about
  which differences are acceptable. [ADR 0042](0042-faster-ledger-summaries-and-worker-priority.md) took the same
  approach and rejected two changes that moved results in the last bits.
- **Measured:** see Implementation and validation.

## Consequences

- Runs are two to three times faster per path (measured below); every result is unchanged.
- Sharing the days before retirement saves less than their share of the days, because those days are the cheap
  ones.
- A plan that keeps cash at its buffer while earning interest invests a few cents on every observation day, so none
  of those days is quiet and each adds parcels to rank at later sales. A minimum amount to invest would remove
  that work but changes results, so it is left for a separate decision.
- A wealth target that sets the retirement date can use the same snapshot, at the date the target is reached. It
  is proposed, not designed.
- A monthly ledger and an all-paths rewrite are not ruled out if this proves insufficient.

## Implementation and validation

- **Code:** `retirement/ledger.py` (`run_ledger_branches`, `_run`, `_Snapshot`, `_copy_parts`, the parcel arrays
  in `sell_parcels`), `retirement/paths.py` (`strategy_ledgers`, `_run_chunk`, `_summarise`),
  `retirement/ledger_store.py` (`_store_chunk`), `retirement/flows.py` (`year_spans`, `yearly_flows`,
  `household_flows`), `retirement/real.py` (`flow_deflator`), `scripts/ledger_reference.py`.
- **Methodology:** [retirement-ledger.md](../methodology/retirement-ledger.md) (quiet days, shared days before
  retirement, parcel ranking, the fingerprint check), [plan-and-app.md](../methodology/plan-and-app.md).
- **Tests:** `tests/test_ledger.py::test_the_shorter_path_for_quiet_days_changes_no_result`,
  `::test_branching_at_retirement_equals_each_strategys_own_run`,
  `::test_the_path_summary_takes_the_sums_and_month_ends_the_frame_gave`; the full suite.
- **Fingerprints:** a reference was written from the code before this record: 76 ledgers and summaries (six
  invented plans covering four strategies, a home loan, an investment property, a renter who moves in, fixed saving
  and a plan already retired, plus the user's two saved plans, four to eight paths each) and the 139 ledgers and
  summaries the test suite calculated. After the final change every fingerprint was equal, and every strategy's
  branched ledger equalled its own full run.
- **A change that was tried and rejected:** taking the one yearly figure the summary reads from the account
  transfers table without building the table. pandas' grouped sum of that figure differed in the last digits when
  the table's other rows were absent (19 financial years of one path), so the table is still built.
- **Benchmark (5 December 2026, one process, six paths, each figure a single run):** seconds per path for every
  compared strategy's ledger and summary, the work of one worker task (`_run_chunk`), on the same draws.

  | Plan (50 years) | Strategies | Original | Changed | Times faster |
  | --- | --- | --- | --- | --- |
  | Invented default, retires after 1 year | 1 | 2.58 s | 0.92 s | 2.8 |
  | Invented default, retires after 1 year | 4 | 8.26 s | 3.86 s | 2.1 |
  | Invented default with retirement at 70, after 16 years | 4 | 12.48 s | 4.37 s | 2.9 |
  | The user's saved plan 1 | 1 | 2.80 s | 1.20 s | 2.3 |
  | The user's saved plan 2 | 1 | 4.01 s | 1.30 s | 3.1 |

  The path summary alone fell from about 0.52 s to 0.11 s. A run on many workers gains less than these ratios when
  the laptop throttles under all-core load (ADR 0042).
- **Branching measured alone:** on the changed code, four strategies retiring 16 years into 50 took 4.4 s to 5.0 s
  a path run one by one and 3.9 s to 4.3 s through `run_ledger_branches` (three paths), 11% to 19% less. The days
  before retirement are 32% of the days but cost less than a third of the time, because the retirement years hold
  the sales and the most parcels.
