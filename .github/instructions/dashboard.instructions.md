---
description: How to change the dashboard that `chart` makes, and its example image. Read before editing chart.html or the chart code in familiaris.py.
applyTo: "chart.html,familiaris.py,.github/assets/dashboard.png"
---

# Dashboard

`chart.html` holds the styles and the script. `chart_html` in `familiaris.py` fills it in.

- The page holds figures and pattern texts only. Never put notes, recall questions or answers in it.
- It loads nothing from the internet. Styles, script and SVG stay inline.
- "Your habit now" comes first: the open trial, or else the first suggestion.
- Each tool has one colour, the same in every chart. Cream is for lettering and for
  all tools together.
- A percentage with under `ENOUGH` cases is a gap in the line and "too few" in the table. Never draw
  it as 0.
- Every chart has a tip for the pointer and the keyboard, and a table under it.
- `try`, `verdict` and `daily` save the page again. In `daily` that comes after the weekly part,
  or the page misses a trial that has just started.

## Look at it

Tests do not see the layout. Fill a temporary home with made-up figures, as in
[tests.instructions.md](tests.instructions.md), run `chart --no-open` and look at the
page at 1260 pixels wide and at 700. Check it with a trial, with only a suggestion and with neither.

`.github/assets/dashboard.png` is the example in the README. When the page looks
different, make it again from made-up figures, 1260 pixels wide at double scale, and
update its description in the README. Never use a screenshot of the user's own page.
