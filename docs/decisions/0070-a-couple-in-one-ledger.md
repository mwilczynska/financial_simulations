# ADR 0070: a couple in one ledger, with separate and joint portfolios

Date: 2026-12-24.

Status: accepted; implemented and tested. The user chose the scope on 24 December 2026 (below). The law it applies is
in [ADR 0071](0071-couple-tax-and-age-pension.md) and how results are shown in
[ADR 0072](0072-couple-results-in-stages.md).

## Context

The planner covers one person. [PLAN.md](../../PLAN.md) (2E) puts couples after the single-person model: separate ages,
work and retirement dates, ownership, tax, super release and pension records, with shared spending, and it asks for the
interval in which one partner can reach super and the other cannot to be validated.

The user's choices:

- investments outside super are held **separately**: each person has their own balance, cost base, mix and savings from
  their own pay, with an optional **joint** portfolio;
- each person can have their own mix inside super, the same as the other's to start with;
- household spending has **three amounts**: now, while one of the two still works, and once both have retired. A
  spending strategy starts when the second person retires;
- each person has their **own retirement rule**: a planned age and, if wanted, a target on household wealth;
- **both live to the end** of the run. The survivor stage, comparing retirement ages, splitting super contributions
  and part-time work are left for later.

## Alternatives considered

- **Two single ledgers added together.** Household spending, the order money is drawn in, the Age Pension's combined
  tests and the family Medicare rules all join the two people, so neither can be run alone.
- **A second ledger for couples beside the single one.** No risk to single results, but about 1,000 lines of tax,
  sale, loan and spending logic would exist twice and drift apart.
- **One ledger over a list of people and a list of portfolios**, where a single plan is a list of one.

For money that is not invested:

- **A cash account each**, with household spending shared by a rule. It doubles the buffers, needs a rule for who pays
  what and a second rule for when one account is empty, and would show two small cash balances few people care about.
- **One household cash account.** Pay goes in, spending and tax come out, and what is left over is invested in the
  portfolio of whoever it came from.

## Decision

One ledger. `LedgerScenario` keeps its fields for the first person and the household and gains `partner` (`Partner`:
the second person and everything in their own name), `joint` (`JointPortfolio`) and `one_retired_spending`. Inside the
run, `_Member` holds one person's super, contributions, pension and tax year, and `_Portfolio` one set of outside
investments. A single plan has one of each and its results do not change.

**Whose money.**

| Money | Owner | Taxed to |
| --- | --- | --- |
| Pay, super, account-based pension, Age Pension | The person | The person (super under its own rules) |
| Each person's outside portfolio | The person | The person |
| Joint portfolio | Both, equally | Half each |
| Cash | The household | Interest half each |
| Investment property and its loan | By an entered share (half to start) | Rent, interest, costs and losses by that share |
| Home, home loan, other assets | The household | – |

**Paying for things.** Spending, tax and loan repayments come from cash, then any redraw of the home loan, then sales
from every outside portfolio in proportion to its value (within a portfolio, the single plan's rule: across tickers by
value, lowest taxable gain first), then the accumulation balances of whoever has reached super, in proportion, and then
extra pension payments, in proportion. When one person is due a tax refund on the day the other owes tax, the refund
is received first. No order depends on which person is entered first.

**Saving.** Spare cash above the buffer goes to the portfolios in proportion to the cash each brought in since the
last investment: a person's take-home pay, pension payments, Age Pension, tax refunds and share of rent to that
person's own portfolio, and a portfolio's distributions back to that portfolio. A chosen share of what the two people
bring in can go to the joint portfolio instead. With fixed savings each person's amount goes to their own portfolio on
their own paydays, and the joint amount on the first person's paydays while they work and the second's after that.

**Smallest purchase.** A couple's spare cash is invested once it reaches \$500. Without a minimum the interest on cash
buys a few cents of every ticker on most trading days; each purchase is a parcel that every later sale has to rank.
The single plan keeps investing any amount, so that its results stay as they were.

**Retiring.** Each person's pay, super access and pension follow their own retirement date. The household is retired
from the later of the two dates: retirement spending, a strategy's start and yearly review, and reinvesting all spare
cash in fixed-savings mode start then. From the earlier date until then spending is `one_retired_spending`. Someone
without a salary has nothing to retire from, so with one earner the household retires when that person does; the
other's date still decides when their super can be reached. With no earner both dates count.

**Wealth targets.** Each person's target is compared with household wealth. The ledger runs until a target is reached,
retires that person from the next day, and continues from the saved state with the other person's target still active,
so a path can have two retirement dates found one after the other. Two equal targets are reached on the same day. A
target decides when someone stops work, so it needs a salary.

**Names.** Each person has a name, used in charts and tables. Files and results name the two by place (`you`,
`partner`, `joint`), so nothing in them depends on the names, and the two names must differ.

## Reasons and evidence

- **User requirements:** the choices listed above; daily accounting (ADR 0001).
- **Engineering judgement:** one cash account, sales in proportion to value, the savings rule, the \$500 minimum and
  equal shares of joint money. The tax office treats joint accounts and joint shareholdings as owned equally unless the
  owners show otherwise, which is the reason for the equal split.
- **Why proportions:** they make the result independent of the order in which the two people are entered, which gives a
  strong check: exchanging the two people must leave every household figure unchanged.

## Consequences

- Sales are not planned around the two tax rates. While one person still works, selling the retired person's
  investments first would often cost less tax, so results are slightly cautious.
- Results show up to three outside portfolios and four super accounts. ADR 0072 groups them by account or by person.
- A couple's run is not the sum of two single runs. The checks below use the cases in which it must be.
- The single plan's daily small purchases remain. The same minimum would make single runs faster and change their
  results slightly; it is a separate decision for the user.

## Implementation and validation

- **Code:** `retirement/ledger.py`, `retirement/plan.py` (schema version 5: `partner`, `joint`), `retirement/paths.py`.
- **Methodology:** [couples.md](../methodology/couples.md), [retirement-ledger.md](../methodology/retirement-ledger.md).
- **Tests and measurements:** listed in [couples.md](../methodology/couples.md#validation).
