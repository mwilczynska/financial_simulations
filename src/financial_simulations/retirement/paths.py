"""Daily tax-ledger paths for a plan, run in reusable worker processes.

Kept apart from ``run_plan`` so that worker processes import only the ledger,
plan and rule code, not the plotting and reporting libraries.
"""

from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
import ctypes
from datetime import date
from itertools import islice
import os
import sys
import time

import numpy as np
import pandas as pd

from financial_simulations.retirement.couples import PEOPLE, person_outcome, stage_rows
from financial_simulations.retirement.flows import OFFSET_ACCOUNT, OFFSET_ACCOUNTS, account_flows, year_spans, yearly_flows
from financial_simulations.retirement.ledger import LedgerResult, run_ledger_branches
from financial_simulations.retirement.plan import build_inputs, is_couple, offset_loans, retiring_on, wealth_targets
from financial_simulations.retirement.real import flow_deflator, real_daily, real_events, stock_deflator, year_deflator
from financial_simulations.rules.au.parameters import UnsupportedRule
from financial_simulations.rules.au.superannuation import exact_age


# Total wealth is net of the loans and includes an investment property (the ledger's ``total``); spendable wealth
# leaves the property and its loan out. The accounts are assets.
SERIES = (("Total wealth", ("total",)),
          ("Spendable wealth", ("spendable",)),
          ("Outside super", ("cash", "outside_investments")),
          ("Super and pension", ("accumulation", "pension")),
          ("Pension account", ("pension",)),
          ("Mortgage owed", ("mortgage",)),
          ("Investment property", ("property_value",)),
          ("Investment loan owed", ("property_loan",)),
          ("Home value", ("home_value",)),
          ("Home you moved into", ("home_in_wealth",)))
# A couple's month-end balances are also kept by owner (``couples.own`` names the columns).
COUPLE_SERIES = (("Cash", ("cash",)),
                 ("Outside investments: you", ("outside_investments_you",)),
                 ("Outside investments: partner", ("outside_investments_partner",)),
                 ("Outside investments: joint", ("outside_investments_joint",)),
                 ("Super: you", ("accumulation_you", "pension_you")),
                 ("Super: partner", ("accumulation_partner", "pension_partner")),
                 ("Pension account: you", ("pension_you",)),
                 ("Pension account: partner", ("pension_partner",)))
# With an offset account on a loan (ADRs 0074 and 0076): all such accounts together, cash within reach and so also in
# ``Outside super``; then the part linked to an investment property's loan, when that loan has one.
OFFSET, PROPERTY_OFFSET = OFFSET_ACCOUNT, OFFSET_ACCOUNTS["property offset"]
# Series shown only when some path has something in them. The home's value is in no wealth total.
OPTIONAL_SERIES = ("Spendable wealth", "Mortgage owed", OFFSET, "Investment property", "Investment loan owed", "Home value",
                   "Home you moved into", *(name for name, _ in COUPLE_SERIES))


def ledger_series(couple: bool, offset: bool, on_property: bool = False) -> tuple:
    """The month-end series of a ledger: ``(name, daily columns)``."""
    series = (*SERIES, *COUPLE_SERIES) if couple else SERIES
    if not offset:
        return series
    return (*((name, ("cash", "offset_account", "outside_investments") if name == "Outside super" else columns)
              for name, columns in series), (OFFSET, ("offset_account",)),
            *([(PROPERTY_OFFSET, ("property_offset",))] if on_property else []))


def series_of(plan: dict) -> tuple:
    """The month-end series a plan's paths are summarised by: ``(name, daily columns)``."""
    loans = offset_loans(plan)
    return ledger_series(is_couple(plan), bool(loans), "investment_property" in loans)


def largest_fall(daily) -> float:
    """Deepest fall of wealth before loans below its previous high, as a fraction of that high (ADR 0060).

    Wealth before loans is total wealth plus the home loan and any investment loan still owed. Total wealth itself
    starts below zero when the home loan is larger than the savings, and a fall measured against a peak near zero is
    not a percentage of anything. Without a loan the two are the same series. Days before the first positive high
    are skipped.
    """
    assets = daily["total"]
    for loan in ("mortgage", "property_loan"):
        if loan in daily:
            assets = assets + daily[loan]
    peak = assets.cummax()
    falls = (assets / peak - 1)[peak > 0]
    return float(min(falls.min(), 0.0)) if len(falls) else 0.0


def _summarise(path: int, result: LedgerResult, retire: date, cpi: float, plan: dict | None = None):
    """One path's outcome row, month-end account series and financial-year withdrawal rows.

    Every amount is in today's dollars (``real.py``); only ``Ending wealth, nominal`` is not. For a couple, whose
    ``plan`` must be given, ``retire`` is the household's date, the outcome also holds each person's own figures, and
    a fourth value holds the path's stages (``couples.stage_rows``).
    """
    couple = result.partner_annual is not None
    nominal, annual = result.daily, result.annual
    # Which loans have an offset account. Without a home loan of its own a household can only come to have one by moving into
    # the investment property, so that loan is then followed from one column to the other (ADR 0076).
    offset, on_property = "offset_account" in nominal, "property_offset" in nominal
    on_home = offset and (not on_property or "offset_held" in result.outstanding)
    own_home_loan = float(nominal["mortgage"].iloc[0]) > 0

    def home_part(frame, whole="offset_account", part="property_offset"):
        """What belongs to the home loan's account, in a column of the accounts together."""
        return frame[whole] - frame[part] if on_property else frame[whole]

    def property_part(frame, own, home):
        """The investment loan's column, and the home loan's once it is the same loan."""
        return frame[own] if own_home_loan else frame[own] + frame[home]
    daily = real_daily(nominal, cpi)
    first, last = daily.index[0].date(), daily.index[-1].date()
    dates = daily.index.date  # built once: each call converts the whole index
    step = lambda fy_ending: year_deflator(fy_ending, first, cpi)
    outside = daily["cash"] + daily["outside_investments"]
    if offset:
        outside = outside + daily["offset_account"]
    totals = {name: daily[list(columns)].sum(axis=1) for name, columns in ledger_series(couple, offset, on_property)}
    # Each month's last day. The frame has a row for every calendar day, so this is the month-end resample.
    months = daily.index.year * 12 + daily.index.month
    month_ends = np.flatnonzero(np.r_[months[1:] != months[:-1], True])
    monthly = {name: series.to_numpy()[month_ends] for name, series in totals.items()}
    shortfall_days = daily.index[daily["shortfall"] > 0]
    depleted = daily.index[(outside <= 1.0) & (dates > first)]
    flow_columns = ["spending_paid", "tax_paid", "division_296", "shortfall", "pension_payments", "lump_sums", "age_pension",
                    "mortgage_interest", "rent", "property_costs", "property_interest", "home_costs", "rent_paid",
                    *(["interest_saved"] if offset else []), *(["property_interest_saved"] if on_property else [])]
    # Financial-year sums, grouped by the year each day falls in (pandas' compensated group sum, as a resample uses).
    spans = year_spans(daily.index)
    fy = np.repeat([year for year, _, _ in spans], [end - begin for _, begin, end in spans])
    flows = daily[flow_columns].groupby(fy).sum().to_numpy()
    # Withdrawal rates use nominal flows over nominal wealth: today's-dollar flows are deflated in whole financial-year
    # steps but wealth by exact days, so their ratio would not be the nominal rate (review finding 14).
    nominal_flows = nominal[flow_columns].groupby(fy).sum().to_numpy()
    total, spendable = daily["total"].to_numpy(), nominal["spendable"].to_numpy()
    rows = []
    for (year, first_row, _), real_sums, nominal_sums in zip(spans, flows, nominal_flows):
        begin, values, n = date(year - 1, 7, 1), dict(zip(flow_columns, real_sums)), dict(zip(flow_columns, nominal_sums))
        # Wealth on the day before the financial year, or on the first day when the plan starts inside it.
        opening = float(total[first_row - 1] if first_row else total[0])
        # Withdrawal rates are over spendable wealth: an investment property's equity is never sold (ADR 0054).
        opening_nominal = float(spendable[first_row - 1] if first_row else spendable[0])
        retired = begin >= retire and date(year, 6, 30) <= last
        # The draw on your own wealth: spending, tax (personal and Division 296), mortgage interest, the home's running
        # costs, rent paid for it, and an investment
        # property's interest and running costs, less the Age Pension and rent that paid part of them. Loan principal
        # repaid moves wealth from assets to a loan, so it is not a draw.
        withdrawal = max(0.0, float(n["spending_paid"] + max(n["tax_paid"], 0.0) + n["division_296"]
                                    + n["mortgage_interest"] + n["home_costs"] + n["rent_paid"] + n["property_interest"]
                                    + n["property_costs"]
                                    - n["age_pension"] - n["rent"]))
        rows.append({"Path": path, "Financial year": f"{begin.year}-{str(begin.year + 1)[2:]}", "FY ending": begin.year + 1,
                     "Full retired year": retired, "Wealth at 1 July": opening, "Spending paid": float(values["spending_paid"]),
                     "Tax paid": float(values["tax_paid"]), "Shortfall": float(values["shortfall"]),
                     "Pension payments": float(values["pension_payments"]), "Super lump sums": float(values["lump_sums"]),
                     "Age Pension": float(values["age_pension"]), "Division 296": float(values["division_296"]),
                     "Mortgage interest": float(values["mortgage_interest"]), "Home costs": float(values["home_costs"]),
                     "Rent paid": float(values["rent_paid"]), "Rent": float(values["rent"]),
                     "Property costs": float(values["property_costs"]),
                     "Investment loan interest": float(values["property_interest"]),
                     **({"Interest saved by offset": float(home_part(values, "interest_saved", "property_interest_saved"))}
                        if on_home else {}),
                     **({"Property loan interest": float(property_part(values, "property_interest", "mortgage_interest")),
                         "Interest saved by property offset": float(
                             values["property_interest_saved"] if own_home_loan else values["interest_saved"])}
                        if on_property else {}),
                     "Withdrawal rate": withdrawal / opening_nominal if retired and opening_nominal > 1 else np.nan})
    # The whole transfers table, although only one of its flows is used: pandas' grouped sum of that flow differs in
    # the last bits when the table's other rows are left out (found under ADR 0062).
    moves = account_flows(daily, real_events(result.events, first, cpi))
    added = moves.loc[moves["Flow"] == "Savings invested"].groupby("FY ending")["AUD"].sum()
    into_offset = moves.loc[moves["Account"].isin(OFFSET_ACCOUNTS.values())].groupby("FY ending")["AUD"].sum()
    # Each year's money in and out on this path, so the app can show medians across paths.
    for row, year in zip(rows, yearly_flows(daily, inflation=True)):
        # In the flows' alphabetical order, the order of this row's columns since they came from a pivot table. Adding
        # to zero turns a negative zero (an outflow of nothing) into zero, as the table's sum did.
        row.update({f"Flow: {flow}": 0.0 + year["flows"][flow] for flow in sorted(year["flows"])})
        row["Net change in wealth"] = year["Closing"] - year["Opening"]
        row["Wealth at start of year"] = year["Opening"]
        row["Wealth at end of year"] = year["Closing"]
        # A transfer from cash, not a change in total wealth, so it is kept apart from the flows above.
        row["Added to outside investments"] = float(added.get(row["FY ending"], 0.0))
        if offset:
            row["Added to offset account"] = float(into_offset.get(row["FY ending"], 0.0))  # less what bills took out
    retired_rates = [r["Withdrawal rate"] for r in rows if r["Full retired year"] and np.isfinite(r["Withdrawal rate"])]
    spending = _retirement_spending(result, nominal, rows, retire, first, cpi)
    at_retirement = daily.loc[dates <= retire, "total"]
    accessible = daily.index[daily["super_accessible"].astype(bool)]
    unpaid = sum(item["amount"] / step(int(item["financial_year"][:4]) + 1) for item in result.outstanding["unpaid_tax"])
    shortfall = float(daily["shortfall"].sum())
    # Tax already incurred but not paid at the horizon: assessments not yet due (refunds count against them),
    # pending Division 296, unpaid debts and an estimate for an unassessed closing period. Nominal, at the end date.
    owed = result.outstanding
    owed_nominal = (sum(l["amount"] for l in owed["tax_liabilities"]) + sum(d["amount"] for d in owed["division_296"])
                    + sum(u["amount"] for u in owed["unpaid_tax"])
                    + (owed["unassessed_year"] or {}).get("estimated_tax", 0.0))
    end_row = nominal.iloc[-1]
    # Money that could settle it: outside wealth, the pension and accumulation if accessible at the end.
    reachable = (sum(end_row[f"accumulation_{who}"] for who in PEOPLE if bool(end_row[f"super_accessible_{who}"])) if couple
                 else end_row["accumulation"] if bool(end_row["super_accessible"]) else 0.0)
    available = end_row["cash"] + end_row["outside_investments"] + end_row["pension"] + reachable
    if offset:
        available += end_row["offset_account"]
    settles = owed_nominal <= available + 1.0
    end_price = float(stock_deflator([nominal.index[-1]], nominal.index[0], cpi)[0])
    pension_start = daily.index[daily["pension"] > 0]
    age_pension_paid = daily.index[daily["age_pension"] > 0]
    outcome = {"Path": path, "Status": "depleted" if shortfall > 0 or unpaid > 0 or not settles else "funded", "Reason": "",
               "Ending wealth": float(daily["total"].iloc[-1]),
               "Ending wealth, nominal": float(nominal["total"].iloc[-1]),
               "Tax owed at end": owed_nominal / end_price,
               "Ending wealth after tax owed": float(daily["total"].iloc[-1]) - owed_nominal / end_price,
               "Can settle tax owed at end": bool(settles),
               "Ending outside wealth": float(outside.iloc[-1]),
               "Ending super and pension": float(daily["accumulation"].iloc[-1] + daily["pension"].iloc[-1]),
               "Wealth at retirement": float(at_retirement.iloc[-1]) if len(at_retirement) else np.nan,
               # Without an investment property's equity or a home you moved into: what spending rules draw on.
               "Spendable wealth at retirement": (float(daily.loc[dates <= retire, "spendable"].iloc[-1])
                                                  if len(at_retirement) else np.nan),
               # Total wealth on the first day super can be withdrawn, when that falls after the start.
               "Wealth when super accessible": (float(daily["total"].loc[accessible[0]])
                                                if len(accessible) and accessible[0] > daily.index[0] else np.nan),
               "Largest fall in wealth": largest_fall(daily),
               "Spending paid": float(daily["spending_paid"].sum()), "Spending shortfall": shortfall,
               "Shortfall years": int(sum(r["Shortfall"] > 0 for r in rows)),
               "First shortfall": str(shortfall_days[0].date()) if len(shortfall_days) else "",
               "Outside money runs out": str(depleted[0].date()) if len(depleted) else "",
               "Unpaid tax": float(unpaid),
               "Personal tax assessed": float(sum((a["assessment"].net_tax + a["assessment"].division_293_tax)
                                                  / step(int(a["financial_year"][:4]) + 1)
                                                  for a in (*annual, *(result.partner_annual or ())))),
               "Fund tax": float(daily["fund_tax"].sum()),
               "Division 296 tax": float(daily["division_296"].sum()),
               "Mortgage interest": float(daily["mortgage_interest"].sum()),
               "Mortgage owed at end": float(daily["mortgage"].iloc[-1]),
               "Mortgage paid off": _paid_off(daily["mortgage"]),
               **({"Mortgage fully offset": _covered(nominal["mortgage"], home_part(nominal)),
                   "Interest saved by offset": float(
                       home_part(daily, "interest_saved", "property_interest_saved").sum())} if on_home else {}),
               **({"Offset account at end": float(daily["offset_account"].iloc[-1])} if offset else {}),
               "Home costs": float(daily["home_costs"].sum()),
               "Home value at end": float(daily["home_value"].iloc[-1]),
               "Rent paid": float(daily["rent_paid"].sum()),
               "Moved into the property": (str(daily.index[daily["home_in_wealth"] > 0][0].date())
                                           if (daily["home_in_wealth"] > 0).any() else ""),
               "Property value at end": float(daily["property_value"].iloc[-1]),
               "Investment loan owed at end": float(daily["property_loan"].iloc[-1]),
               "Investment loan paid off": _paid_off(daily["property_loan"]),
               **({"Property loan fully offset": _covered(property_part(nominal, "property_loan", "mortgage"),
                                                          nominal["property_offset" if own_home_loan else "offset_account"]),
                   "Property loan repaid": _paid_off(property_part(nominal, "property_loan", "mortgage")),
                   "Property loan interest": float(property_part(daily, "property_interest", "mortgage_interest").sum()),
                   "Interest saved by property offset": float(
                       daily["property_interest_saved" if own_home_loan else "interest_saved"].sum())} if on_property else {}),
               "Rent received": float(daily["rent"].sum()),
               "Property costs": float(daily["property_costs"].sum()),
               "Investment loan interest": float(daily["property_interest"].sum()),
               "Rental loss carried forward at end": owed["rental_loss_carried_forward"] / end_price,
               # The property is never sold; this shows what selling it could have covered when money first ran out.
               "Property equity when money ran out": (
                   float(daily["property_value"].loc[shortfall_days[0]] - daily["property_loan"].loc[shortfall_days[0]])
                   if len(shortfall_days) and daily["property_value"].iloc[0] > 0 else np.nan),
               "Pension payments": float(daily["pension_payments"].sum()),
               "Pension balance at start": float(daily["pension"].loc[pension_start[0]]) if len(pension_start) else 0.0,
               "Age Pension received": float(daily["age_pension"].sum()),
               "Age Pension first paid": str(age_pension_paid[0].date()) if len(age_pension_paid) else "",
               "First retired-year withdrawal rate": retired_rates[0] if retired_rates else np.nan,
               "Highest withdrawal rate": max(retired_rates) if retired_rates else np.nan,
               "Median withdrawal rate": float(np.median(retired_rates)) if retired_rates else np.nan,
               **spending}
    if couple:
        outcome.update(person_outcome(result, plan, daily, step))
        return outcome, monthly, rows, stage_rows(path, plan, result, daily)
    return outcome, monthly, rows


def _paid_off(owed: pd.Series) -> str:
    """The first day nothing is owed on a mortgage held at the start; empty without one or if never repaid."""
    if owed.iloc[0] <= 0:
        return ""
    clear = owed.index[owed.to_numpy() <= 0]
    return str(clear[0].date()) if len(clear) else ""


def _covered(owed: pd.Series, offset: pd.Series) -> str:
    """The first day an offset account holds what is owed on its loan (to the dollar), or the loan is repaid;
    empty if neither happens."""
    covered = owed.index[offset.to_numpy() >= owed.to_numpy() - 1.0]
    return str(covered[0].date()) if len(covered) else ""


def _retirement_spending(result, nominal, rows, retire, first, cpi):
    """How retirement spending started and how low it went, in today's dollars.

    The starting amount is twelve times the first monthly spending need on or after the retirement date, and the
    starting rate is that annual amount over spendable wealth the day before. The lowest year is the smallest spending
    actually paid in a full retired financial year (shortfalls lower it).
    """
    empty = {"Starting retirement spending": np.nan, "Starting withdrawal rate": np.nan,
             "Lowest retired-year spending": np.nan, "Deepest cut below start": np.nan, "Years below start": 0}
    events = result.events
    if events.empty or "scheduled" not in events:
        return empty
    needs = events.loc[events["event"] == "spending"]
    scheduled = pd.to_datetime(needs["scheduled"])
    after = needs.loc[scheduled >= pd.Timestamp(retire)]
    if after.empty:
        return empty
    when = pd.Timestamp(after["scheduled"].iloc[0])
    annual = 12 * float(after["requested"].iloc[0])
    before = nominal.loc[nominal.index < when, "spendable"]
    wealth = float(before.iloc[-1]) if len(before) else float(nominal["spendable"].iloc[0])
    start = annual / float(flow_deflator([when], first, cpi)[0])
    retired = [r["Spending paid"] for r in rows if r["Full retired year"]]
    lowest = min(retired) if retired else np.nan
    return {"Starting retirement spending": start, "Starting withdrawal rate": annual / wealth if wealth > 0 else np.nan,
            "Lowest retired-year spending": lowest,
            "Deepest cut below start": min(0.0, lowest / start - 1) if retired and start > 0 else np.nan,
            "Years below start": int(sum(v < 0.99 * start for v in retired))}


def strategy_ledgers(plans, market, returns) -> list:
    """Every strategy plan's daily ledger on one market draw, as ``(rule, result)`` pairs in the plans' order.

    The plans differ only in their spending rule, so the days before retirement are calculated once
    (``run_ledger_branches``, ADR 0062). ``result`` is the ``UnsupportedRule`` raised for a strategy the model cannot
    calculate on this draw.
    """
    built = [build_inputs(plan, market=market, returns=returns) for plan in plans]
    scenarios, years = [scenario for _, scenario, _, _ in built], built[0][2]
    # With a wealth target (ADR 0063) the retirement date is found on this draw, and every strategy retires on it. A
    # couple may have a target each (ADR 0070).
    target = wealth_targets(plans[0])
    retiring = None if target is None else (
        lambda day: [retiring_on(plan, scenario, years, day) for plan, scenario in zip(plans, scenarios)])
    results = run_ledger_branches(built[0][0], scenarios, years, target=target, retiring=retiring)
    return [(plan["spending"]["rule"], result) for plan, result in zip(plans, results)]


def plan_ledger(plan, market, returns) -> LedgerResult:
    """One strategy plan's daily ledger on one market draw, with the plan's wealth target applied if it has one."""
    (_, result), = strategy_ledgers([plan], market, returns)
    if isinstance(result, UnsupportedRule):
        raise result
    return result


def retirement_columns(result: LedgerResult, plan: dict, retire: date) -> dict:
    """A path's retirement date and the age it falls at, for its outcome row.

    ``retire`` is the plan's date (never before the first day). A result carries its scenario's date; a wealth
    target can bring it forward on some paths (ADR 0063). For a couple it is the household's date, without an age:
    each person's own date and age are separate columns (``couples.person_outcome``).
    """
    found = result.household_retired
    when = retire if found is None else max(result.daily.index[0].date(), found)
    if is_couple(plan):
        return {"Retirement date": when.isoformat()}
    return {"Retirement date": when.isoformat(), "Retirement age": exact_age(plan["person"]["date_of_birth"], when)}


def _run_chunk(plans, market, indices, paths, retire, cpi):
    """Worker: run every strategy's ledger on several shared draws and keep only their summaries.

    ``plans`` are one plan per compared strategy (``strategy_plan``); each path's draw is used by all of them, so the
    strategies are compared on identical markets. Returns ``(rule, summary)`` pairs. ``retire`` is the plan's
    retirement date; a path whose wealth target was reached earlier is summarised from its own date.
    """
    out = []
    for path, rows in zip(paths, indices):
        for rule, result in strategy_ledgers(plans, market, market.path.returns[rows]):
            if isinstance(result, UnsupportedRule):
                out.append((rule, ({"Path": path, "Status": "unsupported", "Reason": str(result)}, None, [])))
            else:
                when = retirement_columns(result, plans[0], retire)
                outcome, *rest = _summarise(path, result, date.fromisoformat(when["Retirement date"]), cpi,
                                            *([plans[0]] if is_couple(plans[0]) else ()))
                out.append((rule, ({**outcome, **when}, *rest)))
    return out


# Worker processes run below normal priority, so the rest of the computer stays responsive (ADR 0042). The automatic
# count is SHARE_OF_FREE of the hardware threads that other programs leave free when the run starts (ADR 0073), and keeps
# MEMORY_RESERVE of physical memory available.
SHARE_OF_FREE = 0.5
LOAD_SAMPLE = 0.25  # seconds over which the processor's load is measured
MEMORY_RESERVE = 4 * 1024 ** 3
# Measured 2 November 2026: one worker running 50-year ledgers peaked at a 142 MB working set (123 MB committed).
WORKER_MEMORY = 200 * 1024 ** 2


def _processor_times() -> tuple[int, int] | None:
    """(idle, total) processor time since the system started, over all hardware threads, or ``None`` if not reported."""
    if sys.platform == "win32":
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return idle.value, kernel.value + user.value  # Windows counts idle time as kernel time
    try:
        with open("/proc/stat", encoding="ascii") as file:
            fields = [int(field) for field in file.readline().split()[1:9]]
    except (OSError, ValueError):
        return None
    return fields[3] + fields[4], sum(fields)  # idle and waiting for a disk


def processor_load() -> float:
    """The share of the processor in use now, from 0 to 1, measured over ``LOAD_SAMPLE`` seconds; 0 if not reported.

    It is taken before a run, while this program's own workers wait, so it is what other programs are using.
    """
    first = _processor_times()
    if first is None:
        return 0.0
    time.sleep(LOAD_SAMPLE)
    second = _processor_times()
    if second is None or second[1] <= first[1]:
        return 0.0
    return min(1.0, max(0.0, 1 - (second[0] - first[0]) / (second[1] - first[1])))


def available_memory() -> int | None:
    """Physical memory available now, in bytes, or ``None`` where the system does not report it."""
    if sys.platform == "win32":
        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total_physical", ctypes.c_ulonglong),
                        ("available_physical", ctypes.c_ulonglong), ("total_page_file", ctypes.c_ulonglong),
                        ("available_page_file", ctypes.c_ulonglong), ("total_virtual", ctypes.c_ulonglong),
                        ("available_virtual", ctypes.c_ulonglong), ("available_extended", ctypes.c_ulonglong)]

        status = Status()
        status.length = ctypes.sizeof(status)
        return int(status.available_physical) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    try:
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError):
        return None


def worker_count(tasks: int, requested: int | None = None) -> tuple[int, str | None]:
    """Worker processes for ``tasks`` ledger paths, and a note when memory limited the automatic count.

    ``requested`` (the app's *Calculation cores*) or ``FINANCIAL_SIMULATIONS_WORKERS`` sets the count directly;
    it is never more than the number of tasks. Otherwise: one process for four tasks or fewer (starting workers
    costs more than it saves), else the smaller of half the tasks and ``SHARE_OF_FREE`` of the hardware threads that
    other programs leave free now, reduced if the workers would leave less than ``MEMORY_RESERVE`` of physical memory
    available.
    """
    configured = requested or os.environ.get("FINANCIAL_SIMULATIONS_WORKERS")
    if configured:
        return max(1, min(int(configured), tasks)), None
    if tasks <= 4:
        return 1, None
    free = (os.cpu_count() or 2) * (1 - processor_load())
    workers = max(1, min(tasks // 2, round(free * SHARE_OF_FREE)))
    available = available_memory()
    if available is not None:
        fits = max(1, (available - MEMORY_RESERVE) // WORKER_MEMORY)
        if fits < workers:
            return int(fits), (f"Ran the daily ledgers on {fits} worker processes instead of {workers}: only "
                               f"{available / 1024 ** 3:.1f} GB of memory was available.")
    return workers, None


def most_workers() -> int:
    """The most workers the automatic count uses on this computer: its count when no other program is busy."""
    return max(1, round((os.cpu_count() or 2) * SHARE_OF_FREE))


def run_ledgers(plans, market, portfolios, cpi, progress=None, workers=None) -> dict:
    """Run the first ``retirement_paths`` draws for every strategy plan, in ``workers`` processes.

    ``plans`` holds one plan per compared strategy. Returns each strategy's path summaries, by rule, in path order.
    ``progress(done, total)`` counts ledgers (paths times strategies); ``workers=None`` uses ``worker_count``.
    """
    count = plans[0]["market"]["retirement_paths"]
    total = count * len(plans)
    if workers is None:
        workers = worker_count(total)[0]
    chunks = [c for c in np.array_split(np.arange(count), min(count, max(1, workers * 3))) if len(c)]
    out = []
    if workers == 1:
        for chunk in chunks:
            out += _run_chunk(plans, market, portfolios.indices[chunk], chunk.tolist(), portfolios.retirement_start, cpi)
            if progress:
                progress(len(out), total)
    else:
        jobs = [(plans, market, portfolios.indices[chunk], chunk.tolist(), portfolios.retirement_start, cpi) for chunk in chunks]
        for part in spread(_run_chunk, jobs, workers):
            out += part
            if progress:
                progress(len(out), total)
    by_rule = {plan["spending"]["rule"]: [] for plan in plans}
    for rule, summary in out:
        by_rule[rule].append(summary)
    return {rule: sorted(summaries, key=lambda item: item[0]["Path"]) for rule, summaries in by_rule.items()}


_POOL: dict = {}


def spread(task, jobs, workers: int):
    """Yield ``task(*job)`` for each job as it finishes, with at most ``workers`` of them running at once."""
    pool, waiting = _pool(workers), iter(jobs)
    try:
        with _without_main_module():  # workers start lazily inside submit
            running = {pool.submit(task, *job) for job in islice(waiting, workers)}
        while running:
            done, running = wait(running, return_when=FIRST_COMPLETED)
            with _without_main_module():
                running |= {pool.submit(task, *job) for job in islice(waiting, len(done))}
            for future in done:
                yield future.result()
    except BrokenProcessPool:
        _POOL.clear()
        raise


def _pool(workers: int) -> ProcessPoolExecutor:
    """A pool of at least ``workers`` processes, kept between runs: starting processes costs seconds, so later runs
    reuse them. The automatic count moves with the computer's load, so a pool larger than this run needs is kept, and
    ``spread`` leaves the others idle."""
    if _POOL.get("workers", 0) < workers:
        if "pool" in _POOL:
            _POOL["pool"].shutdown(wait=False, cancel_futures=True)
        _POOL.update(workers=workers, pool=ProcessPoolExecutor(max_workers=workers, initializer=_below_normal_priority))
    return _POOL["pool"]


BELOW_NORMAL_PRIORITY_CLASS = 0x4000


def _below_normal_priority() -> None:
    """Worker start-up: yield the CPU to foreground programs whenever they need it."""
    try:
        if sys.platform == "win32":
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
        else:
            os.nice(10)
    except (AttributeError, OSError):
        pass  # priority is a courtesy; the calculation is the same at any priority


def warm_pool(count: int = 100, requested: int | None = None) -> None:
    """Start the worker processes ahead of the first run (the browser app calls this when it loads)."""
    workers = worker_count(count, requested)[0]
    if workers > 1:
        pool = _pool(workers)
        with _without_main_module():
            for _ in range(2 * workers):
                pool.submit(_ready)  # each worker imports the ledger code before the first real task arrives


def _ready() -> int:
    return os.getpid()


THREAD_LIMITS = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}


@contextmanager
def _without_main_module():
    """Stop spawned workers re-importing ``__main__``.

    On Windows a spawned worker re-runs the launching program's main module.
    Under the browser app that is the app script itself, so each worker re-ran
    the whole app (and tried to start pools of its own). Workers start lazily
    inside ``submit``, so every submission hides the main module; workers only
    need this module.
    """
    main = sys.modules.get("__main__")
    spec, path = getattr(main, "__spec__", None), getattr(main, "__file__", None)
    saved = {name: os.environ.get(name) for name in THREAD_LIMITS}
    try:
        # Workers inherit the environment at spawn. One maths-library thread each: by default OpenBLAS reserves a
        # buffer per CPU thread, which committed about 800 MB per worker on a 32-thread machine (64 MB with one).
        os.environ.update(THREAD_LIMITS)
        if main is not None:
            main.__spec__ = None
            if path is not None:
                del main.__file__
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        if main is not None:
            main.__spec__ = spec
            if path is not None:
                main.__file__ = path
