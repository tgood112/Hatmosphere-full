# Correction demo

Runs the project's real correction code (`correct_data.py`, unchanged) on one walk, Mvan in Yaoundé, and shows raw readings next to corrected ones. It also checks its own output against the analysis file used for the published map.

**In your browser, nothing to install:** https://tgood112.github.io/Hatmosphere-full/code/demo/ (a JavaScript copy of the formulas, checked against the published file one reading at a time or all at once)

**In Python:**

```
pip install matplotlib
python3 demo.py
```

It needs Python 3.9 or newer, prints a summary, and saves `demo_output.png`. The raw CSV is only read, never changed. Pass another raw run CSV to try a different walk: `python3 demo.py path/to/run.csv`.

## What it shows

- **PM2.5:** humidity correction (EPA/Barkjohn 2021). The PMS5003 over-reads in humid air, so corrected values are lower.
- **CO and NO2:** the gas sensor drifts upward all session, so each reading is shown as a percent change from a rolling 15 minute baseline. No absolute ppm is claimed, because the sensor ran at 3.3 V instead of 5 V.
- **Warm-up:** the hat warms up indoors before each walk, so the summary and chart separate that time from the outdoor walk. On Mvan the walk starts 41 minutes in, when the light sensor jumps as the hat goes outside.

## Files

| File | What it is |
| --- | --- |
| [`demo.py`](demo.py) | The demo. |
| [`correct_data.py`](correct_data.py) | The correction pipeline for all six runs, identical to [`../correct_data.py`](../correct_data.py). |
| [`index.html`](index.html) | The in-browser version, with a JavaScript copy of the formulas. |
| [`mvan_raw.csv`](mvan_raw.csv) | Raw readings from the hat, one walk. |
| [`mvan_published_analysis.csv`](mvan_published_analysis.csv) | The corrected file behind the published map. |
| [`demo_output.png`](demo_output.png) | The chart the demo draws. |
