"""The Outcomes page: how the paths fared, with ruin, Age Pension reliance and retirement spending up front."""

from datetime import date

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from financial_simulations.reporting.palette import (BLUE, INK, MAGENTA, MORTGAGE_COLOUR, OFFSET_COVERED,
                                                     RETIREMENT_COLOURS, SURFACE, TIER_COLOURS, YELLOW)
from financial_simulations.retirement.paths import OFFSET, OPTIONAL_SERIES, PROPERTY_OFFSET
from financial_simulations.retirement.outcomes import (BAND_NAMES, FULL_RATE_SHARE, TIERS, band_width,
                                                       ending_percentiles, group_spending, retired_by_age,
                                                       retirement_bands, retirement_kinds, tier_shares)
from financial_simulations.retirement.plan import is_couple, offset_loans
from financial_simulations.retirement.strategy_results import STRATEGY_NAMES
from financial_simulations.rules.au.superannuation import age_on
from financial_simulations.ui import charts, people
from financial_simulations.ui.results import derived, header, kept_tabs, strategy_text
from financial_simulations.ui.state import (affected, compact, fit, key, money_column, percent_column,
                                            percentile_table, plural, result_key, share, sticky, sticky_choice)
from financial_simulations.ui.theme import (MEDIUM, card, chart_title, draw_once, draw_specification, drawable, explain,
                                             legend, once, tier_headline)


SHORT_HORIZON_AGE = 90  # ledger horizons ending before this age get a warning that ruin can come later
TIER_NOTES = {TIERS[0]: "Paid for everything and never drew the Age Pension.",
              TIERS[1]: "Never ran out, but wealth fell far enough to draw some Age Pension.",
              TIERS[2]: "Never ran out, but fell to the full Age Pension: close to ruin.",
              TIERS[3]: "Could not pay all spending or tax at some point."}
TABS = ("Wealth", "Risk over time", "Spending", "Age Pension", "Money in and out", "Tables")
EACH = "Each of you"  # a couple's extra tab, before the tables


def page(run):
    run = header(run, "Outcomes", None)
    d = derived(run)
    outcomes = d.outcomes
    notes = run_notes(run, d)
    st.caption(f"{plural(len(outcomes), 'market path')} through the daily tax ledger, {d.start:%d %B %Y} to "
               f"{d.end:%d %B %Y} ({d.ages_at_end()}). All amounts are in today's dollars."
               + (f" Portfolio: {run.portfolio}." if len(run.variants or {}) > 1 else "")
               + (f" Strategy: {STRATEGY_NAMES[run.rule]}." if len(run.strategies or {}) > 1 else "")
               + (f" {plural(len(notes), 'note')} on this run {'is' if len(notes) == 1 else 'are'} at the foot of the "
                  "page." if notes else ""))
    headline(run, d)
    bodies = dict(zip(TABS, (wealth_tab, risk_tab, spending_tab, age_pension_tab, flows_tab, tables_tab)))
    if d.couple:
        tables = bodies.pop("Tables")
        bodies.update({EACH: lambda run: people.each_of_you_tab(run, d), "Tables": tables})
    tabs, bodies = kept_tabs(result_key(run, "outcome_tabs"), list(bodies)), bodies.values()
    for tab, body in zip(tabs, bodies):
        if tab.open:
            with tab:
                body(run)
    if notes:
        with card("notes"):
            st.subheader("Notes on this run")
            for note in notes:
                st.warning(note)


def run_notes(run, d):
    """What to bear in mind about this run's results: the run's own notes, paths left out and a short horizon.

    They are drawn at the foot of the page, not above the results.
    """
    notes = list(run.notes)
    paths = run.retirement_paths
    unsupported = int((paths["Status"] == "unsupported").sum())
    if unsupported:
        reasons = paths.loc[paths["Status"] == "unsupported", "Reason"].value_counts()
        notes.append(f"{plural(unsupported, 'path')} reached a rule this model does not support and are left out, so "
                     "the shares on this page are conditional on the others: "
                     + "; ".join(f"{count} × {reason}" for reason, count in reasons.items()))
    if d.end_age < SHORT_HORIZON_AGE:
        notes.append(("The simulation stops at" if not d.couple else "The simulation stops when")
                     + f" {d.ages_at_end()}, so the outcome shares cover only the years to "
                     f"{d.end.year}: money can still run out later"
                     + (", and the Age Pension (from 67) is not reached" if d.pension_from > d.end else "")
                     + f". Raise *Years to simulate* (Plan, Assumptions) to run to age {SHORT_HORIZON_AGE} or beyond"
                     + (" for the younger of you." if d.couple else "."))
    return notes


def headline(run, d):
    outcomes, plan = d.outcomes, run.plan
    shares = tier_shares(outcomes)
    counts = {tier: int((outcomes["Outcome"] == tier).sum()) for tier in TIERS}
    with card("headline"):
        chart_title("Will the money last?",
                    f"Every path, by the worst it reached before {d.end:%B %Y} ({d.ages_at_end()}).")
        tier_headline(shares, counts, TIER_NOTES)
    spending = outcomes["Average retired-year spending"].dropna()
    a, b, c, e = st.columns(4)
    a.metric("Average spending per retired year", compact(float(spending.median())) if len(spending) else "–",
             help="Each path's spending actually paid, averaged over its full retired financial years"
                  + (" (once you have both retired)" if d.couple else "") + "; this is the median path. " + (f"One path in ten averaged less than {compact(float(spending.quantile(0.1)))}." if len(spending)
                              else "Retirement starts after the horizon."))
    # Runs saved before spendable wealth existed have only total wealth, which then had no property in it.
    spendable = outcomes.get("Spendable wealth at retirement", outcomes["Wealth at retirement"])
    b.metric("Median spendable wealth at retirement", compact(spendable.median()),
             help=("On the day the second of you retires" if d.couple else "On your retirement date")
                  + ": cash and any offset account, outside investments and super, less any home loan. An investment "
                  "property's equity is left out, because it is never sold; median total wealth including it was "
                  f"{compact(outcomes['Wealth at retirement'].median())}.")
    c.metric("Median ending wealth", compact(outcomes["Ending wealth after tax owed"].median()),
             help=f"At the horizon, less tax already incurred but not yet paid. Before that tax the median is "
                  f"{compact(outcomes['Ending wealth'].median())}.")
    e.metric("Bad case: ending wealth", compact(float(outcomes["Ending wealth after tax owed"].quantile(0.05))),
             help="The 5th percentile: one path in twenty ended lower than this.")
    if d.couple:
        people.stages_card(run, d)
    if d.retirements:
        retirement_card(run, d.retirements)
    with st.expander(f"Your plan in brief: {STRATEGY_NAMES[run.rule]} spending", icon=":material/description:"):
        st.markdown(strategy_text(plan))


def retirement_chart(summary):
    frame = retired_by_age(summary["ages"])
    low = min(float(frame["Age"].iloc[0]), summary["latest"] - 1.0) - 0.25
    frame = pd.concat([pd.DataFrame({"Age": [low], "Share retired": [0.0]}), frame], ignore_index=True)
    chart = alt.Chart(frame).mark_line(interpolate="step-after", color=BLUE, strokeWidth=2).encode(
        x=alt.X("Age:Q", scale=alt.Scale(domain=[low, summary["latest"] + 0.25], nice=False), title="Age"),
        y=alt.Y("Share retired:Q", axis=alt.Axis(format=".0%"), scale=alt.Scale(domain=[0, 1]),
                title="Share of paths retired by this age"),
        tooltip=[alt.Tooltip("Age:Q", format=".1f"), alt.Tooltip("Share retired:Q", format=".0%")])
    return chart.properties(height=MEDIUM - 80)


def age_band_text(row, kinds):
    """A band's ages for its hover box: the one age of a path that retired on a birthday, else the band."""
    if row["How"] == kinds[-1]:
        return f"{row['From']:g}"
    if len(kinds) == 3 and row["How"] == kinds[0]:
        return f"{row['From']:g} (on the birthday)"
    return f"{row['From']:g} to under {row['To']:g}"


def retirement_distribution_chart(summary):
    """The share of paths retiring in each band of age, stacked by how they retired (ADR 0069)."""
    width = band_width(summary["ages"])
    kinds = retirement_kinds(summary)
    frame = retirement_bands(summary, width)
    frame["Ages"] = frame.apply(age_band_text, axis=1, kinds=kinds)
    # Stacked here: with a range of ages for x, Vega-Lite takes the bars as horizontal and would not stack them.
    frame["Top"] = frame.groupby("From")["Share"].cumsum()  # rows are in drawing order within each band
    frame["Bottom"] = frame["Top"] - frame["Share"]
    frame["Band"] = frame.groupby("From")["Share"].transform("sum")
    colours, present = dict(zip(kinds, RETIREMENT_COLOURS[-len(kinds):])), set(frame["How"])  # a key only for those drawn
    chart = alt.Chart(frame).mark_bar(stroke=SURFACE, strokeWidth=1).encode(
        x=alt.X("From:Q", scale=alt.Scale(domain=[float(frame["From"].min()), summary["latest"] + width], nice=False),
                title="Age at retirement"),
        x2="To:Q",
        y=alt.Y("Top:Q", axis=alt.Axis(format=".0%"), title=f"Share retiring in each {BAND_NAMES[width]} of age"),
        y2="Bottom:Q",
        color=alt.Color("How:N", scale=alt.Scale(domain=[k for k in kinds if k in present],
                                                 range=[c for k, c in colours.items() if k in present]),
                        legend=alt.Legend(title=None, orient="top")),
        tooltip=[alt.Tooltip("Ages:N", title="Age"), alt.Tooltip("How:N", title="Retired"), alt.Tooltip("Paths:Q"),
                 alt.Tooltip("Share:Q", title="Share of paths", format=".1%"),
                 alt.Tooltip("Band:Q", title="All paths in this band", format=".1%")])
    return chart.properties(height=MEDIUM - 80)


RETIREMENT_VIEWS = ("Cumulative", "Distribution")


@st.fragment
def retirement_card(run, summaries):
    """When the paths retired, for a plan with a wealth target (ADR 0063): the share retired by each age, or the
    share retiring in each band of age (ADR 0069). A couple's card shows one person with a target at a time. A
    fragment, so switching the view redraws only this card."""
    couple = is_couple(run.plan)
    with card("retirement_age"):
        name = next(iter(summaries))
        if len(summaries) > 1:
            name = st.segmented_control("Whose retirement", list(summaries), required=True, label_visibility="collapsed",
                                        key=sticky_choice("retirement_person", list(summaries)))
        summary = summaries[name]
        measure = ("the household's " if couple else "") + ("total" if summary["measure"] == "total" else "spendable") + " wealth"
        earliest, latest = summary["earliest"], summary["latest"]
        left, right = st.columns([4, 1.5], vertical_alignment="center")
        with left:
            chart_title("When you retire" if not couple or name == "You" else f"When {name} retires",
                        f"The day after {measure} first reaches "
                        f"{compact(summary['target'])} in today's dollars, "
                        + (f"not before age {earliest} and " if earliest else "")
                        + f"no later than age {latest}. Each path has its own date.")
        with right:
            view = st.segmented_control("View", RETIREMENT_VIEWS, required=True, label_visibility="collapsed",
                                        key=sticky_choice("retirement_view", RETIREMENT_VIEWS))
        a, b, c, e = st.columns(4)
        a.metric("Median retirement age", f"{summary['median']:.1f}")
        b.metric("One path in ten retired by", f"{summary['P10']:.1f}")
        c.metric("One path in ten retired after", f"{summary['P90']:.1f}")
        e.metric("Reached the target early", f"{summary['reached']:.0%}",
                 help=f"The share of paths whose wealth reached the target before age {latest}. The others "
                      f"retired at {latest} without reaching it.")
        if view == RETIREMENT_VIEWS[1]:
            draw_once(("retirement_bands", id(run), name), lambda: retirement_distribution_chart(summary))
        else:
            draw_once(("retirement_ages", id(run), name), lambda: retirement_chart(summary))
        explain("**Cumulative** is the share of paths that had retired by each age: it climbs from 0% to 100%, and "
                "the age where it crosses 50% is the median. **Distribution** is the share of paths that retired in "
                "each band of age, so the bars add up to 100%; the band is wider when there are fewer paths, so that "
                "each bar holds enough of them to show a shape. "
                + (f"Paths already at the target on turning {earliest} all retire on that birthday, so they stack up "
                   f"at {earliest} as one step in the line and the dark part of the first bar. " if earliest else "")
                + f"Paths that never reach the target retire on turning {latest}, so they are the last step in the line "
                  "and the grey bar. Between the two, each path retires the day after its own wealth first reaches "
                  "the target, so those ages spread with the markets.")


@st.fragment
def wealth_tab(run):
    d = derived(run)
    outcomes = d.outcomes
    present = [tier for tier in TIERS if (outcomes["Outcome"] == tier).any()]
    with card("allpaths"):
        chart_title("Every path's wealth", "Total wealth at each month end. Pick the outcomes to draw; point at a line "
                                           "for that path's details.")
        left, right = st.columns([4, 1], vertical_alignment="center")
        with left:
            widget = sticky(result_key(run, "paths_shown"), present)
            st.session_state[widget] = [t for t in st.session_state[widget] if t in present]
            shown = st.pills("Outcomes to draw", present, selection_mode="multi", key=widget, label_visibility="collapsed")
        with right:
            log = st.toggle("Log scale", key=sticky(result_key(run, "all_paths_log"), True))
        def all_paths():
            chart, drawn, clipped = charts.all_paths_chart(run.wealth_paths, d.marks, outcomes, shown=tuple(shown),
                                                           cache_key=id(run), log=log)
            return drawable(chart), drawn, clipped

        spec, drawn, clipped = once(("all_paths", id(run), tuple(shown), log), all_paths)
        totals = outcomes["Outcome"].value_counts()
        legend([*[(f"{tier}: {drawn[tier]:,}" + (f" of {totals[tier]:,}" if drawn[tier] < totals[tier] else "") + " drawn",
                   "#6e6e6e" if tier == TIERS[0] else TIER_COLOURS[tier], "line") for tier in drawn],
                (f"Median of all {len(outcomes):,} paths", BLUE, "line")])
        draw_specification(spec)
        explain(("Every calculated path is drawn. " if sum(drawn.values()) == len(outcomes) and len(shown) == len(present) else
                 "Every path that ran out or reached the full Age Pension is drawn. The others are a sample spread "
                 "evenly from the lowest to the highest ending wealth, so they show the same spread as all of them. ")
                + ((f"The {clipped} highest paths run" if clipped != 1 else "The highest path runs")
                   + " off the top: the linear axis stops there so the band where most paths sit stays readable. "
                   if clipped else "")
                + "Self-funded paths are translucent grey, so the grey darkens where most paths went. A coloured dot "
                  "marks the month a path first received the Age Pension, and a cross where a path first could not pay "
                  "spending or tax. A cross can sit well above \\$0, because total wealth includes super that was not "
                  "yet accessible: those paths ran out of outside money while waiting for super. The blue line is the "
                  "median of all paths at each month; no single path follows it. Point at a line to highlight that path "
                  "and see its outcome, ending wealth, average retirement spending and Age Pension; open its number on "
                  "the Paths page for the full ledger. Drag to pan, Shift+scroll to zoom, double-click to reset.")
    with card("bands"):
        bands_all = run.account_bands
        # The loan and property bands only when some path has something in them.
        def present(name):
            return (bands_all.loc[bands_all["Series"] == name].select_dtypes("number").to_numpy() > 0.005).any()

        # Spendable wealth differs from total wealth only with an investment property.
        # The home you moved into is already in the Home value band, and each loan's account in Offset account.
        names = once(("band_names", id(run)), lambda: [
            n for n in dict.fromkeys(bands_all["Series"]) if n not in ("Home you moved into", PROPERTY_OFFSET)
            and (n not in OPTIONAL_SERIES or present("Investment property" if n == "Spendable wealth" else n))])
        chart_title("Range of outcomes", "Median, middle half and 90% of paths at each month end.")
        left, right = st.columns([4, 1], vertical_alignment="center")
        with left:
            # A couple's accounts are too many for a row of buttons.
            widget = sticky_choice(result_key(run, "wealth_series"), names, names[0])
            choice = (st.selectbox("Account", names, key=widget, format_func=d.named, label_visibility="collapsed") if d.couple else
                      st.segmented_control("Account", names, required=True, label_visibility="collapsed", key=widget))
        with right:
            wide = st.toggle("Log scale", key=sticky(result_key(run, "wealth_bands_log"), True))
        draw_once(("wealth_bands", id(run), choice, wide), lambda: charts.band_chart(
            bands_all.loc[bands_all["Series"] == choice], f"{d.named(choice)}, today's dollars" + (" · log scale" if wide else ""),
            symlog=wide, marks=d.marks))
        explain("Dark band: the middle half of paths (25th to 75th percentile). Light band: 90% of paths (5th to 95th). "
                "Line: the median. The bands are worked out month by month, so no single path follows them. "
                + ("The axis is logarithmic above \\$1,000 and linear below, so \\$0 can be shown and a very high upper "
                   "tail does not flatten the median. " if wide else "")
                + "Total wealth includes super that may not yet be accessible.")
    if run.path_series is not None and OFFSET in run.path_series:
        for section in offset_loans(run.plan):
            loan_card(run, d, section)


# What is owed on a loan, in the two parts an offset account splits it into, from the bottom of the chart.
LOAN_PARTS = {"Covered by the offset account": OFFSET_COVERED, "Charged interest": MORTGAGE_COLOUR[1]}
# Each loan's columns among the paths' outcomes: the day the account first covers it, the day it is repaid, the interest charged
# and the interest saved. The last two are the yearly table's columns as well.
LOAN_COLUMNS = {
    "mortgage": ("Mortgage fully offset", "Mortgage paid off", "Mortgage interest", "Interest saved by offset"),
    "investment_property": ("Property loan fully offset", "Property loan repaid", "Property loan interest",
                            "Interest saved by property offset")}


def loan_balances(run, section):
    """What each path owes on a loan and holds in its offset account at each month end. Without a home loan of its own a
    household can only come to have one by moving into the investment property, so that loan is followed through the move."""
    series = run.path_series
    if section == "mortgage":
        owed, held = series["Mortgage owed"], series[OFFSET] - (series[PROPERTY_OFFSET] if PROPERTY_OFFSET in series else 0.0)
    elif run.plan["mortgage"]["balance"] > 0:
        owed, held = series["Investment loan owed"], series[PROPERTY_OFFSET]
    else:
        owed, held = series["Investment loan owed"] + series["Mortgage owed"], series[OFFSET]
    return pd.DataFrame({"Path": series["Path"], "Date": series["Date"], "Owed": owed, "Held": held})


def loan_months(balances):
    """Medians at each month end of what is owed on a loan, what its offset account holds and what interest is charged on,
    up to half a year after the median path has repaid it."""
    middle = balances.assign(Charged=(balances["Owed"] - balances["Held"]).clip(lower=0.0)).drop(columns="Path")
    middle = middle.groupby("Date").median()
    owing = middle.index[middle["Owed"] > 0.5]
    if len(owing):
        middle = middle.loc[middle.index <= owing[-1] + pd.DateOffset(months=6)]
    return middle.assign(Covered=(middle["Owed"] - middle["Charged"]).clip(lower=0.0)).reset_index()


def loan_chart(months):
    """What is owed on a loan, stacked by whether its offset account covers it."""
    long = pd.concat([months.assign(Part=part, Amount=months[column], order=i)
                      for i, (part, column) in enumerate(zip(LOAN_PARTS, ("Covered", "Charged")))], ignore_index=True)
    long = charts.add_age(long)
    money = lambda column, title: alt.Tooltip(f"{column}:Q", title=title, format="$,.0f")
    return charts.zoomable(alt.Chart(long).mark_area(stroke=SURFACE, strokeWidth=1).encode(
        x=alt.X("Date:T", title=None, axis=charts.year_axis(long)),
        y=alt.Y("Amount:Q", stack="zero", title="Owed on the loan, today's dollars", axis=charts.money_axis()),
        color=alt.Color("Part:N", sort=list(LOAN_PARTS), legend=alt.Legend(title=None, orient="top", symbolType="square"),
                        scale=alt.Scale(domain=list(LOAN_PARTS), range=list(LOAN_PARTS.values()))),
        order=alt.Order("order:Q"),
        tooltip=[alt.Tooltip("Date:T", format="%b %Y"), *charts.age_tooltip(long), money("Owed", "Owed on the loan"),
                 money("Held", "In the offset account"), money("Charged", "Charged interest on")]).properties(height=MEDIUM - 60))


def loan_years(run, d, section):
    """A loan and its offset account by financial year, medians across paths, while anything is owed."""
    balances = loan_balances(run, section)
    balances = balances.loc[balances["Path"].isin(d.outcomes["Path"])]
    dates = pd.DatetimeIndex(balances["Date"])
    ends = balances.assign(**{"FY ending": np.asarray(dates.year + (dates.month >= 7))})
    ends = ends.loc[np.asarray((dates.month == 6) | (dates == dates.max()))]
    table = ends.groupby("FY ending")[["Owed", "Held"]].median().join(
        d.annual.groupby("FY ending")[list(LOAN_COLUMNS[section][2:])].median(), how="inner")
    owing = table.index[(table > 0.5).any(axis=1)]
    table = table.loc[table.index <= owing[-1]] if len(owing) else table.iloc[:1]
    years = [charts.period(year) for year in table.index]
    table = table.set_axis(["Owed at 30 June", "In the offset account at 30 June", "Interest charged", "Interest saved"], axis=1)
    return table.reset_index(drop=True).assign(Year=years)[["Year", *table.columns]]


def middle_date(days):
    """The middle of some dates written as text, leaving out empty ones, and the share of them that are not empty."""
    found = pd.to_datetime(days.replace("", None)).dropna().sort_values()
    return (f"{found.iloc[(len(found) - 1) // 2]:%b %Y}" if len(found) else "–"), len(found) / max(len(days), 1)


def loan_card(run, d, section):
    """How far an offset account covers its loan, and what that saves (ADRs 0074 and 0076)."""
    outcomes, until, terms, home = d.outcomes, f"{d.end:%B %Y}", run.plan[section], section == "mortgage"
    covered_on, repaid_on, charged, saved = LOAN_COLUMNS[section]
    covered, reach = middle_date(outcomes[covered_on])
    repaid, repay = middle_date(outcomes[repaid_on])
    moving = None if home or not terms["move_in_date"] else date.fromisoformat(terms["move_in_date"])
    with card(f"loan_{section}"):
        chart_title("Your home loan and its offset account" if home else "Your investment loan and its offset account",
                    "Interest is charged only on what the account does not cover. Medians across paths, today's dollars."
                    + (f" From {moving:%d %B %Y} it is your home loan." if moving else ""))
        a, b, c, e = st.columns(4)
        a.metric("First fully covered", covered,
                 help=(f"The first day the account holds all that is owed, or the loan is repaid: the median among the "
                       f"{share(reach, 0)} of paths where that happens before {until}. No interest is charged while the loan is "
                       "covered.") if reach else f"On no path does the account cover the whole loan before {until}.")
        b.metric("Loan repaid", repaid,
                 help=(f"The first day nothing is owed: the median among the {share(repay, 0)} of paths where that happens "
                       f"before {until}.") if repay else f"On no path is the loan repaid before {until}.")
        c.metric("Interest charged", compact(float(outcomes[charged].median())),
                 help="All the interest on the loan over the plan; the median path.")
        e.metric("Interest saved", compact(float(outcomes[saved].median())),
                 help="The interest that money in the account kept off the loan, added up day by day; the median path. "
                      + ("It is not income, so there is no tax on it." if home else
                         "While the property is let it would have been a tax deduction, so part of it goes in tax. That tax is "
                         "in all your results, but this figure is before it."))
        draw_once(("loan", id(run), section), lambda: loan_chart(loan_months(loan_balances(run, section))))
        with st.expander("The same figures by year", icon=":material/table:"):
            table = once(("loan_years", id(run), section), lambda: loan_years(run, d, section))
            st.dataframe(table, hide_index=True, width="stretch", height=fit(table, 12), column_config={
                "Year": st.column_config.TextColumn("Year (1 July – 30 June)", pinned=True),
                **{column: money_column(column) for column in table.columns if column != "Year"}})
        explain("The full height is what you owe. Money in the offset account matches the gold part, so no interest is charged "
                "on it; interest is charged on the red part. "
                + ("While repayments cover only the interest, they fall with it. After that the" if terms.get("interest_only_years")
                   else "The") + " required repayment stays the same, so the less interest there "
                "is, the more of each repayment comes off the loan.\n\n"
                "The money in the account stays yours and counts in your wealth. "
                + (("From the day the first of you retires" if d.couple else "In retirement")
                   + " it is kept against the loan: bills are paid from investments and then super, and from the account only "
                   "when nothing else is left."
                   if terms["offset_in_retirement"] == "keep" else
                   "It pays bills as soon as cash runs out, before any investment is sold. In retirement it is therefore spent "
                   "first, and interest starts again on what it no longer covers. The Plan page can keep it against the loan "
                   "instead.") + "\n\n"
                "**Is it better than investing?** Money in the account earns the loan's rate, "
                f"{terms['interest_rate']:.2%} a year, for certain and "
                + ("free of tax." if home else
                   "without paying tax on it as income. But the interest it saves is no longer a deduction from the rent, so after "
                   "tax it is worth less than the same money against a home loan at that rate"
                   + (", until you move in." if moving else ".")
                   + ("" if terms["losses_offset_salary"] else " While the rent makes a loss the effect comes later, because the "
                      "loss carried forward is smaller."))
                + " Investments may earn more or "
                "less. To compare them, set the account's share to 0% on the Plan page and run again: the market paths stay the "
                "same.")


def ruin_metrics(run, d):
    """Risk of ruin and the measures around it."""
    outcomes = d.outcomes
    total = len(outcomes)
    depleted = outcomes.loc[outcomes["Status"] == "depleted"]
    first = pd.to_datetime(depleted["First shortfall"].replace("", None)).dropna()
    if d.couple:
        early = int((first < d.all_access.reindex(first.index)).sum())
    else:
        access = d.marks.loc[d.marks["Event"].str.contains("Super accessible"), "Date"] if len(d.marks) else pd.Series(dtype="datetime64[ns]")
        early = (first < access.iloc[0]).sum() if len(access) else 0
    ages = [age_on(d.born, day.date()) for day in first]
    start = d.start_wealth
    a, b, c, e = st.columns(4)
    a.metric(f"Risk of ruin to {d.end.year}", share(len(depleted) / total),
             help=f"Share of the {total} paths where some spending or tax could not be paid before {d.end}, or where "
                  "the tax owed at the horizon exceeds the money available to settle it.")
    b.metric("Ruin or full Age Pension", share(float(outcomes["Outcome"].isin(TIERS[2:]).mean())),
             help="Paths that ran out, plus paths that never ran out but fell far enough to be paid the full Age "
                  "Pension in at least one year: ruin and near ruin together.")
    if d.couple:
        c.metric("Median year money first ran short", f"{int(first.dt.year.median())}" if len(first) else "–",
                 help="Among paths that ran short, the median year of the first unpaid spending. The stages card above shows "
                      "whether you were working then.")
        e.metric("Ran short before you could both reach super", share(early / total),
                 help="Paths whose first shortfall came while at least one of you could not yet withdraw super: the money "
                      "within reach was not enough to bridge to that date.")
    else:
        c.metric("Median age money first ran short", f"{int(np.median(ages))}" if ages else "–",
                 help="Among paths that ran short, the median age at the first unpaid spending.")
        e.metric("Ran short before super was accessible", share(early / total),
                 help="Paths whose first shortfall came before super could be withdrawn: outside money alone was not "
                      "enough to bridge to the access date.")
    a, b, c, e = st.columns(4)
    a.metric("Outside money ever ran out", share(float((outcomes["Outside money runs out"] != "").mean())),
             help="Share of paths where all money outside super, in cash, any offset account and investments, reached "
                  "zero at some point (super may still have been available).")
    b.metric("Ended with less than you started", share(float((outcomes["Ending wealth"] < start).mean())),
             help=f"Share of paths whose ending wealth was below the starting {compact(start)}.")
    c.metric("Ended below half of the start", share(float((outcomes["Ending wealth"] < 0.5 * start).mean())))
    e.metric("Median largest fall in wealth", share(float(outcomes["Largest fall in wealth"].median())),
             help="Each path's deepest fall of wealth below its previous high, measured before subtracting any loans; "
                  "the median across paths. Unlike a portfolio drawdown it includes spending, so it keeps falling in "
                  "retirement even in flat markets.")


# A couple have two ages, so their Age Pension starts in a year.
PENSION_STARTS = {False: "Age Pension starts at age", True: "Age Pension starts in"}


def tier_table(d):
    """One row per outcome tier: how many paths, and what those paths looked like."""
    outcomes, rows = d.outcomes, []
    for tier in TIERS:
        part = outcomes.loc[outcomes["Outcome"] == tier]
        if part.empty:
            continue
        first = pd.to_datetime(part["Age Pension first paid"].replace("", None)).dropna()
        starts = [day.year if d.couple else age_on(d.born, day.date()) for day in first]
        years = part.loc[part["Age Pension years"] > 0, "Age Pension years"]
        rows.append({"Outcome": tier, "Paths": len(part), "Share of paths": 100 * len(part) / len(outcomes),
                     "Wealth at retirement": float(part["Wealth at retirement"].median()),
                     "Ending wealth": float(part["Ending wealth"].median()),
                     "Average retired-year spending": float(part["Average retired-year spending"].median()),
                     PENSION_STARTS[d.couple]: float(np.median(starts)) if starts else None,
                     "Years on Age Pension": float(years.median()) if len(years) else None,
                     "Age Pension share of spending": 100 * float(part["Age Pension share of retired spending"].median())})
    return pd.DataFrame(rows)


@st.fragment
def risk_tab(run):
    d = derived(run)
    ruin_metrics(run, d)
    with card("states"):
        chart_title("Where the paths stand each year",
                    "The share of paths in each state in each financial year. The coloured area is the trouble: it "
                    "grows as paths fall onto the Age Pension or run short.")
        st.caption("Click a legend item to hide or show that state; the axis refits.")
        draw_once(("states", id(run)), lambda: charts.states_chart(d.shares, d.marks))
        explain(f"Each path is in one state each financial year. **Ran out** holds from the first year with unpaid "
                f"spending onward, even if the path later recovers (for example once super becomes accessible). **Full "
                f"Age Pension** is a year paid at least {FULL_RATE_SHARE:.0%} of the maximum single rate, which happens "
                f"only when assets are under the full-pension limit (about {d.pension_limits[0]} today). **Part Age "
                f"Pension** is any smaller amount, paid once assets fall below the cut-off (about {d.pension_limits[1]} "
                "today). **Self-funded** years receive none, including every year before Age Pension age. A "
                "path can move back up: a market recovery can end a part pension. The headline tiles count each path "
                "once, by the worst state it ever reached, so they are at least as large as the final year here.")
    with card("tiers"):
        chart_title("What each outcome looked like", "Medians across the paths in each outcome; today's dollars.")
        table = once(("tier_table", id(run)), lambda: tier_table(d))
        st.dataframe(table, hide_index=True, width="stretch", height=fit(table), column_config={
            "Paths": st.column_config.NumberColumn(format="%d"),
            "Share of paths": percent_column("Share of paths"),
            "Wealth at retirement": money_column("Wealth at retirement"), "Ending wealth": money_column("Ending wealth"),
            "Average retired-year spending": money_column("Average retired-year spending",
                                                          "Spending paid, averaged over the path's full retired years."),
            PENSION_STARTS[d.couple]: st.column_config.NumberColumn(format="%.0f", help=(
                "Median year of the first payment to either of you." if d.couple else "Median age at the first payment.")),
            "Years on Age Pension": st.column_config.NumberColumn(format="%.0f", help="Median number of financial years with any Age Pension."),
            "Age Pension share of spending": percent_column("Age Pension share of spending",
                                                            "Age Pension received over spending paid, across the path's "
                                                            "full retired years.", 0)})


@st.fragment
def spending_tab(run):
    d = derived(run)
    plan, outcomes, annual = run.plan, d.outcomes, d.annual
    spending = plan["spending"]
    starts = outcomes["Starting retirement spending"].dropna()
    if starts.empty:
        st.info("Retirement starts after the horizon, so there is no retirement spending to show.")
        return
    average = outcomes["Average retired-year spending"].dropna()
    lowest = outcomes["Lowest retired-year spending"].dropna()
    rates = outcomes["Starting withdrawal rate"].dropna()
    a, b, c, e = st.columns(4)
    a.metric("Starting spending (median)" if spending["retirement"] == "percent" else "Starting spending",
             compact(float(starts.median())),
             help=(f"{spending['retirement_percent']:.1%} of each path's total wealth on "
                   + ("the day the second of you retires" if d.couple else "your retirement date") + ". 5th to 95th "
                   f"percentile: {compact(float(starts.quantile(0.05)))} to {compact(float(starts.quantile(0.95)))}."
                   if spending["retirement"] == "percent" else
                   "Your first retired-year spending (the same on every path). As a share of wealth at retirement it is "
                   f"{share(float(rates.median()))} on the median path, and between {share(float(rates.quantile(0.05)))} "
                   f"and {share(float(rates.quantile(0.95)))} on 90% of paths."))
    b.metric("Average per retired year (median path)", compact(float(average.median())) if len(average) else "–",
             help="Each path's spending actually paid, averaged over its full retired financial years. 10th to 90th "
                  f"percentile: {compact(float(average.quantile(0.1)))} to {compact(float(average.quantile(0.9)))}."
                  if len(average) else None)
    c.metric("Paths that ever spent less than the start", share(float((outcomes["Years below start"] > 0).mean())),
             help="Share of paths with at least one full retired year in which spending paid was more than 1% below "
                  "the starting amount: a cut by the rule, or money running short.")
    e.metric("Bad case: lowest year's spending", compact(float(lowest.quantile(0.05))) if len(lowest) else "–",
             help="The 5th percentile, across paths, of each path's lowest full retired year of spending paid. One path "
                  "in twenty had a year at or below this.")
    groups = once(("group_spending", id(run)), lambda: group_spending(outcomes, d.groups))
    if len(groups):
        with card("groupspend"):
            chart_title("Average spending in retirement, by group of paths",
                        "Dot: the group's median path. Bar: its 10th to 90th percentile. The number after each name is "
                        "the paths in the group.")
            draw_once(("group_spending_chart", id(run)), lambda: charts.group_spending_chart(groups))
            shown = groups.drop(columns="Kind").assign(Share=groups["Share"] * 100)
            with st.expander("The same figures as a table", icon=":material/table:"):
                st.dataframe(shown, hide_index=True, width="stretch", height=fit(shown), column_config={
                    "Paths": st.column_config.NumberColumn(format="%d"), "Share": percent_column("Share of paths"),
                    **{c: money_column(c) for c in ("Median", "P10", "P90", "Lowest year (median)", "Ending wealth (median)")},
                    "Median": money_column("Average spending: median path"), "P10": money_column("10th percentile"),
                    "P90": money_column("90th percentile")})
            explain("A path's average is its spending **actually paid**, in today's dollars, averaged over its full "
                    "retired financial years, so a shortfall or a cut by the spending rule lowers it. The outcome groups "
                    "are the headline tiles. The ending-wealth groups rank paths by wealth at the horizon; with a "
                    "market-responsive strategy the paths that end poorest are also the ones that spent least, while "
                    "with fixed spending every funded path spends the same and only the paths that ran short differ. "
                    "Pick any group or single path on the Paths page to see it year by year.")
    rows = annual.loc[annual["Full retired year"] & (annual["Spending paid"] > 0)]
    if not rows.empty:
        with card("spendbands"):
            chart_title("Spending paid in each retired year", "Median, middle half and 90% of paths.")
            draw_once(("spending_bands", id(run)), lambda: charts.band_chart(
                charts.quantile_bands(rows, "FY ending", "Spending paid"), "Spending paid per year, today's dollars",
                color=MAGENTA, x="FY ending:Q", marks=d.marks))
            explain("With fixed spending the band is flat until money runs short, and then it drops. With a "
                    "market-responsive rule the band widens as spending follows each path's markets: the rule trades a "
                    "lower risk of running out for spending that varies. Judge a rule on both: the outcomes above, and "
                    "how low spending goes here.")
    retired = annual.loc[annual["Full retired year"] & annual["Withdrawal rate"].notna()]
    if not retired.empty:
        with card("rates"):
            chart_title("Withdrawal rate in each retired year",
                        "Spending and tax paid, less Age Pension, over total wealth on 1 July.")
            draw_once(("withdrawal_bands", id(run)), lambda: charts.band_chart(
                charts.quantile_bands(retired, "FY ending", "Withdrawal rate"), "Withdrawal rate", percent=True,
                color=MAGENTA, x="FY ending:Q", marks=d.marks))
            explain(f"""
**What it is.** For each financial year that starts after you retire, the money taken out of your wealth that year
(spending paid plus personal and Division 296 tax paid, less any Age Pension received) divided by your **total**
wealth on that 1 July, outside and inside super together. A rate of 5% means that year used 5% of what you had at
its start.

**How to use it.** A rate that stays roughly flat means wealth is keeping pace with spending; a rate that climbs
year after year means wealth is shrinking relative to spending, which is the warning sign. Watch the upper band
most: those are the paths where markets went badly.

**Limits.** Tax paid includes tax on investment income and capital gains; super that is not yet accessible counts in
total wealth; spending rises with inflation{"" if not plan['spending']['real_change'] else f" and {plan['spending']['real_change']:+.1%} a year in real terms"}.
""")


@st.fragment
def age_pension_tab(run):
    d = derived(run)
    outcomes, annual = d.outcomes, d.annual
    end_year = int(annual["FY ending"].max()) if len(annual) else 0
    if not len(annual) or d.pension_from > date(end_year, 6, 30):
        st.info(f"{'The older of you reaches' if d.couple else 'You reach'} Age Pension age on {d.pension_from:%d %B %Y}, "
                "after the horizon. Raise *Years to simulate* "
                "(Plan, Assumptions) to run past it.")
        return
    received = outcomes["Age Pension received"] > 0
    first = pd.to_datetime(outcomes.loc[received, "Age Pension first paid"])
    starts = [day.year if d.couple else age_on(d.born, day.date()) for day in first]
    full = "the full rate for a couple" if d.couple else "the full single rate"
    years = annual.loc[annual["FY ending"] > d.pension_from.year + (d.pension_from.month >= 7)]
    paid_years = years.loc[years["Age Pension"] > 0, "Age Pension"]
    full_now = (2 if d.couple else 1) * float(d.full_rate.iloc[0]) if len(d.full_rate) else float("nan")
    a, b, c, e = st.columns(4)
    a.metric("Paths that receive any Age Pension", share(float(received.mean())),
             help="Share of paths paid at least one fortnight of Age Pension before the horizon, including paths that "
                  "also ran out.")
    b.metric("Paths that reach the full rate", share(float((outcomes["Full Age Pension years"] > 0).mean())),
             help=f"Share of paths with at least one financial year paid {FULL_RATE_SHARE:.0%} or more of the maximum "
                  + ("for whichever of you had turned 67" if d.couple else "single rate")
                  + ", including paths that also ran out.")
    c.metric("Median year it starts" if d.couple else "Median age it starts", f"{int(np.median(starts))}" if starts else "–",
             help="Among paths that receive it, the median "
                  + ("year of the first payment to either of you. Later than the year the older of you turns 67" if d.couple else
                     "age at the first payment. Later than 67") + " means the assets "
                  "or income test paid nothing until wealth fell.")
    e.metric("Typical year's Age Pension", compact(float(paid_years.median())) if len(paid_years) else "–",
             help=f"Median Age Pension in the years it is paid. {full[0].upper() + full[1:]} is about "
                  f"{compact(full_now)} a year now" + (", for the two of you together." if d.couple else "."))
    paid = years.loc[years["Age Pension"] > 0]
    if len(paid):
        with card("apbands"):
            chart_title("Age Pension paid each year, among the paths receiving it",
                        f"Median, middle half and 90% of the paths paid any Age Pension that year. Dashed line: {full}"
                        + (", or one person's until the younger of you turns 67." if d.couple else "."))
            def pension_bands():
                bands = charts.quantile_bands(paid, "FY ending", "Age Pension")
                full = d.full_rate.rename_axis("FY ending").reset_index(name="Full rate")
                full = full.loc[full["FY ending"].between(bands["FY ending"].min(), bands["FY ending"].max())]
                full = charts.with_period(full)
                line = alt.Chart(full).mark_line(color=INK, strokeDash=[5, 3], strokeWidth=1.5).encode(
                    x="FY ending:Q", y="Full rate:Q",
                    tooltip=[*charts.year_tooltip(),
                             alt.Tooltip("Full rate:Q", title="Full rate for the year" if d.couple else
                                         "Full single rate for the year", format="$,.0f")])
                return alt.layer(charts.band_chart(bands, "Age Pension per year, today's dollars", color=YELLOW,
                                                   x="FY ending:Q"), line)

            draw_once(("pension_bands", id(run)), pension_bands)
            explain("Only the paths paid some Age Pension in a year are counted in that year's bands; the *Risk over "
                    "time* tab shows how many that is. The full rate rises in today's dollars because its basic rate "
                    "is indexed to wages, which are assumed to grow faster than prices; a year can pay slightly more "
                    "than the line when it has 27 pension paydays. "
                    "The Age Pension rises as your own wealth falls: on paths where markets did badly it pays more, "
                    "which cushions late retirement. Paths with large balances get none until their assets fall below "
                    f"the assets-test cut-off (about {d.pension_limits[1]} today), and the full rate needs assets "
                    f"under about {d.pension_limits[0]}. Rules follow Services Australia's {'couple' if d.couple else 'single'} "
                    "rates, assets and income tests and deeming; see the methodology for what is approximated.")
    on_pension = outcomes.loc[received & (outcomes["Status"] != "depleted")]
    if len(on_pension):
        with card("apwho"):
            chart_title("The paths that lived on the Age Pension without running out",
                        f"{plural(len(on_pension), 'path')}: funded throughout, but low enough to be paid.")
            a, b, c, e = st.columns(4)
            a.metric("Median ending wealth", compact(float(on_pension["Ending wealth"].median())))
            b.metric("Median years on Age Pension", f"{on_pension['Age Pension years'].median():.0f}")
            c.metric("Median total received", compact(float(on_pension["Age Pension received"].median())))
            e.metric("Share of their retirement spending",
                     share(float(on_pension["Age Pension share of retired spending"].median()), 0),
                     help="Age Pension received over spending paid across each path's full retired years; the median.")


@st.fragment
def flows_tab(run):
    """Median money in and out each year across every calculated path, with the net change's middle half."""
    d = derived(run)
    annual, outcomes = d.annual, d.outcomes
    columns = [c for c in annual.columns if c.startswith("Flow: ")]
    if not columns:
        return
    a, b, c, e = st.columns(4)
    a.metric("Wealth at start", compact(d.start_wealth), help="The same on every path: your wealth today.")
    b.metric("Median wealth when you can both reach super" if d.couple else "Median wealth when super is accessible",
             compact(outcomes["Wealth when super accessible"].median()),
             help="Total wealth on the first day super can be withdrawn (preservation age and retirement)"
                  + (" by both of you" if d.couple else "") + ", when that is after the start.")
    c.metric("Median total tax", compact(float((outcomes["Personal tax assessed"] + outcomes["Fund tax"]
                                                + outcomes["Division 296 tax"]).median())),
             help="Each path's personal tax assessed, super fund tax and Division 296 tax over the horizon; the median "
                  "of those path totals.")
    e.metric("Division 296: paths · median", affected(outcomes["Division 296 tax"]),
             help="Share of paths whose total super balance passed the large balance threshold (3 million dollars, "
                  "CPI-indexed), then the median tax among those paths.")

    def typical():
        long = annual.melt(["Path", "FY ending"], value_vars=columns, var_name="Flow", value_name="AUD")
        long["Flow"] = long["Flow"].str.replace("Flow: ", "", regex=False).map(d.named)
        stats = long.groupby(["FY ending", "Flow"])["AUD"].quantile([0.25, 0.5, 0.75]).unstack().reset_index()
        stats.columns = ["FY ending", "Flow", "P25", "Median", "P75"]
        stats = stats.groupby("Flow").filter(lambda g: g[["P25", "Median", "P75"]].abs().max().max() > 1e-6)
        stats = charts.with_period(stats)
        net = annual.groupby("FY ending")["Net change in wealth"].quantile([0.25, 0.5, 0.75]).unstack().reset_index()
        net.columns = ["FY ending", "P25", "Median", "P75"]
        net = charts.with_period(net)
        wealth = [c for c in ("Wealth at start of year", "Wealth at end of year") if c in annual]
        if wealth:
            net = net.merge(annual.groupby("FY ending")[wealth].median().reset_index(), on="FY ending")
        order = [f for f in charts.flow_palette() if f in set(stats["Flow"])]
        x = alt.X("FY ending:Q", axis=charts.fy_axis(annual), scale=charts.fy_scale(annual))
        additions = charts.with_period(charts.additions_frame({
            label: annual.groupby("FY ending")[column].median().reset_index(name="AUD")
            for label, column in charts.ADDITION_COLUMNS.items() if column in annual}))
        # The net change's middle half is in its tooltip, not drawn: in late years it is several times the bars' height
        # and would flatten them.
        domain = charts.flow_domain(stats, "Median", (net["Median"], additions["AUD"] if len(additions) else [0.0]))
        bars = charts.flow_bars(stats, x, "Median", "Median per year, today's dollars", order, domain=domain,
                                tooltip=[alt.Tooltip("Median:Q", format="$,.0f"),
                                         alt.Tooltip("P25:Q", title="25th percentile", format="$,.0f"),
                                         alt.Tooltip("P75:Q", title="75th percentile", format="$,.0f")])
        line = alt.Chart(net).mark_line(color=INK, strokeWidth=2, point=alt.OverlayMarkDef(color=INK, size=30)).encode(
            x=x, y="Median:Q", tooltip=[*charts.year_tooltip(),
                                        *[alt.Tooltip(f"{c}:Q", title="Median wealth at start", format="$,.0f")
                                          for c in wealth if c.endswith("start of year")],
                                        alt.Tooltip("Median:Q", title="Median net change in wealth", format="$,.0f"),
                                        alt.Tooltip("P25:Q", title="25th percentile", format="$,.0f"),
                                        alt.Tooltip("P75:Q", title="75th percentile", format="$,.0f"),
                                        *[alt.Tooltip(f"{c}:Q", title="Median wealth at end", format="$,.0f")
                                          for c in wealth if c.endswith("end of year")]])
        layers = [bars, charts.zero_rule(), line, *charts.additions_layers(additions, x)]
        chart = charts.with_milestones(alt.layer(*layers).properties(height=MEDIUM + 60), d.marks, "Position:Q")
        return drawable(chart), charts.additions_drawn(additions)

    spec, lines = once(("typical_year", id(run)), typical)
    with card("typical"):
        chart_title("Money in and out in a typical year",
                    f"The median across all {len(outcomes):,} paths of each flow in each year: money in above zero, money "
                    "out below.")
        legend([("Median net change in wealth", INK, "line"),
                *[(*charts.ADDITIONS[label], "line") for label in lines]])
        draw_specification(spec)
        explain("Each bar is the median across paths of that flow in that year. **Tax** adds income tax, the 15% "
                "contributions tax, super fund tax and Division 296 tax; the yearly tables on the Paths page keep each "
                "one. **Inflation** (grey) is the buying power your wealth lost that year: in today's dollars, wealth "
                "that only kept pace with prices shows no gain. The black line is the median net change in total "
                "wealth; hover it for its 25th and 75th percentiles and the median wealth at the start and end of each "
                "year. The dashed line is the median amount added to outside investments from your pay "
                "each year, and after retirement from unspent pension payments and other spare cash; it moves money "
                "from cash into the portfolio, so it is not a bar. "
                + ("The gold dashed line is the median put into the offset account, less what bills took out of it, so it is "
                   "below zero while the account is being spent. " if charts.OFFSET_LABEL in lines else "")
                + "Medians do not add up, so the bars do not sum "
                "exactly to the median net change; investment returns vary most between paths. A single path on the "
                "Paths page has bars that add up exactly.")


@st.fragment
def tables_tab(run):
    d = derived(run)
    outcomes, paths = d.outcomes, run.retirement_paths
    with card("ranges"):
        chart_title("Outcome ranges", "Percentiles across the calculated paths. Each row is ranked on its own, so two "
                                      "rows' 5th percentiles usually come from different paths.")
        ranges = once(("outcome_ranges", id(run)), lambda: percentile_table(outcomes, {
            "Ending wealth": ("Ending wealth", "money"), "Ending wealth after tax owed": ("Ending wealth after tax owed", "money"),
            "Ending outside wealth": ("Ending outside wealth", "money"),
            "Ending super and pension": ("Ending super and pension", "money"),
            "Wealth at retirement": ("Wealth at retirement", "money"),
            "Average retired-year spending": ("Average retired-year spending", "money"),
            "Lowest retired year's spending": ("Lowest retired-year spending", "money"),
            "Spending shortfall": ("Spending shortfall", "money"),
            "Age Pension received": ("Age Pension received", "money"),
            "Personal tax assessed": ("Personal tax assessed", "money"), "Fund tax": ("Fund tax", "money"),
            "Division 296 tax": ("Division 296 tax", "money"),
            "Account-based pension payments": ("Pension payments", "money"),
            "First retired-year withdrawal rate": ("First retired-year withdrawal rate", "percent"),
            "Median withdrawal rate": ("Median withdrawal rate", "percent"),
            "Highest withdrawal rate": ("Highest withdrawal rate", "percent"),
            "Largest fall in total wealth": ("Largest fall in wealth", "percent")}))
        st.dataframe(ranges, width="stretch", hide_index=True, height=fit(ranges))
    with card("everypath"):
        chart_title(f"Every path ({len(paths):,})", "Sorted from the worst ending wealth to the best. Path numbers are "
                                                    "positions in the shared draw sequence, not ranks.")
        rates = ("First retired-year withdrawal rate", "Highest withdrawal rate", "Median withdrawal rate",
                 "Largest fall in wealth", "Starting withdrawal rate", "Deepest cut below start",
                 "Age Pension share of retired spending")

        def every_path():
            table = outcomes.drop(columns=["Ending wealth, nominal"], errors="ignore")
            missing = paths.loc[paths["Status"] == "unsupported"]
            table = pd.concat([table, missing], ignore_index=True) if len(missing) else table
            ranks = ending_percentiles(outcomes)
            front = ["Path", "Outcome", "Ending wealth percentile", "Ending wealth", "Average retired-year spending",
                     "Age Pension received", "Age Pension years", "Spending shortfall"]
            table.insert(1, "Ending wealth percentile", table["Path"].map(ranks))
            table = table[front + [c for c in table.columns if c not in front and c != "Status"]]
            table = table.sort_values("Ending wealth percentile", na_position="last")
            for field in rates:
                if field in table:
                    table[field] = table[field] * 100
            return table.rename(columns=d.named)

        table = once(("every_path", id(run)), every_path)
        money = ("Ending wealth", "Ending outside wealth", "Ending super and pension", "Ending wealth after tax owed",
                 "Tax owed at end", "Wealth at retirement", "Wealth when super accessible", "Spending paid",
                 "Spending shortfall", "Unpaid tax", "Personal tax assessed", "Fund tax", "Division 296 tax",
                 "Age Pension received", "Pension payments", "Pension balance at start", "Average retired-year spending",
                 "Starting retirement spending", "Lowest retired-year spending", "Wealth at first retirement",
                 *(d.named(c) for c in outcomes.columns if ": " in c and outcomes[c].dtype.kind == "f" and "age" not in c.split(":")[0].split()))
        st.dataframe(table, width="stretch", hide_index=True, height=420, column_config={
            "Path": st.column_config.NumberColumn("Path", format="%d", pinned=True),
            "Outcome": st.column_config.TextColumn("Outcome", pinned=True),
            "Ending wealth percentile": st.column_config.NumberColumn(
                "Percentile", format="%.0f",
                help="Where this path's ending wealth ranks among calculated paths: 1 is near the worst, 99 near the best."),
            "Retirement age": st.column_config.NumberColumn("Retirement age", format="%.1f"),
            **{field: money_column(field) for field in money},
            **{field: percent_column(field) for field in rates}})
        name = run.plan["plan"]["name"].lower().replace(" ", "-")
        st.download_button("Download every path (CSV)", once(("paths_csv", id(run)), lambda: outcomes.to_csv(index=False)),
                           f"{name}-paths.csv", "text/csv",
                           key=key(result_key(run, "download_paths")), icon=":material/download:")
