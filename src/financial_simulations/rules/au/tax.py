"""Australian resident individual income tax for one full income year.

Scope: full-year resident, no dependants, entitled to the full tax-free
threshold: a single person (``assess``) or the two members of a couple living
together (``assess_couple``, which adds the couple's seniors offset and the
family Medicare rules). A person eligible for the seniors and pensioners tax
offset (``sapto_eligible``) gets SAPTO on rebate income and the higher senior
Medicare levy low-income thresholds. Unsupported situations (foreign tax
beyond the $1,000 no-calculation limit) raise ``UnsupportedRule`` rather than
being approximated.

Capital gains carry a category. ``standard`` is an event before the 1 July
2027 reform. ``deferred`` is the pre-reform part of a gain on an asset held
on 30 June 2027 and realised later; it keeps the 50% discount when the
12-month test is met at the realisation event. ``post_reform`` is a gain
accruing from 1 July 2027 on an indexed cost base: it is never discounted
and enters the 30% minimum tax (Act No. 49, 2026).
"""

from dataclasses import dataclass, field
from datetime import date
from math import ceil, floor, isfinite

from financial_simulations.dates import as_date
from financial_simulations.rules.au.parameters import RuleSet, UnsupportedRule


def _amount(value, name, *, negative=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
    if value < 0 and not negative:
        raise ValueError(f"{name} must be nonnegative.")
    return float(value)


CATEGORIES = ("standard", "deferred", "post_reform")


def twelve_month_anniversary(acquired: date) -> date:
    """The last day on which an asset acquired on ``acquired`` is not yet held 12 months."""
    try:
        return acquired.replace(year=acquired.year + 1)
    except ValueError:  # acquired 29 February
        return date(acquired.year + 1, 3, 1)


def held_twelve_months(acquired, event) -> bool:
    """At least 12 months, excluding the acquisition and event days (ATO CGT discount)."""
    return as_date(event) > twelve_month_anniversary(as_date(acquired))


@dataclass(frozen=True)
class CapitalGainEvent:
    """One CGT event: gain (positive) or loss (negative) in AUD, with ownership dates and category."""

    acquired: date
    event: date
    amount: float
    category: str = "standard"

    def __post_init__(self):
        object.__setattr__(self, "acquired", as_date(self.acquired))
        object.__setattr__(self, "event", as_date(self.event))
        object.__setattr__(self, "amount", _amount(self.amount, "Capital gain", negative=True))
        if self.event < self.acquired:
            raise ValueError("A CGT event cannot precede acquisition.")
        if self.category not in CATEGORIES:
            raise ValueError(f"Capital gain category must be one of {CATEGORIES}.")

    @property
    def discount_eligible(self) -> bool:
        return self.category != "post_reform" and self.amount > 0 and held_twelve_months(self.acquired, self.event)


def checked_event(acquired: date, event: date, amount: float, category: str) -> CapitalGainEvent:
    """A ``CapitalGainEvent`` whose dates and category the caller has already checked, made without repeating the checks.

    The ledger makes tens of thousands of them in a run, from its own parcels and days (ADR 0073).
    """
    if not -1e300 < amount < 1e300:
        raise ValueError("Capital gain must be a finite number.")
    made = object.__new__(CapitalGainEvent)
    made.__dict__.update(acquired=acquired, event=event, amount=float(amount), category=category)
    return made


def quarter_number(day) -> int:
    day = as_date(day)
    return day.year * 4 + (day.month - 1) // 3


def indexation_factor(expenditure_day, event_day, cpi_annual) -> float:
    """CPI(event quarter) / CPI(expenditure quarter) on an assumed constant-growth CPI path.

    s960-275: rounded to 3 decimal places (half up); a factor of 1 or less
    gives no indexation.
    """
    return indexation_for_quarters(quarter_number(event_day) - quarter_number(expenditure_day), cpi_annual)


def indexation_for_quarters(quarters: int, cpi_annual: float) -> float:
    """``indexation_factor`` for a whole number of quarters between expenditure and event."""
    factor = (1 + cpi_annual) ** (quarters / 4)
    factor = floor(factor * 1000 + 0.5) / 1000
    return factor if factor > 1 else 1.0


def post_reform_gain(cost, proceeds, expenditure_day, event_day, acquired, cpi_annual) -> float:
    """Gain or loss accruing from 1 July 2027: indexed cost base if held 12 months, never creating a loss.

    ``acquired`` is the original acquisition date: the 1 July 2027 deemed
    reacquisition is disregarded for the 12-month test.
    """
    factor = indexation_factor(expenditure_day, event_day, cpi_annual) if held_twelve_months(acquired, event_day) else 1.0
    if proceeds > cost * factor:
        return proceeds - cost * factor
    return min(0.0, proceeds - cost)


@dataclass(frozen=True)
class IncomeYear:
    """Inputs for one income year. Amounts are AUD; franked dividends are cash received."""

    labour_income: float = 0.0
    work_related_expenses: float = 0.0
    interest: float = 0.0
    unfranked_dividends: float = 0.0
    franked_dividends: float = 0.0
    franking_credits: float = 0.0
    other_assessable_income: float = 0.0
    foreign_income: float = 0.0
    foreign_tax_paid: float = 0.0
    capital_events: tuple[CapitalGainEvent, ...] = ()
    capital_losses_brought_forward: float = 0.0
    minimum_tax_exempt: bool = False
    deductible_super_contributions: float = 0.0
    other_deductions: float = 0.0
    excess_concessional_contributions: float = 0.0
    reportable_fringe_benefits: float = 0.0
    reportable_employer_super: float = 0.0
    low_tax_contributions: float = 0.0
    private_hospital_cover: bool = True
    sapto_eligible: bool = False

    def __post_init__(self):
        for name in ("labour_income", "work_related_expenses", "interest", "unfranked_dividends", "franked_dividends",
                     "franking_credits", "other_assessable_income", "foreign_income", "foreign_tax_paid",
                     "capital_losses_brought_forward", "deductible_super_contributions", "other_deductions",
                     "excess_concessional_contributions", "reportable_fringe_benefits", "reportable_employer_super",
                     "low_tax_contributions"):
            object.__setattr__(self, name, _amount(getattr(self, name), name))
        object.__setattr__(self, "capital_events", tuple(self.capital_events))
        if not all(isinstance(e, CapitalGainEvent) for e in self.capital_events):
            raise ValueError("Supply CapitalGainEvent objects.")


@dataclass(frozen=True)
class TaxAssessment:
    taxable_income: int
    net_capital_gain: float
    capital_losses_carried_forward: float
    work_related_deduction: float
    basic_tax: float
    lito: float
    wato: float
    excess_concessional_offset: float
    foreign_income_tax_offset: float
    income_tax_after_offsets: float
    minimum_tax_capital_gain: float
    capital_gains_minimum_tax: float
    medicare_levy: float
    medicare_levy_surcharge: float
    franking_offset: float
    net_tax: float
    division_293_tax: float
    lines: dict = field(default_factory=dict)
    sapto: float = 0.0


def net_capital_gain(events, losses_brought_forward, discount, *, with_minimum_tax_base=False):
    """Losses reduce deferred gains, then post-reform gains; before the reform, non-discount then discountable gains.

    From 2027-28, s102-5 steps 1 and 2 (as amended by Act No. 49, 2026) require
    losses to reduce deferred non-residential gains before other
    non-residential gains; only the order within a category is the
    taxpayer's choice. Within the deferred gains, non-discount gains go first
    (the favourable choice). Current-year and carried-forward losses follow
    the same category order, so they are applied as one amount. Earlier years
    keep the favourable order of non-discount gains, then discountable gains.
    The discount applies to the remaining discountable gains, and unused
    losses carry forward. With ``with_minimum_tax_base``, also return the
    post-reform gains remaining after losses (the minimum tax capital gain,
    before gifts).
    """
    losses = -sum(e.amount for e in events if e.amount < 0) + losses_brought_forward
    # (category, discount eligible) in loss order; a year has either standard or reform categories, not both.
    order = [("deferred", False), ("deferred", True), ("post_reform", False), ("standard", False), ("standard", True)]
    gains = {key: [] for key in order}
    for e in events:
        if e.amount > 0:
            gains[e.category, e.discount_eligible].append(e.amount)
    pools = [sum(gains[key]) for key in order]
    for i, pool in enumerate(pools):
        used = min(losses, pool)
        pools[i], losses = pool - used, losses - used
    gain = sum(pool * (1 - discount) if eligible else pool for pool, (_, eligible) in zip(pools, order))
    result = (gain, losses)
    return (*result, pools[2]) if with_minimum_tax_base else result


def bracket_tax(taxable_income, thresholds, rates):
    tax = 0.0
    for i, (threshold, rate) in enumerate(zip(thresholds, rates)):
        upper = thresholds[i + 1] if i + 1 < len(thresholds) else float("inf")
        tax += max(0.0, min(taxable_income, upper) - threshold) * rate
    return tax


def low_income_tax_offset(taxable_income, lito):
    if taxable_income <= lito["first_threshold"]:
        return float(lito["maximum"])
    if taxable_income <= lito["second_threshold"]:
        return lito["maximum"] - lito["first_taper"] * (taxable_income - lito["first_threshold"])
    return max(0.0, lito["second_base"] - lito["second_taper"] * (taxable_income - lito["second_threshold"]))


def rebate_income(taxable_income, year: "IncomeYear") -> float:
    """ATO rebate income: taxable income plus reportable super contributions and reportable fringe benefits.

    Net investment losses are nil here, because a loss year has nil taxable income in this model. Reportable
    fringe benefits are taken at their full (non-exempt employer) amount.
    """
    return (taxable_income + year.reportable_employer_super + year.deductible_super_contributions
            + year.reportable_fringe_benefits)


def seniors_pensioners_offset(rebate, rules: RuleSet) -> float:
    """SAPTO for a single person: the maximum less 12.5c per dollar of rebate income above the shading-out
    threshold, rounded up to the whole dollar; nil at or above the cut-out threshold."""
    sapto = rules["sapto"]
    if rebate >= sapto["cut_out"]:
        return 0.0
    return float(max(0, ceil(round(sapto["maximum"] - sapto["taper"] * max(0.0, rebate - sapto["shade_out"]), 6))))


def medicare_levy(taxable_income, rules: RuleSet, *, senior=False):
    """Medicare levy with the low-income reduction; ``senior`` uses the thresholds for a person entitled to SAPTO."""
    if senior:
        lower, upper = rules["medicare_sapto_lower"], rules["medicare_sapto_upper"]
    else:
        lower, upper = rules["medicare_low_income_lower"], rules["medicare_low_income_upper"]
    full = rules["medicare_levy_rate"] * taxable_income
    if taxable_income <= lower:
        return 0.0
    return min(full, rules["medicare_low_income_shade_rate"] * (taxable_income - lower)) if taxable_income <= upper else full


def medicare_levy_surcharge(mls_income, surcharge_base, rules: RuleSet):
    rate = 0.0
    for threshold, tier in zip(rules["mls_single_thresholds"], rules["mls_rates"]):
        if mls_income > threshold:
            rate = tier
    return rate * surcharge_base


@dataclass(frozen=True)
class _BeforeOffsets:
    """One person's year worked through to income tax before offsets, for ``assess`` and ``assess_couple``."""

    taxable: int
    gain: float
    losses_left: float
    work_deduction: float
    standard: float
    assessable: float
    deductions: float
    basic: float
    lito: float
    wato: float
    excess_offset: float
    minimum_base: float
    minimum_tax: float


def _before_offsets(year: IncomeYear, rules: RuleSet) -> _BeforeOffsets:
    if year.foreign_tax_paid > 1000:
        raise UnsupportedRule("Foreign income tax offsets above the $1,000 no-calculation limit are not implemented.")
    reform = as_date(rules["cgt_reform_start"])
    for day, category in dict.fromkeys((event.event, event.category) for event in year.capital_events):
        if not rules.covers(day):
            raise ValueError(f"CGT event {day} is outside the {rules.financial_year} income year.")
        if (day >= reform) != (category != "standard"):
            raise ValueError("CGT events from 1 July 2027 must be deferred or post_reform; earlier events standard.")
        if day >= reform and "minimum_capital_gains_rate" not in rules.parameters:
            raise UnsupportedRule("This rule set has no minimum capital gains tax for post-reform events.")
    if year.franking_credits > 0 and year.franked_dividends <= 0:
        raise ValueError("Franking credits require franked dividends.")
    gain, losses_left, minimum_base = net_capital_gain(year.capital_events, year.capital_losses_brought_forward,
                                                       rules["cgt_discount_individual"], with_minimum_tax_base=True)
    standard = min(rules["standard_deduction_maximum"], year.labour_income)
    work_deduction = max(year.work_related_expenses, standard)
    assessable = (year.labour_income + year.interest + year.unfranked_dividends + year.franked_dividends
                  + year.franking_credits + year.other_assessable_income + year.foreign_income + gain
                  + year.excess_concessional_contributions)
    deductions = work_deduction + year.deductible_super_contributions + year.other_deductions
    # Taxable income is assessed in whole dollars; a loss year has nil taxable income here.
    taxable = max(0, floor(assessable - deductions))
    basic = bracket_tax(taxable, rules["resident_tax_thresholds"], rules["resident_tax_rates"])
    lito = low_income_tax_offset(taxable, rules["lito"])
    wato = 0.0
    if "wato" in rules.parameters and year.labour_income - work_deduction > rules["wato"]["net_labour_income_above"]:
        wato = float(rules["wato"]["amount"])
    excess_offset = rules["contributions_tax_rate"] * year.excess_concessional_contributions
    # Division 119: 30% of the minimum tax capital gain less the basic tax attributable to it
    # (tax with and without the gain), rounded down to whole dollars. It is extra income tax
    # before offsets, so the non-refundable offsets can reduce it (Treasury's 2026 explainer).
    minimum_tax = 0.0
    minimum_base = min(minimum_base, float(taxable))
    if minimum_base > 0 and not year.minimum_tax_exempt:
        without = bracket_tax(max(0.0, taxable - minimum_base), rules["resident_tax_thresholds"], rules["resident_tax_rates"])
        # Round away floating-point noise below a cent before the statutory round-down.
        minimum_tax = max(0.0, floor(round(rules["minimum_capital_gains_rate"] * minimum_base - (basic - without), 6)))
    return _BeforeOffsets(taxable, gain, losses_left, work_deduction, standard, assessable, deductions, basic, lito, wato,
                          excess_offset, minimum_base, minimum_tax)


def _income_for_surcharge(year: IncomeYear, taxable) -> float:
    return taxable + year.reportable_fringe_benefits + year.reportable_employer_super + year.deductible_super_contributions


def _assessment(year: IncomeYear, rules: RuleSet, before: _BeforeOffsets, sapto: float, levy: float,
                surcharge: float) -> TaxAssessment:
    """The assessment, given the offset and the Medicare amounts that depend on whether there is a partner."""
    taxable, foreign_offset = before.taxable, year.foreign_tax_paid
    lito, wato, excess_offset = before.lito, before.wato, before.excess_offset
    # SAPTO is non-refundable, like LITO: together they can reduce income tax to nil but not below.
    gross = before.basic + before.minimum_tax
    after_offsets = max(0.0, gross - lito - wato - sapto - excess_offset - foreign_offset)
    division = rules["division_293"]
    income_293 = taxable + year.reportable_fringe_benefits
    div293 = division["rate"] * min(year.low_tax_contributions,
                                    max(0.0, income_293 + year.low_tax_contributions - division["threshold"]))
    net = after_offsets + levy + surcharge - year.franking_credits
    return TaxAssessment(taxable, before.gain, before.losses_left, before.work_deduction, before.basic, min(lito, gross),
                         min(wato, max(0.0, gross - lito)),
                         excess_offset, foreign_offset, after_offsets, before.minimum_base, before.minimum_tax, levy,
                         surcharge, year.franking_credits, net,
                         div293, {"assessable_income": before.assessable, "deductions": before.deductions,
                                  "standard_deduction_available": before.standard, "income_for_division_293": income_293,
                                  "rebate_income": rebate_income(taxable, year), "sapto_entitlement": sapto},
                         min(sapto, max(0.0, gross - lito - wato)))


def assess(year: IncomeYear, rules: RuleSet, *, last_day=None) -> TaxAssessment:
    """Assess one resident income year. ``last_day`` bounds CGT event dates (defaults to year end)."""
    before = _before_offsets(year, rules)
    taxable = before.taxable
    sapto = seniors_pensioners_offset(rebate_income(taxable, year), rules) if year.sapto_eligible else 0.0
    # Entitlement to at least $1 of SAPTO gives the higher senior Medicare low-income thresholds.
    levy = medicare_levy(taxable, rules, senior=sapto >= 1)
    surcharge = 0.0
    if not year.private_hospital_cover:
        surcharge = medicare_levy_surcharge(_income_for_surcharge(year, taxable), taxable + year.reportable_fringe_benefits,
                                            rules)
    return _assessment(year, rules, before, sapto, levy, surcharge)


# ------------------------------------------------------------------ couples (docs/methodology/couples.md, ADR 0071)


def seniors_threshold(base: float, rules: RuleSet) -> float:
    """The rebate income above which a seniors and pensioners offset of ``base`` shades out (1936 Act Regulations
    2025 s 9(4) to (8)): the income at which the year's first tax rate has used up the offset and the regulations'
    low income amount, or, above $37,000, the same at the second rate. Rounded up to a whole dollar."""
    rule, free = rules["couple_sapto"], rules["resident_tax_thresholds"][0]
    first, second = rules["resident_tax_rates"][:2]
    threshold = free + (rule["rebate_maximum"] + base) / first
    if threshold > rule["second_rate_from"]:
        combined = rule["rebate_reduction"] + second
        threshold = (first * free + rule["rebate_maximum"] + base + rule["second_rate_from"] * (combined - first)) / combined
    return float(ceil(round(threshold, 6)))


def couple_seniors_offsets(rebates, taxables, taxes, eligible, rules: RuleSet) -> tuple[float, float]:
    """Each member's seniors and pensioners offset (s 160AAAA; 1936 Act Regulations 2025 ss 9 to 12).

    ``rebates`` and ``taxables`` are each person's rebate income and taxable income, ``taxes`` their income tax before
    any offset, and ``eligible`` whether each is of Age Pension age. A person is entitled while half the couple's
    combined rebate income is below the cut-out; the amount depends on their own rebate income. When both are
    entitled, an amount one cannot use passes to the other, whose shading-out threshold is then worked out again on
    the larger amount (s 12).
    """
    rule = rules["couple_sapto"]
    base = float(rule["maximum"])
    cut_out = ceil(round(base / rule["taper"] + seniors_threshold(base, rules), 6))
    entitled = [who and sum(rebates) / 2 < cut_out for who in eligible]

    def amount(limit, rebate):
        over = max(0.0, rebate - seniors_threshold(limit, rules))
        return float(max(0, ceil(round(limit - rule["taper"] * over, 6))))

    offsets = [amount(base, rebate) if who else 0.0 for who, rebate in zip(entitled, rebates)]
    if all(entitled):
        for giver, taker in ((0, 1), (1, 0)):
            excess = base - taxes[giver]
            if excess <= 0 or offsets[taker] >= base:
                continue
            given = excess if taxables[giver] <= rule["transfer_from"] else max(
                0.0, base - (taxables[giver] - rule["transfer_from"]) * rule["transfer_rate"])
            if given > 0:
                offsets[giver] = amount(base - excess, rebates[giver])
                offsets[taker] = amount(base + given, rebates[taker])
                break
    return tuple(offsets)


def family_medicare_levies(taxables, seniors, rules: RuleSet) -> tuple[float, float]:
    """Each member's Medicare levy with the family reduction (Medicare Levy Act 1986 s 8, no children).

    Nothing is payable while the couple's combined taxable income is at or below the family threshold, which is higher
    for a person entitled to the seniors offset (``seniors``). Above it each levy falls by 2% of the threshold less 8%
    of the excess, shared by taxable income when both would pay; what one cannot use reduces the other's levy.
    """
    family, income = rules["medicare_family_threshold"], sum(taxables)
    own = [medicare_levy(taxable, rules, senior=senior) for taxable, senior in zip(taxables, seniors)]
    reductions = []
    for i, senior in enumerate(seniors):
        threshold = family["sapto" if senior else "ordinary"]
        if income <= threshold:
            reductions.append(own[i])
            continue
        reduction = max(0.0, rules["medicare_levy_rate"] * threshold - family["shade_rate"] * (income - threshold))
        reductions.append(reduction * taxables[i] / income if own[1 - i] > 0 else reduction)
    return tuple(max(0.0, own[i] - reductions[i] - (max(0.0, reductions[1 - i] - own[1 - i]) if own[1 - i] > 0 else 0.0))
                 for i in (0, 1))


def family_surcharges(years, taxables, rules: RuleSet) -> tuple[float, float]:
    """Each member's Medicare levy surcharge (Medicare Levy Act 1986 s 8D): the tier comes from the couple's combined
    income for surcharge purposes, and a person whose own is at or below the low-income threshold pays none. A spouse
    is a dependant for this purpose, so both need hospital cover for either to be free of it."""
    if all(year.private_hospital_cover for year in years):
        return 0.0, 0.0
    incomes = [_income_for_surcharge(year, taxable) for year, taxable in zip(years, taxables)]
    rate = 0.0
    for threshold, tier in zip(rules["mls_family_thresholds"], rules["mls_rates"]):
        if sum(incomes) > threshold:
            rate = tier
    return tuple(rate * (taxable + year.reportable_fringe_benefits) if income > rules["medicare_low_income_lower"] else 0.0
                 for year, taxable, income in zip(years, taxables, incomes))


def assess_couple(years, rules: RuleSet) -> tuple[TaxAssessment, TaxAssessment]:
    """Assess both members of a couple who live together all year and have no dependants.

    Income tax is worked out for each person alone; only the seniors offset, the Medicare levy reduction and the
    surcharge look at the two together.
    """
    before = [_before_offsets(year, rules) for year in years]
    taxables = [part.taxable for part in before]
    offsets = couple_seniors_offsets([rebate_income(taxable, year) for taxable, year in zip(taxables, years)], taxables,
                                     [part.basic + part.minimum_tax for part in before],
                                     [year.sapto_eligible for year in years], rules)
    levies = family_medicare_levies(taxables, [offset >= 1 for offset in offsets], rules)
    surcharges = family_surcharges(years, taxables, rules)
    return tuple(_assessment(year, rules, part, offset, levy, surcharge)
                 for year, part, offset, levy, surcharge in zip(years, before, offsets, levies, surcharges))
