HATMOSPHERE correction demo
===========================
What it does
  Runs the project's real correction code (correct_data.py, unchanged) on one
  walk, Mvan in Yaounde, and shows raw versus corrected data:
    - PM2.5: humidity correction (EPA / Barkjohn 2021). The PMS5003 over-reads
      in humid air, so corrected values are lower.
    - CO and NO2: the gas sensor drifts upward all session, so each reading is
      expressed as a percent change against a rolling 15-minute baseline.
      No absolute ppm is claimed (the sensor ran at 3.3 V instead of 5 V).
  The hat warms up indoors before each walk, so the summary and chart separate
  that warm-up (grey) from the outdoor walk. For the Mvan run the walk starts
  41 minutes in, when the light sensor jumps as the hat goes outside.
  It also checks its own output against the analysis file used in the map.

Run it
  pip install matplotlib
  python3 demo.py

Files
  demo.py                       the demo
  correct_data.py               the full correction pipeline (all six runs)
  mvan_raw.csv                  raw data from the hat, one walk
  mvan_published_analysis.csv   the corrected file behind the published map
  demo_output.png               the chart it draws
