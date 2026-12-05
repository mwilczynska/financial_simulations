# Decision records

Decision records preserve why Financial Simulations makes a material modelling or engineering choice. They complement the [detailed methodology](../methodology/README.md), which specifies how the calculations work.

## Register

| Record | Date | Status | Decision |
| --- | --- | --- | --- |
| [0001](0001-daily-returns-throughout.md) | 2026-10-28 | Accepted requirement; Stage 1A implemented and validated | Retain daily returns and daily account evolution throughout |
| [0002](0002-methodology-and-decision-records.md) | 2026-10-28 | Accepted documentation workflow | Maintain detailed methodology and referenced reasons with the code |
| [0003](0003-stage-1a-data-contract.md) | 2026-10-28 | Accepted; adapters fixture-validated | Explicit data/weight contracts and strict matching observation calendars |
| [0004](0004-stage-1a-accounting-conventions.md) | 2026-10-28 | Accepted; implemented and validated | Opening mark, cash execution, annual rebalancing, performance and PNG plots |
| [0005](0005-default-portfolio-and-tracker-audit.md) | 2026-10-28 | Accepted; default implemented and tracker functions audited | User-selected leveraged default and treatment of existing calculations |
| [0006](0006-joint-daily-resampling.md) | 2026-10-28 | Accepted; core and sensitivity runner validated | Joint rows, complete windows, explicit calendars and path streams |
| [0007](0007-daily-parametric-assumptions.md) | 2026-10-28 | Accepted; implemented and validated | Daily Gaussian log returns and persistent scenario assumptions |
| [0008](0008-calendar-evaluation-and-sampling-error.md) | 2026-10-28 | Accepted; initial reporting pass validated | Calendar-day evaluation, targets, censored recovery and sampling error |
| [0009](0009-common-date-calendar-policy.md) | 2026-10-28 | Accepted; fixture-validated | Opt-in common-date calendars and per-return source provenance |
| [0010](0010-batched-cash-flow-accounting.md) | 2026-10-28 | Accepted; reconciled to the full ledger | Batched many-path accounting with dated cash flows |
| [0011](0011-garch-filtered-historical-simulation.md) | 2026-10-28 | Accepted; synthetic validation | GARCH(1,1) filtered historical simulation as the heavy-tail generator |
| [0012](0012-paired-holdout-and-segment-studies.md) | 2026-10-28 | Accepted; synthetic and companion-data validation | Paired portfolio, source-segment and rolling holdout studies |
| [0013](0013-stage-2a-rule-register-scope.md) | 2026-10-28 | Accepted; 2026-27 rules implemented and tested | Sourced 2026-27 rule register with explicit unsupported cases |
| [0014](0014-single-person-ledger-conventions.md) | 2026-10-28 | Accepted; 2026-27 ledger implemented and tested | Daily single-person ledger conventions |
| [0015](0015-projected-rules-and-cgt-reform.md) | 2026-10-28 | Accepted; implemented and tested | Projected later-year rules and the 2027 CGT reform under an assumed CPI |
| [0016](0016-plan-file-and-browser-app.md) | 2026-10-28 | App/file decision remains; v1 inputs superseded by 0017 | One plan file with a local browser app |
| [0017](0017-ticker-portfolios-and-interactive-results.md) | 2026-10-28 | Accepted; buy-and-hold accounts superseded by 0018 | Local tickers, two portfolio mixes, shared daily simulations and interactive results |
| [0018](0018-planner-annual-rebalancing.md) | 2026-10-28 | Accepted; implemented and locally validated | Annual rebalancing per account in the planner and tax ledger |
| [0019](0019-retirement-path-results.md) | 2026-10-28 | Accepted; implemented and locally validated | Keep depleted retirement paths, cap whole-balance pension transfers, more paths and results |
| [0020](0020-outside-contributions-stop-at-retirement.md) | 2026-10-29 | Accepted; stop on investing at retirement superseded by 0030 | Surplus or fixed (optionally indexed) outside contributions that stop at retirement; sacrifice as a percentage |
| [0021](0021-cash-interest-and-withdrawal-rates.md) | 2026-10-29 | Accepted; "lasts indefinitely" interpretation superseded by 0039; withdrawal rates removed by 0041 | Interest on cash; withdrawal rates to a planning age, and a rate that lasts indefinitely |
| [0022](0022-payg-withholding.md) | 2026-10-29 | Accepted; implemented and locally validated | Estimated PAYG withholding on salary each payday; assessment settles the balance |
| [0023](0023-retirement-spending-rules.md) | 2026-10-29 | Accepted; implemented and locally validated | Optional Guyton–Klinger and Vanguard retirement spending rules; fixed dollar spending stays the default |
| [0024](0024-salary-indexed-to-wage-growth.md) | 2026-10-29 | Accepted; implemented and locally validated | Salary and salary sacrifice rise each 1 July with the wage-growth assumption by default |
| [0025](0025-spending-in-todays-dollars-and-percentage-starts.md) | 2026-10-29 | Accepted; implemented and locally validated | Spending in today's dollars rising with CPI; percentage-of-wealth retirement starts, required by rules; percent-of-wealth rule; maximum |
| [0026](0026-results-in-todays-dollars.md) | 2026-10-29 | Accepted; implemented and locally validated | Results in today's dollars, with an Inflation flow; ledger, event log and history stay nominal |
| [0027](0027-age-pension-and-sapto.md) | 2026-10-29 | Accepted; implemented and locally validated | Single Age Pension (assets and income tests, deeming, Work Bonus, tax), SAPTO and senior Medicare thresholds; runs pass Age Pension age |
| [0028](0028-division-296-tax.md) | 2026-10-29 | Accepted; implemented and locally validated | Division 296 tax assessed (enacted formula, ATO examples) on super distribution income and released from super, instead of rejecting balances above $3m |
| [0029](0029-super-realised-gains.md) | 2026-10-29 | Accepted; implemented and locally validated | Super funds realise an assumed share (default 20%) of accumulated gains each year: taxed in accumulation and counted for Division 296 with the 0.2-1.0 transitional factor |
| [0030](0030-reinvest-surplus-cash-in-retirement.md) | 2026-10-30 | Accepted; implemented and locally validated | Cash above the buffer is always reinvested in the outside portfolio after retirement (no option) |
| [0031](0031-sell-lowest-taxable-gain-parcels-first.md) | 2026-10-30 | Accepted; implemented and locally validated | Every outside sale identifies parcels with the lowest taxable gain per dollar first, replacing oldest-first |
| [0032](0032-defer-early-pension-to-super-access.md) | 2026-10-30 | Accepted; implemented and locally validated | A planner pension set before super is accessible starts on the access date, with a run note, instead of stopping the run |
| [0033](0033-cgt-reform-loss-order-offsets-and-exemption.md) | 2026-11-02 | Accepted; implemented and tested; corrects parts of 0015 | Statutory loss order from 2027-28, non-refundable offsets reduce the minimum tax, Age Pension receipts exempt it |
| [0034](0034-future-observation-calendar-and-accounting-end.md) | 2026-11-02 | Accepted; implemented and tested; replaces the weekday template of 0017 | Future observations at the sampled history's density; accounting end apart from the last observation; closes only for complete periods |
| [0035](0035-fund-tax-accrual-and-tax-owed-at-the-horizon.md) | 2026-11-02 | Accepted; implemented and tested; refines 0019 | Accumulation fund tax accrues with each distribution; outcomes report tax owed at the horizon, net wealth and whether it can be settled |
| [0036](0036-opening-year-to-date-position.md) | 2026-11-02 | Accepted; implemented and tested | A start after 1 July requires the financial year's opening year-to-date position; prior-year tax and contributions in flight are inputs |
| [0037](0037-contribution-boundaries.md) | 2026-11-02 | Accepted; implemented and tested | Bring-forward counts the year's total against the 1 July state; voluntary contributions and sacrifice stop at the age-75 acceptance deadline |
| [0038](0038-working-pensioners-and-distribution-order.md) | 2026-11-02 | Accepted; implemented and tested | Gross wages (with sacrifice) in the income test, the $4,000 Work Bonus starting credit, and order-independent super distributions |
| [0039](0039-withdrawal-rate-basis-and-claims.md) | 2026-11-02 | Accepted; portfolio withdrawal-rate parts superseded by 0041 | Nominal withdrawal rates including Division 296; the finite-window rate renamed capital-preserving; bootstrap and percentage-rule claims corrected |
| [0040](0040-medians-and-mostly-zero-measures.md) | 2026-11-02 | Accepted; implemented and tested | Medians for path-group summaries (averages only for stacked flows), share plus conditional median for mostly-zero measures, median of total tax |
| [0041](0041-remove-portfolio-withdrawal-rates-and-plots.md) | 2026-11-02 | Accepted; implemented and tested; supersedes withdrawal-rate parts of 0021 and 0039 | Portfolio-only withdrawal rates, `planning_age`, drawdown and calendar-year return charts removed; short-horizon warning |
| [0042](0042-faster-ledger-summaries-and-worker-priority.md) | 2026-11-02 | Accepted; implemented and tested | Identical-result speed-ups to path summaries and parcel ranking; up to hardware threads less 4 ledger workers at below-normal priority, with a memory check and a Calculation cores setting |
| [0043](0043-compared-spending-strategies-in-the-plan.md) | 2026-11-02 | Accepted; implemented and tested | Schema version 3: `spending.compare` lists the strategies to compare, sharing one percentage start; version 2 `rule` files still load |
| [0044](0044-run-every-strategy-on-shared-paths.md) | 2026-11-02 | Accepted; implemented and tested | Every compared strategy runs on every shared path inside each worker task; per-strategy results and `strategies/<rule>/` output folders |
| [0045](0045-strategy-comparison-section.md) | 2026-11-02 | Accepted; implemented and tested | Spending strategies compared: statistics led by spending, median wealth over time and yearly flow medians per strategy, with matching PNGs |
| [0046](0046-one-tab-per-strategy.md) | 2026-11-02 | Accepted; its tabs superseded by 0047 | One tracked results tab per compared strategy, drawn only when open, keeping each tab's choices |
| [0047](0047-app-layout-and-one-visual-system.md) | 2026-11-10 | Accepted; implemented and tested | No sidebar: a top bar with pages, plan menu and Run; one page drawn at a time; fewer, smaller charts; one palette for the app and PNGs; taxes drawn as one flow |
| [0048](0048-outcome-tiers-and-average-retirement-spending.md) | 2026-11-10 | Accepted; implemented and tested | Each path's outcome tier (self-funded, part Age Pension, full Age Pension, ran out), yearly states, and average retired-year spending by path and group |
| [0049](0049-single-path-markets-wealth-and-money.md) | 2026-11-12 | Accepted; implemented and tested | One path's markets (growth of $1 with CAGR, volatility and drawdown), balances and money in and out as three panels on one date axis, for a path or a group; legends that hide items; tabs that keep the scroll position |
| [0050](0050-saved-run-results.md) | 2026-11-13 | Accepted; implemented and tested; its Results menu superseded by 0051 | Save a run's results as Parquet under `output/saved_runs/` and open them without re-running; every path's full ledger optional (tick box, off by default) |
| [0051](0051-save-results-from-the-plan-menu.md) | 2026-11-13 | Accepted; implemented and tested | Results are saved by an *Also save results* tick box in the Plan menu (greyed out without matching results), with every path's ledger a second box; the Results menu is removed |
| [0052](0052-home-loan-in-the-ledger.md) | 2026-11-13 | Accepted; implemented and tested | A fixed-rate home loan in the daily ledger: interest accrued daily and charged monthly, fortnightly annuity repayments before spending, a share of savings paid off instead of invested (redrawable), and total wealth net of the loan |
| [0053](0053-one-saved-run-per-plan-name.md) | 2026-11-13 | Accepted; implemented and tested | Saved results go to `output/saved_runs/<plan-name>/` with no date; saving the same plan name again replaces the earlier save, swapped in only when complete |
| [0054](0054-investment-property-in-the-ledger.md) | 2026-11-13 | Accepted; implemented and tested | An investment property in the daily ledger: monthly rent and running costs, a second loan (interest-only option), value growing at a fixed monthly rate, rental losses carried forward unless they may offset salary, and spending rules on wealth without the property's equity |
| [0055](0055-home-value-rent-paid-and-moving-in.md) | 2026-11-13 | Accepted; implemented and tested | An optional home value whose running costs are paid before spending, rent paid by a renter, a renamed *I own the home I live in* tick box on the You tab, and moving into the investment property on a chosen date |
| [0056](0056-stacked-path-chart-speed.md) | 2026-11-13 | Accepted; implemented and tested | The stacked path chart on canvas with a hover strip per month instead of a nearest-point search, a smaller specification, and the specification kept per view |
| [0057](0057-hover-box-rows-and-a-shorter-test-suite.md) | 2026-11-13 | Accepted; implemented and tested | Hover boxes with name and value on one line and the age on its own row; slow tests removed, merged or made cheaper where the risk did not justify the time |
| [0058](0058-method-page-as-a-technical-summary.md) | 2026-11-13 | Accepted; implemented and tested | The Method page as a technical summary in nine tabs: the model's equations with the run's own figures, the rules carried into later years with their values, and the main assumptions with the direction of each one's effect |
| [0059](0059-bold-colours-for-accounts-portfolios-and-flows.md) | 2026-11-14 | Accepted; implemented and tested | A bold set of hues for accounts, portfolios, tickers and money flows, chosen by the user; outside super blue, super purple; two shades adjusted for colour-vision separation |
| [0060](0060-largest-fall-in-wealth-before-loans.md) | 2026-11-14 | Accepted; implemented and tested | The largest fall in wealth is measured on wealth before loans, so a plan whose home loan exceeds its savings no longer reports falls of more than 100% |
| [0061](0061-downloaded-tickers-and-return-currency.md) | 2026-11-14 | Accepted; implemented and tested | Any ASX or US-listed ticker can be downloaded and stored locally, written `VAS.AX` or `SPY.US`; the plan measures returns in AUD or USD and converts with AUDUSD spot; older files load as USD; optional franking share per ticker |
| [0062](0062-skip-quiet-days-and-branch-at-retirement.md) | 2026-12-05 | Accepted; implemented and tested | The daily ledger is kept and made faster with every result unchanged: days with nothing scheduled run only interest, returns and valuations; compared strategies share the days before retirement; parcels are ranked in arrays; a fingerprint script checks that no output changed |

## When to write a record

Record choices that materially affect interpretation, accounting, data selection, model structure, calibration, calendar handling, sampling, Australian rules or reproducibility. Routine edits do not need their own record.

Each record should identify the context and constraints, alternatives, the decision, why it was made, consequences, references and implementation/validation status. Distinguish a user requirement from a research finding or engineering judgement.

Use the next available numeric identifier and a concise filename. The [template](template.md) supplies a starting structure. Link records from the relevant method documents and vice versa.

If a decision changes, create a superseding record and link both records. Preserve the old reasoning and the status change. An accepted design is not a claim that it has been implemented or validated.
