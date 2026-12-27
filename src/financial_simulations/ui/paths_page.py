"""The Paths page: one path's daily ledger in full, or a group of paths summarised."""

from datetime import date

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from financial_simulations.reporting.palette import BOLD_SERIES, portfolio_palette
from financial_simulations.retirement.couples import PEOPLE, own, owner_names
from financial_simulations.retirement.flows import OFFSET_ACCOUNTS, account_flows, fold_taxes, household_flows
from financial_simulations.retirement.outcomes import TIERS, ending_percentiles
from financial_simulations.retirement.path_markets import COMBINED_PORTFOLIO, PORTFOLIO, group_markets, path_markets, real_growth
from financial_simulations.retirement.paths import OFFSET, largest_fall
from financial_simulations.retirement.plan import (called_whose, has_offset, move_in_day, offset_loans, people_names, slug,
                                                   whose)
from financial_simulations.retirement.real import real_daily, real_events, year_deflator
from financial_simulations.retirement.run_plan import ledger_for_path
from financial_simulations.rules.au.superannuation import age_on
from financial_simulations.ui import charts
from financial_simulations.ui.people import own_boxes
from financial_simulations.ui.results import derived, header, kept_tabs, path_marks
from financial_simulations.ui.state import (affected, compact, fit, key, listed, money_column, ordinal, percent_column,
                                            plural, result_key, share, sticky, sticky_choice)
from financial_simulations.ui.theme import SHORT, card, chart_title, draw_once, draw_specification, drawable, explain


def selected_ledger(run, path):
    """The full daily ledger for one path: read from a saved run that stored it, else re-run; kept for this result."""
    if path == run.representative_path:
        return run.result
    cache = st.session_state.setdefault("ledger_cache", {})
    if (id(run), path) not in cache:
        stored = getattr(run, "saved_ledgers", None)
        cache[(id(run), path)] = (stored.read(path) if stored is not None and path in stored
                                  else ledger_for_path(run.plan, run.market, run.portfolios, path))
    return cache[(id(run), path)]


def choices_for(run, d):
    """The picker's options: all paths (the default), the median path, the other groups, then every path from the
    worst ending wealth."""
    outcomes = d.outcomes.sort_values("Ending wealth")
    ranks = ending_percentiles(outcomes)
    choices, headings = {}, {}
    for name, members in d.groups.items():
        label = "all paths" if name == "All paths" else name if name in TIERS else f"the {name.lower()}"
        choice = f"Group: {label} · {plural(len(members), 'path')}"
        choices[choice] = members
        headings[choice] = name if name == "All paths" or name in TIERS else f"The {name.lower()} of paths"
        if name == "All paths":
            choices[f"Median ending wealth · path {run.representative_path}"] = run.representative_path
    for path, tier in zip(outcomes["Path"].astype(int), outcomes["Outcome"]):
        choices[f"Path {path} · {ordinal(ranks[path])} percentile · {tier.lower()}"] = path
    return choices, headings, ranks


def page(run):
    run = header(run, "Paths", "One market path's daily ledger in full, or a group of paths summarised.")
    d = derived(run)
    choices, headings, ranks = choices_for(run, d)
    picked = st.selectbox("Path or group to inspect", list(choices),
                          key=sticky_choice(result_key(run, "ledger_path"), list(choices)),
                          help="The default is all paths, summarised. Path "
                               f"{run.representative_path} comes next: its ending wealth is closest to the median, "
                               "though a median ending does not make every year median. Groups summarise several paths: "
                               "the outcome groups are the headline tiles on the Outcomes page, and the others rank "
                               "paths by ending wealth, so the worst 5% is what bad outcomes typically look like, not "
                               "one unlucky path. Single paths follow, from the worst ending wealth to the best.")
    if isinstance(choices[picked], list):
        group_view(run, d, choices[picked], headings[picked])
    else:
        path_view(run, d, choices[picked], ranks)


@st.fragment
def boxes(run, d, outcomes, household, single=False):
    """The figures at the top of a view. ``household`` draws everyone's together; a couple can pick one person's own instead,
    worked out from the paths in ``outcomes`` (``people.own_boxes``)."""
    if not d.couple:
        household()
        return
    names = {"couple": "Couple", **dict(zip(PEOPLE, people_names(run.plan)))}
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown("**Figures for**", width="content")
        who = st.segmented_control("Figures for", list(names), format_func=names.get, required=True,
                                   label_visibility="collapsed", key=sticky_choice("boxes_owner", list(names)))
    if who == "couple":
        household()
        return
    figures = own_boxes(run.plan, outcomes, who, d.end, single)
    for row in (figures[:4], figures[4:]):
        for box, (label, value, text) in zip(st.columns(4), row):
            box.metric(label, value, help=text)
    st.caption(f"{whose(names[who])} own super, investments, Age Pension and tax. Spending, shortfalls, shared cash, joint "
               "investments, loans and property belong to the two of you together: pick *Couple* to see those.")


def group_boxes(d, group):
    """The household's figures across a group of paths."""
    a, b, c, e = st.columns(4)
    spendable = "Spendable wealth at retirement" if "Spendable wealth at retirement" in group else "Wealth at retirement"
    a.metric("Spendable wealth at retirement (median)", compact(float(group[spendable].median())),
             help=f"Cash, investments and super on {retirement_words(d)}, less any home loan; it excludes an investment "
                  f"property's equity. Median total wealth: {compact(float(group['Wealth at retirement'].median()))}.")
    # The same eight tiles in the same places as a single path's (``path_boxes``), as medians across the group, then
    # the three shares that only a group has.
    median = lambda column: float(group[column].median()) if column in group else np.nan
    if d.couple:
        b.metric("Wealth when the first of you retires (median)", compact(median("Wealth at first retirement")),
                 help="Total wealth on the first retirement date; the median across the group.")
    else:
        b.metric("Wealth when super becomes accessible (median)", compact(median("Wealth when super accessible")),
                 help="Total wealth on the first day super can be withdrawn (preservation age and retirement), when that "
                      "is after the start; the median across the group.")
    c.metric("Ending wealth (median)", compact(float(group["Ending wealth"].median())))
    e.metric("Average spending per retired year", compact(float(group["Average retired-year spending"].median())),
             help="Each path's spending paid, averaged over its full retired financial years; the group's median path.")
    a, b, c, e = st.columns(4)
    a.metric("Age Pension: paths · median", affected(group["Age Pension received"]),
             help="Share of the group's paths paid any Age Pension, then the median total received among them.")
    b.metric("Shortfall: paths · median", affected(group["Spending shortfall"]),
             help="Share of the group's paths with any unpaid spending, then the median total shortfall among them.")
    taxes = [column for column in ("Personal tax assessed", "Fund tax", "Division 296 tax") if column in group]
    c.metric("Tax (personal, fund, Division 296)", compact(float(group[taxes].sum(axis=1).median())) if taxes else "–",
             help="Each path's personal tax assessed, super fund tax and Division 296 tax over the horizon; the median "
                  "of those path totals.")
    e.metric("Largest fall in wealth (median)", share(median("Largest fall in wealth")),
             help="Each path's deepest fall of wealth below its previous high, measured before subtracting any loans; "
                  "the median across the group.")
    a, b, c, e = st.columns(4)
    a.metric("Ran out", share(float((group["Status"] == "depleted").mean())),
             help="Share of the group's paths with any unpaid spending or tax.")
    b.metric("Reached the full Age Pension", share(float((group["Full Age Pension years"] > 0).mean())),
             help="Share of the group's paths with at least one year paid the full rate.")
    c.metric("Withdrawal rate (median)", share(float(group["Median withdrawal rate"].median())),
             help="The median, across the group, of each path's median withdrawal rate over its retired years.")


def group_view(run, d, members, label):
    """A group of paths summarised by medians (tiles, balances, table) and by averages for the stacked flows, which
    must add up (ADR 0040)."""
    group = d.outcomes.loc[d.outcomes["Path"].isin(members)]
    st.subheader(f"{label} ({plural(len(members), 'path')})")
    if len(members) < 5:
        st.caption(f"Only {plural(len(members), 'path')} in this group, so its figures rest on very few market sequences. "
                   "Raise *Daily retirement-ledger paths* (Plan, Assumptions) for a steadier picture.")
    boxes(run, d, group, lambda: group_boxes(d, group))
    tabs = kept_tabs(result_key(run, "group_tabs"), ["Markets, wealth and money", "Year by year"])
    if tabs[0].open:
        with tabs[0]:
            group_story(run, d, members, label)
    if tabs[1].open:
        with tabs[1]:
            raw = run.retirement_annual.loc[run.retirement_annual["Path"].isin(members)]
            table = raw.groupby("FY ending")[[c for c in ("Wealth at 1 July", "Spending paid", "Tax paid", "Age Pension",
                                                          "Pension payments", "Withdrawal rate") if c in raw]].median().reset_index()
            short = raw.groupby("FY ending")["Shortfall"].agg(lambda x: 100 * float((x > 0).mean()))
            table.insert(3, "Paths with a shortfall", table["FY ending"].map(short).to_numpy())
            pensioners = raw.groupby("FY ending")["Age Pension"].agg(lambda x: 100 * float((x > 0).mean()))
            table.insert(4, "Paths on Age Pension", table["FY ending"].map(pensioners).to_numpy())
            table.insert(0, "Year", table["FY ending"].map(charts.period))
            ages = add_ages(table, d, table["FY ending"])
            if "Withdrawal rate" in table:
                table["Withdrawal rate"] *= 100
            shares = ("Withdrawal rate", "Paths with a shortfall", "Paths on Age Pension")
            st.dataframe(table.drop(columns="FY ending"), width="stretch", hide_index=True, height=fit(table, 22),
                         column_config={"Year": st.column_config.TextColumn("Year (1 July – 30 June)", pinned=True),
                                        **{c: st.column_config.NumberColumn(format="%d") for c in ages},
                                        **{c: percent_column(c) for c in shares},
                                        **{c: money_column(c) for c in table.columns
                                           if c not in ("Year", *ages, "FY ending", *shares)}})
            st.caption("Medians across the group's paths for each year, today's dollars, each column taken on its own. "
                       "The two share columns count the group's paths with unpaid spending, and paid any Age Pension, "
                       "that year.")


def retirement_words(d):
    """The retirement date in words: a couple's household retires when the second of them does."""
    return "the day the second of you retires" if d.couple else "the retirement date"


def add_ages(table, d, years, position=1):
    """Insert a column for each person's age at 30 June of ``years``; returns the columns' names."""
    names = [f"{name}: age at 30 June" for name in people_names(d.run.plan)] if d.couple else ["Age at 30 June"]
    for i, (name, born) in enumerate(zip(names, d.births)):
        table.insert(position + i, name, [age_on(born, date(int(year), 6, 30)) for year in years])
    return names


def wealth_view(d):
    """How the wealth panel is stacked: a couple's by account, by person or both (``charts.WEALTH_VIEWS``)."""
    if not d.couple:
        return charts.BY_ACCOUNT
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown("**Wealth**", width="content")
        return st.segmented_control("Wealth", charts.WEALTH_VIEWS, required=True, label_visibility="collapsed",
                                    key=sticky_choice("wealth_view", charts.WEALTH_VIEWS))


def story_colours(run, stats):
    """Each market series' kind and colour: the portfolios navy, blue and purple, each ticker its Markets-page colour."""
    kinds = dict(zip(stats["Series"], stats["Kind"]))
    tickers = charts.ticker_colours(run.plan["assets"])
    portfolio_colours = portfolio_palette([name for name, kind in kinds.items() if kind == PORTFOLIO])
    return kinds, {name: portfolio_colours[name] if kind == PORTFOLIO else tickers[name] for name, kind in kinds.items()}


@st.fragment
def group_story(run, d, members, label):
    """Markets, balances and money in and out for a group of paths, stacked on one date axis.

    Medians for the markets and the balances, averages for the flows, which must add up (ADR 0040).
    """
    cpi = run.plan["assumptions"]["cpi_annual"]
    cache = st.session_state.setdefault("group_markets_cache", {})
    if (id(run), label) not in cache:
        if len(cache) > 12:
            cache.clear()
        with st.spinner(f"Compounding the markets of {plural(len(members), 'path')} day by day..."):
            cache[(id(run), label)] = group_markets(run.plan, run.market, run.portfolios, members)
    growth, stats = cache[(id(run), label)]
    series = run.path_series.loc[run.path_series["Path"].isin(members)] if run.path_series is not None else None
    annual = d.annual.loc[d.annual["Path"].isin(members)]
    flows = [c for c in annual.columns if c.startswith("Flow: ")]
    if series is None or series.empty or not flows:
        st.caption("This run has no month-end balances or yearly flows to draw.")
        return
    series = series.assign(Accumulation=series["Super and pension"] - series["Pension account"])
    if OFFSET in series:  # drawn as an account of its own
        series = series.assign(**{"Outside super": series["Outside super"] - series[OFFSET]})
    # Runs saved before the home loan or the investment property have no such series.
    optional = {"Mortgage owed": "mortgage", OFFSET: "offset_account", "Investment property": "property_value",
                "Investment loan owed": "property_loan", "Home you moved into": "home_in_wealth"}
    present = [name for name in optional if name in series]
    middle = series.groupby("Date")[["Outside super", "Accumulation", "Pension account", *present]].median()
    balances = pd.DataFrame({"cash": 0.0, "outside_investments": middle["Outside super"],
                             "accumulation": middle["Accumulation"], "pension": middle["Pension account"],
                             **{column: middle[name] if name in present else 0.0 for name, column in optional.items()}},
                            index=pd.DatetimeIndex(middle.index, name="Date"))
    if d.couple:
        # The same accounts by whose they are. Cash is separate here; the stack by account counts it with the outside
        # investments, as for one person.
        by_owner = [name for name in series if name == "Cash" or name.rpartition(": ")[2] in owner_names(run.plan)]
        parts = series.groupby("Date")[by_owner].median()
        balances = balances.assign(outside_investments=parts[[own("Outside investments", who) for who in owner_names(run.plan)]].sum(axis=1),
                                   cash=parts["Cash"], outside_investments_joint=parts[own("Outside investments", "joint")],
                                   **{f"outside_investments_{who}": parts[own("Outside investments", who)] for who in PEOPLE},
                                   **{f"pension_{who}": parts[own("Pension account", who)] for who in PEOPLE},
                                   **{f"accumulation_{who}": parts[own("Super", who)] - parts[own("Pension account", who)]
                                      for who in PEOPLE})
        # Those add up to each person's median super, for the view by person. Shown apart, super has its own median.
        super_alone = {f"accumulation_{who}": (series[own("Super", who)] - series[own("Pension account", who)])
                       .groupby(series["Date"]).median() for who in PEOPLE}
    balances["total"] = (balances[["cash", "offset_account", "outside_investments", "accumulation", "pension",
                                   "property_value", "home_in_wealth"]].sum(axis=1)
                         - balances["mortgage"] - balances["property_loan"])
    transfers = {label: column for label, column in charts.ADDITION_COLUMNS.items() if column in annual}
    yearly = annual.groupby("FY ending")[[*flows, "Net change in wealth", *transfers.values()]].mean().reset_index()
    household = yearly.melt("FY ending", value_vars=flows, var_name="Flow", value_name="AUD")
    household["Flow"] = household["Flow"].str.replace("Flow: ", "", regex=False).map(d.named)
    household["Net change"] = household["FY ending"].map(yearly.set_index("FY ending")["Net change in wealth"])
    additions = charts.additions_frame({label: yearly[["FY ending", column]].rename(columns={column: "AUD"})
                                        for label, column in transfers.items()})
    kinds, colours = story_colours(run, stats)
    _, items = charts.flow_items(household, additions)
    with card("groupstory"):
        chart_title("Markets, wealth and money across the group",
                    "The same three views as a single path, summarised over the group's paths: median markets, median "
                    "balances and average flows.")
        market_table(stats, "Median across the group")
        view = wealth_view(d)
        if view == charts.BY_BOTH:
            balances = balances.assign(**super_alone)
        slot, states = story_controls(list(growth.columns), items)
        with slot:
            story_chart((id(run), "group", label, view), states, lambda: charts.path_story(
                real_growth(growth, cpi), kinds, colours, balances, household, additions, d.marks, states, group=True,
                view=view))
        explain(combined_note(run, stats) +
                "**Markets (top).** For each portfolio and ticker, the median across the group's paths of what $1 "
                "invested on the first day is worth at each month end, in today's dollars, on a log scale. The table "
                "gives the median of each path's own growth per year, volatility and worst drawdown. Each line's "
                "median is taken on its own, so the lines need not come from one path: a group of bad outcomes "
                "shows what markets typically did on those paths.\n\n"
                "**Wealth (middle).** The median month-end balance of each account across the group's paths; outside "
                "investments include cash. Each account's median is taken on its own, so the stacked total need not "
                "equal any one path's wealth. Medians are used because one extreme path can pull an average a long "
                "way, especially in the open-ended best and worst groups." + move_note(run.plan) + "\n\n"
                "**Money in and out (bottom).** Each bar is the **average** of that flow across the group's paths in "
                "that financial year, unlike the medians above: averages add up, so the bars sum to the average net "
                "change in wealth (black line). Tax adds income, contributions, fund and Division 296 tax."
                + offset_note(run.plan))


def story_controls(series, items):
    """The stacked chart's place on the page and its legend states, with each panel's buttons beside that panel.

    The markets buttons sit above the chart, at its top panel, and the money in and out buttons below it, at its
    bottom panel. The chart is drawn into the returned container after the buttons below it have been read.
    """
    states = {"markets": legend_controls("path_markets", series, "Markets")}
    st.caption("Click a legend item to hide or show it; the axis refits. Drag any panel sideways to pan all three, "
               "Shift+scroll to zoom, double-click to reset.")
    # Streamlit gives each stacked panel the container's full width and the y axis is drawn outside that, so this
    # container is narrower by the axis's width (see the pathstorychart rule in theme.py).
    slot = st.container(key="pathstorychart")
    states["flows"] = legend_controls("path_flows", items, "Money in and out (the bars and lines above)")
    return slot, states


def story_chart(view, states, build):
    """Draw the stacked chart, keeping its specification for this view and legend state.

    Building the chart is the slow step. A rerun that changes neither the view nor the legend buttons (another tab,
    coming back to the page) sends the kept specification, and the browser leaves an identical chart as it is, zoom
    and legend clicks included.
    """
    cache = st.session_state.setdefault("story_cache", {})
    kept = (*view, *[(name, tuple(state["hidden"]), state["count"]) for name, state in states.items()])
    if kept not in cache:
        if len(cache) >= 6:
            cache.clear()
        cache[kept] = drawable(*build())
    draw_specification(cache[kept])


def combined_note(run, stats):
    """How the combined portfolio is made up, when the view has one."""
    shares = run.portfolios.combined_shares
    if COMBINED_PORTFOLIO not in set(stats["Series"]) or not shares:
        return ""
    split = listed([f"{share:.1%} {title[0].lower()}{title[1:]}" for title, share in shares.items()])  # names as entered
    return (f"**Combined portfolio.** Your outside and super portfolios held side by side: $1 split {split} on the "
            "first day, the plan's opening invested balances, with each part then growing as its own portfolio and "
            "no money moved between them. It is what your investments as a whole earned before any contributions, "
            "spending or tax.\n\n")


def legend_controls(name, names, label=None):
    """Show all / Show none buttons for a chart whose legend hides and shows its items.

    Legend clicks are handled inside the chart, so they need no rerun. The buttons rebuild the chart with every
    item shown or hidden; the counter changes the chart spec each time so a repeated press still resets it.
    ``label`` names the legend when one chart has several, in place of the hint.
    """
    state = st.session_state.get(f"{name}_legend", {"hidden": [], "count": 0})
    with st.container(horizontal=True, vertical_alignment="center"):
        if label:
            st.markdown(f"**{label}**", width="content")
        if st.button("Show all", key=f"{name}_all", type="tertiary", icon=":material/visibility:"):
            state = {"hidden": [], "count": state["count"] + 1}
        if st.button("Show none", key=f"{name}_none", type="tertiary", icon=":material/visibility_off:"):
            state = {"hidden": list(names), "count": state["count"] + 1}
        if not label:
            st.caption("Click a legend item to hide or show it; the axis refits.")
    st.session_state[f"{name}_legend"] = state
    return state


def path_flow_frames(run, result, daily):
    """One path's yearly household flows (taxes folded), account transfers and additions to outside investments,
    kept for this result."""
    cache = st.session_state.setdefault("flows_cache", {})
    if (id(run), id(result)) not in cache:
        if len(cache) > 24:
            cache.clear()
        cache[(id(run), id(result))] = (result, flow_frames(run, result, daily))  # the result is held so its id stays its own
    return cache[(id(run), id(result))][1]


def move_note(plan):
    """What a move into the investment property changes in the wealth chart, for a plan with one."""
    day = move_in_day(plan)
    return "" if day is None else (
        f" You move into your investment property on {day:%d %B %Y}. From then on its value is shown as *Home you moved into* and "
        "its loan as *Mortgage owed*: the same home and the same loan.")


def offset_note(plan):
    """What the money chart's line for offset accounts shows, for a plan with any."""
    accounts = len(offset_loans(plan))
    return "" if not accounts else " The gold dashed line is what was put into the **offset " + (
        "accounts**, less what bills took out of them." if accounts > 1 else "account**, less what bills took out of it.")


def flow_frames(run, result, daily):
    start, cpi = daily.index[0], run.plan["assumptions"]["cpi_annual"]
    household = fold_taxes(household_flows(daily, inflation=True))
    household["Flow"] = household["Flow"].map(derived(run).named)
    moves = account_flows(daily, real_events(result.events, start, cpi))
    invested = moves.loc[moves["Flow"] == "Savings invested"] if not moves.empty else moves
    kept = moves.loc[moves["Account"].isin(OFFSET_ACCOUNTS.values())] if not moves.empty else moves

    def yearly(part):
        sums = part.groupby("FY ending")["AUD"].sum() if not part.empty else pd.Series(dtype=float, name="AUD")
        years = sorted(household["FY ending"].unique())
        return sums.reindex(years, fill_value=0.0).rename_axis("FY ending").reset_index(name="AUD")

    return household, moves, charts.additions_frame({charts.ADDED_LABEL: yearly(invested), charts.OFFSET_LABEL: yearly(kept)})


def selected_markets(run, path):
    """One path's growth of $1 by series and its statistics, kept for this result."""
    cache = st.session_state.setdefault("markets_cache", {})
    if (id(run), path) not in cache:
        if len(cache) > 24:
            cache.clear()
        cache[(id(run), path)] = path_markets(run.plan, run.market, run.portfolios, path)
    return cache[(id(run), path)]


def market_table(stats, heading="On this path"):
    """Each series' growth and risk, portfolios first."""
    table = stats.drop(columns="Kind").copy()
    weights = [c for c in table.columns if c.endswith(" weight")]
    if (stats["Kind"] == PORTFOLIO).sum() == 1:  # one portfolio in both places: one weight column
        table = table.drop(columns=weights[1:]).rename(columns={weights[0]: "Weight"})
        weights = ["Weight"]
    shares = ["CAGR", "CAGR after inflation", "Volatility", "Worst drawdown"]
    table[shares] *= 100
    for column in weights:  # text, so a portfolio's row is blank rather than "None"
        table[column] = table[column].map(lambda w: "" if pd.isna(w) else f"{w:.0%}")
    # Eight rows before it scrolls, or room for every portfolio when a couple holds several.
    st.dataframe(table, width="stretch", hide_index=True, height=fit(table, max(8, 5 + (stats["Kind"] == PORTFOLIO).sum())),
                 column_config={"Series": st.column_config.TextColumn(  # wide enough for "Outside super · Alex and Sam"
                                    heading, pinned=True, width=24 + 7 * max(map(len, [heading, *table["Series"]]))),
                                "CAGR": st.column_config.NumberColumn(
                                    "Growth per year (CAGR)", format="%.1f%%",
                                    help="Compound annual growth of $1 over the whole path, before inflation."),
                                "CAGR after inflation": st.column_config.NumberColumn(
                                    "CAGR after inflation", format="%.1f%%",
                                    help="The same growth after the plan's inflation assumption: growth in buying power."),
                                "Volatility": st.column_config.NumberColumn(
                                    "Volatility (st. dev.)", format="%.1f%%",
                                    help="Standard deviation of the path's daily returns, scaled to a year (times the "
                                         "square root of 252)."),
                                "Worst drawdown": st.column_config.NumberColumn(
                                    format="%.1f%%", help="The deepest fall below a previous high on this path."),
                                "Growth of $1 after inflation": st.column_config.NumberColumn(
                                    "$1 grew to (today's dollars)", format="dollar",
                                    help="What $1 invested on the first day is worth on the last, in today's dollars."),
                                **{w: st.column_config.TextColumn(alignment="right") for w in weights}})


@st.fragment
def path_story(run, d, path, result, daily):
    """Markets, balances and money in and out for one path, stacked on one date axis."""
    cpi = run.plan["assumptions"]["cpi_annual"]
    growth, stats = selected_markets(run, path)
    household, _, additions = path_flow_frames(run, result, daily)
    kinds, colours = story_colours(run, stats)
    _, items = charts.flow_items(household, additions)
    with card("pathstory"):
        chart_title("Markets, wealth and money on this path",
                    "Three views of the same years on one date axis: what markets did, what your accounts held, and "
                    "the money that came in and went out.")
        market_table(stats)
        view = wealth_view(d)
        slot, states = story_controls(list(growth.columns), items)
        with slot:
            story_chart((id(run), path, view), states, lambda: charts.path_story(
                real_growth(growth, cpi), kinds, colours, daily, household, additions, path_marks(run, d, result),
                states, view=view))
        explain(combined_note(run, stats) +
                "**Markets (top).** Each line is $1 invested on the first day, in today's dollars, on a log scale: a "
                "steady slope is steady growth, and a crash is the same drop wherever it happens. The thick line is "
                "your portfolio at its entered weights; the thin lines are its tickers. The table above gives each "
                "line's growth per year, volatility and worst drawdown on this path, all worked out from the path's "
                "daily returns. Leveraged tickers swing far more than the portfolio: hide them in the legend to look "
                "closer.\n\n"
                "**Wealth (middle).** Month-end balances by account, stacked. Outside money funds spending until super "
                "becomes accessible, then super moves into the pension. Wealth follows the market line above, less what "
                "you spend and pay in tax."
                + (" *By person* stacks the same money by whose it is: each of your investments and super together, joint "
                   "investments and the shared cash. *By person and account* shows every one of those apart: darker shades are "
                   f"{called_whose(people_names(run.plan)[0])}, lighter ones {called_whose(people_names(run.plan)[1])}."
                   if d.couple else "") + move_note(run.plan) + "\n\n"
                "**Money in and out (bottom).** One bar per financial year (1 July to 30 June). Above zero: take-home "
                "salary, super contributions, the Age Pension and investment returns in good years. Below zero: "
                "spending, tax (income tax, the 15% contributions tax, super fund tax and Division 296 tax together), "
                "investment losses in bad years and inflation (the buying power wealth lost that year). The black line "
                "is the net change in total wealth, which equals the sum of the bars. The dashed line is what was "
                "**added to outside investments**: it moves money from cash into the portfolio, so it is a line "
                "rather than a bar."
                + offset_note(run.plan) + "\n\n"
                "The hairline marks the same month in all three panels, so a market fall can be read straight down "
                "to its effect on wealth and on that year's investment returns.")


@st.fragment
def path_moves(run, d, path, result, daily, marks):
    household, moves, _ = path_flow_frames(run, result, daily)
    x = alt.X("FY ending:Q", axis=charts.fy_axis(household), scale=charts.fy_scale(household))
    if moves.empty:
        st.caption("No money moved between accounts on this path.")
        return
    with card("pathmoves"):
        chart_title("Money moving into and out of each account", "Transfers only, excluding investment growth.")
        whose, title = "", ""
        if d.couple:
            names = {name: who for who, name in owner_names(run.plan).items()
                     if moves["Account"].str.endswith(f": {who}").any()}
            title = st.segmented_control("Whose accounts", list(names), required=True, label_visibility="collapsed",
                                         key=sticky_choice(result_key(run, "moves_owner"), list(names)))
            whose = names[title]
        for account in ("Outside investments", "Super (accumulation)", "Account-based pension", *OFFSET_ACCOUNTS.values()):
            shared = account in OFFSET_ACCOUNTS.values()  # a couple's together, whoever is picked above
            part = moves.loc[moves["Account"] == (own(account, whose) if whose and not shared else account)].copy()
            if part.empty:
                if whose != "joint" and not shared:
                    st.caption(f"{account}: no transfers on this path.")
                continue
            part = charts.with_period(part)
            flows = sorted(part["Flow"].unique())
            name = "path_moves_" + slug(account).split("-")[0] + (f"_{whose}" if whose else "")
            # With an account on each loan, "Offset account" alone would not say which.
            title = "Home loan's offset account" if account == OFFSET and len(offset_loans(run.plan)) > 1 else account
            st.markdown(f"**{title}**" + (" (shared)" if shared and whose else ""))
            state = legend_controls(name, flows)
            # A fixed colour domain keeps hidden flows in the legend so they can be shown again.

            def bars(part=part, flows=flows, state=state, name=name):
                chart, _ = charts.hideable(alt.Chart(part).mark_bar(size=12, stroke="#ffffff", strokeWidth=0.6).encode(
                    x=x, y=alt.Y("sum(AUD):Q", title="Today's dollars", axis=charts.money_axis()),
                    color=alt.Color("Flow:N", scale=alt.Scale(domain=flows, range=list(BOLD_SERIES[:len(flows)])),
                                    legend=alt.Legend(symbolType="square")),
                    tooltip=[*charts.year_tooltip(), "Flow:N", alt.Tooltip("AUD:Q", format="$,.0f")]),
                    "Flow", flows, state, name)
                return charts.with_milestones(alt.layer(chart, charts.zero_rule()).properties(height=SHORT), marks,
                                              "Position:Q")

            draw_once((name, id(run), path, tuple(state["hidden"]), state["count"]), bars)
        explain("Outside investments receive your leftover pay and are sold to pay spending and tax; super receives "
                "contributions (after the 15% tax), pays fund tax and moves into the pension; the pension pays you at "
                "least the yearly minimum."
                + (" An offset account on a loan receives spare cash and pays bills when cash runs out; what a shrinking loan no "
                   "longer needs is taken out to invest." if has_offset(run.plan) else ""))


def yearly_table(run, d, result, start):
    cpi = run.plan["assumptions"]["cpi_annual"]
    rows, records, born = [], result.annual, d.born
    if d.couple:
        names = people_names(run.plan)
        name = st.segmented_control("Whose tax and super", names, required=True, label_visibility="collapsed",
                                    key=sticky_choice(result_key(run, "yearly_person"), names))
        st.caption(f"Tax, contributions and super are {called_whose(name)} own; "
                   "spending and shortfall are the household's.")
        if names.index(name):
            # The household's columns are kept with the first person's records.
            records = [{**theirs, **{key: mine[key] for key in ("spending_paid", "shortfall")}}
                       for mine, theirs in zip(result.annual, result.partner_annual)]
        born = d.births[names.index(name)]
    for x in records:
        end_year = int(x["financial_year"][:4]) + 1
        flow = year_deflator(end_year, start, cpi)  # this year's amounts in today's dollars
        balance = (1 + cpi) ** ((pd.Timestamp(date(end_year, 6, 30)) - start).days / 365.25)
        rows.append({"Year": charts.period(end_year), "Age at 30 June": age_on(born, date(end_year, 6, 30)),
                     "Spending paid": x["spending_paid"] / flow, "Shortfall": x["shortfall"] / flow,
                     "Age Pension": x.get("age_pension", 0.0) / flow,
                     "Taxable income": x["assessment"].taxable_income / flow,
                     "Net tax": (x["assessment"].net_tax + x["assessment"].division_293_tax) / flow,
                     "Net capital gain": x["assessment"].net_capital_gain / flow,
                     "SAPTO": x["assessment"].sapto / flow,
                     "Division 296 tax": x.get("division_296_tax", 0.0) / flow,
                     "Concessional contributions": x["concessional_contributions"] / flow,
                     "Cap available": x["concessional_cap_available"] / flow,
                     "Pension minimum": (x["pension_minimum"] or 0.0) / flow, "Pension paid": (x["pension_paid"] or 0.0) / flow,
                     "Transfer balance": (x["transfer_balance"] or 0.0) / balance,
                     "Super at 30 June": x["total_super_balance_30_june"] / balance})
    frame = pd.DataFrame(rows)
    st.dataframe(frame, width="stretch", hide_index=True, height=fit(frame, 22),
                 column_config={"Year": st.column_config.TextColumn("Year (1 July – 30 June)", pinned=True),
                                "Age at 30 June": st.column_config.NumberColumn(format="%d"),
                                **{c: money_column(c) for c in frame.columns if c not in ("Year", "Age at 30 June")}})
    st.caption("Amounts in today's dollars; each row is a financial year. Taxable income includes realised capital gains "
               "after the discount; the pension columns show the legislated minimum and what was actually paid; the "
               "transfer balance counts amounts moved into the tax-free pension against the cap; the cap available "
               "includes carried-forward unused concessional cap when your balance allows it.")
    outstanding = result.outstanding
    if outstanding["tax_liabilities"] or outstanding["unassessed_year"] or outstanding["unpaid_tax"]:
        st.caption(f"At the horizon: tax not yet due {[l['financial_year'] for l in outstanding['tax_liabilities']]}; "
                   f"unpaid tax {[u['financial_year'] for u in outstanding['unpaid_tax']]}; partial year not yet assessed "
                   f"{(outstanding['unassessed_year'] or {}).get('financial_year')}.")


def path_boxes(d, result, daily, outcome, rank, cpi):
    """The household's figures on one path."""
    start = daily.index[0]
    a, b, c, e = st.columns(4)
    a.metric("Spendable wealth at retirement", compact(outcome.get("Spendable wealth at retirement",
                                                                   outcome["Wealth at retirement"])),
             help=f"Cash, investments and super on {retirement_words(d)}, less any home loan; it excludes an investment "
                  f"property's equity. Total wealth: {compact(outcome['Wealth at retirement'])}.")
    if d.couple:
        b.metric("Wealth when the first of you retires", compact(outcome["Wealth at first retirement"]),
                 help="Total wealth on the first retirement date.")
    else:
        b.metric("Wealth when super becomes accessible", compact(outcome.get("Wealth when super accessible", np.nan)),
                 help="Total wealth on the first day super can be withdrawn (preservation age and retirement), when that "
                      "is after the start.")
    c.metric(f"Wealth at {daily.index[-1].date():%B %Y}", compact(daily["total"].iloc[-1]),
             help=f"The {ordinal(rank)} percentile of ending wealth among calculated paths.")
    e.metric("Average spending per retired year", compact(outcome["Average retired-year spending"]),
             help="Spending paid, averaged over this path's full retired financial years. Its lowest retired year paid "
                  f"{compact(outcome['Lowest retired-year spending'])}.")
    a, b, c, e = st.columns(4)
    a.metric("Age Pension received", compact(daily["age_pension"].sum()) if "age_pension" in daily else "–",
             help=(f"First paid {outcome['Age Pension first paid']}; {outcome['Age Pension years']} financial years with a "
                   f"payment, {outcome['Full Age Pension years']} of them at the full rate."
                   if outcome["Age Pension first paid"] else "This path never received the Age Pension."))
    b.metric("Spending shortfall", compact(daily["shortfall"].sum()),
             help=f"First ran short {outcome['First shortfall']}." if outcome["First shortfall"] else "Every dollar of spending was paid.")
    c.metric("Tax (personal, fund, Division 296)",
             compact(sum((x["assessment"].net_tax + x["assessment"].division_293_tax)
                         / year_deflator(int(x["financial_year"][:4]) + 1, start, cpi)
                         for x in (*result.annual, *(result.partner_annual or ())))
                     + daily["fund_tax"].sum() + daily["division_296"].sum()))
    e.metric("Largest fall in wealth", share(largest_fall(daily)),
             help="Deepest fall of wealth below its previous high on this path, measured before subtracting any loans "
                  "so that a home loan cannot distort it. Unlike a portfolio drawdown it includes spending, so it keeps "
                  "falling in retirement even in flat markets.")


def path_view(run, d, path, ranks):
    with st.spinner(f"Running the daily ledger for path {path}..."):
        result = selected_ledger(run, path)
    cpi = run.plan["assumptions"]["cpi_annual"]
    daily = real_daily(result.daily, cpi)
    start = daily.index[0]
    outcome = d.outcomes.set_index("Path").loc[path]
    st.subheader(f"Path {path} · {outcome['Outcome'].lower()}")
    boxes(run, d, d.outcomes.loc[d.outcomes["Path"] == path],
          lambda: path_boxes(d, result, daily, outcome, ranks[path], cpi), single=True)
    tabs = kept_tabs(result_key(run, "path_tabs"), ["Markets, wealth and money", "Transfers between accounts",
                                                    "Year by year", "Event log"])
    if tabs[0].open:
        with tabs[0]:
            path_story(run, d, path, result, daily)
    if tabs[1].open:
        with tabs[1]:
            path_moves(run, d, path, result, daily, path_marks(run, d, result))
    if tabs[2].open:
        with tabs[2]:
            yearly_table(run, d, result, start)
    if tabs[3].open:
        with tabs[3]:
            event_log(run, result, path)


@st.fragment
def event_log(run, result, path):
    events = result.events
    kinds = sorted(events["event"].unique())
    default = [k for k in kinds if k not in ("buy", "distribution")]
    widget = sticky(result_key(run, "event_types"), default)
    st.session_state[widget] = [k for k in st.session_state[widget] if k in kinds]
    chosen = st.multiselect("Event types", kinds, key=widget)
    shown = events.loc[events["event"].isin(chosen)]
    if "owner" in shown:  # a couple's: whose money each event is about
        names = {**owner_names(run.plan), "household": "Household"}
        shown = shown.assign(owner=shown["owner"].map(names))
    st.dataframe(shown, width="stretch", hide_index=True, height=460, column_config={"amount": money_column("amount")})
    st.caption("Nominal dollars, as the ledger records them.")
    name = (slug(run.plan["plan"]["name"]) + (f"-{slug(run.portfolio)}" if len(run.variants or {}) > 1 else "")
            + (f"-{run.rule}" if len(run.strategies or {}) > 1 else ""))
    with st.container(horizontal=True):
        # Keyed per strategy: identical unkeyed buttons would clash.
        st.download_button("Daily ledger (CSV, nominal)", result.daily.to_csv(), f"{name}-path{path}-daily.csv", "text/csv",
                           key=key(result_key(run, "download_daily")), icon=":material/download:")
        st.download_button("Events (CSV, nominal)", result.events.to_csv(index=False), f"{name}-path{path}-events.csv",
                           "text/csv", key=key(result_key(run, "download_events")), icon=":material/download:")
