"""The app's look: page styles, the chart configuration and the small HTML pieces every page shares (ADR 0047).

Colours come from ``reporting.palette`` so the interactive charts and the PNG review plots match. Charts are drawn
through ``draw`` or ``draw_once``, which apply one configuration (type, grid, axes, legend) instead of Streamlit's
chart theme.

Speed (ADR 0065): building an Altair chart and turning it into a specification is most of the time a results page
takes to draw, so ``draw_once`` keeps each chart's finished specification until its inputs change, and nothing here
copies or validates a chart on the way (the tests validate every chart they draw).
"""

from contextlib import nullcontext
from datetime import date
from functools import lru_cache
from html import escape
import os
import threading

import altair as alt
import pandas as pd
import streamlit as st

from financial_simulations.reporting.palette import (ACCENT, AXIS, GRID, INK, INK_SECONDARY, MUTED, NEUTRAL, PAGE, SURFACE,
                                                     TIER_COLOURS)


FONT = '"Source Sans", "Source Sans 3", "Source Sans Pro", system-ui, -apple-system, "Segoe UI", sans-serif'
# Chart heights: one size per role, so pages keep a steady rhythm.
TALL, MEDIUM, SHORT = 430, 340, 250

CSS = f"""
<style>
  [data-testid="stHeader"] {{ display: none; }}
  [data-testid="stMainBlockContainer"] {{ max-width: 1320px; padding: 0.75rem 2rem 4rem; }}
  [data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"] {{ display: none; }}

  /* The bar that stays on screen: brand, pages, plan menu and Run. */
  /* Streamlit wraps the container, and an element only sticks inside its parent, so the wrapper is what sticks. */
  [data-testid="stLayoutWrapper"]:has(> .st-key-topbar) {{ position: sticky; top: 0; z-index: 99; background: {PAGE};
                                                          border-bottom: 1px solid {GRID}; }}
  .st-key-topbar {{ padding: 0.55rem 0 0.6rem; }}
  .brand {{ font-weight: 700; font-size: 1.08rem; letter-spacing: -0.01em; color: {INK}; line-height: 1.15; }}
  .brand small {{ display: block; font-weight: 400; font-size: 0.8rem; color: {INK_SECONDARY}; white-space: nowrap;
                  overflow: hidden; text-overflow: ellipsis; }}

  /* Cards: bordered containers and metric tiles sit on white, above the page plane. */
  [class*="st-key-card_"], [data-testid="stMetric"] {{ background: {SURFACE}; border-radius: 0.75rem; }}
  [class*="st-key-card_"] {{ border: 1px solid {GRID}; padding: 1.05rem 1.2rem 1.15rem;
                             box-shadow: 0 1px 2px rgba(11, 11, 11, 0.04); }}
  [data-testid="stMetric"] {{ border: 1px solid {GRID}; padding: 0.7rem 0.9rem; }}
  [data-testid="stMetricLabel"] p {{ color: {INK_SECONDARY}; font-size: 0.82rem; }}
  [data-testid="stMetricValue"] {{ letter-spacing: -0.01em; }}

  /* Room for the y axis of a stacked chart, whose panels are each given the container's full width. */
  .st-key-pathstorychart {{ padding-right: 104px; }}

  /* A tab's content is drawn only once it is open, so for a moment after a click its panel is empty. Without a
     minimum height the page would shorten and the browser would scroll up; with it the page stays where it was. */
  [data-testid="stTabPanel"] {{ min-height: 100vh; }}

  h1, h2, h3 {{ letter-spacing: -0.015em; }}
  .page-title {{ margin: 0.35rem 0 0.9rem; }}
  .page-title h1 {{ font-size: 1.6rem; font-weight: 650; margin: 0; padding: 0; color: {INK}; }}
  .page-title p {{ margin: 0.15rem 0 0; color: {INK_SECONDARY}; font-size: 0.95rem; max-width: 62rem; }}
  .chart-title {{ margin: 0 0 0.35rem; }}
  .chart-title b {{ display: block; font-size: 1.02rem; font-weight: 600; color: {INK}; }}
  .chart-title span {{ display: block; font-size: 0.86rem; color: {INK_SECONDARY}; max-width: 60rem; }}
  .key {{ display: flex; flex-wrap: wrap; gap: 0.2rem 1.1rem; font-size: 0.84rem; color: {INK_SECONDARY};
          margin: 0.1rem 0 0.35rem; }}
  .key i {{ display: inline-block; width: 0.72rem; height: 0.72rem; border-radius: 3px; margin-right: 0.4rem;
            vertical-align: -1px; }}
  .key i.line {{ height: 3px; width: 1.1rem; border-radius: 2px; vertical-align: 3px; }}

  /* The outcome headline: one bar split into the four tiers, and a tile for each. */
  .tier-bar {{ display: flex; gap: 2px; height: 28px; margin: 0.2rem 0 0.9rem; }}
  .tier-bar div {{ border-radius: 4px; min-width: 3px; color: #fff; font-size: 0.8rem; font-weight: 600;
                   padding: 0 0.5rem; line-height: 28px; overflow: hidden; white-space: nowrap; }}
  .tiers {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0.8rem; }}
  .tier {{ border-top: 3px solid var(--c); padding-top: 0.55rem; }}
  .tier .name {{ font-size: 0.86rem; font-weight: 600; color: {INK}; }}
  .tier .value {{ font-size: 2.1rem; font-weight: 650; letter-spacing: -0.02em; color: {INK}; line-height: 1.15; }}
  .tier .note {{ font-size: 0.83rem; color: {INK_SECONDARY}; line-height: 1.35; }}
  .tier .count {{ font-size: 0.8rem; color: {MUTED}; }}
  @media (max-width: 760px) {{ .tiers {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}

  /* A couple's stages: a column of figures for each, under its colour on the timeline. */
  .stages {{ display: grid; grid-template-columns: repeat(var(--n), minmax(0, 36rem)); gap: 1.2rem; }}
  .stage {{ border-top: 3px solid var(--c); padding-top: 0.55rem; }}
  .stage .name {{ font-size: 1rem; font-weight: 600; color: {INK}; line-height: 1.25; }}
  .stage .when {{ font-size: 0.85rem; color: {INK_SECONDARY}; margin-bottom: 0.45rem; }}
  .stage .some {{ font-size: 0.8rem; color: {MUTED}; margin: -0.35rem 0 0.45rem; }}
  .stage dl {{ display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 0.18rem 0.8rem; margin: 0; padding: 0;
                font-size: 0.92rem; }}
  .stage dt {{ color: {INK_SECONDARY}; font-weight: 400; }}
  .stage dd {{ margin: 0; text-align: right; font-weight: 600; color: {INK}; font-variant-numeric: tabular-nums; }}
  @media (max-width: 760px) {{ .stages {{ grid-template-columns: minmax(0, 1fr); }} }}

  .empty {{ text-align: center; padding: 3.2rem 1rem 1.2rem; color: {INK_SECONDARY}; }}
  .empty b {{ display: block; font-size: 1.2rem; color: {INK}; margin-bottom: 0.3rem; }}
  .status {{ font-size: 0.8rem; color: {INK_SECONDARY}; text-align: right; line-height: 1.25; }}
  .status .dot {{ display: inline-block; width: 0.5rem; height: 0.5rem; border-radius: 50%; margin-right: 0.35rem; }}

  [data-testid="stCaptionContainer"] {{ color: {INK_SECONDARY}; }}
  [data-testid="stExpander"] details {{ background: {SURFACE}; }}
  [data-baseweb="tab-list"] {{ gap: 0.4rem; }}
  [data-testid="stVegaLiteChart"] {{ width: 100%; }}

  /* A chart's hover box: Streamlit stacks each figure's name above its value, which makes a long box that runs off
     the screen. Name and value share a line here, so the box is half the height. */
  #vg-tooltip-element.vg-tooltip {{ max-width: 34rem; }}
  #vg-tooltip-element.vg-tooltip td.key, #vg-tooltip-element.vg-tooltip td.value {{
    display: table-cell; width: auto; max-width: none; white-space: nowrap; font-size: 0.78rem; line-height: 1.25;
    padding-top: 1px; padding-bottom: 1px; vertical-align: baseline; }}
  #vg-tooltip-element.vg-tooltip td.key {{ text-align: left; padding-right: 0.9rem; }}
  #vg-tooltip-element.vg-tooltip td.value {{ text-align: right; font-variant-numeric: tabular-nums; }}
</style>
"""


def apply_styles():
    st.html(CSS)


def card(name):
    """A white, bordered container. ``name`` must be unique on the page."""
    return st.container(key=f"card_{name}")


def page_title(title, subtitle=None):
    st.html(f"<div class='page-title'><h1>{escape(title)}</h1>" + (f"<p>{subtitle}</p>" if subtitle else "") + "</div>")


def chart_title(title, subtitle=None):
    st.html(f"<div class='chart-title'><b>{escape(title)}</b>" + (f"<span>{subtitle}</span>" if subtitle else "") + "</div>")


def legend(items):
    """A chart key: ``(label, colour)`` swatches, or ``(label, colour, "line")`` for a line."""
    parts = []
    for label, colour, *kind in items:
        parts.append(f"<span><i class='{kind[0] if kind else ''}' style='background:{colour}'></i>{escape(label)}</span>")
    st.html(f"<div class='key'>{''.join(parts)}</div>")


def notice(message=None, kind="warning"):
    """A message in a place drawn whether or not there is a message.

    Streamlit knows each element by its position, so a message that comes and goes would move everything after it to
    a new position and redraw it, which makes the page jump. An empty placeholder keeps the positions.
    """
    slot = st.empty()
    if message:
        getattr(slot, kind)(message)


def explain(text, label="How to read this"):
    """The long explanation of a chart, folded away under it."""
    with st.expander(label, icon=":material/help:"):
        st.markdown(text)


def empty_state(title, text):
    st.html(f"<div class='empty'><b>{escape(title)}</b>{text}</div>")


def tier_headline(shares, counts, notes):
    """The four outcome tiers as one split bar and a tile each; ``shares``, ``counts`` and ``notes`` are by tier."""
    bar = "".join(
        f"<div title='{escape(tier)}: {shares[tier]:.1%}' style='flex:{max(shares[tier], 0.0001):.4f} 1 0; "
        f"background:{TIER_COLOURS[tier]}'>{f'{shares[tier]:.0%}' if shares[tier] >= 0.06 else ''}</div>"
        for tier in shares.index if shares[tier] > 0)
    tiles = "".join(
        f"<div class='tier' style='--c:{TIER_COLOURS[tier]}'><div class='name'>{escape(tier)}</div>"
        f"<div class='value'>{shares[tier]:.1%}</div><div class='note'>{notes[tier]}</div>"
        f"<div class='count'>{counts[tier]:,} of {sum(counts.values()):,} paths</div></div>" for tier in shares.index)
    st.html(f"<div class='tier-bar'>{bar}</div><div class='tiers'>{tiles}</div>")


def configure(chart):
    """The one chart configuration: quiet axes and grid, the app's type, a legend above the plot."""
    return (chart.configure(background="transparent", font=FONT, padding={"left": 2, "right": 6, "top": 4, "bottom": 2})
            .configure_view(stroke=None)
            .configure_axis(labelColor=MUTED, titleColor=INK_SECONDARY, labelFontSize=12, titleFontSize=12,
                            titleFontWeight="normal", titlePadding=8, gridColor=GRID, gridOpacity=1, domainColor=AXIS,
                            tickColor=AXIS, tickSize=4, labelPadding=5)
            .configure_axisX(grid=False)
            .configure_axisY(domain=False, ticks=False)
            .configure_legend(orient="top", direction="horizontal", title=None, labelColor=INK_SECONDARY, labelFontSize=12,
                              symbolSize=110, symbolStrokeWidth=0, padding=0, offset=10, labelLimit=260, columnPadding=14)
            .configure_line(strokeWidth=2, strokeCap="round", strokeJoin="round")
            .configure_text(font=FONT, color=INK_SECONDARY))


# Altair's schema validation takes about a third of the time to build a chart. The app skips it; the test suite
# sets this variable, so every chart a test draws is validated.
VALIDATE = os.environ.get("FINANCIAL_SIMULATIONS_VALIDATE_CHARTS", "") not in ("", "0")
ALTAIR_SETTINGS = threading.Lock()  # Altair's active theme and data transformer are shared by every thread
CHARTS_KEPT = 120


def draw(chart, views=None, **options):
    """Show a chart, building its specification now. ``views`` maps a selection's name to the name prefixes of the
    views it belongs to, replacing Altair's own lists (see ``charts.path_story``).

    For a chart whose inputs can be named, ``draw_once`` is faster: it also skips building the chart.
    """
    draw_specification(drawable(chart, views), **options)


def draw_once(key, build, **options):
    """Show the chart ``build()`` returns, building it only the first time ``key`` is seen for these results.

    ``key`` must name everything the chart depends on: the result (``id(run)``) and each choice that changes it.
    ``build`` returns a chart, or a chart and its selections' views. A later draw with the same key sends the kept
    specification; the browser leaves an identical chart as it is, zoom and legend clicks included.
    """
    draw_specification(once(key, lambda: drawable(*_with_views(build()))), **options)


def _with_views(made):
    return made if isinstance(made, tuple) else (made, None)


def once(key, make):
    """``make()``, worked out the first time ``key`` is seen for these results and kept (the most recent
    ``CHARTS_KEPT`` keys). ``state.clear_result_caches`` empties it when the results change."""
    cache = st.session_state.setdefault("result_cache", {})
    if key in cache:
        cache[key] = cache.pop(key)  # the most recently used is last
    else:
        while len(cache) >= CHARTS_KEPT:
            cache.pop(next(iter(cache)))
        cache[key] = make()
    return cache[key]


@lru_cache(maxsize=2)
def configuration(plain=False):
    """The chart configuration as a plain dictionary, worked out once. ``plain`` leaves out Altair's default theme
    (its 300 by 300 view), as ``st.altair_chart`` does."""
    with ALTAIR_SETTINGS, (alt.theme.enable("none") if plain and alt.theme.active == "default" else nullcontext()):
        return configure(alt.Chart(pd.DataFrame({"x": [0]})).mark_point()).to_dict()["config"]


def specification(chart, views, validate=None):
    """A chart as a Vega-Lite dictionary with the app's configuration and each selection's views (``with_views``).

    Speed: the configuration is added to the dictionary, because each Altair ``configure_*`` call copies the whole
    chart, and Altair's schema validation is skipped unless ``validate`` or ``VALIDATE`` is set.
    """
    with alt.data_transformers.disable_max_rows():  # as st.altair_chart does: a 40-year weekly line is over the limit
        spec = chart.to_dict(validate=VALIDATE if validate is None else validate)
    spec["config"] = configuration()
    return with_views(spec, views)


def described(chart, views=None):
    """A chart as a Vega-Lite dictionary with the app's configuration, its tables still rows under ``datasets``.

    Without ``views`` the chart gets the settings ``st.altair_chart`` would give it (no default 300 by 300 view).
    """
    if views is not None:
        return specification(chart, views)
    with (ALTAIR_SETTINGS, (alt.theme.enable("none") if alt.theme.active == "default" else nullcontext()),
          alt.data_transformers.disable_max_rows()):  # the theme is switched only while the lock is held
        spec = chart.to_dict(validate=VALIDATE)
    spec["config"] = configuration(plain=True)
    return spec


def drawable(chart, views=None):
    """A chart as the specification ``draw_specification`` sends, with its tables ready to send.

    Streamlit takes a specification's named tables (``datasets``) out and sends them as Arrow, converting each one
    on every draw. Here each is converted once (``packed``), so a kept specification costs nothing to send again.
    A table with a list in a cell cannot go that way: the browser does not get its lists back as lists. It is
    written into the views that use it instead, where it stays JSON (``inlined``).
    """
    return packed(inlined(described(chart, views)))


def inlined(spec):
    """``spec`` with each named table that holds a list or dictionary in a cell written into the views and lookups
    that use it (see ``drawable``).

    A table the top level uses stays named: Streamlit would take top-level rows out again. The given dictionary is
    left as it was.
    """
    tables = spec.get("datasets") or {}
    top = spec.get("data", {}).get("name") if isinstance(spec.get("data"), dict) else None
    moved = {name for name, rows in tables.items() if name != top and not isinstance(rows, bytes)
             and any(isinstance(value, (list, dict)) for row in rows for value in row.values())}
    if not moved:
        return spec

    rows = {name: _json_rows(tables[name]) for name in moved}

    def walk(node):
        if isinstance(node, list):
            return [walk(part) for part in node]
        if not isinstance(node, dict):
            return node
        made = {}
        for name, part in node.items():
            if name == "data" and isinstance(part, dict) and part.get("name") in moved:
                made[name] = {**{k: v for k, v in part.items() if k != "name"}, "values": rows[part["name"]]}
            elif name not in ("datasets", "config", "data"):
                made[name] = walk(part)
            else:
                made[name] = part
        return made

    kept = {name: table for name, table in tables.items() if name not in moved}
    made = {name: part if name in ("data", "datasets", "config") else walk(part) for name, part in spec.items()}
    if kept:
        made["datasets"] = kept
    else:
        made.pop("datasets", None)
    return made


def _json_rows(rows):
    """Rows that JSON can hold: a column of plain dates (Altair leaves them as they are) becomes ISO text."""
    dated = {name for row in rows for name, value in row.items() if isinstance(value, date)}
    if not dated:
        return rows
    return [{name: value.isoformat() if isinstance(value, date) else value for name, value in row.items()} for row in rows]


def packed(spec):
    """``spec`` with each named table of rows as Arrow bytes (see ``drawable``); the given dictionary is left as it was."""
    from streamlit.dataframe_util import convert_anything_to_arrow_bytes

    tables = {name: rows if isinstance(rows, bytes) else convert_anything_to_arrow_bytes(rows)
              for name, rows in spec.get("datasets", {}).items()}
    return {**spec, "datasets": tables} if tables else spec


def draw_specification(spec, **options):
    st.vega_lite_chart(spec, theme=None, width="stretch", **options)


def with_views(spec, views):
    """A chart specification with each named selection attached to the views whose names start with its prefixes."""
    names = []

    def walk(node):
        if isinstance(node, dict):
            if "mark" in node and "name" in node:
                names.append(node["name"])
            for part in ("layer", "vconcat", "hconcat", "concat"):
                for child in node.get(part, []):
                    walk(child)

    walk(spec)
    for param in spec.get("params", []):
        if param["name"] in views:
            param["views"] = [n for n in names if n.startswith(tuple(views[param["name"]]))]
    return spec


__all__ = ["ACCENT", "NEUTRAL", "TALL", "MEDIUM", "SHORT", "apply_styles", "card", "chart_title", "configure", "draw",
           "described", "draw_once", "draw_specification", "drawable", "inlined", "once", "packed", "specification",
           "empty_state",
           "explain", "legend", "page_title", "tier_headline"]
