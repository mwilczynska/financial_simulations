# Retirement ledger (Stage 2A)

Date: 2026-10-28. Status: implemented and tested against hand calculations,
the stand-alone rule functions and a daily reconciliation identity. It runs
across income years with [projected rule sets](../rules/au-projection.md)
([ADR 0015](../decisions/0015-projected-rules-and-cgt-reform.md)).
Decision: [ADR 0014](../decisions/0014-single-person-ledger-conventions.md). It follows one person, as described
here, or a couple: [couples](couples.md) says what differs
([ADR 0070](../decisions/0070-a-couple-in-one-ledger.md)).
Rules: [Australian rules](australian-rules.md) and the
[2026-27 register](../rules/au-2026-27.md). Evidence:
[Stage 2A validation](../validation/stage-2a.md).

## Purpose and scope

`run_ledger(path, scenario, rules_by_year)` in
[ledger.py](../../src/financial_simulations/retirement/ledger.py) follows one
Australian resident individual day by day, or two who share a household. It tracks:

- outside cash and outside investments held in CGT parcels;
- a taxed super accumulation account and an account-based pension, held as
  fund units;
- tax assessed at each 30 June;
- the transfer balance account, contribution caps and access dates.

The market input is a `MarketPath` in AUD. Companion data are USD, and AUD
conversion has been deferred, so a USD path is rejected. Every day the run
touches must fall in a supplied rule year, or the run stops with
`UnsupportedRule`.

**A couple.** `scenario.partner` holds the second person and everything in their name, and `scenario.joint` a joint
portfolio. The ledger runs every step below over a list of people (`_Member`: super, pension, contributions, tax year)
and a list of outside portfolios (`_Portfolio`: mix, parcels). A single person is a list of one of each, so the steps are
the same code. Cash, loans, property and spending are the household's.

## State and the daily event order

**Opening year.** `LedgerScenario.opening_year` (`OpeningYear`) seeds the
first financial year's totals with activity before the start: salary,
sacrifice, withholding, contributions, interest, dividends and credits,
other income, CGT events and Age Pension. It also carries employer
contributions in flight and assessed tax still due. A run starting after 1
July without one raises `ValueError`; `OpeningYear()` states that nothing
happened earlier in the year. Opening non-concessional contributions
establish the bring-forward state. Opening concessional contributions above
the cap stop the run, because excess contributions are not modelled
([ADR 0036](../decisions/0036-opening-year-to-date-position.md)).

Asset unit prices start at 1. On each day:

0. **Interest.** With `cash_interest = r` (annual effective), outside cash at
   the previous close earns `cash * ((1 + r) ** (1 / 365.25) - 1)` every
   calendar day. It is credited to cash, reported in the daily `interest`
   flow and assessed as interest income. Market P&L excludes it.
1. **Market return.** On an observation day, each price is multiplied by
   (1 + daily total return).
2. **Distributions.** At the last observation of each calendar quarter that
   ends within the accounting horizon (a quarter cut off by the horizon has
   no close, so identical path prefixes give identical histories), each
   asset pays annual_yield/4 of its price per unit, and the price falls by
   the same amount. Outside holders receive cash. The amount is split by the
   asset's franked fraction, with franking credits of franked cash x t/(1 - t)
   for company tax rate t (default 30%). Super holders reinvest within the
   fund, and the fund tracks income and credits for fund tax. In
   accumulation, fund tax on each distribution, 15% x (cash + credits) −
   credits, accrues on the day it is paid: only the net amount is
   reinvested, so a later transfer or withdrawal cannot escape it
   ([ADR 0035](../decisions/0035-fund-tax-accrual-and-tax-owed-at-the-horizon.md)). Total return is
   unchanged: the distribution only moves value from price to cash.
   All entitlements come from one holdings snapshot and every
   price falls before each super account reinvests its total once, so results
   do not depend on the order of the assets
   ([ADR 0038](../decisions/0038-working-pensioners-and-distribution-order.md)).
3. **Payday.** On fortnightly paydays before the retirement date, gross salary
   less salary sacrifice goes to cash as labour income. Salary and sacrifice
   are multiplied by `(1 + annual_growth)^n`, where `n` is the number of whole
   financial years since the opening year (ADR 0024). SG is 12% of the gross
   (qualifying) earnings, stopping at the maximum contribution base. SG plus
   the sacrifice is queued to reach the fund after the configured number of
   business days (default 7).
4. **Contribution receipt.** A concessional contribution counts in the
   financial year the fund receives it. If the year's running total exceeds
   the available cap (the general cap plus any eligible carry-forward), the
   run stops. The fund deducts 15% contributions tax and buys units at the
   super weights.
5. **Non-concessional contributions** are scheduled from outside cash and
   checked against the bring-forward rules (the year's total against the
   state at 1 July). A payment after the age-75 acceptance deadline raises
   `ValueError`. Salary sacrifice that would reach the fund after that
   deadline is paid as salary instead, and the super guarantee continues
   ([ADR 0037](../decisions/0037-contribution-boundaries.md)).
6. **Pension commencement.** The person needs unrestricted access and must be
   at least 60. The run credits the transfer balance account, moves units pro
   rata from accumulation, and sets the pro-rated minimum. A whole-balance
   transfer (`amount = None`) moves at most the unused transfer balance cap
   and leaves the rest in accumulation. An explicit amount that would exceed
   the cap stops the run, because excess transfer balance tax is not modelled.
   An earlier commencement stops the run (transition to retirement is not
   modelled); the planner instead moves such a start to the access date
   ([ADR 0032](../decisions/0032-defer-early-pension-to-super-access.md)).
7. **Spending** is scheduled on the opening day and on each 1st of the month,
   at annual spending/12, rising by `spending_growth` at each 1 July. From the
   retirement date the base becomes `retirement_spending` when it is given
   (same base year, same growth).
   - **Percentage start.** With `spending_rule.start_rate`, the first
     spending date on or after the retirement date sets retirement spending
     to `start_rate` times spendable wealth (total wealth less any investment property's equity) at the
     previous close, and `r0 =
     start_rate` ([ADR 0025](../decisions/0025-spending-in-todays-dollars-and-percentage-starts.md)).
     The amount then grows at `spending_growth` like any other.

   A `spending_rule` other than `fixed` then reviews spending each 1 July
   from retirement ([ADR 0023](../decisions/0023-retirement-spending-rules.md)).
   The withdrawal rate is the year's planned spending divided by spendable
   wealth at the previous close (total wealth less any investment property's
   equity; ADR 0054), and "wealth" below means spendable wealth. Without a percentage start, the first
   review records the starting rate `r0`.
   - **Guyton–Klinger.** After a year with a negative market return, and
     with the rate above `r0`, that year's growth step is skipped. Then
     spending is cut by `step` if the rate is above `r0 * (1 + band)`, or
     raised by `step` if it is below `r0 * (1 - band)`. Defaults are
     `band = 20%` and `step = 10%`.
   - **Vanguard.** The target is `r0` times wealth. The change from last
     year's amount, after the growth step, is limited to `+ceiling` and
     `-floor`. Defaults are 5% and 2.5%.
   - **Percent of wealth.** Spending is `r0` times wealth at each review.
   - **Bounds.** `maximum` caps every rule's amount and `minimum` floors it
     (the minimum wins if they cross). Both grow at `bound_growth` (the
     planner passes CPI), or at `spending_growth` when it is not given.

   Spending scheduled from that 1 July uses the new amount. Each review is
   logged as a `spending_rule` event with its reason. The year's
   `annual` record carries `spending_rule_amount` and `spending_rule_rate`. Needs
   are paid on the first observation day on or after their scheduled date,
   using this order:
   1. outside cash;
   2. outside sales, proportional to value across assets and, within each
      asset, the parcel with the lowest taxable gain per dollar first (see
      *Parcel selection* below), realising a dated CGT event per parcel;
   3. accumulation lump sums, once accessible (tax free at 60 or over);
   4. extra account-based pension payments.

   Whatever remains is recorded as a shortfall. Super that is still preserved
   never pays spending, so a bridge shortfall shows up even when total wealth
   is positive.
8. **Tax settlements** due on or before the day are paid through the same
   order. Refunds go to cash. When every account is exhausted, the unpaid
   part is recorded in the daily `tax_unpaid` flow and
   `outstanding["unpaid_tax"]`, and the run continues. Payment plans and the
   general interest charge are not modelled. Before 2026-10-28 this case
   stopped the run, which removed the worst market paths from planner
   results.
9. **Pension minimum instalments.** On the last observation of each month
   that ends within the accounting horizon,
   (minimum − paid so far) / months remaining in the year goes to cash.
10. **New outside investment.** With `outside_contribution_per_payday = None`
    (surplus mode), all cash above `cash_buffer` buys new outside parcels at the
    outside weights. With an amount (fixed mode), each payday schedules that
    amount, grown by `(1 + outside_contribution_growth) ** n` after `n` whole
    financial years. At the observation close the ledger invests the lesser
    of the scheduled amount and the cash above the buffer. An amount that
    cannot be met is not carried forward. Other leftover pay stays in cash.
    From the retirement date, in either mode, all cash above `cash_buffer` is
    reinvested at each observation close: unspent pension payments, lump
    sums, distributions, interest, Age Pension and tax refunds. There is no
    option to keep it in cash. The buffer remains the float that pays
    spending and tax before outside parcels are sold.
    [ADR 0020](../decisions/0020-outside-contributions-stop-at-retirement.md)
    covers the contribution modes;
    [ADR 0030](../decisions/0030-reinvest-surplus-cash-in-retirement.md)
    replaced its stop on investing at retirement.
11. **30 June** (the financial year's last day):
    - Assess the year's income tax with `assess`, using labour income,
      franked and unfranked distributions, franking credits, the year's CGT
      events, brought-forward losses, salary sacrifice as reportable employer
      super, and concessional contributions as low-tax contributions. Any
      Age Pension payment received in the year exempts the person from the
      minimum tax on capital gains (s119-15); a means-tested nil rate does not.
    - Schedule the net tax plus Division 293 tax for settlement (default
      31 October).
    - Realise `super_realised_gains` of each super account's unrealised gain
      (value less its aggregate cost base, when positive) and add it to the
      cost base ([ADR 0029](../decisions/0029-super-realised-gains.md)).
    - Assess accumulation fund tax: 15% x (income + credits + realised gain x
      2/3) − credits. The part on income accrued with each distribution; the
      remainder, tax on the realised gain, is charged by selling units (or
      credited). Credit retirement-phase
      franking credits to the pension; pension gains are exempt.
    - Update unused concessional cap amounts and the TSB at 30 June.
    - Assess Division 296: earnings are the year's super distributions,
      franking credits and realised gains after the one-third discount, in
      accumulation and pension, with the gains scaled by the transitional
      factor (0.2 in 2026-27 to 1.0 from 2030-31). Contributions are excluded. The reference balance
      is the prior and current 30 June TSB
      ([ADR 0028](../decisions/0028-division-296-tax.md)). The tax is
      released from super, accumulation first, on 30 September 15 months
      after the year ends; any remainder is paid personally. It appears as
      the `division_296` flow.
    - Check that the pension minimum was met, unless the pension is
      exhausted.

**Home loan.** With `mortgage`, interest accrues before step 0 each day and is
charged at month end. The required repayment is paid before spending (step 7)
through the same waterfall. Spending and tax may redraw extra repayments after
cash and before sales, and an extra repayment takes `extra_share` of the new
investment in step 10. An offset account linked to the loan takes
`offset_share` of it, pays bills straight after cash (or last from retirement,
if the plan keeps it against the loan), is part of the assets in the identity below
and reduces the balance that interest is charged on. Details are in
[home-loan.md](home-loan.md)
([ADR 0052](../decisions/0052-home-loan-in-the-ledger.md),
[ADR 0074](../decisions/0074-offset-account-on-the-home-loan.md)). The daily `total`
is then net of the amount owed (`mortgage` column), and the identity below is
checked on assets, with principal repaid net of redraws as an outflow. A second
identity checks the loan.

**Investment property.** With `investment_property`, rent arrives on the first
of each month and the month's running costs fall due then. The property loan's
repayment follows the home loan's, and the costs follow both, before spending.
Value growth and interest are charged at month end. Net rent is taxed with
losses quarantined unless `losses_offset_other_income`. The daily `total`
includes the property's equity (`property_value` less `property_loan`).
`spendable`, which excludes the property's equity, is the wealth every spending
rule uses. Rent is an inflow in the assets identity, and costs and principal
repaid are outflows; the property loan and the value reconcile separately.
Its loan can have an offset account too, which pays bills before the home
loan's does ([ADR 0076](../decisions/0076-offset-account-on-an-investment-loan.md)).
Details are in [investment-property.md](investment-property.md)
([ADR 0054](../decisions/0054-investment-property-in-the-ledger.md)).

**Home value, rent paid and moving in.** With `home`, the home's running costs fall due on the first of each month and
are paid before spending; its value grows monthly and is in no wealth total. A renter's `rent_paid_weekly` is paid
the same way. With `investment_property.move_in`, the property becomes the home on that day: its loan becomes the home
loan, rent stops, and its value stays in total wealth as `home_in_wealth` (a transfer, not a flow)
([ADR 0055](../decisions/0055-home-value-rent-paid-and-moving-in.md)).

The opening value plus market P&L, cash salary and employer contributions,
less contributions tax, spending paid, tax paid and fund tax, must equal
total wealth at the close of every calendar day (`rtol=1e-11, atol=1e-6`).
Otherwise the run raises `ArithmeticError`. Distributions, purchases, sales,
pension payments, lump sums and non-concessional contributions are internal
transfers between the person's accounts.

## Quiet days and shared days before retirement

[ADR 0062](../decisions/0062-skip-quiet-days-and-branch-at-retirement.md). These change how long a run takes and no
figure in it.

**Quiet days.** Most calendar days have no event: in a 50-year run of the invented default plan, 2,168 of 18,263
days had one. Before the loop the ledger marks every day on which something is scheduled: the first day, 1 July
2027, each 30 June, the first day of each month, paydays, Age Pension paydays, loan repayment days, the last
observation of each quarter, rebalancing days, dated non-concessional contributions, the day of moving in, the
pension's first day and each month-end after it, and each month-end when there is a loan, a home or an investment
property. A day is *quiet* when:

- it is not marked;
- no super contribution arrives on it; and
- if it is an observation day, nothing is waiting for an observation (spending, the home's or property's costs,
  rent, a loan repayment or a scheduled saving), no assessed tax has fallen due, and cash after the day's interest
  is not above the buffer while spare cash is being invested.

On a quiet day the ledger runs only the statements the full day would have run, in the same order: interest
accrues on each loan, interest is credited to cash, the day's returns multiply the prices, the three accounts are
valued and the wealth totals are written. On a quiet day without an observation the account values are those of
the last day that valued them, since no price or holding has changed. The reconciliation above is not evaluated on
a quiet day, where its two sides are the same sum. A day treated as busy when it could have been quiet costs time
only, because the full day's code is unchanged. `_run(..., every_day=True)` runs the full day's code on every day,
and a test compares its whole output with the normal run.

**Rows.** The daily frame is built from one list per column, filled by position, in place of a named row per day.

**A couple's days.** Both people's paydays, contribution arrivals and pension dates are marked. With the \$500 smallest
purchase, interest on cash alone rarely makes a day busy.

**Shared days before retirement.** `run_ledger_branches(path, scenarios, rules_by_year)` takes scenarios that
differ only in their spending rule. A spending rule is first used on the retirement date, so the first scenario
runs in full and the ledger's whole state at the start of that date is kept; every other scenario continues from a
copy of it. Each result equals that scenario's own `run_ledger`. When the retirement date is the first day or
outside the run, each scenario runs in full. The planner uses it for the strategies compared on one market draw
([plan-and-app.md](plan-and-app.md)).

**Retiring at a wealth target** ([ADR 0063](../decisions/0063-retire-at-a-wealth-target.md)).
`WealthTarget(amount, growth, measure, earliest)` asks for retirement on the day after wealth first closes at or
above a target. On day *n* of the run (the first day is 0) the target is

    amount x (1 + growth) ** (n / 365.25)

so with `growth` set to the CPI assumption the amount is in today's dollars. `measure` names the daily column
compared with it, `total` or `spendable`. A close counts when the next day is in the run, is not before `earliest`
and is before the scenario's own retirement date, which stays the latest date. Every calendar day's close is
checked, observation day or not. The ledger knows only this window: the planner's two rules for combining a target
with the planned retirement age ([ADR 0066](../decisions/0066-retire-at-the-target-and-the-planned-age.md)) differ
only in which birthdays it puts at `earliest` and on the scenario.

`run_ledger_branches(path, scenarios, rules_by_year, target=..., retiring=...)` runs the first scenario until such
a close, keeps the state at the start of the next day *d*, calls `retiring(d)` for the scenarios with retirement
date *d*, and continues each from the kept state. Each result is the ledger `run_ledger` gives for the scenario
`retiring` returned, and `LedgerResult.retirement_date` is *d*. This rests on one property: the days before a
retirement date are the same whatever that date is. Pay, withholding, contributions, saving and spending before
retirement do not look ahead to it. Super access does depend on it, but a day before both candidate dates is
either past the 65th birthday, when access is unrestricted for both, or before access for both. The caller must
give each scenario what follows from its date; the planner moves the pension's start to the later of the age
asked for and the access date. When the target is never reached the scenarios run as given.

Example: a target of $1,250,000 at 2.5% inflation is $1,250,000 x 1.025 ** (400 / 365.25) = $1,284,264 on day 400.
If total wealth first closes at or above the day's target on day 400, the retirement date is day 401: no pay is
received from that day, the month's retirement spending starts on the next first of the month, and with a
percentage start it is the starting rate times spendable wealth at the close of the day before that date.

**Checking that nothing changed.** `scripts/ledger_reference.py write FILE` records a fingerprint (a SHA-256 of the
exact bytes of each numeric column and of the text of every other value) of each ledger's daily frame, event log,
yearly records and outstanding items, and of each path summary, for a set of invented plans that between them use
every part of the ledger, for any plan files given, and for every ledger and summary the test suite calculates.
`check FILE` runs them again and names each part that differs. It also runs each plan's strategies through
`run_ledger_branches` and reports any that differs from its own full run. Use it before and after any change that
is meant to leave results as they are.

## Defaults and their status

| Convention | Default | Status |
| --- | --- | --- |
| Pay frequency | Fortnightly from `first_payday` | Engineering choice |
| SG and sacrifice arrival | 7 business days after payday (weekdays only) | The legal deadline, ignoring public holidays; actual employer timing may be earlier |
| PAYG withholding | Optional `payg_withholding` (ledger default off; planner on). In each financial year every payday withholds 1/26 of `assess` applied to a full year's salary less sacrifice (SG and sacrifice as low-tax contributions; cover as entered). The 30 June assessment's liability is net tax plus Division 293 less the year's withholding, so a negative balance is refunded at settlement | [ADR 0022](../decisions/0022-payg-withholding.md). An estimate, not the ATO withholding schedules; investment income and part-year work are settled at assessment |
| Tax settlement | 31 October after the year | Engineering choice: a self-lodger's due date. Agents and assessment notices give other dates |
| Distribution timing and size | Quarterly, at annual_yield/4 of price | Labelled assumption (estimated income mode) |
| Franking credit ratio | 30% company tax | Assumption; base-rate entities pay 25% |
| Fund realised gains | None | Simplification: overstates net fund returns when funds turn over assets |
| Rebalancing | Optional per account (`outside_rebalance`, `super_rebalance`; ledger default off, planner default annual). On the first return observation of a calendar year, accounts reset to target weights at pre-return values. Outside sales are CGT events labelled `purpose = rebalance`; super switches are untaxed | [ADR 0018](../decisions/0018-planner-annual-rebalancing.md); untaxed super switching overstates fund returns |
| Parcel selection | Within each asset, lowest taxable gain per dollar of proceeds first, for every outside sale (spending, tax and rebalancing) | Specific identification is allowed where records show which units were sold (ATO); the greedy per-sale order is an engineering choice. [ADR 0031](../decisions/0031-sell-lowest-taxable-gain-parcels-first.md) |
| Interest on cash | `cash_interest` (ledger default 0; planner default 3% a year, an assumption), credited daily, taxable | [ADR 0021](../decisions/0021-cash-interest-and-withdrawal-rates.md); no bank interest calendar, deposit rate curve or term deposits |
| Outside contributions | Surplus sweep (ledger default) or a fixed per-payday amount, optionally indexed each 1 July; from the retirement date all cash above the buffer is reinvested | User requirements, [ADR 0020](../decisions/0020-outside-contributions-stop-at-retirement.md) and [ADR 0030](../decisions/0030-reinvest-surplus-cash-in-retirement.md) |
| Smallest purchase | Spare cash is invested once it exceeds `minimum_investment`: 0 for one person, $500 for a couple (planner) | Engineering choice ([ADR 0070](../decisions/0070-a-couple-in-one-ledger.md)): without it the interest on cash buys a few cents most days, and every purchase is a parcel to rank |
| Default weights | Opening holdings' proportions; error if none | Prevents silently investing in an arbitrary asset |
| Opening TSB at the prior 30 June | Opening super value unless supplied | Input; supply the true value for cap tests |

## Outputs

`LedgerResult` contains:

- `daily`: balances by account, flows, accessibility, pending contributions
  and tax liabilities, one row per calendar day;
- `events`: every salary, contribution, distribution, buy, sale (with
  parcel, gain and acquisition date), spending payment, shortfall, pension
  payment, lump sum, assessment, settlement and fund-tax record;
- `annual`: the full `TaxAssessment`, contributions against the cap,
  non-concessional total, fund tax, pension minimum and amount paid, TSB,
  spending, shortfall, unused cap history and transfer balance;
- `outstanding`: tax liabilities, unpaid tax debts, pending contributions,
  unpaid scheduled spending, losses carried forward and unused caps at the
  horizon.

For a couple, `daily` also has each person's part of nine flows and three balances (`salary_partner`,
`outside_investments_joint`), `events` an `owner`, `partner_annual` the second person's yearly records, and the result
both retirement dates and `couple_retired`, the day the household retires.

`write_ledger_report` writes `daily.csv`, `events.csv`, `annual.json` (with
the rule-set hash and assumptions) and `ledger.png` directly from Python. The picture stacks the daily balances of cash, any
offset accounts, outside investments and super.

## Parcel selection

Every outside sale names the parcels it sells, within each asset, in
ascending order of

    k = taxable gain if the whole parcel were sold today / its value today

with ties broken by acquisition date. The taxable gain follows the ledger's
CGT events:
- before 1 July 2027, `value − cost base`;
- from that date, the deferred gain `reform value − cost base` plus the
  post-reform gain on the indexed base (`post_reform_gain`).

A gain counts at `1 − cgt_discount_individual` (half) when it is eligible
for the discount: it is positive, held 12 months and not post-reform.
Losses give a negative k, so they are realised first.

The rule chooses the cheapest parcels sale by sale. It does not plan sales
across years. For example, it does not hold a loss back for a later
high-income year. A sale draws on the cheapest parcels first, which leaves
lower-cost parcels for later sales.

The ATO lets an investor choose which shares or units were sold when
records (for example CHESS or issuer statements) identify them.
[Keeping records of shares and units](https://www.ato.gov.au/individuals-and-families/investments-and-assets/capital-gains-tax/shares-and-similar-investments/keeping-records-of-shares-and-units)
(last updated 22 June 2026, viewed 30 October 2026) gives an example of an
investor selling a later, higher-cost parcel to realise a loss. The model
assumes such records are kept. Managed-fund unit registries can differ in
what they report.

**Computation.** Every sale ranks every parcel of the assets being sold, so
the ranking is the ledger's most repeated calculation. Since
[ADR 0042](../decisions/0042-faster-ledger-summaries-and-worker-priority.md)
the run caches each acquisition date's 12-month anniversary
(`twelve_month_anniversary`), each date's quarter number and the indexation
factor for each whole number of quarters and CPI assumption
(`indexation_for_quarters`, the function `indexation_factor` itself uses).
The arithmetic and the order of operations are unchanged, and full ledger
outputs on 48 fixed 40-year paths were bit-for-bit identical before and
after. Valuations still add holdings left to right: Python's built-in
`sum()` compensates float rounding from 3.12, so it is avoided where it
would change results.

Since [ADR 0062](../decisions/0062-skip-quiet-days-and-branch-at-retirement.md) the ranking itself runs on arrays.
The ledger keeps, beside the list of parcels, arrays of each parcel's asset, units, cost base, acquisition date,
12-month anniversary, quarter number and value at the reform, in the list's order; purchases are appended and each
sale reorders them with the list. A sale computes every parcel's `k` in one array calculation, each element going
through the operations above in the same order, and sorts by `k` then acquisition date with a stable sort, so
parcels equal in both keep their order. The parcels remain the record: the proceeds, cost and gains of each parcel
sold are calculated from the parcel as before, and units by asset are totalled in the order the loop added them. A
plan that invests a little spare cash on most observation days holds about a thousand parcels late in a 50-year
run, and ranking them one at a time took 60% to 75% of such a ledger's time.

## Limitations

- **Horizon.** Years after 2026-27 depend on an assumed CPI and wage growth.
  A horizon ending before 30 June reports the partial year as
  `unassessed_year`. The horizon is `end_date` when set (the planner sets
  the requested end), otherwise the last observation. `end_date` may be up
  to a week after the last observation; those days carry the last close
  with no return, so a 30 June on a weekend is still assessed
  ([ADR 0034](../decisions/0034-future-observation-calendar-and-accounting-end.md)).
  `unassessed_year["estimated_tax"]` assesses the partial year as if it ended
  on the last day (full-year thresholds), less withholding. It excludes
  Division 296 and fund tax on gains for the partial year.
- **Age Pension.** With `age_pension=True` (the planner's setting), the
  single Age Pension is paid fortnightly from a fortnight after Age Pension
  age, means-tested on the previous close. SAPTO applies from the year Age
  Pension age is reached ([age-pension.md](age-pension.md)). Without it, a
  run reaching Age Pension age stops with `UnsupportedRule`.
- **CGT reform.** On 1 July 2027 each parcel held records its 30 June
  close as the deemed reacquisition value. Later sales split into a deferred
  gain and an indexed post-reform gain. Opening parcels for runs starting
  after the reform must supply that value.
- **Income split.** The income split is an assumption, not a fund's actual tax
  statement. Foreign income and credits, AMIT cost-base adjustments and
  capital-gain distributions are not modelled.
- **People and policies.** One person, or a couple who live together with no dependants and both live to the end
  ([couples.md](couples.md)).
- **Super realised gains.** A fund's realised gains depend on its trading,
  which is not published. The ledger uses one assumed annual realisation
  share (plan default 20%) on an aggregate cost base. The opening balance is
  taken to carry no accrued gain. Unrealised losses are not realised, so
  there are no fund capital losses.
- **Excess regimes.** Excess contributions, excess transfer balances and
  early access stop the run by design; tax that cannot be funded is recorded
  as unpaid.

Revision history: 2026-10-28, first implementation. 2026-10-30, surplus cash reinvested from retirement
(ADR 0030) and parcels sold lowest taxable gain first (ADR 0031). 2026-11-02, Age Pension receipts exempt
the minimum tax on capital gains (ADR 0033); accounting end separate from the last observation, and period closes
only for complete periods (ADR 0034); fund tax accrued with each accumulation distribution and an estimated tax on
an unassessed final period (ADR 0035); opening year-to-date position required for a start after 1 July (ADR 0036);
bring-forward counted once per dollar and the age-75 acceptance deadline (ADR 0037); gross wages and the Work Bonus
starting credit, and order-independent distributions (ADR 0038). 2026-11-13, home loan, with total wealth net
of it (ADR 0052); investment property, with spending rules on spendable wealth (ADR 0054); home value, rent paid and moving in (ADR 0055).
2026-12-24, couples (ADR 0070), and sales with less overhead (ADR 0073). 2026-12-26, an offset account on the home
loan (ADR 0074) or an investment property's loan (ADR 0076).
