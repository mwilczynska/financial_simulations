"""A couple in one ledger (ADRs 0070 and 0071): the rules that look at two people, and the ledger's treatment of them.

The ledger tests lean on cases whose answer is known without the couple code: exchanging the two people must change no
household figure, two identical people must have twice what one has, and a partner with nothing must change nothing.
"""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from financial_simulations.markets.path import MarketPath
from financial_simulations.retirement.ledger import (OWN_BALANCES, OWN_FLOWS, AssetIncome, Employment, InvestmentProperty,
                                                     JointPortfolio, LedgerScenario, Mortgage, Parcel, Partner, Pension,
                                                     Person, SpendingRule, WealthTarget, _run, run_ledger, run_ledger_branches)
from financial_simulations.rules.au.age_pension import couple_rate, fortnightly_rate, maximum_rate
from financial_simulations.rules.au.parameters import load_ruleset
from financial_simulations.rules.au.projection import ProjectionAssumptions, project_rulesets
from financial_simulations.rules.au.tax import (IncomeYear, assess, assess_couple, couple_seniors_offsets,
                                                family_medicare_levies, seniors_threshold)


RULES = load_ruleset("2026-27")
YEARS = project_rulesets(RULES, "2034-35", ProjectionAssumptions(0.025, 0.035))
INCOME = {"AU": AssetIncome(0.04, 0.8), "GL": AssetIncome(0.02)}


def market(end="2029-06-29", seed=5, returns=None):
    dates = tuple(pd.bdate_range("2026-07-01", end).date)
    shape = (len(dates) - 1, 2)
    values = np.random.default_rng(seed).normal(0.0004, 0.01, shape) if returns is None else np.full(shape, returns)
    return MarketPath(dates, ("AU", "GL"), values, "AUD")


# ------------------------------------------------------------------ rules


def test_couple_age_pension_reproduces_the_published_rates_and_cut_offs():
    assert maximum_rate(RULES, couple=True) == pytest.approx(933.00)
    # Nothing is paid at the published part-pension cut-offs, and a little just below them.
    for assets, homeowner in ((1121000, True), (1388000, False)):
        assert couple_rate(assets, 0, 0, RULES, homeowner=homeowner).amount == 0
        assert couple_rate(assets - 1000, 0, 0, RULES, homeowner=homeowner).amount == pytest.approx(1.50)
    assert couple_rate(0, 0, 4128, RULES).amount == pytest.approx(0, abs=1e-9)
    assert couple_rate(0, 0, 4124, RULES).amount == pytest.approx(1.00)  # 25 cents in the dollar for each
    full = couple_rate(499000, 0, 396, RULES)
    assert full.amount == pytest.approx(933.00) and full.taxable == pytest.approx(855.90 + 25.30)
    # Deeming on the couple's combined financial assets, with the couple's threshold.
    deemed = couple_rate(400000, 400000, 0, RULES)
    assert deemed.assessed_income == pytest.approx((110600 * 0.0175 + 289400 * 0.0375) / 26)
    assert deemed.income_reduction == pytest.approx((deemed.assessed_income - 396) * 0.25)


def test_couple_seniors_offset_thresholds_entitlement_and_transfer():
    assert seniors_threshold(1602, RULES) == 31847 and seniors_threshold(1602, RULES) + 1602 / 0.125 == 44663
    assert seniors_threshold(2230, RULES) == 36034  # the single threshold published for 2026-27, by the same formula
    # From 2027-28 the first rate is 14%: 18,200 + 2,047 / 0.14, rounded up.
    assert seniors_threshold(1602, YEARS["2027-28"]) == 32822
    both = (True, True)
    assert couple_seniors_offsets((30000, 35000), (30000, 35000), (1770, 2520), both, RULES) == (
        1602, 1602 - np.floor(0.125 * (35000 - 31847)))
    # Entitlement looks at half the combined income, so a high-income partner ends it for both.
    assert couple_seniors_offsets((30000, 59326), (30000, 59326), (1770, 8000), both, RULES) == (0, 0)
    assert couple_seniors_offsets((30000, 59000), (30000, 59000), (1770, 8000), both, RULES)[0] == 1602
    # One with no taxable income passes the whole offset on: the other's base is 3,204 and its threshold is worked out
    # again at the second tax rate, (0.15 x 18,200 + 445 + 3,204 + 37,000 x 0.165) / 0.315, rounded up.
    threshold = int(np.ceil((0.15 * 18200 + 445 + 3204 + 37000 * 0.165) / 0.315))
    assert seniors_threshold(3204, RULES) == threshold
    given = couple_seniors_offsets((0, 42000), (0, 42000), (0, 3570), both, RULES)
    assert given == (0, np.ceil(3204 - 0.125 * (42000 - threshold)))
    # A little income reduces what can be passed on by 15 cents a dollar over $6,000.
    part = couple_seniors_offsets((10000, 42000), (10000, 42000), (0, 3570), both, RULES)
    base = 1602 + 1602 - 0.15 * 4000
    assert part[1] == np.ceil(base - 0.125 * (42000 - seniors_threshold(base, RULES)))
    # Only one of Age Pension age: no transfer, and the other gets no offset.
    assert couple_seniors_offsets((0, 42000), (0, 42000), (0, 3570), (False, True), RULES)[0] == 0


def test_family_medicare_levy_reduction_and_surcharge():
    neither = (False, False)
    # No levy at the family threshold, and the full individual levies from 1.25 times it.
    assert family_medicare_levies((47238, 0), neither, RULES) == (0, 0)
    assert family_medicare_levies((59048, 0), neither, RULES)[0] == pytest.approx(0.02 * 59048)
    # Between them the levy falls by 2% of the threshold less 8% of the excess, shared by taxable income.
    reduction = 0.02 * 47238 - 0.08 * (55000 - 47238)
    alone = family_medicare_levies((55000, 0), neither, RULES)
    assert alone == (pytest.approx(0.02 * 55000 - reduction), 0)
    levies = family_medicare_levies((25500, 29500), neither, RULES)
    assert levies == (0, pytest.approx(max(0.0, 0.10 * (29500 - 28011) - reduction)))  # only one would pay: no sharing
    levies = family_medicare_levies((29000, 29500), neither, RULES)
    own = (0.10 * (29000 - 28011), 0.10 * (29500 - 28011))
    smaller = 0.02 * 47238 - 0.08 * (58500 - 47238)
    assert levies == tuple(pytest.approx(max(0.0, mine - smaller * income / 58500)) for mine, income in zip(own, (29000, 29500)))
    # The surcharge: the tier comes from the two incomes together, and one with a very low income pays none.
    pair = lambda a, b, cover=False: assess_couple([IncomeYear(labour_income=x, private_hospital_cover=cover) for x in (a, b)], RULES)
    assert [a.medicare_levy_surcharge for a in pair(150000, 59000)] == [0, 0]  # 207,000 after the standard deductions
    assert [a.medicare_levy_surcharge for a in pair(190000, 60000)] == [pytest.approx(0.0125 * 189000), pytest.approx(0.0125 * 59000)]
    assert [a.medicare_levy_surcharge for a in pair(300000, 20000)] == [pytest.approx(0.0125 * 299000), 0]
    assert [a.medicare_levy_surcharge for a in pair(300000, 60000, cover=True)] == [0, 0]


def test_a_couple_with_high_incomes_is_taxed_as_two_single_people():
    years = [IncomeYear(labour_income=150000, interest=2000), IncomeYear(labour_income=70000, franked_dividends=700,
                                                                         franking_credits=300)]
    assert assess_couple(years, RULES) == tuple(assess(year, RULES) for year in years)


# ------------------------------------------------------------------ the ledger


def couple(**changes):
    """A couple with most of what a plan can hold: the first stops work in 2027 at 61, the second in 2028 at 57."""
    you = Person("1966-03-01", retirement_date="2027-09-10", other_assets=20000)
    partner = Partner(
        Person("1971-05-20", retirement_date="2028-05-20", other_assets=5000),
        outside_parcels=(Parcel("GL", 90000, 60000, "2018-06-01"),), outside_weights={"GL": 1.0}, outside_rebalance=True,
        super_units={"AU": 100000, "GL": 180000}, super_weights={"AU": 0.4, "GL": 0.6}, super_rebalance=True,
        employment=Employment(95000, "2026-07-02", 100, annual_growth=0.03))
    scenario = LedgerScenario(
        you, outside_cash=30000, cash_buffer=10000, cash_interest=0.03,
        outside_parcels=(Parcel("AU", 200000, 120000, "2015-03-02"), Parcel("GL", 150000, 160000, "2026-01-15")),
        outside_weights={"AU": 0.5, "GL": 0.5}, super_units={"GL": 500000}, super_weights={"GL": 1.0}, income=INCOME,
        employment=Employment(140000, "2026-07-02", 300, annual_growth=0.03), annual_spending=110000, spending_growth=0.025,
        one_retired_spending=100000, pension=Pension("2027-10-01"), payg_withholding=True, age_pension=True,
        super_realised_gains=0.2, outside_rebalance=True, super_rebalance=True,
        mortgage=Mortgage(150000, 0.06, 10, "2026-07-02", 0.5),
        investment_property=InvestmentProperty(600000, 550, Mortgage(300000, 0.06, 25, "2026-07-02"), owned_share=0.7),
        spending_rule=SpendingRule("guyton_klinger", start_rate=0.06), end_date="2029-06-30", partner=partner,
        joint=JointPortfolio((Parcel("AU", 60000, 50000, "2020-02-03"),), {"AU": 0.7, "GL": 0.3}, True, saving_share=0.25))
    return replace(scenario, **changes)


def exchanged(scenario):
    """The same couple entered the other way round."""
    first, second = scenario, scenario.partner
    own = [f for f in Partner.__dataclass_fields__ if f != "outside_contribution_per_payday"]
    prop = scenario.investment_property
    return replace(
        scenario, **{name: getattr(second, name) for name in own}, partner=Partner(
            **{name: getattr(first, name) for name in own},
            outside_contribution_per_payday=first.outside_contribution_per_payday or 0.0),
        outside_contribution_per_payday=(None if first.outside_contribution_per_payday is None
                                         else second.outside_contribution_per_payday),
        investment_property=prop and replace(prop, owned_share=1 - prop.owned_share))


def household(daily):
    return daily[[c for c in daily.columns if not c.endswith(("_you", "_partner", "_joint"))]]


def close(one, other, rel=1e-9):
    left, right = one.astype(float), other.astype(float)
    pd.testing.assert_frame_equal(left, right, check_exact=False, rtol=rel, atol=2e-6)


@pytest.mark.parametrize("saving", ["surplus", "fixed"])
def test_exchanging_the_two_people_changes_no_household_figure(saving):
    scenario = couple()
    if saving == "fixed":
        scenario = replace(scenario, outside_contribution_per_payday=600.0, outside_contribution_growth=0.025,
                           partner=replace(scenario.partner, outside_contribution_per_payday=250.0),
                           joint=replace(scenario.joint, contribution_per_payday=150.0))
    path = market()
    one, other = run_ledger(path, scenario, YEARS), run_ledger(path, exchanged(scenario), YEARS)
    close(household(one.daily), household(other.daily))
    for name in (*OWN_BALANCES, *OWN_FLOWS):
        close(one.daily[[f"{name}_you"]].set_axis(["x"], axis=1), other.daily[[f"{name}_partner"]].set_axis(["x"], axis=1))
    # Each person's tax follows them to the other place in the plan.
    for mine, theirs in zip(one.annual, other.partner_annual):
        assert mine["assessment"].net_tax == pytest.approx(theirs["assessment"].net_tax, abs=0.51)
        assert mine["accumulation_tax"] == pytest.approx(theirs["accumulation_tax"])
    assert one.household_retired == other.household_retired == scenario.partner.person.retirement_date


def test_two_identical_people_have_twice_what_one_has():
    """Before Age Pension age, and with incomes clear of the family Medicare band, a couple of equals is two singles."""
    single = replace(couple(), partner=None, joint=None, one_retired_spending=None, outside_cash=30000,
                     investment_property=InvestmentProperty(600000, 550, Mortgage(300000, 0.06, 25, "2026-07-02")))
    own = [f for f in Partner.__dataclass_fields__ if f != "outside_contribution_per_payday"]
    loan, prop = single.mortgage, single.investment_property
    pair = replace(
        single, partner=Partner(**{name: getattr(single, name) for name in own}), outside_cash=60000, cash_buffer=20000,
        annual_spending=2 * single.annual_spending, mortgage=replace(loan, balance=2 * loan.balance),
        investment_property=replace(prop, value=2 * prop.value, weekly_rent=2 * prop.weekly_rent, owned_share=0.5,
                                    loan=replace(prop.loan, balance=2 * prop.loan.balance)))
    path = market()
    one, two = run_ledger(path, single, YEARS), run_ledger(path, pair, YEARS)
    incomes = [year["assessment"].taxable_income for year in one.annual]
    assert all(income < 23000 or income > 36000 for income in incomes), incomes  # clear of the family band
    columns = [c for c in one.daily.columns if c not in ("is_observation", "super_accessible")]
    close(two.daily[columns], 2 * one.daily[columns], rel=1e-8)
    for each in (two.annual, two.partner_annual):
        assert [y["assessment"].net_tax for y in each] == pytest.approx([y["assessment"].net_tax for y in one.annual], abs=0.51)


def test_a_partner_with_nothing_changes_nothing_while_incomes_are_high():
    single = replace(couple(), partner=None, joint=None, one_retired_spending=None, cash_interest=0.0,
                     person=Person("1976-03-01"), pension=None, investment_property=None)
    pair = replace(single, partner=Partner(Person("1980-01-01")))
    path = market()
    one, two = run_ledger(path, single, YEARS), run_ledger(path, pair, YEARS)
    pd.testing.assert_frame_equal(household(two.daily).drop(columns="super_accessible"),
                                  one.daily.drop(columns="super_accessible"), check_exact=True)
    assert [y["assessment"].net_tax for y in two.annual] == pytest.approx([y["assessment"].net_tax for y in one.annual], rel=1e-12)
    assert all(year["assessment"].net_tax == 0 for year in two.partner_annual)


def test_own_columns_add_up_to_the_households_and_quiet_days_change_nothing():
    path, scenario = market(), couple(minimum_investment=500.0)
    result = run_ledger(path, scenario, YEARS)
    daily = result.daily
    for name in (*OWN_BALANCES, *OWN_FLOWS):
        parts = daily[[c for c in daily.columns if c in (f"{name}_you", f"{name}_partner", f"{name}_joint")]].sum(axis=1)
        np.testing.assert_allclose(parts, daily[name], rtol=1e-11, atol=1e-6)
    every = _run(path, scenario, YEARS, every_day=True)
    pd.testing.assert_frame_equal(daily, every.daily, check_exact=True)
    pd.testing.assert_frame_equal(result.events, every.events, check_exact=True)
    assert result.annual == every.annual and result.partner_annual == every.partner_annual
    # Spare cash waits until there is $500 of it.
    buys = result.events.query("event == 'buy' and account == 'outside' and purpose == 'investment'")
    assert buys.groupby("date")["amount"].sum().min() > 240  # half of $500 at least, the rest paying down the loan
    assert set(buys["owner"]) == {"you", "partner", "joint"}


def test_every_column_is_converted_to_todays_dollars():
    """Each person's own columns are deflated with the household's, so the parts still add up in today's dollars."""
    from financial_simulations.retirement.real import FLOWS as REAL_FLOWS, STOCKS, _kind, flow_deflator, real_daily, stock_deflator

    daily = run_ledger(market(), couple(), YEARS).daily
    real = real_daily(daily, 0.03)
    assert {_kind(column) for column in daily} - {*STOCKS, *REAL_FLOWS} == {"is_observation", "super_accessible"}
    for name in (*OWN_BALANCES, *OWN_FLOWS):
        parts = real[[c for c in real.columns if c in (f"{name}_you", f"{name}_partner", f"{name}_joint")]].sum(axis=1)
        np.testing.assert_allclose(parts, real[name], rtol=1e-11, atol=1e-6)
    later = real.index[-1]
    assert real.loc[later, "accumulation_partner"] == pytest.approx(
        daily.loc[later, "accumulation_partner"] / stock_deflator([later], daily.index[0], 0.03)[0])
    payday = daily.index[daily["salary_partner"] > 0][-1]
    assert real.loc[payday, "salary_partner"] == pytest.approx(
        daily.loc[payday, "salary_partner"] / flow_deflator([payday], daily.index[0], 0.03)[0])


def test_spending_has_three_stages_and_the_strategy_starts_at_the_second_retirement():
    result = run_ledger(market(), couple(), YEARS)
    spent = result.events.query("event == 'spending'").set_index("scheduled")["requested"]
    assert spent["2027-09-01"] == pytest.approx(110000 * 1.025 / 12)  # both working
    assert spent["2027-10-01"] == pytest.approx(100000 * 1.025 / 12)  # the first has retired
    assert spent["2028-05-01"] == pytest.approx(100000 * 1.025 / 12)
    wealth = result.daily.loc["2028-05-31", "spendable"]
    assert spent["2028-06-01"] == pytest.approx(0.06 * wealth / 12)  # both retired: the starting rate
    rules = result.events.query("event == 'spending_rule'")
    assert str(rules["date"].iloc[0]) == "2028-06-01"
    pay = result.daily.groupby(result.daily.index.strftime("%Y-%m"))[["salary_you", "salary_partner"]].sum()
    assert pay.loc["2027-10":, "salary_you"].sum() == 0 and pay.loc["2028-04", "salary_partner"] > 0
    assert pay.loc["2028-06":, "salary_partner"].sum() == 0


def test_joint_income_is_taxed_half_each_and_only_accessible_super_pays():
    """A flat market: the joint portfolio's income is split, and one partner's preserved super is never touched."""
    scenario = LedgerScenario(
        Person("1965-01-01", retirement_date="2026-07-01"), super_units={"GL": 200000}, super_weights={"GL": 1.0},
        outside_weights={"GL": 1.0}, income=INCOME, annual_spending=60000,
        partner=Partner(Person("1980-01-01", retirement_date="2026-07-01"), super_units={"GL": 300000}, super_weights={"GL": 1.0},
                        outside_weights={"GL": 1.0}),
        joint=JointPortfolio((Parcel("AU", 50000, 50000, "2020-01-01"),), {"AU": 1.0}))
    result = run_ledger(market("2028-06-30", returns=0.0), scenario, YEARS)
    first = [years[0]["assessment"] for years in (result.annual, result.partner_annual)]
    assert first[0].franking_offset == first[1].franking_offset > 0
    assert first[0].taxable_income == first[1].taxable_income
    end = result.daily.iloc[-1]
    assert end["outside_investments"] == 0 and end["accumulation_you"] < 200000
    taken = result.events.query("event == 'lump_sum'")
    assert set(taken["owner"]) == {"you"} and end["super_accessible_you"] and not end["super_accessible_partner"]
    # The partner's fund only grew by its own (reinvested, taxed) income; the household ran short once yours was gone.
    assert end["accumulation_partner"] == pytest.approx(300000, rel=0.01)
    broke = replace(scenario, super_units={"GL": 20000})
    assert run_ledger(market("2028-06-30", returns=0.0), broke, YEARS).daily["shortfall"].sum() > 0


def test_age_pension_with_a_partner_under_pension_age_then_both():
    """The older partner is paid the partnered rate on combined assets without the younger's accumulation, which
    counts once the younger reaches Age Pension age and is paid too."""
    scenario = LedgerScenario(
        Person("1959-07-10", retirement_date="2026-01-01", other_assets=15000), outside_cash=120000, cash_buffer=1e9,
        super_units={"GL": 280000}, super_weights={"GL": 1.0}, outside_weights={"GL": 1.0}, age_pension=True,
        partner=Partner(Person("1960-08-10", retirement_date="2026-01-01"), super_units={"GL": 450000}, super_weights={"GL": 1.0},
                        outside_weights={"GL": 1.0}))
    result = run_ledger(market("2027-12-31", returns=0.0), scenario, YEARS)
    paid = result.events.query("event == 'age_pension'")
    first = paid.iloc[0]
    assert str(first["date"]) == "2026-07-24" and first["owner"] == "you"
    expected = couple_rate(415000, 400000, 0, RULES)
    assert first["amount"] == pytest.approx(expected.amount) and 0 < expected.amount < 933
    assert first["assessed_assets"] == pytest.approx(415000)
    # The partner turns 67 on 10 August 2027. The fortnightly run falls on 20 August: ten days of the first payment.
    before = paid[paid["date"].astype(str) == "2027-08-06"]
    after = paid[paid["date"].astype(str) == "2027-08-20"]
    assert list(before["owner"]) == ["you"] and list(after["owner"]) == ["you", "partner"]
    assert after["assessed_assets"].iloc[0] - before["assessed_assets"].iloc[0] == pytest.approx(450000, abs=2000)
    assert after["amount"].iloc[1] == pytest.approx(after["amount"].iloc[0] * 10 / 14)
    # The partnered maximum is less than the single one, and a couple's pair of them is more.
    assert fortnightly_rate(0, 0, 0, RULES).amount == pytest.approx(1237.70)


def _first_close_at(daily, measure, amount, growth, start_row):
    goal = amount * (1 + growth) ** (np.arange(len(daily)) / 365.25)
    hit = np.flatnonzero((daily[measure].to_numpy() >= goal) & (np.arange(len(daily)) >= start_row))
    return int(hit[0])


def test_each_person_can_retire_at_their_own_wealth_target():
    path = market(seed=11)
    late = replace(couple(), person=Person("1966-03-01", retirement_date="2029-03-01", other_assets=20000), pension=None)
    strategies = [late, replace(late, spending_rule=SpendingRule("fixed", start_rate=0.06))]

    def retiring(dates):
        """The scenarios with whoever has reached a target retired on their date."""
        out = []
        for scenario in strategies:
            if 0 in dates:
                scenario = replace(scenario, person=replace(scenario.person, retirement_date=dates[0]))
            if 1 in dates:
                scenario = replace(scenario, partner=replace(scenario.partner, person=replace(
                    scenario.partner.person, retirement_date=dates[1])))
            out.append(scenario)
        return out

    plain = run_ledger(path, late, YEARS).daily
    start = float(plain["total"].iloc[0])
    lower, higher = 1.02 * start, 1.06 * start
    # One target only: that person's own date moves, and the other keeps to their planned one.
    only = run_ledger_branches(path, strategies, YEARS, target={1: WealthTarget(lower, 0.025)}, retiring=retiring)
    row = _first_close_at(plain, "total", lower, 0.025, 0)
    day = plain.index[row + 1].date()
    assert only[0].partner_retirement_date == day and str(only[0].retirement_date) == "2029-03-01"
    for result, scenario in zip(only, retiring({1: day})):
        direct = run_ledger(path, scenario, YEARS)
        pd.testing.assert_frame_equal(result.daily, direct.daily, check_exact=True)
        pd.testing.assert_frame_equal(result.events, direct.events, check_exact=True)
        assert result.annual == direct.annual and result.partner_annual == direct.partner_annual
    # Two targets: the second is looked for on the path the first retirement leaves.
    both = run_ledger_branches(path, strategies, YEARS, retiring=retiring,
                               target={0: WealthTarget(higher, 0.025, "spendable"), 1: WealthTarget(lower, 0.025)})
    dates = {0: both[0].retirement_date, 1: both[0].partner_retirement_date}
    assert dates[1] == day and dates[0] != day
    for result, scenario in zip(both, retiring(dates)):
        direct = run_ledger(path, scenario, YEARS)
        pd.testing.assert_frame_equal(result.daily, direct.daily, check_exact=True)
        assert result.household_retired == max(dates.values())
    # The same target for both: they stop on the same day.
    same = run_ledger_branches(path, strategies, YEARS, retiring=retiring,
                               target={who: WealthTarget(lower, 0.025) for who in (0, 1)})
    assert same[0].retirement_date == same[0].partner_retirement_date == day


def test_a_couples_ledger_rejects_what_needs_two_people():
    with pytest.raises(ValueError, match="joint portfolio needs a partner"):
        run_ledger(market(), replace(couple(), partner=None), YEARS)
    with pytest.raises(ValueError, match="a share needs a partner"):
        run_ledger(market(), replace(couple(), partner=None, joint=None), YEARS)
    late = market("2027-06-30").dates.index(pd.Timestamp("2026-10-01").date())
    whole = market("2027-06-30")
    path = MarketPath(whole.dates[late:], whole.assets, whole.returns[late:], "AUD")
    from financial_simulations.retirement.ledger import OpeningYear

    with pytest.raises(ValueError, match="missing for partner"):
        run_ledger(path, replace(couple(mortgage=None, investment_property=None, end_date=None), opening_year=OpeningYear()), YEARS)
