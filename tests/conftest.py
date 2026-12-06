import os

import numpy as np
import pandas as pd
import pytest

from financial_simulations.data.registry import resolve_asset


# The app builds its charts without Altair's schema validation, for speed; under test every chart is validated.
os.environ.setdefault("FINANCIAL_SIMULATIONS_VALIDATE_CHARTS", "1")


LAID_OUT = set()  # the file names of the report pictures laid out so far in this session


@pytest.fixture(autouse=True)
def quick_pictures(request, monkeypatch):
    """Write a blank PNG of each report picture's size instead of drawing its pixels, and lay out in full the first
    picture of each file name in the session.

    Laying out formats and parses every label and tick (an unescaped ``$`` in a title raises here, as it would when
    saving). Each portfolio and strategy of a run writes pictures of the same names from the same code, so the first
    of each name stands for the rest. Drawing pixels is matplotlib's own work, which no test inspects except those
    marked ``pictures``; drawing and laying out every picture took about a third of the suite's time (ADR 0068).
    """
    if request.node.get_closest_marker("pictures"):
        return
    from pathlib import Path

    from matplotlib.figure import Figure
    from PIL import Image

    def savefig(self, fname, *args, **kwargs):
        name = Path(fname).name
        if name not in LAID_OUT:
            self.draw_without_rendering()
            LAID_OUT.add(name)
        width, height = (self.get_size_inches() * self.dpi).round().astype(int)
        Image.new("RGB", (int(width), int(height)), "white").save(fname, format="PNG")

    monkeypatch.setattr(Figure, "savefig", savefig)


@pytest.fixture(scope="session")
def processed_fixture(tmp_path_factory):
    """Two full synthetic years of custom and fund daily observations, written once and only read by tests."""
    root = tmp_path_factory.mktemp("data") / "processed"
    distribution = root / "distributions"
    distribution.mkdir(parents=True)
    dates = pd.bdate_range("2020-01-01", "2021-12-31")
    for j, ticker in enumerate(("USLCAP3x", "ITT3x", "GOLDPM2x", "COMM", "GLSTOCK")):
        asset = resolve_asset(ticker)
        kept = dates.delete(60) if ticker == "ITT3x" else dates
        drift = 0.00015 if ticker == "GLSTOCK" else 0.0002 * (j + 1)
        returns = drift + 0.0005 * np.sin(np.arange(len(kept)) / 13 + j)
        levels = 100 * np.cumprod(1 + returns)
        frame = pd.DataFrame({"Date": kept.strftime("%Y-%m-%d"), "Adj Close": levels,
                              "Total Return": np.r_[np.nan, levels[1:] / levels[:-1] - 1]})
        frame.to_csv(root / asset.filename, index=False)
        cash = np.zeros(len(kept))
        cash[20::63] = 0.002 * (j + 1)
        pd.DataFrame({"Date": kept.strftime("%Y-%m-%d"), "Distribution Return": cash,
                      "Basis": "modeled"}).to_csv(distribution / asset.filename, index=False)
    # A constant exchange rate: converting between currencies leaves every return as it was.
    pd.DataFrame({"Date": dates.strftime("%Y-%m-%d"), "Close": 0.7}).to_csv(root / "fx_aud_usd.csv", index=False)
    fund_returns = np.full(len(dates), 0.00015)
    fund_returns[0] = np.nan
    pd.DataFrame({"Fund": "BND", "Date": dates.strftime("%Y-%m-%d"),
                  "Vendor Total Return": fund_returns,
                  "Distribution Return": np.where(np.arange(len(dates)) % 21 == 0, 0.001, 0.0),
                  "Cash Status": "observed_no_vendor_cash_event"}).to_csv(distribution / "fund_prices.csv", index=False)
    return root
