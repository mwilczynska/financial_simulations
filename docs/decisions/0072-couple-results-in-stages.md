# ADR 0072: a couple's results: the household in stages, then each person

Date: 2026-12-24.

Status: accepted; implemented and tested. The user chose the layout on 24 December 2026 (below). Results come from the
ledger of [ADR 0070](0070-a-couple-in-one-ledger.md); the colours extend
[ADR 0047](0047-app-layout-and-one-visual-system.md). [ADR 0075](0075-every-split-of-a-couples-wealth.md) adds a view of every
person's every account to the two below. On 27 December 2026 the user asked to choose whose figures the boxes on the Paths page
show; they are now the couple's or either person's.

## Context

Two people can retire many years apart, and the results pages were written around one retirement date and one age. The
user asked for the presentation to be thought through, naming the case in which one person retires much earlier than
the other.

**The user's choice**, from four layouts: *the household, in stages*. The household's outcome comes first, then a strip
of life stages with dates, spending, pay, wealth and where money first ran short, and a tab that puts each person's super,
tax and Age Pension side by side.

What one retirement date hid:

- a shortfall while one person still works is a different problem from one at 90;
- household spending can change twice;
- "your age" has two answers, and "super is accessible" two dates;
- the person who runs short of reachable money may not be the person who holds it.

## Alternatives considered

- **Two results side by side, one for each person.** Spending, shortfalls and the Age Pension test are the household's, so
  most figures would have to be split by a rule that means nothing.
- **The single layout with household totals only.** It answers whether the money lasts, and not when or why it does not.
- **Every account of every person in one stacked chart.** Up to nine bands: cash, three outside portfolios, two
  accumulation balances, two pensions and the property. Eight owner-and-account colours could not be told apart in the
  colour check used for ADR 0047.
- **A bar for the stages, separate from the timeline.** The first version. It repeated the timeline's dates on a second,
  slightly different scale, and its labels were cut off in short stages.

## Decision

**Stages.** Each path is cut at the household's two retirement dates: *Both working* (or *One working*), *One retired*
and *Both retired*. A stage a path does not have is left out of it. `couples.stage_rows` gives each path's stages and
`couples.stage_summary` the median across paths, with the share of paths whose money *first* ran short in each stage, so
that the shares add up to the share of paths that ever ran short.

- *Amounts a year.* Spending is monthly and pay fortnightly, so a year of them is twelve months' or 26 paydays' worth of
  the stage's own payments. Dividing by the stage's length instead makes a level \$105,000 show as \$109,000 in a stage of
  fourteen and a half months.
- *Names.* When the same person retires first on every path the middle stage says so: *Alex retired, Sam working*.
- *Wealth targets.* Dates are the paths' medians, marked *about*, and the length *typically*: it is its own median and need
  not equal the gap between the two dates.

**The stages card** (Outcomes, under the headline). One timeline with three rows on one axis: each person's life
(working; not working and too young for super; able to reach super; Age Pension age) with their age as each part starts,
then the household's stages. Below it is a column of figures for each stage in the same colour. The Plan page draws the same
timeline from the ages entered, so the effect of an age shows before a run.

***Each of you*** (a tab on Outcomes). A table with a column for each person: retirement age, super at retirement and at the
end, withdrawals from super, outside investments, pay, tax, Division 296 and Age Pension. Under it, *Who holds what*: the
median balances by owner.

**Accounts or people, one at a time.** On the Paths page the wealth panel switches between *By account* (the household's cash,
outside investments, super and pensions, as for one person) and *By person* (shared cash, each person's money and joint
investments). Four bands each.

**The boxes on the Paths page** (added 27 December 2026) are the couple's, or with *Figures for* either person's: when they
retire, their super and outside investments then and at the end, withdrawals from super, Age Pension and tax.

**Everything else is the household's**, with the words changed where one age or date was meant:

- charts mark each person's retirement, super and pension by name;
- hover boxes give both ages;
- take-home salary is two flows, so that the first retirement shows in the money charts;
- *ran short before super was accessible* becomes *before you could both reach super*;
- the Age Pension's full rate is a couple's, or one person's until the younger turns 67;
- yearly tax tables, transfers between accounts and the event log show one person at a time, or say whose each row is;
- a wealth target each gives a *When Alex retires* card with a switch between the two.

**Files.** Results name people by place (`you`, `partner`, `joint`), as `Super at end: partner`. The app and the pictures put
the names in. A run writes `retirement_stages.csv` and `retirement_stages.png`; a saved run keeps `retirement_stages.parquet`.

**Colours.** Outside portfolios are blues and super purples, as before. The two salaries are a dark and a light blue. Owners
have their own four colours. Stage colours are the pay blues and grey: two people paid, one paid, none.

## Reasons and evidence

- **User requirement:** the layout, and the three spending amounts the stages follow.
- **Finding from using the app:** a first run showed one person's median investments larger than the household's whole
  wealth. Each person's own columns were not converted to today's dollars. They now are, and a test compares every column
  of a couple's ledger with the household's in today's dollars.
- **Engineering judgement:** the measures in each stage, the use of medians, and leaving tax out of the stage plot (on
  paths that grew rich, tax on gains is many times spending and flattened the rest).

## Consequences

- Each figure on the stages card is its own median, so a column need not describe one path. The card's note says so.
- Someone still working at 67 is shown as working; the Age Pension phase begins when they stop.
- Pages for one person are unchanged, except that the *Pension starts* marker is no longer drawn before the date super can
  be reached. The ledger already started the pension on that date
  ([ADR 0032](0032-defer-early-pension-to-super-access.md)).

## Implementation and validation

- **Code:** `retirement/couples.py`, `retirement/paths.py`, `retirement/flows.py`, `reporting/plan.py`, `ui/people.py`,
  `ui/outcomes_page.py`, `ui/paths_page.py`, `ui/more_pages.py`, `ui/results.py`, `ui/charts.py`.
- **Methodology:** [couples.md](../methodology/couples.md#results).
- **Tests** (`tests/test_couple_plan.py`): stages cover every day of a path with the entered pay and spending; each
  person's figures and month-end balances add up to the household's; markers and life events; two targets; a saved run; and
  one app run through every page and back to one person.
