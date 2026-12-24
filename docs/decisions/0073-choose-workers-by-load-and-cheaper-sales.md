# ADR 0073: choose the ledger's workers by how busy the computer is, and make each sale cheaper

Date: 2026-12-24.

Status: accepted; implemented and tested. Replaces the automatic worker count of
[ADR 0042](0042-faster-ledger-summaries-and-worker-priority.md); its priority setting and memory limit stay. Continues
[ADR 0062](0062-skip-quiet-days-and-branch-at-retirement.md).

## Context

**User request** (24 December 2026): "Let's use less threads - or intelligently choose how much compute to use. I am working
on other things and it is slowing down my work."

The automatic count was the hardware threads less four: 28 worker processes on the user's 32-thread laptop, whatever else was
running. Below-normal priority gives other programs the processor when they ask for it, but not the shared parts: two threads
of one core share its units, and all cores share one power limit and one cache, so a program in front still slows down.

A couple's ledger ([ADR 0070](0070-a-couple-in-one-ledger.md)) also costs more than one person's. A payment is met by selling
from up to three portfolios, so a 50-year path makes about 1,900 sales instead of 650. Nearly half of its time was spent selling.

## Alternatives considered

For the number of workers:

- **A lower fixed number.** Quieter, but too slow on an idle computer and still too many on a busy one.
- **Leave it to the *Calculation cores* setting.** It exists; the user would have to change it whenever their other work does.
- **Efficiency cores only.** They exist on some processors, and a run would leave the fast cores idle when nobody needs them.
- **Adjust during a run.** It needs each worker's processor time from the system to tell the run's own load from others'.
  More parts, for runs that last a minute or so.
- **A share of what is free when the run starts.**

For the cost of a sale:

- **Give a couple's sales their own, faster code.** Two versions of the parcel rules to keep the same.
- **Sell from one portfolio at a time.** Fewer sales, but the order would favour whoever was entered first.
- **Do the same arithmetic with less overhead.**

## Decision

**Workers.** The automatic count is half (`SHARE_OF_FREE`) of the hardware threads that other programs leave free:

$$
\text{workers} = \max\big(1,\ \min(\tfrac{1}{2}\,\text{tasks},\ \operatorname{round}(\tfrac{1}{2}\,\text{threads}\,(1-\text{load})))\big)
$$

`processor_load` reads the system's idle and total processor time a quarter of a second apart, just before a run, when this
program's own workers are waiting. On the 32-thread laptop that is at most 16 workers, and 10 when other programs use 37%.
The memory limit then applies as before. A number chosen under *Calculation cores*, or `FINANCIAL_SIMULATIONS_WORKERS`, is used
as it is.

**At most that many at once.** `spread` hands a pool one job for each worker and the next as each finishes. The pool is kept
between runs and only replaced when a run needs a larger one, because the count now changes with the load. A run that is
abandoned stops handing out work; before, everything already queued was still calculated.

**Cheaper sales**, with the same arithmetic in the same order:

- a parcel's amounts and dates are two arrays instead of nine;
- parcels already in the order they were bought are ranked by one stable sort instead of two;
- capital gain events and part-sold parcels made by the ledger are not checked again (`checked_event`, `_rest_of`), and their
  anniversaries and indexation factors come from the caches the ranking uses;
- a year's gains are grouped once instead of five times;
- the projected rule sets are worked out once in each process, not once for each path.

**A couple's prices are plain Python numbers.** They are multiplied faster than NumPy's. A single plan keeps NumPy's, because
Python's `sum` rounds the two differently in the last digit and a single plan's results are to stay exactly as they were.

## Reasons and evidence

- **User requirement:** fewer threads, or an intelligent choice.
- **Measurement** (processor time for the ledger of one 50-year path, old and new code alternately on the same draws, on an
  efficiency core at the lowest priority):

  | Plan | Before | After | Change |
  | --- | ---: | ---: | ---: |
  | A couple with three outside portfolios | 3.37 s | 2.61 s | −22% |
  | One person | 1.46 s | 1.40 s | −4% |

- **Engineering judgement:** half as the share. It was not tuned: measuring run times at different worker counts would have
  loaded the computer the user was working on.

## Consequences

- A run on an idle computer uses 16 workers instead of 28 on the 32-thread laptop and takes longer than it could. How much
  longer has not been measured. An earlier check that kept about 30 processes busy gave each about a third of its speed alone,
  so the difference should be less than the numbers suggest. *Calculation cores* still allows any number.
- The load is read once, at the start. Work begun during a run is protected by the workers' lower priority only.
- On a system that does not report processor times (macOS here), the count is half of the threads.
- The number of workers never changes a result.

## Implementation and validation

- **Code:** `retirement/paths.py` (`processor_load`, `worker_count`, `spread`), `retirement/ledger_store.py`,
  `retirement/ledger.py`, `rules/au/tax.py`, `retirement/plan.py`, `ui/inputs.py`.
- **Methodology:** [plan-and-app.md](../methodology/plan-and-app.md) and
  [retirement-ledger.md](../methodology/retirement-ledger.md#quiet-days-and-shared-days-before-retirement).
- **Tests** (`tests/test_plan.py`): the count at three loads, for few tasks, with a chosen number and with little memory; the
  load from two readings; and jobs spread over at most the workers asked for, with nothing started after a run is given up.
- **Same results.** The old and the new code ran 40 ledgers from 14 plans (four of them couples) on the same draws. Every
  value of every daily frame, event log and yearly record was the same, with plain numbers in both for a couple's prices. The
  fingerprints of 84 single-plan ledgers and of the 183 ledgers and summaries in the tests equal those of the code before
  couples were added.
