# ADR 0074: an offset account on the home loan

Date: 2026-12-26.

Status: accepted; implemented and tested. Extends [ADR 0052](0052-home-loan-in-the-ledger.md), which left offset accounts
beyond a redraw out. [ADR 0076](0076-offset-account-on-an-investment-loan.md) adds one to an investment property's loan.

## Context

**User request** (26 December 2026): "I want an option of putting extra cash into an offset account instead of super or
outside investments. Please also add this functionality."

An offset account is a bank account linked to a loan. Interest is charged on the loan less what the account holds, and the
money stays the borrower's to spend. ADR 0052 already lets a share of spare cash pay the loan down as extra repayments that
can be redrawn. That saves nearly the same interest, but it is not an offset account:

- the redraw pays spending, tax and the home's costs, not loan repayments or an investment property's costs;
- repaying the loan in full closes the redraw, so the money is out of reach just when the loan is covered;
- extra repayments turn cash into a smaller loan on an exempt home, while money in an account stays an asset, for the person
  and for the Age Pension;
- there was no way to enter money already in an offset account.

## Alternatives considered

For what the account is:

- **Rename the redraw.** Nothing new to maintain, but the four differences above stay.
- **Let all cash offset the loan.** Closest to people who use the account for everyday money. But cash above the buffer is
  invested, so a share of savings kept in the account needs a balance of its own anyway, and plans with a buffer would
  change. A $10,000 buffer would save about $600 a year at 6% instead of earning interest that is taxed.
- **An account of its own that takes a chosen share of spare cash** (chosen).
- **An account on an investment property's loan too.** The interest saved there is interest that could have been deducted.
  Deferred.

For the share, when bills are also paid from the account:

- **A share of each amount of spare cash.** With a small buffer, the month's spending comes out of the account and the same
  share of every payday is invested. Investments then take more than their share and the account can shrink.
- **A share of what is saved:** spare cash first puts back what bills took, then it is shared out (chosen).

For retirement:

- **Pay bills from it first**, as the redraw does. Investments are left alone for longer, and interest starts again.
- **Keep it against the loan**, so that bills are paid from investments and super.
- **Either, as the plan says** (chosen). They suit different people, and the choice shows clearly in the results.

For a couple, that choice could start when the second of them retires, as the spending strategies do. But a couple can live
partly on savings for years while one still works, and an account drained in those years is not being kept. It starts with the
first retirement.

## Decision

A plan's `[mortgage]` section gets three optional fields: `offset_balance` (in the account today), `offset_share` (0 to 1)
and `offset_in_retirement` (`spend`, the default, or `keep`). The account is in use when either of the first two is above
zero, and it needs a home loan. `offset_share + extra_share` cannot be more than 1.

In the ledger (`Mortgage.offset_balance`, `offset_share`, `keep_offset`), with loan `B` (accrued interest aside), rate `i`,
amount owed `W` (with accrued interest) and account `O`:

- **Interest** each calendar day is `max(B − O, 0) × i / 365`, on the previous close. The required repayment does not change,
  so more of it is principal.
- **Spare cash**, at each observation close after the day's bills:
  1. anything in the account above `W` goes back to cash;
  2. while someone works, spare cash first puts back what bills have taken from the account;
  3. `offset_share` of the rest goes in, until `O = W`; `extra_share` of it comes off the loan, while anything is owed that
     the account does not cover; what remains is invested.
- **Fixed contributions.** Until retirement the fixed amount is still invested. With any `offset_share` above zero, all the
  cash left above the buffer then goes into the account, and the account helps to pay a contribution that cash above the
  buffer does not cover. After retirement the shares apply to all spare cash.
- **Bills** are paid from cash, then the account, then the redraw, then investments and super. The account can pay any bill,
  a loan repayment included. With `keep`, from retirement (the first of a couple's) it comes last, with one exception: the
  part of a repayment that the smaller loan would free from the account anyway is paid from it, so that no investments are
  sold only to be bought again.
- **Wealth.** The account is an asset in total and spendable wealth and in *Outside super*. The daily frame gets two more
  columns, `offset_account` and `interest_saved`, only when there is an account.
- **Tax and Age Pension.** The interest saved is not income. The account is a financial asset for the means test, as cash is.

A couple's account is the household's, like its cash and its home loan.

The home loan inputs get *Use an offset account*, which starts with all spare cash going in. Results show the account in the
wealth charts, in the transfers between accounts and as a dashed line of what was added to it, and the Outcomes page gets a
card with the loan in two parts: covered by the account, and charged interest.

## Reasons and evidence

- **User requirement:** a third place for extra cash, beside super and outside investments. Salary sacrifice stays its own
  setting; the page says to lower it if the account should replace super too.
- **Tax (primary source, read as a search extract; the ATO's site refuses automated reading):** Taxation Ruling TR 93/6 on
  interest offset arrangements. In an acceptable arrangement the customer is not credited with interest, so there is no
  interest income to tax.
- **Assets test (secondary source, read on 26 December 2026):** SuperGuide, *How to maximise your Age Pension*, updated 20
  September 2026: cash in a mortgage offset account is an asset, and using it to pay down the loan on an exempt home can
  reduce assessed assets.
- **Deeming (research finding with a stated limit):** section 9(1) of the Social Security Act 1991 counts deposit money among
  financial investments, and the Department of Veterans' Affairs' glossary lists mortgage offset accounts as deposit money.
  Both were read as search extracts. The Social Security Guide was not read (its site refuses automated reading).
- **Engineering judgement:** a loan with an account is charged on the daily difference; the account is limited to what is
  owed, because more would save nothing; and paying from it before investments while working matches how such accounts are
  used, with pay going in and bills coming out.
- **Equivalence (tested):** with a market that returns nothing, the account raises net wealth by exactly the interest it
  saves.

## Consequences

- Money in the account earns the loan's rate, for certain and untaxed. Whether investing would have done better depends on
  the paths. Running the plan with the share at 0 uses the same market paths, so the two runs can be compared. Comparing such
  choices within one run remains option C of ADR 0052.
- With `spend`, interest usually starts again soon after retirement. With `keep`, investments are sold from early in
  retirement while the account waits.
- Runs are faster with an account, because spare cash buys fewer small parcels while the account fills: about 1.5 s of
  processor time a 50-year path instead of 1.8 s for one person, and 2.6 s instead of 3.4 s for a couple.
- A bill larger than cash, such as October's tax, shows as a dip in the account that later pay fills.
- Plans without an account give exactly the results they gave before.
- **Not modelled:** partial (less than 100%) offset, account fees or a higher rate for the feature, an account on an
  investment loan, the everyday cash and its buffer offsetting the loan, more in the account than is owed, and paying the
  loan out from the account on a chosen date.
- A plan file with the new fields cannot be read by an earlier version. The fields are optional, so older files read as
  before and the schema version stays 5.

## Implementation and validation

Code: `retirement/ledger.py` (`Mortgage`, `_Loan`, `pay_need` and the investing step), `retirement/plan.py`,
`retirement/paths.py`, `retirement/flows.py`, `retirement/real.py`, `ui/inputs.py` (`spare_cash`), `ui/outcomes_page.py`
(`loan_card`), `ui/charts.py`, `ui/paths_page.py`, `ui/people.py` and `reporting/plan.py`. Methodology:
[home loan](../methodology/home-loan.md).

`tests/test_offset_account.py` covers interest on the uncovered part only; the share of what is saved without any buffer; the
gain in wealth equal to the interest saved; the split with extra repayments; paying every kind of bill before a sale; the
release of what a smaller loan no longer needs; fixed contributions; both retirement choices; the Age Pension tests; a couple;
quiet days against full days; compared strategies; yearly flows; the plan file; a saved run; and the Plan page. The couple's
app test runs a plan with an account through every page.

**Unchanged results** (26 December 2026): for plans without an account, 84 ledgers of ten plans and 183 ledgers and summaries
from the tests have the same fingerprints as before, and five couples with a home loan (extra repayments, fixed
contributions, a wealth target and an investment property among them) give the same numbers exactly.

**In the browser** (26 December 2026): an invented person ($350,000 owed, 16 paths) and an invented couple ($600,000 owed,
$40,000 in the account, 60% and 10% shares, 16 paths) from the inputs to every results page. For the first, the account
covered the loan by June 2034 on the median path. Spending it first in retirement, interest charged was $102,859 and saved
$75,883; keeping it against the loan, $87,321 and $88,387. A second invented couple ($300,000 owed, one retiring in 2032 and
the other in 2039) who keep it: after the first retirement the account stayed against the loan, covered all of it from June
2033 on the median path, and went on covering it until it was repaid.
