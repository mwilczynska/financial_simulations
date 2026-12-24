# ADR 0071: a couple's tax and Age Pension

Date: 2026-12-24.

Status: accepted; implemented and tested. Rules for the ledger of [ADR 0070](0070-a-couple-in-one-ledger.md); extends
[ADR 0027](0027-age-pension-and-sapto.md), which covers a single person.

## Context

Australia taxes each person alone, so most of a couple's tax is two single assessments. A few rules look at both
people: the seniors and pensioners tax offset, the Medicare levy's low-income reduction, the Medicare levy surcharge
and the Age Pension. [PLAN.md](../../PLAN.md) asks for couple rules to be sourced and tested before a couple is modelled.

Scope: two Australian residents living together all year, with no dependants. That is the couple the
[ledger](0070-a-couple-in-one-ledger.md) follows.

## Alternatives considered

- **Approximate a couple by scaling the single rules** (halve the assets, double the rates). It misses the cases that
  matter to an early retiree: one person of Age Pension age with a younger partner, a high and a low income, and an
  offset one of them cannot use.
- **Leave the family Medicare rules and the offset transfer out**, as small. They are small for most plans, but they
  fall in the years the planner is used for: low taxable income after 67. Omitting them would overstate tax there.
- **Use the published dollar thresholds for the seniors offset**, frozen as the single offset's are. The thresholds
  depend on the year's tax rates, and the first rate falls to 14% in 2027-28, so a frozen threshold would be wrong
  from the second year of every plan.
- **Implement each rule from its Act or regulation**, and test it against published figures.

## Decision

The last. `assess_couple` works each person's year through to income tax before offsets with the single code, then adds
the joint rules. A pair of incomes that no joint rule touches gives exactly two single assessments; a test keeps it so.

**Seniors and pensioners offset** (1936 Act Regulations 2025, ss 9 to 12).

- Each person who reaches 67 by 30 June has a maximum offset of \$1,602.
- They are entitled to it while *half the couple's combined* rebate income is below the cut-out, \$44,663 in 2026-27.
- It falls by 12.5 cents for each dollar of their *own* rebate income over a threshold worked out from the offset and the
  year's tax rates: \$31,847 in 2026-27, \$32,822 from 2027-28.
- What one person cannot use, because their tax is smaller than the offset, passes to the other when both are entitled.
  The transferable amount falls by 15 cents for each dollar of the giver's taxable income over \$6,000, and the
  receiver's threshold is worked out again on the larger offset.

**Medicare levy** (Medicare Levy Act 1986, ss 7 and 8). No levy while combined taxable income is at or below \$47,238, or
\$61,623 for a person entitled to the seniors offset. Above it each person's levy falls by 2% of that threshold less 8% of
the excess. The reduction is shared by taxable income when both would pay, and what one cannot use goes to the other.

**Medicare levy surcharge** (s 8D). The tier comes from the two incomes together, against twice the single thresholds. A
person whose own income is at or below the low-income threshold pays none. The Act counts a spouse as a dependant, so
both need hospital cover for either to be free of the surcharge; the plan therefore has one hospital cover box for the
two. Tax withheld from pay ignores the surcharge, because an employer does not know the household's income.

**Age Pension.** One test each fortnight on combined assets and income, with the couple's limits. Each person who has
turned 67 is paid the partnered maximum (\$933.00) less half of the couple's reduction.

- **A partner under 67.** Their wages, investments and any super pension count. Super they have not started drawing does
  not. The older person is still paid the partnered rate, not the single one.
- **Dates.** The fortnightly run starts from the older person's 67th birthday. The younger joins on the first payday
  after their own, paid for the days since it.
- **Work Bonus.** Each person of Age Pension age has their own. A younger partner's wages count in full.
- **Tax.** The taxable part (basic rate and basic supplement) goes on each person's own return.

**Everything else is per person:** the tax scale, the low income offset, capital gains and the minimum tax on them, loss
carry-forwards, Division 293, the super caps, the transfer balance cap and Division 296. Interest on the shared cash and
joint investment income are split equally.

**Later years** follow the single rules' treatments ([au-projection.md](../rules/au-projection.md)).

## Reasons and evidence

- **Source facts.** The Medicare Levy Act (compilation of 1 July 2026) and the Regulations (F2025L01060) were read
  directly on legislation.gov.au on 24 December 2026.
- **Secondary sources.** The Services Australia, DSS, DVA and ATO pages refused automated reading that day. The couple's
  Age Pension rates and limits come from SuperGuide and Colonial First State pages dated July to November 2026, and the
  taxable supplement from a search excerpt of a DVA page. They are marked as secondary in the
  [register](../rules/au-2026-27.md#couples) and in the rule file.
- **Arithmetic checks.** The rates and tapers reproduce the published cut-offs: \$1,121,000 and \$1,388,000 of assets, and
  \$4,128.00 a fortnight of income. The Regulations' formula reproduces the published \$31,847 and \$44,663.
- **Engineering judgement.** Living together for the whole of every year, equal shares of joint income, one hospital
  cover box, and splitting the younger person's first Age Pension payment by days.

## Consequences

- The two people's tax is linked. One person's sale of investments can remove the other's seniors offset.
- The family Medicare threshold is the 2025-26 amount, frozen, because Parliament sets it each year.
- **The single plan's seniors offset is slightly out of date.** Its thresholds are last year's published ones, \$34,919 and
  \$52,759. The formula gives \$36,034 and \$53,874 for 2026-27 and \$37,137 from 2027-28. A single person in that range is
  assessed up to about \$139 a year too much in 2026-27. It was left as it is so that single plans keep their results; it
  is a separate decision for the user.
- Not modelled: couples separated by illness or in aged care (paid the single rate), Rent Assistance, dependants,
  transitional Age Pension rates, and spouse super contributions.

## Implementation and validation

- **Code:** `rules/au/tax.py` (`assess_couple`, `couple_seniors_offsets`, `seniors_threshold`, `family_medicare_levies`,
  `family_surcharges`), `rules/au/age_pension.py` (`couple_rate`), `rules/au/projection.py`, `rules/au/fy2026_27.toml`,
  and the Age Pension run in `retirement/ledger.py`.
- **Methodology:** [couples.md](../methodology/couples.md) and [age-pension.md](../methodology/age-pension.md).
- **Tests** (`tests/test_couple.py`): the published rates and cut-offs; offset entitlement, taper and transfer; the levy at
  and between its thresholds and its sharing; the surcharge tiers, the low-income exemption and cover; two high incomes
  taxed as two singles; and a ledger with one partner under 67 who then turns 67.
