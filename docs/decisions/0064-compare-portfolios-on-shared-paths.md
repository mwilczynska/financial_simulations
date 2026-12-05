# ADR 0064: compare named portfolios in one plan, on the same market paths

Date: 2026-12-05.

Status: accepted; implemented and tested. The user asked for portfolio comparisons on 5 December 2026; the
conventions below are engineering judgement and can be changed.

## Context

A plan has one outside-super mix and one super mix. Comparing portfolios meant saving a copy of the plan for each,
running each copy and reading the results side by side by hand. Copies with different ticker lists also sample
different histories, because the simulation draws from the days all of a plan's tickers share, so part of any
difference between them is the sample and not the portfolio.

Spending strategies are already compared inside one plan on shared paths
([ADR 0044](0044-run-every-strategy-on-shared-paths.md)), and a wealth target now gives each path its own
retirement date ([ADR 0063](0063-retire-at-a-wealth-target.md)), which a portfolio changes.

## Alternatives considered

- **Separate plans, compared outside the app** (as before). No shared history is guaranteed and there is no joint
  view.
- **Compared scenarios in which any input may differ** (portfolio, spending, retirement age, a loan). More general,
  but every results page, file and saved run would have to say which inputs differ, and most pairs of scenarios
  are not a controlled comparison.
- **One flat list of portfolio and strategy pairs**, drawn by the existing strategy comparison. Three portfolios and
  four strategies would put twelve lines on one chart and mix two questions.
- **Portfolios that also differ in rebalancing, saving or balances.** Left out: one thing differs at a time.
- **Named portfolios inside the plan, crossed with the compared strategies.**

## Decision

The last alternative.

- **Plan.** `plan.portfolio_name` (default "Current") names the plan's own mixes. `[[portfolios]]` lists up to five
  others, each with a `name` and `outside` weights, `super` weights or both, from the plan's `assets`. An account
  left out keeps the plan's mix; at least one must be given. Names are at most 30 characters and must differ once
  written as folder names. The schema version stays 4: older files have no other portfolios.
- **Meaning.** A compared portfolio is the plan with that portfolio's weights in place of its own
  (`portfolio_plan`). Everything else is the plan's: today's balances, the outside cost base and acquisition date
  (allocated across the new mix by weight, as for the plan's own), each account's rebalancing, saving, spending
  and every assumption. It answers "what if I already held this mix today". The tax and cost of switching to it
  are not modelled.
- **Shared draws.** There is one joint history, from the plan's tickers, and one set of draws. Path *k*'s sampled
  rows depend only on the seed, block length, horizon and *k*, so every portfolio and every strategy sees the same
  market days for every ticker on path *k*.
- **Run.** Each portfolio in turn gets its portfolio-only analysis and then every compared strategy's daily ledger
  on every retirement path. Portfolios share no ledger days (they differ from the first day), so run time grows in
  proportion to the number of portfolios.
- **Wealth target.** Each portfolio finds its own retirement date on each path; compared strategies still share
  it within a portfolio.
- **Results.** `run_plan` returns the plan's own portfolio's first strategy; `PlanRun.variants` holds each
  portfolio's first strategy by name, and each of those its `strategies`. Every results page has a portfolio
  picker beside the strategy picker. The Compare page compares the portfolios for one strategy, or the strategies
  for one portfolio: a table, wealth over time, a chosen flow year by year and, with a wealth target, the share of
  paths retired by each age. The portfolio table adds the retirement ages (with a target) and the largest fall in
  wealth to the strategy table's rows.
- **Colours.** A compared portfolio takes the bold set's colours by its position in the plan
  ([ADR 0059](0059-bold-colours-for-accounts-portfolios-and-flows.md)); strategies keep theirs.
- **Files.** The plan's own portfolio keeps the plan folder as it was. Each other portfolio's files are in
  `portfolios/<name>/`, laid out the same way. `portfolio_comparison_summary.csv`, `portfolio_comparison_wealth.png`,
  `portfolio_comparison_spending.png` and (with a wealth target) `portfolio_comparison_retirement_age.png` sit
  beside each strategy's files in the plan's own folder. `manifest.json` lists each portfolio's folder and weights.
  A run removes the files of portfolios it no longer compares.
- **Saved results.** A saved run stores every portfolio (`portfolios/<name>/` in the save) and opens with all of
  them. A plan with one portfolio saves exactly as before, and earlier saves open unchanged.

## Reasons and evidence

- **User requirement:** compare different portfolios.
- **Research finding (Monte Carlo practice; PLAN.md):** common random numbers remove most sampling noise from the
  difference between alternatives; ADR 0044 applied this to strategies.
- **Engineering judgement:** the plan's own portfolio stays where it was so a plan without other portfolios is
  unchanged; one thing differs between compared results; six portfolios is what one chart can show.
- **Verified:** a compared portfolio's path outcomes and median-path ledger are bit-for-bit those of the plan
  entered with that portfolio and run alone (test below).

## Consequences

- A run takes about as many times longer as there are portfolios, and holds that many times the results in memory
  (about 60 MB per strategy per portfolio at 1,000 paths and 50 years, ADR 0044).
- Outside super, really switching to another mix would realise the gains on what is sold and bring tax forward.
  A compared portfolio leaves that out, so its results are better than switching to it would give. Inside super
  the model taxes no switch.
- Every compared portfolio samples the history its tickers share with every other selected ticker. Adding a ticker
  with a short history for one portfolio shortens the sampled history for all of them.
- Compared portfolios cannot differ in rebalancing, saving, balances or anything but the two mixes.
- With a wealth target a portfolio that reaches the target sooner retires earlier, so it funds more retired
  years; ending wealth and spending totals then compare different retirement lengths. The table shows the
  retirement ages beside them.

## Implementation and validation

- **Code:** `retirement/plan.py` (`portfolio_names`, `portfolio_plan`, `portfolio_label`, the `portfolios` list),
  `retirement/analysis.py` (`analyse_portfolios` takes drawn rows), `retirement/run_plan.py` (`run_plan`,
  `PlanRun.variants`, `_write_portfolio`), `retirement/strategy_results.py` (`portfolio_measures`,
  `portfolio_colours`, `retirement_age_lines`), `reporting/plan.py` (`write_portfolio_comparison`),
  `retirement/saved_runs.py`, `ui/inputs.py` (`compared_portfolios`), `ui/results.py` (`header`),
  `ui/more_pages.py` (`compare_page`, `comparison`), `ui/state.py` (`result_key`), `ui/method_page.py`, `ui/app.py`.
- **App:** the Plan page now draws again when a change alters the list of problems, so the status and the Run
  button describe the plan on screen. Before, they were one interaction behind after an edit that made the plan
  valid, which adding a portfolio always does.
- **Methodology:** [plan-and-app.md](../methodology/plan-and-app.md).
- **Tests:** `tests/test_plan.py::test_compared_portfolios_run_on_the_same_draws_and_write_their_own_folders`
  (validation, the round trip, shared draws, equality with the same portfolio run alone, folders, the comparison
  files, and their removal by a later run), `::test_app_compares_portfolios_and_shows_each_ones_results` (two
  portfolios and two strategies through every page), `tests/test_saved_runs.py::test_compared_portfolios_are_saved_and_opened_with_their_own_results`;
  the full suite.
- **Unchanged results:** `scripts/ledger_reference.py check` against the reference written before ADR 0062 found
  every fingerprint equal for plans without other portfolios.
- **A run on the market data (5 December 2026):** the invented default plan over 40 years with a wealth target of
  $2,000,000 and a latest age of 65, 200 paths, fixed spending and three portfolios: its own leveraged mix, 100%
  `GLSTOCK` outside super, and half of each. It took 69 s. Median retirement age 57.8, 58.3 and 58.1; median
  ending wealth after tax owed $30.7 million, $16.1 million and $22.5 million, and the 10th percentile
  $3.6 million, $2.0 million and $2.6 million; median largest fall in wealth 52%, 46% and 47%. The three PNG
  plots were inspected, and the app's Compare page was checked in a browser with two portfolios.
