# ADR 0065: keep each chart's specification, and point at paths through cells

Date: 2026-12-05.

Status: accepted; implemented and tested.

## Context

**User report** (5 December 2026, after comparing three portfolios): the Compare page is very slow, especially when
switching between dropdowns and even when opening *How to read this*; improve the speed of that page and of every
feature.

**Measured** on 5 December 2026 on a saved run of 1,000 paths over 50 years with three portfolios and two spending
strategies.

On the server, with the app driven by Streamlit's test harness under a profiler:

- Every rerun of a results page rebuilt every chart on it, whatever was clicked: 2.3 s for Compare, 3.0 s for
  Outcomes and 2.3 s for Markets. Almost all of it was Altair: building each chart, a copy of the whole chart for
  each `configure_*` call, and validation against the Vega-Lite schema. [ADR 0056](0056-stacked-path-chart-speed.md)
  had removed these for the single-path chart only.
- The tables behind a page (outcomes, yearly states, groups, shares) were all worked out when the first page asked
  for any of them.
- `charts.add_age` took 0.7 s on 200,000 rows, because it worked out an age for every row and not for every date.

In the in-app browser, at 1,400 by 900 with the pane visible, counting tasks that block the page for over 50 ms:

- A click on the Compare page took 1.3 to 2.0 s before the page was idle. Adding the 10th percentiles then froze
  the browser for about 4.7 s: the wealth chart was 3,753 SVG elements, most of them the invisible hover target and
  the cell around it that Vega-Lite's nearest-point search adds for every point.
- Showing the Outcomes page froze the browser for 3.3 to 3.7 s every time, with or without a rerun on the server.
  The all-paths chart had 16,700 invisible hover points, one for each drawn path and year, and a cell around each.
  In a plain page with Vega 5.33 the same specification took 0.83 s to evaluate and 0.70 s to evaluate again after
  a change of width; without the hover points both took under 0.1 s. Streamlit's chart component evaluates a chart
  once when it is created and again after fitting it to the page, and inside the app the two evaluations took about
  1.6 s and 1.4 s.

## Alternatives considered

- **A fragment around each card**, so a click reruns one card. The clicked card's chart would still be rebuilt, at
  0.5 to 1 s, and changing page would be no faster. Not chosen; the tabs of the Outcomes page stay fragments.
- **`st.cache_data` for the charts.** It hashes its arguments on every call, here tables of several hundred
  thousand rows, and a run is not hashable. Rejected for a dictionary in the session keyed by the run's identity.
- **Hand-written Vega-Lite instead of Altair.** It would remove the time to build a chart the first time, but
  duplicates the shared chart builders, as ADR 0056 found. Not done.
- **The canvas renderer alone for the Compare wealth chart.** Measured: the freeze fell from 4.7 s to 0.57 s. A
  strip for each month halved it again and lets one hover box list every compared result. Both are used.
- **Fewer hover points on the all-paths chart** (every fifth year): still a nearest-point search with a cell for
  each point, and a coarser date. Rejected.
- **One hover cell for each path and year**, cut exactly halfway between neighbouring paths: exact, but as many
  marks as before (16,700). Rejected for the bands below, which give 4,175 cells on the measured run.
- **Every table written into the chart as JSON**, so the browser need not turn Arrow back into rows. Measured on
  three visits to each results page: the browser was blocked for the same time either way, and each redraw took
  0.02 to 0.1 s longer on the server, which has to write the JSON again. Rejected, except for a table that Arrow
  cannot carry (below).
- **Kept specifications, tables converted once, and hover cells (chosen).**

## Decision

- **Keep what a page works out.** `theme.once(key, make)` keeps a table and `theme.draw_once(key, build)` keeps a
  chart's finished specification in the session, for the 120 most recently used keys. The key names the run
  (`id(run)`) and every choice the result depends on. `state.clear_result_caches` empties these and the other
  per-result caches whenever the results on screen are replaced: a run that finishes or fails, a stale run that is
  dropped, saved results that are opened or saved.
- **No validation or chart copies in the app, for every chart.** `theme.drawable` builds the dictionary without
  Altair's schema validation and adds the configuration to the dictionary, as ADR 0056 did for one chart. The test
  suite sets `FINANCIAL_SIMULATIONS_VALIDATE_CHARTS`, so every chart drawn under test is validated.
- **Tables are converted once.** Streamlit takes a specification's named tables out and converts them to Arrow on
  every draw. `theme.packed` converts them when the specification is built, so sending a kept chart again costs
  no conversion. A table with a list in a cell (the all-paths chart's rows of quarterly values) is written into
  the view that uses it instead (`theme.inlined`): sent as Arrow, its lists did not reach Vega as lists and the
  highlighted line was not drawn.
- **Compare wealth chart:** canvas, and one invisible strip for each month (`charts.cursor_layers`) whose hover
  box lists every compared result's median, and 10th percentile when shown.
- **All-paths chart:** the pointer is over one of a few thousand invisible cells (`charts.hover_cells`). For each
  plotted year the wealth axis, as drawn, is cut into 256 equal bands that go on above a linear axis's top to the
  highest path; a band belongs to the drawn path nearest its middle on that date, and neighbouring bands of one
  path are joined. The highlighted line is sent as one row of quarterly values for each drawn path, and the browser
  unpacks only the pointed path's row.
- **Derived tables on demand.** `results.Derived` works out each table the first time a page reads it.
- `charts.add_age` works out each date's age once. `charts.paths_image` builds every line's points at once and
  draws straight to pixels instead of saving a PNG and reading it back.

## Reasons and evidence

- **Measured** after the change, same run, not profiled. On the server, a rerun with nothing to rebuild took
  0.06 to 0.08 s for Compare, 0.11 to 0.12 s for Outcomes and 0.12 s for Markets; the Method page, which has no
  chart, took 0.09 s. (Profiled before the change: 2.3, 3.0 and 2.3 s.) The first draw of the Compare page takes
  about 1.0 s, and adding the 10th percentiles for the first time 0.35 s.
- **Measured** in the in-app browser: a click on the Compare page (10th percentile, another flow, full retired
  years) took 0.25 to 0.83 s until idle, with the longest block 0.15 to 0.31 s; opening *How to read this* caused
  no task over 50 ms. Showing the Outcomes page blocked for 0.35 to 0.74 s in its longest task. The all-paths
  specification fell from 5.9 MB to 1.6 MB and, in the plain page, from 0.83 s to about 0.08 s to evaluate and
  from 0.70 s to about 0.07 s to evaluate again.
- **Measured:** `add_age` on 200,000 rows fell from 0.7 s to 0.075 s with identical output; `paths_image` is 35 to
  45% faster and returns an identical image.
- **Engineering judgement:** 256 bands is under two pixels a band on the chart's 430 pixels, finer than a pointer
  can be placed. With 96 bands the measured run had 1,965 cells and with 512 bands 6,701, for about 0.06 and 0.11 s to
  evaluate; 256 keeps bands of about five pixels after a threefold zoom.
- **Engineering judgement:** skipping validation is safe only while tests validate the same charts. The app tests
  draw their pages with validation on, and `tests/test_chart_speed.py` and `tests/test_story_chart.py` validate
  the charts they build.
- **Not measured:** paint time, and the time to handle one pointer move over the cells.

## Consequences

- A redraw whose inputs have not changed sends an identical specification, so the browser leaves the chart as it
  is, zoom and legend clicks included. This now holds on every results page.
- A chart drawn with `draw_once` must name everything it depends on in its key, or it shows a stale chart. A key
  that names too much only costs a rebuild.
- An invalid chart would now fail in the browser, as Vega-Lite's error, and not in Python. Tests are the guard.
- The all-paths chart highlights the path nearest the pointer in wealth in the pointer's year, to within one band.
  Before, it was the nearest yearly point in both directions. After zooming in by more than about three times,
  paths closer together than a band cannot be told apart by pointing; their numbers remain on the Paths page.
- The Compare wealth chart's hover box shows a month for all results at once, not one line's point, and its text
  cannot be selected (canvas), as on the single-path chart.
- The first draw of each chart still pays Altair's build time: about 1 s for the Compare page and about 2 s for
  the Outcomes page of a portfolio and strategy not yet shown.
- The session keeps up to 120 specifications and tables for the results on screen. After every page and several
  choices on the measured run it held 42, about 8 MB in all; the largest was an all-paths chart at 1.6 MB.
- Opening saved results still takes about 2.5 s to read the files. Not changed here.

## Implementation and validation

- **Code:** `ui/theme.py` (`once`, `draw_once`, `described`, `drawable`, `inlined`, `packed`); `ui/state.py`
  (`clear_result_caches`); `ui/results.py` (`Derived`); `ui/charts.py` (`hover_cells`, `all_paths_chart`,
  `add_age`, `paths_image`); `ui/more_pages.py` (`wealth_chart` and the Compare and Markets pages);
  `ui/outcomes_page.py`; `ui/paths_page.py`; `retirement/strategy_results.py` (`comparison_table` takes the
  outcomes already worked out).
- **Methodology:** [plan-and-app.md](../methodology/plan-and-app.md), "How the results pages are drawn",
  "Comparing portfolios" and the all-paths chart under "Results: how each figure is defined".
- **Tests:** `tests/test_chart_speed.py`: the hover cells tile each year and the axis and name the nearest path on
  both axes; the all-paths chart has no nearest-point search, fewer cells than paths times years, and one row of
  quarterly values for each path; the Compare wealth chart has one strip a month and a hover box for every result;
  kept results are worked out once, the least recently used are dropped, and all are cleared with the results;
  only a table with lists is written into the views that use it, and the others are sent as Arrow. The ledger is
  not touched.
- **Browser check** on 5 December 2026, saved 1,000-path run: every chart on the Outcomes, Paths, Compare and
  Markets pages drew with no error; pointing at the all-paths chart highlighted the line under the pointer on the
  log and the linear axis, and after a Shift+scroll zoom; the Compare wealth chart's hairline and hover box
  followed the pointer with the 10th percentiles on; the single-path chart's hairline and hover box followed the
  pointer in all three panels.
