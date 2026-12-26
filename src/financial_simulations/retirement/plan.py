"""A single editable plan file: every input a person sets, validated, importable and exportable.

A plan is a plain nested dictionary that round-trips through TOML or JSON.
``normalize_plan`` fills defaults and reports the field path of every problem,
so the browser form, the command line and hand-edited files all share one
format. ``build_inputs`` turns a valid plan into ledger inputs: a market path,
a ``LedgerScenario`` and projected rule sets.

The planner loads ticker histories from local processed data and the local
store of downloaded tickers. ``market.currency`` says which currency returns
are measured in: AUD converts US-dollar histories with the AUDUSD rate; USD
converts Australian-dollar histories and applies the US-dollar returns to the
Australian-dollar ledger as a stated proxy (ADR 0061).

A plan is for one person or a couple (ADR 0070). The second person's sections sit under ``partner`` with the same names
and fields as the first person's, so a function about one person takes the *holder* of those sections: the plan itself
for the first person, ``plan["partner"]`` for the second (``holders``). Household sections exist once.
"""

from dataclasses import replace
from datetime import date, timedelta
from functools import lru_cache
from importlib.resources import files
import json
from math import isfinite
import re
import tomllib

import numpy as np
import pandas as pd

from financial_simulations.dates import as_date
from financial_simulations.data.plan_markets import CURRENCIES, plan_markets, ticker_name
from financial_simulations.markets.calendar import observation_calendar, observations_per_year
from financial_simulations.markets.path import MarketPath
from financial_simulations.retirement.ledger import (AssetIncome, Employment, Home, InvestmentProperty,
                                                     JointPortfolio, LedgerScenario, Mortgage, OpeningYear, Parcel, Partner,
                                                     Pension, Person, SpendingRule, WealthTarget)
from financial_simulations.rules.au.parameters import financial_year_of, load_ruleset
from financial_simulations.rules.au.projection import ProjectionAssumptions, project_rulesets
from financial_simulations.rules.au.age_pension import maximum_rate
from financial_simulations.rules.au.superannuation import access_date, add_business_days, birthday


SCHEMA_VERSION = 5
# Version 2 had one spending.rule; version 3 lists the strategies to compare in spending.compare (ADR 0043). Version 4
# adds market.currency, downloaded tickers and franking (ADR 0061); earlier files measured returns in USD. Version 5
# adds a partner and a joint portfolio (ADR 0070); earlier files are for one person. All read.
READABLE_VERSIONS = (2, 3, 4, 5)
RULES_START = date(2026, 7, 1)
REBALANCE = ("annual", "none")
SAVING = ("surplus", "fixed")
SPENDING_RULES = ("fixed", "guyton_klinger", "vanguard", "percent")
RETIREMENT_START = ("same", "amount", "percent")
WEALTH_MEASURES = ("total", "spendable")
# How a wealth target and the planned retirement age combine (ADR 0066): retire at whichever comes first, or only
# once both have been reached.
RETIREMENT_RULES = ("either", "both")
# What becomes of an offset account in retirement, from a couple's first retirement (ADR 0074): bills are paid from it
# first, or it is kept against its loan and pays only when nothing else can.
OFFSET_USES = ("spend", "keep")
# The sections of a plan whose loan can have an offset account, with the field that holds what is owed (ADR 0076).
OFFSET_LOANS = {"mortgage": "balance", "investment_property": "loan"}
# Portfolios compared on the same market paths (ADR 0064): the plan's own and up to five others, each drawn in its
# own colour. The plan's own is called ``plan.portfolio_name``.
MAX_PORTFOLIOS = 6
PORTFOLIO_NAME = "Current"
PORTFOLIO_NAME_LENGTH = 30
# Share of an investment property's rent kept after vacancy and management (engineering judgement, ADR 0054).
RENT_KEPT = 0.90
# What the two people are called until they are given names, and the longest name (it labels chart lines and columns).
PEOPLE_NAMES = ("You", "Partner")
PERSON_NAME_LENGTH = 16
# Household spending from the first retirement of a couple until the second: as before, or a different amount.
ONE_RETIRED = ("same", "amount")
# A partner's or joint portfolio can hold the first person's mix ("same") or its own.
OWN_REBALANCE = ("same", *REBALANCE)
# A couple's spare cash is invested once there is this much of it (ADR 0070). A single plan invests any amount.
COUPLE_MINIMUM_INVESTMENT = 500.0


class PlanError(ValueError):
    """Every problem found in a plan, each prefixed with its field path."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))

    def __reduce__(self):  # keep the problem list intact across worker processes
        return PlanError, (self.problems,)


# Year-to-date amounts for the start's financial year, before the start date (ADR 0036). prior_year_tax is last
# year's assessed tax still to settle (negative for a refund), due on 31 October or at the start if later.
YEAR_TO_DATE = ("labour_income", "salary_sacrifice", "payg_withheld", "concessional_contributions",
                "non_concessional_contributions", "other_taxable_income", "franked_dividends", "franking_credits",
                "age_pension", "pending_employer_contributions", "prior_year_tax")


# ------------------------------------------------------------------ one person or two


def is_couple(plan: dict) -> bool:
    return bool(plan.get("partner", {}).get("included"))


def offset_loans(plan: dict) -> tuple:
    """The sections (``OFFSET_LOANS``) whose loan has an offset account in use, the home loan's first."""
    return tuple(section for section, owed in OFFSET_LOANS.items() for loan in [plan.get(section, {})]
                 if loan.get(owed, 0) > 0 and (loan.get("offset_balance", 0) > 0 or loan.get("offset_share", 0) > 0))


def has_offset(plan: dict) -> bool:
    """Whether any loan has an offset account in use (ADRs 0074 and 0076)."""
    return bool(offset_loans(plan))


def holders(plan: dict) -> tuple:
    """Whoever holds a person's sections (person, employment, outside, super, pension, year_to_date): the plan itself,
    then the partner's table for a couple."""
    return (plan, plan["partner"]) if is_couple(plan) else (plan,)


def people_names(plan: dict) -> tuple:
    """What each person is called, the first person first."""
    return tuple(holder["person"].get("name") or fallback for holder, fallback in zip(holders(plan), PEOPLE_NAMES))


def whose(name: str) -> str:
    """A name in the possessive, as a heading: "Your", "Sam's"."""
    return "Your" if name == PEOPLE_NAMES[0] else f"{name}'s"


def called(name: str) -> str:
    """A name inside a sentence: "you", "your partner" (when no name was given), "Sam"."""
    return {PEOPLE_NAMES[0]: "you", PEOPLE_NAMES[1]: "your partner"}.get(name, name)


def called_whose(name: str) -> str:
    """A name in the possessive inside a sentence: "your", "your partner's", "Sam's"."""
    return "your" if name == PEOPLE_NAMES[0] else f"{called(name)}'s"


def is_are(name: str) -> str:
    """A name inside a sentence with its verb: "you are", "Sam is"."""
    return f"{called(name)} {'are' if name == PEOPLE_NAMES[0] else 'is'}"


def joint_used(plan: dict) -> bool:
    """Whether a couple's plan has a joint portfolio: money in it today, or savings that will go to it."""
    joint = plan.get("joint", {})
    fixed = plan["outside"]["saving"] == "fixed"
    return is_couple(plan) and bool(joint.get("investment_balance") or (
        joint.get("contribution_per_year") if fixed else joint.get("saving_share")))


def accounts(plan: dict) -> list:
    """Every invested account with its mix worked out: ``owner`` (you, partner or joint), ``kind`` (outside or super),
    ``balance``, ``weights`` and ``rebalance``. An empty mix, or ``same`` rebalancing, is the first person's."""
    out = [{"owner": "you", "kind": kind, "balance": plan[kind]["investment_balance" if kind == "outside" else "balance"],
            "weights": plan[kind]["weights"], "rebalance": plan[kind]["rebalance"]} for kind in ("outside", "super")]
    if not is_couple(plan):
        return out

    def own(owner, kind, table, balance):
        same = table.get("rebalance", "same") == "same"
        return {"owner": owner, "kind": kind, "balance": balance, "weights": table["weights"] or plan[kind]["weights"],
                "rebalance": plan[kind]["rebalance"] if same else table["rebalance"]}

    partner, joint = plan["partner"], plan["joint"]
    out.insert(1, own("partner", "outside", partner["outside"], partner["outside"]["investment_balance"]))
    if joint_used(plan):
        out.insert(2, own("joint", "outside", joint, joint["investment_balance"]))
    return [*out, own("partner", "super", partner["super"], partner["super"]["balance"])]


def example_partner() -> dict:
    """An invented partner, for a plan that is turned into a couple's: every amount is a placeholder to replace."""
    return {"included": True, "person": {"name": PEOPLE_NAMES[1], "date_of_birth": "1975-04-20", "retirement_age": 60},
            "employment": {"annual_salary": 95000.0},
            "outside": {"investment_balance": 0.0, "opening_cost_base": 0.0}, "super": {"balance": 280000.0},
            "pension": {"start_age": 60}}


def with_partner(plan: dict) -> None:
    """Turn a plan into a couple's, in place: the partner it had before, or the invented one, completed with defaults.
    Nothing is checked here; ``normalize_plan`` reports any problem."""
    raw = {**(plan.get("partner") or example_partner()), "included": True}
    start = plan["plan"]["start_date"]
    plan["partner"], plan["joint"] = _couple(_Checker(), plan, raw, plan.get("joint") or {}, set(plan["assets"]), start)


def default_plan() -> dict:
    raw = files("financial_simulations.retirement").joinpath("default_plan.toml").read_bytes()
    return normalize_plan(tomllib.loads(raw.decode("utf-8")))


class _Checker:
    def __init__(self):
        self.problems = []

    def number(self, table, key, path, default=None, *, low=None, high=None, integer=False):
        value = table.get(key, default)
        if value is None:
            self.problems.append(f"{path}.{key}: required")
            return default
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
            self.problems.append(f"{path}.{key}: must be a number")
            return default
        if integer and int(value) != value:
            self.problems.append(f"{path}.{key}: must be a whole number")
        if (low is not None and value < low) or (high is not None and value > high):
            self.problems.append(f"{path}.{key}: must be between {low} and {high}")
        return int(value) if integer else float(value)

    def day(self, table, key, path, default=None, *, optional=False):
        value = table.get(key, default)
        if value is None:
            if not optional:
                self.problems.append(f"{path}.{key}: required (YYYY-MM-DD)")
            return None
        try:
            return as_date(value if not isinstance(value, date) else value).isoformat()
        except ValueError:
            self.problems.append(f"{path}.{key}: must be a date written YYYY-MM-DD")
            return None

    def text(self, table, key, path, default=None):
        value = table.get(key, default)
        if not isinstance(value, str) or not value.strip():
            self.problems.append(f"{path}.{key}: must be nonempty text")
            return default or ""
        return value.strip()

    def choice(self, table, key, path, default, options):
        value = table.get(key, default)
        if value not in options:
            self.problems.append(f"{path}.{key}: must be one of {', '.join(options)}")
            return default
        return value

    def flag(self, table, key, path, default):
        value = table.get(key, default)
        if not isinstance(value, bool):
            self.problems.append(f"{path}.{key}: must be true or false")
            return default
        return value

    def weights(self, table, path, assets):
        weights = table.get("weights", {})
        if not isinstance(weights, dict):
            self.problems.append(f"{path}.weights: must map asset names to fractions")
            return {}
        clean = {}
        for name, value in weights.items():
            if name not in assets:
                self.problems.append(f"{path}.weights.{name}: ticker is not selected under assets")
            elif isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
                self.problems.append(f"{path}.weights.{name}: must be a nonnegative fraction")
            elif value > 0:
                clean[name] = float(value)
        if clean and abs(sum(clean.values()) - 1) > 1e-6:
            self.problems.append(f"{path}.weights: must sum to 1 (currently {sum(clean.values()):.4g})")
        return clean


def normalize_plan(raw: dict) -> dict:
    """Return a complete plan with defaults; raise ``PlanError`` listing every problem."""
    if not isinstance(raw, dict):
        raise PlanError(["plan: must be a table of sections"])
    c = _Checker()
    known = {"schema_version", "plan", "person", "employment", "assets", "outside", "super", "spending", "pension", "assumptions",
             "market", "year_to_date", "mortgage", "investment_property", "home", "franking", "portfolios", "partner", "joint"}
    c.problems += [f"{k}: unknown section" for k in raw if k not in known]
    version = raw.get("schema_version", SCHEMA_VERSION)
    if version not in READABLE_VERSIONS:
        c.problems.append(f"schema_version: this tool reads versions {READABLE_VERSIONS[0]} to {READABLE_VERSIONS[-1]}; version 1 holdings need a reviewed conversion to portfolio balances and tax positions")
    def section(name):
        value = raw.get(name, {})
        if not isinstance(value, dict):
            c.problems.append(f"{name}: must be a table")
            return {}
        return value

    meta, person, employment = section("plan"), section("person"), section("employment")
    outside, super_, spending, pension, assumptions, market = (section(n) for n in ("outside", "super", "spending", "pension", "assumptions", "market"))
    year_to_date, mortgage, investment = section("year_to_date"), section("mortgage"), section("investment_property")
    home, partner, joint = section("home"), section("partner"), section("joint")
    allowed = {"plan": {"name", "start_date", "years", "portfolio_name", "portfolio"},
               "person": {"private_hospital_cover", "homeowner", "other_assets", "weekly_rent", *OWN_FIELDS["person"]},
               "employment": OWN_FIELDS["employment"],
               "outside": {"cash", "cash_buffer", "saving", "contribution_indexed", "cash_interest", *OWN_FIELDS["outside"]},
               "super": {"realised_gains", *OWN_FIELDS["super"]},
               "spending": {"annual", "annual_growth", "real_change", "retirement", "retirement_annual",
                            "retirement_percent", "rule", "compare", "minimum", "maximum", "guardrail_band", "guardrail_step",
                            "ceiling", "floor", "one_retired", "one_retired_annual"},
               "pension": OWN_FIELDS["pension"],
               "assumptions": {"cpi_annual", "wage_growth_annual", "planning_age"},
               "market": {"paths", "retirement_paths", "seed", "block_length", "currency"},
               "year_to_date": OWN_FIELDS["year_to_date"],
               "mortgage": {"balance", "interest_rate", "years", "extra_share", "offset_balance", "offset_share",
                            "offset_in_retirement"},
               "home": {"value", "running_costs", "growth"},
               "investment_property": {"value", "weekly_rent", "loan", "growth", "interest_rate", "years",
                                       "interest_only_years", "running_costs", "losses_offset_salary",
                                       "move_in_date", "owned_share", "offset_balance", "offset_share",
                                       "offset_in_retirement"},
               "partner": {"included", *OWN_FIELDS},
               "joint": {"investment_balance", "opening_cost_base", "opening_acquired", "weights", "rebalance",
                         "contribution_per_year", "saving_share"}}
    for name, table in (("plan", meta), ("person", person), ("employment", employment), ("outside", outside),
                        ("super", super_), ("spending", spending), ("pension", pension),
                        ("assumptions", assumptions), ("market", market), ("year_to_date", year_to_date),
                        ("mortgage", mortgage), ("investment_property", investment), ("home", home),
                        ("partner", partner), ("joint", joint)):
        c.problems.extend(f"{name}.{key}: unknown field in schema version {SCHEMA_VERSION}"
                          for key in table if key not in allowed[name])
    plan = {"schema_version": SCHEMA_VERSION,
            "plan": {"name": c.text(meta, "name", "plan", "My plan"),
                     "start_date": c.day(meta, "start_date", "plan", RULES_START.isoformat()),
                     "years": c.number(meta, "years", "plan", 10, low=1, high=60, integer=True),
                     # What the plan's own portfolio is called beside any others it is compared with (ADR 0064).
                     "portfolio_name": c.text(meta, "portfolio_name", "plan", PORTFOLIO_NAME)}}
    if plan["plan"]["start_date"] and as_date(plan["plan"]["start_date"]) < RULES_START:
        c.problems.append("plan.start_date: rules start on 2026-07-01")
    # The household's part of [person]: the home is exempt from the Age Pension assets test; other_assets are cars,
    # contents and the like. Hospital cover is for everyone in the household.
    own = _own_person(c, person, "person", PEOPLE_NAMES[0])
    plan["person"] = {"name": own.pop("name"), "date_of_birth": own.pop("date_of_birth"),
                      "retirement_age": own.pop("retirement_age"),
                      "private_hospital_cover": c.flag(person, "private_hospital_cover", "person", True),
                      "homeowner": c.flag(person, "homeowner", "person", True),
                      "other_assets": c.number(person, "other_assets", "person", 0.0, low=0, high=1e8), **own}
    plan["employment"] = _own_employment(c, employment, "employment")
    assets, names = [], set()
    entries = raw.get("assets", [])
    if not isinstance(entries, list) or not entries:
        c.problems.append("assets: select at least one processed ticker")
        entries = []
    for i, entry in enumerate(entries):
        try:
            name = ticker_name(entry)
        except ValueError as exc:
            c.problems.append(f"assets[{i}]: {exc}")
            continue
        if name in names:
            c.problems.append(f"assets[{i}]: duplicate ticker {name}")
        names.add(name)
        assets.append(name)
    plan["assets"] = assets
    # The franked share of each ticker's distributions (0 to 1), for Australian shares and funds. Absent means none.
    franking = raw.get("franking", {})
    plan["franking"] = {}
    if not isinstance(franking, dict):
        c.problems.append("franking: must map tickers to the franked share of their distributions")
        franking = {}
    for name, value in franking.items():
        if name not in names:
            c.problems.append(f"franking.{name}: ticker is not selected under assets")
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
            c.problems.append(f"franking.{name}: must be a share from 0 to 1")
        elif value > 0:
            plan["franking"][name] = float(value)
    opened = plan["plan"]["start_date"]
    held = _own_outside(c, outside, "outside", names, opened, REBALANCE)
    plan["outside"] = {"cash": c.number(outside, "cash", "outside", 0.0, low=0, high=1e9),
                       "cash_buffer": c.number(outside, "cash_buffer", "outside", 0.0, low=0, high=1e9),
                       **{name: held[name] for name in ("investment_balance", "opening_cost_base", "opening_acquired", "weights",
                                                        "rebalance")},
                       "saving": c.choice(outside, "saving", "outside", "surplus", SAVING),
                       "contribution_per_year": held["contribution_per_year"],
                       "contribution_indexed": c.flag(outside, "contribution_indexed", "outside", True),
                       "cash_interest": c.number(outside, "cash_interest", "outside", 0.03, low=-0.05, high=0.2)}
    plan["super"] = {**_own_super(c, super_, "super", names, REBALANCE),
                     # Share of each super account's accumulated gain the fund realises each year (an assumption).
                     "realised_gains": c.number(super_, "realised_gains", "super", 0.2, low=0, high=1)}
    if plan["super"]["balance"] > 0 and not plan["super"]["weights"]:
        c.problems.append("super.weights: required when the super balance is positive")
    # Spending is in today's dollars and rises with CPI, plus an optional real change a year. Files written before
    # real_change existed give a nominal annual_growth, which is converted to the real change it implies.
    real_default = 0.0
    if "annual_growth" in spending and "real_change" not in spending:
        legacy = c.number(spending, "annual_growth", "spending", 0.0, low=-0.2, high=0.2)
        cpi = assumptions.get("cpi_annual", 0.025)
        real_default = round((1 + legacy) / (1 + cpi) - 1, 9) if isinstance(cpi, (int, float)) else 0.0
    plan["spending"] = {"annual": c.number(spending, "annual", "spending", 0.0, low=0, high=1e8),
                        "real_change": c.number(spending, "real_change", "spending", real_default, low=-0.2, high=0.2)}
    # The spending strategies to compare (ADR 0043): a list of rules, written in SPENDING_RULES order. Version 2 files
    # gave one ``rule``; a plan for one strategy (``strategy_plan``) carries ``rule`` beside ``compare``.
    compare = _strategies(c, spending)
    # How retirement spending starts: the same as before retirement, a different amount (both today's dollars),
    # or a percentage of total wealth on the retirement date. Older files had no field: infer it.
    legacy_start = ("percent" if compare != ["fixed"] else
                    "amount" if spending.get("retirement_annual", spending.get("annual")) != spending.get("annual") else "same")
    plan["spending"].update({
        "retirement": c.choice(spending, "retirement", "spending", legacy_start, RETIREMENT_START),
        "retirement_annual": c.number(spending, "retirement_annual", "spending", plan["spending"]["annual"], low=0, high=1e8),
        "retirement_percent": c.number(spending, "retirement_percent", "spending", 0.04, low=0.001, high=0.5),
        # A couple's spending from the first retirement until the second (today's dollars; ADR 0070).
        "one_retired": c.choice(spending, "one_retired", "spending", "same", ONE_RETIRED),
        "one_retired_annual": c.number(spending, "one_retired_annual", "spending", plan["spending"]["annual"], low=0, high=1e8)})
    if compare != ["fixed"] and plan["spending"]["retirement"] != "percent":
        # Market-responsive rules need a starting rate, and compared strategies must start from the same spending.
        c.problems.append('spending.retirement: market-responsive or compared strategies start from a percentage of '
                          'wealth; set retirement = "percent"')
    # How retirement spending responds to markets (see SpendingRule); "fixed" keeps the schedule.
    plan["spending"].update({
        "compare": compare,
        "minimum": c.number(spending, "minimum", "spending", 0.0, low=0, high=1e8),
        "maximum": c.number(spending, "maximum", "spending", 0.0, low=0, high=1e8),
        "guardrail_band": c.number(spending, "guardrail_band", "spending", 0.20, low=0.01, high=0.9),
        "guardrail_step": c.number(spending, "guardrail_step", "spending", 0.10, low=0.01, high=0.9),
        "ceiling": c.number(spending, "ceiling", "spending", 0.05, low=0, high=0.9),
        "floor": c.number(spending, "floor", "spending", 0.025, low=0, high=0.9)})
    # Home loan on the person's own home (ADR 0052): balance owed today, its rate, the years left and the share of
    # money that would be invested outside super that is paid off the loan instead. A zero balance means no loan.
    plan["mortgage"] = {"balance": c.number(mortgage, "balance", "mortgage", 0.0, low=0, high=1e8),
                        "interest_rate": c.number(mortgage, "interest_rate", "mortgage", 0.06, low=0, high=0.3),
                        "years": c.number(mortgage, "years", "mortgage", 25.0, low=0.5, high=40),
                        "extra_share": c.number(mortgage, "extra_share", "mortgage", 0.0, low=0, high=1),
                        **_offset_account(c, mortgage, "mortgage")}
    if plan["mortgage"]["offset_share"] + plan["mortgage"]["extra_share"] > 1 + 1e-9:
        c.problems.append("mortgage.offset_share: with mortgage.extra_share it cannot be more than 1 (all of what would "
                          "be invested)")
    if plan["mortgage"]["offset_balance"] > 0 and plan["mortgage"]["balance"] == 0:
        c.problems.append("mortgage.offset_balance: an offset account needs a home loan (mortgage.balance)")
    if plan["mortgage"]["balance"] > 0 and not plan["person"]["homeowner"]:
        c.problems.append("mortgage.balance: a home loan needs person.homeowner = true (the loan is on your own home)")
    # The home's value, for its running costs (ADR 0055). A zero value leaves those costs inside spending.
    plan["home"] = {"value": c.number(home, "value", "home", 0.0, low=0, high=1e8),
                    "running_costs": c.number(home, "running_costs", "home", 0.01, low=0, high=0.1),
                    "growth": c.number(home, "growth", "home", 0.04, low=-0.1, high=0.2)}
    # Rent you pay for the home you live in (ADR 0055): only without a home of your own.
    plan["person"]["weekly_rent"] = c.number(person, "weekly_rent", "person", 0.0, low=0, high=1e5)
    if plan["person"]["weekly_rent"] > 0 and plan["person"]["homeowner"]:
        c.problems.append("person.weekly_rent: a homeowner pays no rent for the home they live in")
    if plan["home"]["value"] > 0 and not plan["person"]["homeowner"]:
        c.problems.append("home.value: a home value needs person.homeowner = true (the home you live in)")
    # Investment property (ADR 0054): value, weekly rent and loan owed today; the rest has defaults. A zero value means
    # no property.
    plan["investment_property"] = {
        "value": c.number(investment, "value", "investment_property", 0.0, low=0, high=1e8),
        "weekly_rent": c.number(investment, "weekly_rent", "investment_property", 0.0, low=0, high=1e5),
        "loan": c.number(investment, "loan", "investment_property", 0.0, low=0, high=1e8),
        "growth": c.number(investment, "growth", "investment_property", 0.04, low=-0.1, high=0.2),
        "interest_rate": c.number(investment, "interest_rate", "investment_property", 0.06, low=0, high=0.3),
        "years": c.number(investment, "years", "investment_property", 25.0, low=0.5, high=40),
        "interest_only_years": c.number(investment, "interest_only_years", "investment_property", 0.0, low=0, high=15),
        "running_costs": c.number(investment, "running_costs", "investment_property", 0.015, low=0, high=0.1),
        "losses_offset_salary": c.flag(investment, "losses_offset_salary", "investment_property", False),
        # A couple's: the share the first person owns; the partner owns the rest. One person owns all of it.
        "owned_share": c.number(investment, "owned_share", "investment_property", 0.5, low=0, high=1),
        # The day you move into it, or empty to keep it let for the whole run (ADR 0055).
        "move_in_date": c.day(investment, "move_in_date", "investment_property", optional=True),
        **_offset_account(c, investment, "investment_property")}
    estate = plan["investment_property"]
    if estate["offset_balance"] > 0 and estate["loan"] == 0:
        c.problems.append("investment_property.offset_balance: an offset account needs a loan (investment_property.loan)")
    shared = sum(plan[section]["offset_share"] for section in offset_loans(plan))
    if "investment_property" in offset_loans(plan) and plan["mortgage"]["balance"] > 0:
        shared += plan["mortgage"]["extra_share"]
        if shared > 1 + 1e-9:
            c.problems.append("investment_property.offset_share: with mortgage.offset_share and mortgage.extra_share it cannot "
                              "be more than 1 (all of what would be invested)")
    if estate["value"] == 0 and (estate["loan"] > 0 or estate["weekly_rent"] > 0):
        c.problems.append("investment_property.value: enter the property's value to model its rent and loan")
    if estate["loan"] > 0 and estate["interest_only_years"] >= estate["years"]:
        c.problems.append("investment_property.interest_only_years: must be shorter than the loan's years left")
    if estate["move_in_date"] is not None:
        if plan["person"]["homeowner"] or plan["mortgage"]["balance"] > 0 or plan["home"]["value"] > 0:
            c.problems.append("investment_property.move_in_date: moving in is for someone who does not own the home "
                              "they live in (person.homeowner = false, no home loan or home value)")
        if estate["value"] == 0:
            c.problems.append("investment_property.move_in_date: enter the property's value")
        if plan["plan"].get("start_date") and estate["move_in_date"] <= plan["plan"]["start_date"]:
            c.problems.append("investment_property.move_in_date: must be after the plan's start date")
    plan["pension"] = _own_pension(c, pension, "pension")
    plan["assumptions"] = {"cpi_annual": c.number(assumptions, "cpi_annual", "assumptions", 0.025, low=-0.1, high=0.2),
                           "wage_growth_annual": c.number(assumptions, "wage_growth_annual", "assumptions", 0.035, low=-0.1, high=0.2)}
    # planning_age set the portfolio-only withdrawal rates, removed in ADR 0041; older files may still carry it.
    plan["market"] = {"paths": c.number(market, "paths", "market", 1000, low=16, high=5000, integer=True),
                      "retirement_paths": c.number(market, "retirement_paths", "market", 100, low=1, high=2000, integer=True),
                      "seed": c.number(market, "seed", "market", 20261028, low=0, high=2147483647, integer=True),
                      "block_length": c.number(market, "block_length", "market", 63, low=1, high=1260, integer=True),
                      # The currency returns are measured in. Files before version 4 used US-dollar returns.
                      "currency": c.choice(market, "currency", "market",
                                           "AUD" if isinstance(version, int) and version >= 4 else "USD", CURRENCIES)}
    if not plan["outside"]["weights"]:
        c.problems.append("outside.weights: an outside-super portfolio is required for current and future investments")
    if not plan["super"]["weights"]:
        c.problems.append("super.weights: an inside-super portfolio is required for current and future contributions")
    if plan["market"]["retirement_paths"] > plan["market"]["paths"]:
        c.problems.append("market.retirement_paths: cannot exceed market.paths")
    plan["portfolios"] = _portfolios(c, raw.get("portfolios", []), plan["plan"]["portfolio_name"], names)
    # A plan for one compared portfolio (``portfolio_plan``) carries ``plan.portfolio``; it is not part of a plan.
    if "portfolio" in meta and meta["portfolio"] not in portfolio_names(plan):
        c.problems.append(f"plan.portfolio: {meta['portfolio']} is not one of the compared portfolios")
    plan["year_to_date"] = _own_year_to_date(c, year_to_date, "year_to_date", opened)
    plan["partner"], plan["joint"] = _couple(c, plan, partner, joint, names, opened)
    if c.problems:
        raise PlanError(c.problems)
    return plan


# The fields of each section a person has their own of (``holders``). [outside], [super] and [person] also have fields
# of the household's.
OWN_FIELDS = {
    "person": {"name", "date_of_birth", "retirement_age", "retire_at_wealth", "retire_at_wealth_measure",
               "earliest_retirement_age", "retire_at_wealth_rule", "latest_retirement_age"},
    "employment": {"annual_salary", "salary_sacrifice_per_year", "salary_sacrifice_percent", "salary_indexed", "first_payday"},
    "outside": {"investment_balance", "opening_cost_base", "opening_acquired", "weights", "rebalance", "contribution_per_year"},
    "super": {"balance", "weights", "rebalance", "total_super_balance_prior_30_june"},
    "pension": {"start_age", "transfer_all", "amount"},
    "year_to_date": {"entered", *YEAR_TO_DATE}}


def _own_person(c, person, path, name) -> dict:
    """One person's own part of [person]: name, birth date and when they retire."""
    own = {"name": c.text(person, "name", path, name),
           "date_of_birth": c.day(person, "date_of_birth", path),
           "retirement_age": c.number(person, "retirement_age", path, 60, low=18, high=80, integer=True),
           # Retire once wealth reaches this many of today's dollars (ADR 0063); 0 retires at retirement_age,
           # which is otherwise the latest age. The measure is total or spendable wealth, a couple's together.
           "retire_at_wealth": c.number(person, "retire_at_wealth", path, 0.0, low=0, high=1e10),
           "retire_at_wealth_measure": c.choice(person, "retire_at_wealth_measure", path, "total", WEALTH_MEASURES),
           "earliest_retirement_age": c.number(person, "earliest_retirement_age", path, 0, low=0, high=80, integer=True),
           # "either" retires at the target or retirement_age, whichever comes first; "both" (ADR 0066) only
           # once both are reached, so retirement_age is the earliest and latest_retirement_age the latest.
           "retire_at_wealth_rule": c.choice(person, "retire_at_wealth_rule", path, "either", RETIREMENT_RULES),
           "latest_retirement_age": c.number(person, "latest_retirement_age", path, 70, low=18, high=80, integer=True)}
    if len(own["name"]) > PERSON_NAME_LENGTH:
        c.problems.append(f"{path}.name: at most {PERSON_NAME_LENGTH} characters")
    # The bounds matter only with a target; without one the app greys them out, so they are not checked.
    if own["retire_at_wealth"] and own["retire_at_wealth_rule"] == "both":
        if own["latest_retirement_age"] < own["retirement_age"]:
            c.problems.append(f"{path}.latest_retirement_age: cannot be before {path}.retirement_age, the earliest age "
                              "when retire_at_wealth_rule is \"both\"")
    elif own["retire_at_wealth"] and own["earliest_retirement_age"] > own["retirement_age"]:
        c.problems.append(f"{path}.earliest_retirement_age: cannot be after {path}.retirement_age, the latest age")
    return own


def _own_employment(c, employment, path) -> dict:
    own = {"annual_salary": c.number(employment, "annual_salary", path, 0.0, low=0, high=1e8),
           "salary_sacrifice_per_year": c.number(employment, "salary_sacrifice_per_year", path, 0.0, low=0, high=1e7),
           "salary_sacrifice_percent": c.number(employment, "salary_sacrifice_percent", path, 0.0, low=0, high=1),
           "salary_indexed": c.flag(employment, "salary_indexed", path, True),
           "first_payday": c.day(employment, "first_payday", path, optional=True)}
    if sacrifice_per_year({"employment": own}) > own["annual_salary"] + 1e-9:
        c.problems.append(f"{path}: salary sacrifice (dollars plus percentage) cannot exceed the salary")
    return own


def _own_outside(c, outside, path, names, start, rebalance) -> dict:
    """One outside portfolio: what is in it today, its tax position, its mix and its fixed yearly addition."""
    own = {"investment_balance": c.number(outside, "investment_balance", path, 0.0, low=0, high=1e9),
           "opening_cost_base": c.number(outside, "opening_cost_base", path, 0.0, low=0, high=1e9),
           "opening_acquired": c.day(outside, "opening_acquired", path, start),
           "weights": c.weights(outside, path, names),
           "rebalance": c.choice(outside, "rebalance", path, rebalance[0], rebalance),
           "contribution_per_year": c.number(outside, "contribution_per_year", path, 0.0, low=0, high=1e8)}
    if own["opening_acquired"] and start and own["opening_acquired"] > start:
        c.problems.append(f"{path}.opening_acquired: must be on or before plan.start_date")
    return own


def _own_super(c, super_, path, names, rebalance) -> dict:
    return {"balance": c.number(super_, "balance", path, 0.0, low=0, high=1e9),
            "weights": c.weights(super_, path, names),
            "rebalance": c.choice(super_, "rebalance", path, rebalance[0], rebalance),
            "total_super_balance_prior_30_june": c.number(super_, "total_super_balance_prior_30_june", path,
                                                          super_.get("balance", 0.0), low=0, high=1e9)}


def _offset_account(c, loan, path) -> dict:
    """An offset account linked to a loan (ADR 0074): what is in it today, the share of money that would be invested outside
    super that goes into it instead, and what becomes of it in retirement."""
    return {"offset_balance": c.number(loan, "offset_balance", path, 0.0, low=0, high=1e8),
            "offset_share": c.number(loan, "offset_share", path, 0.0, low=0, high=1),
            "offset_in_retirement": c.choice(loan, "offset_in_retirement", path, "spend", OFFSET_USES)}


def _own_pension(c, pension, path) -> dict:
    return {"start_age": c.number(pension, "start_age", path, 0, low=0, high=80),
            "transfer_all": c.flag(pension, "transfer_all", path, True),
            "amount": c.number(pension, "amount", path, 0.0, low=0, high=1e9)}


def _own_year_to_date(c, year_to_date, path, start) -> dict:
    """Activity from 1 July to the day before the start (ADR 0036). A start after 1 July must confirm these amounts,
    even when they are all zero, so that a part year is never assessed as if it were the whole year."""
    own = {"entered": c.flag(year_to_date, "entered", path, False),
           **{name: c.number(year_to_date, name, path, 0.0, low=-1e8 if name == "prior_year_tax" else 0, high=1e8)
              for name in YEAR_TO_DATE}}
    if start and as_date(start).timetuple()[1:3] != (7, 1) and not own["entered"]:
        c.problems.append(f"{path}.entered: a start after 1 July needs this financial year's income, withholding and "
                          "contributions so far; enter them (zeros if there were none) and set entered = true")
    return own


def _couple(c, plan, partner, joint, names, start) -> tuple[dict, dict]:
    """``partner`` and ``joint`` checked, or two empty tables for a plan that never had a partner.

    A partner who is not ``included`` is kept in the file, so that a plan can switch between one person and two, but
    nothing about them is checked.
    """
    if not partner:
        if joint:
            c.problems.append("joint: a joint portfolio needs a partner")
        return {}, {}
    included = c.flag(partner, "included", "partner", True)
    check = c if included else _Checker()
    tables = {}
    for name in OWN_FIELDS:
        table = partner.get(name, {})
        if not isinstance(table, dict):
            check.problems.append(f"partner.{name}: must be a table")
            table = {}
        check.problems.extend(f"partner.{name}.{key}: unknown field in schema version {SCHEMA_VERSION}"
                              for key in table if key not in OWN_FIELDS[name])
        tables[name] = table
    own = {"included": included,
           "person": _own_person(check, tables["person"], "partner.person", PEOPLE_NAMES[1]),
           "employment": _own_employment(check, tables["employment"], "partner.employment"),
           "outside": _own_outside(check, tables["outside"], "partner.outside", names, start, OWN_REBALANCE),
           "super": _own_super(check, tables["super"], "partner.super", names, OWN_REBALANCE),
           "pension": _own_pension(check, tables["pension"], "partner.pension"),
           "year_to_date": _own_year_to_date(check, tables["year_to_date"], "partner.year_to_date", start)}
    if own["person"]["name"].casefold() == plan["person"]["name"].casefold():
        check.problems.append("partner.person.name: the two people need different names")
    for holder, path in ((plan, ""), (own, "partner.")):
        if holder["person"]["retire_at_wealth"] and not holder["employment"]["annual_salary"]:
            check.problems.append(f"{path}person.retire_at_wealth: a wealth target decides when someone stops work, so it "
                                  "needs a salary")
    shared = {**_own_outside(check, joint, "joint", names, start, OWN_REBALANCE),
              # The share of the spare cash the two people bring in that is invested here (surplus saving).
              "saving_share": check.number(joint, "saving_share", "joint", 0.0, low=0, high=1)}
    return own, shared


# ------------------------------------------------------------------ files


def _strategies(c, spending) -> list:
    """``spending.compare`` checked and put in SPENDING_RULES order, or the legacy single ``rule``."""
    rule = c.choice(spending, "rule", "spending", "fixed", SPENDING_RULES) if "rule" in spending else None
    if "compare" not in spending:
        return [rule or "fixed"]
    chosen = spending["compare"]
    if not isinstance(chosen, list) or not chosen or any(r not in SPENDING_RULES for r in chosen):
        c.problems.append(f"spending.compare: tick at least one of {', '.join(SPENDING_RULES)}")
        return ["fixed"]
    if rule is not None and rule not in chosen:
        c.problems.append(f"spending.rule: {rule} is not one of the compared strategies")
    return [r for r in SPENDING_RULES if r in chosen]


def _portfolios(c, entries, own: str, assets) -> list:
    """``portfolios`` checked: other portfolios to compare with the plan's own (ADR 0064).

    Each has a name and the outside and super weights that replace the plan's; an empty table keeps the plan's
    weights for that account.
    """
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        c.problems.append("portfolios: must be a list of tables, each with a name and outside or super weights")
        return []
    if len(entries) > MAX_PORTFOLIOS - 1:
        c.problems.append(f"portfolios: at most {MAX_PORTFOLIOS - 1} besides the plan's own")
    taken, out = {slug(own)}, []
    for i, entry in enumerate(entries):
        path = f"portfolios[{i}]"
        c.problems.extend(f"{path}.{key}: unknown field" for key in entry if key not in ("name", "outside", "super"))
        name = c.text(entry, "name", path, None)
        if len(name) > PORTFOLIO_NAME_LENGTH:
            c.problems.append(f"{path}.name: at most {PORTFOLIO_NAME_LENGTH} characters")
        if name and slug(name) in taken:
            c.problems.append(f"{path}.name: {name} is already the name of another portfolio")
        taken.add(slug(name))
        weights = {account: c.weights({"weights": entry.get(account, {})}, f"{path}.{account}", assets)
                   for account in ("outside", "super")}
        if not weights["outside"] and not weights["super"]:
            c.problems.append(f"{path}: give the outside or the super weights that differ from the plan's own")
        out.append({"name": name, **weights})
    return out


def portfolio_names(plan: dict) -> list:
    """The compared portfolios' names: the plan's own first, then the others in their order."""
    return [plan["plan"].get("portfolio_name", PORTFOLIO_NAME), *(p["name"] for p in plan.get("portfolios", ()))]


def portfolio_label(plan: dict) -> str:
    """The name of the portfolio a plan holds: the one ``portfolio_plan`` picked, or the plan's own."""
    return plan["plan"].get("portfolio") or portfolio_names(plan)[0]


def portfolio_plan(plan: dict, name: str) -> dict:
    """A copy of a normalized plan that holds one compared portfolio: ``plan.portfolio`` names it (ADR 0064).

    Another portfolio's weights replace the plan's outside and super weights; everything else is the plan's,
    including today's balances and the cost base, which are taken as already held in that mix.
    """
    if "portfolio" in plan["plan"]:
        raise ValueError("The plan already holds one compared portfolio.")
    if name not in portfolio_names(plan):
        raise ValueError(f"{name} is not one of the plan's compared portfolios.")
    marked = {**plan, "plan": {**plan["plan"], "portfolio": name}}
    for entry in plan.get("portfolios", ()):
        if entry["name"] != name:
            continue
        marked.update({account: {**plan[account], "weights": dict(entry[account] or plan[account]["weights"])}
                       for account in ("outside", "super")})
        if is_couple(plan):
            # A compared mix is held by both people, and in the joint portfolio: an empty mix is the first person's.
            replaced = [account for account in ("outside", "super") if entry[account]]
            marked["partner"] = {**plan["partner"], **{account: {**plan["partner"][account], "weights": {}}
                                                       for account in replaced}}
            if "outside" in replaced:
                marked["joint"] = {**plan["joint"], "weights": {}}
        return marked
    return marked


def strategy_plan(plan: dict, rule: str) -> dict:
    """A copy of a normalized plan that runs one compared strategy: ``spending.rule`` names it."""
    if rule not in plan["spending"]["compare"]:
        raise ValueError(f"{rule} is not one of the plan's compared strategies.")
    return {**plan, "spending": {**plan["spending"], "rule": rule}}


def _toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    raise TypeError(f"Cannot write {type(value).__name__} to TOML.")


def _toml_key(key):
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key)


def plan_to_toml(plan: dict) -> str:
    """Write a normalized plan as readable TOML (tables, inline weight tables, arrays of tables)."""
    plan = normalize_plan(plan)
    lines = [f"# Retirement plan file, schema version {SCHEMA_VERSION}. Edit here or in the browser app.",
             f"schema_version = {SCHEMA_VERSION}", f"assets = {_toml_value(plan['assets'])}"]
    if plan["franking"]:
        lines.append(f"franking = {_toml_value(plan['franking'])}")
    lines.append("")
    couple_only = set() if plan["partner"] else {("person", "name"), ("spending", "one_retired"),
                                                 ("spending", "one_retired_annual"), ("investment_property", "owned_share")}

    def table(name, values):
        lines.append(f"[{name}]")
        lines.extend(f"{key} = {_toml_value(value)}" for key, value in values.items()
                     if value is not None and (name, key) not in couple_only)
        lines.append("")

    for section in ("plan", "person", "employment", "outside", "super", "spending", "home", "mortgage", "investment_property",
                    "pension", "assumptions", "market", "year_to_date"):
        table(section, plan[section])
    if plan["partner"]:
        table("partner", {"included": plan["partner"]["included"]})
        for section in OWN_FIELDS:
            table(f"partner.{section}", plan["partner"][section])
        table("joint", plan["joint"])
    for entry in plan["portfolios"]:
        lines.append("[[portfolios]]")
        lines += [f"{key} = {_toml_value(value)}" for key, value in entry.items() if value]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def plan_to_json(plan: dict) -> str:
    return json.dumps(normalize_plan(plan), indent=2) + "\n"


def load_plan_text(text: str, filename: str = "plan.toml") -> dict:
    """Parse TOML or JSON (by extension, then by content) and normalize."""
    try:
        raw = json.loads(text) if filename.lower().endswith(".json") else tomllib.loads(text)
    except (json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        raise PlanError([f"{filename}: could not be read as {'JSON' if filename.lower().endswith('.json') else 'TOML'} ({exc})"])
    return normalize_plan(raw)


# ------------------------------------------------------------------ ledger inputs


OLDEST_AGE = 110  # the planning age's upper bound; runs stop the day before this birthday


def latest_supported_end(plan: dict) -> date:
    """The day before the older person's 110th birthday. Age Pension and SAPTO are modelled, so runs can pass Age
    Pension age."""
    return min(birthday(holder["person"]["date_of_birth"], OLDEST_AGE) for holder in holders(plan)) - timedelta(days=1)


def horizon(plan: dict) -> tuple[date, date, bool]:
    """Start, end and whether the requested end was shortened to the supported limit."""
    start = as_date(plan["plan"]["start_date"])
    requested = date(start.year + plan["plan"]["years"], start.month, start.day) - timedelta(days=1)
    limit = latest_supported_end(plan)
    return start, min(requested, limit), requested > limit


def future_observations(plan: dict, market, start=None, end=None) -> tuple[date, ...]:
    """Opening mark and future observation dates (default: the plan horizon) at the sampled history's density."""
    first, last, _ = horizon(plan)
    return observation_calendar(start or first, end or last, observations_per_year(market.path.dates))


def build_inputs(plan: dict, *, market=None, returns=None):
    """Market path, ledger scenario, rule sets and notes for a normalized plan.

    The spending strategy is ``spending.rule`` (set by ``strategy_plan``), or the only compared strategy.
    """
    rule = plan["spending"].get("rule")
    if rule is None:
        if len(plan["spending"]["compare"]) != 1:
            raise ValueError("The plan compares several spending strategies; pick one with strategy_plan.")
        rule = plan["spending"]["compare"][0]
    plan = normalize_plan(plan)
    start, end, shortened = horizon(plan)
    if end <= start:
        raise PlanError([f"person.date_of_birth: the person is {OLDEST_AGE} or older at the start; runs stop before that age"])
    market = market or plan_markets(plan)
    notes = [("Returns are measured in Australian dollars: US-dollar histories are converted with the AUDUSD spot rate, "
              "unhedged." if market.path.currency == "AUD" else
              "Returns are measured in US dollars and applied to the Australian-dollar ledger as a proxy, which leaves "
              "out exchange-rate movements.")
             + " Each ticker's income share is its historical cash distribution rate; franking is as entered."]
    if shortened:
        notes.append(f"Horizon shortened to {end}: runs stop the day before age {OLDEST_AGE}.")
    names = plan["assets"]
    dates = future_observations(plan, market)
    if returns is None:
        rates = market.asset_summary.set_index("Ticker").loc[names, "Full-sample CAGR"].to_numpy()
        # Each step covers its calendar days, so the path grows at the CAGR whatever the observation calendar.
        gaps = np.diff([d.toordinal() for d in dates])[:, None] / 365.25
        returns = np.expm1(np.log1p(rates)[None, :] * gaps)
        notes.append("This reference path uses each ticker's full-sample CAGR at a constant calendar-day rate.")
    path = MarketPath(dates, tuple(names), returns, "AUD")
    held, called = holders(plan), people_names(plan)
    couple = len(held) > 1
    people = [_ledger_person(plan, holder) for holder in held]
    employments = [_employment(plan, holder, start) for holder in held]
    years = dict(_projected_rules(financial_year_of(end), plan["assumptions"]["cpi_annual"],
                                  plan["assumptions"]["wage_growth_annual"]))
    openings = [opening_year(holder, start, years[financial_year_of(start)], couple=couple) for holder in held]
    pensions = []
    for holder, person, name in zip(held, people, called):
        pension, access = _pension(holder, person, start, years)
        pensions.append(pension)
        target = wealth_target(plan, holder)
        if target is not None:
            measure = "total wealth" if target.measure == "total" else "spendable wealth (without an investment property)"
            measure = f"the household's {measure}" if couple else measure
            earliest, latest = retirement_window(holder)
            notes.append((f"{name}: retirement" if couple else "Retirement")
                         + f" is the day after {measure} first closes at or above {target.amount:,.0f} dollars "
                         "(today's dollars), found on each market path separately"
                         + (f", not before age {earliest}" if earliest else "") + f" and no later than age {latest}.")
        if pension is not None and pension.commence > max(start, birthday(person.born, int(holder["pension"]["start_age"]))):
            # A pension before super is accessible would be transition to retirement, which is not modelled (ADR 0032).
            subject = f"{whose(name)} pension" if couple else "The pension"
            if target is None:
                notes.append(f"{subject} was set to start at age {int(holder['pension']['start_age'])}, before super becomes "
                             f"accessible on {access:%d %B %Y}. It starts on that day instead; a transition-to-retirement "
                             "pension while still working is not modelled.")
            else:
                notes.append(f"{subject} is set to start at age {int(holder['pension']['start_age'])}. On a path that retires "
                             f"after that age it starts on the retirement date, and no later than {access:%d %B %Y}; a "
                             "transition-to-retirement pension while still working is not modelled.")
    person, employment, opening, pension = people[0], employments[0], openings[0], pensions[0]
    # Loans are repaid fortnightly on paydays, so pay arrives first; with no salary, every fortnight from the start.
    first_repayment = start
    paid = next((each for each in employments if each is not None), None)
    if paid is not None:
        first_repayment = paid.first_payday
        while first_repayment < start:
            first_repayment += timedelta(days=14)
    mortgage = None
    if plan["mortgage"]["balance"] > 0:
        mortgage = Mortgage(plan["mortgage"]["balance"], plan["mortgage"]["interest_rate"], plan["mortgage"]["years"],
                            first_repayment, plan["mortgage"]["extra_share"], offset_balance=plan["mortgage"]["offset_balance"],
                            offset_share=plan["mortgage"]["offset_share"],
                            keep_offset=plan["mortgage"]["offset_in_retirement"] == "keep")
    home = None
    if plan["home"]["value"] > 0:
        home = Home(plan["home"]["value"], plan["home"]["running_costs"], plan["home"]["growth"])
    investment_property = None
    estate = plan["investment_property"]
    if estate["value"] > 0:
        loan = (Mortgage(estate["loan"], estate["interest_rate"], estate["years"], first_repayment,
                         interest_only_years=estate["interest_only_years"], offset_balance=estate["offset_balance"],
                         offset_share=estate["offset_share"], keep_offset=estate["offset_in_retirement"] == "keep")
                if estate["loan"] > 0 else None)
        # Rent rises with CPI; 10% of it is lost to vacancy and management (ADR 0054).
        investment_property = InvestmentProperty(estate["value"], estate["weekly_rent"], loan, growth=estate["growth"],
                                                 running_costs=estate["running_costs"], rent_kept=RENT_KEPT,
                                                 rent_growth=plan["assumptions"]["cpi_annual"],
                                                 losses_offset_other_income=estate["losses_offset_salary"],
                                                 move_in=estate["move_in_date"],
                                                 home_running_costs=plan["home"]["running_costs"],
                                                 owned_share=estate["owned_share"] if couple else 1.0)
    fixed = plan["outside"]["saving"] == "fixed"
    scenario = LedgerScenario(
        person, outside_cash=plan["outside"]["cash"], cash_buffer=plan["outside"]["cash_buffer"],
        outside_parcels=_parcels(plan["outside"], plan["outside"]["weights"]),
        outside_weights=plan["outside"]["weights"],
        super_units={a: plan["super"]["balance"] * w for a, w in plan["super"]["weights"].items()},
        super_weights=plan["super"]["weights"],
        income={ticker: AssetIncome(market.income_yields[ticker], plan["franking"].get(ticker, 0.0))
                for ticker in names},
        employment=employment, annual_spending=plan["spending"]["annual"], spending_growth=spending_growth(plan),
        retirement_spending=retirement_schedule(plan),
        spending_rule=SpendingRule(rule, band=plan["spending"]["guardrail_band"],
                                   step=plan["spending"]["guardrail_step"], ceiling=plan["spending"]["ceiling"],
                                   floor=plan["spending"]["floor"], minimum=plan["spending"]["minimum"],
                                   maximum=plan["spending"]["maximum"],
                                   start_rate=(plan["spending"]["retirement_percent"]
                                               if plan["spending"]["retirement"] == "percent" else None),
                                   bound_growth=plan["assumptions"]["cpi_annual"]),
        pension=pension, tsb_prior_30_june=plan["super"]["total_super_balance_prior_30_june"],
        outside_rebalance=plan["outside"]["rebalance"] == "annual", super_rebalance=plan["super"]["rebalance"] == "annual",
        outside_contribution_per_payday=plan["outside"]["contribution_per_year"] / 26 if fixed else None,
        outside_contribution_growth=plan["assumptions"]["cpi_annual"] if plan["outside"]["contribution_indexed"] else 0.0,
        cash_interest=plan["outside"]["cash_interest"], payg_withholding=True,
        age_pension=True, super_realised_gains=plan["super"]["realised_gains"], end_date=end,
        opening_year=opening, mortgage=mortgage, investment_property=investment_property, home=home,
        rent_paid_weekly=plan["person"]["weekly_rent"], rent_paid_growth=plan["assumptions"]["cpi_annual"])
    if couple:
        mixes = {(account["owner"], account["kind"]): account for account in accounts(plan)}
        partner, outside, inside = plan["partner"], mixes["partner", "outside"], mixes["partner", "super"]
        joint = mixes.get(("joint", "outside"))
        scenario = replace(
            scenario, minimum_investment=COUPLE_MINIMUM_INVESTMENT,
            one_retired_spending=(plan["spending"]["one_retired_annual"] if plan["spending"]["one_retired"] == "amount" else None),
            partner=Partner(
                people[1], _parcels(partner["outside"], outside["weights"]), outside["weights"], outside["rebalance"] == "annual",
                partner["outside"]["contribution_per_year"] / 26 if fixed else 0.0,
                {a: partner["super"]["balance"] * w for a, w in inside["weights"].items()}, inside["weights"],
                inside["rebalance"] == "annual", employments[1], pension=pensions[1],
                tsb_prior_30_june=partner["super"]["total_super_balance_prior_30_june"], opening_year=openings[1]),
            joint=joint and JointPortfolio(_parcels(plan["joint"], joint["weights"]), joint["weights"],
                                           joint["rebalance"] == "annual",
                                           plan["joint"]["contribution_per_year"] / 26 if fixed else 0.0,
                                           0.0 if fixed else plan["joint"]["saving_share"]))
    return path, scenario, years, notes


@lru_cache(maxsize=8)
def _projected_rules(through: str, cpi: float, wage_growth: float) -> dict:
    """The rule sets from 2026-27 to ``through``. Every path of a run uses the same ones, so they are worked out once in
    each process; nothing changes a rule set once made."""
    return project_rulesets(load_ruleset("2026-27"), through, ProjectionAssumptions(cpi, wage_growth))


def _ledger_person(plan: dict, holder: dict) -> Person:
    """A person as the ledger takes them, retiring at the latest age of their window. The home, hospital cover and
    other assets are the household's; the ledger reads the first person's and adds other assets, so they go there."""
    household, born = plan["person"], holder["person"]["date_of_birth"]
    return Person(born, retirement_date=birthday(born, retirement_window(holder)[1]),
                  private_hospital_cover=household["private_hospital_cover"], homeowner=household["homeowner"],
                  other_assets=household["other_assets"] if holder is plan else 0.0)


def _employment(plan: dict, holder: dict, start: date) -> Employment | None:
    work = holder["employment"]
    if work["annual_salary"] <= 0:
        return None
    first = work["first_payday"] or next(d for d in pd.date_range(start, periods=7).date if d.weekday() == 3).isoformat()
    growth = plan["assumptions"]["wage_growth_annual"] if work["salary_indexed"] else 0.0
    return Employment(work["annual_salary"], first, sacrifice_per_year(holder) / 26, annual_growth=growth)


def _parcels(table: dict, weights: dict) -> tuple:
    """A portfolio's opening parcels: today's value and cost base spread over its mix, all bought on one date."""
    return tuple(Parcel(ticker, table["investment_balance"] * weight, table["opening_cost_base"] * weight,
                        table["opening_acquired"])
                 for ticker, weight in weights.items() if table["investment_balance"] * weight > 0)


def _pension(holder: dict, person: Person, start: date, years: dict):
    """One person's account-based pension for a retirement date, and the date their super becomes accessible.

    A pension before super is accessible would be transition to retirement, which is not modelled (ADR 0032), so it
    starts on the later of the age asked for and the access date.
    """
    access = access_date(person.born, next(iter(years.values())), person.retirement_date)
    if holder["pension"]["start_age"] <= 0:
        return None, access
    requested = max(start, birthday(holder["person"]["date_of_birth"], int(holder["pension"]["start_age"])))
    return Pension(max(requested, access), None if holder["pension"]["transfer_all"] else holder["pension"]["amount"]), access


def retirement_window(holder: dict) -> tuple[int, int]:
    """The earliest and latest ages one person's retirement may fall on, as ``(earliest, latest)``; an earliest of 0 is
    none. ``holder`` is the plan for the first person or its partner table (``holders``).

    Without a wealth target the person retires at ``retirement_age``, the latest. With one (ADR 0063) under the
    ``either`` rule the target retires them from ``earliest_retirement_age`` and ``retirement_age`` is the latest;
    under ``both`` (ADR 0066) the target retires them from ``retirement_age`` and ``latest_retirement_age`` is the
    latest.
    """
    person = holder["person"]
    if not person.get("retire_at_wealth"):
        return 0, person["retirement_age"]
    if person.get("retire_at_wealth_rule", "either") == "both":
        return person["retirement_age"], person.get("latest_retirement_age", 70)
    return person.get("earliest_retirement_age", 0), person["retirement_age"]


def has_target(plan: dict) -> bool:
    """Whether anyone in the plan retires at a wealth target, so that retirement dates differ from path to path."""
    return any(holder["person"].get("retire_at_wealth") for holder in holders(plan))


def earners(plan: dict) -> tuple:
    """The people whose retirement decides when the household retires: one person, or whoever of a couple has a salary
    (both, when neither has)."""
    held = holders(plan)
    paid = tuple(holder for holder in held if holder["employment"]["annual_salary"] > 0)
    return paid if len(held) > 1 and paid else held


def move_in_day(plan: dict) -> date | None:
    """The day the household moves into its investment property, which is its home from then on (ADR 0055), or None."""
    estate = plan.get("investment_property") or {}
    return as_date(estate["move_in_date"]) if estate.get("value") and estate.get("move_in_date") else None


def latest_retirement(plan: dict) -> date:
    """The latest day on which the household can retire: the later of a couple's latest birthdays, among the earners."""
    return max(birthday(holder["person"]["date_of_birth"], retirement_window(holder)[1]) for holder in earners(plan))


def wealth_target(plan: dict, holder: dict | None = None) -> WealthTarget | None:
    """A person's wealth target for retirement (ADR 0063), or ``None`` when they retire at ``retirement_age`` only.

    The amount is in today's dollars, so the target rises with the inflation assumption by exact days, as balances
    are deflated for reporting (``real.stock_deflator``). Its window is ``retirement_window``. ``holder`` is the
    person's own sections (``holders``); the first person when not given.
    """
    holder = holder or plan
    person = holder["person"]
    if not person.get("retire_at_wealth"):
        return None
    earliest = retirement_window(holder)[0]
    return WealthTarget(person["retire_at_wealth"], plan["assumptions"]["cpi_annual"],
                        person.get("retire_at_wealth_measure", "total"),
                        birthday(person["date_of_birth"], earliest) if earliest else None)


def wealth_targets(plan: dict) -> WealthTarget | dict | None:
    """The targets as ``run_ledger_branches`` takes them: one person's, or a couple's by member number; or ``None``."""
    if not is_couple(plan):
        return wealth_target(plan)
    return {i: target for i, holder in enumerate(holders(plan)) if (target := wealth_target(plan, holder)) is not None} or None


def retiring_on(plan: dict, scenario: LedgerScenario, years: dict, day: date | dict) -> LedgerScenario:
    """``build_inputs``' scenario with a retirement date moved to ``day``: that person's pension start follows the date
    their super becomes accessible, which depends on the retirement date. For a couple ``day`` holds the dates found
    so far, by member number."""
    start = horizon(plan)[0]
    for who, when in (day if isinstance(day, dict) else {0: day}).items():
        held = scenario if who == 0 else scenario.partner
        person = replace(held.person, retirement_date=when)
        pension, _ = _pension(holders(plan)[who], person, start, years)
        held = replace(held, person=person, pension=pension)
        scenario = held if who == 0 else replace(scenario, partner=held)
    return scenario


def opening_year(holder: dict, start: date, rules, *, couple: bool = False) -> OpeningYear | None:
    """A person's year-to-date amounts as the ledger's opening position; None for a 1 July start with nothing entered."""
    ytd = holder["year_to_date"]
    if (start.month, start.day) == (7, 1) and not any(ytd[name] for name in YEAR_TO_DATE):
        return None
    rate = rules["couple_age_pension_rate" if couple else "age_pension_rate"]
    taxable_share = (rate["basic"] + rate["supplement_taxable"]) / maximum_rate(rules, couple=couple)
    year_start = rules.start.year
    tax_due = ()
    if ytd["prior_year_tax"]:
        # Last year's return, due 31 October (or at the start, if that is later).
        tax_due = ((max(start, date(year_start, 10, 31)), ytd["prior_year_tax"], f"{year_start - 1}-{str(year_start)[2:]}"),)
    pending = ()
    if ytd["pending_employer_contributions"]:
        # Earned before the start; the fund receives it after the ledger's usual seven-business-day lag.
        pending = ((add_business_days(start, 7), ytd["pending_employer_contributions"], 0.0),)
    return OpeningYear(labour_income=ytd["labour_income"], salary_sacrifice=ytd["salary_sacrifice"],
                       payg_withheld=ytd["payg_withheld"], concessional_contributions=ytd["concessional_contributions"],
                       non_concessional_contributions=ytd["non_concessional_contributions"],
                       other_assessable_income=ytd["other_taxable_income"], franked_dividends=ytd["franked_dividends"],
                       franking_credits=ytd["franking_credits"], age_pension=ytd["age_pension"],
                       age_pension_taxable=ytd["age_pension"] * taxable_share, pending_contributions=pending,
                       tax_due=tax_due)


def spending_growth(plan: dict) -> float:
    """Nominal yearly spending growth: CPI compounded with the chosen real change."""
    return (1 + plan["assumptions"]["cpi_annual"]) * (1 + plan["spending"]["real_change"]) - 1


def retirement_schedule(plan: dict) -> float:
    """Retirement spending base in today's dollars. For a percentage start it is a unit schedule the ledger rescales
    to the starting rate times wealth on the retirement date."""
    spending = plan["spending"]
    return {"same": spending["annual"], "amount": spending["retirement_annual"], "percent": 1.0}[spending["retirement"]]


def sacrifice_per_year(holder: dict) -> float:
    """Salary one person sacrifices to super each year: the dollar amount plus the percentage of salary."""
    employment = holder["employment"]
    return employment["salary_sacrifice_per_year"] + employment.get("salary_sacrifice_percent", 0.0) * employment["annual_salary"]


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "plan"
