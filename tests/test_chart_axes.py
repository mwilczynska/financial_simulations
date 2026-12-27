"""Dollar axes whose labels tell their ticks apart, from a dollar to hundreds of millions."""

import pandas as pd
import pytest

pytest.importorskip("altair")  # the app's packages are an optional install; without them this file is skipped
pytest.importorskip("streamlit")


def test_a_log_axis_is_labelled_between_the_powers_of_ten():
    from financial_simulations.ui.charts import symlog_axis

    axis = symlog_axis(4.5e7).to_dict()
    assert axis["values"] == [0, 1e4, 3e4, 1e5, 3e5, 1e6, 3e6, 1e7, 3e7]
    # Vega drops every other tick beyond its own count for the chart's height unless it is given theirs.
    assert axis["tickCount"] == len(axis["values"]) and axis["labelOverlap"] is False
    assert symlog_axis(5e5).to_dict()["values"][:4] == [0, 1e3, 3e3, 1e4]
    # Up to $10,000 the scale is nearly linear: Vega spaces the ticks evenly.
    assert "values" not in symlog_axis(1.27).to_dict()


@pytest.mark.parametrize("symlog", [True, False])
def test_amounts_of_a_few_dollars_show_their_cents(symlog):
    from financial_simulations.ui.charts import band_chart

    def tooltips(scale):
        months = pd.date_range("2030-01-31", periods=3, freq="ME")
        frame = pd.DataFrame({"Date": months, **{q: [0.0, scale, 1.27 * scale] for q in ("P05", "P25", "P50", "P75", "P95")}})
        spec = band_chart(frame, "Home value", symlog=symlog).to_dict()  # validated: the test suite turns that on
        assert "',.2f'" in spec["layer"][0]["encoding"]["y"]["axis"]["labelExpr"]  # a tick at $0.20 is not labelled $0
        return {tip["format"] for tip in spec["layer"][0]["encoding"]["tooltip"] if tip["field"].startswith("P")}

    assert tooltips(1.0) == {"$,.2f"} and tooltips(1e6) == {"$,.0f"}
