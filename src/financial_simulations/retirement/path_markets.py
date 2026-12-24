"""One path's sampled markets: each ticker and each entered portfolio compounded daily, with summary statistics.

The daily returns are the joint donor rows drawn for the path (``PortfolioAnalysis.returns_for``), the same rows the
path's tax ledger ran on. Portfolios are compounded as ``analysis._simulate`` compounds them, so a portfolio's
statistics here equal that path's row in ``PortfolioAnalysis.outcomes``.
"""

import numpy as np
import pandas as pd

from financial_simulations.retirement.analysis import COMBINED, _month_ends, _simulate, mixes
from financial_simulations.retirement.real import stock_deflator


PORTFOLIO, ASSET = "Portfolio", "Ticker"
ONE_PORTFOLIO = "Your portfolio"
COMBINED_PORTFOLIO = "Combined portfolio"
TRADING_DAYS = 252  # the annualising convention of the portfolio analysis


def compound(returns: np.ndarray, dates, weights: np.ndarray, rebalance: bool) -> np.ndarray:
    """Value of $1 held at ``weights`` on each date (the first is the opening mark).

    With ``rebalance`` the holdings reset to the weights before the first return observation of each calendar
    year; otherwise the weights drift.
    """
    positions = np.asarray(weights, dtype=float).copy()
    values = np.empty(len(returns) + 1)
    values[0] = positions.sum()
    for step in range(len(returns)):
        if rebalance and dates[step + 1].year != dates[step].year:
            positions = positions.sum() * weights
        positions = positions * (1 + returns[step])
        values[step + 1] = positions.sum()
    return values


def series_name(title: str) -> str:
    """A portfolio's name on a chart of markets: ``Outside super portfolio``, or a couple's title as it is."""
    return title if "·" in title else f"{title} portfolio"


def _portfolios(plan: dict, tickers, shares: dict) -> tuple[dict, dict, dict]:
    """The entered portfolios as ``(weights, rebalance)`` by title, the series drawn for them, and the combined mix.

    Alike portfolios are one series, which is also their combination. Otherwise the last value maps each drawn
    portfolio to its opening share of the combined portfolio (``PortfolioAnalysis.combined_shares``: the opening
    outside investments and super balances), or is empty when both balances are zero. A couple can have more than two
    (``analysis.mixes``).
    """
    entered = {mix["title"]: (np.array([mix["weights"].get(t, 0.0) for t in tickers]), mix["rebalance"]) for mix in mixes(plan)}
    first, *others = entered.values()
    if all(np.allclose(first[0], other[0]) and first[1] == other[1] for other in others):
        return entered, {ONE_PORTFOLIO: first}, {}
    return (entered, {series_name(title): mix for title, mix in entered.items()},
            {series_name(title): share for title, share in (shares or {}).items()})


def group_markets(plan: dict, market, portfolios, members) -> tuple[pd.DataFrame, pd.DataFrame]:
    """A group of paths' markets: the median growth of $1 at each month end, and median statistics, per series.

    The same series, columns and definitions as ``path_markets``. Each path's series is compounded daily by the
    portfolio analysis's own routine (a ticker is a one-ticker portfolio that is never rebalanced); the growth
    frame holds the median across the group's paths at the opening mark and each month end, nominal, and each
    statistic is the median of the paths' own statistics. Each series' median is taken on its own, so the lines
    need not belong to one path.
    """
    dates = tuple(portfolios.dates)
    tickers = tuple(market.path.assets)
    entered, shown, mix = _portfolios(plan, tickers, portfolios.combined_shares)
    accounts = dict(shown)
    for column, ticker in enumerate(tickers):
        accounts[ticker] = (np.eye(len(tickers))[column], False)
    marks = _month_ends(dates)
    series = _simulate(market.path.returns, portfolios.indices[np.asarray(list(members), dtype=int)], dates, accounts, mix, marks)
    if mix:  # the combined portfolio leads
        series = {COMBINED_PORTFOLIO: series.pop(COMBINED), **series}
        shown = {COMBINED_PORTFOLIO: None, **shown}
    months = pd.DatetimeIndex([dates[position] for position in marks], name="Date")
    growth = pd.DataFrame({name: np.median(s.snapshots, axis=0) / 100 for name, s in series.items()}, index=months)
    years = (months[-1] - months[0]).days / 365.25
    prices = float(stock_deflator([months[-1]], months[0], plan["assumptions"]["cpi_annual"])[0])
    rows = []
    for name, s in series.items():
        end = s.terminal / 100
        row = {"Series": name, "Kind": PORTFOLIO if name in shown else ASSET,
               "CAGR": float(np.median(end ** (1 / years) - 1)),
               "CAGR after inflation": float(np.median((end / prices) ** (1 / years) - 1)),
               "Volatility": float(np.median(s.volatility)), "Worst drawdown": float(np.median(s.max_drawdown)),
               "Growth of $1 after inflation": float(np.median(end / prices))}
        for title, (weights, _) in entered.items():
            row[f"{title} weight"] = float(weights[tickers.index(name)]) if name in tickers else np.nan
        rows.append(row)
    return growth, pd.DataFrame(rows)


def path_markets(plan: dict, market, portfolios, path: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Growth of $1 on every observation date, and one row of statistics per series, for one path.

    The growth frame is nominal, indexed by date, with a column per series: the entered portfolios first, then
    each ticker. When the outside and super portfolios hold the same weights and rebalance alike they are one
    series; when they differ a combined portfolio leads: the two held side by side from their opening shares of the
    plan's invested balances and never rebalanced between each other, as in the portfolio analysis. Statistics:
    nominal CAGR, CAGR after the plan's CPI assumption, annualised volatility of daily returns
    (sample standard deviation times the square root of 252), the deepest fall below a previous high, and the
    ending value of $1 in today's dollars.
    """
    returns = portfolios.returns_for(market, path)
    dates = tuple(portfolios.dates)
    tickers = tuple(market.path.assets)
    entered, shown, mix = _portfolios(plan, tickers, portfolios.combined_shares)
    growth = pd.DataFrame({name: compound(returns, dates, weights, rebalance) for name, (weights, rebalance) in shown.items()},
                          index=pd.DatetimeIndex(dates, name="Date"))
    if mix:  # the combined portfolio leads
        growth.insert(0, COMBINED_PORTFOLIO, sum(share * growth[name] for name, share in mix.items()))
        shown = {COMBINED_PORTFOLIO: None, **shown}
    for column, ticker in enumerate(tickers):
        growth[ticker] = np.concatenate(([1.0], np.cumprod(1 + returns[:, column])))
    years = (growth.index[-1] - growth.index[0]).days / 365.25
    prices = float(stock_deflator([growth.index[-1]], growth.index[0], plan["assumptions"]["cpi_annual"])[0])
    rows = []
    for name in growth:
        values = growth[name].to_numpy()
        daily = values[1:] / values[:-1] - 1
        row = {"Series": name, "Kind": PORTFOLIO if name in shown else ASSET,
               "CAGR": float(values[-1] ** (1 / years) - 1), "CAGR after inflation": float((values[-1] / prices) ** (1 / years) - 1),
               "Volatility": float(daily.std(ddof=1) * np.sqrt(TRADING_DAYS)) if len(daily) > 1 else 0.0,
               "Worst drawdown": float((values / np.maximum.accumulate(values) - 1).min()),
               "Growth of $1 after inflation": float(values[-1] / prices)}
        for title, (weights, _) in entered.items():
            row[f"{title} weight"] = float(weights[tickers.index(name)]) if name in tickers else np.nan
        rows.append(row)
    return growth, pd.DataFrame(rows)


def real_growth(growth: pd.DataFrame, cpi: float) -> pd.DataFrame:
    """The growth frame in today's dollars."""
    return growth.div(stock_deflator(growth.index, growth.index[0], cpi), axis=0)
