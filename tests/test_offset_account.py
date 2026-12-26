"""An offset account linked to the home loan (ADR 0074) or an investment property's loan (ADR 0076): the ledger, the plan, a
run's results and the app."""

from dataclasses import replace
from datetime import date
from pathlib import Path
import tempfile

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from financial_simulations.data.plan_markets import load_plan_markets
from financial_simulations.retirement import ledger
from financial_simulations.retirement.flows import account_flows, household_flows
from financial_simulations.retirement.ledger import (Employment, InvestmentProperty, Mortgage, Parcel, Person, SpendingRule,
                                                     run_ledger, run_ledger_branches)
from financial_simulations.retirement.plan import (PlanError, build_inputs, default_plan, has_offset, load_plan_text,
                                                   normalize_plan, offset_loans, plan_to_toml)

import test_couple
from test_ledger import YEARS, market, scenario_with


def saver(seed=None, every_day=False, loan=None, **changes):
    """A year of someone earning $150,000 and spending $40,000 who owes $90,000, with no cash buffer."""
    loan = Mortgage(90000, 0.06, 25, "2026-07-02", **(loan or {}))
    scenario = scenario_with(Person("1985-01-01"), **{"employment": Employment(150000, "2026-07-02"),
                                                      "annual_spending": 40000, "mortgage": loan, **changes})
    return ledger._run(market(seed=seed), scenario, YEARS, every_day=every_day)


def moves(result, event, purpose=None):
    events = result.events[result.events["event"] == event]
    return events if purpose is None else events[events["purpose"] == purpose]


def test_interest_is_charged_only_on_what_the_account_does_not_cover():
    result = saver(loan={"offset_balance": 30000.0})
    first = result.daily.iloc[0]
    assert first["mortgage_interest"] == pytest.approx(60000 * 0.06 / 365)
    assert first["interest_saved"] == pytest.approx(30000 * 0.06 / 365)
    # The account is the person's own money: in total and spendable wealth, and it earns nothing itself. The first
    # month's spending comes out of it that day.
    assert first["offset_account"] == pytest.approx(30000 - 40000 / 12)
    assert first["total"] == first["spendable"] == pytest.approx(first["offset_account"] - first["mortgage"])
    assert result.daily["interest"].sum() == 0
    # Nothing new goes in with a share of 0, but what bills took out while working is put back.
    assert result.daily["offset_account"].iloc[-1] == pytest.approx(30000)
    covered = saver(loan={"offset_balance": 90000.0}, annual_spending=0)
    assert covered.daily["mortgage_interest"].sum() == 0


def test_the_share_is_of_what_is_saved_and_the_gain_is_the_interest_not_charged():
    none, half, everything = saver(), saver(loan={"offset_share": 0.5}), saver(loan={"offset_share": 1.0})
    # With no buffer every bill is first paid from the account. Spare cash puts that back before it is shared out, so
    # half of what is really saved is in each place (the market returns nothing).
    assert half.daily["offset_account"].iloc[-1] == pytest.approx(half.daily["outside_investments"].iloc[-1])
    for result in (half, everything):
        saved = none.daily["mortgage_interest"].sum() - result.daily["mortgage_interest"].sum()
        assert saved > 1000 and result.daily["total"].iloc[-1] - none.daily["total"].iloc[-1] == pytest.approx(saved)
        assert result.daily["shortfall"].sum() == pytest.approx(none.daily["shortfall"].sum())  # only the first month
        # The required repayment is the same, so less interest means more of the loan repaid.
        assert result.daily["mortgage"].iloc[-1] < none.daily["mortgage"].iloc[-1]
    # Nothing is invested until all that is owed is covered; then the account follows the loan down and the rest is
    # invested.
    daily = everything.daily
    covered = daily.index[daily["offset_account"] >= daily["mortgage"] - 1e-6][0]
    assert daily.loc[daily.index < covered, "outside_investments"].max() == 0 < daily["outside_investments"].iloc[-1]
    assert (daily["offset_account"] <= daily["mortgage"] + 1e-6).all()
    assert daily["offset_account"].iloc[-1] == pytest.approx(daily["mortgage"].iloc[-1])
    assert len(moves(everything, "offset_withdrawal", "above the loan")) >= 1


def test_the_account_and_extra_repayments_each_take_their_share():
    result = saver(loan={"offset_share": 0.25, "extra_share": 0.5}, cash_buffer=5000.0)
    put_in = moves(result, "offset_deposit").groupby("date")["amount"].sum()
    repaid = moves(result, "mortgage_extra_repayment").groupby("date")["amount"].sum()
    bought = result.events[(result.events["event"] == "buy") & (result.events["account"] == "outside")].groupby("date")["amount"].sum()
    assert repaid.to_numpy() == pytest.approx(2 * put_in.loc[repaid.index].to_numpy())
    assert bought.loc[repaid.index].to_numpy() == pytest.approx(put_in.loc[repaid.index].to_numpy())
    for wrong in ({"offset_share": 1.2}, {"offset_share": 0.6, "extra_share": 0.6}, {"offset_balance": -1.0}):
        with pytest.raises(ValueError):
            Mortgage(90000, 0.06, 25, "2026-07-02", **wrong)
    with pytest.raises(ValueError, match="needs a loan"):
        run_ledger(market(), scenario_with(Person("1985-01-01"), mortgage=Mortgage(0, 0.06, 25, "2026-07-02", offset_balance=10.0)),
                   YEARS)


def test_the_account_pays_every_kind_of_bill_before_investments_are_sold():
    # No pay and no cash: the account pays the loan, property costs, spending and the year's tax bill; then investments.
    scenario = scenario_with(
        Person("1985-01-01"), outside_parcels=(Parcel("GL", 200000, 50000, "2020-01-01"),), annual_spending=36000,
        mortgage=Mortgage(100000, 0.06, 25, "2026-07-01", offset_balance=30000.0),
        investment_property=InvestmentProperty(400000, 0.0, Mortgage(50000, 0.06, 25, "2026-07-01")))
    result = run_ledger(market(), scenario, YEARS)
    paid = moves(result, "offset_withdrawal")
    assert {"mortgage", "property_loan", "property_costs", "spending"} <= set(paid["purpose"])
    empty = paid["date"].iloc[-1]
    assert paid["amount"].sum() == pytest.approx(30000) and result.daily["offset_account"].iloc[-1] == 0
    assert moves(result, "sale")["date"].min() >= empty and result.daily["shortfall"].sum() == 0
    # The means test counts the account as a financial asset, like any money in a bank.
    pensioner = scenario_with(Person("1958-06-01", retirement_date="2020-01-01"), annual_spending=0, age_pension=True,
                              outside_cash=400000.0, cash_buffer=400000.0)
    without = run_ledger(market(), pensioner, YEARS)
    loan = Mortgage(200000, 0.0, 40, "2026-07-01", offset_balance=100000.0)
    held = run_ledger(market(), replace(pensioner, outside_cash=300000.0, cash_buffer=300000.0, mortgage=loan), YEARS)
    first = [moves(each, "age_pension").iloc[0] for each in (without, held)]
    assert first[1]["assessed_assets"] == pytest.approx(first[0]["assessed_assets"], abs=2000)  # a repayment or two apart
    assert first[1]["assessed_income"] == pytest.approx(first[0]["assessed_income"], rel=0.01)


def test_what_a_smaller_loan_no_longer_needs_is_invested():
    result = saver(loan={"offset_balance": 120000.0}, annual_spending=0)
    out = moves(result, "offset_withdrawal", "above the loan")
    assert out["date"].iloc[0] == date(2026, 7, 1) and out["amount"].iloc[0] == pytest.approx(30000, abs=20)
    # Then each repayment, all of it principal because nothing is charged, frees as much again.
    repayment = Mortgage(90000, 0.06, 25, "2026-07-02").repayment
    assert len(out) == 27 and out["amount"].iloc[2:].tolist() == pytest.approx([repayment] * 25)
    assert result.daily["mortgage_interest"].iloc[1:].sum() == pytest.approx(0, abs=0.05)


def test_a_fixed_contribution_is_still_invested_and_everything_left_goes_in():
    # A month's spending is more than the buffer, so on most paydays cash is below the buffer.
    changes = {"outside_contribution_per_payday": 300.0, "annual_spending": 100000, "cash_buffer": 8000.0, "outside_cash": 8000.0}

    def contributions(result):
        return result.events[(result.events["event"] == "buy") & (result.events["account"] == "outside")]["amount"].tolist()

    result = saver(loan={"offset_share": 1.0, "offset_balance": 20000.0}, **changes)
    # Every contribution is made: earlier leftovers in the account pay what cash above the buffer does not cover.
    assert contributions(result) == pytest.approx([300.0] * 26) and len(contributions(saver(**changes))) < 26
    assert len(moves(result, "offset_withdrawal", "investment")) > 0
    assert result.daily["offset_account"].iloc[-1] > 20000 and result.daily["cash"].max() <= 8000 + 6000
    # Without a share for the account the leftovers stay in cash, as they did.
    calm = {"outside_contribution_per_payday": 700.0, "cash_buffer": 2000.0}
    kept, swept = saver(loan={"offset_balance": 5000.0}, **calm), saver(loan={"offset_share": 1.0}, **calm)
    assert kept.daily["offset_account"].iloc[-1] == pytest.approx(5000) and kept.daily["cash"].iloc[-1] > 50000
    assert contributions(swept) == pytest.approx([700.0] * 26) and swept.daily["cash"].iloc[-1] < 10000


@pytest.mark.parametrize("loan, changes", [
    ({"offset_share": 0.6}, {"cash_interest": 0.03, "cash_buffer": 3000.0}),
    ({"offset_share": 0.3, "extra_share": 0.3, "offset_balance": 4000.0}, {}),
    ({"offset_share": 1.0}, {"outside_contribution_per_payday": 700.0, "cash_buffer": 2000.0, "cash_interest": 0.03}),
    ({"offset_balance": 6000.0}, {"outside_contribution_per_payday": 300.0, "cash_buffer": 500.0}),
])
def test_quiet_days_give_what_every_full_day_gives(loan, changes):
    quick, full = (saver(seed=11, every_day=each, loan=loan, **changes) for each in (False, True))
    assert_frame_equal(quick.daily, full.daily)
    assert_frame_equal(quick.events, full.events)


def test_flows_reconcile_and_the_account_has_its_own():
    result = saver(seed=11, loan={"offset_share": 0.7, "offset_balance": 8000.0}, cash_buffer=1000.0)
    for _, year in household_flows(result.daily).groupby("FY ending"):
        assert year["AUD"].sum() == pytest.approx(year["Net change"].iloc[0], abs=1e-4)
    own = account_flows(result.daily, result.events).query("Account == 'Offset account'").set_index("Flow")["AUD"]
    assert own["Spare cash put in"] > 0 > own["Used to pay bills"]
    assert 8000 + own.sum() == pytest.approx(result.daily["offset_account"].iloc[-1])


def test_once_retired_the_account_is_spent_and_not_refilled_first():
    path = test_couple.market()
    person = Person("1964-05-01", retirement_date="2027-07-01")
    scenario = scenario_with(person, employment=Employment(120000, "2026-07-02"), annual_spending=60000, outside_cash=5000,
                             outside_parcels=(Parcel("GL", 300000, 300000, "2020-01-01"),), cash_buffer=1000.0,
                             mortgage=Mortgage(120000, 0.06, 25, "2026-07-02", offset_share=0.5, offset_balance=20000.0))
    scenario = replace(scenario, income=test_couple.INCOME)
    rules = [SpendingRule("fixed"), SpendingRule("percent", start_rate=0.05)]
    branched = run_ledger_branches(path, [replace(scenario, spending_rule=rule) for rule in rules], test_couple.YEARS)
    for rule, result in zip(rules, branched):  # the strategies share the days before retirement
        alone = run_ledger(path, replace(scenario, spending_rule=rule), test_couple.YEARS)
        assert_frame_equal(result.daily, alone.daily)
        assert_frame_equal(result.events, alone.events)
    result = branched[0]
    retired = result.events[pd.to_datetime(result.events["date"]) >= "2027-07-01"]
    bought = retired[(retired["event"] == "buy") & (retired["account"] == "outside")].groupby("date")["amount"].sum()
    put_in = retired[retired["event"] == "offset_deposit"].groupby("date")["amount"].sum()
    both = bought.index.intersection(put_in.index)
    assert len(both) and bought.loc[both].to_numpy() == pytest.approx(put_in.loc[both].to_numpy())  # half and half
    assert result.daily["offset_account"].iloc[-1] < result.daily.loc["2027-06-30", "offset_account"]


@pytest.mark.parametrize("invested, empties", [(60000, False), (20000, True)])
def test_an_account_kept_against_the_loan_pays_only_what_nothing_else_can(invested, empties):
    """Retired at 41 with no cash, investments, and an account that covers the loan."""
    def run(keep, every_day=False):
        loan = Mortgage(50000, 0.06, 5, "2026-07-01", offset_balance=50000.0, keep_offset=keep)
        return ledger._run(market(seed=3), scenario_with(
            Person("1985-01-01", retirement_date="2026-07-01"), annual_spending=36000, mortgage=loan,
            outside_parcels=(Parcel("GL", invested, invested, "2020-01-01"),)), YEARS, every_day=every_day)

    kept, spent = run(True), run(False)
    assert_frame_equal(kept.daily, run(True, every_day=True).daily)
    assert moves(spent, "offset_withdrawal")["purpose"].iloc[0] == "mortgage" and spent.daily["mortgage_interest"].sum() > 500
    paid = moves(kept, "offset_withdrawal")
    # Each repayment comes from the account itself, which the smaller loan would free anyway: nothing is sold for it.
    repaid = moves(kept, "mortgage_repayment")["amount"].sum()
    assert paid.loc[paid["purpose"] == "mortgage", "amount"].sum() == pytest.approx(repaid, rel=1e-3)
    living = paid.loc[paid["purpose"] == "spending"]
    if not empties:
        assert living.empty and kept.daily["mortgage_interest"].sum() == pytest.approx(0, abs=0.5)
        assert moves(kept, "sale")["amount"].sum() == pytest.approx(36000, abs=20)
    else:
        assert len(living) and living["date"].min() >= moves(kept, "sale")["date"].max()
        assert kept.daily["outside_investments"].iloc[-1] == pytest.approx(0, abs=1e-6)
    assert kept.daily["shortfall"].sum() == 0


def test_a_couple_share_one_account_and_their_own_columns_still_add_up():
    scenario = test_couple.couple()
    scenario = replace(scenario, mortgage=replace(scenario.mortgage, extra_share=0.0, offset_share=0.5, offset_balance=10000.0))
    path, years = test_couple.market(), test_couple.YEARS
    result = run_ledger(path, scenario, years)
    daily = result.daily
    assert daily["offset_account"].iloc[0] > 0 and set(result.events.loc[result.events["account"] == "offset", "owner"]) == {"household"}
    assets = daily[["cash", "offset_account", "outside_investments", "accumulation", "pension"]].sum(axis=1)
    assert daily["spendable"].to_numpy() == pytest.approx((assets - daily["mortgage"]).to_numpy())
    owned = daily[["outside_investments_you", "outside_investments_partner"]].sum(axis=1)
    if "outside_investments_joint" in daily:
        owned = owned + daily["outside_investments_joint"]
    assert owned.to_numpy() == pytest.approx(daily["outside_investments"].to_numpy())
    assert_frame_equal(daily, ledger._run(path, scenario, years, every_day=True).daily)
    # Kept against the loan, the account stops paying the bills when the first of them retires, though the other works on.
    kept = run_ledger(path, replace(scenario, mortgage=replace(scenario.mortgage, keep_offset=True)), years)
    assert_frame_equal(kept.daily.loc[:"2027-09-09"], daily.loc[:"2027-09-09"])
    paid = [moves(each, "offset_withdrawal") for each in (result, kept)]
    after = [set(each.loc[pd.to_datetime(each["date"]) >= "2027-09-10", "purpose"]) for each in paid]
    assert "spending" in after[0] and after[1] <= {"mortgage", "above the loan"}


# ------------------------------------------------------------------ an investment property's loan (ADR 0076)


def landlord(seed=None, every_day=False, loan=None, home=None, prop=None, **changes):
    """A year of someone earning $160,000 with a $750,000 property let at $650 a week and $500,000 owed on it."""
    estate = InvestmentProperty(750000, 650, Mortgage(500000, 0.06, 25, "2026-07-02", **(loan or {})), **(prop or {}))
    scenario = scenario_with(Person("1980-01-01", homeowner=home is not None), **{
        "outside_cash": 20000, "employment": Employment(160000, "2026-07-02"), "annual_spending": 75000,
        "payg_withholding": True, "investment_property": estate, "mortgage": home, **changes})
    return ledger._run(market(seed=seed), scenario, YEARS, every_day=every_day)


def test_interest_an_investment_loans_account_saves_is_not_deducted_either():
    account = {"offset_share": 1.0, "offset_balance": 50000.0}
    first = landlord(loan=account).daily.iloc[0]
    assert first["property_interest"] == pytest.approx(450000 * 0.06 / 365)
    assert first["property_interest_saved"] == first["interest_saved"] == pytest.approx(50000 * 0.06 / 365)
    # Carried forward by default: the loss is smaller by the interest saved, and the salary's tax is as it was.
    without, held = landlord(outside_cash=70000), landlord(loan=account)
    saved = without.daily["property_interest"].sum() - held.daily["property_interest"].sum()
    before, after = without.annual[0], held.annual[0]
    assert saved > 3000 and before["rental_loss_carried_forward"] - after["rental_loss_carried_forward"] == pytest.approx(saved)
    assert after["assessment"].taxable_income == before["assessment"].taxable_income
    # Where losses reduce tax on the salary, the same saving costs its deduction: 37% and the 2% levy at this income.
    geared = {"losses_offset_other_income": True}
    without, held = landlord(outside_cash=70000, prop=geared), landlord(loan=account, prop=geared)
    more_tax = held.annual[0]["assessment"].net_tax - without.annual[0]["assessment"].net_tax
    assert more_tax == pytest.approx(0.39 * saved, abs=1.0)
    assert held.daily["total"].iloc[-1] - without.daily["total"].iloc[-1] == pytest.approx(saved)  # the tax falls due later


def test_an_interest_only_repayment_is_the_interest_charged():
    result = landlord(loan={"offset_balance": 200000.0, "interest_only_years": 0.5}, outside_cash=0, annual_spending=0)
    paid = moves(result, "property_loan_repayment")["amount"].tolist()
    fortnight = 14 * 300000 * 0.06 / 365
    assert paid[1:12] == pytest.approx([fortnight] * 11, rel=0.01) and paid[0] < fortnight / 5  # two days after the start
    assert paid[13:] == pytest.approx([Mortgage(500000, 0.06, 25, "2026-07-02", interest_only_years=0.5).repayment] * 13)
    # The principal is untouched until the annuity starts; the money saved stays the owner's.
    assert result.daily.loc["2026-12-16", "property_loan"] == pytest.approx(500000, abs=fortnight)
    covered = landlord(loan={"offset_balance": 500000.0, "interest_only_years": 1.0}, annual_spending=0, outside_cash=60000)
    assert covered.daily["property_interest"].sum() == 0 and covered.daily["property_loan"].iloc[-1] == 500000


def test_both_loans_accounts_take_their_shares_and_the_deductible_loans_pays_first():
    home = Mortgage(200000, 0.06, 20, "2026-07-02", offset_share=0.6, offset_balance=5000.0)
    result = landlord(loan={"offset_share": 0.4, "offset_balance": 5000.0}, home=home, outside_cash=0)
    daily = result.daily
    held = {"home": daily["offset_account"] - daily["property_offset"], "property": daily["property_offset"]}
    grown = {name: values.iloc[-1] - 5000 for name, values in held.items()}
    assert grown["home"] == pytest.approx(1.5 * grown["property"]) and grown["home"] > 2000  # 60 and 40 cents of each dollar
    first = moves(result, "offset_withdrawal").iloc[0]
    assert first["account"] == "property offset" and first["purpose"] in ("property_loan", "mortgage", "property_costs", "spending")
    assert daily["interest_saved"].iloc[0] == pytest.approx(10000 * 0.06 / 365)
    assert daily["property_interest_saved"].iloc[0] == pytest.approx(5000 * 0.06 / 365)
    flows = account_flows(daily, result.events).groupby("Account")["AUD"].sum()
    assert 5000 + flows["Offset account"] == pytest.approx(held["home"].iloc[-1])
    assert 5000 + flows["Property loan's offset account"] == pytest.approx(held["property"].iloc[-1])
    assert result.outstanding["offset_held"] + result.outstanding["property_offset_held"] == pytest.approx(
        result.outstanding["offset_account"])
    with pytest.raises(ValueError, match="cannot be more than all"):
        landlord(loan={"offset_share": 0.5}, home=home)


@pytest.mark.parametrize("terms", [
    {"loan": {"offset_share": 0.6, "interest_only_years": 1.0}, "cash_interest": 0.03, "cash_buffer": 3000.0},
    {"loan": {"offset_share": 0.4, "offset_balance": 9000.0},
     "home": Mortgage(200000, 0.06, 20, "2026-07-02", offset_share=0.3, extra_share=0.3)},
    {"loan": {"offset_share": 0.4}, "home": Mortgage(9000, 0.06, 20, "2026-07-02", offset_share=0.3),
     "outside_contribution_per_payday": 150.0, "annual_spending": 40000},
    {"loan": {"offset_share": 1.0, "offset_balance": 30000.0}, "prop": {"move_in": "2026-12-01"}},
])
def test_quiet_days_with_an_investment_loans_account(terms):
    quick, full = (landlord(seed=11, every_day=each, **terms) for each in (False, True))
    assert_frame_equal(quick.daily, full.daily)
    assert_frame_equal(quick.events, full.events)
    for _, year in household_flows(quick.daily).groupby("FY ending"):
        assert year["AUD"].sum() == pytest.approx(year["Net change"].iloc[0], abs=1e-4)


def test_beside_a_fixed_contribution_the_home_loans_account_fills_first():
    result = landlord(loan={"offset_share": 0.4}, home=Mortgage(9000, 0.06, 20, "2026-07-02", offset_share=0.3),
                      outside_contribution_per_payday=150.0, annual_spending=40000, cash_buffer=5000.0)
    daily = result.daily
    first = daily.index[daily["property_offset"] > 0][0]
    before = daily.loc[daily.index < first]
    assert (before["offset_account"] < before["mortgage"] + 1e-6).all()
    assert daily["offset_account"].iloc[-1] - daily["property_offset"].iloc[-1] == pytest.approx(daily["mortgage"].iloc[-1])
    assert daily["property_offset"].iloc[-1] > 5000


def test_moving_in_takes_the_account_along_as_the_home_loans():
    result = landlord(loan={"offset_balance": 100000.0, "offset_share": 1.0}, prop={"move_in": "2026-12-01"})
    before, after = (result.daily.loc[day] for day in ("2026-11-30", "2026-12-01"))
    assert before["property_offset"] == before["offset_account"] > 90000 and after["property_offset"] == 0 < after["offset_account"]
    assert after["mortgage"] > 480000 and after["property_loan"] == 0
    # Interest is still charged on the difference, and from now on it is not deducted.
    assert after["mortgage_interest"] == pytest.approx((before["property_loan"] - before["offset_account"]) * 0.06 / 365, rel=1e-3)
    assert result.daily.loc["2026-12-01":, "property_interest"].sum() == 0
    assert result.annual[0]["property_interest"] == pytest.approx(result.daily["property_interest"].sum())
    assert set(moves(result, "offset_deposit")["account"]) == {"property offset"}  # the same account before and after


def test_the_age_pension_counts_rent_less_the_interest_charged():
    def first_payment(balance):
        prop = InvestmentProperty(750000, 650, Mortgage(200000, 0.06, 10, "2026-07-01", offset_balance=balance, keep_offset=True))
        scenario = scenario_with(Person("1958-06-01", retirement_date="2020-01-01", homeowner=True), annual_spending=0,
                                 outside_cash=150000.0 - balance, cash_buffer=150000.0, age_pension=True, investment_property=prop)
        result = run_ledger(market(), scenario, YEARS)
        return moves(result, "age_pension").iloc[0], result.daily
    (plain, _), (held, daily) = first_payment(0.0), first_payment(100000.0)
    before = daily.loc[pd.Timestamp(held["date"]) - pd.Timedelta(days=1)]
    # The same money is a financial asset either way; net rent is higher by the interest the account saves.
    assert held["assessed_assets"] == pytest.approx(plain["assessed_assets"], abs=2000)
    assert held["assessed_income"] - plain["assessed_income"] == pytest.approx(before["property_offset"] * 0.06 / 26, rel=0.02)


def test_the_ledger_picture_stacks_the_account_next_to_cash(tmp_path, monkeypatch):
    from matplotlib.figure import Figure

    from financial_simulations.reporting.ledger import write_ledger_report

    drawn = []
    monkeypatch.setattr(Figure, "savefig", lambda figure, *args, **kwargs: drawn.append(figure))
    for loan in ({}, {"offset_share": 1.0}):
        write_ledger_report(landlord(loan=loan), tmp_path, "Synthetic ledger")
    plain, held = ([text.get_text() for text in figure.axes[0].get_legend().get_texts()] for figure in drawn)
    assert held == [plain[0], "Offset account", *plain[1:]]


# ------------------------------------------------------------------ the plan and a run


def offset_plan(**loan):
    plan = default_plan()
    plan["plan"]["years"] = 12
    plan["market"].update(paths=16, retirement_paths=3)
    plan["mortgage"].update({"balance": 300000.0, "offset_balance": 20000.0, "offset_share": 1.0, **loan})
    return normalize_plan(plan)


@pytest.fixture(scope="module")
def plan_market(processed_fixture):
    return load_plan_markets(default_plan()["assets"], processed_fixture, currency="AUD")


def test_the_plan_checks_its_offset_account_round_trips_and_builds_it(plan_market):
    plan = offset_plan(offset_share=0.6, extra_share=0.4, offset_in_retirement="keep")
    assert has_offset(plan) and not has_offset(default_plan())
    assert load_plan_text(plan_to_toml(plan)) == plan
    loan = build_inputs(plan, market=plan_market)[1].mortgage
    assert (loan.offset_balance, loan.offset_share, loan.extra_share, loan.keep_offset) == (20000.0, 0.6, 0.4, True)
    # A file from before the account existed reads as a plan without one.
    text = plan_to_toml(default_plan())
    older = "\n".join(line for line in text.splitlines() if not line.startswith("offset_"))
    assert older != text.rstrip("\n") and load_plan_text(older) == default_plan()
    for changes, problem in (({"offset_share": 0.7, "extra_share": 0.4}, "cannot be more than 1"),
                             ({"balance": 0.0}, "mortgage.offset_balance: an offset account needs a home loan"),
                             ({"offset_in_retirement": "sell"}, "mortgage.offset_in_retirement")):
        with pytest.raises(PlanError, match=problem):
            offset_plan(**changes)


def rental(**estate):
    """Changes to a plan's investment property: $700,000 let at $620 a week, with $400,000 owed."""
    return {"value": 700000.0, "weekly_rent": 620.0, "loan": 400000.0, **estate}


def test_the_plan_checks_and_builds_an_investment_loans_account(plan_market):
    plan = offset_plan(offset_share=0.5, extra_share=0.2)
    plan["investment_property"].update(rental(offset_balance=30000.0, offset_share=0.3, offset_in_retirement="keep"))
    plan = normalize_plan(plan)
    assert offset_loans(plan) == ("mortgage", "investment_property") and load_plan_text(plan_to_toml(plan)) == plan
    loan = build_inputs(plan, market=plan_market)[1].investment_property.loan
    assert (loan.offset_balance, loan.offset_share, loan.keep_offset, loan.extra_share) == (30000.0, 0.3, True, 0.0)
    plan["investment_property"]["offset_share"] = 0.4
    with pytest.raises(PlanError, match="investment_property.offset_share: with mortgage.offset_share"):
        normalize_plan(plan)
    plan["mortgage"].update(balance=0.0, offset_balance=0.0)  # without a home loan its shares do not count
    assert offset_loans(normalize_plan(plan)) == ("investment_property",)
    plan["investment_property"].update(loan=0.0)
    with pytest.raises(PlanError, match="investment_property.offset_balance: an offset account needs a loan"):
        normalize_plan(plan)


@pytest.mark.parametrize("home_loan", [0.0, 45000.0])
def test_a_run_follows_each_loan_and_its_account(plan_market, home_loan):
    from financial_simulations.retirement.run_plan import run_plan

    plan = offset_plan(balance=home_loan, offset_balance=0.0, offset_share=0.5 if home_loan else 0.0)
    plan["investment_property"].update(rental(loan=60000.0, offset_balance=20000.0, offset_share=0.5))
    if not home_loan:  # they rent, and move into the property before the account covers its loan
        plan["investment_property"].update(offset_share=1.0, offset_in_retirement="keep", move_in_date="2026-12-01")
        plan["person"].update(homeowner=False, weekly_rent=400.0)
    run = run_plan(normalize_plan(plan), None, market=plan_market, workers=1)
    outcomes, series, annual = run.retirement_paths, run.path_series, run.retirement_annual
    assert (outcomes["Interest saved by property offset"] > 0).all() and (outcomes["Property loan fully offset"] != "").any()
    assert ("Interest saved by offset" in outcomes) == bool(home_loan)  # a home loan's own columns, only for its own account
    for whole, part in (("Interest saved by property offset",) * 2, ("Property loan interest",) * 2):
        assert annual.groupby("Path")[whole].sum().to_numpy() == pytest.approx(outcomes.set_index("Path")[part].to_numpy())
    np.testing.assert_allclose(series["Outside super"] + series["Super and pension"] - series["Mortgage owed"],
                               series["Spendable wealth"], rtol=1e-9)
    if home_loan:
        assert series["Property loan's offset account"].max() > 20000
        assert (series["Offset account"] >= series["Property loan's offset account"] - 1e-6).all()
    else:
        # The loan is owed as an investment loan and then as the home loan, with interest and the account in one story.
        moved = series.loc[pd.to_datetime(series["Date"]) >= "2026-12-01"]
        assert moved["Property loan's offset account"].max() == 0 < moved["Offset account"].max()
        interest = outcomes["Investment loan interest"] + outcomes["Mortgage interest"]
        np.testing.assert_allclose(outcomes["Property loan interest"], interest)
        assert (outcomes["Mortgage interest"] > 0).all() and (outcomes["Property loan fully offset"] > "2026-12-01").all()


def test_a_run_reports_the_account_and_saves_it(tmp_path, plan_market):
    from financial_simulations.retirement.run_plan import run_plan
    from financial_simulations.retirement.saved_runs import load_run, save_run

    run = run_plan(offset_plan(balance=45000.0), None, market=plan_market, workers=1)
    outcomes = run.retirement_paths
    assert (outcomes["Interest saved by offset"] > 0).all() and (outcomes["Mortgage fully offset"] != "").any()
    series = run.path_series
    assert "Offset account" in set(run.account_bands["Series"]) and series["Offset account"].max() > 20000
    np.testing.assert_allclose(series["Outside super"] + series["Super and pension"] - series["Mortgage owed"],
                               series["Total wealth"], rtol=1e-9)
    assert run.retirement_annual["Interest saved by offset"].sum() == pytest.approx(outcomes["Interest saved by offset"].sum())
    back = load_run(save_run(run, tmp_path, workers=1))
    for name in ("retirement_paths", "account_bands", "path_series"):
        assert_frame_equal(getattr(back, name), getattr(run, name), obj=name)
    # A plan without one has none of it.
    plain = run_plan(offset_plan(balance=45000.0, offset_balance=0.0, offset_share=0.0), None, market=plan_market, workers=1)
    assert "offset_account" not in plain.result.daily and not any("ffset" in c for c in plain.retirement_paths)


@pytest.mark.skipif("sandbox." in tempfile.gettempdir().lower(),
                    reason="Streamlit AppTest stalls in this managed Windows sandbox; the local browser is used for UI validation")
def test_the_plan_page_offers_an_offset_account(tmp_path, monkeypatch, processed_fixture):
    """Ticking it sends all spare cash there; the two shares never add to more than all; a fixed contribution comes first."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("FINANCIAL_DATASETS_PROCESSED", str(processed_fixture))
    monkeypatch.setenv("FINANCIAL_SIMULATIONS_WORKERS", "1")
    monkeypatch.chdir(tmp_path)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src" / "financial_simulations" / "ui" / "app.py"),
                            default_timeout=120)

    def run():
        app.run()
        assert not app.exception
        normalize_plan(app.session_state.plan)  # what the page wrote is always a plan that can run
        return app.session_state.plan["mortgage"], " ".join(c.value for c in app.caption)

    run()
    app.number_input(key="mortgage_balance__0").set_value(400000.0)
    loan, _ = run()
    assert not has_offset(app.session_state.plan) and "offset_share__0" not in {box.key for box in app.slider}
    app.checkbox(key="offset_on__0").check()
    loan, captions = run()
    assert loan["offset_share"] == 1 and "100 cents into the offset account" in captions
    assert app.slider(key="mortgage_extra__0").disabled and loan["extra_share"] == 0
    loan, captions = run()  # the pay card is drawn before the loan's, so it follows on the next run
    assert "into its offset account" in captions and "100% of this goes into the offset account" in captions
    app.number_input(key="offset_balance__0").set_value(25000.0)
    app.slider(key="offset_share__0").set_value(60)
    run()
    app.slider(key="mortgage_extra__0").set_value(40)
    app.selectbox(key="offset_in_retirement__0").set_value("keep")
    loan, captions = run()
    assert (loan["offset_balance"], loan["offset_share"], loan["extra_share"], loan["offset_in_retirement"]) == (
        25000.0, 0.6, 0.4, "keep")
    assert "60 cents into the offset account, 40 cents off the loan." in captions
    assert "60% of this goes into the offset account and 40% of this comes off the loan" in captions
    app.slider(key="offset_share__0").set_value(90)  # leaves no more than 10% for extra repayments
    loan, _ = run()
    assert loan["extra_share"] == pytest.approx(0.1)
    # Beside a fixed contribution the account takes what is left over.
    app.radio(key="saving__0").set_value("fixed")
    run()  # the Investments tab is drawn after the home loan, which follows on the next run
    loan, captions = run()
    assert app.checkbox(key="offset_rest__0").value and "the rest of your pay goes into the offset account" in captions
    assert loan["offset_share"] == pytest.approx(0.9) and not app.slider(key="mortgage_extra__0").disabled
    app.checkbox(key="offset_rest__0").uncheck()
    loan, _ = run()
    assert loan["offset_share"] == 0 and loan["offset_balance"] == 25000
    app.checkbox(key="offset_on__0").uncheck()
    loan, _ = run()
    assert loan["offset_balance"] == loan["offset_share"] == 0 and not has_offset(app.session_state.plan)
    # The investment property's loan has its own account (ADR 0076). The shares of both loans add up to no more than all.
    app.radio(key="saving__0").set_value("surplus")
    app.number_input(key="property_value__0").set_value(700000.0).run()
    app.number_input(key="property_loan__0").set_value(450000.0).run()
    app.checkbox(key="property_offset_on__0").check()
    _, captions = run()
    estate = app.session_state.plan["investment_property"]
    assert estate["offset_share"] == pytest.approx(0.9) and app.session_state.plan["mortgage"]["extra_share"] == pytest.approx(0.1)
    assert "10 cents off the home loan, 90 cents into the investment loan's offset account." in captions
    app.checkbox(key="offset_on__0").check()
    run()  # the property's 90% leaves the home loan's account the rest, and nothing for extra repayments
    assert app.session_state.plan["mortgage"]["offset_share"] == pytest.approx(0.1)
    app.slider(key="property_offset_share__0").set_value(30)
    app.number_input(key="property_offset_balance__0").set_value(12000.0)
    app.number_input(key="property_rent__0").set_value(1200.0)
    _, captions = run()  # both cards and the summary above them count the change at once
    assert "10% of this goes into the home loan's offset account and 30% of this goes into the investment loan's" in captions
    assert captions.count("10 cents into the home loan's offset account, 30 cents into the investment loan's") == 2
    assert app.slider(key="offset_share__0").max == 70 and "Investment loan: about" in captions
    app.radio(key="saving__0").set_value("fixed")
    run()  # the Investments tab comes after the cards, so they hear of it on the next one
    run()
    shares = [app.session_state.plan[section]["offset_share"] for section in ("mortgage", "investment_property")]
    assert min(shares) > 0 and sum(shares) <= 1
    # Taking the property away takes its loan and account with it, so nothing left behind stops a run.
    app.number_input(key="property_value__0").set_value(0.0)
    run()
    assert offset_loans(app.session_state.plan) == ("mortgage",) and estate["loan"] == estate["weekly_rent"] == 0
