"""Side-by-side summaries of compared spending strategies or portfolios, shared by the app and the PNG review plots
(ADRs 0045 and 0064).

Every strategy and every portfolio ran on the same market paths (ADR 0044), so a difference between two columns
comes from the strategy or the portfolio alone. Amounts are in today's dollars. Medians and percentiles are taken
across paths separately for each measure and each date or year, so they need not come from the same path.
"""

import numpy as np
import pandas as pd

from financial_simulations.reporting.palette import BOLD_SERIES
from financial_simulations.retirement.couples import PEOPLE, own
from financial_simulations.retirement.flows import HOUSEHOLD, OWN_SALARIES
from financial_simulations.retirement.outcomes import (TIERS, full_age_pension_by_year, path_outcomes, retired_by_age,
                                                       retirement_ages)
from financial_simulations.retirement.plan import holders, is_couple


# Short names and fixed colours by strategy, never by rank. The four colours are the first four slots of the
# reference categorical palette and passed its validator (lightness, chroma, colour-vision separation) on a light
# surface; two are below 3:1 contrast, so every chart carries a legend and the statistics table.
STRATEGY_NAMES = {"fixed": "Fixed", "guyton_klinger": "Guyton–Klinger", "vanguard": "Vanguard", "percent": "% of wealth"}
STRATEGY_COLOURS = {"fixed": "#2a78d6", "guyton_klinger": "#eb6834", "vanguard": "#1baf7a", "percent": "#eda100"}

# Flows that leave wealth are shown as positive amounts paid; the others keep their sign.
OUTFLOWS = tuple(label for _, label, sign in HOUSEHOLD if sign < 0)
FLOW_CHOICES = tuple(label for _, label, _ in (HOUSEHOLD[0], *OWN_SALARIES, *HOUSEHOLD[1:])) + ("Inflation",)
DEFAULT_FLOW = "Spending"


def _share(mask) -> float:
    return float(np.mean(mask)) if len(mask) else np.nan


def _quantile(values, q) -> float:
    values = pd.Series(values, dtype=float).dropna()
    return float(values.quantile(q)) if len(values) else np.nan


def retired_spending(run) -> pd.Series:
    """Each calculated path's total spending paid over its full retired financial years, today's dollars."""
    annual = run.retirement_annual
    if annual.empty:
        return pd.Series(dtype=float)
    retired = annual.loc[annual["Full retired year"]]
    totals = retired.groupby("Path")["Spending paid"].sum()
    return totals.reindex(annual["Path"].unique()).dropna()


# (measure, kind, how): kind is "money" or "share"; how computes the value from one strategy's PlanRun and its
# paths' outcome tiers (``outcomes.path_outcomes``, ADR 0048).
MEASURES = (
    ("Paths that ran out", "share", lambda run, outcomes: _share(outcomes["Outcome"] == TIERS[3])),
    ("Paths that reached the full Age Pension", "share", lambda run, outcomes: _share(outcomes["Outcome"] == TIERS[2])),
    ("Paths on a part Age Pension", "share", lambda run, outcomes: _share(outcomes["Outcome"] == TIERS[1])),
    ("Average retired-year spending: median", "money",
     lambda run, outcomes: _quantile(outcomes["Average retired-year spending"], 0.5)),
    ("Average retired-year spending: 10th percentile", "money",
     lambda run, outcomes: _quantile(outcomes["Average retired-year spending"], 0.1)),
    ("Starting retirement spending (median)", "money",
     lambda run, outcomes:_quantile(_calculated(run)["Starting retirement spending"], 0.5)),
    ("Spending over full retired years: median", "money", lambda run, outcomes:_quantile(retired_spending(run), 0.5)),
    ("Spending over full retired years: 10th percentile", "money", lambda run, outcomes:_quantile(retired_spending(run), 0.1)),
    ("Lowest retired year's spending: median", "money",
     lambda run, outcomes:_quantile(_calculated(run)["Lowest retired-year spending"], 0.5)),
    ("Lowest retired year's spending: 10th percentile", "money",
     lambda run, outcomes:_quantile(_calculated(run)["Lowest retired-year spending"], 0.1)),
    ("Paths with any spending shortfall", "share", lambda run, outcomes:_share(_calculated(run)["Spending shortfall"] > 0)),
    ("Paths that ever spent below the start", "share", lambda run, outcomes:_share(_calculated(run)["Years below start"] > 0)),
    ("Ending wealth after tax owed: median", "money",
     lambda run, outcomes:_quantile(_calculated(run)["Ending wealth after tax owed"], 0.5)),
    ("Ending wealth after tax owed: 10th percentile", "money",
     lambda run, outcomes:_quantile(_calculated(run)["Ending wealth after tax owed"], 0.1)),
)


def _calculated(run) -> pd.DataFrame:
    paths = run.retirement_paths
    return paths.loc[paths["Status"] != "unsupported"]


def portfolio_colours(names) -> dict:
    """Each compared portfolio's colour, by its position in the plan: the bold set's drawing order (ADR 0059)."""
    return {name: BOLD_SERIES[i % len(BOLD_SERIES)] for i, name in enumerate(names)}


def _retirement(key, who="you"):
    def how(run, outcomes):
        summary = retirement_ages(run.plan, run.retirement_paths, who)
        return np.nan if summary is None else summary[key]
    return how


# Extra rows for compared portfolios (ADR 0064). With a wealth target each portfolio retires at its own ages; kind
# "age" is years. A fall is a negative share, so its 10th percentile is a deep fall.
RETIREMENT_MEASURES = (
    ("Retirement age: median", "age", _retirement("median")),
    ("Retirement age: 10th percentile (early)", "age", _retirement("P10")),
    ("Retirement age: 90th percentile (late)", "age", _retirement("P90")),
    ("Paths that reached the wealth target early", "share", _retirement("reached")),
)
FALL_MEASURES = (
    ("Largest fall in wealth: median", "share",
     lambda run, outcomes: _quantile(_calculated(run)["Largest fall in wealth"], 0.5)),
    ("Largest fall in wealth: 10th percentile", "share",
     lambda run, outcomes: _quantile(_calculated(run)["Largest fall in wealth"], 0.1)),
)


def portfolio_measures(plan: dict) -> tuple:
    """The rows for compared portfolios: when the paths retire (with a wealth target), the strategies' rows, and
    the largest fall in wealth. A couple's retirement rows are for each person with a target of their own."""
    if is_couple(plan):
        retiring = tuple((own(name, who), kind, _retirement(key, who))
                         for who, holder in zip(PEOPLE, holders(plan)) if holder["person"].get("retire_at_wealth")
                         for (name, kind, _), key in zip(RETIREMENT_MEASURES, ("median", "P10", "P90", "reached")))
    else:
        retiring = RETIREMENT_MEASURES if plan["person"].get("retire_at_wealth") else ()
    return (*retiring, *MEASURES, *FALL_MEASURES)


def comparison_table(strategies: dict, measures=MEASURES, outcomes: dict | None = None) -> pd.DataFrame:
    """One row per measure, one column per strategy (by rule) or portfolio (by name), plus the measure's kind.

    ``outcomes`` gives each result's ``path_outcomes`` table when the caller already has it.
    """
    if outcomes is None:
        outcomes = {rule: path_outcomes(run.retirement_paths, run.retirement_annual, full_age_pension_by_year(run.plan))
                    for rule, run in strategies.items()}
    rows = []
    for measure, kind, how in measures:
        rows.append({"Measure": measure, "Kind": kind,
                     **{rule: how(run, outcomes[rule]) for rule, run in strategies.items()}})
    return pd.DataFrame(rows)


def retirement_age_lines(runs: dict, column: str = "Portfolio", who: str = "you") -> pd.DataFrame:
    """With a wealth target: the share of paths retired by each age, for each compared result. Empty without one.
    For a couple ``who`` says whose retirement."""
    frames = []
    for name, run in runs.items():
        summary = retirement_ages(run.plan, run.retirement_paths, who)
        if summary is not None:
            frames.append(retired_by_age(summary["ages"]).assign(**{column: name}))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["Age", "Share retired", column])


def wealth_lines(strategies: dict, column: str = "Strategy") -> pd.DataFrame:
    """Median and 10th-percentile total wealth at each month end, by strategy, today's dollars."""
    frames = []
    for rule, run in strategies.items():
        grouped = run.wealth_paths.groupby("Date")["Total wealth"]
        frame = pd.DataFrame({"Median": grouped.median(), "P10": grouped.quantile(0.1)}).reset_index()
        frames.append(frame.assign(**{column: rule}))
    return pd.concat(frames, ignore_index=True)


def yearly_medians(strategies: dict, flow: str = DEFAULT_FLOW, retired_only: bool = True,
                   column: str = "Strategy") -> pd.DataFrame:
    """The median of one money in and out flow in each financial year, across paths, by strategy.

    Outflows (spending and taxes) are positive amounts paid. ``retired_only`` keeps full retired years, where the
    strategies differ; before retirement every strategy is the same.
    """
    field, sign = f"Flow: {flow}", -1.0 if flow in OUTFLOWS else 1.0
    frames = []
    for rule, run in strategies.items():
        annual = run.retirement_annual
        if field not in annual:
            continue
        if retired_only:
            annual = annual.loc[annual["Full retired year"]]
        medians = (sign * annual[field]).groupby(annual["FY ending"]).median()
        frames.append(pd.DataFrame({"FY ending": medians.index.astype(int), column: rule, "Value": medians.to_numpy()}))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["FY ending", column, "Value"])


def available_flows(strategies: dict) -> list:
    """The flows any strategy recorded, in the money in and out order."""
    present = {c.removeprefix("Flow: ") for run in strategies.values() for c in run.retirement_annual.columns
               if c.startswith("Flow: ")}
    return [flow for flow in FLOW_CHOICES if flow in present]
