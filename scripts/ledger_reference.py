"""Record fingerprints of daily-ledger results, then check later code against them.

For restructuring the ledger or its summaries without changing a result (ADR 0062). ``write`` runs a set of
invented plans (and any plan files given) through the daily ledger and the path summary, and stores a fingerprint of
every output column and record. ``check`` runs them again and reports each part that differs. Fingerprints cover the
exact bytes of numeric columns and the text form of every other value, so a change in the last bit, in a column's
type or in the order of the columns is reported.

    python scripts/ledger_reference.py write output/ledger-reference/reference.json --tests
    python scripts/ledger_reference.py check output/ledger-reference/reference.json --tests

``--tests`` also runs the test suite and fingerprints every ledger and summary the tests calculate in this process,
in call order (``--deselect`` leaves out tests added since the reference was written). ``--plan FILE`` adds a plan
file (repeatable); plan files are named by position, never by path. Each plan's compared strategies are also run
through ``run_ledger_branches`` and must equal their own full runs. The reference file belongs under ``output/``,
which Git ignores.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np


STRATEGIES = ["fixed", "guyton_klinger", "vanguard", "percent"]


def _digest(value) -> str:
    h = hashlib.sha256()
    if isinstance(value, np.ndarray) and value.dtype != object:
        h.update(value.dtype.str.encode())
        h.update(np.ascontiguousarray(value).tobytes())
    else:
        h.update(repr(value).encode())
    return h.hexdigest()[:20]


def _frame(prefix: str, frame) -> dict:
    out = {f"{prefix}:columns": _digest(list(frame.columns)), f"{prefix}:index": _digest(frame.index.to_numpy())}
    for column in frame.columns:
        values = frame[column].to_numpy()
        out[f"{prefix}:{column}"] = _digest(values if values.dtype != object else list(values))
    return out


def ledger_digests(result) -> dict:
    """Fingerprints of one ledger's daily frame, event log, yearly records and outstanding items."""
    return {**_frame("daily", result.daily), **_frame("events", result.events), "annual": _digest(result.annual),
            "outstanding": _digest(result.outstanding)}


def summary_digests(summary) -> dict:
    """Fingerprints of one path summary: its outcome row, month-end series and financial-year rows."""
    outcome, monthly, rows = summary
    out = {"outcome": _digest(outcome), "rows": _digest(rows)}
    for name, values in (monthly or {}).items():
        out[f"monthly:{name}"] = _digest(np.asarray(values))
    return out


def variants() -> dict:
    """Invented plans that between them use every part of the ledger: ``name -> (plan, paths)``."""
    from financial_simulations.retirement.plan import default_plan

    def plan(years=50, compare=("fixed",), **sections):
        raw = deepcopy(default_plan())
        raw["plan"]["years"] = years
        raw["spending"]["compare"] = list(compare)
        if list(compare) != ["fixed"]:
            raw["spending"]["retirement"] = "percent"
        for section, values in sections.items():
            raw.setdefault(section, {}).update(values)
        return raw

    return {
        "default": (plan(compare=STRATEGIES), 8),
        "home_loan": (plan(compare=("fixed", "guyton_klinger"), mortgage={"balance": 400000.0, "extra_share": 0.5},
                           home={"value": 900000.0}), 4),
        "property": (plan(compare=("fixed", "vanguard"), mortgage={"balance": 250000.0},
                          investment_property={"value": 700000.0, "weekly_rent": 600.0, "loan": 500000.0,
                                               "interest_only_years": 5.0}), 4),
        "renter_moves_in": (plan(compare=("fixed", "percent"), person={"homeowner": False, "weekly_rent": 550.0},
                                 investment_property={"value": 650000.0, "weekly_rent": 580.0, "loan": 300000.0,
                                                      "losses_offset_salary": True, "move_in_date": "2034-03-01"}), 4),
        "fixed_saving": (plan(outside={"saving": "fixed", "contribution_per_year": 20000.0, "cash_interest": 0.0,
                                       "rebalance": "none"}, super={"rebalance": "none", "realised_gains": 0.0}), 4),
        "retired": (plan(years=30, compare=("fixed", "guyton_klinger"),
                         person={"date_of_birth": "1958-02-10", "retirement_age": 65},
                         employment={"annual_salary": 0.0, "salary_sacrifice_per_year": 0.0},
                         outside={"cash": 40000.0, "investment_balance": 150000.0, "opening_cost_base": 90000.0},
                         super={"balance": 300000.0, "total_super_balance_prior_30_june": 300000.0},
                         spending={"annual": 70000.0, "retirement_percent": 0.09}), 4),
    }


_MARKETS: dict = {}


def _case(task):
    """One market draw of one plan: every compared strategy's ledger and summary fingerprints, and seconds taken."""
    from financial_simulations.data.plan_markets import plan_markets
    from financial_simulations.markets.resampling import Sampler, sample_indices
    from financial_simulations.retirement.analysis import retirement_start, target_observations
    from financial_simulations.retirement import ledger
    from financial_simulations.retirement.ledger import run_ledger
    from financial_simulations.retirement.paths import _summarise
    from financial_simulations.retirement.plan import build_inputs, normalize_plan, strategy_plan
    from financial_simulations.rules.au.parameters import UnsupportedRule

    name, raw, path = task
    plan = normalize_plan(raw)
    if name not in _MARKETS:
        market = plan_markets(plan)
        _MARKETS[name] = market, len(target_observations(plan, market)) - 1
    market, steps = _MARKETS[name]
    rows = sample_indices(len(market.path.returns), steps, Sampler("stationary", plan["market"]["block_length"]),
                          seed=plan["market"]["seed"], path_id=path).indices
    returns = market.path.returns[rows]
    out, seconds, scenarios = {}, [0.0, 0.0], []
    for rule in plan["spending"]["compare"]:
        inputs, scenario, years, _ = build_inputs(strategy_plan(plan, rule), market=market, returns=returns)
        scenarios.append(scenario)
        key = f"{name}/{rule}/{path}"
        began = time.perf_counter()
        try:
            result = run_ledger(inputs, scenario, years)
        except UnsupportedRule as exc:
            out[key] = {"error": str(exc)}
            continue
        middle = time.perf_counter()
        summary = _summarise(path, result, retirement_start(plan), plan["assumptions"]["cpi_annual"])
        seconds[0] += middle - began
        seconds[1] += time.perf_counter() - middle
        out[key] = {**ledger_digests(result), **summary_digests(summary)}
    if hasattr(ledger, "run_ledger_branches"):
        # The strategies again, with the days before retirement calculated once: each must equal its own full run.
        branched = ledger.run_ledger_branches(inputs, scenarios, years)
        for rule, result in zip(plan["spending"]["compare"], branched):
            entry = out[f"{name}/{rule}/{path}"]
            if isinstance(result, Exception):
                if entry.get("error") != str(result):
                    entry["branched run"] = f"raised {result}"
            elif any(entry.get(part) != digest for part, digest in ledger_digests(result).items()):
                entry["branched run"] = "differs from the full run"
    return out, seconds


def plan_fingerprints(plan_files, workers: int) -> dict:
    from financial_simulations.retirement.plan import load_plan_text

    cases = dict(variants())
    for position, file in enumerate(plan_files, start=1):
        cases[f"plan-file-{position}"] = (load_plan_text(Path(file).read_text(encoding="utf-8"), Path(file).name), 4)
    tasks = [(name, raw, path) for name, (raw, paths) in cases.items() for path in range(paths)]
    out, ledger, summary = {}, 0.0, 0.0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for digests, seconds in pool.map(_case, tasks):
            out.update(digests)
            ledger += seconds[0]
            summary += seconds[1]
    print(f"{len(out)} ledgers from {len(cases)} plans: {ledger / len(out):.2f} s a ledger and "
          f"{summary / len(out):.2f} s a summary on average, {workers} at a time")
    return out


def test_fingerprints(deselect=()) -> list:
    """Run the test suite here and fingerprint each ledger and summary the tests calculate, in call order.

    ``deselect`` names tests to leave out (pytest node ids): tests added since the reference was written, whose
    ledgers would otherwise shift every later call.
    """
    import pytest
    # Imported first, so these modules keep the real functions and only the tests' own calls are recorded.
    from financial_simulations.retirement import ledger, ledger_store, paths, run_plan  # noqa: F401

    calls = []

    def recorded(function, kind, digests):
        def wrapper(*args, **kwargs):
            try:
                result = function(*args, **kwargs)
            except Exception as exc:
                calls.append([kind, {"error": f"{type(exc).__name__}: {exc}"}])
                raise
            calls.append([kind, digests(result)])
            return result
        return wrapper

    ledger.run_ledger = recorded(ledger.run_ledger, "ledger", ledger_digests)
    paths._summarise = recorded(paths._summarise, "summary", summary_digests)
    code = pytest.main(["-q", "-p", "no:cacheprovider", "tests", *(f"--deselect={node}" for node in deselect)])
    if code != 0:
        raise SystemExit(f"The test suite failed (exit code {code}); fingerprints were not compared.")
    return calls


def differences(old, new) -> list:
    lines = []
    if isinstance(old, list):
        if len(old) != len(new):
            lines.append(f"tests: {len(old)} recorded calls before, {len(new)} now")
        for position, (before, after) in enumerate(zip(old, new)):
            if before[0] != after[0]:
                lines.append(f"tests: call {position} was a {before[0]}, now a {after[0]}")
            else:
                lines += [f"tests call {position} ({before[0]}): {part}" for part in _parts(before[1], after[1])]
        return lines
    for key in sorted(set(old) | set(new)):
        if key not in old or key not in new:
            lines.append(f"{key}: only in the {'reference' if key in old else 'new results'}")
        else:
            lines += [f"{key}: {part}" for part in _parts(old[key], new[key])]
    return lines


def _parts(before: dict, after: dict) -> list:
    return [part for part in sorted(set(before) | set(after)) if before.get(part) != after.get(part)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("write", "check"))
    parser.add_argument("file")
    parser.add_argument("--plan", action="append", default=[], help="a plan file to include (repeatable)")
    parser.add_argument("--tests", action="store_true", help="also fingerprint the ledgers the test suite calculates")
    parser.add_argument("--deselect", action="append", default=[], help="with --tests: a test to leave out (repeatable)")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    file = Path(args.file)
    new = {"plans": plan_fingerprints(args.plan, args.workers)}
    if args.tests:
        new["tests"] = test_fingerprints(args.deselect)
        print(f"{len(new['tests'])} ledgers and summaries from the test suite")
    if args.action == "write":
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(new) + "\n", encoding="utf-8", newline="\n")
        print(f"Wrote {file}")
        return
    old = json.loads(file.read_text(encoding="utf-8"))
    lines = [line for part in new for line in differences(old.get(part, type(new[part])()), new[part])]
    if lines:
        print(f"{len(lines)} differences from {file}:")
        print("\n".join(lines[:60]))
        sys.exit(1)
    print(f"Every fingerprint equals {file}")


if __name__ == "__main__":
    main()
