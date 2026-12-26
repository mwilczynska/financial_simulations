"""Results about a couple: each person's own figures and the stages of their life together (ADR 0072).

The app and the PNG plots share this module. A couple's results name people by place, ``you`` and ``partner``, so that
files do not depend on the names in a plan; ``named`` puts the plan's names in for display.

**Stages.** A path is cut at the household's two retirement dates: while both work (or the only earner does), while one
has retired and the other works, and once nobody works. A stage that a path does not have (both retire on one day, or
one had retired before the start) is left out of that path.
"""

from datetime import date, timedelta

import numpy as np
import pandas as pd

from financial_simulations.retirement.ledger import OWNERS
from financial_simulations.retirement.plan import called_whose, holders, is_couple, people_names, retirement_window, whose
from financial_simulations.rules.au.parameters import load_ruleset
from financial_simulations.rules.au.superannuation import access_date, age_on, birthday, exact_age


PEOPLE = OWNERS[:2]
# The first stage by how many of the two have a salary, then the two that follow. A couple with one earner has no
# *One retired* stage: they go from one working to nobody working.
OPENING = {2: "Both working", 1: "One working", 0: "Before retirement"}
STAGES = (*OPENING.values(), "One retired", "Both retired")
JOINT = "Joint"
# One person's life on a timeline, in order.
PHASES = ("Working", "Not working, before super", "Super can be reached", "Age Pension age")


def own(measure: str, who: str) -> str:
    """The column of a couple's results that holds ``who``'s part of a measure, such as ``Retirement age: you``."""
    return f"{measure}: {who}"


def owner_names(plan: dict) -> dict:
    """What each owner is called on screen: the two people's names, and the joint portfolio."""
    return {**dict(zip(PEOPLE, people_names(plan))), "joint": JOINT}


def named(plan: dict, column: str) -> str:
    """A result's column for display: ``Super: partner`` becomes ``Sam's super``; a household one stays as it is."""
    measure, _, who = column.rpartition(": ")
    if who not in OWNERS or not is_couple(plan):
        return column
    if who == "joint":
        return f"{JOINT} {measure[0].lower() + measure[1:]}"
    if "the wealth target" in measure:  # the target is theirs, not the paths that reached it
        return measure.replace("the wealth target", f"{called_whose(owner_names(plan)[who])} wealth target")
    return f"{whose(owner_names(plan)[who])} {measure[0].lower() + measure[1:]}"


def verb(name: str, you: str, other: str) -> str:
    """``name`` with its verb: "You retire", "Sam retires"."""
    return f"{name} {you if name == 'You' else other}"


# ------------------------------------------------------------------ each path


def earner_count(plan: dict) -> int:
    return sum(holder["employment"]["annual_salary"] > 0 for holder in holders(plan))


def stage_dates(plan: dict, result, first: date, last: date) -> list:
    """``(stage, first day, last day)`` for one path's ledger, over the days it has."""
    after, count = last + timedelta(days=1), earner_count(plan)

    def within(day):
        return after if day is None else min(max(day, first), after)

    done = within(result.household_retired)
    leaving = (result.retirement_date, result.partner_retirement_date)
    one = min(done, *(within(day) for day in leaving)) if count == 2 else done
    cuts = ((OPENING[count], first, one), (STAGES[3], one, done), (STAGES[4], done, after))
    return [(stage, begin, end - timedelta(days=1)) for stage, begin, end in cuts if end > begin]


def stage_rows(path: int, plan: dict, result, daily: pd.DataFrame) -> list:
    """One path's stages, each with its length and its money a year, in today's dollars (``daily`` is deflated).

    Spending is paid monthly and pay fortnightly, so a year of them is twelve months' or 26 paydays' worth of the
    stage's payments; a short stage can hold a payment more or less than its length. Other flows are divided by the
    stage's years. *Drawn from savings* is what a year took from the household's own money: spending, tax, interest and
    housing and property costs, less pay, the Age Pension and rent. It is negative while the household is still saving.
    """
    first, last = daily.index[0].date(), daily.index[-1].date()
    columns = {name: daily[name].to_numpy() for name in (
        "spending_paid", "salary", "salary_you", "salary_partner", "age_pension", "tax_paid", "division_296", "shortfall",
        "mortgage_interest", "home_costs", "rent_paid", "property_costs", "property_interest", "rent", "total", "spendable")}
    short = np.flatnonzero(columns["shortfall"] > 0)
    month_starts = daily.index.day.to_numpy() == 1
    month_starts[0] = True  # spending is also scheduled on the first day of the run
    rows = []
    for stage, begin, end in stage_dates(plan, result, first, last):
        a, b = (begin - first).days, (end - first).days + 1
        years = (b - a) / 365.25
        flow = {name: float(values[a:b].sum()) / years for name, values in columns.items() if name not in ("total", "spendable")}
        flow["spending_paid"] *= years * 12 / max(1, int(month_starts[a:b].sum()))
        for who in PEOPLE:
            paydays = int((columns[f"salary_{who}"][a:b] > 0).sum())
            flow[f"salary_{who}"] *= years * 26 / max(1, paydays)
        flow["salary"] = flow["salary_you"] + flow["salary_partner"]
        tax = flow["tax_paid"] + flow["division_296"]
        housing = (flow["mortgage_interest"] + flow["home_costs"] + flow["rent_paid"] + flow["property_costs"]
                   + flow["property_interest"])
        rows.append({
            "Path": path, "Stage": stage, "From": begin.isoformat(), "To": end.isoformat(), "Years": years,
            "Spending a year": flow["spending_paid"], "Pay a year": flow["salary"], own("Pay a year", "you"): flow["salary_you"],
            own("Pay a year", "partner"): flow["salary_partner"], "Age Pension a year": flow["age_pension"],
            "Tax a year": tax, "Drawn from savings a year": (flow["spending_paid"] + tax + housing - flow["salary"]
                                                             - flow["age_pension"] - flow["rent"]),
            "Wealth at start": float(columns["total"][a - 1] if a else columns["total"][0]),
            "Wealth at end": float(columns["total"][b - 1]),
            "Spendable wealth at start": float(columns["spendable"][a - 1] if a else columns["spendable"][0]),
            "First ran short": bool(len(short) and a <= short[0] < b)})
    return rows


def person_outcome(result, plan: dict, daily: pd.DataFrame, cpi_step) -> dict:
    """Each person's own figures on one path, in today's dollars: when they retire and reach super, and their super, outside
    investments, pay, tax and Age Pension. A joint portfolio's are among them, at retirement on the day the household retires.
    ``cpi_step`` gives a financial year's price step (``real.year_deflator``)."""
    start = daily.index[0].date()
    out = {"Household retirement date": max(start, result.household_retired).isoformat() if result.household_retired else ""}
    dates = daily.index.date
    joint = daily["outside_investments_joint"].to_numpy() if "outside_investments_joint" in daily else np.zeros(len(daily))

    def at_close(day, balance):
        """A balance at the close of a day, or nothing when the path ends before it."""
        return float(balance[np.searchsorted(dates, day, side="right") - 1]) if day <= dates[-1] else np.nan

    for who, holder, annual, when in zip(PEOPLE, holders(plan), (result.annual, result.partner_annual),
                                         (result.retirement_date, result.partner_retirement_date)):
        born = holder["person"]["date_of_birth"]
        retired = max(start, when)
        own_super = daily[f"accumulation_{who}"].to_numpy() + daily[f"pension_{who}"].to_numpy()
        own_outside = daily[f"outside_investments_{who}"].to_numpy()
        paid = np.flatnonzero(daily[f"age_pension_{who}"].to_numpy() > 0)
        drawn = daily[f"pension_payments_{who}"].to_numpy() + daily[f"lump_sums_{who}"].to_numpy()
        out.update({
            own("Retirement date", who): retired.isoformat(), own("Retirement age", who): exact_age(born, retired),
            own("Super at retirement", who): at_close(retired, own_super),
            own("Super at end", who): float(own_super[-1]),
            own("Outside investments at retirement", who): at_close(retired, own_outside),
            own("Outside investments at end", who): float(own_outside[-1]),
            own("Take-home pay", who): float(daily[f"salary_{who}"].sum()),
            own("Personal tax assessed", who): float(sum((year["assessment"].net_tax + year["assessment"].division_293_tax)
                                                         / cpi_step(int(year["financial_year"][:4]) + 1) for year in annual)),
            own("Super fund tax", who): float(daily[f"fund_tax_{who}"].sum()),
            own("Division 296 tax", who): float(daily[f"division_296_{who}"].sum()),
            own("Withdrawn from super", who): float(drawn.sum()),
            own("Age Pension received", who): float(daily[f"age_pension_{who}"].sum()),
            own("Age Pension first paid", who): str(dates[paid[0]]) if len(paid) else ""})
    household = out["Household retirement date"]
    out[own("Outside investments at retirement", "joint")] = at_close(date.fromisoformat(household), joint) if household else np.nan
    out[own("Outside investments at end", "joint")] = float(joint[-1])
    first = min(out[own("Retirement date", who)] for who in PEOPLE)
    out["Wealth at first retirement"] = at_close(date.fromisoformat(first), daily["total"].to_numpy())
    return out


# ------------------------------------------------------------------ across paths


def stage_order(stages: pd.DataFrame) -> list:
    """The stages any path has, in the order they come."""
    present = set(stages["Stage"])
    return [stage for stage in STAGES if stage in present]


def stage_summary(stages: pd.DataFrame, outcomes: pd.DataFrame) -> pd.DataFrame:
    """One row per stage across the calculated paths: the median start, end, length and money a year among the paths
    that have the stage, the share of all paths that have it, and the share whose money first ran short in it."""
    paths = set(outcomes["Path"])
    stages = stages.loc[stages["Path"].isin(paths)]
    rows = []
    for stage in stage_order(stages):
        part = stages.loc[stages["Stage"] == stage]
        middle = lambda column: float(part[column].median())
        dates = {column: pd.to_datetime(part[column]) for column in ("From", "To")}
        rows.append({"Stage": stage, "Paths": len(part), "Share of paths": len(part) / len(paths),
                     "From": dates["From"].sort_values().iloc[(len(part) - 1) // 2],
                     "To": dates["To"].sort_values().iloc[(len(part) - 1) // 2],
                     "One start": part["From"].nunique() == 1, "One end": part["To"].nunique() == 1,
                     **{column: middle(column) for column in (
                         "Years", "Spending a year", "Pay a year", own("Pay a year", "you"), own("Pay a year", "partner"),
                         "Age Pension a year", "Tax a year", "Drawn from savings a year", "Wealth at start", "Wealth at end")},
                     "Paths that first ran short": int(part["First ran short"].sum()),
                     "First ran short": float(part["First ran short"].sum()) / len(paths)})
    return pd.DataFrame(rows)


def first_to_retire(plan: dict, outcomes: pd.DataFrame) -> str | None:
    """Who retires first when it is the same person on every path (``you`` or ``partner``), else None."""
    if earner_count(plan) < 2:
        return None
    you, partner = (outcomes[own("Retirement date", who)] for who in PEOPLE)
    return "you" if (you < partner).all() else "partner" if (partner < you).all() else None


def life_events(plan: dict, start: date, end: date, retire: dict | None = None) -> pd.DataFrame:
    """Each person's working life, super and Age Pension age as spans of dates, for a timeline.

    Rows are ``Person`` (name), ``Phase`` (``PHASES``), ``From``, ``To`` and the ages at both. Someone still working
    past an age when super or the Age Pension opens is shown as working. *Age Pension age* is from 67, whether or not
    any is paid. ``retire`` gives retirement dates by person where they are not the plan's latest ones, such as the
    medians across paths.
    """
    rules = load_ruleset("2026-27")
    rows = []
    for who, holder, name in zip(PEOPLE, holders(plan), people_names(plan)):
        born = date.fromisoformat(holder["person"]["date_of_birth"])
        retired = (retire or {}).get(who) or birthday(born, retirement_window(holder)[1])
        access = access_date(born, rules, retired)
        pension = birthday(born, rules["age_pension_age"])
        done = retired if holder["employment"]["annual_salary"] > 0 else start
        reached = start
        for phase, finish in zip(PHASES, (done, access, pension, end)):
            finish = min(finish, end)
            if finish > reached:
                rows.append({"Person": name, "Phase": phase, "From": pd.Timestamp(reached), "To": pd.Timestamp(finish),
                             "Age from": age_on(born, reached), "Age to": age_on(born, finish)})
                reached = finish
    return pd.DataFrame(rows, columns=["Person", "Phase", "From", "To", "Age from", "Age to"])
