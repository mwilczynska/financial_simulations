"""Auditable daily ledger for one person or a couple: outside investments, taxed super and pensions in AUD.

Scope and conventions (see docs/methodology/retirement-ledger.md):

* Calendar days from the market path's opening date to its last date. Returns
  apply on observation days; every other cash event happens after the day's
  close. Events needing a sale (spending, tax, pension payments) roll forward
  to the next observation day.
* Estimated income mode: an asset's total return is split into a quarterly
  distribution, paid at the last observation of each calendar quarter and
  removed from the unit price, plus the remaining price return. Total return
  is never counted twice. Yields and franking are labelled assumptions.
* New money buys the target weights. From the retirement date all outside
  cash above the buffer is reinvested at each observation close, so unspent
  pension payments, distributions and interest do not pile up. Holdings drift between optional annual
  rebalances, which reset each account to its weights at pre-return values on
  the first return observation of each calendar year. Outside super a
  rebalance sells overweight parcels and realises CGT; inside
  super it is an untaxed unit switch, and the fund's own trading is the
  realised-gains assumption below.
* Every outside sale (spending, tax, rebalancing) identifies the parcels it
  sells, as the ATO allows when records show which units were sold: within
  each asset, the parcel with the lowest taxable gain per dollar of proceeds
  goes first, so losses before gains and high-cost parcels before old cheap
  ones. A discountable gain counts at half. This is chosen sale by sale; it
  does not plan sales across years.
* Salary is paid gross. Income tax is assessed at 30 June and settled on a
  configurable later date. With ``payg_withholding`` each payday withholds a
  26th of the estimated tax on a full year's salary, and the settlement pays
  or refunds only the balance. Tax that no
  account can fund is recorded as unpaid (``tax_unpaid``) and the run
  continues; ATO payment plans and the general interest charge are not
  modelled.
* With ``age_pension``, the single Age Pension is paid into cash every
  fortnight from a fortnight after Age Pension age, means-tested on the
  previous close's balances (``rules/au/age_pension.py``). Its taxable part is
  assessable income, and each income year in which the person reaches Age
  Pension age is assessed with SAPTO. Without it, a ledger that reaches Age
  Pension age stops with ``UnsupportedRule``.
* Super funds realise ``super_realised_gains`` of each account's
  accumulated unrealised gain every 30 June (an assumed turnover; 0 realises
  nothing). Each account tracks an aggregate cost base: purchases add to it,
  sales and transfers move it pro rata, and realised gains are added to it.
  Accumulation gains are taxed at 15% after the one-third complying-fund
  discount; pension-phase gains are exempt.
* Division 296 tax is assessed each 30 June on the year's super earnings
  (distributions, franking credits and realised gains after the one-third
  discount, in accumulation and pension; the gains scaled by the transitional
  factor; contributions excluded) when the total super balance is above the
  large balance threshold. It is released from super on
  30 September 15 months after the income year ends (30 September 2028 for
  2026-27): an assumed date, as the ATO requests fund reports from the April
  after the following 30 June and tax is due 84 days after its notice.
* With ``mortgage``, a home loan accrues interest daily (charged monthly), takes
  a fixed fortnightly repayment before spending, and receives ``extra_share``
  of new investment as redrawable extra repayments. ``total`` is net of the
  amount owed; the Age Pension means test uses assets (docs/methodology/home-loan.md).
  An offset account linked to it, or to an investment property's loan, holds
  spare cash: interest is charged on the loan less the account, which stays the
  household's own cash, in every wealth total and in the means test (ADRs 0074
  and 0076).
* With ``home``, the home's running costs are paid monthly before spending and
  its value grows monthly; the home is in no wealth total (``home_value`` column).
* With ``investment_property``, rent arrives monthly, running costs and a
  second loan's repayments are paid before spending, the value grows at a fixed
  monthly rate, and net rent is taxed with losses quarantined unless they may
  offset other income. ``total`` includes the property's equity; ``spendable``
  (which spending rules use) leaves it out (docs/methodology/investment-property.md).
* With ``partner`` the ledger follows a couple who share one cash account and
  their spending (docs/methodology/couples.md, ADR 0070). Each has their own
  pay, super, pension, tax return and outside portfolio, and there may be a
  joint portfolio taxed half each. Tax, the Age Pension and the family Medicare
  rules are the couple's. A single person is a list of one member and one
  portfolio, and every step runs over those lists.
"""

from copy import copy
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from math import isfinite
from operator import itemgetter

import numpy as np
import pandas as pd

from financial_simulations.dates import as_date
from financial_simulations.markets.path import MarketPath
from financial_simulations.rules.au.age_pension import apply_work_bonus, couple_rate, fortnightly_rate
from financial_simulations.rules.au.parameters import RuleSet, UnsupportedRule, financial_year_of
from financial_simulations.rules.au.superannuation import (
    TransferBalanceAccount, access_date, add_business_days, age_on, apply_concessional, apply_non_concessional, birthday,
    accumulation_earnings_tax, concessional_cap, division_296_tax, minimum_pension_payment, require_tax_free_benefits,
    super_guarantee, voluntary_contribution_deadline)
from financial_simulations.rules.au.tax import (CapitalGainEvent, IncomeYear, assess, assess_couple, checked_event,
                                             indexation_for_quarters, twelve_month_anniversary)


TOLERANCE = 1e-6


def _money(value, name, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"{name} must be a finite {'positive' if positive else 'nonnegative'} amount.")
    return float(value)


def _weights(weights, assets, name):
    if set(weights) - set(assets) or not weights or abs(sum(weights.values()) - 1) > 1e-10 or min(weights.values()) < 0:
        raise ValueError(f"{name} must be nonnegative weights over path assets summing to one.")
    return {a: float(weights.get(a, 0.0)) for a in assets}


@dataclass(frozen=True)
class AssetIncome:
    """Assumed income split of an asset's total return (estimated mode)."""

    annual_yield: float = 0.0
    franked_fraction: float = 0.0
    company_tax_rate: float = 0.30

    def __post_init__(self):
        if not 0 <= self.annual_yield < 1 or not 0 <= self.franked_fraction <= 1 or not 0 < self.company_tax_rate < 1:
            raise ValueError("Yield must be in [0, 1), franked fraction in [0, 1] and company tax rate in (0, 1).")


@dataclass(frozen=True)
class Parcel:
    """A CGT parcel. ``reform_value`` is its market value just before 1 July 2027, if held then."""

    asset: str
    units: float
    cost_base: float
    acquired: date
    reform_value: float | None = None

    def __post_init__(self):
        object.__setattr__(self, "acquired", as_date(self.acquired))
        _money(self.units, "Parcel units", positive=True)
        _money(self.cost_base, "Parcel cost base")
        if self.reform_value is not None:
            _money(self.reform_value, "Parcel 1 July 2027 market value")


@dataclass(frozen=True)
class Person:
    """One person. ``homeowner`` and ``other_assets`` (assessable assets outside the ledger, such as cars and
    contents, in nominal dollars) are used only by the Age Pension assets test."""

    born: date
    retirement_date: date | None = None
    private_hospital_cover: bool = True
    homeowner: bool = True
    other_assets: float = 0.0

    def __post_init__(self):
        object.__setattr__(self, "born", as_date(self.born))
        _money(self.other_assets, "Other assessable assets")
        if self.retirement_date is not None:
            object.__setattr__(self, "retirement_date", as_date(self.retirement_date))


@dataclass(frozen=True)
class Employment:
    """Fortnightly gross salary until the retirement date; salary sacrifice is per payday.

    ``annual_growth`` raises salary and salary sacrifice together each 1 July (the same whole financial years as
    spending growth), so sacrifice stays the same share of pay. 0 keeps both constant in nominal dollars.
    """

    annual_salary: float
    first_payday: date
    salary_sacrifice_per_payday: float = 0.0
    contribution_lag_business_days: int = 7
    annual_growth: float = 0.0

    def __post_init__(self):
        object.__setattr__(self, "first_payday", as_date(self.first_payday))
        _money(self.annual_salary, "Annual salary")
        _money(self.salary_sacrifice_per_payday, "Salary sacrifice")
        if self.salary_sacrifice_per_payday > self.annual_salary / 26:
            raise ValueError("Salary sacrifice cannot exceed the gross payday salary.")
        if not -0.5 < self.annual_growth < 1:
            raise ValueError("Salary growth must be an annual rate between -50% and 100%.")

    def factor(self, start, day):
        """Salary growth multiplier for the financial year containing ``day``."""
        return (1 + self.annual_growth) ** _years_since(start, day)


@dataclass(frozen=True)
class Pension:
    """Move ``amount`` into an account-based pension; None moves the whole balance up to the transfer balance cap."""

    commence: date
    amount: float | None = None

    def __post_init__(self):
        object.__setattr__(self, "commence", as_date(self.commence))
        if self.amount is not None:
            _money(self.amount, "Pension transfer", positive=True)


@dataclass(frozen=True)
class SpendingRule:
    """How retirement spending is set and how it responds to the portfolio.

    ``start_rate``, when given, sets retirement spending on the first spending date on or after the retirement date
    to ``start_rate`` times total wealth that day (the previous close). The scheduled amount then grows at the spending
    growth rate from there. None keeps the dollar schedule and, for a rule, measures the starting rate on the first
    1 July review instead.

    Each 1 July after retirement a rule reviews spending against total wealth:

    ``fixed``: no review; the scheduled amount is paid whatever markets do.
    ``guyton_klinger``: Guyton and Klinger (2006) guardrails on the withdrawal rate (spending / total wealth). Skip
    that year's growth step after a losing year if the rate is above the start, then cut spending by ``step`` if the
    rate is more than ``band`` above the start, or raise it by ``step`` if more than ``band`` below.
    ``vanguard``: Vanguard's dynamic spending rule. Aim for the starting rate times current wealth, but limit the
    change from last year's amount (after the spending growth step) to ``+ceiling`` and ``-floor``.
    ``percent``: spend the starting rate times current wealth each year.

    ``minimum`` and ``maximum`` (opening-year dollars, grown at ``bound_growth``, or the spending growth when None)
    bound every rule's amount; 0 means none. The minimum wins if they cross.
    """

    kind: str = "fixed"
    band: float = 0.20
    step: float = 0.10
    ceiling: float = 0.05
    floor: float = 0.025
    minimum: float = 0.0
    maximum: float = 0.0
    start_rate: float | None = None
    bound_growth: float | None = None

    def __post_init__(self):
        if self.kind not in ("fixed", "guyton_klinger", "vanguard", "percent"):
            raise ValueError("Spending rule must be fixed, guyton_klinger, vanguard or percent.")
        for name in ("band", "step", "ceiling", "floor"):
            if not 0 <= getattr(self, name) < 1:
                raise ValueError(f"Spending rule {name} must be a fraction between 0 and 1.")
        if self.start_rate is not None and not 0 < self.start_rate < 1:
            raise ValueError("Starting withdrawal rate must be a fraction between 0 and 1.")
        _money(self.minimum, "Minimum spending")
        _money(self.maximum, "Maximum spending")


@dataclass(frozen=True)
class Mortgage:
    """A principal-and-interest home loan (owner-occupied, so its interest is not deductible).

    Interest accrues daily at ``annual_rate / 365`` on the balance and is added to the balance on the last day of
    each month. The required repayment is the fortnightly annuity that clears ``balance`` in ``years`` at
    ``annual_rate``; it is paid every 14 days from ``first_repayment`` until nothing is owed. ``extra_share`` of every
    dollar that would otherwise be invested outside super is paid off the loan instead, shortening its life.
    """

    balance: float
    annual_rate: float
    years: float
    first_repayment: date
    extra_share: float = 0.0
    # Fortnights of interest-only repayments (``balance * annual_rate / 26``) before the annuity starts; the annuity then
    # clears the balance over the rest of ``years``.
    interest_only_years: float = 0.0
    # An offset account linked to the loan (ADR 0074): what it holds on the opening date, and the share of what would be
    # invested outside super that goes into it instead, until it holds as much as is owed. With neither there is none.
    offset_balance: float = 0.0
    offset_share: float = 0.0
    # From retirement (the first of a couple's), leave the account against the loan: it then pays only what no other money
    # can. Otherwise it goes on paying bills as soon as cash runs out, as it does until then.
    keep_offset: bool = False

    def __post_init__(self):
        object.__setattr__(self, "first_repayment", as_date(self.first_repayment))
        _money(self.balance, "Mortgage balance")
        if not 0 <= self.annual_rate < 1:
            raise ValueError("Mortgage interest rate must be an annual rate between 0% and 100%.")
        if not 0 < self.years <= 50:
            raise ValueError("Mortgage term must be more than 0 and at most 50 years.")
        if not 0 <= self.extra_share <= 1:
            raise ValueError("The share of savings paid off the mortgage must be between 0 and 1.")
        _money(self.offset_balance, "Offset account balance")
        if not 0 <= self.offset_share <= 1 or self.offset_share + self.extra_share > 1 + 1e-9:
            raise ValueError("The share of savings put in the offset account must be between 0 and 1, and with the share "
                             "paid off the mortgage no more than 1.")
        if not 0 <= self.interest_only_years or round(self.interest_only_years * 26) >= round(self.years * 26):
            raise ValueError("Interest-only years must be nonnegative and shorter than the loan term.")

    @property
    def has_offset(self) -> bool:
        return self.offset_balance > 0 or self.offset_share > 0

    @property
    def interest_only_fortnights(self) -> int:
        return round(self.interest_only_years * 26)

    @property
    def interest_only_repayment(self) -> float:
        """Fortnightly repayment during the interest-only period: a fortnight's interest on the opening balance."""
        return self.balance * self.annual_rate / 26

    @property
    def repayment(self) -> float:
        """Required fortnightly principal-and-interest repayment: the annuity over the fortnights left after any
        interest-only period (``round(years * 26)`` less the interest-only fortnights)."""
        n = max(1, round(self.years * 26) - self.interest_only_fortnights)
        r = self.annual_rate / 26
        return self.balance / n if r == 0 else self.balance * r / (1 - (1 + r) ** -n)


@dataclass(frozen=True)
class Home:
    """The home the person lives in, when its value is entered (docs/methodology/home-loan.md).

    ``value`` grows by ``(1 + growth) ** (1 / 12)`` on the last day of each month. Running costs (repairs, council
    rates, insurance) of ``running_costs`` of the value a year fall due on the first of each month and are paid before
    spending, so spending rules never cut them. The home is not in ``total`` or ``spendable`` wealth, and the Age
    Pension assets test exempts it.
    """

    value: float
    running_costs: float = 0.01
    growth: float = 0.04

    def __post_init__(self):
        _money(self.value, "Home value", positive=True)
        if not 0 <= self.running_costs < 1:
            raise ValueError("Home running costs must be a share of value below 1.")
        if not -0.5 < self.growth < 1:
            raise ValueError("Home value growth must be an annual rate between -50% and 100%.")


@dataclass(frozen=True)
class InvestmentProperty:
    """A residential property let to tenants, with an optional loan (docs/methodology/investment-property.md).

    ``value`` grows by ``(1 + growth) ** (1 / 12)`` on the last day of each month: a fixed assumption, the same on every
    market path. Rent of ``weekly_rent * 52 / 12 * rent_kept`` (``rent_kept`` allows for vacancy and management) is
    received on the first of each month and rises by ``rent_growth`` each 1 July. Running costs (repairs, council rates,
    insurance, strata, land tax) are ``running_costs`` of the value a year, due on the first of each month. Interest,
    running costs and rent are taxed each year; a net loss reduces other income only with
    ``losses_offset_other_income``, and is otherwise carried forward against later rental income.
    """

    value: float
    weekly_rent: float
    loan: Mortgage | None = None
    growth: float = 0.04
    running_costs: float = 0.015
    rent_kept: float = 0.90
    rent_growth: float = 0.0
    losses_offset_other_income: bool = False
    # The share the person owns; a partner owns the rest. It splits the taxable rent, interest, costs and losses.
    owned_share: float = 1.0
    # The day the person moves in, or None. From then it is their home: rent stops, its loan becomes the home loan, its
    # running costs are ``home_running_costs`` of the value and it leaves every wealth total, like any home.
    move_in: date | None = None
    home_running_costs: float = 0.01

    def __post_init__(self):
        if self.move_in is not None:
            object.__setattr__(self, "move_in", as_date(self.move_in))
        if not 0 <= self.home_running_costs < 1:
            raise ValueError("Home running costs must be a share of value below 1.")
        _money(self.value, "Property value", positive=True)
        _money(self.weekly_rent, "Weekly rent")
        if not -0.5 < self.growth < 1 or not -0.5 < self.rent_growth < 1:
            raise ValueError("Property value and rent growth must be annual rates between -50% and 100%.")
        if not 0 <= self.running_costs < 1 or not 0 <= self.rent_kept <= 1:
            raise ValueError("Running costs must be a share of value below 1 and rent kept a share between 0 and 1.")
        if self.loan is not None and self.loan.extra_share:
            raise ValueError("Extra repayments are modelled on the home loan only.")
        if not 0 <= self.owned_share <= 1:
            raise ValueError("The share of the property owned must be between 0 and 1.")


@dataclass(frozen=True)
class OpeningYear:
    """The opening position for the financial year a run starts in: activity from 1 July to the day before the
    start, and amounts in flight. Amounts are AUD.

    A run that starts after 1 July must supply one; ``OpeningYear()`` states that nothing relevant happened earlier
    in the year. The fund's tax on earlier income is taken as already reflected in the opening super balance.
    """

    labour_income: float = 0.0  # salary received, after salary sacrifice
    salary_sacrifice: float = 0.0
    payg_withheld: float = 0.0
    concessional_contributions: float = 0.0  # received by the fund this year (SG and sacrifice)
    non_concessional_contributions: float = 0.0
    interest: float = 0.0
    unfranked_dividends: float = 0.0
    franked_dividends: float = 0.0  # cash received
    franking_credits: float = 0.0
    other_assessable_income: float = 0.0
    capital_events: tuple[CapitalGainEvent, ...] = ()
    age_pension: float = 0.0
    age_pension_taxable: float = 0.0
    # Employer contributions earned before the start that the fund receives on or after it: (date, amount, sacrifice).
    pending_contributions: tuple[tuple[date, float, float], ...] = ()
    # Assessed tax not yet settled, such as last year's return: (due date, amount, financial year); negative is a refund.
    tax_due: tuple[tuple[date, float, str], ...] = ()

    def __post_init__(self):
        for name in ("labour_income", "salary_sacrifice", "payg_withheld", "concessional_contributions",
                     "non_concessional_contributions", "interest", "unfranked_dividends", "franked_dividends",
                     "franking_credits", "other_assessable_income", "age_pension", "age_pension_taxable"):
            _money(getattr(self, name), name.replace("_", " ").capitalize())
        object.__setattr__(self, "capital_events", tuple(self.capital_events))
        object.__setattr__(self, "pending_contributions", tuple((as_date(d), float(a), float(s))
                                                                for d, a, s in self.pending_contributions))
        object.__setattr__(self, "tax_due", tuple((as_date(d), float(a), str(fy)) for d, a, fy in self.tax_due))


@dataclass(frozen=True)
class Partner:
    """The second person of a couple and what is held in their own name (docs/methodology/couples.md).

    The fields mean what the same fields of ``LedgerScenario`` mean for the first person. Cash, the buffer, loans,
    property, the home and spending are the household's and stay on the scenario, as do the home ownership and other
    assessable assets on the first ``Person``. ``outside_contribution_per_payday`` counts only when the scenario's
    own is given (fixed saving).
    """

    person: Person
    outside_parcels: tuple[Parcel, ...] = ()
    outside_weights: dict = field(default_factory=dict)
    outside_rebalance: bool = False
    outside_contribution_per_payday: float = 0.0
    super_units: dict = field(default_factory=dict)
    super_weights: dict = field(default_factory=dict)
    super_rebalance: bool = False
    employment: Employment | None = None
    non_concessional: tuple[tuple[date, float], ...] = ()
    pension: Pension | None = None
    tsb_prior_30_june: float | None = None
    unused_concessional: dict = field(default_factory=dict)
    capital_losses_brought_forward: float = 0.0
    opening_year: OpeningYear | None = None
    work_bonus_balance: float = 0.0


@dataclass(frozen=True)
class JointPortfolio:
    """Investments outside super in both names: each distribution and capital gain is taxed half to each person.

    ``saving_share`` of the spare cash the two people bring in is invested here instead of in their own portfolios;
    with fixed saving ``contribution_per_payday`` is invested here instead, on the first person's paydays while they
    work and the second's after that.
    """

    parcels: tuple[Parcel, ...] = ()
    weights: dict = field(default_factory=dict)
    rebalance: bool = False
    contribution_per_payday: float = 0.0
    saving_share: float = 0.0

    def __post_init__(self):
        _money(self.contribution_per_payday, "Joint contribution")
        if not 0 <= self.saving_share <= 1:
            raise ValueError("The share of savings going to the joint portfolio must be between 0 and 1.")


@dataclass(frozen=True)
class LedgerScenario:
    person: Person
    outside_cash: float = 0.0
    outside_parcels: tuple[Parcel, ...] = ()
    outside_weights: dict = field(default_factory=dict)
    cash_buffer: float = 0.0
    super_units: dict = field(default_factory=dict)
    super_weights: dict = field(default_factory=dict)
    income: dict = field(default_factory=dict)
    employment: Employment | None = None
    annual_spending: float = 0.0
    spending_growth: float = 0.0
    non_concessional: tuple[tuple[date, float], ...] = ()
    pension: Pension | None = None
    tax_settlement_month_day: tuple[int, int] = (10, 31)
    tsb_prior_30_june: float | None = None
    unused_concessional: dict = field(default_factory=dict)
    capital_losses_brought_forward: float = 0.0
    outside_rebalance: bool = False
    super_rebalance: bool = False
    # None invests all cash above the buffer; an amount invests only that much on each payday until retirement,
    # after which all cash above the buffer is invested.
    outside_contribution_per_payday: float | None = None
    outside_contribution_growth: float = 0.0  # applied each 1 July, like spending growth
    cash_interest: float = 0.0  # annual effective rate on outside cash, credited daily and taxed as interest
    payg_withholding: bool = False
    retirement_spending: float | None = None  # annual spending from the retirement date (same base year), if different
    spending_rule: SpendingRule = field(default_factory=SpendingRule)
    age_pension: bool = False  # pay the means-tested Age Pension and assess SAPTO from Age Pension age
    super_realised_gains: float = 0.0  # share of each super account's unrealised gain the fund realises each 30 June
    # Last calendar day accounted for; None ends on the last market observation. Days after it carry the last
    # close (no return is invented), so a horizon ending on a weekend 30 June is still assessed.
    end_date: date | None = None
    opening_year: OpeningYear | None = None  # required when the run starts after 1 July
    # Work Bonus bank of a person already receiving the Age Pension at the start; a person whose first payment falls
    # in the run starts with the legislated starting credit instead.
    work_bonus_balance: float = 0.0
    # Home loan, or None. ``total`` wealth is net of what is owed on it; the Age Pension tests use assets alone.
    mortgage: Mortgage | None = None
    # An investment property, or None. Its equity counts in ``total`` but not in ``spendable``, the wealth spending
    # rules use.
    investment_property: InvestmentProperty | None = None
    # The home's value and running costs, or None (its costs are then inside spending). Not part of any wealth total.
    home: Home | None = None
    # Rent the person pays for the home they live in, weekly in opening-year dollars, rising by ``rent_paid_growth``
    # each 1 July. Paid monthly before spending; it stops when they move into their investment property.
    rent_paid_weekly: float = 0.0
    rent_paid_growth: float = 0.0
    # A couple (docs/methodology/couples.md): the second person, any joint portfolio, and annual spending from the
    # first retirement until the second (same base year and growth; None keeps ``annual_spending``).
    partner: Partner | None = None
    joint: JointPortfolio | None = None
    one_retired_spending: float | None = None
    # Spare cash is invested only once it exceeds this amount; 0 invests any amount. Without a minimum the interest on
    # cash buys a few cents on most trading days, and every purchase is a parcel to rank at each later sale.
    minimum_investment: float = 0.0


class _Loan:
    """Running state of a loan: interest accrues daily, is charged on each month's last day, and repayments clear
    accrued interest first. ``redraw`` is extra repaid and not yet drawn back. ``offset`` is what a linked offset
    account holds, on which no interest is charged, and ``to_return`` what bills have taken from that account while
    someone works and spare cash has not yet put back. ``account`` is what events call the offset account, empty when
    the loan has none, and ``unpaid`` the interest that no repayment has covered yet."""

    def __init__(self, terms: Mortgage | None, start: date, end: date, account: str = ""):
        self.terms = terms
        self.balance = terms.balance if terms else 0.0
        self.offset = terms.offset_balance if terms else 0.0
        self.account = account if terms and terms.has_offset else ""
        if self.account and terms.balance <= 0:
            raise ValueError("An offset account needs a loan to be linked to.")
        self.accrued = self.redraw = self.due = self.to_return = self.unpaid = 0.0
        self.daily_rate = terms.annual_rate / 365 if terms else 0.0
        self.annuity_from = terms.first_repayment + timedelta(days=14 * terms.interest_only_fortnights) if terms else start
        self.days: dict = {}  # repayment day -> scheduled amount
        if terms and terms.balance > 0:
            if terms.first_repayment < start:
                raise ValueError("The first loan repayment must fall on or after the opening date.")
            day, n = terms.first_repayment, 0
            while day <= end:
                self.days[day] = terms.interest_only_repayment if n < terms.interest_only_fortnights else terms.repayment
                day += timedelta(days=14)
                n += 1

    def owed(self) -> float:
        return self.balance + self.accrued

    def accrue(self) -> float:
        """One calendar day's interest on the previous close's balance, less what the offset account then held."""
        bearing = self.balance - self.offset
        charge = bearing * self.daily_rate if bearing > 0 else 0.0
        self.accrued += charge
        self.unpaid += charge
        return charge

    def room(self) -> float:
        """What is owed and not offset: all of it without an offset account."""
        return self.balance + self.accrued - self.offset

    def scheduled(self, day: date) -> float:
        """The repayment that falls due on a day of ``days``. In interest-only years it is a fixed amount, about a
        fortnight's interest on the whole loan; with an offset account it is the interest charged, which is less."""
        return min(self.days[day], self.unpaid) if self.account and day < self.annuity_from else self.days[day]

    def saved(self) -> float:
        """The interest the offset account saves on one calendar day."""
        return max(0.0, min(self.balance, self.offset)) * self.daily_rate

    def reduce(self, amount: float) -> None:
        self.unpaid = max(0.0, self.unpaid - amount)
        against_interest = min(amount, self.accrued)
        self.accrued -= against_interest
        self.balance -= amount - against_interest
        if self.balance < TOLERANCE and self.accrued < TOLERANCE:
            # Repaid in full: the loan closes, and with it the redraw.
            self.balance = self.accrued = self.redraw = self.unpaid = 0.0

    def charge_month(self) -> None:
        self.balance += self.accrued
        self.accrued = 0.0


# Whose money a couple's column, event or record is about; "household" where it is neither one's own.
OWNERS = ("you", "partner", "joint")


class _Member:
    """One person: what the scenario says about them, and their super, pension and tax year as the run goes on."""

    # The running state, which a snapshot copies. Everything else follows from the scenario and is set up again.
    RUNNING = ("acc", "pen", "cost", "tba", "pension_minimum", "pension_paid", "fy", "tsb_prior", "unused", "losses_bf",
               "period", "nonconcessional", "work_bonus", "carried", "acc_value", "pen_value")

    def __init__(self, held, index: int, assets, prices: dict, rules: RuleSet, start: date, end: date):
        self.index, self.name = index, OWNERS[index]
        self.person, self.employment, self.schedule, self.opening = (held.person, held.employment, held.pension,
                                                                     held.opening_year)
        self.super_rebalance, self.work_bonus_opening = held.super_rebalance, held.work_bonus_balance
        if set(held.super_units) - set(assets) or any(not 0 <= u < float("inf") for u in held.super_units.values()):
            raise ValueError("Super units must be nonnegative and over path assets.")
        self.super_weights = _default_weights(held.super_weights, held.super_units, assets, "Super weights")
        born, retires = self.person.born, self.person.retirement_date
        self.pension_age_day = birthday(born, rules["age_pension_age"])
        self.access = access_date(born, rules, retires)
        self.voluntary_deadline = voluntary_contribution_deadline(born)
        self.paydays = set()
        if self.employment:
            payday = self.employment.first_payday
            while payday <= end and (retires is None or payday < retires):
                if payday >= start:
                    self.paydays.add(payday)
                payday += timedelta(days=14)
        self.acc = {a: float(held.super_units.get(a, 0.0)) for a in assets}  # units in accumulation
        self.pen = {a: 0.0 for a in assets}  # units in the account-based pension
        # Aggregate cost base of each super account; the opening balance is taken to carry no accrued gain.
        self.cost = {"accumulation": _value(self.acc, prices), "pension": 0.0}
        self.tba = None
        self.pension_minimum = self.pension_paid = 0.0
        self.fy = {}
        self.tsb_prior = _value(self.acc, prices) if held.tsb_prior_30_june is None else held.tsb_prior_30_june
        self.unused, self.losses_bf, self.period = (dict(held.unused_concessional),
                                                    float(held.capital_losses_brought_forward), None)
        self.nonconcessional = {}
        for when, amount in held.non_concessional:
            self.nonconcessional.setdefault(as_date(when), 0.0)
            self.nonconcessional[as_date(when)] += _money(amount, "Non-concessional contribution", positive=True)
        self.work_bonus = {"balance": 0.0, "earned": 0.0, "started": False}
        self.carried = 0.0  # rental loss carried forward under quarantining (nominal dollars)
        self.acc_value = self.pen_value = 0.0

    def running(self) -> dict:
        """An independent copy of the running state. Tax events are never changed once made, so they are shared."""
        out = {name: getattr(self, name) for name in self.RUNNING}
        for name in ("acc", "pen", "cost", "unused", "nonconcessional", "work_bonus"):
            out[name] = dict(out[name])
        out["fy"] = {**self.fy, "events": list(self.fy["events"])}
        return out


class _Portfolio:
    """Investments outside super in one name or in both: their mix, and their parcels and units as the run goes on."""

    RUNNING = ("parcels", "units", "value", "saving_due", "inflow")

    def __init__(self, name: str, parcels, weights: dict, rebalance: bool, owners, assets):
        self.name, self.rebalance = name, rebalance
        self.owners = owners  # ((member number, share of the income and gains), ...)
        self.parcels = list(parcels)
        self.units = {a: sum(p.units for p in parcels if p.asset == a) for a in assets}
        # Without explicit weights, new money follows the opening holdings (opening unit prices are 1).
        self.weights = _default_weights(weights, self.units, assets, "Outside weights")
        self.value = 0.0
        self.saving_due = 0.0  # scheduled saving waiting for the next observation
        self.inflow = 0.0  # a couple's cash from this portfolio or its owner since spare cash was last invested
        # The parcels again as arrays, one column per parcel in the order of ``parcels``, so that a sale ranks and
        # totals them without visiting each in Python (ADR 0062). The parcels stay the record: every amount in a sale
        # is still calculated from the parcel sold. ``book["of"]`` is the list the arrays describe.
        self.book = {"of": None, "count": 0}

    def running(self) -> dict:
        out = {name: getattr(self, name) for name in self.RUNNING}
        return {**out, "parcels": list(self.parcels), "units": dict(self.units)}


@dataclass
class _State:
    cash: float
    prices: dict
    liabilities: list = field(default_factory=list)
    division_296: list = field(default_factory=list)  # assessed Division 296 tax awaiting release from super
    pending: list = field(default_factory=list)  # employer contributions in flight: (date, amount, sacrifice, member)


@dataclass(frozen=True)
class WealthTarget:
    """Retire on the day after wealth first closes at or above a target (ADR 0063).

    ``amount`` is in dollars of the run's first day. On a later day the target is ``amount`` times
    ``(1 + growth) ** (days since the first day / 365.25)``, so with ``growth`` set to the inflation assumption it
    keeps its buying power. ``measure`` names the daily column compared with it: ``total`` or ``spendable``.
    ``earliest`` is the first date retirement may fall on. The person's own ``retirement_date`` stays the latest
    date: with a target it is when they retire if the target has not been reached.
    """

    amount: float
    growth: float = 0.0
    measure: str = "total"
    earliest: date | None = None

    def __post_init__(self):
        _money(self.amount, "The wealth target", positive=True)
        if self.measure not in ("total", "spendable"):
            raise ValueError("A wealth target is measured on total or spendable wealth.")
        if not -1 < self.growth < 1:
            raise ValueError("The wealth target's yearly growth must be between -100% and 100%.")
        if self.earliest is not None:
            object.__setattr__(self, "earliest", as_date(self.earliest))


@dataclass(frozen=True)
class LedgerResult:
    daily: pd.DataFrame
    events: pd.DataFrame
    annual: list
    outstanding: dict
    # The scenario's retirement date. With a wealth target it is the date the run arrived at.
    retirement_date: date | None = None
    # A couple's second person: their own yearly records, as ``annual`` holds the first person's (with the
    # household's spending and shortfall), and their retirement date.
    partner_annual: list | None = None
    partner_retirement_date: date | None = None
    # The day from which nobody in a couple works: the later retirement of whoever has pay.
    couple_retired: date | None = None

    @property
    def household_retired(self) -> date | None:
        """The day from which nobody in the household works: the person's date, or a couple's ``couple_retired``."""
        return self.retirement_date if self.partner_annual is None else self.couple_retired


def _rest_of(parcel: Parcel, fraction: float, cost: float) -> Parcel:
    """What is left of a parcel after ``fraction`` of it, with ``cost`` of its cost base, is sold. The numbers follow from a
    parcel already checked, so they are not checked again: a run makes thousands of these."""
    rest = object.__new__(Parcel)
    rest.__dict__.update(asset=parcel.asset, units=parcel.units * (1 - fraction), cost_base=parcel.cost_base - cost,
                         acquired=parcel.acquired,
                         reform_value=None if parcel.reform_value is None else parcel.reform_value * (1 - fraction))
    return rest


def _month_end(day):
    return date(day.year + day.month // 12, day.month % 12 + 1, 1) - timedelta(days=1)


def _period_closes(dates, months, through):
    """Last observation of each calendar period of ``months`` months that ends by ``through``.

    A period cut off by the horizon has no close, so identical path prefixes give identical histories.
    """
    last = {}
    for d in dates:
        last[(d.year, (d.month - 1) // months)] = d
    return {d for d in last.values() if _month_end(date(d.year, (d.month - 1) // months * months + months, 1)) <= through}


def _value(units, prices):
    # A plain left-to-right sum: built-in sum() compensates float rounding (Python 3.12+), which changes results.
    total = 0.0
    for asset, held in units.items():
        if held:
            total += held * prices[asset]
    return total


def _held(scenario: LedgerScenario) -> tuple:
    """What each person holds: the scenario itself for the first person, then the partner's fields."""
    return (scenario,) if scenario.partner is None else (scenario, scenario.partner)


def _retirements(scenario: LedgerScenario) -> list:
    """The retirement dates that decide when the household retires: one person's, or those of a couple's earners.

    A partner without pay does not keep the household working, whatever their own date (which still decides when
    their super can be reached). When neither has pay, both dates count.
    """
    held = _held(scenario)
    earning = [each for each in held if each.employment is not None and each.employment.annual_salary > 0]
    return [each.person.retirement_date for each in (earning if len(held) > 1 and earning else held)]


def _household_retired(scenario: LedgerScenario) -> date | None:
    """The day from which nobody works, or None when someone never retires: the later of a couple's dates."""
    dates = _retirements(scenario)
    return None if None in dates else max(dates)


def run_ledger(path: MarketPath, scenario: LedgerScenario, rules_by_year: dict) -> LedgerResult:
    """Run the daily ledger; unsupported rules or missing rule years raise ``UnsupportedRule``."""
    return _run(path, scenario, rules_by_year)


def run_ledger_branches(path: MarketPath, scenarios, rules_by_year: dict, *, target: WealthTarget | dict | None = None,
                        retiring=None) -> list:
    """Run scenarios that differ only in their spending rule, calculating the days before retirement once.

    A spending rule is first used on the retirement date (a couple's later one), so until then every scenario's ledger
    is the same. The first scenario runs in full and its state at the start of the retirement date is kept; each other
    scenario continues from a copy of that state. Every result equals ``run_ledger`` for that scenario. Returns one
    entry per scenario, in order: its ``LedgerResult``, or the ``UnsupportedRule`` its run raised.

    With ``target`` (ADR 0063) the first scenario runs until wealth closes at or above the target on a day in the
    target's window. The retirement date is then the next day: ``retiring(day)`` must return the scenarios for that
    retirement date, in the same order, and each continues from the state at the start of that day. Its result
    equals ``run_ledger`` for the scenario ``retiring`` returned, because a ledger's days before retirement do not
    depend on the date retirement falls on. When the target is not reached, the scenarios run as given.

    For a couple ``target`` maps a member's number (0 or 1) to that person's target, and ``retiring`` is given the
    dates found so far, by member number. Each target is compared with the household's wealth. When one is reached that
    person retires, and the run continues from the kept state with the other's target still waiting (ADR 0070).
    """
    scenarios = list(scenarios)

    def alike(group):
        return all(replace(scenario, spending_rule=group[0].spending_rule) == group[0] for scenario in group[1:])

    if not alike(scenarios):
        raise ValueError("Branched scenarios may differ only in their spending rule.")
    each_person = isinstance(target, dict)
    waiting = {} if target is None else dict(target) if each_person else {0: target}
    if waiting and retiring is None:
        raise ValueError("A wealth target needs the scenarios for the retirement date it arrives at.")
    found, reached_at, branch, results = {}, None, None, []
    while waiting:
        kept = []
        try:
            outcome = _run(path, scenarios[0], rules_by_year, snapshot_on=_household_retired(scenarios[0]), keep=kept,
                           targets=waiting, resume=reached_at)
        except UnsupportedRule as exc:
            if not kept:
                return [exc for _ in scenarios]  # before any retirement date, so the same for every scenario
            outcome = exc
        if outcome is not None:  # no target was reached: this is the first scenario's result
            results, branch = [outcome], kept[0] if kept else None
            break
        # A target was reached: whoever it retires does so the day after, and every scenario continues from there.
        reached_at = kept[0]
        found.update({who: reached_at.day for who in reached_at.reached})
        waiting = {who: goal for who, goal in waiting.items() if who not in found}
        count, scenarios = len(scenarios), list(retiring(dict(found) if each_person else reached_at.day))
        if (len(scenarios) != count or not alike(scenarios)
                or any(_held(scenario)[who].person.retirement_date != day for scenario in scenarios
                       for who, day in found.items())):
            raise ValueError("The scenarios for a retirement date must retire on it and differ only in their "
                             "spending rule.")
        if _household_retired(scenarios[0]) == reached_at.day:  # the last retirement: the strategies part here
            branch = reached_at
            break
    for number in range(len(results) + 1, len(scenarios) + 1):
        scenario = scenarios[number - 1]
        try:
            if branch is not None:
                results.append(_run(path, scenario, rules_by_year, resume=branch))
            else:
                # The state is kept only while another scenario is still to run. When the retirement date is outside
                # the run, or a run stops before it, there is nothing to keep and each scenario runs in full.
                kept = [] if number < len(scenarios) else None
                results.append(_run(path, scenario, rules_by_year, snapshot_on=_household_retired(scenario), keep=kept,
                                    resume=reached_at))
                branch = kept[0] if kept else None
        except UnsupportedRule as exc:
            results.append(exc)
            branch = kept[0] if branch is None and kept else branch
    return results


@dataclass(frozen=True)
class _Snapshot:
    """A ledger's whole running state at the start of day ``index``, for ``run_ledger_branches``."""

    index: int
    day: date
    parts: dict
    reached: tuple = ()  # the members whose wealth target was reached at the previous close


def _copy_parts(parts: dict) -> dict:
    """An independent copy of a ledger's running state.

    Lists and dictionaries that the run changes are copied; their entries are shared where the run only ever
    replaces them (parcels, logged events, yearly records, rule sets).
    """
    state = parts["state"]
    out = dict(parts)
    out["state"] = _State(state.cash, dict(state.prices), [dict(item) for item in state.liabilities],
                          [dict(item) for item in state.division_296], list(state.pending))
    for name in ("home", "prop_loan"):
        out[name] = copy(parts[name])  # the repayment schedule and terms are shared; the balances are not
    # Members and portfolios are kept as their running fields; a run that resumes sets the rest up from its scenario.
    for name in ("members", "portfolios"):
        out[name] = [item.running() if not isinstance(item, dict) else item for item in parts[name]]
    for name in ("tenure", "rule_state"):
        out[name] = dict(parts[name])
    for name in ("events", "annual", "partner_annual", "spending_due"):
        out[name] = list(parts[name])
    out["unpaid_tax"] = [dict(item) for item in parts["unpaid_tax"]]
    out["estate"] = {**parts["estate"], "costs_due": list(parts["estate"]["costs_due"])}
    out["house"] = {**parts["house"], "costs_due": list(parts["house"]["costs_due"]),
                    "rent_due": list(parts["house"]["rent_due"])}
    out["columns"] = {name: list(values) for name, values in parts["columns"].items()}
    out["arrivals"] = set(parts["arrivals"])
    return out


def _restored(item: dict) -> dict:
    """A kept member's or portfolio's running fields, copied so that two runs can start from one snapshot."""
    out = {name: dict(value) if isinstance(value, dict) else list(value) if isinstance(value, list) else value
           for name, value in item.items()}
    if "fy" in out:
        out["fy"]["events"] = list(out["fy"]["events"])
    return out


# The daily frame's columns after the date, in order: balances, then each day's flows, then amounts in transit.
BALANCES = ("is_observation", "cash", "outside_investments", "accumulation", "pension", "mortgage", "property_value",
            "property_loan", "home_value", "home_in_wealth", "total", "spendable", "super_accessible")
FLOWS = ("market_pnl", "salary", "employer_contributions", "contributions_tax", "spending_paid", "shortfall", "tax_paid",
         "tax_unpaid", "fund_tax", "distributions", "pension_payments", "lump_sums", "interest", "age_pension",
         "division_296", "mortgage_interest", "mortgage_repaid", "rent", "property_costs", "property_interest",
         "property_loan_repaid", "property_growth", "home_costs", "home_growth", "rent_paid")
IN_TRANSIT = ("pending_contributions", "tax_liabilities")
# With an offset account on a loan, the frame ends with what the accounts hold together and the interest they saved that
# day, then the investment property loan's own part of both when that loan has one.
OFFSET, PROPERTY_OFFSET = ("offset_account", "interest_saved"), ("property_offset", "property_interest_saved")
# A couple's frame ends with each person's own part of these columns, as ``salary_you`` and ``salary_partner``. The
# joint portfolio has a balance only. The household column is always the sum.
OWN_BALANCES = ("outside_investments", "accumulation", "pension")
OWN_FLOWS = ("salary", "employer_contributions", "contributions_tax", "tax_paid", "fund_tax", "pension_payments", "lump_sums",
             "age_pension", "division_296")


def own_columns(couple: bool = True) -> tuple:
    """The names of a couple's own balance and flow columns, in the frame's order."""
    if not couple:
        return ()
    return (*(f"{name}_{who}" for name in OWN_BALANCES for who in OWNERS if who != "joint" or name == "outside_investments"),
            *(f"{name}_{who}" for name in OWN_FLOWS for who in OWNERS[:2]),
            *(f"super_accessible_{who}" for who in OWNERS[:2]))


def _run(path: MarketPath, scenario: LedgerScenario, rules_by_year: dict, *, every_day: bool = False,
         snapshot_on: date | None = None, keep: list | None = None, resume: _Snapshot | None = None,
         targets: dict | None = None) -> LedgerResult | None:
    """The daily ledger behind ``run_ledger``.

    ``every_day`` runs the full day's code on every calendar day, with no shorter path for quiet days; the result is
    the same (a test compares them). ``snapshot_on`` appends the state at the start of that day to ``keep`` when the
    day falls after the first day of the run; ``resume`` continues from such a state, which may come from a scenario
    with a later retirement date. With ``targets`` (a wealth target by member number), the run stops at the first close
    at or above one of them in its window: the state at the start of the next day is appended to ``keep``, with the
    members it retires, and ``None`` is returned.
    """
    if targets and keep is None:
        raise ValueError("A run to a wealth target keeps its state.")
    if path.currency != "AUD":
        raise ValueError("The retirement ledger accounts in AUD; convert or supply an AUD market path.")
    assets, person = path.assets, scenario.person
    couple = scenario.partner is not None
    if scenario.joint is not None and not couple:
        raise ValueError("A joint portfolio needs a partner.")
    start, end = path.dates[0], path.dates[-1]
    if scenario.end_date is not None:
        end = as_date(scenario.end_date)
        if not path.dates[-1] <= end <= path.dates[-1] + timedelta(days=7):
            raise ValueError("The accounting end must fall within a week after the market path's last observation.")
    check = start
    while check <= end:
        if financial_year_of(check) not in rules_by_year:
            raise UnsupportedRule(f"No rule set for {financial_year_of(check)}; the ledger cannot run past {check - timedelta(days=1)}.")
        check = date(check.year + (check.month >= 7), 7, 1)
    day = start
    for fy, rules in rules_by_year.items():
        if rules.financial_year != fy:
            raise ValueError("rules_by_year keys must match each rule set's financial year.")
    first_rules = next(iter(rules_by_year.values()))
    income = {a: scenario.income.get(a, AssetIncome()) for a in assets}
    reform = as_date(first_rules["cgt_reform_start"])
    joint = scenario.joint
    for parcel in (*scenario.outside_parcels, *(scenario.partner.outside_parcels if couple else ()),
                   *(joint.parcels if joint else ())):
        if parcel.asset not in assets or parcel.acquired > start:
            raise ValueError("Opening parcels must hold path assets acquired on or before the opening date.")
        if start > reform and parcel.acquired < reform and parcel.reform_value is None:
            raise ValueError("Parcels held on 30 June 2027 need their market value just before 1 July 2027.")
    observations = {d: i for i, d in enumerate(path.dates)}
    rebalance_days = {d for previous, d in zip(path.dates, path.dates[1:]) if d.year != previous.year}
    quarter_ends = _period_closes(path.dates, 3, end)
    month_ends = _period_closes(path.dates, 1, end)
    state = _State(_money(scenario.outside_cash, "Outside cash"), {a: 1.0 for a in assets})
    if not 0 <= scenario.super_realised_gains <= 1:
        raise ValueError("The share of super gains realised each year must be between 0 and 1.")
    members = [_Member(held, i, assets, state.prices, first_rules, start, end) for i, held in enumerate(_held(scenario))]
    portfolios = [_Portfolio(OWNERS[i], held.outside_parcels, held.outside_weights, held.outside_rebalance, ((i, 1.0),), assets)
                  for i, held in enumerate(_held(scenario))]
    if joint is not None:
        portfolios.append(_Portfolio("joint", joint.parcels, joint.weights, joint.rebalance, ((0, 0.5), (1, 0.5)), assets))
    equal = 1.0 / len(members)  # each person's share of the interest on the household's cash
    # The household's own dates: the first retirement of a couple who both work, and the day nobody works.
    retired_from = _household_retired(scenario)
    leaving = [m.person.retirement_date for m in members if m.employment and m.employment.annual_salary > 0]
    one_retired_from = min((day for day in leaving if day is not None), default=None) if couple and len(leaving) == 2 else None
    first_retired_from = retired_from if one_retired_from is None else one_retired_from
    joint_paydays = set()
    if joint is not None and joint.contribution_per_payday:
        last = max(members[0].paydays, default=start - timedelta(days=1))
        joint_paydays = members[0].paydays | {d for d in members[1].paydays if d > last}
    events, annual, partner_annual = [], [], []
    # Age Pension: paid fortnightly in arrears from a fortnight after Age Pension age. A couple is assessed together, on
    # one run of paydays from the older member's; the younger joins it on turning that age.
    first_pension_age_day = min(m.pension_age_day for m in members)
    pension_paydays = set()
    if scenario.age_pension:
        payday = first_pension_age_day + timedelta(days=14)
        while payday <= end:
            if payday >= start:
                pension_paydays.add(payday)
            payday += timedelta(days=14)
    # Home loan, and an investment property with its own loan. ``balance`` includes interest already charged;
    # ``accrued`` is this month's interest not yet charged. Only the home loan has a redraw.
    mortgage = scenario.mortgage
    home = _Loan(mortgage, start, end, "offset")
    prop = scenario.investment_property
    if prop and not couple and prop.owned_share != 1:
        raise ValueError("One person owns the whole investment property; a share needs a partner.")
    prop_shares = (prop.owned_share, 1 - prop.owned_share)[:len(members)] if prop else (0.0, 0.0)[:len(members)]
    prop_loan = _Loan(prop.loan if prop else None, start, end, "property offset")
    # The loans with an offset account, the home loan first. Spare cash goes to it first, because interest on it is not
    # deductible; bills are paid from the investment loan's account first, because less interest there saves less tax.
    linked = [loan for loan in (home, prop_loan) if loan.account]
    offset_on, property_offset_on = bool(linked), bool(prop_loan.account)
    if sum(loan.terms.offset_share for loan in linked) + (mortgage.extra_share if mortgage else 0.0) > 1 + 1e-9:
        raise ValueError("The shares of savings that go to the loans cannot be more than all of them.")
    estate = {"value": prop.value if prop else 0.0, "costs_due": []}  # the investment property's value
    monthly_growth = (1 + prop.growth) ** (1 / 12) - 1 if prop else 0.0
    home_terms = scenario.home
    if home_terms and not person.homeowner:
        raise ValueError("A home value needs a homeowner.")
    _money(scenario.rent_paid_weekly, "Rent paid")
    if scenario.rent_paid_weekly and person.homeowner:
        raise ValueError("A homeowner pays no rent for the home they live in.")
    move_in = prop.move_in if prop else None
    if move_in is not None and (person.homeowner or home_terms or (mortgage and mortgage.balance > 0)
                                or not start < move_in):
        raise ValueError("Moving into the investment property needs a person who does not own their home, no home "
                         "loan or home value, and a date after the start.")
    # ``moved``: the household lives in the investment property; ``homeowner`` for the Age Pension changes with it.
    tenure = {"moved": False, "homeowner": person.homeowner}
    house = {"value": home_terms.value if home_terms else 0.0, "costs_due": [], "rent_due": []}
    home_growth = (1 + home_terms.growth) ** (1 / 12) - 1 if home_terms else 0.0

    def owed():
        return home.owed()

    def takes_leftovers(loan):
        """Whether cash left over after fixed contributions would go into a loan's offset account."""
        return (loan.terms.offset_share > 0 or loan.to_return > TOLERANCE) and loan.room() > TOLERANCE

    def monthly_rent(day):
        """Rent received in the month, after vacancy and management, stepped up each 1 July."""
        return prop.weekly_rent * 52 / 12 * prop.rent_kept * (1 + prop.rent_growth) ** _years_since(start, day)

    def rental_result(fy, carried):
        """(assessable rental income, deduction against other income, loss carried forward) for a year so far.

        Rent less interest and running costs, less any loss carried forward. A loss reduces other income only when the
        property's losses may offset it; otherwise it is quarantined and carried forward (ITAA 1997 s 26-155).
        """
        if not prop:
            return 0.0, 0.0, 0.0
        net = fy["rent"] - fy["property_interest"] - fy["property_costs"] - carried
        if net >= 0:
            return net, 0.0, 0.0
        return (0.0, -net, 0.0) if prop.losses_offset_other_income else (0.0, 0.0, -net)

    spending_due, unpaid_tax = [], []
    if not -0.5 < scenario.cash_interest < 1:
        raise ValueError("Cash interest must be an annual rate between -50% and 100%.")
    daily_interest = (1 + scenario.cash_interest) ** (1 / 365.25) - 1
    if scenario.outside_contribution_per_payday is not None:
        _money(scenario.outside_contribution_per_payday, "Outside contribution")
    # Spare cash is invested once it is above the buffer by more than this.
    smallest = max(TOLERANCE, _money(scenario.minimum_investment, "Minimum investment"))
    if scenario.one_retired_spending is not None:
        _money(scenario.one_retired_spending, "Spending while one of a couple is retired")

    def income_year(m):
        """A person's financial year so far, as ``assess`` takes it."""
        fy, rules = m.fy, m.fy["rules"]
        rental, rental_deduction, _ = rental_result(fy, m.carried)
        return IncomeYear(labour_income=fy["labour"], interest=fy["interest"], unfranked_dividends=fy["unfranked"],
                          other_deductions=rental_deduction,
                          franked_dividends=fy["franked"],
                          franking_credits=fy["credits"], capital_events=tuple(fy["events"]),
                          capital_losses_brought_forward=m.losses_bf, reportable_employer_super=fy["sacrifice"],
                          low_tax_contributions=fy["concessional"],
                          other_assessable_income=fy["age_pension_taxable"] + fy["other"] + rental,
                          # s119-15: any Age Pension payment received in the year exempts the minimum tax;
                          # a means-tested nil rate does not.
                          minimum_tax_exempt=fy["age_pension"] > 0,
                          private_hospital_cover=m.person.private_hospital_cover,
                          # Age Pension age at any time in the year, residence assumed: SAPTO eligibility
                          # holds even when the means test pays no pension.
                          sapto_eligible=scenario.age_pension and m.pension_age_day <= rules.end)

    def assess_household():
        """Each person's assessment for the year so far; a couple's looks at the two together where the law does."""
        if couple:
            return assess_couple([income_year(m) for m in members], members[0].fy["rules"])
        return (assess(income_year(members[0]), members[0].fy["rules"]),)

    def log(kind, amount, account, owner="household", **detail):
        entry = {"date": day, "event": kind, "account": account, "amount": float(amount)}
        if couple:
            entry["owner"] = owner
        entry.update(detail)
        events.append(entry)

    def own(m, name, amount):
        """Add to a household flow that is one person's own; a couple's frame keeps each person's part."""
        flows[name] += amount
        if couple:
            m.flows[name] += amount

    def brought(number, amount):
        """Note cash a person or the joint portfolio (number 2) brought in, which decides where spare cash goes."""
        if couple:
            portfolios[number].inflow += amount

    def start_year(rules):
        for m in members:
            born = m.person.born
            if not scenario.age_pension and birthday(born, rules["age_pension_age"]) <= rules.end:
                raise UnsupportedRule(f"The person reaches Age Pension age by {rules.end}; run with age_pension=True to pay "
                                      "the Age Pension and assess SAPTO.")
            cap = concessional_cap(rules, m.tsb_prior, m.unused)
            m.fy = {"rules": rules, "cap": cap, "concessional": 0.0, "non_concessional": 0.0, "labour": 0.0,
                    "sacrifice": 0.0, "unfranked": 0.0, "franked": 0.0, "credits": 0.0, "events": [],
                    "acc_income": 0.0, "acc_credits": 0.0, "acc_tax_accrued": 0.0, "pen_income": 0.0, "pen_credits": 0.0, "spending": 0.0,
                    "shortfall": 0.0,
                    "interest": 0.0, "withheld": 0.0, "withhold_per_pay": 0.0, "age_pension": 0.0,
                    "age_pension_taxable": 0.0, "other": 0.0, "ncc_period_start": m.period,
                    "rent": 0.0, "property_interest": 0.0, "property_costs": 0.0}
            if scenario.payg_withholding and m.employment:
                # Estimated tax on a full year's salary, spread over 26 paydays. Like PAYG it ignores investment
                # income and part-year work; the 30 June assessment settles any difference. An employer does not
                # know the household's income, so a couple's withholding leaves out any Medicare levy surcharge.
                employment = m.employment
                grown = employment.factor(start, rules.start)
                salary, sacrifice = employment.annual_salary * grown, employment.salary_sacrifice_per_payday * 26 * grown
                concessional = rules["super_guarantee_rate"] * min(salary, rules["maximum_contribution_base"])
                estimate = assess(IncomeYear(labour_income=salary - sacrifice, reportable_employer_super=sacrifice,
                                             low_tax_contributions=concessional + sacrifice,
                                             private_hospital_cover=couple or m.person.private_hospital_cover), rules)
                m.fy["withhold_per_pay"] = estimate.net_tax / 26
            if m.tba is not None:
                pension_value = _value(m.pen, state.prices)
                m.pension_minimum = minimum_pension_payment(pension_value, born, rules)
                m.pension_paid = 0.0

    def buy_super(m, account, amount):
        if m.super_weights is None:
            raise ValueError(f"Supply {account} weights: there are no opening holdings to follow.")
        units_map = m.acc if account == "accumulation" else m.pen
        m.cost[account] += amount
        for asset, weight in m.super_weights.items():
            if weight > 0:
                units_map[asset] = units_map.get(asset, 0.0) + amount * weight / state.prices[asset]
        log("buy", amount, account, m.name)

    def buy_outside(p, amount, amounts=None, purpose="investment"):
        """Buy new parcels in a portfolio: ``amount`` at its target weights, or explicit per-asset ``amounts``."""
        if amounts is None:
            if p.weights is None:
                raise ValueError("Supply outside weights: there are no opening holdings to follow.")
            amounts = {asset: amount * weight for asset, weight in p.weights.items()}
        for asset, spend in amounts.items():
            if spend > 0:
                units = spend / state.prices[asset]
                p.parcels.append(Parcel(asset, units, spend, day))
                p.units[asset] += units
        log("buy", sum(amounts.values()), "outside", p.name, purpose=purpose)

    def invest(amount, by_due):
        """Buy investments with spare cash: in proportion to each portfolio's scheduled saving (``by_due``), or else to
        the cash each portfolio and its owner brought in, with a chosen share of the owners' going to the joint one."""
        if len(portfolios) == 1:
            buy_outside(portfolios[0], amount)
            return
        if by_due:
            parts = [p.saving_due for p in portfolios]
        else:
            parts = [p.inflow for p in portfolios]
            if sum(parts) <= 0:  # opening cash or interest, which is both people's
                parts = [1.0, 1.0, 0.0][:len(portfolios)]
            parts = [part if p.weights is not None else 0.0 for p, part in zip(portfolios, parts)]  # no portfolio, no share
            if joint is not None and joint.saving_share:
                moved = joint.saving_share * (parts[0] + parts[1])
                parts = [parts[0] * (1 - joint.saving_share), parts[1] * (1 - joint.saving_share), parts[2] + moved]
            for p in portfolios:
                p.inflow = 0.0
        whole = sum(parts)
        for p, part in zip(portfolios, parts):
            if part > 0:
                buy_outside(p, amount * part / whole)

    def sell_outside(amount):
        """Sell from every portfolio in proportion to its value; within one, across assets by value, choosing parcels
        as ``sell_parcels`` does."""
        if len(portfolios) == 1:
            return sell_from(portfolios[0], amount)
        values = [_value(p.units, state.prices) for p in portfolios]
        whole = sum(values)
        amount = min(amount, whole)
        if amount <= 0:
            return 0.0
        return sum(sell_from(p, amount * value / whole) for p, value in zip(portfolios, values) if value > 0)

    def sell_from(p, amount):
        holdings = {a: p.units[a] * state.prices[a] for a in assets}
        total = sum(holdings.values())
        amount = min(amount, total)
        if amount <= 0:
            return 0.0
        sell_parcels(p, {a: amount * v / total for a, v in holdings.items()}, "withdrawal")
        return amount

    # A sale ranks every parcel, so the dates and factors it needs are cached for the whole run: the 12-month
    # anniversary of each acquisition date, the quarter number of each date and the indexation factor for each
    # whole number of quarters (indexation_factor depends only on that difference and the CPI assumption).
    anniversaries, quarter_numbers, quarter_factors = {}, {}, {}

    def quarter_of(when):
        number = quarter_numbers.get(when)
        if number is None:
            number = quarter_numbers[when] = when.year * 4 + (when.month - 1) // 3
        return number

    def anniversary_of(acquired):
        anniversary = anniversaries.get(acquired)
        if anniversary is None:
            anniversary = anniversaries[acquired] = twelve_month_anniversary(acquired)
        return anniversary

    def indexation(quarters, cpi):
        factor = quarter_factors.get((quarters, cpi))
        if factor is None:
            factor = quarter_factors[quarters, cpi] = indexation_for_quarters(quarters, cpi)
        return factor

    indexation_tables = {}

    def indexation_table(cpi):
        """Indexation factors by whole quarters, for every span this run can meet: none starts before the reform."""
        table = indexation_tables.get(cpi)
        if table is None:
            table = indexation_tables[cpi] = np.array(
                [indexation(q, cpi) for q in range(max(0, quarter_of(end) - quarter_of(reform)) + 1)], dtype=float)
        return table

    def gain_since(base, sold, bought, held, cpi):
        """``post_reform_gain`` with the run's cached dates and factors; ``held`` says whether for 12 months."""
        indexed = base * (indexation(quarter_of(day) - quarter_of(bought), cpi) if held else 1.0)
        return sold - indexed if sold > indexed else min(0.0, sold - base)

    def parcel_gains(parcel, sold, fraction, cost, cpi):
        """CGT events from selling ``fraction`` of ``parcel``, which cost ``cost``, today for ``sold``."""
        acquired = parcel.acquired
        if day < reform:
            return [checked_event(acquired, day, sold - cost, "standard")]
        held = day > anniversary_of(acquired)
        if parcel.reform_value is None:  # acquired from 1 July 2027
            return [checked_event(acquired, day, gain_since(cost, sold, acquired, held, cpi), "post_reform")]
        # Deemed sale just before, and reacquisition on, 1 July 2027.
        reacquired = parcel.reform_value * fraction
        return [checked_event(acquired, day, reacquired - cost, "deferred"),
                checked_event(acquired, day, gain_since(reacquired, sold, reform, held, cpi), "post_reform")]

    asset_number = {asset: number for number, asset in enumerate(assets)}

    def parcel_columns(parcels):
        """Parcels as two arrays with a column for each: its units, its cost and the base its gain since the reform is
        measured from (its value then, or its cost if bought since); and the number of its asset, the day it was acquired,
        its 12-month anniversary, the quarter its indexation starts in and whether its units are a NumPy number (adding one
        to a total makes the total one, and totals keep the type they had)."""
        return (np.array([[p.units for p in parcels], [p.cost_base for p in parcels],
                          [p.cost_base if p.reform_value is None else p.reform_value for p in parcels]], dtype=float),
                np.array([[asset_number[p.asset] for p in parcels], [p.acquired.toordinal() for p in parcels],
                          [anniversary_of(p.acquired).toordinal() for p in parcels],
                          [quarter_of(p.acquired if p.reform_value is None else reform) for p in parcels],
                          [isinstance(p.units, np.generic) for p in parcels]], dtype=np.int64))

    def parcel_book(p):
        """The arrays for a portfolio's parcels as they are now: purchases since its last sale are added to them.

        ``in_order`` says that the parcels are in the order they were acquired. A sale leaves them so, and a purchase,
        which is always the newest, keeps them so; only opening parcels can be in another order.
        """
        parcels, book = p.parcels, p.book
        if book["of"] is not parcels or book["count"] > len(parcels):
            amounts, dates = parcel_columns(parcels)
            book.update(of=parcels, count=len(parcels), amounts=amounts, dates=dates,
                        in_order=bool((dates[1][1:] >= dates[1][:-1]).all()))
        elif book["count"] < len(parcels):
            amounts, dates = parcel_columns(parcels[book["count"]:])
            book.update(count=len(parcels), amounts=np.concatenate([book["amounts"], amounts], axis=1),
                        dates=np.concatenate([book["dates"], dates], axis=1))
        return book

    def sell_parcels(p, targets, purpose):
        """Sell ``targets`` (AUD by asset) from a portfolio, lowest taxable gain per dollar first; record each CGT event.

        Within the assets being sold, parcels rank by the taxable gain per dollar of proceeds if the whole parcel
        were sold, then by acquisition date; parcels equal in both keep their order. That is the arithmetic of
        ``parcel_gains`` without building CGT events: a discount-eligible gain counts at ``1 - discount``, and
        losses are negative. It runs on the arrays, each element going through the operations a parcel-by-parcel
        calculation applies, in the same order.
        """
        book, parcels = parcel_book(p), p.parcels
        amounts, dates = book["amounts"], book["dates"]
        wanted = [targets.get(asset, 0.0) > TOLERANCE for asset in assets]
        chosen = kept = None  # usually every asset held is being sold, and the arrays are used as they are
        if not all(wanted):
            mask = np.array(wanted)[dates[0]]
            if not mask.all():
                chosen, kept = mask.nonzero()[0], (~mask).nonzero()[0]
        units, cost, base = amounts if chosen is None else amounts[:, chosen]
        asset_of, acquired, anniversary, quarter, _ = dates if chosen is None else dates[:, chosen]
        rules = members[0].fy["rules"]
        keep = 1 - rules["cgt_discount_individual"]
        value = units * np.array([state.prices[asset] for asset in assets], dtype=float).take(asset_of)
        discounted = anniversary < day.toordinal()  # held 12 months
        cpi = None if day < reform else rules["assumed_cpi_annual"]  # rule sets before the reform have none
        if day < reform:
            gain = value - cost
            taxable = np.where(discounted & (gain > 0), gain * keep, gain)
        else:
            deferred = base - cost  # zero for a parcel bought since the reform, whose base is its cost
            indexed = base * np.where(discounted, indexation_table(cpi).take(quarter_of(day) - quarter), 1.0)
            taxable = (np.where(discounted & (deferred > 0), deferred * keep, deferred)
                       + np.where(value > indexed, value - indexed, np.minimum(0.0, value - base)))
        key = np.divide(taxable, value, out=np.zeros(len(value)), where=value > 0)  # a worthless parcel ranks at zero
        # By key, then acquisition date, then place: parcels already in order of acquisition need only a stable sort.
        rank = key.argsort(kind="stable") if book["in_order"] else np.lexsort((acquired, key))
        ranked, ranked_value, ranked_asset = rank if chosen is None else chosen[rank], value.take(rank), asset_of.take(rank)
        # Each asset's sale takes its parcels in ranked order until its target is met.
        sales = []
        for number, asset in enumerate(assets):
            if not wanted[number]:
                continue
            target, price = targets[asset], state.prices[asset]
            places, seen = (ranked_asset == number).nonzero()[0], 0
            while target > TOLERANCE and seen < len(places):
                for place in places[seen:seen + 16].tolist():
                    if target <= TOLERANCE:
                        break
                    if ranked_value[place] <= 0:
                        continue
                    parcel = parcels[ranked[place]]
                    worth = parcel.units * price
                    sold = min(worth, target)
                    sales.append((place, parcel, sold, sold / worth))
                    target = target - sold
                seen += 16
        # The sales are recorded in ranked order across the assets.
        parcels, sold_total, gone = list(parcels), 0.0, []
        share = p.owners[0][1]  # joint owners hold equal shares
        for place, parcel, sold, fraction in sorted(sales, key=itemgetter(0)):
            cost = parcel.cost_base * fraction
            gains = parcel_gains(parcel, sold, fraction, cost, cpi)
            each = gains if share == 1 else [checked_event(g.acquired, g.event, g.amount * share, g.category) for g in gains]
            for number, _ in p.owners:
                members[number].fy["events"].extend(each)
            log("sale", sold, "outside", p.name, asset=parcel.asset, gain=sum([g.amount for g in gains]),
                acquired=str(parcel.acquired), purpose=purpose, **{f"{g.category}_gain": g.amount for g in gains})
            sold_total += sold
            if fraction < 1 - 1e-12:
                index = ranked[place]
                rest = parcels[index] = _rest_of(parcel, fraction, cost)
                amounts[:, index] = rest.units, rest.cost_base, (rest.cost_base if rest.reform_value is None
                                                                 else rest.reform_value)
                dates[4, index] = isinstance(rest.units, np.generic)
            else:
                gone.append(place)
        if gone:
            stays = np.ones(len(ranked), dtype=bool)
            stays[gone] = False
            ranked = ranked[stays]
        # Units are totalled over the parcels left: assets not sold in holding order, then the ranked parcels.
        # ``bincount`` adds each parcel's units to its asset's total in the order given, as a loop would.
        left = ranked if kept is None else np.concatenate([kept, ranked])
        left_asset = dates[0].take(left)
        totals = np.bincount(left_asset, weights=amounts[0].take(left), minlength=len(assets))
        of_numpy = np.bincount(left_asset, weights=dates[4].take(left), minlength=len(assets))
        p.units = {asset: totals[number] if of_numpy[number] else float(totals[number]) for number, asset in enumerate(assets)}
        order = left.take(dates[1].take(left).argsort(kind="stable"))
        p.parcels = list(map(parcels.__getitem__, order.tolist()))
        book.update(of=p.parcels, count=len(p.parcels), amounts=amounts.take(order, axis=1), dates=dates.take(order, axis=1),
                    in_order=True)
        return sold_total

    def rebalance():
        """Reset accounts to target weights at pre-return values; outside sales realise CGT."""
        for p in portfolios:
            if not p.rebalance or p.weights is None:
                continue
            holdings = {a: p.units[a] * state.prices[a] for a in assets}
            total = sum(holdings.values())
            excess = {a: holdings[a] - total * p.weights[a] for a in assets}
            sells = {a: v for a, v in excess.items() if v > TOLERANCE}
            buys = {a: -v for a, v in excess.items() if v < -TOLERANCE}
            if sells and buys:
                proceeds = sell_parcels(p, sells, "rebalance")
                scale = proceeds / sum(buys.values())
                buy_outside(p, 0.0, {a: v * scale for a, v in buys.items()}, "rebalance")
        for m in members:
            if m.super_rebalance and m.super_weights is not None:
                for account, units_map in (("accumulation", m.acc), ("pension", m.pen)):
                    total = _value(units_map, state.prices)
                    if total > TOLERANCE:
                        for asset in assets:
                            units_map[asset] = total * m.super_weights[asset] / state.prices[asset]
                        log("rebalance", total, account, m.name)

    def sell_units(m, account, amount):
        units_map = m.acc if account == "accumulation" else m.pen
        value = _value(units_map, state.prices)
        amount = min(amount, value)
        if amount > 0:
            m.cost[account] *= 1 - amount / value
            for asset in units_map:
                units_map[asset] *= 1 - amount / value
        return amount

    def across(who, account, amount):
        """``(member, amount)`` parts of a super withdrawal: from each member in proportion to that account."""
        if len(who) < 2:
            return [(m, amount) for m in who]
        values = [_value(m.acc if account == "accumulation" else m.pen, state.prices) for m in who]
        whole = sum(values)
        take = min(amount, whole)
        return [(m, take * value / whole) for m, value in zip(who, values) if value > 0]

    def from_offset(loan, amount, purpose):
        loan.offset -= amount
        log("offset_withdrawal", amount, loan.account, purpose=purpose, balance=loan.offset)

    def into_offset(loan, amount):
        if amount > TOLERANCE:
            state.cash -= amount
            loan.offset += amount
            log("offset_deposit", amount, loan.account, balance=loan.offset)

    def pay_need(need, kind):
        """Waterfall: cash, offset accounts, mortgage redraw, outside sales, accessible accumulation, then extra
        pension payments. An account kept against its loan from the first retirement comes last."""
        paid = min(state.cash, need)
        state.cash -= paid
        rules = members[0].fy["rules"]
        for loan in reversed(linked):
            if paid >= need - TOLERANCE or loan.offset <= TOLERANCE:
                continue
            # The household's own cash at call, so it can pay any bill, a loan repayment included.
            within = loan.offset
            if loan.terms.keep_offset and first_retired_from is not None and day >= first_retired_from:
                # Kept back, except for the part of its loan's repayment that the smaller loan would free anyway: selling
                # investments for it, only to buy them again with what was freed, would realise gains for nothing.
                own_repayment = loan is {"mortgage": home, "property_loan": prop_loan}.get(kind)
                within = min(within, max(0.0, need - loan.room())) if own_repayment else 0.0
            drawn = min(need - paid, within)
            if drawn > TOLERANCE:
                from_offset(loan, drawn, kind)
                if retired_from is None or day < retired_from:
                    loan.to_return += drawn
                paid += drawn
        if (paid < need - TOLERANCE and kind in ("spending", "tax", "home_costs", "rent_paid")
                and home.redraw > TOLERANCE):
            # Extra repayments can be drawn back for spending, tax and the home's running costs, adding to the loan;
            # loan repayments and investment property costs cannot be met this way.
            drawn = min(need - paid, home.redraw)
            home.redraw -= drawn
            home.balance += drawn
            flows["mortgage_repaid"] -= drawn  # principal repaid is net of redraws
            log("mortgage_redraw", drawn, "outside", purpose=kind, balance=owed())
            paid += drawn
        if paid < need - TOLERANCE:
            proceeds = sell_outside(need - paid)
            paid += proceeds
        if paid < need - TOLERANCE:
            able = [m for m in members if day >= m.access]
            for m in able:
                require_tax_free_benefits(m.person.born, rules, day)
            for m, part in across(able, "accumulation", need - paid):
                lump = sell_units(m, "accumulation", part)
                if lump:
                    own(m, "lump_sums", lump)
                    log("lump_sum", lump, "accumulation", m.name)
                paid += lump
        if paid < need - TOLERANCE:
            for m, part in across([m for m in members if m.tba is not None], "pension", need - paid):
                extra = sell_units(m, "pension", part)
                if extra:
                    m.pension_paid += extra
                    own(m, "pension_payments", extra)
                    log("pension_payment", extra, "pension", m.name, purpose=kind)
                paid += extra
        for loan in reversed(linked):
            if paid < need - TOLERANCE and loan.offset > TOLERANCE:
                drawn = min(need - paid, loan.offset)  # kept back until now, when nothing else is left
                from_offset(loan, drawn, kind)
                paid += drawn
        shortfall = need - paid
        if shortfall <= TOLERANCE:  # rounding residue from proportional sales, not an unmet need
            return paid, 0.0
        log("shortfall", shortfall, "outside", purpose=kind)
        return paid, shortfall

    rule = scenario.spending_rule
    rule_state = {"factor": 1.0, "rate0": None, "previous": None, "fy_pnl": 0.0, "fy_open": None}
    bound_growth = scenario.spending_growth if rule.bound_growth is None else rule.bound_growth

    def scheduled_retirement(day):
        base = scenario.retirement_spending if scenario.retirement_spending is not None else scenario.annual_spending
        return base * (1 + scenario.spending_growth) ** _years_since(start, day)

    def bound(day, action):
        """Hold the rule's amount between the maximum and the minimum (the minimum wins)."""
        scheduled = scheduled_retirement(day)
        grown = (1 + bound_growth) ** _years_since(start, day)
        if rule.maximum and scheduled * rule_state["factor"] > rule.maximum * grown:
            rule_state["factor"] = rule.maximum * grown / scheduled
            action += "; held at the maximum"
        if scheduled * rule_state["factor"] < rule.minimum * grown:
            rule_state["factor"] = rule.minimum * grown / scheduled
            action += "; held at the minimum"
        return action

    def record_rule(day, wealth, action):
        # The household's spending and shortfall for a year are kept with the first person's records.
        rule_state["previous"] = scheduled_retirement(day) * rule_state["factor"]
        members[0].fy["rule_amount"] = rule_state["previous"]
        members[0].fy["rule_rate"] = rule_state["previous"] / wealth
        log("spending_rule", rule_state["previous"], "outside", rule=rule.kind, action=action, wealth=wealth,
            withdrawal_rate=rule_state["previous"] / wealth, starting_rate=rule_state["rate0"])

    def begin_retirement(day, wealth):
        """Set retirement spending to the starting rate times wealth on the first spending date once retired."""
        scheduled = scheduled_retirement(day)
        if rule.start_rate is None or rule_state["rate0"] is not None or scheduled <= 0 or not wealth or wealth <= TOLERANCE:
            return
        rule_state["rate0"] = rule.start_rate
        rule_state["factor"] = rule.start_rate * wealth / scheduled
        record_rule(day, wealth, bound(day, f"start at {rule.start_rate:.2%} of wealth") if rule.kind != "fixed"
                    else f"start at {rule.start_rate:.2%} of wealth")

    def review_spending(day, wealth):
        """Apply the spending rule on 1 July once retired; spending scheduled from today uses the new factor."""
        last_return = rule_state["fy_pnl"] / rule_state["fy_open"] if rule_state["fy_open"] else 0.0
        rule_state["fy_pnl"], rule_state["fy_open"] = 0.0, wealth
        if retired_from is None or day < retired_from or wealth <= TOLERANCE:
            return
        if rule_state["rate0"] is None and rule.start_rate is not None:
            begin_retirement(day, wealth)
            return
        if rule.kind == "fixed":
            return
        scheduled = scheduled_retirement(day)
        if scheduled <= 0:
            return
        planned = scheduled * rule_state["factor"]
        rate = planned / wealth
        action = "start"
        if rule_state["rate0"] is None:
            rule_state["rate0"] = rate
        elif rule.kind == "percent":
            rule_state["factor"] = rule_state["rate0"] * wealth / scheduled
            action = f"spend {rule_state['rate0']:.2%} of wealth"
        elif rule.kind == "guyton_klinger":
            actions = []
            if last_return < 0 and rate > rule_state["rate0"]:
                rule_state["factor"] /= 1 + scenario.spending_growth  # skip this year's growth step
                actions.append("no increase after a losing year")
            rate = scheduled * rule_state["factor"] / wealth
            if rate > rule_state["rate0"] * (1 + rule.band):
                rule_state["factor"] *= 1 - rule.step
                actions.append(f"cut {rule.step:.0%} (rate above the upper guardrail)")
            elif rate < rule_state["rate0"] * (1 - rule.band):
                rule_state["factor"] *= 1 + rule.step
                actions.append(f"raise {rule.step:.0%} (rate below the lower guardrail)")
            action = "; ".join(actions) or "hold"
        else:  # vanguard
            target = rule_state["rate0"] * wealth
            last = rule_state["previous"] * (1 + scenario.spending_growth)
            amount = min(max(target, last * (1 - rule.floor)), last * (1 + rule.ceiling))
            rule_state["factor"] = amount / scheduled
            action = ("follow target" if amount == target else "cut limited by floor" if amount > target
                      else "rise limited by ceiling")
        record_rule(day, wealth, bound(day, action))

    def pay_age_pension(rules, opening, opening_prop_debt, opening_value):
        """Assess and pay the fortnight's Age Pension on the previous close, to one person or to a couple.

        Every account is a financial asset at Age Pension age, and other assessable assets count in the assets test
        only. A couple's assets and income are combined; super still in accumulation is left out while its owner is
        under Age Pension age.
        """
        # An investment property counts at its value less the loan secured on it (both at the previous close), and
        # its net rent (rent less interest and running costs at the current rates, not below nil) is income.
        property_assets = property_income = 0.0
        if prop and not tenure["moved"]:
            property_assets = max(0.0, opening_value - opening_prop_debt)
            charged = max(0.0, opening_prop_debt - prop_loan.offset)  # the account still holds the previous close's money
            property_income = max(0.0, 12 * monthly_rent(day) - prop.running_costs * opening_value
                                  - charged * (prop.loan.annual_rate if prop.loan else 0.0)) / 26
        financial, employment = opening, 0.0
        for m in members:
            bonus = m.work_bonus
            if day < m.pension_age_day:
                # A partner not yet of Age Pension age: all their wages count and their accumulation does not.
                financial -= m.acc_value
                employment += bonus["earned"]
            else:
                if not bonus["started"]:
                    # The first payday in the run: an existing recipient brings their bank; a new recipient starts with
                    # the starting credit, which is the whole first fortnight's balance (DSS Guide 3.1.15.40, Example 1).
                    bonus["started"] = True
                    if day <= m.pension_age_day + timedelta(days=14):
                        income_test = rules["age_pension_income_test"]
                        bonus["balance"] = income_test["work_bonus_starting_credit"] - income_test["work_bonus_credit"]
                    else:
                        bonus["balance"] = m.work_bonus_opening
                assessable, bonus["balance"] = apply_work_bonus(bonus["earned"], bonus["balance"], rules)
                employment += assessable
            bonus["earned"] = 0.0
        other_assets = sum(m.person.other_assets for m in members)
        rate = (couple_rate if couple else fortnightly_rate)(financial + other_assets + property_assets, financial, employment,
                                                             rules, homeowner=tenure["homeowner"], other_income=property_income)
        for m in members:
            if day < m.pension_age_day:
                continue
            # A couple's younger member joins the fortnightly run part-way through a fortnight.
            part = min(14, (day - m.pension_age_day).days) / 14
            amount, taxable = (rate.amount, rate.taxable) if part == 1 else (rate.amount * part, rate.taxable * part)
            if amount > 0:
                state.cash += amount
                own(m, "age_pension", amount)
                brought(m.index, amount)
                m.fy["age_pension"] += amount
                m.fy["age_pension_taxable"] += taxable
            log("age_pension", amount, "outside", m.name, taxable=taxable, assessed_assets=rate.assessed_assets,
                assessed_income=rate.assessed_income, assets_reduction=rate.assets_reduction,
                income_reduction=rate.income_reduction, binding_test=rate.binding_test)

    def close_year(m, assessment, rules, record):
        """One person's 30 June: losses, the tax to settle, the fund's tax, super limits, Division 296 and the record."""
        fy = m.fy
        m.losses_bf = assessment.capital_losses_carried_forward
        rental_income, rental_deduction, carried_after = rental_result(fy, m.carried)
        rental_year = {"rent": fy["rent"], "property_interest": fy["property_interest"],
                       "property_costs": fy["property_costs"], "rental_loss_brought_forward": m.carried,
                       "rental_income_assessed": rental_income, "rental_loss_deducted": rental_deduction,
                       "rental_loss_carried_forward": carried_after}
        m.carried = carried_after
        whose = {"person": m.name} if couple else {}
        due = date(rules.end.year + (scenario.tax_settlement_month_day[0] <= 6), *scenario.tax_settlement_month_day)
        # Withholding already paid counts against the assessment; a negative balance is a refund.
        state.liabilities.append({"due": due, "amount": assessment.net_tax + assessment.division_293_tax - fy["withheld"],
                                  "financial_year": rules.financial_year, **whose})
        # The fund realises part of each account's accumulated gain; the realised part joins the cost base.
        gains = {}
        for account, units_map in (("accumulation", m.acc), ("pension", m.pen)):
            unrealised = _value(units_map, state.prices) - m.cost[account]
            gains[account] = scenario.super_realised_gains * unrealised if unrealised > 0 else 0.0
            m.cost[account] += gains[account]
        if gains["accumulation"] + gains["pension"] > 0:
            log("super_realised_gains", gains["accumulation"] + gains["pension"], "super", m.name,
                accumulation=gains["accumulation"], pension=gains["pension"])
        accumulation_tax = accumulation_earnings_tax(fy["acc_income"], gains["accumulation"], 0.0, fy["acc_credits"],
                                                     rules)["tax"]
        # Tax on income was accrued with each distribution; the remainder is tax on the realised gain, charged to
        # the accumulation units that carried that gain.
        remainder = accumulation_tax - fy["acc_tax_accrued"]
        if remainder > 0:
            own(m, "fund_tax", sell_units(m, "accumulation", remainder))
        elif remainder < 0 and any(m.acc.values()):
            buy_super(m, "accumulation", -remainder)
            own(m, "fund_tax", remainder)
        if fy["pen_credits"] > 0 and m.tba is not None:
            buy_super(m, "pension", fy["pen_credits"])
            own(m, "fund_tax", -fy["pen_credits"])
        log("fund_tax", m.flows["fund_tax"] if couple else flows["fund_tax"], "super", m.name,
            accumulation_income=fy["acc_income"], accrued_during_year=fy["acc_tax_accrued"])
        if (m.tba is not None and m.pension_paid < m.pension_minimum - TOLERANCE
                and _value(m.pen, state.prices) > TOLERANCE):
            raise ArithmeticError("Pension minimum was not met by 30 June.")
        m.unused = apply_concessional(fy["concessional"], fy["cap"], m.unused, rules)
        tsb_end = _value(m.acc, state.prices) + _value(m.pen, state.prices)
        # Division 296 fund earnings: fund taxable income less contributions plus exempt pension income, that is
        # distributions, franking credits and the discounted net capital gain, which the transitional factor scales.
        net_gain = (gains["accumulation"] + gains["pension"]) * (1 - rules["cgt_discount_complying_fund"])
        earnings = (fy["acc_income"] + fy["acc_credits"] + fy["pen_income"] + fy["pen_credits"]
                    + net_gain * rules["division_296_cgt_factor"])
        div296 = division_296_tax(m.tsb_prior, tsb_end, earnings, rules)
        if div296.tax > 0:
            state.division_296.append({"due": date(rules.end.year + 1, 9, 30), "amount": div296.tax,
                                       "financial_year": rules.financial_year, **whose})
            log("division_296_assessment", div296.tax, "super", m.name, financial_year=rules.financial_year,
                reference_balance=div296.reference_balance, earnings=earnings,
                percent_over_large=div296.percent_over_large, percent_over_very_large=div296.percent_over_very_large)
        m.tsb_prior = tsb_end
        # The household's spending, shortfall and spending rule are in the first person's record only.
        shared = lambda values: values if m.index == 0 else {}
        record.append({"financial_year": rules.financial_year, "assessment": assessment, "tax_due": str(due),
                       "concessional_contributions": fy["concessional"], "concessional_cap_available": fy["cap"].available,
                       "non_concessional_contributions": fy["non_concessional"], "accumulation_tax": accumulation_tax,
                       "pension_minimum": m.pension_minimum if m.tba else None,
                       "pension_paid": m.pension_paid if m.tba else None,
                       "total_super_balance_30_june": m.tsb_prior, **shared({"spending_paid": fy["spending"],
                       "spending_rule_amount": fy.get("rule_amount"), "spending_rule_rate": fy.get("rule_rate"),
                       "shortfall": fy["shortfall"]}), "unused_concessional_after": dict(m.unused),
                       "age_pension": fy["age_pension"], "age_pension_taxable": fy["age_pension_taxable"],
                       "sapto": assessment.sapto, "division_296_tax": div296.tax,
                       "division_296_earnings": earnings, "division_296_reference_balance": div296.reference_balance,
                       "super_realised_gains": gains["accumulation"] + gains["pension"],
                       "transfer_balance": m.tba.balance if m.tba else None, **rental_year})
        log("assessment", assessment.net_tax, "outside", m.name, financial_year=rules.financial_year,
            taxable_income=assessment.taxable_income, division_293=assessment.division_293_tax)

    rules = rules_by_year[financial_year_of(start)]
    start_year(rules)
    for m in members:
        opening_year = m.opening
        if opening_year is None and (start.month, start.day) != (7, 1):
            raise ValueError("A run starting after 1 July needs opening_year: this financial year's income, withholding and "
                             "contributions before the start (OpeningYear() if there were none)."
                             + (f" It is missing for {m.name}." if couple else ""))
        if opening_year is None:
            continue
        open_rules = m.fy["rules"]
        for event in opening_year.capital_events:
            if not open_rules.start <= event.event < start:
                raise ValueError("Opening capital gain events must fall between 1 July and the day before the start.")
        for when, _, _ in opening_year.pending_contributions:
            if when < start:
                raise ValueError("Opening pending contributions must arrive on or after the start.")
        for when, _, _ in opening_year.tax_due:
            if when < start:
                raise ValueError("Opening tax due must fall due on or after the start.")
        m.fy.update({
            "labour": opening_year.labour_income, "sacrifice": opening_year.salary_sacrifice,
            "withheld": opening_year.payg_withheld, "concessional": opening_year.concessional_contributions,
            "non_concessional": opening_year.non_concessional_contributions, "interest": opening_year.interest,
            "unfranked": opening_year.unfranked_dividends, "franked": opening_year.franked_dividends,
            "credits": opening_year.franking_credits, "events": list(opening_year.capital_events),
            "age_pension": opening_year.age_pension, "age_pension_taxable": opening_year.age_pension_taxable,
            "other": opening_year.other_assessable_income})
        if m.fy["concessional"] > m.fy["cap"].available + TOLERANCE:
            raise UnsupportedRule("Opening concessional contributions exceed the available cap; excess contributions "
                                  "are not modelled.")
        if opening_year.non_concessional_contributions > 0:
            m.period = apply_non_concessional(opening_year.non_concessional_contributions, open_rules, m.tsb_prior,
                                              _under_75(m.person.born, open_rules), m.fy["ncc_period_start"])
        state.pending += [(when, amount, sacrifice, m.index) for when, amount, sacrifice in opening_year.pending_contributions]
        state.liabilities += [{"due": when, "amount": amount, "financial_year": fy, **({"person": m.name} if couple else {})}
                              for when, amount, fy in opening_year.tax_due]
    # ``closing`` is spendable wealth (assets less the home loan; investment property equity excluded), which spending
    # rules use; ``closing_assets`` is assets alone.
    closing, closing_assets, rules = None, None, None

    # The calendar: every day of the run, its observation number (or None) and the growth factors of each return.
    count = (end - start).days + 1
    days = [start + timedelta(days=n) for n in range(count)]
    observed = [observations.get(d) for d in days]
    # A couple's prices are plain floats, which Python multiplies faster than NumPy's numbers. A single plan keeps NumPy's:
    # Python's ``sum`` rounds the two differently in the last digit, and its results are to stay exactly as they were
    # (ADR 0073).
    growth = 1 + np.asarray(path.returns, dtype=float)
    factors = growth.tolist() if couple else [tuple(row) for row in growth]
    columns = {name: [0.0] * count for name in (*BALANCES, *FLOWS, *IN_TRANSIT, *own_columns(couple),
                                                *(OFFSET if offset_on else ()),
                                                *(PROPERTY_OFFSET if property_offset_on else ()))}
    columns["is_observation"] = [n is not None for n in observed]

    def note_access():
        """Fill the columns that say from which day each person's super, and everyone's, can be reached."""
        for who, whose in (("", members), *((f"_{m.name}", (m,)) for m in members if couple)):
            shut = min(max((max(m.access for m in whose) - start).days, 0), count)
            columns[f"super_accessible{who}"] = [False] * shut + [True] * (count - shut)

    note_access()
    # Busy days: something is scheduled, so the full day's code runs. Every other day can be quiet (ADR 0062).
    busy = bytearray([1]) * count if every_day else bytearray(count)

    def mark(dates):
        for d in dates:
            if start <= d <= end:
                busy[(d - start).days] = 1

    mark([start, reform, *(year.end for year in rules_by_year.values()), *rebalance_days, *quarter_ends, *pension_paydays,
          *home.days, *prop_loan.days])
    mark(d for d in days if d.day == 1)  # includes each 1 July
    if move_in is not None:
        mark([move_in])
    for m in members:
        mark([*m.paydays, *m.nonconcessional])
        if m.schedule:
            mark([m.schedule.commence, *(d for d in month_ends if d >= m.schedule.commence)])
    if mortgage or prop or home_terms:
        # Interest is charged and values grow on each month's last day; with no loan or property nothing happens then.
        mark(d - timedelta(days=1) for d in [*days[1:], end + timedelta(days=1)] if d.day == 1)
    # From this day all cash above the buffer is invested at each observation close (always, without a fixed amount).
    sweep_from = 0
    if scenario.outside_contribution_per_payday is not None:
        sweep_from = count if retired_from is None else min(max((retired_from - start).days, 0), count)
    cash_buffer = scenario.cash_buffer
    # Kept from each busy day for the quiet days after it: contribution arrival dates, whether anything waits for
    # the next observation, the first day tax falls due, the amounts in transit and the three account values.
    arrivals, waiting, tax_from = set(), False, count
    pending_total = liabilities_total = 0
    outside_value = acc_value = pen_value = 0.0
    position = 0
    snapshot_at = None
    if keep is not None and snapshot_on is not None and start < snapshot_on <= end:
        snapshot_at = (snapshot_on - start).days
    if resume is not None:
        if not 0 < resume.index < count or days[resume.index] != resume.day:
            raise ValueError("The saved ledger state does not belong to this market path's calendar.")
        parts = _copy_parts(resume.parts)
        state, events, annual, partner_annual, columns = (parts[k] for k in ("state", "events", "annual", "partner_annual",
                                                                             "columns"))
        for item, kept in zip((*members, *portfolios), (*parts["members"], *parts["portfolios"])):
            for name, value in _restored(kept).items():
                setattr(item, name, value)
        home, prop_loan, estate, house, tenure = (parts[k] for k in ("home", "prop_loan", "estate", "house", "tenure"))
        linked = [loan for loan in (home, prop_loan) if loan.account]
        home_terms, home_growth = parts["home_terms"], parts["home_growth"]
        spending_due, unpaid_tax, rule_state = (parts[k] for k in ("spending_due", "unpaid_tax", "rule_state"))
        closing, closing_assets, rules = (parts[k] for k in ("closing", "closing_assets", "rules"))
        arrivals, waiting, tax_from = (parts[k] for k in ("arrivals", "waiting", "tax_from"))
        pending_total, liabilities_total = parts["pending_total"], parts["liabilities_total"]
        outside_value, acc_value, pen_value = (parts[k] for k in ("outside_value", "acc_value", "pen_value"))
        position = resume.index
        note_access()  # the state may come from a scenario with a later retirement date; access follows this one's
    # Wealth targets (ADR 0063): each is compared with the day's close in its own window, the closes for which the next
    # day is in the run, not before the earliest date allowed and before that person's own retirement date.
    # ``retire_now`` holds the members whose target the close reached.
    windows, retire_now = [], ()
    for who, target in (targets or {}).items():
        retires = members[who].person.retirement_date
        first = max(0 if target.earliest is None else (target.earliest - start).days - 1, 0, position)
        last = count - 2 if retires is None else min((retires - start).days - 2, count - 2)
        if last >= first:
            windows.append((who, first, last, target.measure == "total", (
                target.amount * (1 + target.growth) ** (np.arange(first, last + 1) / 365.25)).tolist()))
    check_from = min((window[1] for window in windows), default=count)
    check_to = max((window[2] for window in windows), default=-1)

    def reached(position, total, spendable):
        return tuple(who for who, first, last, on_total, thresholds in windows
                     if first <= position <= last and (total if on_total else spendable) >= thresholds[position - first])

    # The columns a quiet day writes; every other flow stays zero.
    quiet_columns = [columns[name] for name in (
        "cash", "outside_investments", "accumulation", "pension", "mortgage", "property_value", "property_loan",
        "home_value", "home_in_wealth", "total", "spendable", "market_pnl", "interest", "mortgage_interest",
        "property_interest", "pending_contributions", "tax_liabilities")]
    # A couple's own balances: the column, whose it is and the field that holds the last valuation.
    own_values = [] if not couple else [
        *((columns[f"outside_investments_{p.name}"], p, "value") for p in portfolios),
        *((columns[f"accumulation_{m.name}"], m, "acc_value") for m in members),
        *((columns[f"pension_{m.name}"], m, "pen_value") for m in members)]
    offset_columns = [columns[name] for name in (*(OFFSET if offset_on else ()), *(PROPERTY_OFFSET if property_offset_on else ()))]
    while position < count:
        day = days[position]
        observation = observed[position]
        if position == snapshot_at or retire_now:
            keep.append(_Snapshot(position, day, _copy_parts({
                "state": state, "members": members, "portfolios": portfolios, "events": events, "annual": annual,
                "partner_annual": partner_annual, "columns": columns, "home": home, "prop_loan": prop_loan, "estate": estate,
                "house": house, "tenure": tenure, "home_terms": home_terms, "home_growth": home_growth,
                "spending_due": spending_due, "unpaid_tax": unpaid_tax, "rule_state": rule_state, "closing": closing,
                "closing_assets": closing_assets, "rules": rules, "arrivals": arrivals, "waiting": waiting,
                "tax_from": tax_from, "pending_total": pending_total, "liabilities_total": liabilities_total,
                "outside_value": outside_value, "acc_value": acc_value, "pen_value": pen_value}), retire_now))
            if retire_now:
                return None  # a wealth target was reached at yesterday's close: today is that person's retirement date
        if not busy[position] and day not in arrivals:
            # Perhaps a quiet day. Interest is worked out first, because cash above the buffer after it is invested.
            quiet_cash, credited = state.cash, 0.0
            if daily_interest and quiet_cash > 0:
                credited = quiet_cash * daily_interest
                quiet_cash = quiet_cash + credited
            if observation is None or not (waiting or position >= tax_from
                                           or (quiet_cash - cash_buffer > smallest
                                               and (position >= sweep_from or any(takes_leftovers(loan) for loan in linked)))):
                # A quiet day: the statements the full day below would run, in its order, and nothing else.
                opening, held = closing_assets, home.offset + prop_loan.offset
                saved = (home.saved(), prop_loan.saved()) if offset_on else ()
                mortgage_interest = home.accrue() if home.balance > 0 else 0.0
                property_interest = prop_loan.accrue() if prop_loan.balance > 0 else 0.0
                if property_interest:
                    for m, share in zip(members, prop_shares):
                        m.fy["property_interest"] += property_interest * share
                if daily_interest and state.cash > 0:
                    state.cash = quiet_cash
                    for m in members:
                        m.fy["interest"] += credited * equal
                market_pnl = 0.0
                if observation is not None:
                    prices = state.prices
                    for asset, multiple in zip(assets, factors[observation - 1]):
                        prices[asset] *= multiple
                    outside_value = acc_value = pen_value = 0.0
                    for p in portfolios:
                        p.value = value = _value(p.units, prices)
                        outside_value += value
                    for m in members:
                        m.acc_value = value = _value(m.acc, prices)
                        acc_value += value
                        m.pen_value = value = _value(m.pen, prices)
                        pen_value += value
                    assets_total = state.cash + outside_value + acc_value + pen_value + held
                    market_pnl = assets_total - opening - credited
                    rule_state["fy_pnl"] += market_pnl
                else:
                    assets_total = state.cash + outside_value + acc_value + pen_value + held
                mortgage_owed, property_owed = home.balance + home.accrued, prop_loan.balance + prop_loan.accrued
                spendable = assets_total - mortgage_owed
                home_in_wealth = house["value"] if tenure["moved"] else 0.0
                total = spendable + estate["value"] - property_owed + home_in_wealth
                closing, closing_assets = spendable, assets_total
                for column, value in zip(quiet_columns, (
                        state.cash, outside_value, acc_value, pen_value, mortgage_owed, estate["value"], property_owed,
                        house["value"], home_in_wealth, total, spendable, market_pnl, credited, mortgage_interest,
                        property_interest, pending_total, liabilities_total)):
                    column[position] = value
                for column, item, name in own_values:
                    column[position] = getattr(item, name)
                if offset_on:
                    for column, value in zip(offset_columns, (held, sum(saved), prop_loan.offset, saved[1])):
                        column[position] = value
                if check_from <= position <= check_to:
                    retire_now = reached(position, total, spendable)
                position += 1
                continue
        if rules is None or (day.month, day.day) == (7, 1):  # the rule set changes only on 1 July
            rules = rules_by_year[financial_year_of(day)]
        if (day.month, day.day) == (7, 1) and day != start:
            start_year(rules)
            review_spending(day, closing)
        if day == reform:
            # Market value just before 1 July 2027 is the 30 June close, before today's return.
            valued = 0.0
            for p in portfolios:
                p.parcels = [Parcel(q.asset, q.units, q.cost_base, q.acquired, q.units * state.prices[q.asset])
                             if q.acquired < reform and q.reform_value is None else q for q in p.parcels]
                valued += sum(q.reform_value or 0.0 for q in p.parcels)
            log("cgt_reform_valuation", valued, "outside")
        flows = {k: 0.0 for k in FLOWS}
        if couple:
            for m in members:
                m.flows = dict.fromkeys(OWN_FLOWS, 0.0)
        if day == move_in:
            # The investment property becomes the home: its loan is now the home loan and its value the home's value.
            # It is a transfer, not a flow: the home stays in total wealth (unlike a home entered as ``home``), so
            # wealth does not jump. Its rent and investment running costs stop.
            tenure.update(moved=True, homeowner=True)
            home, prop_loan = prop_loan, _Loan(None, start, end)
            home_terms = Home(estate["value"], prop.home_running_costs, prop.growth)
            home_growth = (1 + prop.growth) ** (1 / 12) - 1
            house["value"] = estate["value"]
            log("property_moved_in", estate["value"], "outside", home_loan=home.owed())
            estate["value"], estate["costs_due"] = 0.0, []
        # Nothing changes overnight, so the opening value is the previous close (assets, before the loans).
        opening = closing_assets
        if opening is None:
            for m in members:
                m.acc_value, m.pen_value = _value(m.acc, state.prices), _value(m.pen, state.prices)
            opening = (state.cash + sum([_value(p.units, state.prices) for p in portfolios])
                       + sum([m.acc_value for m in members]) + sum([m.pen_value for m in members])
                       + (home.offset + prop_loan.offset))
        opening_debt, opening_prop_debt, opening_value = owed(), prop_loan.owed(), estate["value"]
        # Interest on the previous close's balance accrues every calendar day and is charged at month end.
        saved = (home.saved(), prop_loan.saved()) if offset_on else ()
        flows["mortgage_interest"] = home.accrue()
        flows["property_interest"] = prop_loan.accrue()
        for m, share in zip(members, prop_shares):
            m.fy["property_interest"] += flows["property_interest"] * share
        if daily_interest and state.cash > 0:
            # Interest on the previous close's cash, credited every calendar day; a couple's is half each.
            interest = state.cash * daily_interest
            state.cash += interest
            for m in members:
                m.fy["interest"] += interest * equal
            flows["interest"] = interest
        if day in rebalance_days:
            rebalance()
        if observation:
            for asset, multiple in zip(assets, factors[observation - 1]):
                state.prices[asset] *= multiple
            outside_now = acc_now = pen_now = 0.0
            for p in portfolios:
                outside_now += _value(p.units, state.prices)
            for m in members:
                acc_now += _value(m.acc, state.prices)
                pen_now += _value(m.pen, state.prices)
            flows["market_pnl"] = (state.cash + outside_now + acc_now + pen_now + (home.offset + prop_loan.offset) - opening
                                   - flows["interest"])
            rule_state["fy_pnl"] += flows["market_pnl"]
        if day in quarter_ends:
            # Every entitlement comes from one holdings snapshot and every price falls before anything is reinvested,
            # so the result does not depend on the order of the assets.
            received = [{"accumulation": [0.0, 0.0], "pension": [0.0, 0.0]} for _ in members]  # cash, franking credits
            for asset in assets:
                q = income[asset].annual_yield / 4
                if q <= 0:
                    continue
                per_unit = q * state.prices[asset]
                state.prices[asset] -= per_unit
                spec = income[asset]
                credit_ratio = spec.company_tax_rate / (1 - spec.company_tax_rate)
                for number, p in enumerate(portfolios):
                    outside_units = p.units[asset]
                    if outside_units:
                        cash = per_unit * outside_units
                        state.cash += cash
                        brought(number, cash)
                        for who, share in p.owners:
                            fy, part = members[who].fy, cash * share
                            fy["franked"] += part * spec.franked_fraction
                            fy["unfranked"] += part * (1 - spec.franked_fraction)
                            fy["credits"] += part * spec.franked_fraction * credit_ratio
                        flows["distributions"] += cash
                        log("distribution", cash, "outside", p.name, asset=asset)
                for m in members:
                    for account, units_map in (("accumulation", m.acc), ("pension", m.pen)):
                        if units_map[asset]:
                            cash = per_unit * units_map[asset]
                            received[m.index][account][0] += cash
                            received[m.index][account][1] += cash * spec.franked_fraction * credit_ratio
                            log("distribution", cash, account, m.name, asset=asset)
            for m in members:
                for account in ("accumulation", "pension"):
                    cash, credits = received[m.index][account]
                    if not cash:
                        continue
                    key = "acc" if account == "accumulation" else "pen"
                    m.fy[f"{key}_income"] += cash
                    m.fy[f"{key}_credits"] += credits
                    tax = 0.0
                    if account == "accumulation":
                        # Fund tax on income accrues as it is earned (as unit prices do), so a later transfer to pension
                        # or withdrawal cannot escape it; excess franking credits accrue as a credit.
                        tax = accumulation_earnings_tax(cash, 0.0, 0.0, credits, rules)["tax"]
                        m.fy["acc_tax_accrued"] += tax
                        own(m, "fund_tax", tax)
                    buy_super(m, account, cash - tax)
        for m in members:
            if day not in m.paydays:
                continue
            employment = m.employment
            grown = employment.factor(start, day)
            gross = employment.annual_salary * grown / 26
            sacrifice = employment.salary_sacrifice_per_payday * grown
            if add_business_days(day, employment.contribution_lag_business_days) > m.voluntary_deadline:
                # Salary sacrifice is not a mandated contribution: a fund cannot accept it after the age-75 deadline,
                # so the amount is paid as salary instead. The super guarantee continues.
                sacrifice = 0.0
            sg = super_guarantee(gross, m.fy["labour"] + m.fy["sacrifice"], rules)
            state.cash += gross - sacrifice
            m.fy["labour"] += gross - sacrifice
            m.fy["sacrifice"] += sacrifice
            own(m, "salary", gross - sacrifice)
            if day >= first_pension_age_day:
                # Employment income for the next Age Pension fortnight includes salary sacrifice (Services Australia). A
                # couple's test counts both people's wages from the older member's Age Pension age.
                m.work_bonus["earned"] += gross
            log("salary", gross - sacrifice, "outside", m.name, sacrifice=sacrifice, super_guarantee=sg)
            withheld = m.fy["withhold_per_pay"]
            if withheld > 0:
                state.cash -= withheld
                m.fy["withheld"] += withheld
                own(m, "tax_paid", withheld)
                log("payg_withholding", withheld, "outside", m.name)
            brought(m.index, gross - sacrifice - max(withheld, 0.0))
            if scenario.outside_contribution_per_payday is not None:
                per_payday = (scenario if m.index == 0 else scenario.partner).outside_contribution_per_payday
                if per_payday:
                    portfolios[m.index].saving_due += (
                        per_payday * (1 + scenario.outside_contribution_growth) ** _years_since(start, day))
            state.pending.append((add_business_days(day, employment.contribution_lag_business_days), sg + sacrifice, sacrifice,
                                  m.index))
        if day in joint_paydays and scenario.outside_contribution_per_payday is not None:
            portfolios[2].saving_due += (joint.contribution_per_payday
                                         * (1 + scenario.outside_contribution_growth) ** _years_since(start, day))
        if day in pension_paydays:
            pay_age_pension(rules, opening, opening_prop_debt, opening_value)
        arrived = [p for p in state.pending if p[0] == day] if state.pending else []
        if arrived:
            state.pending = [p for p in state.pending if p[0] != day]
        for _, amount, sacrifice, who in arrived:
            m = members[who]
            m.fy["concessional"] += amount
            if m.fy["concessional"] > m.fy["cap"].available + TOLERANCE:
                raise UnsupportedRule("Concessional contributions exceed the available cap; excess contributions are not modelled.")
            tax = rules["contributions_tax_rate"] * amount
            own(m, "employer_contributions", amount)
            own(m, "contributions_tax", tax)
            log("concessional_contribution", amount, "accumulation", m.name, contributions_tax=tax, salary_sacrifice=sacrifice)
            buy_super(m, "accumulation", amount - tax)
        for m in members:
            if day in m.nonconcessional:
                amount = m.nonconcessional.pop(day)
                if amount > state.cash + TOLERANCE:
                    raise ValueError("Non-concessional contributions must be funded from outside cash on hand.")
                if day > m.voluntary_deadline:
                    raise ValueError(f"A fund cannot accept a non-concessional contribution after {m.voluntary_deadline} "
                                     "(28 days after the end of the month the member turns 75).")
                # The year's cumulative total against the bring-forward state at 1 July, so earlier payments this year
                # are not counted twice.
                m.period = apply_non_concessional(m.fy["non_concessional"] + amount, rules, m.tsb_prior,
                                                  _under_75(m.person.born, rules), m.fy["ncc_period_start"])
                m.fy["non_concessional"] += amount
                state.cash -= amount
                log("non_concessional_contribution", amount, "accumulation", m.name)
                buy_super(m, "accumulation", amount)
            if m.schedule and day == m.schedule.commence:
                if day < m.access:
                    raise UnsupportedRule("An account-based pension needs an unrestricted condition of release; transition to retirement is not modelled.")
                require_tax_free_benefits(m.person.born, rules, day)
                balance = _value(m.acc, state.prices)
                account = m.tba or TransferBalanceAccount(rules["transfer_balance_cap"])
                # "Whole balance" moves as much as the transfer balance cap allows; the rest stays in accumulation.
                amount = min(balance, account.cap - account.balance) if m.schedule.amount is None else m.schedule.amount
                if amount > balance + TOLERANCE:
                    raise ValueError("Pension transfer exceeds the accumulation balance.")
                m.tba = account.credit(amount)
                fraction = amount / balance if balance > 0 else 0.0
                moved_cost = m.cost["accumulation"] * fraction
                m.cost["accumulation"] -= moved_cost
                m.cost["pension"] += moved_cost
                for asset in assets:
                    moved = m.acc[asset] * fraction
                    m.acc[asset] -= moved
                    m.pen[asset] += moved
                m.pension_minimum = minimum_pension_payment(amount, m.person.born, rules, commenced=day)
                m.pension_paid = 0.0
                log("pension_commencement", amount, "pension", m.name, transfer_balance=m.tba.balance, minimum=m.pension_minimum)
        if day == start or day.day == 1:
            retired = retired_from is not None and day >= retired_from
            if retired and rule_state["rate0"] is None:
                begin_retirement(day, closing if closing is not None else opening - opening_debt)
            base = scenario.retirement_spending if retired and scenario.retirement_spending is not None else scenario.annual_spending
            if (not retired and one_retired_from is not None and day >= one_retired_from
                    and scenario.one_retired_spending is not None):
                base = scenario.one_retired_spending
            factor = rule_state["factor"] if retired else 1.0
            spending_due.append((day, base * (1 + scenario.spending_growth) ** _years_since(start, day) * factor / 12))
            if prop and not tenure["moved"]:
                # The month's rent arrives in cash; its running costs fall due and are paid on an observation day.
                rent = monthly_rent(day)
                state.cash += rent
                flows["rent"] += rent
                for m, share in zip(members, prop_shares):
                    m.fy["rent"] += rent * share
                    brought(m.index, rent * share)
                log("rent", rent, "outside")
                estate["costs_due"].append(prop.running_costs * estate["value"] / 12)
            if home_terms:
                house["costs_due"].append(home_terms.running_costs * house["value"] / 12)
            if scenario.rent_paid_weekly and not tenure["moved"]:
                house["rent_due"].append(scenario.rent_paid_weekly * 52 / 12
                                         * (1 + scenario.rent_paid_growth) ** _years_since(start, day))
        household = members[0].fy  # the household's spending and shortfall for the year are kept with the first person's
        for loan, kind, repaid in ((home, "mortgage", "mortgage_repaid"), (prop_loan, "property_loan", "property_loan_repaid")):
            if day in loan.days and loan.owed() > TOLERANCE:
                loan.due += loan.scheduled(day)
            if observation is not None and loan.due > TOLERANCE:
                # Required repayments come before spending; they need a sale day when cash is short.
                need = min(loan.due, loan.owed())
                paid, short = pay_need(need, kind)
                loan.reduce(paid)
                flows[repaid] += paid
                # A missed repayment is a shortfall like unpaid spending; the arrears stay on the loan and accrue
                # interest.
                flows["shortfall"] += short
                household["shortfall"] += short
                log(f"{kind}_repayment", paid, "outside", requested=need, balance=loan.owed())
                loan.due = 0.0
        if observation is not None and (house["costs_due"] or house["rent_due"]):
            # Rent for the home you live in and the home's running costs come before spending, so a spending rule
            # never cuts them.
            for kind, due in (("rent_paid", house["rent_due"]), ("home_costs", house["costs_due"])):
                for need in due:
                    paid, short = pay_need(need, kind)
                    flows[kind] += paid
                    flows["shortfall"] += short
                    household["shortfall"] += short
                    log(kind, paid, "outside", requested=need)
            house["costs_due"], house["rent_due"] = [], []
        if observation is not None and estate["costs_due"]:
            for need in estate["costs_due"]:
                paid, short = pay_need(need, "property_costs")
                flows["property_costs"] += paid
                for m, share in zip(members, prop_shares):
                    m.fy["property_costs"] += paid * share
                flows["shortfall"] += short
                household["shortfall"] += short
                log("property_costs", paid, "outside", requested=need)
            estate["costs_due"] = []
        if observation is not None:
            for when, need in [s for s in spending_due if s[1] > 0]:
                paid, short = pay_need(need, "spending")
                flows["spending_paid"] += paid
                flows["shortfall"] += short
                household["spending"] += paid
                household["shortfall"] += short
                log("spending", paid, "outside", requested=need, scheduled=str(when))
            spending_due = []
            due = [l for l in state.liabilities if l["due"] <= day]
            state.liabilities = [l for l in state.liabilities if l["due"] > day]
            if couple:
                # Both returns settle on the same day: one person's refund helps to pay the other's bill, whoever was
                # entered first, before anything is sold or drawn back from the home loan.
                due.sort(key=lambda liability: liability["amount"] >= 0)
            for liability in due:
                m = members[OWNERS.index(liability["person"])] if couple else members[0]
                if liability["amount"] >= 0:
                    paid, short = pay_need(liability["amount"], "tax")
                    if short > TOLERANCE:
                        # Every account is exhausted: record the debt and continue, without the general interest charge.
                        flows["tax_unpaid"] += short
                        unpaid_tax.append({"financial_year": liability["financial_year"], "due": str(day), "amount": short})
                    own(m, "tax_paid", paid)
                else:
                    state.cash -= liability["amount"]
                    own(m, "tax_paid", liability["amount"])
                    brought(m.index, -liability["amount"])
                log("tax_settlement", liability["amount"], "outside", m.name, financial_year=liability["financial_year"])
            for item in [d for d in state.division_296 if d["due"] <= day]:
                # Released from super (accumulation first, then the pension); any remainder is paid personally.
                m = members[OWNERS.index(item["person"])] if couple else members[0]
                released = sell_units(m, "accumulation", item["amount"])
                released += sell_units(m, "pension", item["amount"] - released)
                paid, short = pay_need(item["amount"] - released, "tax") if item["amount"] - released > TOLERANCE else (0.0, 0.0)
                if short > TOLERANCE:
                    flows["tax_unpaid"] += short
                    unpaid_tax.append({"financial_year": item["financial_year"], "due": str(day), "amount": short})
                own(m, "division_296", released + paid)
                log("division_296_payment", released + paid, "super", m.name, financial_year=item["financial_year"],
                    released_from_super=released)
            state.division_296 = [d for d in state.division_296 if d["due"] > day]
            if day in month_ends:
                for m in members:
                    if m.tba is None:
                        continue
                    months_left = (rules.end.year - day.year) * 12 + rules.end.month - day.month + 1
                    instalment = max(0.0, m.pension_minimum - m.pension_paid) / months_left
                    if instalment > TOLERANCE:
                        paid = sell_units(m, "pension", instalment)
                        m.pension_paid += paid
                        state.cash += paid
                        own(m, "pension_payments", paid)
                        brought(m.index, paid)
                        log("pension_payment", paid, "pension", m.name, purpose="minimum")
            # New money is invested at each observation close, after the day's needs: either all cash above the
            # buffer, or the scheduled payday contributions as far as cash above the buffer allows (no catch-up).
            # From the retirement date all cash above the buffer is reinvested, such as unspent pension payments.
            retired = retired_from is not None and day >= retired_from
            for loan in linked:
                if retired:
                    loan.to_return = 0.0  # from now on the account is there to be spent
                above = -loan.room()
                if above > TOLERANCE:
                    # The loan has fallen below what the account holds; the rest saves no interest and is spare cash again.
                    from_offset(loan, above, "above the loan")
                    state.cash += above
            available = state.cash - scenario.cash_buffer
            by_due = not retired and scenario.outside_contribution_per_payday is not None
            amount = min(sum([p.saving_due for p in portfolios]), available) if by_due else available
            filling = [loan for loan in linked if loan.terms.offset_share > 0]
            if by_due and filling:
                # Earlier leftovers are in the accounts, so they help to pay a fixed contribution that cash above the
                # buffer does not cover. They keep what the buffer is short of.
                due = sum([p.saving_due for p in portfolios])
                moved = min(due - max(amount, 0.0), sum([loan.offset for loan in filling]) + min(available, 0.0))
                if moved > TOLERANCE:
                    amount = max(amount, 0.0) + moved
                    state.cash += moved
                    for loan in reversed(filling):
                        part = min(moved, loan.offset)
                        if part > TOLERANCE:
                            from_offset(loan, part, "investment")
                            moved -= part
            if amount > (TOLERANCE if by_due else smallest):
                shared = amount  # what the loans' shares are taken from
                if not by_due:
                    # First what bills took from an account since spare cash last went in, so that the chosen shares are of
                    # what is really saved, however small the buffer; then each share, until all that is owed is offset.
                    filled = []
                    for loan in linked:
                        room = loan.room()
                        if room > TOLERANCE:
                            back = min(shared, loan.to_return, room)
                            shared -= back
                            filled.append((loan, room, back))
                    for loan, room, back in filled:
                        deposit = back + min(shared * loan.terms.offset_share, room - back)
                        loan.to_return -= back
                        into_offset(loan, deposit)
                        amount -= deposit
                if mortgage and mortgage.extra_share > 0 and home.room() > TOLERANCE:
                    # The chosen share of what would be invested pays the loan down instead, while anything is owed that
                    # no offset account covers.
                    extra = min(shared * mortgage.extra_share, home.room())
                    state.cash -= extra
                    home.reduce(extra)
                    if owed() > 0:
                        home.redraw += extra
                    flows["mortgage_repaid"] += extra
                    log("mortgage_extra_repayment", extra, "outside", balance=owed())
                    amount -= extra
                if amount > TOLERANCE:
                    state.cash -= amount
                    invest(amount, by_due)
            if by_due and state.cash - scenario.cash_buffer > smallest:
                # After a fixed contribution, the cash left above the buffer goes into the accounts, one after the other;
                # without a share of savings for an account, only what bills took from it goes back.
                for loan in linked:
                    spare = state.cash - scenario.cash_buffer
                    if spare > TOLERANCE and takes_leftovers(loan):
                        returned = min(spare if loan.terms.offset_share > 0 else loan.to_return, spare, loan.room())
                        into_offset(loan, returned)
                        loan.to_return = max(0.0, loan.to_return - returned)
            for p in portfolios:
                p.saving_due = 0.0
        if day == rules.end:
            for m, assessment, record in zip(members, assess_household(), (annual, partner_annual)):
                close_year(m, assessment, rules, record)
        if (day + timedelta(days=1)).day == 1:
            # Interest accrued over the month is charged to each loan on its last day, and the property's value grows.
            home.charge_month()
            prop_loan.charge_month()
            if prop and not tenure["moved"]:
                flows["property_growth"] = estate["value"] * monthly_growth
                estate["value"] += flows["property_growth"]
            if home_terms:
                # A moved-in home is in total wealth, so its growth is a household flow like the property's was; an
                # entered home's growth is in no total.
                growth = "property_growth" if tenure["moved"] else "home_growth"
                flows[growth] = house["value"] * home_growth
                house["value"] += flows[growth]
        outside_value = acc_value = pen_value = 0.0
        for p in portfolios:
            p.value = _value(p.units, state.prices)
            outside_value += p.value
        for m in members:
            m.acc_value, m.pen_value = _value(m.acc, state.prices), _value(m.pen, state.prices)
            acc_value += m.acc_value
            pen_value += m.pen_value
        held = home.offset + prop_loan.offset
        assets_total = state.cash + outside_value + acc_value + pen_value + held
        expected = (opening + flows["market_pnl"] + flows["salary"] + flows["employer_contributions"] + flows["interest"]
                    + flows["age_pension"] + flows["rent"]
                    - flows["contributions_tax"] - flows["spending_paid"] - flows["tax_paid"] - flows["fund_tax"]
                    - flows["division_296"] - flows["mortgage_repaid"] - flows["property_costs"]
                    - flows["property_loan_repaid"] - flows["home_costs"] - flows["rent_paid"])
        if abs(assets_total - expected) > 1e-6 + 1e-11 * abs(expected):
            raise ArithmeticError(f"Ledger reconciliation failed on {day}: {assets_total} != {expected}.")
        mortgage_owed, property_owed = owed(), prop_loan.owed()
        for name, now, before, interest, repaid in (
                ("Mortgage", mortgage_owed, opening_debt, flows["mortgage_interest"], flows["mortgage_repaid"]),
                ("Investment loan", property_owed, opening_prop_debt, flows["property_interest"], flows["property_loan_repaid"])):
            if abs(now - (before + interest - repaid)) > 1e-6 + 1e-11 * abs(now):
                raise ArithmeticError(f"{name} reconciliation failed on {day}: {now} != {before + interest - repaid}.")
        if (not tenure["moved"]
                and abs(estate["value"] - opening_value - flows["property_growth"]) > 1e-6 + 1e-11 * estate["value"]):
            raise ArithmeticError(f"Property value reconciliation failed on {day}.")
        # Spendable wealth leaves out the investment property and its loan: this version never sells the property.
        spendable = assets_total - mortgage_owed
        # A home you moved into stays in total wealth; its loan is now the home loan, already in ``spendable``.
        home_in_wealth = house["value"] if tenure["moved"] else 0.0
        total = spendable + estate["value"] - property_owed + home_in_wealth
        closing, closing_assets = spendable, assets_total
        if rule_state["fy_open"] is None:
            rule_state["fy_open"] = spendable  # opening wealth for the first year's return
        pending_total = sum(p[1] for p in state.pending)
        liabilities_total = sum(l["amount"] for l in state.liabilities)
        for name, value in (("cash", state.cash), ("outside_investments", outside_value), ("accumulation", acc_value),
                            ("pension", pen_value), ("mortgage", mortgage_owed), ("property_value", estate["value"]),
                            ("property_loan", property_owed), ("home_value", house["value"]),
                            ("home_in_wealth", home_in_wealth), ("total", total), ("spendable", spendable),
                            ("pending_contributions", pending_total), ("tax_liabilities", liabilities_total)):
            columns[name][position] = value
        for name, value in flows.items():
            columns[name][position] = value
        if offset_on:
            for column, value in zip(offset_columns, (held, sum(saved), prop_loan.offset, saved[1])):
                column[position] = value
        if couple:
            for column, item, name in own_values:
                column[position] = getattr(item, name)
            for m in members:
                for name, value in m.flows.items():
                    if value:
                        columns[f"{name}_{m.name}"][position] = value
        # What the quiet days after this one need to know (see the top of the loop).
        arrivals = {p[0] for p in state.pending}
        waiting = bool(spending_due or any([p.saving_due for p in portfolios]) or house["costs_due"] or house["rent_due"]
                       or estate["costs_due"] or home.due > TOLERANCE or prop_loan.due > TOLERANCE)
        falling_due = [item["due"] for item in (*state.liabilities, *state.division_296)]
        tax_from = min(max((min(falling_due) - start).days, 0), count) if falling_due else count
        if check_from <= position <= check_to:
            retire_now = reached(position, total, spendable)
        position += 1
    # One array per column: NumPy gives each list the dtype pandas inferred from a list of row dictionaries.
    daily = pd.DataFrame({name: np.array(values) for name, values in columns.items()},
                         index=pd.DatetimeIndex(pd.Index(days, dtype=object), name="Date"))
    last = end
    unassessed = None
    if last != members[0].fy["rules"].end:
        years = [m.fy for m in members]
        total_of = lambda name: years[0][name] if len(years) == 1 else sum(fy[name] for fy in years)
        realised = [e for fy in years for e in fy["events"]]
        unassessed = {"financial_year": years[0]["rules"].financial_year, "through": str(last), "labour_income": total_of("labour"),
                      "franked_distributions": total_of("franked"), "unfranked_distributions": total_of("unfranked"),
                      "franking_credits": total_of("credits"), "capital_gain_events": len(realised),
                      "net_realised_gains": sum(e.amount for e in realised),
                      "concessional_contributions": total_of("concessional"), "accumulation_income": total_of("acc_income"),
                      "interest": total_of("interest"), "payg_withheld": total_of("withheld"), "age_pension": total_of("age_pension")}
        # Tax already incurred on the partial year: assessed as if the year ended here (full-year thresholds), less
        # withholding. An estimate for closing-wealth reporting; the fund's realised-gain tax is not included.
        partial = [part.net_tax + part.division_293_tax - fy["withheld"] for part, fy in zip(assess_household(), years)]
        unassessed["estimated_tax"] = partial[0] if len(partial) == 1 else sum(partial)
        if couple:
            unassessed["estimated_tax_by_person"] = {m.name: value for m, value in zip(members, partial)}
    everyone = lambda values: values[0] if len(values) == 1 else sum(values)
    outstanding = {"tax_liabilities": [dict(l, due=str(l["due"])) for l in state.liabilities],
                   "division_296": [dict(d, due=str(d["due"])) for d in state.division_296],
                   "unpaid_tax": unpaid_tax,
                   "unassessed_year": unassessed,
                   "pending_contributions": [{"due": str(p[0]), "amount": p[1]} for p in state.pending],
                   "unscheduled_spending": [{"scheduled": str(d), "amount": a} for d, a in spending_due if a > 0],
                   "mortgage": owed(), "property_loan": prop_loan.owed(), "property_value": estate["value"],
                   # What offset accounts hold: together, then each loan's own once an investment loan has one too.
                   **({"offset_account": home.offset + prop_loan.offset} if offset_on else {}),
                   **({f"{loan.account.replace(' ', '_')}_held": loan.offset for loan in linked} if property_offset_on else {}),
                   "rental_loss_carried_forward": everyone([m.carried for m in members]),
                   "capital_losses_carried_forward": everyone([m.losses_bf for m in members]),
                   "unused_concessional": members[0].unused,
                   "total_super_balance_30_june": everyone([m.tsb_prior for m in members])}
    if couple:
        outstanding["by_person"] = {m.name: {"rental_loss_carried_forward": m.carried,
                                             "capital_losses_carried_forward": m.losses_bf, "unused_concessional": m.unused,
                                             "total_super_balance_30_june": m.tsb_prior} for m in members}
    return LedgerResult(daily, pd.DataFrame(events), annual, outstanding, person.retirement_date,
                        *((partner_annual, members[1].person.retirement_date, retired_from) if couple else ()))


def _default_weights(weights, units, assets, name):
    if weights:
        return _weights(weights, assets, name)
    total = sum(units.values())
    return {a: units.get(a, 0.0) / total for a in assets} if total > 0 else None


def _years_since(start, day):
    """Whole financial years elapsed since the opening date's year; spending steps up each 1 July."""
    return int(financial_year_of(day)[:4]) - int(financial_year_of(start)[:4])


def _under_75(born, rules: RuleSet):
    # Under 75 at any time in the year means under 75 on 1 July.
    return age_on(born, rules.start) < 75
