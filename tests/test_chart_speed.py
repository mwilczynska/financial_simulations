"""Charts that stay quick to draw and to hover: kept specifications, tables sent as JSON and hover cells (ADR 0065)."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("altair")  # the app's packages are an optional install; without them this file is skipped
pytest.importorskip("streamlit")


def table(spec, view):
    """A view's rows, wherever the specification holds them."""
    return view["data"]["values"] if "values" in view["data"] else spec["datasets"][view["data"]["name"]]


def many_paths(count=60, years=6):
    """Month-end wealth for ``count`` paths that fan out, and their outcomes; every fifth path runs out."""
    from financial_simulations.retirement.outcomes import TIERS

    months = pd.date_range("2026-07-31", periods=12 * years, freq="ME")
    steps = np.arange(len(months))
    frames = []
    for path in range(count):
        ruined = path % 5 == 0
        wealth = np.maximum(1e6 - 2e4 * steps, 0.0) if ruined else 1e6 * (1.0 + 0.0004 * path) ** steps
        frames.append(pd.DataFrame({"Date": months, "Path": path, "Status": "depleted" if ruined else "funded",
                                    "Total wealth": wealth + path}))
    paths = pd.concat(frames, ignore_index=True)
    ending = paths.groupby("Path")["Total wealth"].last()
    outcomes = pd.DataFrame({"Path": ending.index, "Outcome": [TIERS[3] if p % 5 == 0 else TIERS[0] for p in ending.index],
                             "Ending wealth": ending.to_numpy()})
    return paths, outcomes


@pytest.mark.parametrize("log", [True, False])
def test_hover_cells_tile_each_year_and_name_the_nearest_path(log):
    from financial_simulations.ui.charts import hover_cells

    dates = pd.to_datetime(["2027-06-30", "2028-06-30", "2029-06-30"])
    wealth = pd.DataFrame({7: [1e5, 2e5, 0.0], 8: [3e5, 2.5e5, 4e6], 9: [9e5, 5e6, 9e6]}, index=dates)
    first, last, top = pd.Timestamp("2026-07-31"), pd.Timestamp("2029-06-30"), 6e6
    cells = hover_cells(wealth, first, last, top, log, bands=64)

    def axis(values):
        return np.sign(values) * np.log1p(np.abs(values) / 1000) if log else values

    assert sorted(cells["Date"].unique()) == list(dates)
    spans = cells.drop_duplicates("Date").sort_values("Date")
    # The years tile the plotted dates, and each date sits inside its own span.
    assert spans["From"].iloc[0] == first and spans["To"].iloc[-1] == last
    assert (spans["From"].iloc[1:].to_numpy() == spans["To"].iloc[:-1].to_numpy()).all()
    assert ((spans["From"] <= spans["Date"]) & (spans["Date"] <= spans["To"])).all()
    for day, column in cells.groupby("Date"):
        # The cells tile the axis from $0 to above the highest path, with no gap or overlap.
        assert column["Low"].iloc[0] == 0 and column["High"].iloc[-1] >= max(top, wealth.loc[day].max())
        assert np.allclose(column["Low"].iloc[1:], column["High"].iloc[:-1])
        assert (column["Path"].to_numpy()[1:] != column["Path"].to_numpy()[:-1]).all()  # neighbours are joined
        assert (column["Total wealth"] == wealth.loc[day, column["Path"]].to_numpy()).all()
        # Any point of the axis belongs to the path nearest it as drawn, to within one band.
        band = axis(np.float64(top)) / 64
        for value in np.linspace(0.0, top, 400):
            cell = column.loc[(column["Low"] <= value) & (value < column["High"])].iloc[0]
            distance = np.abs(axis(wealth.loc[day].to_numpy()) - axis(np.float64(value)))
            assert distance[list(wealth.columns).index(cell["Path"])] <= distance.min() + band
    # Above a linear axis's top the bands go on, so a path that runs off the top can still be pointed at.
    assert cells.loc[cells["Date"] == dates[2], "Path"].iloc[-1] == 9


def test_hover_cells_with_one_path_cover_the_axis():
    from financial_simulations.ui.charts import hover_cells

    dates = pd.to_datetime(["2027-06-30", "2028-06-30"])
    cells = hover_cells(pd.DataFrame({3: [5e5, 6e5]}, index=dates), dates[0], dates[1], 1e6, True)
    assert len(cells) == 2 and (cells["Path"] == 3).all() and (cells["Low"] == 0).all() and (cells["High"] >= 1e6).all()


@pytest.mark.parametrize("log", [True, False])
def test_all_paths_chart_hover_needs_no_point_search(log):
    from financial_simulations.ui import charts
    from financial_simulations.ui.theme import described, drawable

    paths, outcomes = many_paths()
    charts.PEOPLE["births"] = [("Your age", date(1972, 9, 15))]
    try:
        chart, drawn, _ = charts.all_paths_chart(paths, None, outcomes, log=log)
        spec = described(chart)  # validated: the test suite turns Altair's schema validation on
        sent = drawable(chart)
    finally:
        charts.PEOPLE["births"] = []
    assert sum(drawn.values()) == 60
    assert spec["usermeta"] == {"embedOptions": {"renderer": "canvas"}}
    hover = next(p for p in spec["params"] if p["name"] == "path_hover")
    assert "nearest" not in hover["select"]  # the pointer is over one cell; the browser searches nothing
    targets = next(layer for layer in spec["layer"] if layer.get("name") in hover["views"])
    cells = pd.DataFrame(table(spec, targets))
    assert targets["mark"]["type"] == "rect" and targets["mark"]["opacity"] == 0
    # Far fewer hover targets than one for each path and year, and every one names a drawn path and its facts.
    assert len(cells) < 6 * 60 and set(cells["Path"]) <= set(range(60)) and "Age" in cells
    assert [t["field"] for t in targets["encoding"]["tooltip"]][:4] == ["Path", "Date", "Age", "Total wealth"]
    assert targets["transform"][0]["lookup"] == "Path"
    # The highlighted line: one row for each path, unpacked in the browser only for the pointed path.
    line = next(layer for layer in spec["layer"] if any("flatten" in step for step in layer.get("transform", [])))
    rows = table(spec, line)
    quarters = next(p for p in spec["params"] if p["name"] == "path_quarters")["value"]
    assert len(rows) == 60 and all(len(row["w"]) == len(quarters) for row in rows)
    assert [next(iter(step)) for step in line["transform"]] == ["filter", "flatten", "window", "calculate"]
    quarterly = paths.loc[(paths["Path"] == 7) & paths["Date"].dt.strftime("%Y-%m-%d").isin(quarters)]
    assert next(row for row in rows if row["Path"] == 7)["w"] == [int(round(v)) for v in quarterly["Total wealth"]]
    assert quarters[0] == "2026-07-31" and quarters[-1] == "2032-06-30"
    # As sent: the rows of lists stay inside their view as JSON, and every other table is Arrow, converted once.
    sent_line = next(layer for layer in sent["layer"] if any("flatten" in step for step in layer.get("transform", [])))
    assert sent_line["data"]["values"] == rows and all(isinstance(rows, bytes) for rows in sent["datasets"].values())
    assert line["data"]["name"] not in sent["datasets"] and targets["data"]["name"] in sent["datasets"]


def test_compare_wealth_chart_follows_the_pointer_with_one_strip_a_month():
    import altair as alt
    from financial_simulations.ui.more_pages import wealth_chart
    from financial_simulations.ui.theme import specification

    months = pd.date_range("2026-07-31", periods=36, freq="ME")
    lines = pd.concat([pd.DataFrame({"Date": months, "Portfolio": key, "Median": 1e6 + scale * np.arange(36),
                                     "P10": 8e5 + scale * np.arange(36) / 2}) for key, scale in (("a", 1e4), ("b", 2e4))])
    names, labels = {"a": "First", "b": "Second"}, ["First", "Second"]
    colour = alt.Color("Portfolio:N", scale=alt.Scale(domain=labels, range=["#2a78d6", "#eb6834"]))
    for low in (False, True):
        spec = specification(*wealth_chart(lines, names, colour, "Portfolio", labels, low, None, "compare_test"), validate=True)
        assert spec["usermeta"] == {"embedOptions": {"renderer": "canvas"}}
        cursor = next(p for p in spec["params"] if p["name"] == "compare_cursor")
        assert "nearest" not in cursor["select"] and len(cursor["views"]) == 1
        targets = next(layer for layer in spec["layer"] if layer.get("name") in cursor["views"])
        strips = spec["datasets"][targets["data"]["name"]]
        assert targets["mark"]["type"] == "rect" and len(strips) == 36
        # One tooltip lists every compared result, and the 10th percentiles when they are drawn.
        titles = [t.get("title") for t in targets["encoding"]["tooltip"]]
        assert titles[-len(labels) * (2 if low else 1):] == (
            ["First: median", "Second: median", "First: 10th percentile", "Second: 10th percentile"] if low else labels)
        assert strips[5]["m1"] == 1e6 + 2e4 * 5 and (strips[5]["p0"] == 8e5 + 1e4 * 5 / 2 if low else "p0" not in strips[5])


def test_kept_results_are_worked_out_once_and_dropped_when_the_results_change():
    import streamlit as st
    from financial_simulations.ui import theme
    from financial_simulations.ui.state import RESULT_CACHES, clear_result_caches

    clear_result_caches()
    calls = []

    def make(value):
        return lambda: calls.append(value) or value

    assert theme.once(("a", 1), make("first")) == "first" and theme.once(("a", 1), make("again")) == "first"
    assert theme.once(("a", 2), make("second")) == "second" and calls == ["first", "second"]
    # The most recently used keys are kept.
    for i in range(theme.CHARTS_KEPT - 1):
        theme.once(("a", 1), make("unused"))
        theme.once(("fill", i), make(i))
    kept = st.session_state["result_cache"]
    assert len(kept) == theme.CHARTS_KEPT and ("a", 1) in kept and ("a", 2) not in kept
    for name in RESULT_CACHES:
        st.session_state[name] = {"stale": 1}
    clear_result_caches()
    assert not any(name in st.session_state for name in RESULT_CACHES)
    assert theme.once(("a", 1), make("fresh")) == "fresh"
    clear_result_caches()


def test_only_tables_with_lists_are_written_into_the_views_that_use_them():
    from financial_simulations.ui.theme import inlined, packed

    lists = [{"Day": date(2026, 7, 31), "w": [1, 2]}, {"Day": date(2026, 8, 31), "w": [3, 4]}]
    spec = {"datasets": {"a": lists, "b": [{"k": 1, "n": {"x": 1}}], "flat": [{"v": 1.5}], "top": [{"t": [1]}]},
            "data": {"name": "top"}, "config": {"data": {"name": "a"}},
            "layer": [{"data": {"name": "a"}, "mark": "line"},
                      {"data": {"name": "a", "format": {"parse": {"Day": "date"}}}, "mark": "point",
                       "transform": [{"lookup": "k", "from": {"data": {"name": "b"}, "key": "k", "fields": ["n"]}}]},
                      {"data": {"name": "flat"}, "mark": "rule"}]}
    made = inlined(spec)
    text = [{"Day": "2026-07-31", "w": [1, 2]}, {"Day": "2026-08-31", "w": [3, 4]}]
    assert made["layer"][0]["data"] == {"values": text}
    assert made["layer"][1]["data"] == {"format": {"parse": {"Day": "date"}}, "values": text}
    assert made["layer"][1]["transform"][0]["from"]["data"] == {"values": [{"k": 1, "n": {"x": 1}}]}
    # A table of plain cells stays named, and so does the table the top level uses (Streamlit would take top-level
    # rows out again); both go as Arrow, converted once.
    assert made["layer"][2]["data"] == {"name": "flat"} and made["data"] == {"name": "top"}
    assert made["datasets"] == {"flat": [{"v": 1.5}], "top": [{"t": [1]}]} and made["config"] == spec["config"]
    sent = packed(made)
    assert all(isinstance(rows, bytes) for rows in sent["datasets"].values()) and packed(sent)["datasets"] == sent["datasets"]
    assert spec["layer"][0]["data"] == {"name": "a"} and spec["datasets"]["a"] is lists  # the given dictionary is untouched
    assert "datasets" not in inlined({"datasets": {"a": lists}, "layer": [{"data": {"name": "a"}, "mark": "line"}]})
    plain = {"mark": "line", "data": {"name": "flat"}, "datasets": {"flat": [{"v": 1.5}]}}
    assert inlined(plain) is plain and inlined(sent) is sent
