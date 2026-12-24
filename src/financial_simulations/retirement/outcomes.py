"""How each retirement path fared: outcome tiers, Age Pension reliance and average retirement spending (ADR 0048).

Risk of ruin alone misses the paths that never ran out but fell far enough to live on the Age Pension. Each
calculated path is therefore put in one of four tiers, the worst it reached:

* **Ran out**: the ledger's ``depleted`` status (unpaid spending or tax, or tax owed at the horizon that the money
  left cannot settle).
* **Full Age Pension**: funded, with at least one financial year paid ``FULL_RATE_SHARE`` or more of the maximum
  single rate. The maximum rate is paid only when both means tests reduce it by nothing, so assessable assets are
  below the full-pension limit: the path is close to ruin. A couple's year is compared with the partnered maximum of
  everyone old enough to be paid in it.
* **Part Age Pension**: funded and paid some Age Pension, never a full-rate year.
* **Self-funded**: funded and never paid any Age Pension.

The same four names label each path's state in each financial year (``yearly_states``), where *Ran out* means a
shortfall in that year or an earlier one.

Amounts are in today's dollars, as in ``paths._summarise``. A path's average retired-year spending is the mean of
*spending paid* over its full retired financial years, so shortfalls lower it.
"""

from datetime import date, timedelta

import numpy as np
import pandas as pd

from financial_simulations.retirement.couples import PEOPLE, own
from financial_simulations.retirement.plan import holders, is_couple, retirement_window
from financial_simulations.retirement.real import year_deflator
from financial_simulations.rules.au.age_pension import FORTNIGHTS, maximum_rate
from financial_simulations.rules.au.parameters import load_ruleset
from financial_simulations.rules.au.projection import ProjectionAssumptions, project_rulesets
from financial_simulations.rules.au.superannuation import birthday


TIERS = ("Self-funded", "Part Age Pension", "Full Age Pension", "Ran out")
# A year counts as full rate at 95% of 26 maximum fortnights: the first fortnights after a threshold moves, and
# rounding, can leave a full pensioner slightly under 26 times the rate.
FULL_RATE_SHARE = 0.95

# Groups of paths ranked by ending wealth: (name, lowest rank share, highest rank share).
PATH_GROUPS = (("Worst 1%", 0.0, 0.01), ("Worst 5%", 0.0, 0.05), ("Worst 10%", 0.0, 0.10),
               ("Middle 10% (45th to 55th percentile)", 0.45, 0.55), ("Best 10%", 0.90, 1.0), ("Best 1%", 0.99, 1.0))


def full_age_pension_by_year(plan: dict) -> pd.Series:
    """The household's maximum Age Pension for a whole financial year, in today's dollars, by the year it ends in: the
    single maximum, or a couple's partnered maximum for each person whose first payment falls by the end of that year
    (one of them in the years before that, when nothing is paid).

    Twenty-six fortnights of that year's projected maximum rate (basic rate indexed to wages, supplements to CPI,
    as the ledger pays it), deflated on the same financial-year step as the ledger's flows.
    """
    start = date.fromisoformat(plan["plan"]["start_date"])
    first = start.year if start.month >= 7 else start.year - 1
    last = first + int(plan["plan"]["years"]) + 1
    cpi = plan["assumptions"]["cpi_annual"]
    rules = project_rulesets(load_ruleset("2026-27"), f"{last}-{(last + 1) % 100:02d}",
                             ProjectionAssumptions(cpi, plan["assumptions"]["wage_growth_annual"]))
    couple = is_couple(plan)
    turning = [birthday(holder["person"]["date_of_birth"], next(iter(rules.values()))["age_pension_age"])
               for holder in holders(plan)]
    paid = lambda rule: max(1, sum(day + timedelta(days=14) <= rule.end for day in turning)) if couple else 1
    return pd.Series({int(label[:4]) + 1: (paid(rule) * FORTNIGHTS * maximum_rate(rule, couple=couple)
                                           / year_deflator(int(label[:4]) + 1, start, cpi))
                      for label, rule in rules.items()}, name="Full Age Pension", dtype=float)


def yearly_states(paths: pd.DataFrame, annual: pd.DataFrame, full_rate) -> pd.DataFrame:
    """Each calculated path's state in each financial year: ``Path``, ``FY ending`` and ``State`` (one of ``TIERS``).

    *Ran out* is absorbing: it holds from the first year with a shortfall. A path that is ``depleted`` without any
    spending shortfall (unpaid tax, or tax owed at the horizon it cannot settle) is marked in its last year.
    """
    frame = annual[["Path", "FY ending", "Shortfall", "Age Pension"]].sort_values(["Path", "FY ending"]).reset_index(drop=True)
    short = frame.groupby("Path")["Shortfall"].cumsum() > 0
    depleted = set(paths.loc[paths["Status"] == "depleted", "Path"])
    last = frame.groupby("Path")["FY ending"].transform("max") == frame["FY ending"]
    short |= last & frame["Path"].isin(depleted)
    limit = FULL_RATE_SHARE * frame["FY ending"].map(pd.Series(full_rate, dtype=float))
    full = frame["Age Pension"] >= limit.fillna(np.inf)
    state = np.select([short, full, frame["Age Pension"] > 0], [TIERS[3], TIERS[2], TIERS[1]], TIERS[0])
    return frame[["Path", "FY ending"]].assign(State=state)


def state_shares(states: pd.DataFrame) -> pd.DataFrame:
    """The share of paths in each state in each financial year, every state present in every year."""
    counts = states.groupby(["FY ending", "State"]).size().unstack(fill_value=0).reindex(columns=list(TIERS), fill_value=0)
    shares = counts.div(counts.sum(axis=1), axis=0)
    long = shares.reset_index().melt("FY ending", var_name="State", value_name="Share")
    return long.assign(Paths=counts.reset_index().melt("FY ending")["value"].to_numpy())


def path_outcomes(paths: pd.DataFrame, annual: pd.DataFrame, full_rate) -> pd.DataFrame:
    """The calculated paths with their outcome tier, Age Pension reliance and average retired-year spending."""
    calculated = paths.loc[paths["Status"] != "unsupported"].copy()
    by_path = lambda series: calculated["Path"].map(series)
    # Counted from the payments themselves, not the yearly states: a path that ran out can also have full-rate years.
    limit = FULL_RATE_SHARE * annual["FY ending"].map(pd.Series(full_rate, dtype=float))
    full_years = annual.loc[annual["Age Pension"] >= limit.fillna(np.inf)].groupby("Path").size()
    paid_years = annual.loc[annual["Age Pension"] > 0].groupby("Path").size()
    retired = annual.loc[annual["Full retired year"]].groupby("Path")
    spending, pension = retired["Spending paid"].sum(), retired["Age Pension"].sum()
    calculated["Average retired-year spending"] = by_path(retired["Spending paid"].mean())
    calculated["Retired years"] = by_path(retired.size()).fillna(0).astype(int)
    calculated["Age Pension years"] = by_path(paid_years).fillna(0).astype(int)
    calculated["Full Age Pension years"] = by_path(full_years).fillna(0).astype(int)
    calculated["Age Pension share of retired spending"] = by_path((pension / spending.where(spending > 0)))
    calculated["Outcome"] = np.select([calculated["Status"] == "depleted", calculated["Full Age Pension years"] > 0,
                                       calculated["Age Pension years"] > 0], [TIERS[3], TIERS[2], TIERS[1]], TIERS[0])
    return calculated


def retirement_ages(plan: dict, paths: pd.DataFrame, who: str = "you") -> dict | None:
    """With a wealth target (ADR 0063): when the calculated paths retired; ``None`` for a plan without one.

    For a couple ``who`` (``you`` or ``partner``) says whose retirement, and it is ``None`` when that person has no
    target of their own.

    ``ages`` are the paths' retirement ages in ascending order; ``reached`` is the share of paths whose target was
    reached before the latest age (``latest``). ``earliest`` is the first age the target may retire them at (0 for
    none) and ``rule`` how the target and the planned age combine (``plan.retirement_window``, ADR 0066).
    """
    couple = is_couple(plan)
    holder = holders(plan)[PEOPLE.index(who)]
    column, person = own("Retirement age", who) if couple else "Retirement age", holder["person"]
    if not person.get("retire_at_wealth") or column not in paths:
        return None
    ages = np.sort(paths.loc[paths["Status"] != "unsupported", column].dropna().to_numpy(dtype=float))
    if not len(ages):
        return None
    earliest, latest = retirement_window(holder)
    return {"ages": ages, "median": float(np.median(ages)), "P10": float(np.quantile(ages, 0.1)),
            "P90": float(np.quantile(ages, 0.9)), "reached": float((ages < latest).mean()), "latest": latest,
            "earliest": earliest, "rule": person.get("retire_at_wealth_rule", "either"),
            "target": person["retire_at_wealth"], "measure": person.get("retire_at_wealth_measure", "total")}


def retired_by_age(ages) -> pd.DataFrame:
    """The share of paths retired by each age at which a path retired, for a stepped line."""
    return pd.DataFrame({"Age": ages, "Share retired": np.arange(1, len(ages) + 1) / len(ages)})


BAND_WIDTHS = (0.25, 0.5, 1.0, 2.0)  # years of age in one bar of the retirement-age histogram (ADR 0069)
BAND_NAMES = {0.25: "quarter year", 0.5: "half year", 1.0: "year", 2.0: "two years"}


def band_width(ages) -> float:
    """The narrowest of ``BAND_WIDTHS`` that keeps the histogram to about the square root of the paths in bars.

    Between 8 and 40 bars over the ages from the first retirement to the latest age: 100 paths over ten years of
    age give one-year bands, 1,000 give half years.
    """
    ages = np.asarray(ages, dtype=float)
    span = max(float(ages.max() - ages.min()), 1.0)
    bars = min(max(np.sqrt(len(ages)), 8.0), 40.0)
    return next((w for w in BAND_WIDTHS if span / w <= bars), BAND_WIDTHS[-1])


def retirement_kinds(summary: dict) -> list:
    """How a path came to retire, in drawing order: on turning the earliest age, on reaching the target, or at the
    latest age short of it. The first only for a window with an earliest age (``retirement_ages``)."""
    return ([f"At the target on turning {summary['earliest']}"] if summary["earliest"] else []) + [
        "Reached the target", f"Short of the target at {summary['latest']}"]


def retirement_bands(summary: dict, width: float | None = None) -> pd.DataFrame:
    """The share of paths retiring in each band of age, split by how they retired, for a histogram (ADR 0069).

    Bands are ``width`` years wide (``band_width`` when not given), start on multiples of it and include their
    lower edge, so a path retiring on a birthday counts in the band that starts there. A path retiring exactly at
    the earliest age was at the target at the close before that birthday; one retiring exactly at the latest age
    did not reach it before (the card's *Reached the target early* counts the others). Each row is one band and
    kind with at least one path: ``From``, ``To``, ``How``, ``Paths`` and ``Share`` of all the paths.
    """
    ages = np.asarray(summary["ages"], dtype=float)
    width = width or band_width(ages)
    earliest, latest = summary["earliest"], summary["latest"]
    kinds = retirement_kinds(summary)
    how = np.where(ages >= latest, kinds[-1], np.where((ages <= earliest) & bool(earliest), kinds[0], kinds[-2]))
    start = np.floor(ages / width + 1e-9) * width  # a birthday on a band's edge falls in the band it starts
    frame = pd.DataFrame({"From": start, "How": how}).groupby(["From", "How"]).size().rename("Paths").reset_index()
    frame["How"] = pd.Categorical(frame["How"], kinds, ordered=True)
    frame = frame.sort_values(["From", "How"], ignore_index=True)
    frame["How"] = frame["How"].astype(str)
    frame.insert(1, "To", frame["From"] + width)
    frame["Share"] = frame["Paths"] / len(ages)
    return frame


def tier_shares(outcomes: pd.DataFrame) -> pd.Series:
    """The share of calculated paths in each tier, in ``TIERS`` order."""
    return outcomes["Outcome"].value_counts(normalize=True).reindex(list(TIERS), fill_value=0.0)


def ending_percentiles(calculated: pd.DataFrame) -> dict:
    """Each calculated path's ending-wealth percentile: (rank + 0.5) / count x 100, so ranks spread over 0 to 100."""
    ordered = calculated.sort_values("Ending wealth")["Path"].tolist()
    return {path: (i + 0.5) / len(ordered) * 100 for i, path in enumerate(ordered)}


def group_members(calculated: pd.DataFrame, low: float, high: float) -> list:
    """Paths whose ending-wealth rank falls in [low, high) of the calculated paths; always at least one."""
    ordered = calculated.sort_values("Ending wealth")["Path"].tolist()
    n = len(ordered)
    first = min(int(np.floor(round(low * n, 9))), n - 1)
    last = max(first + 1, int(np.ceil(round(high * n, 9))))
    return [int(p) for p in ordered[first:last]]


def path_groups(outcomes: pd.DataFrame) -> dict:
    """Named groups of paths: everyone, each outcome tier that has paths, then the ending-wealth groups."""
    groups = {"All paths": outcomes["Path"].astype(int).tolist()}
    for tier in TIERS:
        members = outcomes.loc[outcomes["Outcome"] == tier, "Path"].astype(int).tolist()
        if members:
            groups[tier] = members
    for name, low, high in PATH_GROUPS:
        groups[name] = group_members(outcomes, low, high)
    return groups


def group_spending(outcomes: pd.DataFrame, groups: dict | None = None) -> pd.DataFrame:
    """Average retired-year spending by group of paths: the median path and the 10th to 90th percentile range.

    One row per group with ``Paths``, ``Share``, ``Median``, ``P10``, ``P90`` (of each path's average retired-year
    spending), ``Lowest year (median)`` and ``Ending wealth (median)``. Groups with no retired year are left out.
    """
    rows = []
    for name, members in (groups or path_groups(outcomes)).items():
        part = outcomes.loc[outcomes["Path"].isin(members)]
        spending = part["Average retired-year spending"].dropna()
        if spending.empty:
            continue
        lowest = part["Lowest retired-year spending"].dropna() if "Lowest retired-year spending" in part else spending.iloc[:0]
        rows.append({"Group": name, "Kind": "All" if name == "All paths" else "Outcome" if name in TIERS else "Ending wealth",
                     "Paths": len(part), "Share": len(part) / len(outcomes),
                     "Median": float(spending.median()), "P10": float(spending.quantile(0.1)),
                     "P90": float(spending.quantile(0.9)),
                     "Lowest year (median)": float(lowest.median()) if len(lowest) else np.nan,
                     "Ending wealth (median)": float(part["Ending wealth"].median())})
    return pd.DataFrame(rows, columns=["Group", "Kind", "Paths", "Share", "Median", "P10", "P90", "Lowest year (median)",
                                       "Ending wealth (median)"])
