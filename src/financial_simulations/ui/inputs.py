"""The Plan page: every input, in tabs. Each widget writes straight into the plan dictionary in session state.

A plan is for one person or a couple (ADR 0070). Fields about one person are drawn by functions that take the *holder* of
that person's sections (``plan.holders``) and a key prefix, so both people use the same code: the prefix is empty for the
first person, whose widget keys are those of a single plan, and ``p_`` for the partner.
"""

import calendar
from datetime import date
import os

import streamlit as st

from financial_simulations.data.plan_markets import CUSTOM_TICKERS, FUND_TICKERS, TICKERS, describe, native_currency
from financial_simulations.data.ticker_store import download, market, stored_symbols
from financial_simulations.retirement.paths import most_workers
from financial_simulations.retirement.ledger import Mortgage
from financial_simulations.retirement.plan import (COUPLE_MINIMUM_INVESTMENT, MAX_PORTFOLIOS, OFFSET_LOANS, OFFSET_USES,
                                                   PERSON_NAME_LENGTH, PORTFOLIO_NAME, PORTFOLIO_NAME_LENGTH, RENT_KEPT, called, called_whose,
                                                   holders, is_couple, offset_loans,
                                                   people_names, sacrifice_per_year, whose, with_partner)
from financial_simulations.rules.au.parameters import load_ruleset
from financial_simulations.rules.au.tax import IncomeYear, assess, assess_couple
from financial_simulations.ui import people
from financial_simulations.ui.state import cached_market, calculation_cores, key
from financial_simulations.ui.theme import card, explain, notice


MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
REBALANCE_LABELS = {"annual": "Rebalance every January", "none": "Buy and hold (weights drift)"}
RULE_LABELS = {"fixed": "Fixed: the same buying power every year (default)", "guyton_klinger": "Guyton–Klinger guardrails",
               "vanguard": "Vanguard ceiling and floor", "percent": "A percentage of wealth each year"}
START_LABELS = {"same": "The same as now", "amount": "A different amount", "percent": "A percentage of wealth at retirement"}


def percent(label, value, name, *, low=-50.0, high=50.0, step=0.1, help=None):
    return st.number_input(label, float(low), float(high), round(float(value) * 100, 4), float(step), key=key(name),
                           format="%.2f", help=help) / 100


def money(label, value, name, help=None):
    return float(st.number_input(label, 0.0, 1e9, float(value), 1000.0, key=key(name), format="%.0f", help=help))


def date_fields(label, current, name, first_year, last_year):
    """Year, month and day fields: typing a year is quicker than paging a calendar back decades."""
    st.markdown(f"**{label}**")
    y, m, d = st.columns([1, 1.6, 0.9])
    year = int(y.number_input("Year", first_year, last_year, min(max(current.year, first_year), last_year), 1,
                              key=key(f"{name}_year")))
    month = MONTHS.index(m.selectbox("Month", MONTHS, index=current.month - 1, key=key(f"{name}_month"))) + 1
    last = calendar.monthrange(year, month)[1]
    day = int(d.number_input("Day", 1, last, min(current.day, last), 1, key=key(f"{name}_day")))
    return date(year, month, day).isoformat()


def weights_editor(current, assets, name):
    weights = {}
    columns = st.columns(2)
    for i, asset in enumerate(assets):
        with columns[i % 2]:
            weights[asset] = st.number_input(f"{asset} %", 0.0, 100.0, round(current.get(asset, 0.0) * 100, 4), 5.0,
                                             key=key(f"{name}_{asset}"), format="%.1f") / 100
    total = sum(weights.values())
    # One line either way, so the page does not move as the total passes through 100%.
    if abs(total - 1) > 1e-6:
        st.caption(f":orange[:material/warning: **These weights total {total:.1%}**; adjust them to 100%.]")
    else:
        st.caption("Weights total 100%. The balance today and future purchases use this mix.")
    return {a: w for a, w in weights.items() if w > 0}


def rebalance_choice(current, name, help):
    return st.radio("Rebalancing", list(REBALANCE_LABELS), index=list(REBALANCE_LABELS).index(current), horizontal=True,
                    format_func=REBALANCE_LABELS.get, key=key(name), help=help)


PREFIXES = ("", "p_")  # widget-key prefixes for the first person and the partner
HOUSEHOLDS = ("One person", "A couple")


def household_choice(plan):
    """One person or a couple. The partner's details are kept when a plan goes back to one person."""
    with card("household"):
        left, right = st.columns([1.15, 1], gap="medium", vertical_alignment="center")
        with left:
            chosen = st.segmented_control("This plan is for", HOUSEHOLDS, default=HOUSEHOLDS[is_couple(plan)], required=True,
                                          key=key("household"),
                                          help="A couple shares one cash account and one spending plan. Each person has their "
                                               "own pay, super, investments, tax return and retirement rule.")
        if (chosen == HOUSEHOLDS[1]) != is_couple(plan):
            if chosen == HOUSEHOLDS[1]:
                with_partner(plan)
            else:
                plan["partner"]["included"] = False
            st.rerun()  # the tabs differ, so draw the page again from the top
        if is_couple(plan):
            with right:
                plan["person"]["private_hospital_cover"] = st.checkbox(
                    "Private hospital cover for both of you", plan["person"]["private_hospital_cover"], key=key("cover"),
                    help="Cover avoids the Medicare levy surcharge. A couple is tested on their combined income, and both need "
                         "cover for either to be free of it.")


def birth_and_retirement(plan, holder, pre):
    """One person's birth date, planned retirement age and wealth target (ADRs 0063, 0066 and 0070)."""
    person, couple = holder["person"], is_couple(plan)
    # The salary box is drawn below, so its new value is read here before the plan has it.
    working = not couple or st.session_state.get(key(f"{pre}salary"), holder["employment"]["annual_salary"]) > 0
    person["date_of_birth"] = date_fields("Date of birth", date.fromisoformat(person["date_of_birth"]), f"{pre}born", 1930, 2010)
    a, b = st.columns(2)
    person["retirement_age"] = int(a.number_input(
        "Planned retirement age", 18, 80, int(person["retirement_age"]), 1, key=key(f"{pre}retire"),
        help=("Salary stops on this birthday. With a wealth target below, this is the latest age you retire, "
              "or the earliest if you retire only once you reach both the target and this age.")
        + (" Someone without a salary: this only decides when their super can be reached (from 60 if they have stopped work "
           "by then, otherwise 65)." if couple else "")))
    if not couple:
        with b:
            st.markdown("&nbsp;")
            person["private_hospital_cover"] = st.checkbox(
                "Private hospital cover", person["private_hospital_cover"], key=key("cover"),
                help="Cover avoids the Medicare levy surcharge.")
    # Retire once wealth reaches a target (ADR 0063): each market path then has its own retirement date.
    wealth = "the household's wealth" if couple else "your wealth"
    a, b = st.columns([1.3, 1])
    target = float(a.number_input(
        "Retire once wealth reaches ($, 0 = off)", 0.0, 1e10, float(person.get("retire_at_wealth", 0.0)), 50000.0,
        key=key(f"{pre}retire_at_wealth"), disabled=not working,
        help=f"In today's dollars. {'This person retires' if couple else 'You retire'} the day after {wealth} first closes "
             "at or above this amount, on each market path separately; the choice below says how it combines with the "
             "planned retirement age. 0 retires at the planned age on every path."
             + (" Each of you can have a target; the same target for both means you stop on the same day." if couple else "")))
    # Without a salary there is no target; the greyed-out box keeps what was typed, for when the salary comes back.
    person["retire_at_wealth"] = target if working else 0.0
    off = not person["retire_at_wealth"]
    measures = {"total": "Total wealth", "spendable": "Spendable wealth"}
    person["retire_at_wealth_measure"] = b.selectbox(
        "Measured on", list(measures), index=list(measures).index(person.get("retire_at_wealth_measure", "total")),
        format_func=measures.get, key=key(f"{pre}retire_at_wealth_measure"), disabled=off,
        help="Total wealth is everything less loans, including an investment property's equity. Spendable "
             "wealth leaves the property and its loan out.")
    # Whichever comes first, or only once both are reached (ADR 0066). The age box beside it keeps its place
    # and size: the earliest age for the first rule, the latest for the second.
    a, b = st.columns([1.3, 1])
    rules = {"either": "The target or the planned age", "both": "The target and the planned age"}
    person["retire_at_wealth_rule"] = a.selectbox(
        "Retire when you reach", list(rules), index=list(rules).index(person.get("retire_at_wealth_rule", "either")),
        format_func=rules.get, key=key(f"{pre}retire_at_wealth_rule"), disabled=off,
        help="**Or:** whichever comes first. The planned retirement age is the latest age, and *Not before age* "
             "stops the target retiring you too early. **And:** only once you have reached both. The planned "
             "retirement age is the earliest age, so no path retires before it, and a path still short of the "
             "target retires at the *Latest age*.")
    if person["retire_at_wealth_rule"] == "both":
        person["latest_retirement_age"] = int(b.number_input(
            "Latest age", 18, 80, int(person.get("latest_retirement_age", 70)), 1,
            key=key(f"{pre}latest_retirement_age"), disabled=off,
            help="A path whose wealth has not reached the target by this birthday retires on it. It cannot be "
                 "before the planned retirement age."))
    else:
        person["earliest_retirement_age"] = int(b.number_input(
            "Not before age (0 = any)", 0, 80, int(person.get("earliest_retirement_age", 0)), 1,
            key=key(f"{pre}earliest_retirement_age"), disabled=off,
            help="The target cannot retire you before this birthday."))
    both = person["retire_at_wealth_rule"] == "both"
    notice(None if off else
           "The latest age cannot be before the planned retirement age."
           if both and person["latest_retirement_age"] < person["retirement_age"] else
           "*Not before age* cannot be after the planned retirement age, which is the latest age."
           if not both and person["earliest_retirement_age"] > person["retirement_age"] else None)


def pay_inputs(plan, holder, pre):
    """One person's salary and salary sacrifice."""
    employment, couple = holder["employment"], is_couple(plan)
    employment["annual_salary"] = money("Gross annual salary (AUD, excluding super)", employment["annual_salary"], f"{pre}salary",
                                        help="Paid fortnightly until retirement. This is this year's salary."
                                             + (" 0 for someone who does not work for pay: the household then retires when the "
                                                "other person does." if couple else ""))
    employment["salary_indexed"] = st.checkbox(
        f"Salary rises each year with wage growth ({plan['assumptions']['wage_growth_annual']:.1%})",
        employment.get("salary_indexed", True), key=key(f"{pre}salary_indexed"),
        help="Each 1 July salary and salary sacrifice rise by the wage-growth assumption (Assumptions tab). "
             "Untick to keep salary the same dollar amount every year, which means a real pay cut each year.")
    mode = st.radio("Salary sacrifice to super, on top of the 12% super guarantee", ["% of salary", "Dollars per year"],
                    index=0 if employment["salary_sacrifice_per_year"] == 0 else 1, horizontal=True,
                    key=key(f"{pre}sacrifice_mode"))
    if mode == "% of salary":
        employment["salary_sacrifice_percent"] = percent("Salary sacrifice % of salary",
                                                         employment["salary_sacrifice_percent"], f"{pre}sacrifice_pct",
                                                         low=0, high=100, step=0.5)
        employment["salary_sacrifice_per_year"] = 0.0
    else:
        employment["salary_sacrifice_per_year"] = money("Salary sacrifice per year",
                                                        employment["salary_sacrifice_per_year"], f"{pre}sacrifice")
        employment["salary_sacrifice_percent"] = 0.0


def inputs_you(plan):
    household_choice(plan)
    left, right = st.columns([1.15, 1], gap="medium")
    with left:
        with card("you"):
            st.subheader("About you")
            birth_and_retirement(plan, plan, "")
        with card("work"):
            st.subheader("Work")
            pay_inputs(plan, plan, "")
    with right:
        pay, home, estate = card("pay"), card("mortgage"), card("investment_property")
        loan_cards(plan, home, estate)
        with pay:  # above the loans but filled after them, so that it counts what was just changed there
            work_summary(plan)


def inputs_both(plan):
    """A couple's first tab: the two people side by side, what that means over time, and where their pay goes."""
    household_choice(plan)
    for column, holder, pre, fallback in zip(st.columns(2, gap="medium"), holders(plan), PREFIXES, ("You", "Partner")):
        with column, card(f"{pre}you"):
            person = holder["person"]
            name = st.text_input("Name", person["name"], key=key(f"{pre}person_name"), max_chars=PERSON_NAME_LENGTH,
                                 help="Used in the charts and tables.")
            person["name"] = name.strip() or fallback
            birth_and_retirement(plan, holder, pre)
            st.markdown("**Work**")
            pay_inputs(plan, holder, pre)
    names = people_names(plan)
    notice("Give the two of you different names: they label the charts." if names[0].casefold() == names[1].casefold() else None)
    with card("timeline"):
        people.plan_timeline(plan)
    with card("pay"):
        couple_pay_summary(plan)


def inputs_home(plan):
    """A couple's home and any investment property, which one person has on the You tab."""
    left, right = st.columns(2, gap="medium")
    with left:
        home = card("mortgage")
    with right:
        estate = card("investment_property")
    loan_cards(plan, home, estate)


def loan_cards(plan, home, estate):
    """The cards for your home and for an investment property. The first one leaves room for what goes to the second one's
    loan, so when that has just changed the page is drawn again and the two agree at once."""
    def to_property():
        return (plan["investment_property"]["loan"] > 0, "investment_property" in offset_loans(plan),
                to_loans(plan, leaving_out=("mortgage", "extra")))
    allowed_for = to_property()
    with home:
        home_inputs(plan)
    with estate:
        property_inputs(plan)
    if to_property() != allowed_for:
        st.rerun()


def home_inputs(plan):
    """The home you live in: whether you own it, its value and running costs (ADR 0055) and its loan (ADR 0052), or
    the rent you pay."""
    st.subheader("Your home")
    person, house, couple = plan["person"], plan["home"], is_couple(plan)
    person["homeowner"] = st.checkbox(
        "We own the home we live in" if couple else "I own the home I live in", person["homeowner"], key=key("homeowner"),
        help="Only the home you live in, not a property you rent out (that goes in the Investment property card). Your "
             "home is exempt from the Age Pension assets test, and homeowners have a lower assets limit "
             + ("($499,000 for a couple instead of $766,000 for a full pension)." if couple else
                "($333,000 instead of $600,000 for a full pension)."))
    if not person["homeowner"]:
        person["weekly_rent"] = float(st.number_input(
            "Rent you pay where you live, weekly (0 = none)", 0.0, 1e5, float(person["weekly_rent"]), 10.0,
            key=key("rent_paid"), format="%.0f",
            help="Paid monthly before spending and rising with CPI, so a spending rule never cuts it. Leave it out of "
                 "spending. It stops if you move into your investment property."))
        plan["mortgage"].update(balance=0.0, offset_balance=0.0)
        house["value"] = 0.0
        st.caption("Rent Assistance is not modelled.")
        return
    person["weekly_rent"] = 0.0
    house["value"] = money("Home value today (0 = not modelled)", house["value"], "home_value",
                           help="Optional. With a value, the home's running costs are paid separately from spending and "
                                "grow with its value; take rates, insurance and repairs out of spending. The home is not "
                                "counted in total wealth or the Age Pension assets test.")
    if house["value"] > 0:
        with st.expander("More: running costs and growth"):
            c, d = st.columns(2)
            with c:
                house["running_costs"] = percent("Running costs, % of value a year", house["running_costs"],
                                                 "home_costs", low=0, high=10, step=0.1,
                                                 help="Repairs, council rates and insurance. Paid monthly, before "
                                                      "spending.")
            with d:
                house["growth"] = percent("Value growth, % a year", house["growth"], "home_growth", low=-10, high=20,
                                          help="Applied monthly, the same on every market path.")
        st.caption(f"Running costs about {dollars(house['running_costs'] * house['value'], escape=True)} in the first "
                   "year, paid before spending. Take them out of spending.")
    loan = plan["mortgage"]
    loan["balance"] = money("Loan on your home, still owed today (0 = none)", loan["balance"], "mortgage_balance",
                            help="The balance owing on the loan for the home you live in, from your latest statement. A "
                                 "loan on a property you rent out goes in the Investment property card instead. Leave "
                                 "your repayments out of spending: the planner pays them separately.")
    if loan["balance"] <= 0:
        loan["offset_balance"] = 0.0
        st.caption("No home loan.")
        return
    a, b = st.columns(2)
    with a:
        loan["interest_rate"] = percent("Interest rate, % a year", loan["interest_rate"], "mortgage_rate", low=0, high=30,
                                        step=0.05, help="Fixed for the whole run. Interest is worked out daily and "
                                                        "charged monthly, as Australian lenders do.")
    loan["years"] = float(b.number_input("Years left on the loan", 0.5, 40.0, float(loan["years"]), 0.5,
                                         key=key("mortgage_years"),
                                         help="Sets the required repayment: the fortnightly amount that clears the "
                                              "balance in this many years."))
    offset_inputs(plan, "mortgage")
    extra_repayments(plan, loan)
    rate, n = loan["interest_rate"] / 26, max(1, round(loan["years"] * 26))
    repayment = loan["balance"] / n if rate == 0 else loan["balance"] * rate / (1 - (1 + rate) ** -n)
    st.metric("Required repayment", f"${repayment:,.0f} a fortnight", help=f"${repayment * 26:,.0f} a year, fixed in "
              "dollars until the loan is repaid. It comes before spending and saving.")
    explain("Each fortnight on payday the required repayment is paid from cash (or, if cash runs short, from sales of "
            "outside investments and then accessible super; anything still unpaid is a shortfall and stays on the "
            "loan). Total wealth is shown net of the loan. Interest is not tax deductible, and the loan does not reduce assets "
            "for the Age Pension, because your home is not counted either.\n\n"
            "**Offset account.** A bank account linked to the loan: interest is charged each day only on what you owe less what "
            "is in the account, and the interest saved is not taxed. The required repayment stays the same, so more of it comes "
            "off the loan. The money stays yours. While you work it pays any bill once cash runs out, before investments are "
            "sold, and your spare cash first puts back what bills took; you choose what happens in retirement. When the account "
            "holds as much as you owe, everything else is invested, and as the loan shrinks what it no longer needs is invested "
            "too. The account counts as your asset for the Age Pension.\n\n"
            "**Extra repayments** come off the loan itself. They can be redrawn while the loan lasts: when cash runs short for "
            "spending or tax, they are drawn back after the offset account and before investments are sold.\n\n"
            "Both save interest at the loan's rate. The difference is that money in the account can pay any bill and stays "
            "within reach after the whole loan is covered, while paying the loan off ends the repayments and the redraw.",
            "How the home loan is modelled")


# What the page calls the two loans, by the plan's section.
LOAN_NAMES = {"mortgage": "home loan", "investment_property": "investment loan"}


def listed(parts) -> str:
    """Words in a list: "a, b and c"."""
    return " and ".join([", ".join(parts[:-1]), parts[-1]]) if len(parts) > 1 else "".join(parts)


def to_loans(plan, leaving_out=()) -> int:
    """How much of what would be invested outside super goes to the loans instead, in %, but for the parts in
    ``leaving_out``: an offset account by its section of the plan, or ``extra`` for extra repayments on the home loan."""
    shares = {section: plan[section]["offset_share"] for section in offset_loans(plan)}
    shares["extra"] = plan["mortgage"]["extra_share"] if plan["mortgage"]["balance"] > 0 else 0.0
    return round(100 * sum(part for name, part in shares.items() if name not in leaving_out))


def account_name(plan, section) -> str:
    """An offset account in a sentence, with its loan when the plan has two loans."""
    two = plan["mortgage"]["balance"] > 0 and plan["investment_property"]["loan"] > 0
    return f"the {LOAN_NAMES[section]}'s offset account" if two else "the offset account"


def offset_inputs(plan, section):
    """A loan's offset account (ADRs 0074 and 0076): what is in it today, how much of the money that would be invested
    outside super goes in, and what becomes of it in retirement."""
    loan, couple, fixed = plan[section], is_couple(plan), plan["outside"]["saving"] == "fixed"
    home, pre = section == "mortgage", "" if section == "mortgage" else "property_"
    if not st.checkbox("Use an offset account", loan["offset_share"] > 0 or loan["offset_balance"] > 0, key=key(f"{pre}offset_on"),
                       help="Put spare cash in a bank account linked to this loan. You are charged interest only on what you owe "
                            "less what is in the account, and the money stays yours to spend."
                            + ("" if home else " Interest on this loan is a tax deduction, so the interest you save also shrinks "
                                               "the deduction. The planner counts both.")):
        loan["offset_balance"] = loan["offset_share"] = 0.0
        return
    new = not loan["offset_share"] and not loan["offset_balance"]  # just ticked: everything goes in until told otherwise
    a, b = st.columns(2)
    with a:
        loan["offset_balance"] = money("In the offset account today", loan["offset_balance"], f"{pre}offset_balance",
                                       help="Leave it out of *Cash today* on the Investments tab.")
    loan["offset_in_retirement"] = b.selectbox(
        "Once one of you retires" if couple else "Once you retire", list(OFFSET_USES),
        index=OFFSET_USES.index(loan["offset_in_retirement"]), key=key(f"{pre}offset_in_retirement"),
        format_func={"spend": "Spend it first", "keep": "Keep it against the loan"}.get,
        help="*Spend it first*: the account pays bills as soon as cash runs out, so investments are left alone for longer, and "
             "interest starts again on what it no longer covers. *Keep it against the loan*: bills are paid from investments, "
             "then super, and from the account only when nothing else is left. What the shrinking loan no longer needs is "
             f"still freed. While you {'both ' if couple else ''}work the account always pays first, and your pay "
             "then tops it up again.")
    if fixed:
        rest = st.checkbox("Put in what is left after your fixed amount", new or loan["offset_share"] > 0,
                           key=key(f"{pre}offset_rest"),
                           help="You invest a fixed amount each year (Investments tab). What is left of your pay goes into the "
                                "account instead of staying in cash, until the account holds as much as you owe."
                                + ("" if home else " An offset account on your home loan is filled first."))
        loan["offset_share"] = (loan["offset_share"] or 1.0) if rest else 0.0
        fit_shares(plan)
        return
    # The home loan's extra repayments give way to its offset account; the two loans' shares do not give way to each other.
    left = 100 - to_loans(plan, leaving_out=(section, "extra") if home else (section,))
    loan["offset_share"] = min(st.slider(
        "Of the money you would invest, % put in the offset account", 0, left or 100,
        min(left if new else round(loan["offset_share"] * 100), left), 5, key=key(f"{pre}offset_share"), disabled=left == 0,
        help="100 puts every spare dollar in the account until it holds as much as you owe, then invests. 0 keeps what is "
             "in it today and adds nothing. To use the account instead of super as well, lower your salary sacrifice: the "
             "take-home pay it adds is shared out the same way."), left) / 100
    if left == 0:
        st.caption(f"Everything you would invest already goes to your {LOAN_NAMES['investment_property' if home else 'mortgage']}. "
                   "Lower its share to put new money in this account.")
    elif not home:
        spare_dollar(plan, section)


def extra_repayments(plan, loan):
    """How much of the money that would be invested outside super comes off the home loan instead (ADR 0052)."""
    # Beside a fixed amount an offset account takes what is left over, so the shares compete only after retirement, when any
    # share kept for an account is enough to keep it in use.
    fixed = plan["outside"]["saving"] == "fixed"
    most = (95 if offset_loans(plan) else 100) if fixed else 100 - to_loans(plan, leaving_out=("extra",))
    paid = st.slider("Of the money you would invest, % paid off the loan", 0, most or 100, min(round(loan["extra_share"] * 100), most),
                     5, key=key("mortgage_extra"), disabled=most == 0,
                     help="Extra repayments, on top of the required ones. 0 makes none. 100 puts every spare dollar into the loan "
                          "until it is gone, then invests. They can be redrawn for spending and tax while the loan lasts.")
    loan["extra_share"] = min(paid, most) / 100
    if fixed:
        fit_shares(plan)
    elif loan["offset_share"]:
        spare_dollar(plan, "mortgage")


def fit_shares(plan):
    """Beside a fixed amount the accounts take whatever is left over, so their shares matter only after retirement. Shrink
    them alike until, with extra repayments, they are no more than all."""
    loans = [plan[section] for section in offset_loans(plan)]
    most = 1 - (plan["mortgage"]["extra_share"] if plan["mortgage"]["balance"] > 0 else 0.0)
    total = sum(loan["offset_share"] for loan in loans)
    for loan in loans:
        loan["offset_share"] *= min(1.0, most / total) if total else 1.0


def spare_dollar(plan, section):
    """Where each dollar that would be invested goes while the accounts still have room."""
    home, two = plan["mortgage"], plan["mortgage"]["balance"] > 0 and plan["investment_property"]["loan"] > 0
    parts = [(round(plan[each]["offset_share"] * 100), f"into {account_name(plan, each)}") for each in offset_loans(plan)]
    if home["balance"] > 0:
        parts.insert(1 if "mortgage" in offset_loans(plan) else 0,
                     (round(home["extra_share"] * 100), "off the home loan" if two else "off the loan"))
    parts.append((100 - sum(cents for cents, _ in parts), "invested"))
    st.caption("Of each spare dollar: " + ", ".join(f"{cents} cents {where}" for cents, where in parts if cents)
               + ". Once " + (account_name(plan, section) if two else "the account")
               + " holds as much as you owe, its part is invested too.")


def to_the_loans(plan, surplus, invested) -> dict:
    """What goes to the loans in the first year: into each offset account, by its section of the plan, and off the home loan
    as ``extra`` repayments. ``surplus`` is what is left of the pay, of which ``invested`` would be invested outside super."""
    home, fixed = plan["mortgage"], plan["outside"]["saving"] == "fixed"
    out, leftover = dict.fromkeys((*OFFSET_LOANS, "extra"), 0.0), max(surplus, 0.0) - invested
    for section in offset_loans(plan):
        loan = plan[section]
        wanted = (leftover if loan["offset_share"] > 0 else 0.0) if fixed else invested * loan["offset_share"]
        out[section] = min(wanted, max(loan[OFFSET_LOANS[section]] - loan["offset_balance"], 0.0))
        leftover -= out[section]
    if home["balance"] > 0:
        out["extra"] = min(invested * home["extra_share"],
                           max(home["balance"] - home["offset_balance"] - out["mortgage"], 0.0))
    return out


def dollars(amount, escape=False):
    """Whole dollars with a true minus sign; ``escape`` for Markdown, where a bare $ starts maths."""
    sign = "−" if amount < -0.5 else ""
    symbol = "\\$" if escape else "$"  # outside the f-string: Python 3.11 allows no backslash inside one
    return f"{sign}{symbol}{abs(amount):,.0f}"


def property_first_year(estate):
    """First-year estimate for an investment property: rent kept, running costs, loan interest, required repayments
    and net cash (rent less costs and repayments). An offset account counts with what is in it today."""
    rent = estate["weekly_rent"] * 52 * RENT_KEPT
    costs = estate["running_costs"] * estate["value"]
    interest = repayments = 0.0
    if estate["loan"] > 0:
        loan = Mortgage(estate["loan"], estate["interest_rate"], estate["years"], date(2026, 7, 1),
                        interest_only_years=min(estate["interest_only_years"], estate["years"] - 0.5))
        io = min(26, loan.interest_only_fortnights)
        # About a year's interest on the opening balance. Interest-only repayments follow it when there is an account.
        interest = max(estate["loan"] - estate["offset_balance"], 0.0) * estate["interest_rate"]
        interest_only = interest / 26 if estate["offset_balance"] or estate["offset_share"] else loan.interest_only_repayment
        repayments = io * interest_only + (26 - io) * loan.repayment
    return {"rent": rent, "costs": costs, "interest": interest, "repayments": repayments,
            "net": rent - costs - repayments, "profit": rent - costs - interest}


def property_inputs(plan):
    """An investment property, its rent and its loan (ADR 0054)."""
    st.subheader("Investment property")
    estate = plan["investment_property"]
    estate["value"] = money("Property value today (0 = none)", estate["value"], "property_value",
                            help="A home you let to tenants, not the one you live in (that is the Your home card). Leave "
                                 "its costs and repayments out of spending, and leave the property out of other assets "
                                 "for the Age Pension: the planner counts them separately.")
    if estate["value"] <= 0:
        # Without a property its other boxes are not shown, so nothing in them may stand in the way of a run.
        estate.update(weekly_rent=0.0, loan=0.0, offset_balance=0.0, move_in_date=None)
        st.caption("No investment property.")
        return
    estate["weekly_rent"] = float(st.number_input("Weekly rent", 0.0, 1e5, float(estate["weekly_rent"]), 10.0,
                                                  key=key("property_rent"), format="%.0f",
                                                  help=f"Rises with CPI each 1 July. {1 - RENT_KEPT:.0%} is allowed for "
                                                       "vacancy and the property manager."))
    estate["loan"] = money("Loan on this property, still owed today (0 = none)", estate["loan"], "property_loan",
                           help="The balance owing on the loan for this rental property, from your latest statement. "
                                "A loan on the home you live in goes in the Home loan card instead.")
    if estate["loan"] > 0:
        offset_inputs(plan, "investment_property")
    else:
        estate["offset_balance"] = 0.0
    with st.expander("More: growth, loan terms, running costs and tax"):
        c, d = st.columns(2)
        with c:
            estate["growth"] = percent("Value growth, % a year", estate["growth"], "property_growth", low=-10, high=20,
                                       help="Applied monthly, the same on every market path: a fixed assumption, so the "
                                            "property adds no market risk.")
            estate["interest_rate"] = percent("Loan interest rate, % a year", estate["interest_rate"], "property_rate",
                                              low=0, high=30, step=0.05, help="Fixed for the whole run.")
            estate["interest_only_years"] = float(st.number_input(
                "Interest-only years left", 0.0, 15.0, float(estate["interest_only_years"]), 0.5,
                key=key("property_io"), help="Repayments cover only interest for this long, then the loan is repaid "
                                             "over the rest of its years."))
        with d:
            estate["running_costs"] = percent(
                "Running costs, % of value a year", estate["running_costs"], "property_costs", low=0, high=10,
                step=0.1, help="Repairs (about 1%) plus council rates, insurance, strata and land tax (about 0.5%). "
                               "Paid monthly and tax deductible.")
            estate["years"] = float(st.number_input("Loan years left", 0.5, 40.0, float(estate["years"]), 0.5,
                                                    key=key("property_years")))
            st.markdown("&nbsp;")
            estate["losses_offset_salary"] = st.checkbox(
                "Losses reduce tax on salary", estate["losses_offset_salary"], key=key("property_offset"),
                help="Only for a property you held before 7.30 pm AEST on 12 May 2026, or a new build. Otherwise, from "
                     "1 July 2027 a rental loss cannot reduce tax on other income: it is carried forward against later "
                     "rent. Unticked, the planner carries losses forward in every year.")
    if is_couple(plan):
        you, partner = people_names(plan)
        estate["owned_share"] = st.slider(
            f"Share {called(you)} own{'' if you == 'You' else 's'}, %", 0, 100,
            int(round(estate["owned_share"] * 100)), 5, key=key("property_owned"),
            help=f"The rest is {called_whose(partner)}. It decides whose tax return the rent, interest, costs and any losses go on; the "
                 "cash is the household's.") / 100
    if not plan["person"]["homeowner"]:
        moving = st.checkbox("We'll move into it" if is_couple(plan) else "I'll move into it", estate["move_in_date"] is not None, key=key("property_move"),
                             help="From that day it is your home: the rent from tenants and any rent you pay stop, its "
                                  "loan becomes a home loan (no tax deduction), its running costs become the home "
                                  "rate, and the Age Pension treats it as your exempt home. Its value and its loan stay in "
                                  "total wealth.")
        if moving:
            start = date.fromisoformat(plan["plan"]["start_date"])
            current = (date.fromisoformat(estate["move_in_date"]) if estate["move_in_date"]
                       else date(start.year + 5, start.month, start.day))
            estate["move_in_date"] = date_fields("Move-in date", current, "property_move_date", start.year,
                                                 start.year + 80)
            notice("The move-in date must be after the plan's start date."
                   if estate["move_in_date"] <= plan["plan"]["start_date"] else None)
        else:
            estate["move_in_date"] = None
    else:
        estate["move_in_date"] = None
    if estate["loan"] > 0 and estate["interest_only_years"] >= estate["years"]:
        notice("Interest-only years must be shorter than the loan's years left.")
        return
    year = property_first_year(estate)
    st.metric("Net cash, first year", dollars(year["net"]),
              help=f"Rent kept ${year['rent']:,.0f} less running costs ${year['costs']:,.0f} and loan repayments "
                   f"${year['repayments']:,.0f}. A negative amount is paid from your pay or savings before investing.")
    st.caption(f"Taxable rental result about {dollars(year['profit'], escape=True)} in the first year (rent less costs "
               f"and about \\${year['interest']:,.0f} of interest)."
               + (" A loss is carried forward against later rent." if year["profit"] < 0 and not estate["losses_offset_salary"]
                  else ""))
    explain("Rent arrives monthly into cash; running costs and loan repayments are paid from cash before spending (then "
            "from sales and accessible super, as for spending). Rent less interest and running costs is taxed each year. "
            "The value grows at a fixed rate and counts in total wealth, net of the loan, but the property is never sold, "
            "so a percentage-of-wealth spending rule leaves it out. If money runs out, the result shows the equity that "
            "selling could have used. For the Age Pension, the value less the loan is an assessable asset and net rent is "
            "income.\n\n"
            "**Offset account.** Interest is charged each day only on what you owe less what is in the account. Only interest that "
            "is charged can be deducted from the rent, so the account lowers the deduction by what it saves: against a loan at the "
            "same rate it is worth less here than on the home you live in. An interest-only repayment falls with the interest; any "
            "other repayment stays the same, so more of it comes off the loan. The money is the household's: it counts in your "
            "wealth, pays any bill once cash runs out, and is an asset for the Age Pension. If you have an account on your home "
            "loan too, bills are paid from this one first. If you move in, the loan and its account carry on as your home loan's.\n\n"
            "Extra repayments are not offered on this loan. If you drew them back for your own spending, that part of the loan would "
            "no longer be for the property, and its interest could not be deducted. Money in the account does not have that problem.",
            "How the investment property is modelled")


def yearly_repayments(plan):
    """The home loan's required repayments in a year."""
    loan = plan["mortgage"]
    if loan["balance"] <= 0:
        return 0.0
    rate, n = loan["interest_rate"] / 26, max(1, round(loan["years"] * 26))
    return 26 * (loan["balance"] / n if rate == 0 else loan["balance"] * rate / (1 - (1 + rate) ** -n))


def pay_split(plan, holder, rules):
    """One person's first-year pay before tax: salary, sacrifice, super guarantee and the year for the tax estimate."""
    salary = holder["employment"]["annual_salary"]
    sacrifice = min(sacrifice_per_year(holder), salary)
    guarantee = rules["super_guarantee_rate"] * min(salary, rules["maximum_contribution_base"])
    year = IncomeYear(labour_income=salary - sacrifice, reportable_employer_super=sacrifice,
                      low_tax_contributions=guarantee + sacrifice,
                      private_hospital_cover=plan["person"]["private_hospital_cover"])
    return {"salary": salary, "sacrifice": sacrifice, "guarantee": guarantee, "year": year}


def couple_pay_summary(plan):
    """First-year estimate of where a couple's pay goes, person by person and then together (2026-27 rules)."""
    st.subheader("Where your pay goes")
    names, rules = people_names(plan), load_ruleset("2026-27")
    split = [pay_split(plan, holder, rules) for holder in holders(plan)]
    if not any(each["salary"] for each in split):
        st.caption("No salaries: spending is paid from cash, outside investments and, once accessible, super.")
        return
    st.caption("First-year estimate under the 2026-27 rules, before investment income.")
    taxes = [part.net_tax + part.division_293_tax for part in assess_couple([each["year"] for each in split], rules)]
    home = [each["salary"] - each["sacrifice"] - tax for each, tax in zip(split, taxes)]
    into_super = [each["guarantee"] + each["sacrifice"] for each in split]
    rows = (("Salary", [each["salary"] for each in split]), ("Into super", into_super), ("Income tax", taxes),
            ("**Take-home pay**", home))
    cell = lambda value: dollars(value, escape=True)
    left, right = st.columns([1.2, 1], gap="large")
    with left:
        st.markdown(f"| A year | {names[0]} | {names[1]} | Together |\n| --- | ---: | ---: | ---: |\n" + "\n".join(
            f"| {label} | {cell(values[0])} | {cell(values[1])} | {cell(sum(values))} |" for label, values in rows))
        st.caption(f"Into super is the 12% guarantee plus salary sacrifice, before 15% contributions tax. The cap on it is "
                   f"{cell(rules['concessional_cap'])} each.")
    estate = plan["investment_property"]
    rented = property_first_year(estate)["net"] if estate["value"] > 0 else 0.0
    housing = plan["person"]["weekly_rent"] * 52 + plan["home"]["running_costs"] * plan["home"]["value"]
    repayments = yearly_repayments(plan)
    out = [("Take-home pay", sum(home)), ("Spending", -plan["spending"]["annual"]), ("Home loan repayments", -repayments),
           ("Rent" if plan["person"]["weekly_rent"] else "Running costs of your home", -housing),
           ("Investment property, after costs and repayments", rented)]
    surplus = sum(value for _, value in out)
    fixed = plan["outside"]["saving"] == "fixed"
    wanted = [plan["outside"]["contribution_per_year"], plan["partner"]["outside"]["contribution_per_year"],
              plan["joint"]["contribution_per_year"]]
    if fixed:
        invested = min(sum(wanted), max(surplus, 0.0))
        parts = [invested * each / sum(wanted) if sum(wanted) else 0.0 for each in wanted]
    else:
        invested, joint = max(surplus, 0.0), plan["joint"]["saving_share"]
        parts = [invested * pay / sum(home) * (1 - joint) if sum(home) else 0.0 for pay in home] + [invested * joint]
    loans = to_the_loans(plan, surplus, invested)
    offset = loans["mortgage"] + loans["investment_property"]
    keep = 1 - (loans["extra"] + (0.0 if fixed else offset)) / invested if invested else 1.0
    with right:
        st.markdown("| Together, a year | |\n| --- | ---: |\n" + "\n".join(
            f"| {label} | {cell(value)} |" for label, value in out if value or label == "Take-home pay")
            + f"\n| **Left over** | **{cell(surplus)}** |")
        goes = [f"{called_whose(name)} portfolio {cell(part * keep)}" for name, part in zip(names, parts) if part * keep > 0.5]
        goes += [f"the joint portfolio {cell(parts[2] * keep)}"] if parts[2] * keep > 0.5 else []
        goes += [f"{where} {cell(loans[name])}" for name, where in (
            ("mortgage", "the offset account on your home loan"), ("extra", "extra repayments on the home loan"),
            ("investment_property", "the offset account on your investment loan")) if loans[name] > 0.5]
        idle = surplus - invested - offset if fixed else 0.0
        st.caption(("Of it, in the first year: " + "; ".join(goes) + "." if goes else
                    "Nothing is left to invest: the gap is paid from cash and then by selling investments.")
                   + (f" The other {cell(idle)} stays in cash." if idle > 1 else ""))
    for name, amount in zip(names, into_super):
        notice(f"{whose(name)} super guarantee plus salary sacrifice (${amount:,.0f}) is above the "
               f"${rules['concessional_cap']:,.0f} concessional cap. Unless there is carried-forward unused cap, the run will "
               "stop with an excess-contributions message." if amount > rules["concessional_cap"] else None)
    explain(f"""
Both salaries go into one household cash account after tax is withheld. Spending (monthly), loan repayments (fortnightly)
and tax (each 31 October) are paid from it.

**What is left over** is invested once there is {cell(COUPLE_MINIMUM_INVESTMENT)} of it above the cash buffer, and goes to
the portfolio of whoever it came from: if one of you brings home two thirds of the pay, two thirds of the savings go to
that person's portfolio. After one of you retires the other's pay goes to the other's portfolio, and pension payments you
do not spend go to the portfolio of the person they were paid to. On the Investments tab you can send a share of all
savings to a joint portfolio, or invest fixed amounts instead.

**When cash runs short** the money comes from any offset account on a loan and then extra repayments you can redraw, then from
selling every investment portfolio in proportion to its size, then from the super of whoever can reach theirs.
""", "How a couple's money is shared")


def work_summary(plan):
    """First-year estimate of where pay goes, using the 2026-27 rules."""
    st.subheader("Where your pay goes")
    employment = plan["employment"]
    salary = employment["annual_salary"]
    if salary <= 0:
        st.caption("No salary: spending is paid from cash, outside investments and, once accessible, super.")
        return
    rules = load_ruleset("2026-27")
    sacrifice = min(sacrifice_per_year(plan), salary)
    sg = rules["super_guarantee_rate"] * min(salary, rules["maximum_contribution_base"])
    concessional = sg + sacrifice
    tax = assess(IncomeYear(labour_income=salary - sacrifice, reportable_employer_super=sacrifice,
                            low_tax_contributions=concessional,
                            private_hospital_cover=plan["person"]["private_hospital_cover"]), rules)
    repayments = yearly_repayments(plan)
    estate = plan["investment_property"]
    property_net = property_first_year(estate)["net"] if estate["value"] > 0 else 0.0
    housing = plan["person"]["weekly_rent"] * 52 + plan["home"]["running_costs"] * plan["home"]["value"]
    surplus = (salary - sacrifice - tax.net_tax - tax.division_293_tax - plan["spending"]["annual"] - repayments
               + property_net - housing)
    fixed = plan["outside"]["saving"] == "fixed"
    invested = min(plan["outside"]["contribution_per_year"], max(surplus, 0)) if fixed else max(surplus, 0)
    loans = to_the_loans(plan, surplus, invested)
    offset = loans["mortgage"] + loans["investment_property"]
    left_in_cash = max(surplus, 0) - invested - offset if fixed else 0.0
    invested -= loans["extra"] + (0.0 if fixed else offset)
    st.caption("First-year estimate under the 2026-27 rules, before investment income.")
    a, b = st.columns(2)
    a.metric("Into super per year", f"${concessional:,.0f}",
             help=f"Super guarantee ${sg:,.0f} (12%) plus salary sacrifice ${sacrifice:,.0f}, before 15% contributions tax.")
    b.metric("Concessional cap 2026-27", f"${rules['concessional_cap']:,.0f}",
             help="Contributions above the cap (plus any carried-forward unused cap) are not modelled; the run stops.")
    a.metric("Income tax, first year", f"${tax.net_tax + tax.division_293_tax:,.0f}",
             help="Estimated on salary less sacrifice, before investment income and capital gains.")
    b.metric("Added to outside investments", f"${invested:,.0f}/yr",
             help=("Your fixed contribution, limited to what is left after tax and spending." if fixed else
                   "Take-home pay less tax and spending, less what goes to your loans.") + " Set this on the Investments tab; contributions "
                  "from pay stop at retirement, after which spare cash above the buffer is reinvested.")
    if repayments:
        st.caption("Home loan, in the first year: " + listed([f"\\${repayments:,.0f} of required repayments", *(
            f"about \\${loans[name]:,.0f} {where}" for name, where in (("mortgage", "into its offset account"),
                                                                       ("extra", "of extra repayments")) if loans[name] > 1)]) + ".")
    if housing:
        st.caption(f"Your home: about \\${housing:,.0f} a year of "
                   + ("rent" if plan["person"]["weekly_rent"] else "running costs") + ", paid before spending.")
    if property_net:
        st.caption(f"Investment property: about \\${abs(property_net):,.0f} a year "
                   + ("added from rent after its costs and repayments." if property_net > 0
                      else "of costs and repayments beyond its rent, paid from pay.") + " Tax on its rent is not included.")
    if loans["investment_property"] > 1:
        st.caption(f"Investment loan: about \\${loans['investment_property']:,.0f} into its offset account in the first year.")
    if left_in_cash > 1:
        st.caption(f"About ${left_in_cash:,.0f} a year of leftover pay stays in cash, earning the cash interest rate.")
    notice("The fixed outside contribution is more than is left after tax and spending; only what is available "
           "above the cash buffer is invested each payday."
           if fixed and plan["outside"]["contribution_per_year"] > max(surplus, 0) + 1 else None)
    notice(f"Super guarantee plus salary sacrifice (${concessional:,.0f}) is above the ${rules['concessional_cap']:,.0f} "
           "concessional cap. Unless you have carried-forward unused cap, the run will stop with an "
           "excess-contributions message." if concessional > rules["concessional_cap"] else None)
    explain("Each fortnight your salary after sacrifice goes into cash. Spending (monthly) and tax (each 31 October) are "
            "paid from it. Then either everything above the cash buffer, or your fixed contribution, buys the outside "
            "portfolio (choose on the Investments tab). From retirement, all cash above the buffer is reinvested "
            "instead. After the first year "
            + ("salary rises with wage growth." if employment.get("salary_indexed", True)
               else "salary stays the same dollar amount."), "How saving outside super works")


CURRENCY_LABELS = {"AUD": "Australian dollars", "USD": "US dollars"}


def ticker_kind(ticker):
    if ticker in CUSTOM_TICKERS:
        return "long-history dataset"
    return "fund history" if ticker in FUND_TICKERS else f"downloaded, {market(ticker)[0]}"


def ticker_guide(downloaded=()):
    """What each ticker is, how returns are measured and how to add a ticker, as Markdown."""
    def table(tickers):
        return "| Ticker | What it is |\n| --- | --- |\n" + "\n".join(f"| {t} | {describe(t)} |" for t in tickers)
    own = (f"**Downloaded tickers** on this computer.\n\n{table(downloaded)}" if downloaded
           else "**Downloaded tickers.** None yet.")
    return f"""
A ticker is one investment the portfolios can hold. Each has a history of **daily total returns** (price change plus
distributions, after any fund fees), and the simulation resamples those days.

**Currency.** Returns are measured in the currency chosen above. In Australian dollars, a US-dollar history is
converted with the daily AUDUSD exchange rate, so it includes currency movements, as an unhedged holding does. In US
dollars, an Australian-dollar history is converted the other way, and the US-dollar returns are applied to your
Australian-dollar balances as they stand, which leaves currency movements out.

**Long-history datasets** run from 1970, in US dollars. Where a fund exists they use its observed returns from its
first day and a documented model before that, so they cover far more market conditions than the fund alone.

{table(CUSTOM_TICKERS)}

**Fund histories** are the observed returns of one US-listed fund, in US dollars, from its first trading day.

{table(FUND_TICKERS)}

{own}

**Adding a ticker.** Any share or fund on the ASX or a US exchange can be added. Type it with its market after a dot,
`VAS.AX` for the ASX or `SPY.US` for a US exchange (NYSE, Nasdaq and the others), and press Download. The suffix is
how the two markets are told apart, and it keeps a US share such as `STT.US` apart from the dataset called `STT`. The
download takes the longest history Yahoo Finance has, checks it, and stores it on this computer; the table above shows
the first date it found. Download again to bring a ticker up to date. Runs only read the stored copy.

**What to check on a downloaded ticker.** Its history is vendor data and has not been reconciled with the issuer's
records as the listed funds have. The first date can be later than the fund's listing. Distribution records can be
missing in early years, which lowers the income share but not the total return.

**The sampled window.** Whole days are drawn across all selected tickers together, so the simulation uses the dates
every one of them has. A ticker with a short history shortens the window for the whole plan. ASX and US exchanges
also close on different holidays, and the ASX closes 14 to 16 hours before the US, so the same-day link between the
two markets is understated.
"""


def download_ticker():
    """The Download button: fetch and store one ticker, then select it."""
    typed = st.session_state.get(key("new_ticker"), "")
    try:
        meta = download(typed)
    except ValueError as exc:
        st.session_state.ticker_message = ("error", str(exc))
        return
    st.session_state.pop("market_cache", None)
    chosen = list(st.session_state.get(key("tickers"), []))
    if meta["symbol"] not in chosen:
        st.session_state[key("tickers")] = chosen + [meta["symbol"]]
    st.session_state[key("new_ticker")] = ""
    odd = sum(count for status, count in meta["status_counts"].items() if "adjustment" in status)
    st.session_state.ticker_message = ("success", f"Downloaded {meta['symbol']}: {meta['name'] or meta['kind']}, "
                                       f"{meta['currency']}, {meta['first']} to {meta['last']} ({meta['rows']:,} days)."
                                       + (f" {odd} days have a price adjustment that does not match a recorded "
                                          "distribution." if odd else ""))


def inputs_investments(plan):
    with card("tickers"):
        st.subheader("Tickers")
        downloaded = stored_symbols()
        options = [*TICKERS, *downloaded, *(t for t in plan["assets"] if t not in TICKERS and t not in downloaded)]
        chosen, measured = st.columns([3, 1], gap="medium")
        with chosen:
            plan["assets"] = st.multiselect(
                "Tickers available to every portfolio" if is_couple(plan) else "Tickers available to both portfolios", options, default=plan["assets"], key=key("tickers"),
                format_func=lambda ticker: f"{ticker} · {ticker_kind(ticker)}",
                help="Long-history datasets extend back to 1970; fund and downloaded tickers begin at their first "
                     "recorded day.")
        with measured:
            plan["market"]["currency"] = st.radio(
                "Measure returns in", list(CURRENCY_LABELS), index=list(CURRENCY_LABELS).index(plan["market"]["currency"]),
                format_func=CURRENCY_LABELS.get, key=key("currency"),
                help="Australian dollars converts US-dollar histories with the daily AUDUSD rate, so results include "
                     "currency movements. US dollars leaves them out and converts Australian-dollar histories instead.")
        names, currency = plan["assets"], plan["market"]["currency"]
        if names:
            try:
                preview = cached_market(tuple(names), currency)
                summary = preview.asset_summary[["Ticker", "Quoted in", "First", "Last", "Full-sample CAGR",
                                                 "Cash contribution proxy"]].copy()
                summary["Coverage"] = summary["First"].astype(str) + "–" + summary["Last"].astype(str)
                summary = summary[["Ticker", "Quoted in", "Coverage", "Full-sample CAGR", "Cash contribution proxy"]]
                summary["Full-sample CAGR"] *= 100
                summary["Cash contribution proxy"] *= 100
                st.dataframe(summary, width="stretch", hide_index=True, column_config={
                    "Full-sample CAGR": st.column_config.NumberColumn(f"Full-sample CAGR % ({currency})", format="%.2f"),
                    "Cash contribution proxy": st.column_config.NumberColumn(
                        "Cash contribution proxy %/yr", format="%.2f",
                        help="A historical planning proxy that splits total return into income and price for tax. It "
                             "is not an ETF tax statement or an extra return.")})
                shared = preview.manifest
                years = (date.fromisoformat(shared["common_last"]) - date.fromisoformat(shared["common_first"])).days / 365.25
                latest = preview.asset_summary.sort_values("First").iloc[-1]["Ticker"]
                window = (f"The simulation samples the days all of these share: {shared['common_first']} to "
                          f"{shared['common_last']} ({shared['common_returns']:,} days, {years:.0f} years)"
                          + (f", set by {latest}." if preview.asset_summary["First"].nunique() > 1 else "."))
                if years < 15:
                    st.warning(window + " A short window covers few market conditions, so results lean heavily on "
                                        "those years.")
                else:
                    st.caption(window)
            except ValueError as exc:
                st.warning(str(exc))
        local = [t for t in names if native_currency(t) == "AUD"]
        franking = dict(plan.get("franking", {}))
        if local:
            st.markdown("**Franking**")
            columns = st.columns(4)
            for i, ticker in enumerate(local):
                with columns[i % 4]:
                    franking[ticker] = percent(
                        f"{ticker} franked share %", franking.get(ticker, 0.0), f"franked_{ticker}", low=0, high=100,
                        step=5, help="The share of this ticker's distributions that is franked, from its distribution "
                                     "statements. Franking credits at the 30% company rate are added to your tax "
                                     "return and super's. Leave at 0 if unsure.")
        plan["franking"] = {t: v for t, v in franking.items() if t in names and v > 0}
        add, press = st.columns([3, 1], vertical_alignment="bottom")
        add.text_input("Add a ticker by download", key=key("new_ticker"), placeholder="VAS.AX or SPY.US",
                       help="Write the ticker with its market: .AX for the ASX, .US for a US exchange. Downloading a "
                            "ticker you already have brings it up to date.")
        press.button("Download", on_click=download_ticker, icon=":material/download:", width="stretch")
        level, message = st.session_state.pop("ticker_message", (None, None))
        notice(message, "success" if level == "success" else "error")
        explain(ticker_guide([t for t in options if t not in TICKERS and t in downloaded]),
                "What these tickers are, and adding others")
    (couple_accounts if is_couple(plan) else single_accounts)(plan, names)
    compared_portfolios(plan, names)


CASH_HELP = "Assumed nominal rate on all outside cash, credited daily and taxed as income."
SAVING_LABELS = {"surplus": "Everything left after tax and spending", "fixed": "A fixed amount"}


def cash_amount(plan):
    plan["outside"]["cash"] = money("Cash today", plan["outside"]["cash"], "cash",
                                    help="Leave out money in an offset account on a loan: enter that with the loan.")


def cash_buffer(plan):
    plan["outside"]["cash_buffer"] = money("Cash buffer kept uninvested", plan["outside"]["cash_buffer"], "buffer")


def cash_interest(plan, help=CASH_HELP):
    plan["outside"]["cash_interest"] = percent("Interest on cash %/yr", plan["outside"]["cash_interest"], "cash_interest",
                                               low=-5, high=20, step=0.25, help=help)


def saving_mode(plan):
    couple = is_couple(plan)
    plan["outside"]["saving"] = st.radio(
        "Yearly additions from your pay until retirement", list(SAVING_LABELS),
        index=list(SAVING_LABELS).index(plan["outside"]["saving"]), horizontal=True, key=key("saving"),
        format_func={**SAVING_LABELS, **({"fixed": "Fixed amounts"} if couple else {})}.get,
        help=("Contributions come out of your pay each fortnight and stop at each person's retirement date. Once you have both "
              "retired all cash above the buffer is reinvested, such as pension payments, distributions and interest you do "
              "not spend." if couple else
              "Contributions come out of your pay each fortnight and stop at your retirement date. "
              "After retirement all cash above the buffer is reinvested in this portfolio, such as "
              "pension payments, distributions and interest you do not spend."))
    fixed, home, loans = plan["outside"]["saving"] == "fixed", plan["mortgage"], offset_loans(plan)
    goes = [f"the rest of your pay goes into {account_name(plan, section)}" if fixed else
            f"{plan[section]['offset_share']:.0%} of this goes into {account_name(plan, section)}"
            for section in loans if plan[section]["offset_share"]]
    if home["balance"] > 0 and home["extra_share"]:
        goes.append(f"{home['extra_share']:.0%} of this comes off the " + ("home loan" if "investment_property" in loans else "loan"))
    if goes:
        named = [LOAN_NAMES[section] for section in OFFSET_LOANS
                 if section in loans or (section == "mortgage" and home["balance"] > 0 and home["extra_share"])]
        st.caption(f"Because of your {listed(named)} ({'Home' if couple else 'You'} tab), {listed(goes)}.")
    return fixed


def contribution(table, name, help="Invested in equal amounts each fortnightly payday. Leftover pay stays in cash, or goes into "
                                   "an offset account on a loan if you use one."):
    table["contribution_per_year"] = money("Yearly addition to outside investments", table["contribution_per_year"], name,
                                           help=help)


def contribution_indexed(plan):
    plan["outside"]["contribution_indexed"] = st.checkbox(
        f"Increase it with inflation each 1 July ({plan['assumptions']['cpi_annual']:.1%} CPI)",
        plan["outside"]["contribution_indexed"], key=key("contribution_indexed"))


def opening_tax_position(plan, table, pre):
    with st.expander("Opening tax position"):
        st.caption("One aggregate cost base and acquisition date are allocated across the portfolio. This is an "
                   "approximation if you bought at different times or prices.")
        table["opening_cost_base"] = money("Total cost base", table["opening_cost_base"], f"{pre}outside_basis")
        table["opening_acquired"] = date_fields(
            "Acquisition date used for the opening portfolio", date.fromisoformat(table["opening_acquired"]),
            f"{pre}acquired", 1950, date.fromisoformat(plan["plan"]["start_date"]).year)


OUTSIDE_REBALANCING = "Outside super each rebalance sells overweight holdings, which realises capital gains tax."
SUPER_REBALANCING = ("Inside super the switch itself is untaxed; the fund's own trading is covered by the realised-gains "
                     "assumption below.")


def super_balance(table, pre):
    a, b = st.columns(2)
    with a:
        table["balance"] = money("Super balance today", table["balance"], f"{pre}super")
    with b:
        st.markdown("&nbsp;")
        same = st.checkbox("Same balance at last 30 June", table["total_super_balance_prior_30_june"] == table["balance"],
                           key=key(f"{pre}tsb_same"),
                           help="The total super balance on the previous 30 June sets this year's contribution caps "
                                "(carry-forward and non-concessional). Untick only if it differed from today's balance.")
    if same:
        table["total_super_balance_prior_30_june"] = table["balance"]
    else:
        table["total_super_balance_prior_30_june"] = money(
            "Total super balance at last 30 June", table["total_super_balance_prior_30_june"], f"{pre}tsb")


def realised_gains(plan):
    plan["super"]["realised_gains"] = percent(
        "Share of the fund's unrealised gains realised each year %", plan["super"]["realised_gains"], "super_realised",
        low=0, high=100, step=5.0,
        help="Super funds trade, so part of the growth in your balance is realised as capital gains each year. In "
             "accumulation these are taxed at 15% after the one-third discount (10% effective); in the pension they "
             "are tax-free. Both count towards Division 296 above a 3 million dollar balance. There is no published "
             "turnover figure for funds: 20% is an assumption (gains held about five years on average). 0% realises "
             "nothing and gives the lowest tax; 100% realises every year's gain.")


def single_accounts(plan, names):
    left, right = st.columns(2, gap="medium")
    with left:
        with card("outside"):
            st.subheader("Outside super")
            a, b = st.columns(2)
            with a:
                plan["outside"]["investment_balance"] = money("Investments today", plan["outside"]["investment_balance"],
                                                              "outside_value")
                cash_amount(plan)
            with b:
                cash_buffer(plan)
                cash_interest(plan)
            if saving_mode(plan):
                contribution(plan["outside"], "outside_contribution")
                contribution_indexed(plan)
            st.markdown("**Portfolio mix**")
            plan["outside"]["weights"] = weights_editor(plan["outside"]["weights"], names, "outw")
            plan["outside"]["rebalance"] = rebalance_choice(plan["outside"]["rebalance"], "outside_rebalance", OUTSIDE_REBALANCING)
            opening_tax_position(plan, plan["outside"], "")
    with right:
        with card("super"):
            st.subheader("Inside super")
            super_balance(plan["super"], "")
            st.markdown("**Portfolio mix**")
            plan["super"]["weights"] = weights_editor(plan["super"]["weights"], names, "supw")
            plan["super"]["rebalance"] = rebalance_choice(plan["super"]["rebalance"], "super_rebalance", SUPER_REBALANCING)
            realised_gains(plan)


def own_mix(plan, table, kind, pre, names, first):
    """A partner's or joint portfolio's mix: the first person's, or its own."""
    kept = plan[kind]
    if st.checkbox(f"The same mix as {'yours' if first == 'You' else whose(first)}",
                   not table["weights"] and table["rebalance"] == "same", key=key(f"{pre}{kind}_same_mix"),
                   help="Holds the same tickers in the same proportions, rebalanced the same way, and follows any change there."):
        table["weights"], table["rebalance"] = {}, "same"
        return
    st.markdown("**Portfolio mix**")
    table["weights"] = weights_editor(table["weights"] or kept["weights"], names, f"{pre}{kind}w")
    current = kept["rebalance"] if table["rebalance"] == "same" else table["rebalance"]
    table["rebalance"] = rebalance_choice(current, f"{pre}{kind}_rebalance",
                                          OUTSIDE_REBALANCING if kind == "outside" else SUPER_REBALANCING)


def couple_accounts(plan, names):
    """A couple's cash, three outside portfolios (each person's and a joint one) and two super accounts."""
    you, partner = people_names(plan)
    joint, fixed = plan["joint"], plan["outside"]["saving"] == "fixed"
    with card("cash"):
        left, right = st.columns([1, 1.25], gap="large")
        with left:
            st.subheader("Cash")
            a, b, c = st.columns(3)
            with a:
                cash_amount(plan)
            with b:
                cash_buffer(plan)
            with c:
                cash_interest(plan, CASH_HELP + " It is a shared account, so the interest is taxed half to each of you.")
        with right:
            st.subheader("Savings")
            fixed = saving_mode(plan)
            if fixed:
                contribution_indexed(plan)
            else:
                joint["saving_share"] = percent(
                    "Share of savings that goes to the joint portfolio %", joint["saving_share"], "joint_share", low=0, high=100,
                    step=5, help="The rest goes to each person's own portfolio, in proportion to the pay (and later the pension "
                                 "payments) each of you brought in.")
    st.markdown("#### Outside super")
    for column, name, table, pre in zip(st.columns(3, gap="medium"), (you, partner, "Joint"),
                                        (plan["outside"], plan["partner"]["outside"], joint), ("", "p_", "j_")):
        with column, card(f"{pre}outside"):
            st.subheader("Joint" if pre == "j_" else whose(name), help=(
                "Held in both names: distributions and capital gains are taxed half to each of you. Leave it at 0 if you have "
                "none." if pre == "j_" else "Held in one name: its distributions and capital gains go on that person's tax return."))
            table["investment_balance"] = money("Investments today", table["investment_balance"], f"{pre}outside_value")
            if fixed:
                contribution(table, f"{pre}outside_contribution", help=(
                    "Invested in equal amounts each payday while either of you works." if pre == "j_" else
                    f"Invested in equal amounts each payday while {called(name)} work{'' if name == 'You' else 's'}."))
            if pre:
                own_mix(plan, table, "outside", pre, names, you)
            else:
                st.markdown("**Portfolio mix**")
                table["weights"] = weights_editor(table["weights"], names, "outw")
                table["rebalance"] = rebalance_choice(table["rebalance"], "outside_rebalance", OUTSIDE_REBALANCING)
            opening_tax_position(plan, table, pre)
    st.markdown("#### Inside super")
    for column, name, table, pre in zip(st.columns(2, gap="medium"), (you, partner), (plan["super"], plan["partner"]["super"]),
                                        PREFIXES):
        with column, card(f"{pre}super"):
            st.subheader(whose(name))
            super_balance(table, pre)
            if pre:
                own_mix(plan, table, "super", pre, names, you)
            else:
                st.markdown("**Portfolio mix**")
                table["weights"] = weights_editor(table["weights"], names, "supw")
                table["rebalance"] = rebalance_choice(table["rebalance"], "super_rebalance", SUPER_REBALANCING)
    with card("superfund"):
        st.subheader("Both super funds")
        a, _ = st.columns(2, gap="medium")
        with a:
            realised_gains(plan)


def compared_portfolios(plan, names):
    """Other portfolios to run beside the two mixes above, on the same market paths (ADR 0064)."""
    with card("portfolios"):
        st.subheader("Compare portfolios")
        st.caption("Optional. Each portfolio added here replaces the outside mix, the super mix or both"
                   + (" for both of you and the joint portfolio" if is_couple(plan) else "") + ", and runs on "
                   "the same simulated market paths with every other input unchanged, so the differences come from the "
                   "portfolio alone. Each starts with today's balances and cost base already held in its mix: the tax "
                   "and cost of switching to it are not modelled.")
        others = plan.setdefault("portfolios", [])
        a, b = st.columns([1, 2], gap="medium")
        count = int(a.number_input("Other portfolios to compare", 0, MAX_PORTFOLIOS - 1, len(others), 1,
                                   key=key("portfolio_count")))
        plan["plan"]["portfolio_name"] = b.text_input(
            "Name for the portfolio above", plan["plan"].get("portfolio_name", PORTFOLIO_NAME), key=key("portfolio_name"),
            max_chars=PORTFOLIO_NAME_LENGTH, disabled=count == 0,
            help="What the outside and super mixes entered above are called in the results.")
        while len(others) < count:
            others.append({"name": f"Portfolio {len(others) + 2}", "outside": {}, "super": {}})
        del others[count:]
        if count:
            strategies = len(plan["spending"]["compare"])
            st.caption(f"Each of the {count + 1} portfolios runs on every daily ledger path"
                       + (f", for each of the {strategies} ticked strategies" if strategies > 1 else "")
                       + f", so a run takes about {count + 1} times as long as one portfolio.")
        for i, entry in enumerate(others):
            with st.container(border=True):
                entry["name"] = st.text_input(f"Name of portfolio {i + 2}", entry["name"], key=key(f"alt{i}_name"),
                                              max_chars=PORTFOLIO_NAME_LENGTH)
                columns = st.columns(2, gap="medium")
                for column, account, title in zip(columns, ("outside", "super"), ("Outside super", "Inside super")):
                    with column:
                        same = st.checkbox(f"{title}: the same mix as above", not entry.get(account),
                                           key=key(f"alt{i}_{account}_same"))
                        if same:
                            entry[account] = {}
                        else:
                            st.markdown(f"**{title} mix**")
                            entry[account] = weights_editor(entry.get(account) or plan[account]["weights"], names,
                                                            f"alt{i}_{account}")
                notice("Untick one of the boxes and enter a mix that differs from the portfolio above."
                       if not entry["outside"] and not entry["super"] else None)


def strategy_notes(spending, compare):
    """What each ticked strategy does, and its own settings."""
    if "fixed" in compare:
        how = {"same": "the amount you spend now", "amount": "the amount you set",
               "percent": "that percentage of your wealth on your retirement date"}[spending["retirement"]]
        st.info(f"**Fixed spending.** You spend {how} in your first retired year, and after that the same buying power "
                "every year, whatever the markets do. If markets fall, spending stays the same and takes a bigger share "
                "of what is left, which is how plans run out of money.")
    if "guyton_klinger" in compare:
        st.info("**Guyton–Klinger guardrails** (Guyton and Klinger, 2006). Spending starts at the starting rate. Each "
                "1 July after that, the *withdrawal rate* is that year's spending divided by total wealth:\n"
                "1. After a year in which your investments lost money, skip that year's inflation increase if the rate "
                "is above the start.\n"
                f"2. If the rate is more than {spending['guardrail_band']:.0%} above the start, **cut spending "
                f"{spending['guardrail_step']:.0%}**.\n"
                f"3. If it is more than {spending['guardrail_band']:.0%} below the start, **raise spending "
                f"{spending['guardrail_step']:.0%}**.\n\n"
                "In this planner's simulations it rarely runs out of money, but about one in five paths has a year more "
                "than 20% below the starting amount.")
        a, b = st.columns(2)
        with a:
            spending["guardrail_band"] = percent("Guardrail width %", spending["guardrail_band"], "gk_band", low=1, high=90,
                                                 step=1.0, help="How far the withdrawal rate can move from its start "
                                                                "before spending changes.")
        with b:
            spending["guardrail_step"] = percent("Change when a guardrail is hit %", spending["guardrail_step"], "gk_step",
                                                 low=1, high=90, step=1.0)
    if "vanguard" in compare:
        st.info("**Vanguard ceiling and floor** (Jaconetti and colleagues, Vanguard, 2013). Spending starts at the "
                "starting rate. Each 1 July after that, spending aims for that rate times your current wealth, but the "
                f"change from last year (after inflation) is limited to **+{spending['ceiling']:.1%}** and "
                f"**−{spending['floor']:.1%}**, so cuts are small and gradual. In this planner's simulations cuts were "
                "gentler than Guyton–Klinger, but at a 5% start it ran out about as often as fixed spending.")
        a, b = st.columns(2)
        with a:
            spending["ceiling"] = percent("Largest yearly rise %", spending["ceiling"], "vg_ceiling", low=0, high=90, step=0.5)
        with b:
            spending["floor"] = percent("Largest yearly cut %", spending["floor"], "vg_floor", low=0, high=90, step=0.5)
    if "percent" in compare:
        st.info("**A percentage of wealth each year.** On your retirement date and each 1 July after that, spending is "
                "the starting rate times your total wealth that day, so spending moves fully with the markets: a 30% fall "
                "cuts next year's spending by 30%. It can still run short: spending is reset only each 1 July, so a fall "
                "during the year is not followed until the next review; super may not yet be accessible to pay it; and "
                "the minimum below can force spending above the rate. It is a useful reference for how much "
                "variability the other rules remove.")


def spending_rule_inputs(plan):
    """Which spending strategies to compare, how retirement spending starts, and each strategy's settings."""
    spending, couple = plan["spending"], is_couple(plan)
    st.subheader("Spending strategies" if not couple else "Spending once you have both retired")
    st.caption("Tick one or more. Every ticked strategy runs on the same simulated market paths, with every other "
               "input unchanged, so the differences come from the strategy alone.")
    spending["compare"] = [rule for rule in RULE_LABELS
                           if st.checkbox(RULE_LABELS[rule], rule in spending["compare"], key=key(f"compare_{rule}"))]
    compare = spending["compare"]
    if not compare:
        st.error("Tick at least one strategy.")
        return
    if len(compare) > 1:
        st.caption(f"Each of the {len(compare)} ticked strategies runs on every daily ledger path, so a run takes "
                   f"about {len(compare)} times as long as one strategy.")
    only_fixed = compare == ["fixed"]
    if only_fixed:
        spending["retirement"] = st.radio("Retirement spending starts at", list(START_LABELS),
                                          index=list(START_LABELS).index(spending["retirement"]), format_func=START_LABELS.get,
                                          horizontal=True, key=key("spend_start"))
    else:
        spending["retirement"] = "percent"
    if spending["retirement"] == "amount":
        spending["retirement_annual"] = money("Spending once retired (today's dollars a year)", spending["retirement_annual"],
                                              "spend_retired", help="Rises with inflation like spending now.")
    elif spending["retirement"] == "percent":
        spending["retirement_percent"] = percent(
            "Starting withdrawal rate: % of total wealth on " + ("the day the second of you retires" if couple else
                                                                 "your retirement date"), spending["retirement_percent"],
            "spend_rate", low=0.1, high=50, step=0.1,
            help="Total wealth is cash, outside investments and super. Each simulated path reaches retirement with "
                 "different wealth, so each gets its own dollar amount; the results show the range in today's dollars. "
                 "For reference, Guyton and Klinger tested starting rates of about 5–5.5% with their guardrails; 4% is "
                 "a common rule of thumb for fixed spending over 30 years."
                 + (" Every compared strategy starts from this same rate, so they begin with the same spending on "
                    "each path." if len(compare) > 1 else ""))
    strategy_notes(spending, compare)
    if not only_fixed:
        a, b = st.columns(2)
        with a:
            spending["minimum"] = money("Essential minimum (today's dollars a year; 0 = none)", spending["minimum"],
                                        "spend_minimum",
                                        help="Never cut below this. Rises with inflation. A higher minimum makes cuts "
                                             "shallower but raises the chance of running out. Applies to every "
                                             "market-responsive strategy; fixed spending ignores it.")
        with b:
            spending["maximum"] = money("Maximum (today's dollars a year; 0 = none)", spending["maximum"], "spend_maximum",
                                        help="Never spend more than this. Rises with inflation. Stops spending racing up "
                                             "on paths where markets do very well. Applies to every market-responsive "
                                             "strategy; fixed spending ignores it.")
        st.caption("Market-responsive strategies review spending once a year on 1 July after your retirement date, using "
                   "total wealth (cash, outside investments and super). Each review and its reason are in a path's "
                   "event log.")


def between_retirements(plan):
    """A couple's spending from the first retirement until the second (ADR 0070)."""
    spending = plan["spending"]
    both = all(holder["employment"]["annual_salary"] > 0 for holder in holders(plan))
    labels = {"same": "The same as now", "amount": "A different amount"}
    spending["one_retired"] = st.radio(
        "While one of you has retired and the other still works", list(labels),
        index=list(labels).index(spending["one_retired"]), horizontal=True, format_func=labels.get, key=key("one_retired"),
        disabled=not both,
        help="From the first retirement until the second. Spending strategies such as guardrails start when the second of you "
             "retires." + ("" if both else " It needs a salary for each of you: with one earner, the household retires when "
                                           "that person does."))
    if spending["one_retired"] == "amount" and both:
        spending["one_retired_annual"] = money("Spending in between (today's dollars a year)", spending["one_retired_annual"],
                                               "spend_between", help="Rises with inflation like spending now.")


def pension_inputs(holder, pre, couple=False):
    """One person's account-based pension."""
    pension = holder["pension"]
    pension["start_age"] = int(st.number_input("Start pension at age (0 = never)", 0, 80, int(pension["start_age"]), 1,
                                               key=key(f"{pre}pension_age"),
                                               help="Needs retirement and age 60 or over, or age 65. An earlier age "
                                                    "starts the pension when super becomes accessible."))
    pension["transfer_all"] = st.checkbox("Move the whole super balance into the pension" if not couple else "Move all super into it",
                                          pension["transfer_all"], key=key(f"{pre}all"),
                                          help="The whole super balance moves into the pension, up to the transfer balance cap.")
    if not pension["transfer_all"]:
        pension["amount"] = money("Amount to move into the pension", pension["amount"], f"{pre}pension_amount")


def inputs_retirement(plan):
    spending, cpi = plan["spending"], plan["assumptions"]["cpi_annual"]
    left, right = st.columns([1.25, 1], gap="medium")
    with left:
        with card("spending"):
            st.subheader("Spending")
            couple = is_couple(plan)
            spending["annual"] = money("Spending now (today's dollars a year)", spending["annual"], "spend",
                                       help=("Everything the two of you spend" if couple else "Everything you spend")
                                            + " in a year, paid monthly from cash. All spending amounts "
                                            f"are in today's dollars: each 1 July they rise with inflation ({cpi:.1%} CPI, "
                                            "Assumptions tab), so they buy the same every year.")
            if couple:
                between_retirements(plan)
            with st.expander("Spend more or less over time", expanded=spending["real_change"] != 0):
                spending["real_change"] = percent(
                    "Real change in spending, % a year on top of inflation", spending["real_change"], "spend_real", low=-10,
                    high=10,
                    help="0 keeps buying power constant. Studies of retirees' actual spending find it tends to fall slowly "
                         "with age in real terms, by roughly 1% a year (the 'retirement spending smile'); −1% models that.")
                st.caption("This applies before and after retirement, and to the starting amount set by a percentage. The "
                           "essential minimum and maximum always rise with inflation only.")
        with card("strategies"):
            spending_rule_inputs(plan)
    with right:
        with card("abp"):
            st.subheader("Account-based pension" + ("s" if is_couple(plan) else ""))
            if is_couple(plan):
                for column, holder, pre, name in zip(st.columns(2, gap="medium"), holders(plan), PREFIXES, people_names(plan)):
                    with column:
                        st.markdown(f"**{name}**")
                        pension_inputs(holder, pre, couple=True)
                st.caption("Until one of you can reach super, spending is paid from pay, cash and outside investments; any gap "
                           "is a shortfall.")
            else:
                pension_inputs(plan, "")
                st.caption("Before super is accessible, spending is paid from cash and outside investments; any gap is a "
                           "shortfall.")
        with card("agepension"):
            st.subheader("Age Pension")
            person, couple = plan["person"], is_couple(plan)
            st.caption(("You own the home you live in" if person["homeowner"] else "You do not own the home you live in")
                       + f" (set on the {'Home' if couple else 'You'} tab), so the "
                       + ("homeowner" if person["homeowner"] else "non-homeowner") + " assets limits apply.")
            person["other_assets"] = money("Other assessable assets (AUD)", person["other_assets"], "other_assets",
                                           help="Cars, caravans, home contents and other personal assets at what they would "
                                                "sell for. They count in the assets test but are not invested.")
            explain("From a fortnight after the older of you turns 67 the planner works out the couple's Age Pension every "
                    "fortnight, on everything the two of you hold except your home and on your combined income. Each of you "
                    "who has turned 67 is paid half of what a couple would get, up to \\$933.00 a fortnight each today. "
                    "**While one of you is under 67**, that person's wages and investments count, but super they have not "
                    "started drawing as a pension does not. It is paid into cash and is partly taxable, and the seniors and "
                    "pensioners tax offset applies at couple rates. It assumes you have both lived in Australia for at least "
                    "10 years and claim on time." if couple else
                    "From a fortnight after you turn 67 the planner works out the single Age Pension every fortnight: the "
                    "lower of the assets test (everything you hold except your home) and the income test (deemed income "
                    "on your investments and super, plus any wages after the Work Bonus). It is paid into cash and is "
                    "partly taxable, and the seniors and pensioners tax offset applies. It assumes you have lived in "
                    "Australia for at least 10 years and claim on time.", "How the Age Pension is modelled")


def year_to_date_inputs(plan, holder, pre, name=None):
    """This financial year before the start date, for one person: required for a start after 1 July (ADR 0036)."""
    ytd = holder["year_to_date"]
    start = date.fromisoformat(plan["plan"]["start_date"])
    midyear = (start.month, start.day) != (7, 1)
    with st.expander("This financial year before the start date" + (f": {name}" if name else ""),
                     expanded=midyear and not ytd["entered"]):
        st.caption("Tax is assessed on the whole financial year. A start after 1 July needs what already happened since "
                   "1 July, or the part year would be taxed as if it were the whole year and could show a false refund. "
                   "Last year's tax still to settle and employer super not yet received apply to any start.")
        a, b = st.columns(2)
        fields = (("labour_income", "Salary received (after sacrifice)"), ("salary_sacrifice", "Salary sacrificed"),
                  ("payg_withheld", "Tax withheld from pay"), ("concessional_contributions", "Concessional super contributions received"),
                  ("non_concessional_contributions", "Non-concessional contributions"),
                  ("other_taxable_income", "Other taxable income (interest, unfranked dividends, net capital gains)"),
                  ("franked_dividends", "Franked dividends (cash)"), ("franking_credits", "Franking credits"),
                  ("age_pension", "Age Pension received"),
                  ("pending_employer_contributions", "Employer super earned but not yet received"))
        for i, (field, label) in enumerate(fields):
            with (a if i % 2 == 0 else b):
                ytd[field] = money(label, ytd[field], f"{pre}ytd_{field}")
        ytd["prior_year_tax"] = float(st.number_input(
            "Last year's tax still to settle (negative for a refund)", -1e8, 1e8, float(ytd["prior_year_tax"]), 100.0,
            key=key(f"{pre}ytd_prior_year_tax"), format="%.0f", help="Due 31 October, or at the start date if that is later."))
        ytd["entered"] = st.checkbox(("These are my amounts" if not name else f"These are {called_whose(name)} amounts")
                                     + " for this financial year so far (zeros where none)", ytd["entered"],
                                     key=key(f"{pre}ytd_entered"), disabled=not midyear and not ytd["entered"])
        notice("The start date is after 1 July: confirm these amounts before running."
               if midyear and not ytd["entered"] else None)


def inputs_assumptions(plan):
    left, right = st.columns(2, gap="medium")
    with left:
        with card("horizon"):
            st.subheader("Horizon")
            a, b = st.columns(2)
            with a:
                plan["plan"]["start_date"] = st.date_input("Start date", date.fromisoformat(plan["plan"]["start_date"]),
                                                           date(2026, 7, 1), date(2040, 6, 30), key=key("start"),
                                                           format="YYYY-MM-DD").isoformat()
            with b:
                plan["plan"]["years"] = int(st.number_input(
                    "Years to simulate", 1, 60, int(plan["plan"]["years"]), 1, key=key("years"),
                    help="Runs can go past Age Pension age. Results only cover the years simulated, so run to an advanced "
                         "age (90 or more) to see the whole retirement, the Age Pension and the risk of ruin."))
            for holder, pre, name in zip(holders(plan), PREFIXES, people_names(plan)):
                year_to_date_inputs(plan, holder, pre, name if is_couple(plan) else None)
        with card("economy"):
            st.subheader("Economic assumptions")
            a, b = st.columns(2)
            with a:
                plan["assumptions"]["cpi_annual"] = percent(
                    "CPI %/yr", plan["assumptions"]["cpi_annual"], "cpi", low=-10, high=20,
                    help="Indexes spending, CGT cost bases from 1 July 2027 and CPI-linked thresholds, and converts "
                         "results to today's dollars.")
            with b:
                plan["assumptions"]["wage_growth_annual"] = percent(
                    "Wage growth %/yr", plan["assumptions"]["wage_growth_annual"], "wages", low=-10, high=20,
                    help=f"Raises salary each year (if ticked on the {next(iter(tabs_of(plan)))} tab) and indexes contribution "
                         "caps, MLS thresholds and the Age Pension's basic rate.")
            st.caption("Tax and super rules are sourced for 2026-27; later years apply enacted changes and project indexed "
                       "thresholds with these assumptions (see docs/rules/au-projection.md).")
    with right:
        with card("market"):
            st.subheader("Market simulation")
            a, b = st.columns(2)
            with a:
                plan["market"]["retirement_paths"] = int(st.number_input(
                    "Daily retirement-ledger paths", 1, 2000, int(plan["market"]["retirement_paths"]), 1,
                    key=key("retirement_paths"),
                    help="The first shared market draws are run through the full daily tax, spending and super ledger. "
                         "Each takes about a quarter of a second per ten years on one core, and the paths are shared "
                         "across the calculation cores. 100 or more is recommended for shortfall rates; 500 gives five "
                         "paths in the worst 1%."))
                plan["market"]["block_length"] = int(st.number_input(
                    "Average block length (trading days)", 1, 1260, int(plan["market"]["block_length"]), 1,
                    key=key("block_length"), help="How long, on average, each copied run of history is."))
            with b:
                plan["market"]["paths"] = int(st.number_input(
                    "Portfolio paths", 16, 5000, int(plan["market"]["paths"]), 100, key=key("paths"),
                    help="Market paths for the portfolio statistics on the Markets page. 1,000 gives stable medians and "
                         "usable 5th/95th percentiles."))
                plan["market"]["seed"] = int(st.number_input("Random seed", 0, 2147483647, int(plan["market"]["seed"]), 1,
                                                              key=key("seed")))
            # Labels must not change between reruns: Streamlit matches the stored choice by its label, and the
            # automatic count moves with free memory, so it is shown in the help instead.
            st.selectbox("Calculation cores", [0, *range(1, (os.cpu_count() or 1) + 1)], key="calculation_cores",
                         format_func=lambda n: "Automatic" if n == 0 else str(n),
                         help="Worker processes for the daily ledgers, each using one hardware thread at below-normal priority. "
                              "Automatic looks at how busy the computer is when a run starts and uses half of the threads other "
                              "programs leave free, keeping 4 GB of memory available. Choose a number to use that many "
                              "whatever else is running: more for a faster run, fewer for a quieter computer. This is a setting "
                              "for this computer, not part of the plan file.")
            if not calculation_cores():
                st.caption(f"Automatic uses up to {most_workers()} of this computer's {os.cpu_count() or 1} threads, and fewer "
                           "while other programs are busy.")
            block = plan["market"]["block_length"]
            explain(f"""
Each simulated future is stitched together from **runs of real history**. The simulator picks a random trading day in
the shared history and copies the following days in order (every ticker on the same day, so they move together as
they really did). After each day it either carries on with the next historical day or, with probability
1/{block}, jumps to a new random day and starts another run. Runs therefore last **{block} trading days on average**
(about {block / 21:.0f} months; there are roughly 252 trading days a year), some much shorter and some much longer.

**Why it matters.** Within a run, real patterns survive: a crash that unfolds over weeks, a volatile spell, a
recovery. Between runs, eras are mixed, so one path might go from 1987 to 2008 to 1975.
- **Longer blocks** (e.g. 252, one year) keep longer patterns such as multi-month bear markets and the way rates
  and stocks moved together for a while, but each path repeats larger chunks of the same history, so paths look
  more alike.
- **Shorter blocks** (e.g. 5–21) mix history more freely and give more variety, but break up longer crises and
  trends into pieces, which can understate how long bad stretches last.
- **1** draws every day independently, losing all short-term patterns; usually too optimistic about smooth paths.

63 days (about three months) is a common middle ground. If results change a lot between, say, 21 and 252, treat the
difference as part of the uncertainty. Longer generated horizons repeat patterns; they do not create longer
observed history.
""", "What is the average block length?")


TABS = {"You": inputs_you, "Investments": inputs_investments, "Retirement": inputs_retirement, "Assumptions": inputs_assumptions}
COUPLE_TABS = {"You both": inputs_both, "Home": inputs_home, "Investments": inputs_investments,
               "Retirement": inputs_retirement, "Assumptions": inputs_assumptions}


def tabs_of(plan) -> dict:
    return COUPLE_TABS if is_couple(plan) else TABS


def page(plan):
    """The Plan page. Every tab is drawn (inputs are cheap), so switching tabs needs no rerun of the inputs."""
    tabs = tabs_of(plan)
    if st.session_state.get("plan_tabs") not in (None, *tabs):  # the first tab has another name after a switch
        st.session_state["plan_tabs"] = next(iter(tabs))
    # A keyed, tracked tab set keeps the open tab when a widget on it reruns the app.
    for tab, draw_tab in zip(st.tabs(list(tabs), key="plan_tabs", on_change="rerun"), tabs.values()):
        with tab:
            draw_tab(plan)
