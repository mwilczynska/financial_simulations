# Home loan

Decision records: [ADR 0052](../decisions/0052-home-loan-in-the-ledger.md) (the loan) and
[ADR 0074](../decisions/0074-offset-account-on-the-home-loan.md) (its offset account). Code: `Mortgage` and `run_ledger` in
`retirement/ledger.py`; the `[mortgage]` plan section in `retirement/plan.py`.

## Purpose and scope

This models a principal-and-interest loan on the home the person lives in, still owed at the start of a plan. It
has four parts:

- required repayments that come before spending and saving;
- a choice of how much spare money goes into an offset account linked to the loan instead of being invested;
- a choice of how much spare money pays the loan down instead of being invested;
- the loan's effect on net wealth.

One borrower, one loan, and one fixed rate for the whole run.

## Inputs and provenance

| Field | Meaning | Default |
| --- | --- | --- |
| `mortgage.balance` | Amount owed on the start date, AUD. 0 means no loan | 0 |
| `mortgage.interest_rate` | Annual rate, fixed for the run (an assumption, not a lender's quote) | 6% |
| `mortgage.years` | Years left on the loan; sets the required repayment | 25 |
| `mortgage.extra_share` | Share of money that would be invested outside super that pays the loan down instead, 0 to 1 | 0 |
| `mortgage.offset_balance` | Already in an offset account linked to the loan on the start date, AUD | 0 |
| `mortgage.offset_share` | Share of money that would be invested outside super that goes into the offset account instead, 0 to 1; with `extra_share` no more than 1 | 0 |
| `mortgage.offset_in_retirement` | From retirement, the first of a couple's: `spend` goes on paying bills from the account before investments are sold; `keep` leaves it against the loan, to pay only when nothing else can | `spend` |

All values are user inputs. A loan needs `person.homeowner = true`. `spending.annual` should exclude repayments. The offset
account is in use when either of its first two fields is above 0. Its opening money should be left out of `outside.cash`.

## Equations and conventions

The required fortnightly repayment, for balance `B`, rate `i`, `r = i / 26` and `n = round(years × 26)`:

```
P = B r / (1 − (1 + r)^−n)        (P = B / n when i = 0)
```

`P` is fixed in nominal dollars. It is due every 14 days, from the first payday on or after the start, or from the
start when there is no salary.

On each calendar day, before anything else:

```
accrued += max(balance − offset, 0) × i / 365        (offset: the account's balance at the previous close, 0 without one)
saved    = min(balance, offset) × i / 365             (the daily `interest_saved` column)
```

On a month's last day, `balance += accrued` and `accrued = 0`. A repayment reduces `accrued` first, then `balance`.
The amount owed is `balance + accrued`. It is the daily `mortgage` column, in nominal dollars, deflated like other
balances in today's-dollar views.

Net wealth:

```
total = cash + offset + outside investments + accumulation + pension − owed
```

The **largest fall in wealth** is not measured on this total. A plan whose loan exceeds its savings starts with
`total` below zero, and a fall from a peak near zero is not a percentage of anything. It is measured on wealth
before loans, `A = total + owed` (plus any investment loan owed):

```
largest fall = min over days d of  A[d] / max(A[s] for s <= d) − 1
```

Days before the first positive high are skipped. Without a loan `A` is `total`
([ADR 0060](../decisions/0060-largest-fall-in-wealth-before-loans.md)).

## Algorithm

Each day in the ledger (see the event order in [retirement-ledger.md](retirement-ledger.md)):

1. **Interest** accrues, as above, on what the offset account did not cover at the previous close.
2. **Repayment due.** On a repayment day while anything is owed, `P` is added to the amount due.
3. **Required repayment.** On the first observation day on or after it falls due, the amount due, capped at what is
   owed, is paid before spending. It goes through the needs waterfall: cash, offset accounts, outside sales, then
   accessible super. It is never paid from the redraw. An unpaid part is recorded as a `shortfall` (event purpose `mortgage`) and stays
   on the loan. The next repayment is the normal amount, with no catch-up.
4. **Spending and tax** are paid as before, with two more sources after cash. The **offset account** comes first. **Redraw**
   is the extra repayments not yet drawn back: it comes next, before outside investments are sold, and what is drawn is
   added to the loan. From retirement with `offset_in_retirement = "keep"` the account comes last instead (below).
5. **Spare cash.** At the observation close the ledger works out the amount it would invest, and shares it out:
   `offset_share` into the offset account and `extra_share` off the loan, as set out in the next two sections. The rest is
   invested.
6. **Month end** charges the accrued interest to the balance.
7. **Reconciliation.** Assets reconcile as before, less principal repaid net of redraws. The loan reconciles
   separately (`owed = opening owed + interest − repaid`). Both checks use the existing tolerance.

Repaying the loan in full closes it and its redraw.

### The offset account

ADR 0074. With `O` in the account and `W` owed (balance and accrued interest), at each observation close after the day's
bills, for an amount `A` of spare cash:

```
O > W:      O − W goes back to cash, and is part of A          (it saves no interest)
returned  = min(A, taken, W − O)                               (while someone works; `taken` is what bills took and
                                                                spare cash has not yet put back)
deposit   = returned + min((A − returned) × offset_share, W − O − returned)
extra     = min((A − returned) × extra_share, W − O − deposit)
invested  = A − deposit − extra
```

- **A share of what is saved.** Bills come out of the account whenever cash runs out, for example the month's spending when
  the buffer is smaller. Putting that back first makes `offset_share` a share of the year's savings, whatever the buffer.
- **As much as is owed, and no more.** Once `O = W` no interest is charged and everything is invested. Each required
  repayment is then all principal, so the account frees the same amount, which is invested.
- **Fixed contributions** (`outside.saving = "fixed"`). Until retirement the fixed amount is invested as before, and with any
  `offset_share` above 0 all cash then left above the buffer goes in. On a payday when cash above the buffer does not cover
  the contribution, the account pays the difference, after setting aside what the buffer is short of.
- **In retirement** nothing is put back first: `offset_share` of all spare cash goes in. With `spend` the account pays bills
  as soon as cash runs out. With `keep` it pays only when investments and accessible super are used up, except that a
  repayment is paid from it as far as the smaller loan would free that money anyway. For a couple `keep` starts when the
  first of them retires, because the household may then live partly on savings although the other still works.

### Extra repayments

While anything is owed that no offset account covers, `extra_share` of spare cash pays the loan down and joins the redraw.
After the loan is repaid, everything is invested again.

## Tax and Age Pension

- Interest on a loan for the home you live in is a private expense, so the loan has no income tax effect.
- The offset account earns no interest, and the interest it saves is not income (ATO ruling TR 93/6 on interest offset
  arrangements).
- **Age Pension.** The home is exempt, and the loan does not reduce assessable assets: the means test uses assets,
  not net wealth. This rests on how section 1121 of the Social Security Act 1991 treats a charge on an exempt asset.
  The Social Security Guide wording was not checked (see ADR 0052).
- **The offset account** is an assessable asset and is deemed to earn income, as cash is. Paying the same money off the loan
  would take it out of the assets test. ADR 0074 has the sources and what was not checked.

## Reporting

- **Money in and out.** "Mortgage interest" is an outflow: it lowers net wealth. Principal repaid moves money from
  assets to the loan, so net wealth does not change.
- **Account flows.** A "Mortgage" account shows "Interest charged" and "Repaid, net of redraws". An "Offset account" shows
  "Spare cash put in", "Used to pay bills" and "Taken out to invest".
- **Charts.** Balance charts draw the amount owed below zero, only on paths that owe something, and the offset account next to
  cash. The Outcomes bands offer "Mortgage owed" and "Offset account" when they exist. In the charts of money in and out a
  dashed line shows what was added to the account less what bills took out.
- **The loan card** (Outcomes, Wealth tab, with an offset account): what is owed, split into the part the account covers and
  the part interest is charged on, with the median date the account first covers the loan, the median date the loan is
  repaid, interest charged and interest saved, and the same figures by year.
- **Path outcomes.** They add `Mortgage interest`, `Mortgage owed at end` and `Mortgage paid off` (the first day
  nothing is owed). The yearly rows add `Mortgage interest`. With an offset account the outcomes also have `Mortgage fully
  offset` (the first day the account holds what is owed, to the dollar, or the loan is repaid), `Interest saved by offset` and
  `Offset account at end`, and the yearly rows `Interest saved by offset` and `Added to offset account`.
- **Withdrawal rate.** It includes mortgage interest as a draw on wealth. It does not include principal.
- **You tab.** The *Home loan* card shows the required repayment. *Where your pay goes* deducts it, and the extra
  repayments, from the first-year estimate.

## Home value and running costs

ADR 0055. Optional: `[home]` `value` (0 means not modelled), `running_costs` (1% of value a year, an assumption) and
`growth` (4% a year, an assumption).

With a value:

- **Running costs:** on the first of each month `running_costs × value / 12` falls due. It is paid on an observation
  day before spending, through the needs waterfall, and may use the redraw. Spending rules never cut it.
- **Value:** it grows by `(1 + growth)^(1/12)` on each month's last day (daily `home_value` column).
- **Wealth:** the home is in neither `total` nor `spendable` wealth. It is shown as the optional *Home value* band.
- **Age Pension:** the home stays exempt.
- **Tax:** none; the costs are private.

`spending.annual` should then exclude rates, insurance and repairs.

## Rent paid

ADR 0055. A person who does not own the home they live in can enter `person.weekly_rent`. Each month
`weekly_rent × 52 / 12`, rising with CPI each 1 July, is paid before spending, and spending rules never cut it.
`spending.annual` should then exclude it. It stops when the person moves into their investment property
([investment-property.md](investment-property.md)). Rent Assistance is not modelled.

## Examples

**Annuity.** $500,000 at 6% over 25 years: `r = 0.06 / 26`, `n = 650`, so `P = $1,485.99` a fortnight
($38,635.70 a year).

**Paying down or investing** (13 November 2026; one year from 1 July 2026; zero market return; salary $150,000;
spending $40,000; no cash buffer; $90,000 owed at 6% over 25 years):

| `extra_share` | Owed at 30 June | Interest | Net wealth at 30 June |
| --- | --- | --- | --- |
| 0 | $88,386.16 | $5,340.58 | $33,292.75 |
| 0.5 | $52,382.85 | $4,193.39 | $34,439.94 |
| 1 | $0 | $2,076.47 | $36,556.86 |

With no market return, each row's gain in net wealth over the first equals its interest saved, to the cent:

- 0.5: $1,147.19 more wealth, $1,147.19 less interest;
- 1: $3,264.11 more wealth, $3,264.11 less interest.

With a positive return, paying down gives up the after-tax return the money would have earned. Running the plan at
different `extra_share` values compares the two.

**An offset account instead** (26 December 2026; the same year and person):

| `offset_share` | Owed at 30 June | In the account | Invested | Interest | Net wealth at 30 June |
| --- | --- | --- | --- | --- | --- |
| 0 | $88,386.16 | – | $106,378.91 | $5,340.58 | $33,292.75 |
| 0.5 | $86,707.23 | $53,189.45 | $53,189.45 | $3,661.66 | $34,971.68 |
| 1 | $85,124.79 | $85,124.79 | $21,254.12 | $2,079.21 | $36,554.12 |

- Each gain in net wealth over the first row equals the interest saved, to the cent: $1,678.93 and $3,261.37.
- At 1 the result is within $3 of paying the loan off (above), but $85,124.79 is still at hand.
- At 0.5 the account and the investments hold the same amount, although there is no cash buffer and every month's spending
  comes out of the account. Extra repayments at 0.5 are not evened out in this way: their redraws leave less off the loan
  ($36,003 more repaid by 30 June than with 0, against $53,189 in the account here).
- The `interest_saved` column adds up to $1,646.24 and $3,195.12, a little less than the interest saved over the year: it
  counts each day's saving on that day's balances, not the further interest saved because the loan is also smaller.

## Validation

`tests/test_mortgage.py`:

- the annuity, including a zero rate;
- equal zero-rate instalments;
- net wealth equals assets less the loan;
- one day's interest, and the annuity clearing the loan within a few dollars;
- the extra-repayment share, with investing resuming after the loan is repaid;
- the redraw: no added shortfall, and interest saved equal to the gain in net wealth;
- a missed repayment as a shortfall, with the balance growing;
- yearly flows reconciling with net wealth, and the loan account;
- Age Pension assets not reduced by the loan;
- plan validation, the TOML round trip and the ledger inputs.

`tests/test_offset_account.py` covers the offset account; ADR 0074 lists what it checks.

## Limitations

- **Interest rate.** One fixed rate for the whole run: no rate changes, no link to market paths and no fees.
- **Compounding.** Daily accrual charged monthly does not exactly match the fortnightly annuity, so the final
  instalment is a few dollars smaller or larger. The `years` input only sets `P`.
- **Redraw.** It pays only spending, tax and the home's costs. There is no interest-only period, refinancing or repayment
  holiday.
- **Offset account.** It offsets the loan in full and has no fees or minimum. Everyday cash and the cash buffer stay outside
  it and earn the cash interest rate. It never holds more than is owed. An investment property's loan can have an account of its
  own ([investment-property.md](investment-property.md#the-loans-offset-account)).
- **A couple's loan** is the household's: it is paid from shared cash and belongs to neither person's own figures
  ([couples](couples.md)).
- **Not modelled:** paying the loan off from super at retirement; a sale or downsizing; debt recycling or deductible
  investment debt.
- **Comparing settings.** `extra_share` and offset settings are compared only by running the plan more than once; every run
  uses the same market paths while the market settings stay the same. Option C in ADR 0052 would compare them in one run.

## References

- Social Security Act 1991 (Cth), s 1121 (effect of a charge or encumbrance on the value of assets).
- Department of Social Services, *Social Security Guide*, 4.6.3 (assessing the principal home). Not re-read for this
  record; see ADR 0052.
- Australian Taxation Office, Taxation Ruling [TR 93/6](https://ato.gov.au/law/view/pdf/pbr/tr1993-006.pdf), interest offset
  arrangements. Read as a search extract.
- SuperGuide, [How to maximise your Age Pension](https://www.superguide.com.au/in-retirement/maximising-your-age-pension),
  updated 20 September 2026 (offset accounts in the assets test).
- Department of Veterans' Affairs, CLIK glossary, [Deposit money](https://clik.dva.gov.au/glossary/deposit-money) (mortgage
  offset accounts are deposit money, which the Social Security Act 1991, s 9(1), counts as a financial investment). Read as a
  search extract.

Revision history: 2026-11-13, first implementation; home value, running costs and rent paid (ADR 0055). 2026-12-26, the
offset account (ADR 0074).
