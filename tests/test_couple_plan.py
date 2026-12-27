"""A couple's plan file, its results in stages and by person, and the app's pages for two people (ADRs 0070 and 0072)."""

from datetime import date
from pathlib import Path
import tempfile

import numpy as np
import pandas as pd
import pytest

from financial_simulations.data.plan_markets import load_plan_markets
from financial_simulations.retirement.analysis import mixes
from financial_simulations.retirement.couples import (first_to_retire, life_events, named, own, stage_summary)
from financial_simulations.retirement.flows import MOVE_IN, median_retirement, milestones
from financial_simulations.retirement.plan import (COUPLE_MINIMUM_INVESTMENT, PlanError, accounts, build_inputs, default_plan,
                                                   holders, is_couple, joint_used, latest_retirement, load_plan_text,
                                                   normalize_plan, people_names, plan_to_json, plan_to_toml, portfolio_plan,
                                                   wealth_targets, with_partner)
from financial_simulations.retirement.real import real_daily
from financial_simulations.retirement.run_plan import run_plan


APP = Path(__file__).resolve().parents[1] / "src" / "financial_simulations" / "ui" / "app.py"


def couple_plan(**market):
    """The example plan with a partner who retires seven and a half years later, and a joint portfolio."""
    plan = default_plan()
    with_partner(plan)
    plan["person"]["name"], plan["partner"]["person"]["name"] = "Alex", "Sam"
    plan["partner"]["outside"].update(investment_balance=120000.0, opening_cost_base=90000.0)
    plan["joint"].update(investment_balance=80000.0, opening_cost_base=75000.0, saving_share=0.25)
    plan["market"].update({"paths": 16, "retirement_paths": 3, **market})
    return normalize_plan(plan)


@pytest.fixture(scope="module")
def market(processed_fixture):
    return load_plan_markets(default_plan()["assets"], processed_fixture, currency="AUD")


# ------------------------------------------------------------------ the plan file


def test_a_couples_plan_round_trips_and_a_plan_for_one_person_stays_as_it_was():
    plan = couple_plan()
    plan["partner"]["super"].update(weights={"COMM": 1.0}, rebalance="none")
    plan["spending"].update(one_retired="amount", one_retired_annual=70000.0)
    plan = normalize_plan(plan)
    assert load_plan_text(plan_to_toml(plan), "plan.toml") == plan
    assert load_plan_text(plan_to_json(plan), "plan.json") == plan
    assert is_couple(plan) and people_names(plan) == ("Alex", "Sam") and len(holders(plan)) == 2
    # Going back to one person keeps the partner's details in the file, for later, and leaves them out of the plan.
    plan["partner"]["included"] = False
    alone = load_plan_text(plan_to_toml(plan), "plan.toml")
    assert not is_couple(alone) and holders(alone) == (alone,) and not joint_used(alone)
    assert alone["partner"]["person"]["name"] == "Sam" and alone["partner"]["super"]["weights"] == {"COMM": 1.0}
    with_partner(alone)
    assert normalize_plan(alone) == {**plan, "partner": {**plan["partner"], "included": True}}
    # A plan that never had a partner writes nothing about one, and an earlier version's file reads as one person's.
    single = default_plan()
    text = plan_to_toml(single)
    assert single["partner"] == single["joint"] == {}
    assert not any(word in text for word in ("partner", "[joint]", "one_retired", "owned_share", 'name = "You"'))
    older = load_plan_text(text.replace("schema_version = 5", "schema_version = 4"), "plan.toml")
    assert older == single


def test_problems_with_a_couples_plan_name_the_persons_own_field():
    plan = couple_plan()
    plan["partner"]["person"].update(name="alex", retire_at_wealth=2e6)
    plan["partner"]["employment"].update(annual_salary=0.0)
    plan["partner"]["outside"]["weights"] = {"COMM": 0.6}
    plan["partner"]["super"]["fees"] = 0.01
    plan["joint"]["saving_share"] = 1.5
    plan["plan"]["start_date"] = "2026-10-01"
    plan["year_to_date"]["entered"] = True
    with pytest.raises(PlanError) as error:
        normalize_plan(plan)
    problems = " | ".join(error.value.problems)
    for expected in ("partner.person.name: the two people need different names",
                     "partner.person.retire_at_wealth: a wealth target decides when someone stops work",
                     "partner.outside.weights: must sum to 1", "partner.super.fees: unknown field",
                     "joint.saving_share: must be between 0 and 1", "partner.year_to_date.entered: a start after 1 July"):
        assert expected in problems
    # Nothing is checked about a partner who is not included.
    plan["partner"]["included"] = False
    assert not is_couple(normalize_plan(plan))
    with pytest.raises(PlanError, match="a joint portfolio needs a partner"):
        normalize_plan({**default_plan(), "joint": {"investment_balance": 1.0}})


def test_build_inputs_gives_each_person_their_own_ledger_inputs(market):
    plan = couple_plan()
    plan["person"]["other_assets"] = 30000.0
    plan["partner"]["employment"]["salary_sacrifice_percent"] = 0.1
    plan["partner"]["super"].update(weights={"COMM": 1.0}, rebalance="none", total_super_balance_prior_30_june=250000.0)
    plan["spending"].update(one_retired="amount", one_retired_annual=70000.0)
    plan["investment_property"].update(value=600000.0, weekly_rent=500.0, owned_share=0.7)
    _, scenario, _, notes = build_inputs(plan, market=market)
    you, partner = scenario.person, scenario.partner
    assert (you.retirement_date, partner.person.retirement_date) == (date(2027, 9, 15), date(2035, 4, 20))
    assert latest_retirement(plan) == date(2035, 4, 20)
    assert (you.other_assets, partner.person.other_assets) == (30000, 0)  # the household's, counted once
    assert partner.employment.annual_salary == 95000 and partner.employment.salary_sacrifice_per_payday == pytest.approx(9500 / 26)
    assert partner.super_units == {"COMM": 280000} and partner.super_weights == {"COMM": 1.0} and not partner.super_rebalance
    assert partner.tsb_prior_30_june == 250000
    # Without its own mix a portfolio holds the first person's, rebalanced the same way.
    assert partner.outside_weights == scenario.outside_weights == scenario.joint.weights and partner.outside_rebalance
    assert sum(parcel.units for parcel in partner.outside_parcels) == pytest.approx(120000)
    assert sum(parcel.cost_base for parcel in scenario.joint.parcels) == pytest.approx(75000)
    assert scenario.joint.saving_share == 0.25 and scenario.one_retired_spending == 70000
    assert scenario.minimum_investment == COUPLE_MINIMUM_INVESTMENT and scenario.investment_property.owned_share == 0.7
    assert partner.pension.commence == date(2035, 4, 20)
    # One person's ledger inputs have none of this.
    single = build_inputs(default_plan(), market=market)[1]
    assert single.partner is None and single.joint is None and single.minimum_investment == 0
    # A target each: notes name the person, and the targets go to the ledger by member number.
    plan["person"].update(retire_at_wealth=2e6, earliest_retirement_age=54)
    plan["partner"]["person"].update(retire_at_wealth=2.5e6, retire_at_wealth_measure="spendable")
    targets = wealth_targets(normalize_plan(plan))
    assert targets[0].earliest == date(2026, 9, 15) and targets[1].measure == "spendable" and targets[1].earliest is None
    notes = " ".join(build_inputs(plan, market=market)[3])
    assert "Alex: retirement is the day after the household's total wealth" in notes and "Sam: retirement" in notes


def test_a_mix_is_shared_until_it_is_changed_and_a_compared_portfolio_replaces_everyones():
    plan = couple_plan()
    assert [(each["owner"], each["kind"]) for each in accounts(plan)] == [
        ("you", "outside"), ("partner", "outside"), ("joint", "outside"), ("you", "super"), ("partner", "super")]
    # Portfolios with the same mix are one line on the Markets page, with their money added together.
    held = mixes(plan)
    assert [(mix["title"], mix["balance"]) for mix in held] == [("Outside super", 650000.0), ("Inside super", 930000.0)]
    plan["partner"]["outside"].update(weights={"COMM": 1.0}, rebalance="none")
    plan["portfolios"] = [{"name": "Global", "outside": {"GLSTOCK": 1.0}, "super": {}}]
    plan = normalize_plan(plan)
    assert len(mixes(plan)) == 3 and sum(mix["balance"] for mix in mixes(plan)) == 1580000
    compared = {(each["owner"], each["kind"]): each["weights"] for each in accounts(portfolio_plan(plan, "Global"))}
    assert all(weights == {"GLSTOCK": 1.0} for (_, kind), weights in compared.items() if kind == "outside")
    assert compared["partner", "super"] == plan["super"]["weights"]
    # Without money in it, or savings going to it, there is no joint portfolio.
    plan["joint"].update(investment_balance=0.0, saving_share=0.0)
    assert not joint_used(plan) and len(accounts(plan)) == 4


# ------------------------------------------------------------------ results


@pytest.fixture(scope="module")
def couple_run(processed_fixture, market):
    """A couple's run in which wages and spending keep pace with prices, so every year's real amounts are known."""
    plan = couple_plan()
    plan["plan"]["years"] = 18
    plan["assumptions"].update(cpi_annual=0.03, wage_growth_annual=0.03)
    plan["spending"].update(annual=105000.0, one_retired="amount", one_retired_annual=90000.0, retirement="amount",
                            retirement_annual=80000.0)
    return run_plan(normalize_plan(plan), None, market=market, workers=1)


def test_the_stages_cover_each_path_with_the_amounts_entered(couple_run):
    stages, paths = couple_run.stages, couple_run.retirement_paths
    assert list(stages.loc[stages["Path"] == 0, "Stage"]) == ["Both working", "One retired", "Both retired"]
    for _, part in stages.groupby("Path"):
        begins, ends = pd.to_datetime(part["From"]).tolist(), pd.to_datetime(part["To"]).tolist()
        assert [str(day.date()) for day in begins] == ["2026-07-01", "2027-09-15", "2035-04-20"]
        assert all(begin - end == pd.Timedelta(days=1) for begin, end in zip(begins[1:], ends)) and str(ends[-1].date()) == "2044-06-30"
        # Pay and spending are a year's worth of paydays and months, in today's dollars.
        np.testing.assert_allclose(part[own("Pay a year", "you")], [160000 - 10400, 0, 0], atol=1e-6)
        np.testing.assert_allclose(part[own("Pay a year", "partner")], [95000, 95000, 0], atol=1e-6)
        np.testing.assert_allclose(part["Spending a year"], [105000, 90000, 80000], rtol=1e-9)
        np.testing.assert_allclose(part["Wealth at start"].iloc[1:], part["Wealth at end"].iloc[:-1], rtol=1e-9)
    summary = stage_summary(stages, paths)
    assert summary["Share of paths"].tolist() == [1, 1, 1] and summary["One start"].all()
    assert summary["First ran short"].sum() == pytest.approx((paths["Spending shortfall"] > 0).mean())
    assert first_to_retire(couple_run.plan, paths) == "you"


def test_each_persons_figures_add_up_to_the_households(couple_run):
    paths, annual = couple_run.retirement_paths, couple_run.retirement_annual
    both = lambda measure, *who: sum(paths[own(measure, each)] for each in who or ("you", "partner"))
    np.testing.assert_allclose(both("Super at end"), paths["Ending super and pension"], rtol=1e-9)
    assert (both("Outside investments at end", "you", "partner", "joint") < paths["Ending outside wealth"] + 1e-6).all()
    # At retirement: each person's own balances on the day they stop, and the joint portfolio on the day the second of them does.
    daily = real_daily(couple_run.result.daily, 0.03)
    path = paths.loc[paths["Path"] == couple_run.representative_path].iloc[0]
    for who, day in (("you", "2027-09-15"), ("partner", "2035-04-20"), ("joint", "2035-04-20")):
        held = daily.loc[day, f"outside_investments_{who}"]
        assert path[own("Outside investments at retirement", who)] == held > 0
    np.testing.assert_allclose(both("Age Pension received"), paths["Age Pension received"], rtol=1e-9)
    np.testing.assert_allclose(both("Personal tax assessed"), paths["Personal tax assessed"], rtol=1e-9)
    np.testing.assert_allclose(both("Super fund tax"), paths["Fund tax"], rtol=1e-9)
    assert (paths[own("Retirement age", "you")] == 55).all() and (paths[own("Retirement age", "partner")] == 60).all()
    assert (paths["Retirement date"] == "2035-04-20").all() and "Retirement age" not in paths  # the household has no one age
    # The month-end series by owner add up to the household's, and so do each year's flows with two salaries.
    series = couple_run.path_series
    owners = series[["Cash", *(own("Outside investments", who) for who in ("you", "partner", "joint"))]].sum(axis=1)
    np.testing.assert_allclose(owners, series["Outside super"], rtol=1e-9)
    np.testing.assert_allclose(series[own("Super", "you")] + series[own("Super", "partner")], series["Super and pension"], rtol=1e-9)
    flows = [column for column in annual if column.startswith("Flow: ")]
    assert {"Flow: Take-home salary: you", "Flow: Take-home salary: partner"} <= set(flows) and "Flow: Take-home salary" not in flows
    np.testing.assert_allclose(annual[flows].sum(axis=1), annual["Net change in wealth"], atol=1e-3)
    pay = annual.loc[annual["FY ending"] == 2030, ["Flow: Take-home salary: you", "Flow: Take-home salary: partner"]]
    assert (pay.iloc[:, 0] == 0).all()
    np.testing.assert_allclose(pay.iloc[:, 1], 95000, rtol=1e-9)
    assert named(couple_run.plan, own("Super at end", "partner")) == "Sam's super at end"
    assert named(couple_run.plan, own("Outside investments", "joint")) == "Joint outside investments"
    assert named(couple_run.plan, own("Paths that reached the wealth target early", "you")) == "Paths that reached Alex's wealth target early"


def test_life_events_and_markers_name_each_person():
    plan = couple_plan()
    start, end = date(2026, 7, 1), date(2046, 6, 30)
    life = life_events(plan, start, end)
    assert life.loc[life["Person"] == "Alex", ["Phase", "Age from"]].values.tolist() == [
        ["Working", 53], ["Not working, before super", 55], ["Super can be reached", 60], ["Age Pension age", 67]]
    assert life.loc[life["Person"] == "Sam", "Phase"].tolist() == ["Working", "Super can be reached", "Age Pension age"]
    assert milestones(plan, start, end)["Event"].tolist() == [
        "Alex retires at 55", "Alex's super accessible, pension starts", "Sam retires at 60, super accessible, pension starts"]
    # Someone without a salary has nothing to retire from; the household retires with the one who works.
    plan["partner"]["employment"]["annual_salary"] = 0.0
    assert milestones(plan, start, end)["Event"].tolist()[-1] == "Sam's super accessible, pension starts"
    assert latest_retirement(plan) == date(2027, 9, 15)
    assert life_events(plan, start, end).query("Person == 'Sam'")["Phase"].tolist()[0] == "Not working, before super"


def test_the_day_they_move_into_the_investment_property_is_marked():
    plan = couple_plan()
    start, end = date(2026, 7, 1), date(2046, 6, 30)
    plan["investment_property"].update(value=700000.0, move_in_date="2030-01-15")
    marks = milestones(plan, start, end)
    assert marks["Event"].tolist() == ["Alex retires at 55", MOVE_IN, "Alex's super accessible, pension starts",
                                       "Sam retires at 60, super accessible, pension starts"]
    assert marks["Date"].iloc[1] == pd.Timestamp("2030-01-15") and marks["Offset"].tolist() == [10, 25, 40, 55]
    # On the day of another event they share a label; a property that stays let, or none at all, has no such day.
    plan["investment_property"]["move_in_date"] = "2027-09-15"
    assert milestones(plan, start, end)["Event"].tolist()[0] == f"Alex retires at 55 · {MOVE_IN}"
    for changes in ({"move_in_date": None}, {"value": 0.0, "move_in_date": "2030-01-15"}):
        plan["investment_property"].update(changes)
        assert not milestones(plan, start, end)["Event"].str.contains(MOVE_IN).any()


def test_two_targets_give_each_path_two_retirement_dates(market):
    plan = couple_plan()
    plan["plan"]["years"] = 12
    plan["person"].update(retirement_age=62, retire_at_wealth=1.75e6)
    plan["partner"]["person"].update(retirement_age=62, retire_at_wealth=2.2e6)
    run = run_plan(normalize_plan(plan), None, market=market, workers=1)
    paths, stages = run.retirement_paths, run.stages
    you, partner = paths[own("Retirement date", "you")], paths[own("Retirement date", "partner")]
    assert (you < partner).all() and (paths["Retirement date"] == partner).all()
    starts = stages.loc[stages["Stage"] == "One retired"].set_index("Path")["From"]
    assert starts.tolist() == you.tolist()
    # The household's wealth reached each target the day before.
    for path, first in zip(paths["Path"], you):
        wealth = stages.loc[(stages["Path"] == path) & (stages["Stage"] == "One retired"), "Wealth at start"].iloc[0]
        assert 1.75e6 <= wealth < 1.80e6
    middle = median_retirement(run.plan, paths)
    assert set(middle) == {"you", "partner"} and middle["you"].isoformat() in set(you)


def test_a_couples_saved_run_opens_with_the_same_results(tmp_path, couple_run):
    pytest.importorskip("pyarrow")
    from pandas.testing import assert_frame_equal
    from financial_simulations.retirement.run_plan import ledger_for_path
    from financial_simulations.retirement.saved_runs import load_run, save_run

    back = load_run(save_run(couple_run, tmp_path, full_ledgers=True, workers=1))
    for name in ("retirement_paths", "retirement_annual", "account_bands", "path_series", "stages"):
        assert_frame_equal(getattr(back, name), getattr(couple_run, name), obj=name)
    stored, again = back.saved_ledgers.read(1), ledger_for_path(couple_run.plan, couple_run.market, couple_run.portfolios, 1)
    assert_frame_equal(stored.daily, again.daily)
    assert_frame_equal(stored.events, again.events)
    assert stored.annual == again.annual and stored.partner_annual == again.partner_annual
    assert (stored.retirement_date, stored.partner_retirement_date) == (again.retirement_date, again.partner_retirement_date)
    assert stored.household_retired == date(2035, 4, 20)


def test_every_way_of_stacking_a_couples_wealth_adds_up_to_the_same(couple_run):
    """By account, by person and by both (ADR 0075), on one path and in the medians' columns."""
    pytest.importorskip("streamlit")
    from financial_simulations.ui import charts, people

    charts.set_people(couple_run.plan)
    daily = couple_run.result.daily
    stacks = {view: charts.accounts(daily, view) for view in charts.WEALTH_VIEWS}
    for frame, _ in stacks.values():
        np.testing.assert_allclose(frame.sum(axis=1), daily["total"], rtol=1e-9)
    frame, bands = stacks[charts.BY_BOTH]
    names = [name for name, _ in bands.values()]
    # Each person's super and pension lie side by side, so that one turns into the other; accounts never used are left out.
    every = ["Shared cash", "Alex's investments", "Sam's investments", "Joint investments", "Alex's super", "Alex's pension",
             "Sam's super", "Sam's pension"]
    assert names == [name for name in every if name in names] and set(every[:7]) <= set(names)
    assert len({colour for _, colour in bands.values()}) == len(bands)
    np.testing.assert_allclose(frame["accumulation_partner"], daily["accumulation_partner"])
    # A loan stays below zero once it is repaid: Vega stacks an exact zero on top of the accounts.
    repaid = daily.assign(mortgage=np.r_[5e4, 2e4, np.zeros(len(daily) - 2)])
    assert (charts.accounts(repaid, charts.BY_BOTH)[0]["mortgage"] < 0).all()
    series = couple_run.path_series
    for view in (charts.BY_PERSON, charts.BY_BOTH):
        np.testing.assert_allclose(people.owner_columns(series, view).sum(axis=1),
                                   series["Outside super"] + series["Super and pension"], rtol=1e-9)


def test_one_persons_boxes_are_their_own_figures(couple_run):
    """The Paths page's boxes for one of the two: a path's own figures, or medians across a group."""
    pytest.importorskip("streamlit")
    from financial_simulations.ui.people import own_boxes
    from financial_simulations.ui.state import compact

    plan, paths, end = couple_run.plan, couple_run.retirement_paths, date(2044, 6, 30)
    shown = lambda *arguments, **changes: {label: (value, text) for label, value, text in own_boxes(
        changes.get("plan", plan), changes.get("paths", paths), *arguments)}
    one = paths.loc[paths["Path"] == 1]
    taxes = ("Personal tax assessed", "Super fund tax", "Division 296 tax")
    tax = "Tax (personal, fund, Division 296)"
    for who, age, day in (("you", "55", "15 September 2027"), ("partner", "60", "20 April 2035")):
        path, group = shown(who, end, True, paths=one), shown(who, end, False)
        assert len(path) == len(group) == 8 and path["Retires at age"] == group["Retires at age"] == (age, f"On {day}.")
        for label, measure in (("Super at retirement", "Super at retirement"), ("Super at the end", "Super at end"),
                               ("Outside investments at retirement", "Outside investments at retirement"),
                               ("Outside investments at the end", "Outside investments at end"),
                               ("Withdrawn from super", "Withdrawn from super")):
            assert path[label][0] == compact(one[own(measure, who)].iloc[0])
            assert group[f"{label} (median)"][0] == compact(paths[own(measure, who)].median())
        assert path["Age Pension received"][0] == compact(one[own("Age Pension received", who)].iloc[0])
        assert path[tax][0] == compact(sum(one[own(each, who)].iloc[0] for each in taxes))
    # A path's two people pay the couple's tax between them.
    assert sum(one[own(each, who)].iloc[0] for each in taxes for who in ("you", "partner")) == pytest.approx(
        one[["Personal tax assessed", "Fund tax", "Division 296 tax"]].iloc[0].sum(), rel=1e-9)
    # With a wealth target the paths have different ages; without a salary there is none to retire from.
    ages = paths.assign(**{own("Retirement age", "you"): [55.0, 57.26, 60.0],
                           own("Retirement date", "you"): ["2027-09-15", "2029-12-20", "2032-09-15"]})
    value, text = shown("you", end, False, paths=ages)["Retires at age (median)"]
    assert value == "57.3" and "from age 55 to 60" in text
    unpaid = normalize_plan({**plan, "partner": {**plan["partner"], "employment": {**plan["partner"]["employment"],
                                                                                   "annual_salary": 0.0}}})
    assert shown("partner", end, True, plan=unpaid, paths=one)["Retires at age"][0] == "No pay"
    # A result saved before a figure was worked out says so instead of failing.
    before = one.drop(columns=own("Outside investments at retirement", "you"))
    value, text = shown("you", end, True, paths=before)["Outside investments at retirement"]
    assert value == "–" and "Run the plan again" in text


# ------------------------------------------------------------------ the app


def test_a_tables_height_is_a_plain_number():
    """Streamlit refuses a NumPy number as a height, which is what a limit counted from a column is."""
    pytest.importorskip("streamlit")
    from financial_simulations.ui.state import fit

    table = pd.DataFrame({"Kind": ["Portfolio"] * 4 + ["Ticker"] * 6})
    counted = 5 + (table["Kind"] == "Portfolio").sum()
    assert type(counted) is not int
    for most, rows in ((None, 10), (9, 9), (counted, 9), (np.int64(30), 10)):
        assert type(fit(table, most)) is int and fit(table, most) == 38 + 35 * rows


@pytest.mark.skipif("sandbox." in tempfile.gettempdir().lower(),
                    reason="Streamlit AppTest stalls in this managed Windows sandbox; the local browser is used for UI validation")
def test_app_plans_and_shows_a_couple(tmp_path, monkeypatch, processed_fixture):
    """One app run for a couple: the plan's tabs, every results page and the way back to one person."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("FINANCIAL_DATASETS_PROCESSED", str(processed_fixture))
    monkeypatch.setenv("FINANCIAL_SIMULATIONS_WORKERS", "1")
    monkeypatch.chdir(tmp_path)
    app = AppTest.from_file(str(APP), default_timeout=120)
    app.run()
    assert not app.exception and "person_name__0" not in {box.key for box in app.text_input}
    app.session_state["household__0"] = "A couple"
    app.run()
    assert not app.exception and is_couple(app.session_state.plan)
    assert [tab.label for tab in app.tabs] == ["You both", "Home", "Investments", "Retirement", "Assumptions"]
    # The two need names that differ, because the charts are labelled with them.
    app.text_input(key="person_name__0").set_value("Sam")
    app.text_input(key="p_person_name__0").set_value("Sam").run()
    assert any("different names" in warning.value for warning in app.warning)
    app.text_input(key="person_name__0").set_value("Alex").run()
    # A target is only for someone with a salary; what was typed waits in the greyed-out box for the salary to come back.
    app.number_input(key="p_retire_at_wealth__0").set_value(3e6).run()
    app.number_input(key="p_salary__0").set_value(0.0).run()
    app.run()  # the plan is checked at the top of a run, before that run's widgets change it
    assert app.number_input(key="p_retire_at_wealth__0").disabled and not app.error
    assert app.session_state.plan["partner"]["person"]["retire_at_wealth"] == 0
    app.number_input(key="p_salary__0").set_value(95000.0).run()
    assert app.session_state.plan["partner"]["person"]["retire_at_wealth"] == 3e6
    app.number_input(key="p_retire_at_wealth__0").set_value(0.0).run()
    # The partner's super holds the first person's mix until the box is unticked.
    assert app.checkbox(key="p_super_same_mix__0").value and "p_superw_COMM__0" not in {box.key for box in app.number_input}
    app.checkbox(key="p_super_same_mix__0").uncheck().run()
    assert app.number_input(key="p_superw_GLSTOCK__0").value == 100
    app.number_input(key="p_superw_GLSTOCK__0").set_value(60.0)
    app.number_input(key="p_superw_COMM__0").set_value(40.0)
    app.multiselect(key="tickers__0").select("BND")  # a sixth ticker, held by nobody
    app.number_input(key="j_outside_value__0").set_value(50000.0)
    app.session_state["one_retired__0"] = "amount"
    app.run()
    app.number_input(key="spend_between__0").set_value(90000.0)
    app.number_input(key="mortgage_balance__0").set_value(60000.0).run()  # with an offset account (ADR 0074)
    app.checkbox(key="offset_on__0").check()
    # and an investment property whose loan has one too (ADR 0076), with money in it today and nothing new going in.
    app.number_input(key="property_value__0").set_value(500000.0).run()
    app.number_input(key="property_loan__0").set_value(120000.0).run()
    app.checkbox(key="property_offset_on__0").check().run()
    app.number_input(key="property_offset_balance__0").set_value(15000.0)
    app.number_input(key="years__0").set_value(20)
    app.number_input(key="paths__0").set_value(16)
    app.number_input(key="retirement_paths__0").set_value(3).run()
    assert not app.exception and not app.error
    app.button(key="run_sidebar").click().run()
    assert not app.exception and not app.error
    plan = app.session_state.result.plan
    assert plan["partner"]["super"]["weights"] == {"GLSTOCK": 0.6, "COMM": 0.4} and plan["joint"]["investment_balance"] == 50000
    assert plan["spending"]["one_retired_annual"] == 90000 and plan["mortgage"]["offset_share"] == 1
    folder = tmp_path / "output" / "plans" / "example-early-retirement"
    assert (folder / "retirement_stages.png").exists() and (folder / "retirement_stages.csv").exists()
    # Outcomes: the household's stages under the headline, and each person's own tab.
    assert [tab.label for tab in app.tabs] == ["Wealth", "Risk over time", "Spending", "Age Pension", "Money in and out",
                                               "Each of you", "Tables"]
    assert any("Alex retired, Sam working" in html.value and "Both retired" in html.value for html in app.get("html"))
    # Each loan and how much of it its offset account covers, with the figures by year.
    tiles = [(metric.label, metric.value) for metric in app.metric]
    covered = [value for label, value in tiles if label == "First fully covered"]
    assert len(covered) == 2 and covered[0][-4:].isdigit()  # a month and year for the home loan
    assert [label for label, _ in tiles].count("Interest saved") == 2
    assert sum("In the offset account at 30 June" in table.value for table in app.dataframe) == 2
    app.session_state["outcome_tabs__0"] = "Each of you"
    app.run()
    assert not app.exception
    table = app.dataframe[0].value
    assert list(table.columns) == ["Measure", "Alex", "Sam", "Joint"]
    assert all(table.set_index("Measure").loc["Outside investments at retirement"].str.startswith("$"))
    assert table["Joint"].map(bool).sum() == 2  # joint investments at retirement and at the end; every other row is a person's own
    # A result saved before that figure was worked out is shown without its row.
    paths = app.session_state.result.retirement_paths
    from financial_simulations.ui.people import own_table
    before = own_table(plan, paths.drop(columns=[c for c in paths if c.startswith("Outside investments at retirement")]))
    assert before["Measure"].tolist() == [m for m in table["Measure"] if m != "Outside investments at retirement"]
    assert "Offset account" in app.get("vega_lite_chart")[-1].proto.spec  # who holds what
    app.session_state["owner_view__0"] = "By person and account"
    app.run()
    assert not app.exception
    assert "Sam's super" in app.get("vega_lite_chart")[-1].proto.spec
    assert table.set_index("Measure").loc["Retires at age", ["Alex", "Sam"]].tolist() == ["55", "60"]
    for tab in ("Risk over time", "Spending", "Age Pension", "Money in and out", "Tables"):
        app.session_state["outcome_tabs__0"] = tab
        app.run()
        assert not app.exception, tab
    # Paths: wealth by account or by person, and one person's transfers and yearly figures at a time.
    app.session_state["page"] = "Paths"
    app.run()
    first = app.get("vega_lite_chart")[0].proto.spec
    # The markets table has a row for every portfolio and ticker, more than it shows before it scrolls.
    lines = ["Combined portfolio", "Outside super portfolio", "Inside super · Alex", "Inside super · Sam",
             "USLCAP3x", "ITT3x", "GOLDPM2x", "COMM", "GLSTOCK", "BND"]
    assert not app.exception and app.dataframe[0].value["Series"].tolist() == lines
    assert any("% outside super, " in text.value and "% inside super · Alex and " in text.value for text in app.markdown)
    # The boxes are the couple's until one of the two is picked, and the choice holds when the group or path changes.
    boxes = lambda: {metric.label: metric.value for metric in app.metric}
    assert "Average spending per retired year" in boxes() and "Retires at age" not in boxes()
    app.session_state["boxes_owner__0"] = "partner"
    app.session_state["wealth_view__0"] = "By person"
    app.run()
    assert boxes()["Retires at age"] == "60" and "Average spending per retired year" not in boxes()
    shown = app.get("vega_lite_chart")[0].proto.spec
    assert not app.exception and "Shared cash" in shown and "Shared cash" not in first
    assert "Offset account" in shown and "Offset account" in first and "Added to offset account, net" in first
    app.session_state["wealth_view__0"] = "By person and account"
    app.run()
    every = app.get("vega_lite_chart")[0].proto.spec
    assert not app.exception and "Alex's super" in every and "Joint investments" in every and "Alex's super" not in shown
    picker = app.selectbox(key="ledger_path__0")
    picker.set_value(picker.options[1]).run()
    assert not app.exception and boxes()["Retires at age"] == "60" and "Super at retirement" in boxes()
    assert app.dataframe[0].value["Series"].tolist() == lines
    app.session_state["boxes_owner__0"] = "couple"
    for tab, widget in (("Transfers between accounts", "moves_owner__0"), ("Year by year", "yearly_person__0"), ("Event log", None)):
        app.session_state["path_tabs__0"] = tab
        app.run()
        assert not app.exception, tab
        if widget == "moves_owner__0":
            assert {"**Home loan's offset account** (shared)", "**Property loan's offset account** (shared)"} <= {
                text.value for text in app.markdown}
        if widget:
            app.session_state[widget] = "Sam"
            app.run()
            assert not app.exception, tab
    app.session_state["page"] = "Method"
    app.run()
    assert not app.exception and "The two of you" in [tab.label for tab in app.tabs]
    text = " ".join(element.value for element in app.markdown)
    assert "Two Australian tax residents' money" in text and "[[" not in text
    app.session_state["page"] = "Markets"
    app.run()
    assert not app.exception and app.dataframe[0].value["Portfolio"].tolist() == [
        "Outside super", "Inside super · Alex", "Inside super · Sam", "Combined"]
    # Back to one person: the tabs and the plan are one person's again, and the partner is kept for later.
    app.session_state["page"] = "Plan"
    app.run()
    app.session_state[f"household__{app.session_state.version}"] = "One person"
    app.run()
    assert not app.exception and [tab.label for tab in app.tabs] == ["You", "Investments", "Retirement", "Assumptions"]
    assert not is_couple(app.session_state.plan) and app.session_state.plan["partner"]["person"]["name"] == "Sam"
