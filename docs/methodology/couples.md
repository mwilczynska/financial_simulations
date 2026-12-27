# Couples

Date: 2026-12-24. Status: implemented and tested ([validation](#validation)).

Decisions: [ADR 0070](../decisions/0070-a-couple-in-one-ledger.md) (one ledger, whose money is whose),
[ADR 0071](../decisions/0071-couple-tax-and-age-pension.md) (tax and Age Pension) and
[ADR 0072](../decisions/0072-couple-results-in-stages.md) (results). Rules: the
[2026-27 register](../rules/au-2026-27.md#couples) and its [projection](../rules/au-projection.md).

## Purpose and scope

A plan can be for two people instead of one. Each keeps their own birth date, pay, super, pension, tax return and
retirement rule. They share cash, a home and one spending plan.

**In scope:** two Australian residents who live together all year, have no dependants and both live to the end of the run.

**Not modelled:** the years after one of them dies, separation, contribution splitting, spouse contributions, part-time work,
and couples separated by illness.

Everything on the other methodology pages applies to each person unless this page says otherwise. A plan for one person is
the same ledger with a list of one, and its results are unchanged.

## Inputs

The first person's sections of the plan file are those of a single plan. The second person's have the same names and
fields under `partner` (schema version 5; [plan and app](plan-and-app.md)).

| Section | Holds |
| --- | --- |
| `[person]`, `[partner.person]` | Name, birth date, planned retirement age and any wealth target |
| `[employment]`, `[partner.employment]` | Salary and salary sacrifice; a salary of 0 means no pay |
| `[outside]`, `[partner.outside]`, `[joint]` | Today's investments, their cost base and date, the mix, and a fixed yearly addition |
| `[super]`, `[partner.super]`; `[pension]`, `[partner.pension]` | Balance, mix, last 30 June's balance; when each pension starts |
| `[spending]` `one_retired`, `one_retired_annual` | Spending while one is retired and the other works |
| `[joint]` `saving_share` | The share of savings that goes to the joint portfolio |
| `[investment_property]` `owned_share` | The first person's share of the property |
| `[year_to_date]`, `[partner.year_to_date]` | This financial year before the start |

Cash, the buffer, loans, the home, hospital cover, other assessable assets, spending, assumptions and market settings exist
once. A partner's or joint mix left empty is the first person's mix, and follows it when it changes.

`partner.included = false` keeps the second person's details in the file and runs a single plan.

## Whose money

| Money | Owner | Taxed to |
| --- | --- | --- |
| Pay, super, pension, Age Pension | The person | The person (super under the fund's own rules) |
| An outside portfolio in one name | The person | The person |
| The joint portfolio | Both equally | Half each |
| Cash | The household | Interest half each |
| Investment property and its loan | By the entered share | Rent, interest, costs and losses by that share |
| Home, home loan, any loan's offset account, other assets | The household | – |

## Saving

Spare cash $X$ is what stands above the buffer at an observation close, after the day's payments. It is invested once it
exceeds \$500. For each portfolio the ledger keeps the cash that it or its owner brought in since the last purchase:

- to a person's own portfolio: take-home pay after withholding, minimum pension payments, Age Pension, tax refunds, their
  share of rent, and that portfolio's distributions;
- to the joint portfolio: its own distributions.

Interest, and cash held at the start, belong to both and are left out of the count.

With $q_1$, $q_2$ and $q_J$ these amounts and $j$ the chosen joint share of savings:

$$
X_1 = X\,\frac{(1-j)\,q_1}{q_1+q_2+q_J}, \qquad
X_2 = X\,\frac{(1-j)\,q_2}{q_1+q_2+q_J}, \qquad
X_J = X\,\frac{q_J + j\,(q_1+q_2)}{q_1+q_2+q_J}
$$

When nothing was brought in, the two people's own portfolios share the cash equally.

*Example.* Since the last purchase one person brought in \$4,000 and the other \$2,000, the joint share is 20% and \$1,500 is
spare. The joint portfolio gets \$300, the first person's \$800 and the second's \$400.

**Fixed savings** instead invest each person's yearly amount on their own paydays while they work, and the joint amount on the
first person's paydays while they work and the second's after that, as far as cash above the buffer allows. Once both have
retired all spare cash is invested as above.

## Paying

A payment due (a loan repayment, housing cost, spending or tax) is met from, in order:

1. cash;
2. an offset account on a loan ([home loan](home-loan.md#the-offset-account)), an investment property's before the home loan's;
   from the first retirement it comes last instead if the plan keeps it against the loan;
3. extra home loan repayments drawn back (not for loan repayments or an investment property's costs);
4. every outside portfolio in proportion to its value; within one, across tickers by value, and within a ticker the parcel
   with the lowest taxable gain per dollar first ([parcel selection](retirement-ledger.md#parcel-selection));
5. the accumulation balances of whoever has reached super, in proportion;
6. extra payments from the pensions, in proportion.

What is left is a shortfall. When both tax returns settle on one day and one is a refund, the refund is received first.

Because every step is in proportion, no result depends on which person is entered first.

## Retiring, and three amounts of spending

Each person's pay stops, and their super becomes accessible, by their own retirement date.

**The household** retires when nobody in it is paid any more: the later of the two dates when both have a salary, the earner's
date when one does, and the later date when neither does.

| From | Spending |
| --- | --- |
| The start | `spending.annual` |
| The first retirement, when both have a salary | `one_retired_annual`, or the same as before |
| The household's retirement | The retirement amount or percentage; strategies start here |

All three rise together with prices and any real change a year.

**Wealth targets.** Each person can have a target on the household's total or spendable wealth, with their own window of ages
([ADR 0063](../decisions/0063-retire-at-a-wealth-target.md), [ADR 0066](../decisions/0066-retire-at-the-target-and-the-planned-age.md)).
The ledger runs until a close at or above a target that is still open. That person retires the next day. The run continues
from the saved state with the other target still open, so the second date is found on the path the first retirement leaves.
Everything before a retirement date is the same whatever that date is, so each result equals a run with both dates given.

## Tax

Each person is assessed on their own income with the single rules ([Australian rules](australian-rules.md)). Four rules use
both people's figures. $Y_i$ is taxable income, $R_i$ rebate income and $T_i$ income tax before offsets.

**Seniors and pensioners offset.** For a person who reaches 67 by 30 June, with $M$ = \$1,602:

$$
\text{offset}_i = \max\big(0, \lceil M - 0.125\,\max(0, R_i - \theta(M)) \rceil\big)
\quad\text{if}\quad \frac{R_1+R_2}{2} < \theta(M) + \frac{M}{0.125}, \quad\text{else } 0
$$

The threshold depends on the year's first two tax rates $r_1$, $r_2$ and the tax-free threshold $F$ = \$18,200:

$$
\theta(m) = F + \frac{445 + m}{r_1} \ \text{ if that is at most } \$37{,}000, \ \text{ else } \
\theta(m) = \frac{r_1 F + 445 + m + 37{,}000\,(0.015 + r_2 - r_1)}{0.015 + r_2}
$$

rounded up to a dollar. For 2026-27 $\theta(M)$ is \$31,847 and the cut-out \$44,663; from 2027-28, with $r_1$ = 14%, they are
\$32,822 and \$45,638.

**Unused offset.** When both are entitled and $T_i < M$, person $i$ passes on $M - T_i$. If $Y_i$ is over \$6,000 the amount
passed is $M - 0.15\,(Y_i - 6{,}000)$ instead. The other person's offset is worked out again with $m$ equal to $M$ plus the amount
received.

*Example.* One person has no taxable income and the other \$42,000. The receiver's $m$ is \$3,204 and $\theta$ is \$39,632, so
the offset is $3{,}204 - 0.125 \times 2{,}368$ = \$2,908.

**Medicare levy.** With $L_i$ the levy on person $i$ alone, $Y = Y_1 + Y_2$ and the family threshold $H$ = \$47,238 (\$61,623 for a
person entitled to the seniors offset), nothing is payable while $Y \le H$. Above it each levy falls by

$$
\max\big(0,\ 0.02\,H - 0.08\,(Y - H)\big)\,\frac{Y_i}{Y}
$$

or by the whole reduction when only one person would pay. What one person's levy cannot absorb reduces the other's.

*Example.* Incomes of \$29,000 and \$29,500 carry levies of \$98.90 and \$148.90 alone. Together the reduction is \$43.80, and
they pay \$77.19 and \$126.81.

**Medicare levy surcharge.** Without hospital cover for both, the tier is set by the two incomes for surcharge purposes added
together, against \$210,000, \$246,000 and \$328,000. The rate applies to each person's own income. A person whose own income is
\$28,011 or less pays none.

**Withholding.** Each person's employer withholds a 26th of the tax on their own full-year salary, without the surcharge.

## Age Pension

One assessment a fortnight, on the previous day's closing balances, from a fortnight after the older person turns 67:

```
assets      = cash + outside investments + pensions + super of whoever has turned 67
              + other assessable assets + investment property equity
income      = deemed income on the financial assets + wages + net rent
reduction   = max(assets over the limit x $3 per $1,000, income over the free area x 50c)   for the two together
each is paid  max(0, $933.00 - reduction / 2)                                                if they have turned 67
```

| For the two together, 2026-27 | Value |
| --- | --- |
| Assets limit | \$499,000 homeowners; \$766,000 non-homeowners |
| Income free area | \$396 a fortnight |
| Deeming | 1.75% to \$110,600, 3.75% above |
| Nothing is paid from | \$1,121,000 or \$1,388,000 of assets; \$4,128 a fortnight of income |

- **A partner under 67.** Their accumulation super is left out of both tests. A pension they have started is counted, and so
  are their wages, in full.
- **Work Bonus.** Each person of Age Pension age has their own balance ([Age Pension](age-pension.md)).
- **The younger person's first payment** is a share of a fortnight: the days since their birthday, over 14.

*Example.* Homeowners hold \$400,000 in cash and investments and \$15,000 of other assets. The older is 67; the younger is 62 with
\$400,000 in super. Assets of \$415,000 are under the limit. Deemed income is \$491.85 a fortnight, \$95.85 over the free area, so
the older person is paid $933.00 - 23.96$ = \$909.04. When the younger turns 67 the same money is assessed at \$815,000: \$316,000
over the limit, which takes \$474 from each. Both are then paid \$459.00.

## Results

[ADR 0072](../decisions/0072-couple-results-in-stages.md) explains the layout. Every amount is in today's dollars.

**A path's stages** are its days before the first retirement, from it to the household's, and after. For each stage:

| Figure | Definition |
| --- | --- |
| Spending a year | Spending paid ÷ months whose first day is in the stage × 12 |
| Pay a year | Each person's salary after sacrifice, before tax ÷ paydays in the stage × 26, added |
| Age Pension, tax a year | Amount in the stage ÷ its length in years |
| Drawn from savings a year | (Spending + tax + housing and property costs and interest − pay − Age Pension − rent) ÷ years |
| Wealth at the start | Total wealth at the close before the stage |
| First ran short | Whether the path's first shortfall fell in the stage |

Across paths the card shows medians among the paths that have the stage, and the share of all paths that first ran short in it.
The shares add up to the share of paths that ever ran short. (A path that runs out through unpaid tax alone has no shortfall
and is in none.)

**Each person's figures** come from their own columns of the daily ledger (`salary_you`, `accumulation_partner`,
`outside_investments_joint` and so on), converted to today's dollars like the household's. The household's column is always
the sum of its parts. Super and outside investments *at retirement* are the balances at the close of the day that person retires,
or of the first day for someone who already has. A joint portfolio's is from the day the household retires.

**The boxes on the Paths page** show the couple or, with *Figures for*, one of the two. A person's eight are among the measures
of the *Each of you* table, for the path or group on screen: the age they retire at, super and outside investments at
retirement and at the end, withdrawals from super, Age Pension, and one figure for their personal, super fund and Division 296
tax. Across a group each is a median, except that Age Pension is the share of paths paid any and the median among those.
Spending, shortfalls, shared cash, joint investments, loans and property have no single owner in the ledger, so they are shown
for the couple only.

**Wealth can be stacked three ways** ([ADR 0075](../decisions/0075-every-split-of-a-couples-wealth.md)): by account (cash, an
offset account, outside investments, super, pension), by person (shared cash, everything of each person's, joint investments), or
by both, with each person's investments, super and pension apart. On one path the three have the same total. Across paths each
band is a median taken on its own, so the totals differ a little.

**Withdrawal rates, spending and shortfalls** are the household's, over the household's spendable wealth and retired years.

## Assumptions and limitations

- **Sales are not planned around two tax rates.** Selling first from the person with the lower rate would often cost less
  tax, and so would investing in their name. Results are slightly cautious for couples with very different incomes.
- **Joint money is half each**, as the tax office presumes for joint accounts and shareholdings. Unequal shares can be entered
  for the investment property only.
- **Both live to the end.** Runs to an advanced age overstate the years with two pensions and two tax scales, and also the years
  of two people's spending.
- **One set of hospital cover, one home, one spending plan.**
- **Family Medicare thresholds** are last year's, the latest set, and are not indexed.
- **Some Age Pension figures** come from secondary sources; the [register](../rules/au-2026-27.md#couples) lists them.

## Validation

Tests in `tests/test_couple.py` (the ledger and rules) and `tests/test_couple_plan.py` (the plan, results and app):

| Check | How |
| --- | --- |
| Neither person is favoured | Exchanging the two people leaves every household figure the same to 1 in 10⁹, and each person's own figures swap, with a loan, a property, both saving modes and a strategy |
| Two people are twice one | Two identical people, with twice the cash, loans and spending, have twice what one has, to 1 in 10⁸ |
| A partner with nothing changes nothing | While incomes are above the family thresholds, every household column equals the single plan's exactly |
| Published figures | Age Pension rates and all four cut-offs; seniors offset thresholds; Medicare thresholds and surcharge tiers |
| Two targets | Each result equals, exactly, a run with the two dates it found given as planned dates |
| One partner under 67 | The first payment equals the rule worked by hand; the second person's super counts from their birthday |
| Stages | They cover every day of each path once, with exactly the pay and spending entered when wages follow prices |
| Parts add up | Each person's balances, tax, pension and flows add up to the household's, in nominal and today's dollars |
| Quiet days | Skipping them ([ADR 0062](../decisions/0062-skip-quiet-days-and-branch-at-retirement.md)) changes no number |

**One person's results are unchanged.** `scripts/ledger_reference.py` fingerprints every number, column type and record of a
ledger. On 24 December 2026 the fingerprints of 84 ledgers from ten single plans (six invented, four saved ones), and of the
183 ledgers and summaries the single-person tests calculate, were equal to those taken from the code before this change. Four
results saved by the earlier version opened, and re-running a path of each gave the saved ledger exactly.

**In the app.** Five invented couples were run and their pages looked at: one person who retires long before the other, a
wealth target each with two strategies, one earner, both already retired, and one with different mixes, a compared portfolio, a
part-owned property and an October start. The first run showed one person's median investments above the household's whole
wealth: each person's own columns were not converted to today's dollars. They now are, and a test compares every column.

**Many portfolios and tickers.** On 27 December 2026 the user's Paths page stopped with an error. Its table of markets shows
every portfolio before it scrolls, and with four or more portfolios (the combined one included) and six or more tickers the
height it asked for was a NumPy number, which Streamlit refuses. The tests' couple had five tickers, one too few to show it. A
table's height is now always a plain number, and the app test's couple has six tickers. Two invented couples with a different mix
in every account and ten tickers were then taken through every page, one of them comparing portfolios: names were cut short in that
table and in the legends of the Markets page's histograms, and both now fit.

## Reproducibility

The market draws are the single plan's: path *k* has the same days whether the plan is for one person or two, and for every
person's portfolio on it. Files name people by place, so results do not depend on the names entered.

## References

- Medicare Levy Act 1986 (Cth), compilation No. 53, 1 July 2026, ss 3, 7, 8 and 8D:
  [legislation.gov.au](https://www.legislation.gov.au/C2004A03351/2026-07-01/2026-07-01/text/original/epub/OEBPS/document_1/document_1.html).
  Read 24 December 2026.
- Income Tax Assessment (1936 Act) Regulations 2025 (Cth), ss 9 to 12:
  [legislation.gov.au](https://www.legislation.gov.au/F2025L01060/asmade/2025-09-09/text/original/epub/OEBPS/document_1/document_1.html).
  Read 24 December 2026.
- Age Pension rates and limits: the sources, and which are secondary, are in the
  [register](../rules/au-2026-27.md#couples).

## Revision history

- 2026-12-24: first version, with the implementation.
- 2026-12-26: the home loan's offset account in the order of paying (ADR 0074); wealth by person and account (ADR 0075); an
  offset account on an investment property's loan (ADR 0076); outside investments at retirement among each person's figures.
- 2026-12-27: each person's figures in the boxes on the Paths page; the Paths page's table with many portfolios and tickers.
