"""What the app shows only for a couple: their timeline, the stages of their plan and each person's own figures (ADR 0072).

The dates and figures come from ``retirement.couples``, which the PNG plots use too.
"""

from datetime import date
from html import escape

import altair as alt
import pandas as pd
import streamlit as st

from financial_simulations.reporting.palette import (INK, INK_SECONDARY, MUTED, OFFSET_COLOUR, OWNER_COLOURS, PHASE_COLOURS,
                                                     SPLIT_COLOURS, STAGE_COLOURS, SURFACE)
from financial_simulations.retirement.couples import (JOINT, OPENING, PEOPLE, PHASES, STAGES, earner_count,
                                                      first_to_retire, life_events, own, owner_names, stage_summary)
from financial_simulations.retirement.flows import OFFSET_ACCOUNT, median_retirement
from financial_simulations.retirement.plan import (called, called_whose, has_target, holders, horizon, is_are, joint_used,
                                                   offset_loans, people_names, retirement_window, whose)
from financial_simulations.rules.au.superannuation import age_on, birthday
from financial_simulations.ui import charts
from financial_simulations.ui.state import affected, compact, fit, plural, share, sticky_choice
from financial_simulations.ui.theme import MEDIUM, card, chart_title, draw, draw_once, explain, once


ROW, FRAME = 46, 66  # pixels of height for one row of the timeline, and for its legend and axis
WIDTH, LETTER = 800, 6.0  # about the plot's width on a full page and a small letter's, to leave out labels that do not fit
HOUSEHOLD = "Household"


def timeline_chart(plan, start, end, stages, retire=None):
    """Each person's life in phases, then the household's stages, on one date axis.

    The number above a phase is the person's age as it starts. ``stages`` are ``(stage, its name on screen, first day,
    day after the last)``, in the colours of the columns of figures below the chart (``stages_html``).
    """
    life = life_events(plan, start, end, retire)
    names = [*people_names(plan), HOUSEHOLD]
    x = alt.X("From:T", title=None, scale=alt.Scale(domain=[start.isoformat(), end.isoformat()]),
              axis=charts.year_axis(pd.DataFrame({"Date": [start, end]})))
    y = alt.Y("Person:N", sort=names, title=None, scale=alt.Scale(domain=names),
              axis=alt.Axis(labelFontSize=13, labelColor=INK, labelLimit=160, domain=False, ticks=False, labelPadding=10))
    present = [phase for phase in PHASES if (life["Phase"] == phase).any()]
    colour = alt.Color("Phase:N", legend=alt.Legend(symbolType="square"),
                       scale=alt.Scale(domain=present, range=[PHASE_COLOURS[PHASES.index(phase)] for phase in present]))
    bars = alt.Chart(life).mark_bar(height=18, cornerRadius=4, stroke=SURFACE, strokeWidth=2).encode(
        x=x, x2="To:T", y=y, color=colour,
        tooltip=["Person:N", "Phase:N", alt.Tooltip("From:T", format="%b %Y"), alt.Tooltip("To:T", format="%b %Y"),
                 alt.Tooltip("Age from:Q", title="Age at the start", format="d"),
                 alt.Tooltip("Age to:Q", title="Age at the end", format="d")])
    # The age at which each phase starts, above its bar; a phase too short for the text leaves it to the tooltip.
    room = (pd.Timestamp(end) - pd.Timestamp(start)) * 0.022
    labelled = life.loc[life["To"] - life["From"] > room]
    ages = alt.Chart(labelled).mark_text(align="left", baseline="bottom", dx=2, dy=-11, fontSize=11, color=INK_SECONDARY).encode(
        x=x, y=y, text=alt.Text("Age from:Q", format="d"))
    together = pd.DataFrame([{"Person": HOUSEHOLD, "Stage": label, "colour": STAGE_COLOURS[stage], "From": pd.Timestamp(begin),
                              "To": pd.Timestamp(finish)} for stage, label, begin, finish in stages])
    # Each stage is its own layer with a set colour: the colour scale and its legend are the phases'.
    household = [alt.Chart(part).mark_bar(height=18, cornerRadius=4, stroke=SURFACE, strokeWidth=2, color=colour).encode(
        x=x, x2="To:T", y=y, tooltip=[alt.Tooltip("Stage:N", title="Household"), alt.Tooltip("From:T", format="%b %Y"),
                                      alt.Tooltip("To:T", format="%b %Y")]) for colour, part in together.groupby("colour", sort=False)]
    share = (together["To"] - together["From"]) / (pd.Timestamp(end) - pd.Timestamp(start))
    named = alt.Chart(together.loc[share * WIDTH > LETTER * together["Stage"].str.len()]).mark_text(
        align="left", baseline="bottom", dx=2, dy=-11, fontSize=11, color=INK_SECONDARY).encode(x=x, y=y, text="Stage:N")
    cuts = alt.Chart(together.iloc[1:]).mark_rule(strokeDash=[4, 3], color=MUTED).encode(x=x)
    return alt.layer(*([cuts] if len(together) > 1 else []), bars, *household, ages, named).properties(
        height=ROW * len(names) + FRAME)


def planned_stages(plan, start, end) -> list:
    """``(stage, its name on screen, first day, day after the last)`` at the plan's latest retirement ages."""
    dates = {who: birthday(holder["person"]["date_of_birth"], retirement_window(holder)[1])
             for who, holder in zip(PEOPLE, holders(plan)) if holder["employment"]["annual_salary"] > 0}
    dates = dates or {who: birthday(holder["person"]["date_of_birth"], retirement_window(holder)[1])
                      for who, holder in zip(PEOPLE, holders(plan))}
    within = lambda day: min(max(day, start), end)
    done = within(max(dates.values()))
    one = within(min(dates.values())) if earner_count(plan) == 2 else done
    first = min(dates, key=dates.get) if len(set(dates.values())) > 1 else None
    cuts = ((OPENING[earner_count(plan)], start, one), (STAGES[3], one, done), (STAGES[4], done, end))
    return [(stage, stage_name(plan, stage, first), a, b) for stage, a, b in cuts if b > a]


def years_text(years: float) -> str:
    return f"{years:.0f} years" if years >= 9.95 else f"{years:.1f} years"


def stage_name(plan, stage, first) -> str:
    """A stage in words. The middle one names the two when the same person, ``first``, always retires first: "Alex
    retired, Sam working"."""
    if stage != STAGES[3] or first is None:
        return stage
    names = dict(zip(PEOPLE, people_names(plan)))
    return f"{names[first]} retired, {called(names[PEOPLE[1 - PEOPLE.index(first)]])} working"


def plan_timeline(plan):
    """The Plan page's picture of the two lives, redrawn as the ages change."""
    chart_title("Your plan over time", "Each of you, then the household, from the plan's start to its end. The number above a "
                                       "bar is your age as it starts"
                                       + (", at the latest ages you retire: with a wealth target it can be sooner."
                                          if has_target(plan) else "."))
    if any(holder["person"]["date_of_birth"] is None for holder in holders(plan)):
        return
    start, end, _ = horizon(plan)
    if end <= start:
        return
    stages = planned_stages(plan, start, end)
    draw(timeline_chart(plan, start, end, stages))
    parts = [f"**{name}** {begin:%b %Y} to {finish:%b %Y} ({years_text((finish - begin).days / 365.25)})"
             for _, name, begin, finish in stages]
    born = [date.fromisoformat(holder["person"]["date_of_birth"]) for holder in holders(plan)]
    names = people_names(plan)
    st.caption(" · ".join(parts) + f". The simulation ends when {is_are(names[0])} {age_on(born[0], end)} and "
               f"{is_are(names[1])} {age_on(born[1], end)}.")


# ------------------------------------------------------------------ results


def stages_html(summary: pd.DataFrame, plan, first: str | None) -> str:
    """A column of figures for each stage, under its colour on the timeline (``theme`` holds the styles)."""
    pension = bool((summary["Age Pension a year"] > 0).any())
    tiles = []
    for row in summary.to_dict("records"):
        month = lambda day, one: f"{day:%b %Y}" if one else f"about {day:%b %Y}"
        # Where the paths' dates differ, the length is its own median and need not equal the gap between the two dates.
        length = ("" if row["One start"] and row["One end"] else "typically ") + years_text(row["Years"])
        dates = f"{month(row['From'], row['One start'])} to {month(row['To'], row['One end'])} · {length}"
        lines = [("Spending", f"{compact(row['Spending a year'])} a year"),
                 ("Pay before tax", f"{compact(row['Pay a year'])} a year" if row["Pay a year"] > 0 else "none")]
        if pension:
            lines.append(("Age Pension", f"{compact(row['Age Pension a year'])} a year" if row["Age Pension a year"] > 0 else "none"))
        lines += [("Wealth at the start", compact(row["Wealth at start"])), ("Money first ran short", share(row["First ran short"], 0))]
        some = "" if row["Share of paths"] > 0.9995 else f"<div class='some'>On {row['Share of paths']:.0%} of paths</div>"
        tiles.append(f"<div class='stage' style='--c:{STAGE_COLOURS[row['Stage']]}'>"
                     f"<div class='name'>{escape(stage_name(plan, row['Stage'], first))}</div>"
                     f"<div class='when'>{dates}</div>{some}<dl>"
                     + "".join(f"<dt>{name}</dt><dd>{value}</dd>" for name, value in lines) + "</dl></div>")
    return f"<div class='stages' style='--n:{len(tiles)}'>{''.join(tiles)}</div>"


def stages_card(run, d):
    """The household's stages on the Outcomes page: when each comes on the two people's timeline, and its figures."""
    plan = run.plan
    targeted = has_target(plan)
    summary = once(("stages", id(run)), lambda: stage_summary(run.stages, d.outcomes))
    first = first_to_retire(plan, d.outcomes)
    with card("stages"):
        chart_title("The stages of your plan",
                    "What the household spends and lives on"
                    + (" as each of you stops work" if len(summary) > 1 else "") + ": medians across paths, today's dollars."
                    + (" With a wealth target each path has its own retirement dates; these are the middle ones." if targeted else ""))
        retire = median_retirement(plan, run.retirement_paths)
        draw_once(("life", id(run)), lambda: timeline_chart(
            plan, d.start, d.end, [(row["Stage"], stage_name(plan, row["Stage"], first), row["From"], row["To"])
                                   for row in summary.to_dict("records")], retire))
        st.html(stages_html(summary, plan, first))
        explain("**The timeline** shows each of you separately: working, not working but too young to reach super, able to "
                "reach super, and from 67 of Age Pension age (whether or not any is paid). The number above each part is your "
                "age when it starts. The last row is the household, and the columns below it have the same colours.\n\n"
                "**The stages** are the household's. *Pay before tax* is the salary, after any salary sacrifice, of whoever "
                "still works; tax is not taken off it here. *Money first ran short* counts the paths "
                "whose first unpaid bill fell in that stage, out of all paths, so the stages add up to the share that ever ran "
                "short. A shortfall can come while one of you still works, or while wealth is held in super that neither of you "
                "can reach yet.\n\n"
                "Each figure is its own median, so a column need not describe one path. A spending strategy starts at the last "
                "stage, when the second of you retires.")


# The *Each of you* table: (label, column, kind). *Affected* measures are zero on many paths, so they show the share of
# paths above zero and the median among those (ADR 0040).
OWN_MEASURES = (("Super at retirement", "Super at retirement", "money"), ("Super at the end", "Super at end", "money"),
                ("Withdrawn from super", "Withdrawn from super", "money"),
                ("Outside investments at retirement", "Outside investments at retirement", "money"),
                ("Outside investments at the end", "Outside investments at end", "money"),
                ("Pay before tax", "Take-home pay", "money"), ("Personal tax", "Personal tax assessed", "money"),
                ("Super fund tax", "Super fund tax", "money"),
                ("Division 296 tax: paths · median", "Division 296 tax", "affected"),
                ("Age Pension: paths · median", "Age Pension received", "affected"))


def age_text(age) -> str:
    """An age at retirement: whole years on a birthday, else to a tenth of a year."""
    return f"{age:.1f}".removesuffix(".0")


def own_table(plan, outcomes) -> pd.DataFrame:
    """Each person's figures side by side, medians across paths, with the joint portfolio's beside them when there is one."""
    names = owner_names(plan)
    ages = {who: outcomes[own("Retirement age", who)] for who in PEOPLE}
    works = {who: holder["employment"]["annual_salary"] > 0 for who, holder in zip(PEOPLE, holders(plan))}
    rows = [{"Measure": "Retires at age" + (" (median)" if has_target(plan) else ""),
             **{names[who]: age_text(ages[who].median()) if works[who] else "no pay" for who in PEOPLE}}]
    joint = {JOINT: ""} if joint_used(plan) else {}
    rows[0].update(joint)
    for label, column, kind in OWN_MEASURES:
        if own(column, "you") not in outcomes:
            continue  # a result saved before this figure was worked out
        show = affected if kind == "affected" else (lambda values: compact(float(values.median())))
        rows.append({"Measure": label, **{names[who]: show(outcomes[own(column, who)]) for who in PEOPLE}, **joint})
        if joint and own(column, "joint") in outcomes:
            rows[-1][JOINT] = show(outcomes[own(column, "joint")])
    return pd.DataFrame(rows)


def own_boxes(plan, outcomes, who, end, single) -> list:
    """One person's own figures over the paths in ``outcomes``, as ``(label, value, help)`` for two rows of four boxes: medians,
    or one path's figures when ``single``. ``end`` is the simulation's last day.

    Spending, shortfalls, cash, joint investments, loans and property are the household's, so none of them is here.
    """
    place = PEOPLE.index(who)
    name, middle = people_names(plan)[place], "" if single else " (median)"
    ages, days = outcomes[own("Retirement age", who)], outcomes[own("Retirement date", who)]
    day = f"{date.fromisoformat(days.iloc[0]):%d %B %Y}" if days.nunique() == 1 else None  # None: a wealth target sets it
    stops = f"the day {called(name)} {'retire' if name == 'You' else 'retires'}" + (f", {day}" if day else "")

    def money(label, measure, text):
        if own(measure, who) not in outcomes:
            return label + middle, "–", "This result was saved before this figure was worked out. Run the plan again to see it."
        return label + middle, compact(float(outcomes[own(measure, who)].median())), text

    if holders(plan)[place]["employment"]["annual_salary"] <= 0:
        retires = ("Retires at age", "No pay", f"{name} {'have' if name == 'You' else 'has'} no salary in this plan. *At retirement* "
                   f"is {day} here: from the retirement age entered, or the plan's first day if that has passed.")
    elif day:
        retires = ("Retires at age", age_text(ages.iloc[0]), f"On {day}.")
    else:
        retires = ("Retires at age (median)", age_text(ages.median()), "With a wealth target each path has its own date: on these "
                   f"paths from age {age_text(ages.min())} to {age_text(ages.max())}.")
    pension = outcomes[own("Age Pension received", who)]
    if single:
        first = outcomes[own("Age Pension first paid", who)].iloc[0]
        age_pension = ("Age Pension received", compact(float(pension.iloc[0])), f"First paid {date.fromisoformat(first):%d %B %Y}."
                       if first else f"This path never paid {called(name)} the Age Pension.")
    else:
        age_pension = ("Age Pension: paths · median", affected(pension), f"Share of the group's paths that paid {called(name)} any "
                       "Age Pension, then the median total among them.")
    taxes = outcomes[[own(tax, who) for tax in ("Personal tax assessed", "Super fund tax", "Division 296 tax")]].sum(axis=1)
    return [
        retires,
        money("Super at retirement", "Super at retirement", f"{whose(name)} super on {stops}."),
        money("Outside investments at retirement", "Outside investments at retirement",
              f"{whose(name)} own investments outside super on {stops}."),
        money("Withdrawn from super", "Withdrawn from super",
              f"Pension payments and lump sums from {called_whose(name)} super over the whole plan."),
        age_pension,
        money("Super at the end", "Super at end", f"{whose(name)} super on {end:%d %B %Y}."),
        money("Outside investments at the end", "Outside investments at end",
              f"{whose(name)} own investments outside super on {end:%d %B %Y}."),
        ("Tax (personal, fund, Division 296)", compact(float(taxes.median())),
         f"Tax assessed on {called(name)}, with the Medicare levy and the tax on half of any joint income, plus the tax inside "
         f"{called_whose(name)} super fund and Division 296 tax, over the whole plan"
         + ("." if single else "; the median of those path totals."))]


def owner_columns(series: pd.DataFrame, view: str = charts.BY_PERSON) -> pd.DataFrame:
    """Month-end balances by whose they are, from a couple's per-owner series: cash, any offset account, then each person's
    and the joint ones, or each account of theirs under the ledger's name for it (``charts.BY_BOTH``)."""
    shared = {"cash": series["Cash"], **({OFFSET_ACCOUNT: series[OFFSET_ACCOUNT]} if OFFSET_ACCOUNT in series else {})}
    outside = {who: series[own("Outside investments", who)] for who in (*PEOPLE, "joint")}
    inside = {who: series[own("Super", who)] for who in PEOPLE}
    if view == charts.BY_PERSON:
        return pd.DataFrame({**shared, **{who: outside[who] + inside[who] for who in PEOPLE}, "joint": outside["joint"]})
    pension = {who: series[own("Pension account", who)] for who in PEOPLE}
    each = {**{f"outside_investments_{who}": values for who, values in outside.items()},
            **{f"accumulation_{who}": inside[who] - pension[who] for who in PEOPLE},
            **{f"pension_{who}": pension[who] for who in PEOPLE}}
    return pd.DataFrame({**shared, **{column: each[column] for column in SPLIT_COLOURS}})


def owner_chart(series: pd.DataFrame, plan, view=charts.BY_PERSON, height=MEDIUM):
    """Stacked median balances at each month end, by owner or by each owner's accounts."""
    middle = owner_columns(series, view).assign(Date=series["Date"]).groupby("Date").median().reset_index()
    bands = {"cash": ("Shared cash", OWNER_COLOURS["cash"]), OFFSET_ACCOUNT: OFFSET_COLOUR}
    if view == charts.BY_PERSON:
        bands.update({who: (name, OWNER_COLOURS[who]) for who, name in owner_names(plan).items()})
    else:
        bands.update(charts.own_accounts(plan))
    # The two people and their cash are always shown; anything else only when it holds something.
    bands = {who: band for who, band in bands.items()
             if who == "cash" or who in PEOPLE or (who in middle and middle[who].max() > 0.5)}
    names = [name for name, _ in bands.values()]
    long = middle.melt("Date", value_vars=list(bands), var_name="who", value_name="Balance")
    long["Owner"] = long["who"].map(dict(zip(bands, names)))
    long["order"] = long["who"].map(list(bands).index)
    long = charts.add_age(long)
    chart, _ = charts.toggle(alt.Chart(long).mark_area(stroke=SURFACE, strokeWidth=1).encode(
        x=alt.X("Date:T", title=None, axis=charts.year_axis(long)),
        y=alt.Y("Balance:Q", stack="zero", title="Median balance, today's dollars", axis=charts.money_axis()),
        color=alt.Color("Owner:N", sort=names, scale=alt.Scale(domain=names, range=[colour for _, colour in bands.values()]),
                        **charts.wrapped_legend(names)),
        order=alt.Order("order:Q"),
        tooltip=[alt.Tooltip("Date:T", format="%b %Y"), *charts.age_tooltip(long), "Owner:N",
                 alt.Tooltip("Balance:Q", format="$,.0f")]).properties(height=height), "Owner", names, "owners")
    return charts.zoomable(chart)


@st.fragment
def each_of_you_tab(run, d):
    """Each person's own super, investments, tax and Age Pension, side by side."""
    plan, outcomes = run.plan, d.outcomes
    names = people_names(plan)
    with card("own"):
        chart_title("Each of you", f"Your own figures over the {years_text((d.end - d.start).days / 365.25)} simulated: medians "
                                   f"across the {plural(len(outcomes), 'path')}, today's dollars.")
        table = once(("own_table", id(run)), lambda: own_table(plan, outcomes))
        st.dataframe(table, hide_index=True, width="stretch", height=fit(table), column_config={
            "Measure": st.column_config.TextColumn("Measure", pinned=True, width="medium"),
            **{name: st.column_config.TextColumn(alignment="right") for name in table.columns[1:]}})
        explain("*At retirement* is the day that person retires, or the plan's first day for someone who already has."
                + (" Joint investments are shown on the day the second of you retires." if joint_used(plan) else "")
                + " Shared cash and any offset account are left out. "
                "Totals run from the plan's start to its end. *Pay before tax* is salary after any salary sacrifice. "
                "*Personal tax* includes tax on each person's own investments and "
                "on half of any joint income, the Medicare levy and Division 293. The seniors offset, the Medicare levy "
                "reduction and the surcharge look at the two of you together, so one person's tax can depend on the other's "
                "income. *Age Pension* and *Division 296* are zero on many paths, so they show the share of paths above zero "
                "and the median among those.")
    if run.path_series is not None and "Cash" in run.path_series:
        with card("owners"):
            chart_title("Who holds what", "Median month-end balances: what each of you holds, joint investments and the "
                                          "household's cash"
                                          + ("." if OFFSET_ACCOUNT not in run.path_series else
                                             " and offset accounts." if len(offset_loans(plan)) > 1 else " and offset account."))
            views = (charts.BY_PERSON, charts.BY_BOTH)
            view = st.segmented_control("Split", views, required=True, label_visibility="collapsed",
                                        key=sticky_choice("owner_view", views))
            draw_once(("owners", id(run), view), lambda: owner_chart(run.path_series, plan, view))
            explain("Each median is taken on its own, so the stack need not equal the median of total wealth. It moves for three "
                    "reasons: what each of you saves goes to your own portfolio, money is drawn from the portfolios in "
                    "proportion to their size, and the mixes can differ. "
                    f"{whose(names[0])} and {called_whose(names[1])} balances matter most for tax and for super: only the person whose "
                    "super it is, and only from the day they can reach it, can draw on it. Loans, property and the home are "
                    "not shown here.")


def stage_dates_text(plan) -> str:
    """Each person's retirement in words, for the plan in brief."""
    parts = []
    for holder, name in zip(holders(plan), people_names(plan)):
        born, (earliest, latest) = holder["person"]["date_of_birth"], retirement_window(holder)
        when = birthday(born, latest)
        verb = "retire" if name == "You" else "retires"
        if not holder["employment"]["annual_salary"]:
            parts.append(f"{name} {'have' if name == 'You' else 'has'} no pay")
        elif holder["person"].get("retire_at_wealth"):
            measure = "total" if holder["person"].get("retire_at_wealth_measure", "total") == "total" else "spendable"
            parts.append(f"{name} {verb} the day after the household's {measure} wealth first reaches "
                         f"**\\${holder['person']['retire_at_wealth']:,.0f}** in today's dollars"
                         + (f", not before age {earliest}" if earliest else "") + f", and on {when:%d %B %Y} (age {latest}) "
                         "at the latest")
        else:
            parts.append(f"{name} {verb} on {when:%d %B %Y} (age {latest})")
    return ". ".join(parts) + "."
