# ADR 0068: blank pictures under test, and fewer whole runs

Date: 2026-12-06.

Status: accepted; implemented and tested. Continues the test-suite trimming of
[ADR 0057](0057-hover-box-rows-and-a-shorter-test-suite.md).

## Context

**User request** (6 December 2026): the test suite should not test things that do not need testing or have an
extremely low probability of failing, and it should be efficient: every change to the repository took a long time
because of it.

**Measured** on 6 December 2026, before this change: 317 tests passed in 291 s, and in 277 s in the run before the
commit of ADR 0066 and 0067. Profiling with `cProfile` found two causes:

- **Report pictures.** Every plan run with an output folder writes its PNG plots, one set for each compared portfolio
  and strategy. Drawing and laying them out took about a third of the suite's time, and no test looked at the
  pixels except `tests/test_reporting.py`'s check that its pictures are not blank.
- **Whole runs repeated.** Timed with blank pictures: three app tests each started the app and ran a plan (65 s
  together); the compared-portfolios test ran three portfolios and then the plan again without them to check that
  their folders were removed (31 s); a separate test ran a plan only to check the strategy folders that the
  compared-portfolios run also writes (7 s); and the "both" wealth-target rule's test wrote report files and re-ran
  each path's ledger (12 s), as the "either" rule's test does with the same code.

## Alternatives considered

- **Run the tests in parallel** with pytest-xdist. It would shorten the wall time most, but adds a dependency to
  download and install, and `scripts/ledger_reference.py` runs pytest in its own process to collect ledger
  fingerprints. Left as a separate choice for the user.
- **Use a lower resolution for pictures under test.** Drawing still costs most of its time at a lower resolution.
- **Skip report files in every test.** The reports are part of what a run produces; tests should still check that
  each one is written, under its name.
- **Lay out every picture.** The first version of this change did, and it still took about 10 s of the
  compared-portfolios test: each portfolio and strategy lays out pictures of the same names from the same code.

## Decision

### Pictures

`tests/conftest.py`'s `quick_pictures` fixture, used by every test, replaces `Figure.savefig`. It writes a blank PNG
of the picture's size. The first picture of each file name in the session is laid out in full
(`Figure.draw_without_rendering`), which formats and parses every label and tick, so an unescaped `$` in a title or
a failing tick formatter still fails a test. A test marked `pictures` draws its pictures in full; the marker is on
`tests/test_reporting.py::test_cli_produces_portable_inspectable_artifacts`, which checks that its pictures are not
blank.

### Tests removed or merged, and why

| Test | Change and reason |
| --- | --- |
| `test_compared_portfolios_run_on_the_same_draws_and_write_their_own_folders` | Runs two portfolios instead of three. The super-only portfolio's plan is still checked through `portfolio_plan`; running it exercises the same code. The second run after removing the compared portfolios, to check that their folders were removed, is gone, as the same check for strategies went in ADR 0057. |
| `test_every_compared_strategy_runs_on_the_same_draws_and_writes_its_own_folder` | Merged into the compared-portfolios test, which already runs two strategies: the same retirement dates and wealth for each strategy, spending that differs after retirement, each strategy's folder and files, and the strategy comparison table. One plan run fewer. |
| `test_app_compares_ticked_strategies_and_ignores_a_stale_cores_choice`, `test_app_compares_portfolios_and_shows_each_ones_results`, `test_app_shows_when_the_paths_retire_for_a_wealth_target` | Merged into `test_app_compares_portfolios_strategies_and_a_wealth_target`: one app start and one plan run with two portfolios, two strategies and a wealth target, with the checks of all three. Two app starts and two plan runs fewer. |
| `test_a_wealth_target_and_the_planned_age_must_both_be_reached` | Runs without report files and no longer re-runs each path's ledger to compare it: branching at the retirement date and writing the files are the same code as for the "either" rule, tested in the test before it. It still checks every path's retirement date against its wealth. |
| `test_a_wealth_target_sets_each_paths_retirement_date` | Re-runs one path's ledger instead of two. The ledger's own tests (`tests/test_ledger.py`) check branching at a wealth target in depth; this test checks the plan's part, the moved retirement date and the pension's start. |

The worker processes that run ledgers in every full-size run were tested only through one of the merged app tests;
the shared `quick_run` fixture now runs its ledgers in two worker processes, so that path is still tested.

## Reasons and evidence

- **User requirement:** the request above.
- **Engineering judgement:** as in ADR 0057, a test earns its time by the chance of the bug it guards against, the
  cost of that bug, and whether a cheaper test already guards against it. A picture's pixels are matplotlib's own
  work, and the PNGs are inspected by eye when the plots change. Pictures of the same name are drawn by the same
  function, so a label that fails for one portfolio or strategy almost always fails for the first.
- **Measured:** see *Implementation and validation*.

## Consequences

- A picture that matplotlib can lay out but not draw would pass every test but the one marked `pictures`. A label
  that fails only for the data of a later picture of the same name would also pass.
- The PNGs written under test are blank, so a test that looks at a picture's pixels must be marked `pictures`.
- Removing a compared portfolio's folder when a plan goes back to one portfolio is no longer tested.
- Earlier records (ADRs 0044, 0046, 0047, 0063, 0064 and 0066, and the planner validation record) name tests by
  the names they had then; the table above says where their checks went.
- The suite's remaining time is mostly whole plan runs that tests check, the two app tests (about 45 s together) and
  the comparison and study runs.

## Implementation and validation

- **Code:** `tests/conftest.py` (`quick_pictures`), `pyproject.toml` (the `pictures` marker), `tests/test_plan.py`,
  `tests/test_reporting.py`. No source code changed.
- **Methodology:** [plan-and-app.md](../methodology/plan-and-app.md) (*Validation, limitations and references*).
- **Measured** on the same computer on 6 December 2026: 314 tests pass in 140 s, against 291 s for the 317 before.
  The merged app test takes 23 s (65 s for the three it replaces), the compared-portfolios test 10 s (31 s with blank
  pictures, plus 7 s for the merged strategy test), the "both" rule's test 2 s (12 s) and the "either" rule's 7 s
  (14 s). Blank pictures alone, with every picture laid out, gave 231 s. The two app tests and the
  compared-portfolios test now take 50 s of the 140; the rest of the suite is under 8 s per test.
