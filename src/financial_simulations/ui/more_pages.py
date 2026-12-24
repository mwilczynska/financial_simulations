"""The Compare and Markets pages."""

import altair as alt
import pandas as pd
import streamlit as st

from financial_simulations.reporting.palette import portfolio_palette
from financial_simulations.retirement.analysis import COMBINED, mixes
from financial_simulations.retirement.couples import PEOPLE
from financial_simulations.retirement.flows import milestones
from financial_simulations.retirement.plan import has_target, holders, is_couple, people_names, retirement_window
from financial_simulations.retirement.strategy_results import (DEFAULT_FLOW, MEASURES, OUTFLOWS, STRATEGY_COLOURS,
                                                               STRATEGY_NAMES, available_flows, comparison_table,
                                                               portfolio_colours, portfolio_measures,
                                                               retirement_age_lines, wealth_lines, yearly_medians)
from financial_simulations.ui import charts
from financial_simulations.ui.results import compared_portfolios, derived, header
from financial_simulations.ui.state import compact, fit, percent_column, percentile_table, share, sticky, sticky_choice
from financial_simulations.ui.theme import MEDIUM, card, chart_title, draw_once, explain, legend, once, page_title


def strategy_scale(rules):
    """Each strategy's fixed colour, whatever is ticked: colour follows the strategy, not its position."""
    return alt.Scale(domain=[STRATEGY_NAMES[r] for r in rules], range=[STRATEGY_COLOURS[r] for r in rules])


def measure_cell(value, kind):
    """One figure of a comparison table: a share of paths, an age in years or an amount of money."""
    if kind == "age":
        return "–" if value is None or pd.isna(value) else f"{value:.1f}"
    return share(value) if kind == "share" else compact(value)


# What differs between the two comparisons: the column the results are keyed by and the words around the charts.
STRATEGY_WORDS = {
    "column": "Strategy", "each": "strategy", "legend": "strategies", "bars": "strategy_bars",
    "table": ("Read risk, spending and wealth together: a strategy that spends less always ends with more. The first "
              "three rows count each path once by the worst it reached (the Outcomes page's tiles). *Average "
              "retired-year spending* is each path's spending paid, averaged over its full retired years; *spending "
              "over full retired years* is the total. A *10th percentile* is the level 90% of paths beat, so it "
              "describes bad markets. The *lowest retired year* is each path's smallest year of spending paid "
              "(shortfalls lower it). Every figure is a separate median or percentile across paths, so a column need "
              "not describe one path."),
    "wealth": "The strategies match until retirement and separate after it. Lines are worked out month by month: no "
              "single path follows them.",
    "retired": "Before retirement every strategy is the same, so those years add bars but no difference.",
    "years": "Outflows are shown as positive amounts paid. Medians are taken year by year, so a strategy's bars need "
             "not come from one path. Fixed spending is the same every year on each path; its median dips only where "
             "paths ran short and paid less."}
PORTFOLIO_WORDS = {
    "column": "Portfolio", "each": "portfolio", "legend": "portfolios", "bars": "portfolio_bars",
    "table": ("Read risk, spending and wealth together: a portfolio with a higher median often has deeper falls and a "
              "lower 10th percentile. The *paths* rows count each path once by the worst it reached (the Outcomes "
              "page's tiles). A *10th percentile* is the level 90% of paths beat, so it describes bad markets; for the "
              "*largest fall in wealth* it is a fall that one path in ten exceeded. With a wealth target the "
              "*retirement age* rows say when each portfolio's paths retired: a portfolio that reaches the target "
              "sooner retires earlier and then has more years of spending to fund. Every figure is a separate median "
              "or percentile across paths, so a column need not describe one path. Each portfolio starts with "
              "today's balances already held in its mix; the tax and cost of switching are not modelled."),
    "wealth": "Every portfolio starts from the same balances and sees the same market days on each path. Lines are "
              "worked out month by month: no single path follows them.",
    "retired": "Leaves out the years before retirement and the part years at each end.",
    "years": "Outflows are shown as positive amounts paid. Medians are taken year by year, so a portfolio's bars need "
             "not come from one path."}


def comparison_rows(runs, names, measures):
    """The statistics table as shown: one formatted column for each compared result."""
    table = comparison_table(runs, measures, {k: derived(run).outcomes for k, run in runs.items()})
    named = derived(next(iter(runs.values()))).named
    return pd.DataFrame({"Measure": table["Measure"].map(named),
                         **{names[k]: [measure_cell(v, kind) for v, kind in zip(table[k], table["Kind"])] for k in runs}})


def retirement_ages_card(runs, keys, kept, names, colour, column):
    """When the paths retired, for compared portfolios in a plan with a wealth target; one person of a couple at a time."""
    plan = next(iter(runs.values())).plan
    people = {name: (who, holder) for who, holder, name in zip(PEOPLE, holders(plan), people_names(plan))
              if holder["person"].get("retire_at_wealth")}
    people = {name: value for name, value in people.items() if not retirement_age_lines(runs, column, value[0]).empty}
    if not people:
        return
    with card("compareages"):
        name = next(iter(people))
        if len(people) > 1:
            name = st.segmented_control("Whose retirement", list(people), required=True, label_visibility="collapsed",
                                        key=sticky_choice("compare_person", list(people)))
        who, holder = people[name]
        ages = once(("compare_age_rows", *kept, who), lambda: retirement_age_lines(runs, column, who))
        earliest, latest = retirement_window(holder)
        chart_title("When you retire" if not is_couple(plan) or name == "You" else f"When {name} retires",
                    "The share of paths retired by each age, one line per portfolio. Each path "
                    "retires the day after " + ("the household's" if is_couple(plan) else "its") + " wealth first reaches the target"
                    + (f", not before {earliest}" if earliest else "") + f", and at {latest} at the latest.")
        draw_once(("compare_ages", *kept, who), lambda: ages_chart(ages, keys, names, colour, column, latest))


def ages_chart(ages, keys, names, colour, column, latest):
    """The share of paths retired by each age, one stepped line for each compared result."""
    labels = [names[k] for k in keys]
    low = min(float(ages["Age"].min()), latest - 1.0) - 0.25
    ages = pd.concat([pd.DataFrame({"Age": low, "Share retired": 0.0, column: keys}), ages], ignore_index=True)
    ages[column] = ages[column].map(names)
    drawn, _ = charts.toggle(alt.Chart(ages).mark_line(interpolate="step-after", strokeWidth=2).encode(
        x=alt.X("Age:Q", scale=alt.Scale(domain=[low, latest + 0.25], nice=False), title="Age"),
        y=alt.Y("Share retired:Q", axis=alt.Axis(format=".0%"), scale=alt.Scale(domain=[0, 1]),
                title="Share of paths retired by this age"),
        color=colour, tooltip=[f"{column}:N", alt.Tooltip("Age:Q", format=".1f"),
                               alt.Tooltip("Share retired:Q", format=".0%")]), column, labels, "portfolio_ages")
    return drawn.properties(height=MEDIUM - 40)


def wealth_chart(lines, names, colour, column, labels, low, marks, legend_key):
    """Median wealth at each month end by compared result, with the 10th percentiles when ``low``; and its views.

    Speed (ADR 0065): the chart is drawn on canvas, and the pointer is followed by one invisible strip for each
    month whose tooltip lists every compared result (``charts.cursor_layers``). A nearest-point search needs a
    hover target and a cell around it for every point, thousands of elements that took the browser seconds to build.
    """
    lines = lines.assign(**{column: lines[column].map(names)})
    long = lines.melt(["Date", column], value_vars=["Median", "P10"] if low else ["Median"], var_name="Statistic",
                      value_name="Wealth")
    long["Statistic"] = long["Statistic"].map({"Median": "Median", "P10": "10th percentile"})
    axis = charts.year_axis(long)

    def x(field="Date"):
        return alt.X(f"{field}:T", title=None, axis=axis)

    drawn, visible = charts.toggle(alt.Chart(long).mark_line(strokeWidth=2).encode(
        x=x(), color=colour, y=alt.Y("Wealth:Q", title="Total wealth, today's dollars", axis=charts.money_axis()),
        strokeDash=alt.StrokeDash("Statistic:N", scale=alt.Scale(domain=["Median", "10th percentile"], range=[[1, 0], [6, 3]]),
                                  legend=alt.Legend() if low else None)), column, labels, legend_key)
    drawn = drawn.properties(name="compare_lines_0")
    # One row for each month, with each result's figures side by side for the tooltip.
    median = lines.pivot(index="Date", columns=column, values="Median")
    months = pd.DataFrame({"Date": median.index, **{f"m{i}": median[label].to_numpy() for i, label in enumerate(labels)}})
    tooltip = [alt.Tooltip(f"m{i}:Q", title=label + (": median" if low else ""), format="$,.0f")
               for i, label in enumerate(labels)]
    if low:
        worst = lines.pivot(index="Date", columns=column, values="P10")
        months = months.assign(**{f"p{i}": worst[label].to_numpy() for i, label in enumerate(labels)})
        tooltip += [alt.Tooltip(f"p{i}:Q", title=f"{label}: 10th percentile", format="$,.0f")
                    for i, label in enumerate(labels)]
    months = charts.add_age(months)
    cursor = alt.selection_point(name="compare_cursor", fields=["Date"], on="pointerover", clear="pointerout", empty=False)
    hover = charts.cursor_layers(months, x, cursor, [alt.Tooltip("Date:T", title="Month", format="%b %Y"),
                                                     *charts.age_tooltip(months), *tooltip],
                                 months["Date"].iloc[0], months["Date"].iloc[-1])
    # One flat layer: nesting a chart that owns a selection inside another layer duplicates its signals. Each
    # selection belongs to its own layer only (see charts.path_story on Altair's lists of views).
    chart = charts.zoomable(alt.layer(drawn, *charts.milestone_layers(marks), *hover).properties(
        height=MEDIUM + 40, usermeta={"embedOptions": {"renderer": "canvas"}}))
    return chart, {visible.name: ("compare_lines_",), cursor.name: ("cursor_targets_",)}


def bars_chart(bars, keys, names, colour, column, flow, marks, legend_key):
    """One flow's yearly median by compared result: a group of bars for each financial year."""
    labels = [names[k] for k in keys]
    width = 0.84 / len(keys)
    position = {k: i for i, k in enumerate(keys)}
    x0 = bars["FY ending"] - 0.42 + bars[column].map(position) * width
    bars = bars.assign(x0=x0, x1=x0 + width * 0.88, **{column: bars[column].map(names)})  # a small gap between bars
    bars = charts.with_period(bars)
    outflow = flow in OUTFLOWS
    chart, _ = charts.toggle(alt.Chart(bars).mark_bar(cornerRadiusTopLeft=2, cornerRadiusTopRight=2).encode(
        x=alt.X("x0:Q", axis=charts.fy_axis(bars), scale=charts.fy_scale(bars)), x2="x1:Q",
        y=alt.Y("Value:Q", title=f"Median {flow.lower()}" + (" paid" if outflow else "") + " per year, today's dollars",
                axis=charts.money_axis()), y2=alt.datum(0), color=colour,
        tooltip=[*charts.year_tooltip(), f"{column}:N", alt.Tooltip("Value:Q", title="Median", format="$,.0f")]),
        column, labels, legend_key)
    first, last = int(bars["FY ending"].min()) - 0.6, int(bars["FY ending"].max()) + 0.6
    # Markers outside the years shown (retirement falls before the first full retired year) would sit on the axis.
    inside = marks.loc[marks["Position"].between(first, last)] if not marks.empty else marks
    return charts.with_milestones(alt.layer(chart, charts.zero_rule()).properties(height=MEDIUM), inside, "Position:Q")


def comparison(runs, names, colours, marks, measures, words):
    """The table, wealth lines and yearly bars for compared strategies or portfolios.

    ``runs`` maps each key (a rule or a portfolio's name) to its result; ``names`` and ``colours`` are by key.

    Speed (ADR 0065): each table and chart is worked out once for the results compared and the choices that change
    it (``once``, ``draw_once``), so a click redraws only what it changed.
    """
    keys, column = list(runs), words["column"]
    labels = [names[k] for k in keys]
    kept = (column, *[id(run) for run in runs.values()])  # what every table and chart here is worked out from
    with card("comparetable"):
        shown = once(("compare_table", *kept), lambda: comparison_rows(runs, names, measures))
        st.dataframe(shown, width="stretch", hide_index=True, height=fit(shown),
                     column_config={"Measure": st.column_config.TextColumn("Measure", pinned=True, width="large")})
        explain(words["table"])
    colour = alt.Color(f"{column}:N", scale=alt.Scale(domain=labels, range=[colours[k] for k in keys]))
    if column == "Portfolio":
        retirement_ages_card(runs, keys, kept, names, colour, column)
    with card("comparewealth"):
        left, right = st.columns([3, 1.4], vertical_alignment="center")
        with left:
            chart_title("Wealth over time", "Median total wealth across paths at each month end, one line per "
                                            f"{words['each']}.")
        with right:
            low = st.toggle("Add the 10th percentile", key=sticky("compare_p10", False),
                            help="Dashed lines that 90% of paths stay above: bad markets.")
        lines = once(("compare_wealth_rows", *kept), lambda: wealth_lines(runs, column))
        draw_once(("compare_wealth", *kept, low),
                  lambda: wealth_chart(lines, names, colour, column, labels, low, marks, words["legend"]))
        st.caption(words["wealth"])
    with card("compareyears"):
        flows = available_flows(runs)
        left, mid, right = st.columns([2.2, 1.6, 1.4], vertical_alignment="bottom")
        with left:
            chart_title("Year by year", f"The median across paths of one flow in each year, by {words['each']}.")
        with mid:
            named = derived(next(iter(runs.values()))).named
            flow = st.selectbox("Flow", flows, key=sticky_choice("compare_flow", flows, DEFAULT_FLOW),
                                format_func=lambda f: f"{f} (withdrawals)" if f == "Spending" else named(f))
        with right:
            retired = st.toggle("Full retired years only", key=sticky("compare_retired", True), help=words["retired"])
        bars = once(("compare_year_rows", *kept, flow, retired), lambda: yearly_medians(runs, flow, retired, column))
        if bars.empty:
            st.info("No full retired financial year falls inside the horizon, so there is nothing to compare year by "
                    "year. Raise *Years to simulate* (Plan, Assumptions).")
            return
        draw_once(("compare_years", *kept, flow, retired),
                  lambda: bars_chart(bars, keys, names, colour, column, flow, marks, words["bars"]))
        st.caption(words["years"])


@st.fragment
def compare_page(run):
    """Compared portfolios for one strategy, or compared strategies for one portfolio (ADRs 0045 and 0064)."""
    variants = compared_portfolios(run)
    rules = list(run.strategies or {run.rule: run})
    paths = len(run.retirement_paths)
    modes = (["Portfolios"] if len(variants) > 1 else []) + (["Strategies"] if len(rules) > 1 else [])
    left, right = st.columns([1.6, 1], vertical_alignment="center")
    with right:
        mode = modes[0] if len(modes) == 1 else st.segmented_control(
            "Compare", modes, required=True, width="stretch", key=sticky_choice("compare_mode", modes, modes[0]))
        if mode == "Portfolios" and len(rules) > 1:
            rule = st.segmented_control("Spending strategy", rules, format_func=STRATEGY_NAMES.get, required=True,
                                        key=sticky_choice("strategy_pick", rules, rules[0]), width="stretch")
        elif mode == "Strategies" and len(variants) > 1:
            names = list(variants)
            name = st.segmented_control("Portfolio", names, required=True, width="stretch",
                                        key=sticky_choice("portfolio_pick", names, names[0]))
    if mode == "Portfolios":
        rule = rule if len(rules) > 1 else rules[0]
        runs = {name: (each.strategies or {each.rule: each})[rule] for name, each in variants.items()}
        first = next(iter(runs.values()))
        with left:
            page_title("Compare portfolios",
                       f"All {len(runs)} portfolios ran through the daily tax ledger on the same {paths:,} market paths, "
                       "with every other input unchanged, so the differences come from the portfolio alone"
                       + (f" ({STRATEGY_NAMES[rule]} spending)" if len(rules) > 1 else "") + ". Today's dollars.")
        d = derived(first)
        # With a wealth target each portfolio retires at its own dates, so the marker is the latest age.
        marks = (milestones(first.plan, d.start, d.end) if has_target(first.plan) else d.marks)
        comparison(runs, {name: name for name in runs}, portfolio_colours(runs), marks, portfolio_measures(first.plan),
                   PORTFOLIO_WORDS)
    else:
        chosen = variants[name] if len(variants) > 1 else run
        strategies = chosen.strategies
        with left:
            page_title("Compare strategies",
                       f"All {len(rules)} spending strategies ran through the daily tax ledger on the same {paths:,} market "
                       "paths, with every other input unchanged and the same starting spending, so the differences come "
                       "from the strategy alone" + (f" ({chosen.portfolio} portfolio)" if len(variants) > 1 else "")
                       + ". Today's dollars.")
        comparison(strategies, STRATEGY_NAMES, STRATEGY_COLOURS, derived(chosen).marks, MEASURES, STRATEGY_WORDS)


@st.fragment
def future_fan(run, names, marks):
    portfolios = run.portfolios
    with card("fan"):
        left, right = st.columns([2, 1.6], vertical_alignment="center")
        with left:
            chart_title("Simulated future growth", "$100 left alone in each portfolio, after inflation: no additions, "
                                                   "withdrawals or tax.")
        with right:
            selected = st.segmented_control("Portfolio", names, required=True, label_visibility="collapsed",
                                            key=sticky_choice("portfolio_result", names, names[0]))
        draw_once(("market_fan", id(run), selected), lambda: charts.band_chart(
            portfolios.paths.loc[portfolios.paths["Portfolio"] == selected], "Growth of $100 in today's dollars · log scale",
            log=True, color=portfolio_palette(names)[selected], marks=marks))
        st.caption("Dark band: the middle half of paths. Light band: 90% of paths. Line: the median at each month.")


def markets_page(run):
    run = header(run, "Markets", "The portfolios you entered, how they behaved in history and how the simulated futures "
                                 "are built. Investment returns only: your contributions, spending and tax are on the "
                                 "other pages.", strategies=False)
    plan, portfolios, market = run.plan, run.portfolios, run.market
    tickers = list(plan["assets"])
    colours = charts.ticker_colours(tickers)
    # The outside and super mixes; a couple can hold more than one of either (``analysis.mixes``), two to a row.
    held = mixes(plan)
    slots = [column for _ in range(0, len(held), 2) for column in st.columns(2, gap="medium")]
    for number, (column, mix) in enumerate(zip(slots, held)):
        title, balance = mix["title"], mix["balance"]
        with column, card(f"alloc_{number}"):
            chart_title(f"{title} · {compact(balance)}", "Rebalanced every January" if mix["rebalance"] else "Buy and hold")
            weights = pd.DataFrame([{"Ticker": t, "Weight": w, "Label": f"{t} {w:.0%}", "Amount": w * balance}
                                    for t, w in mix["weights"].items()])
            a, b = st.columns([1, 1.1], vertical_alignment="center")
            with a:
                draw_once(("market_weights", id(run), number), lambda: charts.allocation_pie(weights, tickers))
            with b:
                legend([(f"{t} {w:.0%}", colours[t]) for t, w in zip(weights["Ticker"], weights["Weight"])])
                stats = portfolios.summary.set_index("Portfolio").loc[title]
                st.markdown(f"Historical growth **{share(stats['CAGR'])}** a year  \nVolatility **{share(stats['Volatility'])}**  \n"
                            f"Deepest fall **{share(stats['Maximum drawdown'])}**",
                            help=f"Whole portfolio, {stats['First']} to {stats['Last']}, nominal, measured daily.")
    summary = portfolios.summary.copy()
    for field in ("CAGR", "Volatility", "Maximum drawdown", "Worst calendar year", "Best calendar year", "Positive years"):
        summary[field] *= 100
    first, last = summary["First"].iloc[0], summary["Last"].iloc[0]
    with card("history"):
        chart_title("Historical growth", f"$100 invested at the start of the shared history, {first} to {last}; nominal, "
                                         "log scale.")
        history = portfolios.historical
        names = list(dict.fromkeys(history["Portfolio"]))
        draw_once(("market_history", id(run)), lambda: charts.zoomable(charts.toggle(
            alt.Chart(history).mark_line(strokeWidth=1.8).encode(
                x=alt.X("Date:T", title=None, axis=charts.year_axis(history)),
                y=alt.Y("Growth of 100:Q", scale=alt.Scale(type="log"), title="Growth of $100 · log scale",
                        axis=charts.log_axis(float(history["Growth of 100"].min()), float(history["Growth of 100"].max()))),
                color=alt.Color("Portfolio:N", scale=alt.Scale(domain=names, range=[portfolio_palette(names)[n] for n in names])),
                tooltip=[alt.Tooltip("Date:T", format="%b %Y"), "Portfolio:N",
                         alt.Tooltip("Growth of 100:Q", format="$,.0f")]
            ).properties(height=MEDIUM), "Portfolio", names, "history")[0]))
        st.dataframe(summary.drop(columns=["First", "Last"]), width="stretch", hide_index=True, column_config={
            "CAGR": percent_column("CAGR", "Compound annual growth rate of the whole portfolio over the full shared history."),
            "Volatility": percent_column("Volatility", "Standard deviation of daily portfolio returns times √252."),
            "Maximum drawdown": percent_column("Max drawdown", "Deepest fall from an earlier peak, measured daily."),
            "Longest drawdown (years)": st.column_config.NumberColumn("Longest drawdown (yrs)", format="%.1f",
                                                                      help="Longest time from a peak until it was regained."),
            "Worst calendar year": percent_column("Worst year"), "Best calendar year": percent_column("Best year"),
            "Positive years": percent_column("Positive years", "Share of full calendar years with a gain.", 0)})
        shares = portfolios.combined_shares
        explain(f"Statistics for each portfolio as a whole ({market.manifest['common_returns']:,} joint daily returns, "
                f"{market.path.currency} total returns), using the same rebalancing as the simulations. Historical "
                "returns are **nominal**: the source data have no inflation history. On a log scale equal vertical distances are equal percentage "
                "changes, so a straight line means steady compound growth. Reconstructed pre-fund history is a model, "
                "not observed fund performance. Rebalancing matters: an annually rebalanced mix of volatile, weakly "
                "correlated assets can grow faster than any of its parts, because each January it sells what rose and "
                "buys what fell."
                + (" The **combined** portfolio is "
                   + ("both accounts" if len(shares) == 2 else "these portfolios") + " together: "
                   + (f"{shares['Outside super']:.1%} outside and {shares['Inside super']:.1%} inside super"
                      if set(shares) == {"Outside super", "Inside super"} else
                      ", ".join(f"{part:.1%} {title}" for title, part in shares.items()))
                   + " at the start, by invested balance. Each account keeps its "
                   "own mix; money never moves between them, so the split drifts with returns." if shares else ""))
    simulated = set(portfolios.paths["Portfolio"])
    names = [p for p in (*(mix["title"] for mix in held), COMBINED) if p in simulated]
    future_fan(run, names, milestones(plan, portfolios.dates[0], portfolios.dates[-1]))
    outcomes = portfolios.outcomes
    with card("distributions"):
        chart_title("How the simulated paths differ", f"{plan['market']['paths']:,} paths; dashed lines are medians.")
        a, b = st.columns(2, gap="medium")
        with a:
            draw_once(("market_growth", id(run)), lambda: charts.overlay_histogram(
                outcomes, "Annualised growth", "Growth per year after inflation", series=tuple(names)))
        with b:
            draw_once(("market_falls", id(run)), lambda: charts.overlay_histogram(
                outcomes, "Maximum drawdown", "Deepest fall from a peak", series=tuple(names)))

        def percentiles():
            table = []
            for title in names:
                part = outcomes.loc[outcomes["Portfolio"] == title]
                t = percentile_table(part, {"Ending value of $100 (today's dollars)": ("Terminal growth of 100", "money"),
                                            "Annualised growth after inflation": ("Annualised growth", "percent"),
                                            "Annualised volatility": ("Annualised volatility", "percent"),
                                            "Maximum drawdown": ("Maximum drawdown", "percent"),
                                            "Longest drawdown (years)": ("Longest drawdown (years)", "number")})
                t.insert(0, "Portfolio", title)
                table.append(t)
            return pd.concat(table)

        table = once(("market_percentiles", id(run)), percentiles)
        st.dataframe(table, width="stretch", hide_index=True, height=fit(table))
        st.caption("Read across a row: 5% of paths fall below the 5th-percentile value, half below the median. For "
                   "drawdowns the 5th percentile is the severe end.")
    with st.expander("Ticker-level source statistics", icon=":material/table:"):
        asset_table = market.asset_summary.copy()
        for field in ("Full-sample CAGR", "Daily volatility, annualised", "Maximum drawdown", "Cash contribution proxy"):
            asset_table[field] *= 100
        st.dataframe(asset_table, width="stretch", hide_index=True, column_config={
            "Full-sample CAGR": percent_column("CAGR"), "Daily volatility, annualised": percent_column("Volatility"),
            "Maximum drawdown": percent_column("Max drawdown"),
            "Cash contribution proxy": percent_column("Cash proxy %/yr", digits=2),
            "Observations": st.column_config.NumberColumn(format="%,d")})
        st.caption(f"Each ticker over its own full history, measured in {market.path.currency}; a ticker quoted in the "
                   "other currency is converted and covers the days with an exchange rate. The cash proxy averages "
                   "annual sums of daily cash distributions over complete years. The tax ledger uses it to split total "
                   "return into income and price; it is not added to growth. Franking is only what you enter on the "
                   "Investments tab.")
