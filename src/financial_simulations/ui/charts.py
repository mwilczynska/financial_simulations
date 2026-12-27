"""Chart builders for the browser app. Each returns an Altair chart; ``theme.draw`` styles and shows it.

Shared conventions: time runs on the x axis as dates or as financial years ending 30 June; amounts are today's
dollars; dashed vertical lines mark retirement, super access, the pension start and a move into the investment property;
drag pans and Shift+scroll zooms.
"""

from datetime import date
import json
import warnings

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from financial_simulations.reporting.palette import (ACCOUNT_COLOURS, MORTGAGE_COLOUR, MOVED_HOME_COLOUR, OFFSET_COLOUR,
                                                     PROPERTY_COLOUR,
                                                     PROPERTY_LOAN_COLOUR, ADDED_COLOUR, AXIS, BLUE, FLOW_COLOURS, INK,
                                                     INK_SECONDARY, MUTED, NET_COLOUR, OWNER_COLOURS, SPLIT_COLOURS, SURFACE,
                                                     TICKER_COLOURS, TIER_COLOURS, portfolio_palette)
from financial_simulations.retirement.couples import named, own, owner_names
from financial_simulations.retirement.flows import MOVE_IN
from financial_simulations.retirement.outcomes import TIERS
from financial_simulations.retirement.plan import holders, is_couple, people_names, whose
from financial_simulations.rules.au.superannuation import age_on
from financial_simulations.ui.state import compact
from financial_simulations.ui.theme import MEDIUM, SHORT, TALL


YEAR_TITLE = "Year ending 30 June"
# The ways a couple's wealth can be stacked (ADRs 0072 and 0075). One person's is always by account.
BY_ACCOUNT, BY_PERSON, BY_BOTH = WEALTH_VIEWS = ("By account", "By person", "By person and account")
# The people of the plan on screen, set before results are drawn (``set_people``): each one's birth date and what their
# age is called in a hover box. ``plan`` is a couple's, for the names in their charts; None for one person.
PEOPLE = {"births": [], "plan": None}
ZOOM_COUNT = [0]
SHOWN_PATHS = 300  # funded paths drawn; every path that ran out is drawn as well
ADDED_LABEL, NET_LABEL = "Added to outside investments (line)", "Net change in wealth (line)"
OFFSET_LABEL = "Added to offset account, net (line)"
# Transfers from cash, drawn as dashed lines: the legend's name for each, its title in hover boxes and its colour.
ADDITIONS = {ADDED_LABEL: ("Added to outside investments", ADDED_COLOUR),
             OFFSET_LABEL: ("Added to offset account, net", OFFSET_COLOUR[1])}
# The yearly table's column for each (``retirement_annual``).
ADDITION_COLUMNS = {ADDED_LABEL: "Added to outside investments", OFFSET_LABEL: "Added to offset account"}
BAND_NAMES = {"P05": "5th percentile (1 in 20 paths lower)", "P25": "25th percentile", "P50": "Median",
              "P75": "75th percentile", "P95": "95th percentile (1 in 20 paths higher)"}


def set_people(plan):
    """Say whose results the charts are about, for ages in hover boxes and a couple's names."""
    names = [f"{whose(name)} age" for name in people_names(plan)] if is_couple(plan) else ["Your age"]
    PEOPLE.update(births=[(title, date.fromisoformat(holder["person"]["date_of_birth"]))
                          for title, holder in zip(names, holders(plan))], plan=plan if is_couple(plan) else None)


def zoomable(chart):
    """Drag to pan and Shift+scroll to zoom; plain scrolling keeps scrolling the page."""
    # Explicit unique names: auto-generated ones can collide in layered charts ("Duplicate signal name").
    ZOOM_COUNT[0] += 1
    zoom = alt.selection_interval(bind="scales", zoom="wheel![event.shiftKey]", name=f"zoom_{ZOOM_COUNT[0]}")
    if isinstance(chart, alt.LayerChart):
        chart.layer[0] = chart.layer[0].add_params(zoom)
        return chart
    return chart.add_params(zoom)


def year_axis(frame, field="Date"):
    span = (pd.to_datetime(frame[field]).max() - pd.to_datetime(frame[field]).min()).days / 365.25
    return alt.Axis(format="%Y", tickCount=max(4, min(12, int(span / (5 if span >= 25 else 2 if span >= 12 else 1)))),
                    labelOverlap=True)


def fy_axis(frame, field="FY ending"):
    years = frame[field]
    step = 5 if years.nunique() >= 25 else 2 if years.nunique() >= 12 else 1
    return alt.Axis(format="d", values=[y for y in range(int(years.min()), int(years.max()) + 1) if y % step == 0 or step == 1],
                    title=YEAR_TITLE)


def fy_scale(frame, field="FY ending", pad=0.6):
    return alt.Scale(domain=[int(frame[field].min()) - pad, int(frame[field].max()) + pad], nice=False)


def money_axis(**options):
    """Dollar ticks, compact from $10,000 up ($250k, $1.5m), with cents on a tick between whole dollars ($0.20)."""
    size = "abs(datum.value)"
    return alt.Axis(labelExpr=f"(datum.value < 0 ? '-$' : '$') + ({size} >= 1e6 ? format({size} / 1e6, ',~f') + 'm' : "
                              f"{size} >= 1e4 ? format({size} / 1e3, '~f') + 'k' : "
                              f"format({size}, abs({size} - round({size})) > 1e-6 ? ',.2f' : ',.0f'))", **options)


def log_axis(low, high, **options):
    """A dollar axis for a log scale: a tick at each power of ten (and at 3 times it when the range is short)."""
    powers = range(int(np.floor(np.log10(max(low, 1e-9)))), int(np.ceil(np.log10(high))) + 1)
    steps = (1, 3) if len(powers) <= 4 else (1,)
    ticks = [m * 10.0 ** p for p in powers for m in steps if low <= m * 10.0 ** p <= high]
    return alt.Axis(values=ticks, format="$,.0f", **options)


def symlog_axis(upper):
    """A dollar axis for a symlog scale: $0, then 1 and 3 times each power of ten ($10k, $30k, $100k, ... $1m). Up to
    $10,000 the scale is close enough to linear for evenly spaced ticks."""
    if upper <= 1e4:
        return money_axis()
    powers = range(4 if upper >= 1e6 else 3, 13)
    ticks = [0, *[step * 10 ** power for power in powers for step in (1, 3) if step * 10 ** power <= upper]]
    # Vega thins out more ticks than its own count for the chart's height, so the count is given too.
    return money_axis(values=ticks, tickCount=len(ticks), labelOverlap=False)


AGES = ("Age", "Age 2")  # one column for each person


def add_age(frame, field="Date"):
    """Add each person's age (whole years on that date, or at 30 June for a financial year) as the ``AGES`` columns."""
    if not PEOPLE["births"] or field not in frame:
        return frame

    def age(value, born):
        day = date(int(value), 6, 30) if field == "FY ending" else pd.Timestamp(value).date()
        return age_on(born, day) if day >= born else None

    # A long table repeats each date for every series or path, so the age is worked out once for each date.
    codes, values = pd.factorize(frame[field])
    frame = frame.copy()
    for column, (_, born) in zip(AGES, PEOPLE["births"]):
        ages = [age(value, born) for value in values]
        frame[column] = [ages[code] for code in codes]
    return frame


def age_tooltip(frame):
    return [alt.Tooltip(f"{column}:Q", title=title, format="d") for column, (title, _) in zip(AGES, PEOPLE["births"])
            if column in frame]


def period(end_year):
    """Plain wording for an Australian financial year, e.g. 2027 -> 'Jul 2026 – Jun 2027'."""
    return f"Jul {int(end_year) - 1} – Jun {int(end_year)}"


def with_period(frame, years=None):
    """Add ``Period`` (the financial year in words) and each person's age at its 30 June (``FY Age``, ``FY Age 2``).

    ``years`` gives each row's financial year when the frame has no ``FY ending`` column.
    """
    years = list(frame["FY ending"] if years is None else years)
    ages = {f"FY {column}": [age_on(born, date(int(y), 6, 30)) for y in years]
            for column, (_, born) in zip(AGES, PEOPLE["births"])}
    return frame.assign(Period=[period(y) for y in years], **ages)


def year_tooltip():
    """Tooltip rows for a frame from ``with_period``: the year, then each age on its own row."""
    ages = [alt.Tooltip(f"FY {column}:Q", title=f"{title} at 30 June", format="d")
            for column, (title, _) in zip(AGES, PEOPLE["births"])]
    return [alt.Tooltip("Period:N", title="Year"), *ages]


def milestone_layers(marks, x="Date:T"):
    """Dashed vertical lines and labels for life events, as layers for a flat layered chart."""
    if marks is None or marks.empty:
        return []
    return [alt.Chart(marks).mark_rule(strokeDash=[4, 3], color=MUTED, strokeWidth=1).encode(
                x=x, tooltip=["Event:N", alt.Tooltip("Date:T", format="%d %b %Y")]),
            alt.Chart(marks).mark_text(align="left", dx=5, fontSize=11, color=INK_SECONDARY).encode(
                x=x, y=alt.Y("Offset:Q", scale=None), text="Event:N")]


def with_milestones(chart, marks, x="Date:T"):
    layers = milestone_layers(marks, x)
    return alt.layer(chart, *layers) if layers else chart


def zero_rule():
    return alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=AXIS).encode(y="y:Q")


def quantile_bands(frame, by, field):
    q = frame.groupby(by)[field].quantile([0.05, 0.25, 0.5, 0.75, 0.95]).unstack().reset_index()
    q.columns = [by, "P05", "P25", "P50", "P75", "P95"]
    if by == "FY ending":
        q["Period"] = q[by].map(period)
    return q


def band_chart(frame, title, *, log=False, symlog=False, color=BLUE, percent=False, x="Date:T", marks=None, height=MEDIUM):
    """Hoverable percentile bands (5th-95th, 25th-75th, median) with zoom and optional life-event lines."""
    if x == "Date:T":
        xs = alt.X("Date:T", title=None, axis=year_axis(frame))
    else:
        field = x.split(":")[0]
        xs = alt.X(x, scale=fy_scale(frame, field, 0.5),
                   axis=fy_axis(frame, field) if field == "FY ending" else alt.Axis(format="d", title=None))
    if symlog:
        scale, axis = alt.Scale(type="symlog", constant=1000, zero=True), symlog_axis(float(frame["P95"].max()))
    elif log:
        low, high = float(frame["P05"].min()) * 0.9, float(frame["P95"].max()) * 1.1
        scale, axis = alt.Scale(type="log", domain=[low, high], nice=False), log_axis(low, high)
    else:
        scale, axis = alt.Scale(zero=True), alt.Axis(format=".0%") if percent else money_axis()
    number = ".1%" if percent else "$,.2f" if float(frame["P95"].max()) < 10 else "$,.0f"
    y = alt.Y("P05:Q", title=title, scale=scale, axis=axis)
    frame = add_age(frame, "Date" if x == "Date:T" else x.split(":")[0])
    when = (alt.Tooltip("Date:T", format="%b %Y") if x == "Date:T" else
            alt.Tooltip("Period:N", title="Year") if "Period" in frame else alt.Tooltip(x, format="d"))
    tooltip = [when, *age_tooltip(frame), *[alt.Tooltip(f"{q}:Q", title=BAND_NAMES[q], format=number) for q in BAND_NAMES]]
    base = alt.Chart(frame)
    outer = base.mark_area(opacity=0.14, color=color).encode(x=xs, y=y, y2="P95:Q", tooltip=tooltip)
    inner = base.mark_area(opacity=0.26, color=color).encode(x=xs, y="P25:Q", y2="P75:Q", tooltip=tooltip)
    median = base.mark_line(color=color, strokeWidth=2).encode(x=xs, y="P50:Q", tooltip=tooltip)
    chart = zoomable(alt.layer(outer, inner, median).properties(height=height))
    if marks is not None:
        if x != "Date:T":  # keep event labels inside the financial-year domain
            field = x.split(":")[0]
            marks = marks.loc[marks["Position"].between(frame[field].min() - 0.5, frame[field].max() + 0.5)]
        chart = with_milestones(chart, marks, "Date:T" if x == "Date:T" else "Position:Q")
    return chart


def own_accounts(plan) -> dict:
    """Each of a couple's own accounts in stacking order: the ledger's column, then what it is called and its colour."""
    kinds = {"outside_investments": "Investments", "accumulation": "Super", "pension": "Pension"}
    split = {column: column.rpartition("_") for column in SPLIT_COLOURS}
    return {column: (named(plan, own(kinds[kind], who)), SPLIT_COLOURS[column]) for column, (kind, _, who) in split.items()}


def accounts(daily, view=BY_ACCOUNT):
    """Balances by account in a fixed order, with any loans as negative balances, and their labels and colours.

    The accounts are assets, then an investment property's value and the home you moved into (both in total
    wealth); each loan column appears only when something is
    owed on the path, so the sum of a row is total wealth net of the loans. A couple's accounts can be grouped by whose they
    are instead (``BY_PERSON``): shared cash, each person's investments and super together, and joint investments; or shown
    one by one (``BY_BOTH``), leaving out those that stay empty. An offset account comes after cash, when it holds something.
    """
    offset = {"offset_account": OFFSET_COLOUR} if "offset_account" in daily and (daily["offset_account"] > 0.005).any() else {}
    if view == BY_BOTH:
        held = {column: band for column, band in own_accounts(PEOPLE["plan"]).items() if (daily[column] > 0.005).any()}
        colours = {"cash": ("Shared cash", OWNER_COLOURS["cash"]), **offset, **held}
        frame = daily[list(colours)].copy()
    elif view == BY_PERSON:
        names = {"cash": "Shared cash", **{column: name for column, (name, _) in offset.items()}, **owner_names(PEOPLE["plan"])}
        frame = pd.DataFrame({"cash": daily["cash"], **{column: daily[column] for column in offset},
                              **{who: daily[[f"{name}_{who}" for name in (
                                  "outside_investments", "accumulation", "pension")]].sum(axis=1) for who in ("you", "partner")},
                              "joint": daily["outside_investments_joint"]})
        frame = frame[[who for who in names if who != "joint" or (frame["joint"] > 0.005).any()]]
        colours = {who: offset.get(who) or (names[who], OWNER_COLOURS[who]) for who in frame}
    else:
        colours = {"cash": ACCOUNT_COLOURS["cash"], **offset, **ACCOUNT_COLOURS}
        frame = daily[list(colours)].copy()
    for column, colour in (("property_value", PROPERTY_COLOUR), ("home_in_wealth", MOVED_HOME_COLOUR)):
        if column in daily and (daily[column] > 0.005).any():
            colours[column] = colour
            frame[column] = daily[column]
    for column, colour in (("mortgage", MORTGAGE_COLOUR), ("property_loan", PROPERTY_LOAN_COLOUR)):
        if column in daily and (daily[column] > 0.005).any():
            colours[column] = colour
            # Always a trace below zero: an exact zero is stacked on top of the accounts, so the month a loan is repaid drew
            # a line from the axis to the top of the stack.
            frame[column] = -daily[column].clip(lower=1e-6)
    return frame, colours


def wrapped_legend(names) -> dict:
    """The ``legend`` of a colour with more names than fit on one line across the page: two lines."""
    return {"legend": alt.Legend(columns=(len(names) + 1) // 2)} if len(names) > 8 else {}


def balances_chart(daily, height=MEDIUM, x=None, zoom=True, view=BY_ACCOUNT, **axis):
    """Stacked month-end balances by account, in a fixed account order and colour; a mortgage stacks below zero.

    ``x`` replaces the date encoding and ``zoom=False`` leaves zooming to the caller, for a panel of a stacked chart.
    """
    frame, colours = accounts(daily, view)
    labels = [v[0] for v in colours.values()]
    monthly = frame.resample("ME").last().reset_index()
    long = monthly.melt("Date", var_name="account", value_name="balance")
    long["Account"] = long["account"].map(lambda a: colours[a][0])
    long["order"] = long["account"].map(list(colours).index)
    long["Total"] = long.groupby("Date")["balance"].transform("sum")
    long["Share"] = long["balance"] / long["Total"].where(long["Total"] > 0)
    long = add_age(long)
    chart, _ = toggle(alt.Chart(long).mark_area(stroke=SURFACE, strokeWidth=1).encode(
        x=x if x is not None else alt.X("Date:T", title=None, axis=year_axis(long)),
        y=alt.Y("balance:Q", stack="zero", title="Today's dollars", axis=money_axis(**axis)),
        color=alt.Color("Account:N", sort=labels, scale=alt.Scale(domain=labels, range=[v[1] for v in colours.values()]),
                        **wrapped_legend(labels)),
        order=alt.Order("order:Q"),
        tooltip=[alt.Tooltip("Date:T", format="%b %Y"), *age_tooltip(long), "Account:N",
                 alt.Tooltip("balance:Q", title="Balance", format="$,.0f"),
                 alt.Tooltip("Share:Q", title="Share of wealth", format=".0%"),
                 alt.Tooltip("Total:Q", title="Total wealth", format="$,.0f")],
    ).properties(height=height), "Account", labels, "accounts")
    return zoomable(chart) if zoom else chart


def shown_paths(paths):
    """Paths to draw: every depleted path, and up to SHOWN_PATHS funded paths spread evenly across ending wealth.

    Spacing by ending-wealth rank keeps the sample's spread the same as the full set's, so the grey density is a
    fair picture of the distribution while the browser handles a bounded number of lines.
    """
    ending = paths.sort_values("Date").groupby("Path").agg(Status=("Status", "first"), End=("Total wealth", "last"))
    depleted = ending.index[ending["Status"] == "depleted"].tolist()
    funded = ending.loc[ending["Status"] != "depleted"].sort_values("End")
    if len(funded) > SHOWN_PATHS:
        funded = funded.iloc[np.unique(np.linspace(0, len(funded) - 1, SHOWN_PATHS).round().astype(int))]
    return funded.index.tolist(), depleted


# How each tier's lines are drawn in the all-paths image: (line width, opacity for a few lines, for many lines).
TIER_LINES = {TIERS[0]: (0.9, 0.4, 0.08), TIERS[1]: (1.0, 0.8, 0.35), TIERS[2]: (1.2, 0.9, 0.5), TIERS[3]: (1.3, 0.9, 0.4)}


def paths_image(paths, by_tier, first, last, top, wide):
    """The drawn paths as one transparent PNG data URL, in the chart's exact (linear or symlog) space.

    ``by_tier`` maps each outcome tier to its drawn paths. Self-funded paths are translucent grey, so overlaps darken
    where most paths went; the Age Pension tiers and the paths that ran out are drawn over them in their colours.
    """
    import base64
    import io

    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.collections import LineCollection
    from matplotlib.figure import Figure
    from PIL import Image

    fig = Figure(figsize=(14, 6), dpi=120)
    fig.patch.set_alpha(0)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.patch.set_alpha(0)
    span = (last - first) or pd.Timedelta(days=1)

    def transform(values):
        # Vega's symlog with constant C maps y to sign(y) * log1p(|y| / C); reproduce it so pixels line up.
        return np.sign(values) * np.log1p(np.abs(values) / 1000) if wide else values

    # Every row's point at once, then split by path in each path's own row order.
    # Timedelta division, not raw integers: pandas may store the dates in microseconds rather than nanoseconds.
    points = np.column_stack((((pd.to_datetime(paths["Date"]) - first) / span).to_numpy(dtype=float),
                              transform(paths["Total wealth"].to_numpy(dtype=float))))
    codes, names = pd.factorize(paths["Path"])
    lines = dict(zip(names, np.split(points[np.argsort(codes, kind="stable")], np.cumsum(np.bincount(codes))[:-1])))
    for tier in TIERS:
        chosen = by_tier.get(tier, [])
        width, few, many = TIER_LINES[tier]
        # About 45 overlapping lines reach full darkness, so a large group is drawn lighter and does not hide the rest.
        alpha = float(np.clip(45 * few / max(len(chosen), 1), many, few))
        segments = [lines[p] for p in chosen]
        if segments:
            ax.add_collection(LineCollection(segments, colors="#3d3d3d" if tier == TIERS[0] else TIER_COLOURS[tier],
                                             linewidths=width, alpha=alpha))
    ax.set_xlim(0, 1)
    ax.set_ylim(transform(np.array([0.0]))[0], transform(np.array([top]))[0])
    # Drawn straight to pixels: saving a PNG only to read it back for the palette step took as long as drawing.
    canvas = FigureCanvasAgg(fig)
    canvas.draw()
    rendered = Image.frombuffer("RGBA", canvas.get_width_height(), canvas.buffer_rgba(), "raw", "RGBA", 0, 1)
    # A 256-colour palette keeps the transparency and is several times smaller than full-colour RGBA.
    buffer = io.BytesIO()
    rendered.quantize(256, method=Image.Quantize.FASTOCTREE).save(buffer, format="png", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


HOVER_BANDS = 256  # bands of the wealth axis for the all-paths chart's hover: under two pixels each, unzoomed


def hover_cells(wealth, first, last, top, log, bands=HOVER_BANDS):
    """Hover targets for many paths: in each plotted year, the stretches of the wealth axis nearest each path.

    ``wealth`` has a row for each plotted date and a column for each drawn path. A date owns the time from halfway
    to the date before to halfway to the date after (``first`` and ``last`` close the two ends). The axis from $0 to
    ``top`` is cut into ``bands`` equal bands as it is drawn (``log``: Vega's symlog with constant 1,000), and the
    bands go on above ``top`` to the highest path (at most twenty times as many). Each band belongs to the path
    whose wealth on that date is nearest its middle, and neighbouring bands of one path are joined. Returns one row
    for each joined stretch: From, To, Low, High, Path, Date and that path's Total wealth on the date.

    The browser then needs no nearest-point search: the pointer is over exactly one cell. A search needs a target
    and a cell around it for every point of every path, and took most of a second each time the chart was drawn.
    """
    def to_axis(values):
        return np.sign(values) * np.log1p(np.abs(values) / 1000) if log else values

    def from_axis(values):
        return np.sign(values) * 1000 * np.expm1(np.abs(values)) if log else values

    dates = pd.DatetimeIndex(wealth.index)
    middles = dates[:-1] + (dates[1:] - dates[:-1]) / 2
    begins, ends = [pd.Timestamp(first), *middles], [*middles, pd.Timestamp(last)]
    values, paths = wealth.to_numpy(dtype=float), wealth.columns.to_numpy()
    placed = to_axis(values)
    low = min(0.0, float(np.nanmin(placed)))
    step = (float(to_axis(np.float64(top))) - low) / bands or 1.0
    count = int(np.clip(np.ceil((float(np.nanmax(placed)) - low) / step) + 1, bands, 20 * bands))
    edges = low + step * np.arange(count + 1)
    middle = (edges[:-1] + edges[1:]) / 2
    parts = []
    for j in range(len(dates)):
        known = np.flatnonzero(~np.isnan(placed[j]))
        if not len(known):
            continue
        order = known[np.argsort(placed[j, known], kind="stable")]
        ranked = placed[j, order]
        if len(ranked) > 1:
            above = np.searchsorted(ranked, middle).clip(1, len(ranked) - 1)
            nearest = np.where(middle - ranked[above - 1] <= ranked[above] - middle, above - 1, above)
        else:
            nearest = np.zeros(count, dtype=int)
        starts = np.flatnonzero(np.r_[True, nearest[1:] != nearest[:-1]])
        chosen = order[nearest[starts]]
        parts.append(pd.DataFrame({"From": begins[j], "To": ends[j], "Low": from_axis(edges[starts]).round(2),
                                   "High": from_axis(edges[np.r_[starts[1:], count]]).round(2), "Path": paths[chosen],
                                   "Date": dates[j], "Total wealth": values[j, chosen]}))
    return pd.concat(parts, ignore_index=True)


def all_paths_chart(paths, marks, outcomes, shown=TIERS, cache_key=None, log=True, height=TALL):
    """Many paths' total wealth, coloured by outcome tier.

    Speed: the drawn lines are one server-rendered image, cached per result and choice, so the browser never draws
    hundreds of lines, and the chart uses the canvas renderer. The pointer is over one of a few thousand invisible
    cells, each naming the drawn path nearest it in that year (``hover_cells``, ADR 0065); the highlighted line is
    sent as one row of quarterly values for each drawn path, and only the pointed path's row is unpacked in the
    browser. Returns the chart, the number of paths drawn by tier and the number of paths clipped off a linear axis.
    """
    tier_of = outcomes.set_index("Path")["Outcome"]
    medians = paths.groupby("Date")["Total wealth"].median()  # from every path, drawn or not
    funded, depleted = shown_paths(paths)
    # Every path that ran out or reached the full Age Pension is drawn; the rest are the evenly spread sample.
    chosen = sorted(set(funded) | set(depleted) | set(tier_of.index[tier_of == TIERS[2]]))
    by_tier = {tier: [p for p in chosen if tier_of.get(p) == tier] for tier in TIERS if tier in shown}
    drawn_paths = [p for members in by_tier.values() for p in members]
    drawn = paths.loc[paths["Path"].isin(drawn_paths), ["Date", "Path", "Total wealth"]]
    wide = log  # symlog: logarithmic above $1,000 and linear below, so paths at $0 still plot
    # On a linear axis the top stops just above the 97.5th percentile of the paths' peaks, so a few runaway paths do
    # not squash the band where most paths sit; about one path in forty is clipped. The log axis shows every path.
    peaks = (drawn if len(drawn) else paths).groupby("Path")["Total wealth"].max()
    top = (float(peaks.max()) * 1.02 if log
           else min(float(peaks.max()) * 1.02, float(peaks.quantile(0.975)) * 1.05)) or 1.0
    clipped = int((peaks > top).sum())
    first, last = pd.Timestamp(paths["Date"].min()), pd.Timestamp(paths["Date"].max())
    cache = st.session_state.setdefault("paths_image_cache", {})
    cache_key = (cache_key, top, wide, tuple(by_tier))
    if cache_key[0] is None or cache_key not in cache:
        if len(cache) > 12:
            cache.clear()
        cache[cache_key] = paths_image(drawn, by_tier, first, last, top, wide)
    y_scale = (alt.Scale(type="symlog", constant=1000, domain=[0, top], nice=False) if wide
               else alt.Scale(domain=[0, top], nice=False))
    y_title = "Total wealth, today's dollars" + (" · log scale" if wide else "")
    y_axis = symlog_axis(top) if wide else money_axis()
    y = alt.Y("Total wealth:Q", title=y_title, scale=y_scale, axis=y_axis)
    x = alt.X("Date:T", title=None, axis=year_axis(paths), scale=alt.Scale(domain=[first.isoformat(), last.isoformat()]))
    # The image's left edge must use the same field name as the shared x encoding ("Date"), or it is never placed.
    image = pd.DataFrame({"url": [cache[cache_key]], "Date": [first.isoformat()],
                          "x2": [last.isoformat()], "y": [top], "y2": [0.0]})
    lines = alt.Chart(image).mark_image(aspect=False, align="left", baseline="top").encode(
        x=x, x2="x2:T", y=alt.Y("y:Q", scale=y_scale, title=y_title, axis=y_axis), y2="y2:Q", url="url:N")
    median_frame = add_age(medians.reset_index())
    median = alt.Chart(median_frame).mark_line(color=BLUE, strokeWidth=2.5, clip=True).encode(
        x=x, y=y,
        tooltip=[alt.Tooltip("Date:T", format="%b %Y"), *age_tooltip(median_frame),
                 alt.Tooltip("Total wealth:Q", title="Median of all paths", format="$,.0f")])
    layers = [lines, median]
    if len(drawn):
        hover = alt.selection_point(fields=["Path"], on="pointerover", clear="pointerout", empty=False, name="path_hover")
        dates = pd.to_datetime(drawn["Date"])
        # The highlighted line: one row for each path holding its quarterly wealth in whole dollars. The browser
        # keeps the pointed path's row, unpacks it and dates each value from the one list of dates in a parameter.
        quarterly = drawn.loc[dates.dt.month.isin([3, 6, 9, 12]) | (dates == dates.max()) | (dates == dates.min())]
        quarterly = quarterly.pivot(index="Date", columns="Path", values="Total wealth")
        quarters = alt.param(name="path_quarters", value=[d.strftime("%Y-%m-%d") for d in pd.DatetimeIndex(quarterly.index)])
        rows = pd.DataFrame({"Path": quarterly.columns,
                             "w": [[None if pd.isna(v) else int(round(v)) for v in quarterly[p]] for p in quarterly.columns]})
        highlight = (alt.Chart(rows).transform_filter(hover).transform_flatten(["w"], as_=["Total wealth"])
                     .transform_window(row="row_number()")
                     .transform_calculate(Date="toDate(path_quarters[datum.row - 1])")
                     .mark_line(strokeWidth=3, color=INK, clip=True).encode(x=x, y=y, detail="Path:N").add_params(quarters))
        yearly = drawn.loc[(dates.dt.month == 6) | (dates == dates.max())]
        cells = hover_cells(yearly.pivot(index="Date", columns="Path", values="Total wealth"), first, last, top, wide)
        cells = add_age(cells)
        cells = cells.assign(**{field: pd.to_datetime(cells[field]).dt.strftime("%Y-%m-%d") for field in ("Date", "From", "To")},
                             **{"Total wealth": cells["Total wealth"].round()})
        facts = [("Outcome", None, "Outcome"), ("Ending wealth", "$,.0f", "Ending wealth"),
                 ("Average retired-year spending", "$,.0f", "Average spending per retired year"),
                 ("Age Pension received", "$,.0f", "Age Pension received"), ("Age Pension first paid", None, "Age Pension first paid"),
                 ("Spending shortfall", "$,.0f", "Spending shortfall"), ("First shortfall", None, "Money first ran short")]
        facts = [f for f in facts if f[0] in outcomes]
        info = outcomes.loc[outcomes["Path"].isin(drawn_paths), ["Path", *[f[0] for f in facts]]]
        info = info.assign(**{f[0]: info[f[0]].round() for f in facts if f[1]})
        targets = alt.Chart(cells).transform_lookup(
            lookup="Path", from_=alt.LookupData(info, "Path", [c for c in info.columns if c != "Path"])
        ).mark_rect(opacity=0, clip=True).encode(
            x=alt.X("From:T", title=None, axis=x["axis"], scale=x["scale"]), x2="To:T",
            y=alt.Y("Low:Q", scale=y_scale, title=y_title, axis=y_axis), y2="High:Q",
            tooltip=[alt.Tooltip("Path:N", title="Path"), alt.Tooltip("Date:T", format="%b %Y"), *age_tooltip(cells),
                     alt.Tooltip("Total wealth:Q", title="Wealth on this date", format="$,.0f"),
                     *[alt.Tooltip(f"{name}:Q", format=fmt, title=title) if fmt else alt.Tooltip(f"{name}:N", title=title)
                       for name, fmt, title in facts]]).add_params(hover)
        layers += [highlight, targets]
        # A marker where each drawn path first ran short, and where each first received the Age Pension.
        for field, tiers, mark in (("First shortfall", (TIERS[3],), {"shape": "cross", "size": 80, "color": TIER_COLOURS[TIERS[3]]}),
                                   ("Age Pension first paid", (TIERS[1], TIERS[2]), {"shape": "circle", "size": 26})):
            if field not in outcomes:
                continue
            members = [p for tier in tiers for p in by_tier.get(tier, [])]
            events = outcomes.loc[outcomes["Path"].isin(members) & (outcomes[field] != ""), ["Path", "Outcome", field]]
            if events.empty:
                continue
            events = events.assign(Date=pd.to_datetime(events[field]) + pd.offsets.MonthEnd(0))
            events = add_age(events.merge(drawn, on=["Path", "Date"], how="left").dropna())
            colour = ({} if "color" in mark else
                      {"color": alt.Color("Outcome:N", legend=None, scale=alt.Scale(domain=list(TIERS),
                                                                                   range=[TIER_COLOURS[t] for t in TIERS]))})
            layers.append(alt.Chart(events).mark_point(filled=True, opacity=0.95, stroke=SURFACE, strokeWidth=0.8, clip=True, **mark)
                          .encode(x=x, y=y, **colour,
                                  tooltip=[alt.Tooltip("Path:N", title="Path"), alt.Tooltip(f"{field}:N", title=field),
                                           *age_tooltip(events),
                                           alt.Tooltip("Total wealth:Q", title="Wealth that month", format="$,.0f")]))
    # One flat layer: nesting a chart that owns a selection inside another layer duplicates its signals.
    ZOOM_COUNT[0] += 1
    zoom = alt.selection_interval(bind="scales", zoom="wheel![event.shiftKey]", name=f"zoom_{ZOOM_COUNT[0]}")
    layers[0] = lines.add_params(zoom)
    layers += milestone_layers(marks)
    chart = alt.layer(*layers).properties(height=height, usermeta={"embedOptions": {"renderer": "canvas"}})
    return chart, {tier: len(members) for tier, members in by_tier.items()}, clipped


def states_chart(shares, marks, height=MEDIUM):
    """The share of paths in each outcome state in each financial year, as stacked areas with the worst at the bottom."""
    frame = add_age(shares, "FY ending")
    frame = with_period(frame).assign(order=frame["State"].map(list(reversed(TIERS)).index))
    # No fixed y domain: with every state shown the stack reaches 100%, and hiding Self-funded in the legend lets
    # the axis close in on the states that need attention.
    chart, _ = toggle(alt.Chart(frame).mark_area(stroke=SURFACE, strokeWidth=1).encode(
        x=alt.X("FY ending:Q", axis=fy_axis(frame), scale=fy_scale(frame, pad=0)),
        y=alt.Y("Share:Q", stack="zero", title="Share of paths", axis=alt.Axis(format=".0%"), scale=alt.Scale(nice=False)),
        color=alt.Color("State:N", sort=list(reversed(TIERS)), legend=alt.Legend(symbolType="square"),
                        scale=alt.Scale(domain=list(reversed(TIERS)), range=[TIER_COLOURS[t] for t in reversed(TIERS)])),
        order=alt.Order("order:Q"),
        # Self-funded is the quiet background; the three states that need attention keep their full colour.
        opacity=alt.condition(alt.datum.State == TIERS[0], alt.value(0.4), alt.value(1)),
        tooltip=[*year_tooltip(), "State:N", alt.Tooltip("Share:Q", title="Share of paths", format=".1%"),
                 alt.Tooltip("Paths:Q", format=",d")]).properties(height=height), "State", list(reversed(TIERS)), "states")
    inside = marks.loc[marks["Position"].between(frame["FY ending"].min(), frame["FY ending"].max())] if len(marks) else marks
    return with_milestones(chart, inside, "Position:Q")


def group_spending_chart(groups):
    """Average retired-year spending by group: a dot at the median path over a bar from the 10th to 90th percentile."""
    frame = groups.assign(Label=[f"{g}  ·  {n:,}" for g, n in zip(groups["Group"], groups["Paths"])],
                          Colour=[TIER_COLOURS.get(g, INK if g == "All paths" else BLUE) for g in groups["Group"]],
                          Text=groups["Median"].map(compact))
    y = alt.Y("Label:N", sort=frame["Label"].tolist(), title=None,
              axis=alt.Axis(labelLimit=320, labelColor=INK_SECONDARY, labelFontSize=12.5, domain=False, ticks=False))
    tooltip = ["Group:N", alt.Tooltip("Paths:Q", format=",d"), alt.Tooltip("Share:Q", title="Share of paths", format=".1%"),
               alt.Tooltip("Median:Q", title="Median path's average spending", format="$,.0f"),
               alt.Tooltip("P10:Q", title="10th percentile", format="$,.0f"),
               alt.Tooltip("P90:Q", title="90th percentile", format="$,.0f"),
               alt.Tooltip("Lowest year (median):Q", title="Lowest year (median path)", format="$,.0f")]
    base = alt.Chart(frame)
    x = alt.X("P10:Q", title="Average spending paid per retired year, today's dollars", axis=money_axis(grid=True, tickCount=7),
              scale=alt.Scale(domain=[0, float(frame["P90"].max()) * 1.12], nice=False))
    span = base.mark_bar(height=10, opacity=0.3, cornerRadius=5).encode(
        x=x, x2="P90:Q", y=y, color=alt.Color("Colour:N", scale=None), tooltip=tooltip)
    dot = base.mark_point(filled=True, size=130, opacity=1, stroke=SURFACE, strokeWidth=2).encode(
        x="Median:Q", y=y, color=alt.Color("Colour:N", scale=None), tooltip=tooltip)
    text = base.mark_text(align="left", dx=10, fontSize=12, color=INK).encode(x="P90:Q", y=y, text="Text:N")
    return alt.layer(span, dot, text).properties(height=30 * len(frame) + 10)


def flow_domain(frame, field, extra=()):
    """A y domain that fits diverging stacked bars (positives and negatives stack separately) and any lines."""
    by_year = frame.groupby("FY ending")[field]
    top = max([float(by_year.apply(lambda v: v[v > 0].sum()).max()), *[float(np.nanmax(e)) for e in extra], 0.0])
    low = min([float(by_year.apply(lambda v: v[v < 0].sum()).min()), *[float(np.nanmin(e)) for e in extra], 0.0])
    pad = 0.08 * (top - low or 1.0)
    return [low - pad, top + pad]


def flow_palette():
    """Each flow's colour in stacking order, with a couple's names on their two salaries (``couples.named``)."""
    plan = PEOPLE["plan"]
    return FLOW_COLOURS if plan is None else {named(plan, flow): colour for flow, colour in FLOW_COLOURS.items()}


def flow_colour(items, palette=None):
    palette = {**flow_palette(), NET_LABEL: NET_COLOUR, **{label: colour for label, (_, colour) in ADDITIONS.items()},
               **(palette or {})}
    return alt.Color("Flow:N", sort=items, scale=alt.Scale(domain=items, range=[palette[f] for f in items]),
                     legend=alt.Legend(columns=5, symbolType="square"))


def additions_frame(by_label: dict) -> pd.DataFrame:
    """Yearly transfers from cash as one frame (``FY ending``, ``AUD`` and ``Flow``, a label of ``ADDITIONS``)."""
    return pd.concat([frame[["FY ending", "AUD"]].assign(Flow=label) for label, frame in by_label.items()], ignore_index=True)


def additions_drawn(frame) -> list:
    """The labels of ``ADDITIONS`` with any money in ``frame``, in their fixed order."""
    moved = set(frame.loc[frame["AUD"].abs() > 1e-6, "Flow"])
    return [label for label in ADDITIONS if label in moved]


def additions_layers(frame, x, color=None) -> list:
    """Money moved from cash into outside investments or an offset account: a dashed line for each, because moving it
    does not change total wealth.

    ``color`` optionally encodes the ``Flow`` column so the lines join a chart's legend.
    """
    layers = []
    for label in additions_drawn(frame):
        title, colour = ADDITIONS[label]
        part = frame.loc[(frame["Flow"] == label) & (frame["AUD"].abs() > 1e-6)]
        layers.append(alt.Chart(part).mark_line(color=colour, strokeDash=[5, 3], strokeWidth=2,
                                                point=alt.OverlayMarkDef(shape="square", size=36, color=colour, filled=True)).encode(
            x=x, y="AUD:Q", **({"color": color} if color is not None else {}),
            tooltip=[*year_tooltip(), alt.Tooltip("AUD:Q", title=title, format="$,.0f")]))
    return layers


def hideable(chart, field, names, state, key):
    """Let legend clicks toggle each item; hidden items stay in the legend, faded, and leave the y scale.

    The chart's colour scale needs a fixed domain so hidden items keep their legend entries. Returns the chart and
    the selection, which other layers can filter on so their legend entries hide them too.
    """
    # The selection holds the items shown. Vega-Lite fades legend entries outside a legend-bound selection, so
    # hidden items fade; each click toggles one item in or out. The count in the name makes each reset a new spec.
    # Show none selects a placeholder rather than nothing: an empty selection would leave the legend unfaded.
    shown = [n for n in names if n not in state["hidden"]] or ["(none)"]
    # Only clicks on this field's own legend count. Vega-Lite's plain legend binding listens to every click in the
    # chart, so in a chart with two such legends a click on one would toggle the other's last item back.
    clicks = alt.LegendStreamBinding(
        legend=f"click[event.item && event.item.mark.name && indexof(event.item.mark.name, '{field}_legend') === 0]")
    visible = alt.selection_point(name=f"show_{key}_{state['count']}", fields=[field], bind=clicks, toggle="true",
                                  empty=False, clear=False, value=[{field: n} for n in shown])
    return chart.add_params(visible).transform_filter(visible), visible


def toggle(chart, field, names, key):
    """Legend clicks hide and show a chart's items, with every item shown to start (see ``hideable``)."""
    return hideable(chart, field, names, {"hidden": [], "count": 0}, key)


def flow_bars(frame, x, value, title, items, *, domain=None, tooltip=(), size=14):
    """Stacked money in (above zero) and out (below) bars by flow, in the fixed flow order and colours.

    Legend clicks hide and show a flow.
    """
    scale = alt.Scale(domain=domain, nice=False) if domain else alt.Undefined
    return toggle(alt.Chart(frame).mark_bar(size=size, stroke=SURFACE, strokeWidth=0.6).encode(
        x=x, y=alt.Y(f"{value}:Q", stack=True, title=title, axis=money_axis(), scale=scale),
        color=flow_colour(items), order=alt.Order("Flow:N"),
        tooltip=[*year_tooltip(), "Flow:N", *tooltip]), "Flow", items, "flows")[0]


def cursor_layers(frame, x, cursor, tooltip, first, last):
    """A vertical hairline at the month nearest the pointer, with that month's figures as the tooltip.

    ``x`` builds the shared date encoding for a field. Each month owns an invisible full-height strip from halfway
    to the month before to halfway to the month after (``first`` and ``last`` close the two ends), so the pointer
    is always over exactly one month and the browser needs no nearest-point search. The same ``cursor`` selection
    in several panels moves the hairline in all of them at once.
    """
    dates = pd.DatetimeIndex(frame["Date"])
    middles = dates[:-1] + (dates[1:] - dates[:-1]) / 2
    frame = frame.assign(From=[first, *middles], To=[*middles, last])
    targets = (alt.Chart(frame).mark_rect(opacity=0, clip=True).encode(x=x("From"), x2="To:T", tooltip=tooltip)
               .add_params(cursor).properties(name="cursor_targets_0"))
    line = alt.Chart(frame).mark_rule(color=INK_SECONDARY, strokeWidth=1).encode(x=x()).transform_filter(cursor)
    return [targets, line]


def flow_items(household, additions):
    """The flows with any money on this path, in their fixed order, and the legend items (the lines included)."""
    largest = household.groupby("Flow")["AUD"].apply(lambda v: v.abs().max())
    order = [f for f in flow_palette() if largest.get(f, 0.0) > 1e-6]
    return order, order + [NET_LABEL, *additions_drawn(additions)]


def fy_span(end_year, first, last, inset=0.16):
    """A financial year's bar on a date axis: its start and end inside the plotted dates, inset, and its midpoint."""
    start, end = max(pd.Timestamp(int(end_year) - 1, 7, 1), first), min(pd.Timestamp(int(end_year), 6, 30), last)
    pad = (end - start) * inset
    return start + pad, end - pad, start + (end - start) / 2


def path_story(growth, kinds, colours, daily, household, additions, marks, states, heights=(300, 250, 330), group=False,
               view=BY_ACCOUNT):
    """One path in three panels on one date axis: markets, balances by account, and money in and out.

    ``growth`` is the path's growth of $1 in today's dollars by series (``kinds`` names each a portfolio or a
    ticker); ``daily`` the ledger in today's dollars; ``household`` the yearly flows with taxes folded;
    ``additions`` the yearly transfers from cash (``additions_frame``). ``states`` holds the legend state of the markets
    and flows panels. The panels share the x scale, so a drag or Shift+scroll moves all three, and one hairline
    follows the pointer through all three. With ``group`` the frames summarise a group of paths (median growth
    and balances at month ends, average flows) and the axis titles say so. ``view`` is how a couple's wealth is stacked
    (``accounts``).

    Speed (ADR 0056): the canvas renderer, a hover strip per month instead of a nearest-point search, and the
    weekly lines sent one row per week.

    Returns the chart and, by selection name, the name prefixes of the views each selection belongs to. Altair
    lists every selection of a layered panel against every layer that has one, which defines some twice
    ("Duplicate signal name"), so ``theme.draw`` writes the right lists into the specification. Prefixes, because
    Altair renumbers the end of a view's name.
    """
    first, last = daily.index[0], daily.index[-1]
    # Month ends, with the last one pulled back to the final day so the hairline stays on the plot.
    months = pd.DatetimeIndex([min(m, last) for m in daily["total"].resample("ME").last().index], name="Date")
    stamp = pd.DataFrame({"Date": months})
    span_frame = pd.DataFrame({"Date": [first, last]})
    axis = year_axis(span_frame)

    def x(field="Date"):
        return alt.X(f"{field}:T", title=None, axis=axis, scale=alt.Scale(domain=[first.isoformat(), last.isoformat()]))

    ZOOM_COUNT[0] += 1
    zoom = alt.selection_interval(bind="scales", encodings=["x"], zoom="wheel![event.shiftKey]", name=f"zoom_{ZOOM_COUNT[0]}")
    cursor = alt.selection_point(name=f"cursor_{ZOOM_COUNT[0]}", fields=["Date"], on="pointerover", clear="pointerout",
                                 empty=False)
    when = [alt.Tooltip("Date:T", title="Month", format="%b %Y")]
    wide = 64  # the same room for every panel's y labels, so the plot areas line up

    # Markets: weekly points draw every crash a monthly line would smooth, at a fifth of the daily rows. The table
    # is sent one row per week, six significant figures, and the browser folds it into one row per series.
    names = list(growth.columns)
    weekly = pd.concat([growth.iloc[:1], growth.resample("W").last().dropna(how="all")])
    weekly = weekly.loc[~weekly.index.duplicated()]
    columns = {f"g{i}": name for i, name in enumerate(names)}
    table = pd.DataFrame({"Date": weekly.index, **{c: [float(f"{v:.6g}") for v in weekly[n]] for c, n in columns.items()}})
    # A log axis draws a grid line at every tick; only exact 1, 2, 3 and 5 multiples of a power of ten are labelled
    # (a short range has ticks such as 1.2 and 1.4, which would otherwise all read "$1").
    mantissa = "(datum.value / pow(10, floor(log(datum.value) / LN10 + 1e-9)))"
    money = (f"abs({mantissa} - round({mantissa})) > 1e-6 || indexof([1, 2, 3, 5], round({mantissa})) < 0 ? '' : "
             "'$' + (datum.value < 1 ? format(datum.value, '~g') : format(datum.value, ',.0f'))")
    folded = (alt.Chart(table).transform_fold(list(columns), as_=["Column", "Growth"])
              .transform_calculate(Series=f"{json.dumps(columns)}[datum.Column]",
                                   Kind=f"{json.dumps({c: kinds[n] for c, n in columns.items()})}[datum.Column]"))
    lines, visible = hideable(folded.mark_line(clip=True).encode(
        x=x(), y=alt.Y("Growth:Q", scale=alt.Scale(type="log", nice=False, padding=10),
                       title=("Median growth" if group else "Growth") + " of $1, today's dollars · log scale",
                       axis=alt.Axis(labelExpr=money, minExtent=wide)),
        color=alt.Color("Series:N", sort=names, scale=alt.Scale(domain=names, range=[colours[n] for n in names]),
                        legend=alt.Legend(symbolType="stroke", symbolStrokeWidth=3, symbolSize=260, columns=8)),
        size=alt.Size("Kind:N", legend=None, scale=alt.Scale(domain=sorted(set(kinds.values())),
                                                            range=[3 if k == "Portfolio" else 1.4 for k in sorted(set(kinds.values()))]))),
        "Series", names, states["markets"], "path_markets")
    lines = lines.add_params(zoom).properties(name="story_markets_0")
    monthly = growth.reindex(months, method="ffill")
    market_months = add_age(stamp.assign(**{f"s{i}": monthly[n].to_numpy() for i, n in enumerate(names)}))
    start_line = alt.Chart(pd.DataFrame({"y": [1.0]})).mark_rule(color=AXIS, strokeDash=[2, 3]).encode(y="y:Q")
    markets = alt.layer(lines, start_line, *milestone_layers(marks), *cursor_layers(
        market_months, x, cursor, [*when, *age_tooltip(market_months),
                                   *[alt.Tooltip(f"s{i}:Q", title=n, format="$,.2f") for i, n in enumerate(names)]],
        first, last)).properties(height=heights[0])

    # Wealth: the stacked balances.
    balances, colours = accounts(daily, view)
    balances = balances.reindex(months, method="ffill")
    wealth_months = add_age(stamp.assign(Total=balances.sum(axis=1).to_numpy(),
                                         **{f"a{i}": balances[a].to_numpy() for i, a in enumerate(colours)}))
    rules = milestone_layers(marks)[:1]
    # The events are named in the markets panel. A move is named here as well, because on that day the property and its loan
    # change their names in the stack.
    move = None if marks is None or marks.empty else marks.loc[
        marks["Event"].str.contains(MOVE_IN, regex=False)].assign(Event=MOVE_IN, Offset=10)
    areas = balances_chart(daily, x=x(), zoom=False, view=view, minExtent=wide).add_params(zoom).properties(
        name="story_wealth_0")
    wealth = alt.layer(areas, *rules, *milestone_layers(move)[1:], *cursor_layers(
        wealth_months, x, cursor, [*when, *age_tooltip(wealth_months),
                                   alt.Tooltip("Total:Q", title="Total wealth", format="$,.0f"),
                                   *[alt.Tooltip(f"a{i}:Q", title=v[0], format="$,.0f")
                                     for i, v in enumerate(colours.values())]],
        first, last)).properties(height=heights[1])

    # Money in and out: one bar per financial year, as wide as the year on the date axis.
    spans = {year: fy_span(year, first, last) for year in sorted(household["FY ending"].unique())}

    def placed(frame):
        return with_period(frame).assign(Start=frame["FY ending"].map(lambda y: spans[y][0]),
                                         End=frame["FY ending"].map(lambda y: spans[y][1]),
                                         Mid=frame["FY ending"].map(lambda y: spans[y][2]))

    order, items = flow_items(household, additions)
    shown = placed(household.loc[household["Flow"].isin(order)])
    net = placed(household.drop_duplicates("FY ending")).assign(Flow=NET_LABEL)
    additions = placed(additions)
    colour = flow_colour(items)
    bars, showing = hideable(alt.Chart(shown).mark_bar(stroke=SURFACE, strokeWidth=0.6, clip=True).encode(
        x=x("Start"), x2="End:T", y=alt.Y("sum(AUD):Q", title=("Average per" if group else "Per") + " year, today's dollars",
                                          axis=money_axis(minExtent=wide)),
        color=colour, order=alt.Order("Flow:N")), "Flow", items, states["flows"], "path_flows")
    bars = bars.add_params(zoom).properties(name="story_flows_0")
    net_line = alt.Chart(net).mark_line(color=INK, strokeWidth=2, clip=True, point=alt.OverlayMarkDef(color=INK, size=30)).encode(
        x=x("Mid"), y="Net change:Q", color=colour).transform_filter(showing)
    added, lines = additions_layers(additions, x("Mid"), color=colour), additions_drawn(additions)
    table = shown.pivot_table(index="FY ending", columns="Flow", values="AUD", aggfunc="sum").reindex(columns=order).fillna(0.0)
    year_of = months.year + (months.month >= 7)
    by_year = net.set_index("FY ending")
    flow_months = with_period(stamp, year_of).assign(
                               Net=by_year["Net change"].reindex(year_of).to_numpy(),
                               **{f"d{i}": additions.loc[additions["Flow"] == label].set_index("FY ending")["AUD"]
                                  .reindex(year_of).to_numpy() for i, label in enumerate(lines)},
                               **{f"f{i}": table[f].reindex(year_of).to_numpy() for i, f in enumerate(order)})
    flows = alt.layer(bars, zero_rule(), net_line, *[line.transform_filter(showing) for line in added],
                      *rules, *cursor_layers(flow_months, x, cursor, [
                          *year_tooltip(),
                          alt.Tooltip("Net:Q", title="Net change in wealth", format="$,.0f"),
                          *[alt.Tooltip(f"f{i}:Q", title=f, format="$,.0f") for i, f in enumerate(order)],
                          *[alt.Tooltip(f"d{i}:Q", title=ADDITIONS[label][0], format="$,.0f")
                            for i, label in enumerate(lines)]], first, last)
                      ).properties(height=heights[2])

    def titled(panel, text):
        return panel.properties(title=alt.Title(text, anchor="start", fontSize=13, fontWeight=600, color=INK, offset=6))

    markets = titled(markets, "Markets · medians across the group" if group else "Markets")
    wealth = titled(wealth, "Wealth · median balances" if group else "Wealth")
    flows = titled(flows, "Money in and out · average across the group" if group else "Money in and out")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # Altair notes that the shared selections are merged, as intended
        chart = (alt.vconcat(markets, wealth, flows, spacing=22)
                 .resolve_scale(x="shared", color="independent", size="independent")
                 .properties(usermeta={"embedOptions": {"renderer": "canvas"}}))
    panels = ("story_markets_", "story_wealth_", "story_flows_")
    return chart, {zoom.name: panels, cursor.name: ("cursor_targets_",), visible.name: panels[:1], showing.name: panels[2:],
                   "show_accounts_0": panels[1:2]}


def allocation_pie(weights, tickers):
    """Donut of one portfolio's weights: percentages on the slices, fixed colours per ticker."""
    colour = ticker_colours(tickers)
    labels = weights["Label"].tolist()
    scale = alt.Scale(domain=labels, range=[colour[t] for t in weights["Ticker"]])
    base = alt.Chart(weights).encode(theta=alt.Theta("Weight:Q", stack=True), order=alt.Order("Weight:Q", sort="descending"))
    slices = base.mark_arc(innerRadius=48, outerRadius=84, stroke=SURFACE, strokeWidth=2, cornerRadius=3).encode(
        color=alt.Color("Label:N", scale=scale, sort=labels, legend=None),
        tooltip=["Ticker:N", alt.Tooltip("Weight:Q", format=".1%"),
                 *([alt.Tooltip("Amount:Q", title="Value today", format="$,.0f")] if "Amount" in weights else [])])
    text = base.mark_text(radius=66, fontSize=12, fontWeight="bold", color="#ffffff").encode(
        text=alt.Text("Weight:Q", format=".0%"))
    return (slices + text).properties(height=190)


def ticker_colours(tickers):
    return {t: TICKER_COLOURS[i % len(TICKER_COLOURS)] for i, t in enumerate(tickers)}


def overlay_histogram(frame, field, title, *, series, log=False, percent=True, height=SHORT):
    """Several distributions on one axis: unstacked, translucent bars with a median rule each."""
    part = frame.loc[frame["Portfolio"].isin(series), ["Portfolio", field]].dropna().copy()
    value = field
    if log:
        part = part.loc[part[field] > 0]
        part["log_value"] = np.log10(part[field])
        value = "log_value"
    palette = portfolio_palette(series)
    scale = alt.Scale(domain=list(series), range=[palette[n] for n in series])
    ticks = [np.log10(v) for v in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1e3, 2e3, 5e3, 1e4, 2e4, 5e4, 1e5, 2e5, 5e5, 1e6)]
    axis = (alt.Axis(labelExpr="'$' + format(pow(10, datum.value), ',.0f')", title=title, values=ticks) if log
            else alt.Axis(format=".0%" if percent else ",.2f", title=title))
    rows = {"columns": 3} if sum(map(len, series)) > 70 else {}  # more letters than one row of the half-width chart holds
    bars, visible = toggle(alt.Chart(part).mark_bar(opacity=0.45, binSpacing=0).encode(
        x=alt.X(f"{value}:Q", bin=alt.Bin(maxbins=40), axis=axis),
        y=alt.Y("count():Q", stack=None, title="Paths"),
        color=alt.Color("Portfolio:N", scale=scale, legend=alt.Legend(symbolType="square", **rows)),
        tooltip=["Portfolio:N", alt.Tooltip("count():Q", title="Paths in this bar"),
                 *([] if log else [alt.Tooltip(f"{value}:Q", bin=alt.Bin(maxbins=40), title="Range",
                                               format=".1%" if percent else ",.2f")])]), "Portfolio", list(series), "portfolios")
    rules = alt.Chart(part).transform_filter(visible).mark_rule(strokeDash=[5, 3], strokeWidth=2).encode(
        x=f"median({value}):Q", color=alt.Color("Portfolio:N", scale=scale, legend=None),
        tooltip=["Portfolio:N", alt.Tooltip(f"median({field}):Q", title="Median",
                                            format="$,.0f" if log else ".1%" if percent else ",.2f")])
    return zoomable(alt.layer(bars, rules).properties(height=height))
