"""Today's dollars: the planner's results deflated by the CPI assumption.

Today's dollars are dollars of the plan's opening date. A balance on date ``d``
is divided by ``(1 + cpi) ** ((d - start).days / 365.25)``. Money that flows
during a financial year (salary, spending, tax, returns) is divided by
``(1 + cpi) ** n``, where ``n`` is the number of whole financial years since
the opening year. That is the step on which spending is indexed each 1 July,
so spending that keeps its buying power shows the same amount every year. A
withdrawal rate is computed from nominal amounts (``paths.py``): stepped flows
over day-deflated wealth would not keep the nominal ratio for a start after
1 July.

Prices keep rising inside a year while flows are stepped, so real wealth
changes by more than the sum of real flows. ``household_flows`` reports that
difference as the ``Inflation`` flow: the buying power wealth lost that year.

The ledger itself stays nominal, because tax law works in nominal dollars.
Only reporting is converted.
"""

from datetime import date

import numpy as np
import pandas as pd

from financial_simulations.retirement.ledger import OWNERS


STOCKS = ("cash", "outside_investments", "accumulation", "pension", "mortgage", "property_value", "property_loan", "home_value", "home_in_wealth", "total",
          "spendable", "pending_contributions", "tax_liabilities", "offset_account", "property_offset")
FLOWS = ("market_pnl", "salary", "employer_contributions", "contributions_tax", "spending_paid", "shortfall", "tax_paid",
         "tax_unpaid", "fund_tax", "distributions", "pension_payments", "lump_sums", "interest", "age_pension", "division_296",
         "mortgage_interest", "mortgage_repaid", "rent", "property_costs", "property_interest", "property_loan_repaid",
         "property_growth", "home_costs", "home_growth", "rent_paid", "interest_saved", "property_interest_saved")


def _fy_end(day) -> int:
    return day.year + (day.month >= 7)


def stock_deflator(dates, start, cpi: float) -> np.ndarray:
    """Price level on each date relative to ``start``: divide a balance by it."""
    days = (pd.DatetimeIndex(dates) - pd.Timestamp(start)).days.to_numpy()
    return (1 + cpi) ** (days / 365.25)


def flow_deflator(dates, start, cpi: float) -> np.ndarray:
    """Price step for money flowing on each date: whole financial years since the opening year."""
    index = pd.DatetimeIndex(dates)
    years = np.asarray(index.year, dtype=np.int64) + np.asarray(index.month >= 7) - _fy_end(pd.Timestamp(start))
    return (1 + cpi) ** years


def year_deflator(fy_ending: int, start, cpi: float) -> float:
    """Price step for a whole financial year, given the calendar year it ends in."""
    return (1 + cpi) ** (int(fy_ending) - _fy_end(pd.Timestamp(start)))


def _kind(column: str) -> str:
    """The household column a ledger column belongs to: ``salary`` for a couple's ``salary_partner``."""
    name, _, owner = column.rpartition("_")
    return name if owner in OWNERS else column


def real_daily(daily: pd.DataFrame, cpi: float) -> pd.DataFrame:
    """A ledger's daily frame in today's dollars (dollars of its first day), a couple's own columns included."""
    start = daily.index[0]
    real = daily.copy()
    stocks = [c for c in real if _kind(c) in STOCKS]
    flows = [c for c in real if _kind(c) in FLOWS]
    real[stocks] = real[stocks].div(stock_deflator(real.index, start, cpi), axis=0)
    real[flows] = real[flows].div(flow_deflator(real.index, start, cpi), axis=0)
    return real


def real_events(events: pd.DataFrame, start, cpi: float) -> pd.DataFrame:
    """Event amounts in today's dollars, each on its date's financial-year step (for yearly transfer totals)."""
    if events.empty:
        return events
    real = events.copy()
    real["amount"] = real["amount"] / flow_deflator(pd.to_datetime(real["date"]), start, cpi)
    return real


def real_on(amount: float, day: date, start, cpi: float) -> float:
    """One balance on ``day`` in today's dollars."""
    return float(amount / stock_deflator([day], start, cpi)[0])
