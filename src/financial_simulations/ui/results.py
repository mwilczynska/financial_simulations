"""What every results page shares: the run's derived frames, the portfolio and strategy pickers and the
plan-in-brief text."""

from datetime import date
from functools import cached_property

import pandas as pd
import streamlit as st

from financial_simulations.retirement.couples import PEOPLE, named, own
from financial_simulations.retirement.flows import fold_tax_columns, median_retirement, milestones, path_retirement
from financial_simulations.retirement.outcomes import (full_age_pension_by_year, path_groups, path_outcomes,
                                                       retirement_ages, state_shares, yearly_states)
from financial_simulations.retirement.plan import (called_whose, has_target, holders, is_are, is_couple, offset_loans,
                                                   people_names, retirement_window)
from financial_simulations.retirement.strategy_results import STRATEGY_NAMES
from financial_simulations.rules.au.age_pension import maximum_rate
from financial_simulations.rules.au.parameters import load_ruleset
from financial_simulations.rules.au.superannuation import access_date, age_on, birthday
from financial_simulations.ui.state import key, sticky_choice
from financial_simulations.ui.theme import empty_state, page_title


class Derived:
    """One result's outcome tiers, yearly states, path groups and life events.

    Each table is worked out the first time a page asks for it, so a page pays only for what it shows: the Compare
    page needs every compared result's outcome tiers but not its yearly states or path groups.
    """

    def __init__(self, run):
        self.run = run  # held, so ``id(run)`` stays this result's own while its tables are kept
        daily = run.result.daily
        self.couple = is_couple(run.plan)
        self.births = [date.fromisoformat(holder["person"]["date_of_birth"]) for holder in holders(run.plan)]
        self.born = self.births[0]
        self.start, self.end = daily.index[0].date(), daily.index[-1].date()
        self.end_ages = [age_on(born, self.end) for born in self.births]
        # The age the horizon is judged by: the younger person's, who has the longest still to live.
        self.end_age = min(self.end_ages)
        self.start_wealth = float(daily["total"].iloc[0])

    @cached_property
    def full_rate(self):
        return full_age_pension_by_year(self.run.plan)

    @cached_property
    def outcomes(self):
        return path_outcomes(self.run.retirement_paths, self.run.retirement_annual, self.full_rate)

    @cached_property
    def states(self):
        return yearly_states(self.outcomes, self.run.retirement_annual, self.full_rate)

    @cached_property
    def shares(self):
        return state_shares(self.states)

    @cached_property
    def groups(self):
        return path_groups(self.outcomes)

    @cached_property
    def annual(self):
        return fold_tax_columns(self.run.retirement_annual)

    @cached_property
    def marks(self):
        # With a wealth target the retirement date differs by path: the marker is the paths' median (ADR 0063).
        return milestones(self.run.plan, self.start, self.end,
                          median_retirement(self.run.plan, self.run.retirement_paths), typical=True)

    @cached_property
    def retirement(self):
        """When the paths retired, for one person's wealth target; ``retirements`` has a couple's."""
        return None if self.couple else retirement_ages(self.run.plan, self.run.retirement_paths)

    @cached_property
    def retirements(self):
        """``{name: when the paths retired}`` for each person who retires at a wealth target."""
        found = {name: retirement_ages(self.run.plan, self.run.retirement_paths, who)
                 for who, name in zip(PEOPLE, people_names(self.run.plan))}
        return {name: summary for name, summary in found.items() if summary is not None}

    @cached_property
    def pension_from(self):
        """The first day anyone is of Age Pension age."""
        return min(birthday(born.isoformat(), load_ruleset("2026-27")["age_pension_age"]) for born in self.births)

    @cached_property
    def all_access(self):
        """For a couple, the day on which both could reach super, by outcome row: it follows each path's retirements."""
        rules, latest = load_ruleset("2026-27"), None
        for who, born in zip(PEOPLE, self.births):
            retired = self.outcomes[own("Retirement date", who)]
            days = retired.map({day: pd.Timestamp(access_date(born, rules, date.fromisoformat(day))) for day in retired.unique()})
            latest = days if latest is None else latest.where(latest >= days, days)
        return latest

    @cached_property
    def pension_limits(self) -> tuple:
        """(assets for a full Age Pension, assets at which a part pension ends) this year, as Markdown for this household."""
        rules, owner = load_ruleset("2026-27"), self.run.plan["person"]["homeowner"]
        kind = "homeowner" if owner else "non_homeowner"
        limit = rules["couple_age_pension_limits"][kind] if self.couple else rules["age_pension_assets_test"][kind]
        most = maximum_rate(rules, couple=self.couple) * (2 if self.couple else 1)
        cut_off = round(limit + most / rules["age_pension_assets_test"]["taper_per_1000"] * 1000, -3)
        who = ("a couple who own their home" if owner else "a couple who rent") if self.couple else (
            "a homeowner" if owner else "someone who rents")
        return f"\\${limit:,.0f} for {who}", f"\\${cut_off:,.0f}"

    def ages_at_end(self) -> str:
        """The household's ages at the horizon: "age 93", or "Alex is 103 and Sam is 101"."""
        if not self.couple:
            return f"age {self.end_age}"
        return " and ".join(f"{is_are(name)} {age}" for name, age in zip(people_names(self.run.plan), self.end_ages))

    def named(self, column: str) -> str:
        return named(self.run.plan, column)


def derived(run):
    """The ``Derived`` tables of one result, kept until the results change."""
    cache = st.session_state.setdefault("derived", {})
    if id(run) not in cache:
        cache[id(run)] = Derived(run)
    return cache[id(run)]


def path_marks(run, d, result):
    """The life-event markers for one path: its own retirement date when a wealth target set it (ADR 0063)."""
    if not has_target(run.plan) or result.retirement_date is None:
        return d.marks
    return milestones(run.plan, d.start, d.end, path_retirement(run.plan, result))


def no_results(title):
    page_title(title)
    empty_state("No results yet", "Press <b style='display:inline;font-size:inherit'>Run plan</b> to simulate your plan "
                                  "across many market paths.")


def compared_portfolios(run) -> dict:
    """Each compared portfolio's first-strategy run by name (ADR 0064); one entry for a plan with one portfolio."""
    return getattr(run, "variants", None) or {run.portfolio: run}


def header(run, title, subtitle, strategies=True):
    """The page title and, when portfolios or strategies are compared, their pickers. Returns the chosen run.

    The two choices are shared by every page. ``strategies=False`` is for a page about the portfolio alone.
    """
    variants = compared_portfolios(run)
    rules = list(run.strategies or {run.rule: run}) if strategies else []
    if len(variants) == 1 and len(rules) <= 1:
        page_title(title, subtitle)
        return run
    left, right = st.columns([1.6, 1], vertical_alignment="center")
    with left:
        page_title(title, subtitle)
    with right:
        if len(variants) > 1:
            names = list(variants)
            name = st.segmented_control("Portfolio", names, required=True, width="stretch",
                                        key=sticky_choice("portfolio_pick", names, names[0]))
            run = variants[name or names[0]]
        if len(rules) > 1:
            chosen = st.segmented_control("Spending strategy", rules, format_func=STRATEGY_NAMES.get, required=True,
                                          key=sticky_choice("strategy_pick", rules, rules[0]), width="stretch")
            run = run.strategies[chosen or rules[0]]
    return run


def spending_words(plan, date_words) -> tuple:
    """(how retirement spending starts, how the strategy then changes it, its limits), as Markdown."""
    spending = plan["spending"]
    cpi, real = plan["assumptions"]["cpi_annual"], spending["real_change"]
    growth = f"rising with inflation at {cpi:.1%}" + (f" and {real:+.1%} a year in real terms" if real else "")
    start = {"same": f"the same level as now, **\\${spending['annual']:,.0f} a year**",
             "amount": f"**\\${spending['retirement_annual']:,.0f} a year**",
             "percent": f"**{spending['retirement_percent']:.1%} of your total wealth** on {date_words}"}[spending["retirement"]]
    rule = spending["rule"]
    if rule == "fixed":
        how = f"Then it keeps the same buying power, {growth} each 1 July, whatever markets do."
    elif rule == "guyton_klinger":
        how = (f"Then each 1 July the **Guyton–Klinger guardrails** apply: after a losing year the inflation rise is "
               f"skipped if your withdrawal rate is above its start; if the rate drifts more than "
               f"{spending['guardrail_band']:.0%} above its start spending is cut {spending['guardrail_step']:.0%}, and "
               f"more than {spending['guardrail_band']:.0%} below it spending is raised {spending['guardrail_step']:.0%}.")
    elif rule == "vanguard":
        how = (f"Then each 1 July the **Vanguard ceiling and floor** rule aims for the starting rate of your current "
               f"wealth, with each year's change limited to +{spending['ceiling']:.1%} and −{spending['floor']:.1%} "
               "after inflation.")
    else:
        how = "Then each 1 July spending is reset to the **same percentage of your total wealth**."
    bounds = []
    if rule != "fixed" and spending["minimum"]:
        bounds.append(f"never below \\${spending['minimum']:,.0f}")
    if rule != "fixed" and spending["maximum"]:
        bounds.append(f"never above \\${spending['maximum']:,.0f}")
    return start, how, (f" Limits: {' and '.join(bounds)} a year (today's dollars, rising with inflation)." if bounds else "")


LOANS = {"mortgage": "your home loan", "investment_property": "your investment loan"}


def offset_words(plan):
    """The offset accounts' place in the order that retirement's bills are paid from, for those that are spent: before
    investments, the investment loan's first."""
    spent = [section for section in reversed(offset_loans(plan)) if plan[section].get("offset_in_retirement") != "keep"]
    return "".join(f"the offset account on {LOANS[section]}, then " for section in spent)


def offset_kept(plan):
    """What to add about offset accounts that bills reach last, once someone has retired."""
    kept = [LOANS[section] for section in offset_loans(plan) if plan[section].get("offset_in_retirement") == "keep"]
    if not kept:
        return ""
    return ((" From the day the first of you retires" if is_couple(plan) else " In retirement")
            + (f" the offset account is kept against {kept[0]} and pays" if len(kept) == 1 else
               " the offset accounts are kept against your loans and pay") + " only when nothing else can.")


def couple_strategy_text(plan):
    """``strategy_text`` for a couple: when each retires, the three spending amounts and where the money comes from."""
    from financial_simulations.ui.people import stage_dates_text

    spending, rules = plan["spending"], load_ruleset("2026-27")
    start, how, bounds = spending_words(plan, "the day the second of you retires")
    between = (f"\\${spending['one_retired_annual']:,.0f} a year" if spending["one_retired"] == "amount" else "the same as now")
    supers = []
    for holder, name in zip(holders(plan), people_names(plan)):
        born = holder["person"]["date_of_birth"]
        access = access_date(born, rules, birthday(born, retirement_window(holder)[1]))
        pension = int(holder["pension"]["start_age"])
        supers.append(f"{called_whose(name)} from {access:%d %B %Y}"
                      + (f" (as a pension from {max(birthday(born, pension), access):%d %B %Y})" if pension else ""))
    both = sum(holder["employment"]["annual_salary"] > 0 for holder in holders(plan)) == 2
    return (f"{stage_dates_text(plan)}\n\n**Spending** is \\${spending['annual']:,.0f} a year now"
            + (f", {between} while one of you still works," if both else "")
            + f" and, once you have both retired, starts at {start}. {how}{bounds}"
            + f"\n\n**Where it comes from:** pay and cash first, then {offset_words(plan)}your outside investments (every "
              "portfolio in proportion to its size, selling the holdings with the smallest taxable gain first, with capital gains tax), then super: "
            + ", and ".join(supers) + ". Dates are for the latest retirement ages." + offset_kept(plan)
            + " From 67 the means-tested Age Pension adds income to each of you when what you hold together is low enough.")


def strategy_text(plan):
    """A plain statement of how retirement spending is set and paid."""
    if is_couple(plan):
        return couple_strategy_text(plan)
    person = plan["person"]
    born = date.fromisoformat(person["date_of_birth"])
    earliest, latest = retirement_window(plan)
    retire = birthday(born.isoformat(), latest)
    access = access_date(born.isoformat(), load_ruleset("2026-27"), retire)
    start, how, bounds = spending_words(plan, "your retirement date")
    pension = int(plan["pension"]["start_age"])
    when = f"You retire on {retire:%d %B %Y} (age {latest})."
    if person.get("retire_at_wealth"):
        measure = "total wealth" if person.get("retire_at_wealth_measure", "total") == "total" else "spendable wealth"
        both = person.get("retire_at_wealth_rule", "either") == "both"
        when = (f"You retire the day after your {measure} first reaches **\\${person['retire_at_wealth']:,.0f}** in "
                "today's dollars"
                + (f", not before your planned retirement age of {earliest}" if both
                   else f", not before age {earliest}" if earliest else "")
                + f", and on {retire:%d %B %Y} (age {latest}) at the latest. Each market path has its "
                "own retirement date; the dates below are for retiring at the latest age.")
    return (f"{when} Retirement spending starts at {start}. {how}"
            + bounds + f"\n\n**Where it comes from:** cash first, then {offset_words(plan)}your outside investments (selling "
            f"the holdings with the smallest taxable gain first, with capital gains tax), then super from {access:%d %B %Y}"
            + (f", with your super moved into an account-based pension on "
               f"{max(birthday(born.isoformat(), pension), access):%d %B %Y} paying at least the legal minimum"
               if pension else "")
            + f".{offset_kept(plan)} From 67 the means-tested Age Pension adds income when your assets and income are low enough.")


def kept_tabs(name, labels):
    """Tracked tabs whose open tab survives a visit to another page. Only the open tab should be drawn."""
    widget = key(name)
    st.session_state.setdefault("_sticky", set()).add(widget)
    if st.session_state.get(widget) not in labels:
        st.session_state.pop(widget, None)
    return st.tabs(labels, key=widget, on_change="rerun")
