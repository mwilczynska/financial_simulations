"""Financial-year money in and out for one daily ledger path, for plain-language reporting.

``household_flows`` splits each year's change in total wealth into money
arriving (take-home salary, super contributions), money leaving (spending,
tax) and investment returns. Its rows reconcile exactly with the ledger's
daily wealth identity. ``account_flows`` shows money moving into and out of
each investment account. Investment returns and super distributions
reinvested inside super are excluded there, because they are growth, not a
transfer.
"""

from datetime import date

import numpy as np
import pandas as pd

from financial_simulations.rules.au.parameters import load_ruleset
from financial_simulations.rules.au.superannuation import access_date, birthday, exact_age


HOUSEHOLD = (("salary", "Take-home salary", 1), ("employer_contributions", "Super contributions", 1),
             ("market_pnl", "Investment returns", 1), ("interest", "Interest on cash", 1), ("age_pension", "Age Pension", 1),
             ("spending_paid", "Spending", -1),
             ("tax_paid", "Income tax", -1), ("contributions_tax", "Contributions tax", -1),
             ("fund_tax", "Super fund tax", -1), ("division_296", "Division 296 tax", -1),
             ("mortgage_interest", "Mortgage interest", -1), ("home_costs", "Home costs", -1), ("rent_paid", "Rent paid", -1),
             ("rent", "Rent", 1),
             ("property_costs", "Property costs", -1), ("property_interest", "Investment loan interest", -1),
             ("property_growth", "Property value growth", 1))


TAXES = ("Income tax", "Contributions tax", "Super fund tax", "Division 296 tax")
TAX = "Tax"
PROPERTY_FLOWS = ("Rent", "Property costs", "Investment loan interest", "Property value growth")
PROPERTY = "Investment property"
HOME_FLOWS = ("Mortgage interest", "Home costs", "Rent paid")
HOME = "Home"
# Flows drawn as one in charts: their combined effect on wealth is read together.
FOLDS = ((TAXES, TAX), (PROPERTY_FLOWS, PROPERTY), (HOME_FLOWS, HOME))


def fold_taxes(flows: pd.DataFrame) -> pd.DataFrame:
    """``household_flows`` rows with the four taxes added into one ``Tax`` flow per year, the investment property's
    rent, costs, loan interest and value growth into one ``Investment property`` flow, and mortgage interest and the
    home's running costs into one ``Home`` flow, for charts.

    Sixteen flows are too many colours to tell apart, and each group is read together. Sums are unchanged, so the
    flows still add up to the net change in wealth; the yearly tables keep each flow.
    """
    for members, name in FOLDS:
        chosen = flows["Flow"].isin(members)
        if not chosen.any():
            continue
        keys = [c for c in flows.columns if c not in ("Flow", "AUD")]
        folded = flows.loc[chosen].groupby(keys, as_index=False, sort=False)["AUD"].sum().assign(Flow=name)
        flows = pd.concat([flows.loc[~chosen], folded[flows.columns]], ignore_index=True)
    return flows


def fold_tax_columns(annual: pd.DataFrame) -> pd.DataFrame:
    """A per-path yearly frame with its ``Flow: <tax>`` columns added into one ``Flow: Tax`` column, its property
    flows into ``Flow: Investment property`` and its home flows into ``Flow: Home``."""
    for members, name in FOLDS:
        columns = [f"Flow: {member}" for member in members if f"Flow: {member}" in annual]
        if columns:
            annual = annual.drop(columns=columns).assign(**{f"Flow: {name}": annual[columns].sum(axis=1)})
    return annual


def financial_year_end(day) -> int:
    """The calendar year in which the 1 July to 30 June financial year containing ``day`` ends."""
    return day.year + (day.month >= 7)


def _financial_years(index: pd.DatetimeIndex) -> pd.Index:
    """``financial_year_end`` of every date in a daily index, computed for the whole index at once."""
    return index.year + (index.month >= 7)


def year_spans(index: pd.DatetimeIndex) -> list:
    """``(financial year end, first row, row after the last)`` for each financial year of an index in date order."""
    years = np.asarray(_financial_years(index))
    starts = np.flatnonzero(np.r_[True, years[1:] != years[:-1]])
    return [(int(years[begin]), int(begin), int(end)) for begin, end in zip(starts, np.r_[starts[1:], len(years)])]


def _total(values: np.ndarray):
    """The sum of a column's rows as ``Series.sum`` gives it: NumPy's sum, with a missing value counted as zero."""
    total = values.sum()
    return total if total == total else np.nansum(values)


def yearly_flows(daily: pd.DataFrame, inflation: bool = False) -> list:
    """``household_flows`` as one record per financial year: ``FY ending``, ``Opening``, ``Closing``, ``Days`` and
    ``flows`` (label to signed AUD, in ``HOUSEHOLD`` order, then ``Inflation`` when asked for).

    The path summary reads these directly; building a frame for each of thousands of paths cost more than the sums
    (ADR 0062). Each sum is NumPy's sum of the year's rows of one column, as it was through the frame.
    """
    if not daily.index.is_monotonic_increasing:
        raise ValueError("The daily frame must be in date order.")
    total = daily["total"].to_numpy()
    columns = [(daily[column].to_numpy(dtype=float), label, sign) for column, label, sign in HOUSEHOLD if column in daily]
    absent = [label for column, label, _ in HOUSEHOLD if column not in daily]
    years = []
    for year, begin, end in year_spans(daily.index):
        sums = [(_total(values[begin:end]), label, sign) for values, label, sign in columns]
        if begin:
            opening = float(total[begin - 1])
        else:
            # Before the first day: its closing wealth less the day's own flows.
            opening = float(total[0] - float(sum(sign * _total(values[:1]) for values, _, sign in columns)))
        closing = float(total[end - 1])
        flows = {label: sign * float(value) for value, label, sign in sums}
        flows.update({label: 0.0 for label in absent})
        flows = {label: flows[label] for _, label, _ in HOUSEHOLD}
        if inflation:
            flows["Inflation"] = closing - opening - float(sum(sign * value for value, _, sign in sums))
        years.append({"FY ending": year, "Opening": opening, "Closing": closing, "Days": end - begin, "flows": flows})
    return years


def household_flows(daily: pd.DataFrame, inflation: bool = False) -> pd.DataFrame:
    """One row per financial year and flow; ``AUD`` is signed (in positive, out negative).

    ``Opening`` and ``Closing`` are total wealth before the year's first day and
    at its last; ``Net change`` equals the sum of the year's flows. For a frame
    in today's dollars (``real_daily``) pass ``inflation=True``: an
    ``Inflation`` flow then carries the buying power wealth lost in the year, so
    the flows still sum to the net change.
    """
    return pd.DataFrame([{"FY ending": year["FY ending"], "Flow": label, "AUD": amount, "Opening": year["Opening"],
                          "Closing": year["Closing"], "Net change": year["Closing"] - year["Opening"], "Days": year["Days"]}
                         for year in yearly_flows(daily, inflation) for label, amount in year["flows"].items()])


def account_flows(daily: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """Money into (+) and out of (−) outside investments, super accumulation and the pension, by financial year."""
    rows = []

    def add(day, account, label, amount):
        if abs(amount) > 1e-9:
            rows.append({"FY ending": financial_year_end(day), "Account": account, "Flow": label, "AUD": float(amount)})

    yearly = daily.groupby(_financial_years(daily.index)).sum(numeric_only=True)
    for year, values in yearly.iterrows():
        d = date(int(year), 6, 30)
        add(d, "Super (accumulation)", "Contributions after 15% tax", values["employer_contributions"] - values["contributions_tax"])
        add(d, "Super (accumulation)", "Fund tax", -values["fund_tax"])
        add(d, "Super (accumulation)", "Lump sums withdrawn", -values["lump_sums"])
        add(d, "Account-based pension", "Pension payments", -values["pension_payments"])
        if "division_296" in values:
            add(d, "Super (accumulation)", "Division 296 tax released", -values["division_296"])
        if "mortgage_repaid" in values:
            # The loan as an account: interest adds to what is owed; repayments (required and extra, less any redrawn)
            # reduce it.
            add(d, "Mortgage", "Interest charged", values["mortgage_interest"])
            add(d, "Mortgage", "Repaid, net of redraws", -values["mortgage_repaid"])
        if "property_loan_repaid" in values:
            add(d, "Investment loan", "Interest charged", values["property_interest"])
            add(d, "Investment loan", "Repaid", -values["property_loan_repaid"])
            add(d, "Investment property", "Value growth", values["property_growth"])
    if not events.empty:
        purpose = events["purpose"] if "purpose" in events else pd.Series("", index=events.index)
        kind = events["event"]
        # Only these events are transfers; selecting them first avoids walking every event row by row.
        wanted = (((kind == "buy") & (events["account"] == "outside") & (purpose == "investment"))
                  | ((kind == "sale") & (purpose == "withdrawal"))
                  | kind.isin(("pension_commencement", "non_concessional_contribution")))
        chosen = events.loc[wanted]
        for when, event, amount in zip(chosen["date"], chosen["event"], chosen["amount"]):
            d = when if isinstance(when, date) else pd.Timestamp(when).date()
            if event == "buy":
                add(d, "Outside investments", "Savings invested", amount)
            elif event == "sale":
                add(d, "Outside investments", "Sold to pay spending or tax", -amount)
            elif event == "pension_commencement":
                add(d, "Super (accumulation)", "Moved to pension", -amount)
                add(d, "Account-based pension", "Moved from super", amount)
            else:
                add(d, "Super (accumulation)", "Non-concessional contributions", amount)
    frame = pd.DataFrame(rows, columns=["FY ending", "Account", "Flow", "AUD"])
    return frame.groupby(["FY ending", "Account", "Flow"], as_index=False)["AUD"].sum()


def median_retirement(plan, retirement_paths) -> date | None:
    """With a wealth target (ADR 0063), the middle retirement date of the paths (one path's own date); else None."""
    if not plan["person"].get("retire_at_wealth") or "Retirement date" not in retirement_paths:
        return None
    days = sorted(date.fromisoformat(day).toordinal() for day in retirement_paths["Retirement date"].dropna())
    return date.fromordinal(days[(len(days) - 1) // 2]) if days else None


def milestones(plan, start, end, retire=None, typical=False):
    """Retirement, super access and pension start as dated markers, with their financial-year positions.

    ``retire`` is the retirement date to mark when a wealth target sets it path by path (ADR 0063): one path's own
    date, or with ``typical`` the paths' median. Without it the latest retirement age is marked: the plan's
    retirement age, or with a target the latest age of its window (``plan.retirement_window``).
    """
    from financial_simulations.retirement.plan import retirement_window

    born = plan["person"]["date_of_birth"]
    age = retirement_window(plan)[1]
    planned = birthday(born, age)
    targeted = bool(plan["person"].get("retire_at_wealth"))
    if retire is None:
        retire, label = planned, f"Retire {'by' if targeted else 'at'} {age}"
    else:
        label = (f"Retire at {age}" if retire == planned else f"Retire at {exact_age(born, retire):.1f}") + (
            " (median)" if typical and targeted else "")
    events = {retire: [label]}
    events.setdefault(access_date(born, load_ruleset("2026-27"), retire), []).append("Super accessible")
    if plan["pension"]["start_age"]:
        events.setdefault(max(start, birthday(born, int(plan["pension"]["start_age"]))), []).append("Pension starts")
    rows = []
    for i, (day, labels) in enumerate(sorted((d, l) for d, l in events.items() if start < d <= end)):
        fy_end = day.year + (day.month >= 7)
        fraction = (day - date(fy_end - 1, 7, 1)).days / 365.25
        rows.append({"Date": pd.Timestamp(day), "Event": " · ".join(labels), "FY ending": fy_end,
                     "Position": fy_end - 0.5 + fraction, "Offset": 10 + 15 * i})
    return pd.DataFrame(rows, columns=["Date", "Event", "FY ending", "Position", "Offset"])
