# ADR 0076: an offset account on an investment property's loan

Date: 2026-12-26.

Status: accepted; implemented and tested. Extends [ADR 0074](0074-offset-account-on-the-home-loan.md), which had left it for
later, to the loan of [ADR 0054](0054-investment-property-in-the-ledger.md).

## Context

**User request** (26 December 2026): "I need the availability of an offset for an investment property which currently is not
available. Could you add it please?"

ADR 0074 put an offset account on the home loan only. Most of it applies to any loan: interest is charged on the loan less what
the account holds, and the money stays the borrower's to spend. A let property's loan differs in four ways that matter here:

- interest on it is deducted from the rent, so interest that is saved is also a deduction that is lost;
- it may have interest-only years, in which the repayment is the interest;
- net rent, and so the interest, counts in the Age Pension's income test;
- its owner may move in later (ADR 0055), and the same loan is then the home loan.

## Alternatives considered

For where an account can be:

- **One account that the plan links to either loan.** One set of settings, but a household with both loans may have an account on
  each, and someone who moves in would have to link it again.
- **The same settings on each loan** (chosen).

For which account comes first when a plan has both:

- **In proportion to what they hold.** Simple, but it takes money away from the loan whose interest is not deductible as readily
  as from the other.
- **By comparing the two rates after tax each day.** The marginal rate is not known until the year is assessed, it depends on
  who owns the property, and a loss carried forward moves the lost deduction to a later year.
- **A fixed order** (chosen). The plan's shares decide how savings are split. Where the ledger has to choose, spare cash goes to
  the home loan's account first, and bills are paid from the investment loan's account first.

For an interest-only repayment:

- **The fixed amount of ADR 0054** (`loan × rate / 26`). With an account less of it is interest, and the rest would pay the loan
  down, which an interest-only loan does not ask for.
- **The interest charged since the last repayment** (chosen). Only for a loan with an account, so other plans keep their results.

**Extra repayments on this loan** were considered with it and are still not offered. If they are drawn back for private spending,
that part of the loan is no longer for the property and its interest cannot be deducted. The ledger would have to follow two
purposes inside one loan. Taking money out of an account borrows nothing, so the question does not arise.

## Decision

A plan's `[investment_property]` section gets the three optional fields of `[mortgage]`: `offset_balance`, `offset_share` and
`offset_in_retirement`. The account needs `loan` above zero. `mortgage.offset_share + mortgage.extra_share +
investment_property.offset_share` cannot be more than 1; the home loan's count only while there is a home loan.

In the ledger the loan of an `InvestmentProperty` may now have the offset fields of `Mortgage`. The rules of ADR 0074 hold for
each account by itself: putting back what bills took, never holding more than is owed, freeing what a smaller loan no longer
needs, and the choice for retirement. What is new:

- **Interest and tax.** Interest each day is `max(B − O, 0) × i / 365`, and the rental result deducts what was charged. Nothing
  else in the tax calculation changes.
- **Interest-only years.** A repayment is the interest charged and not yet paid, and at most the fixed amount. The annuity that
  follows is the same as before.
- **Two accounts.** Each takes its own share of savings, after both have been given back what bills took, the home loan's first.
  With fixed contributions, what is left over fills the home loan's account and then the other. Bills are paid from cash, the
  investment loan's account, the home loan's account, the redraw, and then investments and super. An account that is kept against
  its loan comes last, in the same order.
- **Moving in.** The loan and its account become the home loan's together. From that day its interest is not deducted.
- **Age Pension.** Net rent is after the interest charged. The account is a financial asset, as cash is, and the property still
  counts at its value less the whole loan.
- **Daily columns.** `offset_account` and `interest_saved` are both accounts together. `property_offset` and
  `property_interest_saved` are the investment loan's part, only when that loan has an account.

In the app the *Investment property* card gets the same inputs as the *Home loan* card, and each slider stops at what the other
uses leave. The Outcomes page draws a loan card for each loan with an account. A loan that becomes the home loan is followed on
one card through the move.

## Reasons and evidence

- **User requirement:** an offset account for an investment property.
- **Tax (primary sources, read as search extracts; the ATO's site refuses automated reading).** Taxation Ruling TR 93/6 on loan
  account offset arrangements: the account earns no interest, and the loan's interest is less. A deduction is for interest that
  is incurred, so it falls by what the account saves. The ATO's pages on rental interest say that the interest on money redrawn
  from a rental loan for private expenses cannot be deducted.
- **Money taken out of the account (secondary source):** replies on the ATO Community forum, which are not rulings, say that an
  offset account is not a loan and that taking money out of it is not new borrowing.
- **Interest-only repayments (secondary source and inference):** Westpac's page on offset accounts says interest is charged on
  the loan less the account's balance. That an interest-only repayment falls with it is inferred from what such a repayment is.
- **The order (engineering judgement).** At a rate `i` and a marginal tax rate `m`, a dollar saves `i` against the home loan and
  `i (1 − m)` against the investment loan once the lost deduction is counted. The fixed order is the wrong one only when the
  investment loan's rate is more than `1 / (1 − m)` times the home loan's: 47% higher at `m` = 32%, or 64% higher at 39%.
- **Equivalence (tested):** with a market that returns nothing, the account raises net wealth by exactly the interest it saves,
  before any extra tax falls due.

## Consequences

- What $100,000 in the account is worth in a year at 6%, with a marginal rate of 39%:

  | Against | Interest saved | Extra tax | Left |
  | --- | --- | --- | --- |
  | The home loan | $6,000 | – | $6,000 |
  | The investment loan, when the rent makes a profit or losses reduce tax on salary | $6,000 | $2,340 | $3,660 |
  | The investment loan, while losses are carried forward | $6,000 | Later: $6,000 less loss to use against rent | $6,000 for now |

- Plans without an account on the investment loan give exactly the results they gave before.
- Clearing the property's value in the app now clears its rent, loan, account and move-in date too. They used to stay behind out
  of sight and stopped the run.
- **Not modelled:** one account linked to two loans, extra repayments or a redraw on this loan, partial offset, fees, and
  what ADR 0074 lists. For a couple the account is the household's, although the property and its deduction may be one person's.
- An earlier version cannot read a plan file with the new fields. They are optional, so older files read as before and the
  schema version stays 5.

## Implementation and validation

Code: `retirement/ledger.py` (`_Loan`, `pay_need`, the investing step and the Age Pension's net rent), `retirement/plan.py`
(`OFFSET_LOANS`, `offset_loans`), `retirement/paths.py`, `retirement/flows.py` (`OFFSET_ACCOUNTS`), `retirement/real.py`,
`ui/inputs.py` (`offset_inputs`, `extra_repayments`, `to_the_loans`, `loan_cards`), `ui/outcomes_page.py` (`loan_card`),
`ui/paths_page.py`, `ui/results.py`, `ui/people.py`, `ui/method_page.py`, `reporting/plan.py` and `reporting/ledger.py`, whose
picture of the daily balances now shows offset accounts. Methodology: [investment property](../methodology/investment-property.md).

`tests/test_offset_account.py` covers, for this loan: a rental loss smaller by the interest saved; extra tax of 39% of it where
losses reduce tax on salary; interest-only repayments, down to none when the loan is covered; the shares and the order of two
accounts; fixed contributions; moving in; the Age Pension's net rent; quiet days against full days and yearly flows that add up;
the plan file and its checks; a run that follows each loan, through a move as well; the picture of the daily balances; and the
Plan page. The couple's app test runs a plan with an account on each loan through every page.

**Unchanged results** (26 December 2026): for plans without an account on the investment loan, 84 ledgers of ten plans and 183
ledgers and summaries from the tests have the same fingerprints as before. Eleven couples with both loans, six of them with an
account on the home loan, give the same numbers exactly.

**In the browser** (26 December 2026): three invented couples whose partner owns the whole property ($820,000, let at $690 a week,
$480,000 owed), 16 paths each, from the inputs to every results page.

- Renting, with $40,000 in the account and 60% of savings, typed in by hand at 6%. One of them retires after 15 months and the
  account is spent first: it was empty about a year later. Interest saved on the median path was $11,775.
- The same couple at 6.1% with all savings going in, the account kept against the loan, and moving in on 15 January 2030. The
  account stayed in place through the retirement and the move and covered the loan from July 2037. Interest charged was $162,242
  and saved $102,642.
- Owning their home with $350,000 owed, an account on each loan and three interest-only years. Both cards, both accounts'
  transfers and the yearly figures appeared as intended.

The check found that the *Home loan* card went on showing the property loan's old share until the next click, and so did *Where
your pay goes* for one person. Both now follow at once.
