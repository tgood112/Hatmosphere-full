#!/usr/bin/env python3
"""
Souza point placement -- deliberately NOT a reconstruction.

Unlike Yatto, there is no route description, no waypoints, and no
landmark evidence (no described turns, no photo-confirmed points) for
Souza -- the user does not know how they moved during this walk. Per the
user's explicit instruction, this script does NOT attempt to infer real
movement. It places all logged rows along a short, straight west-to-east
line centered on the one known coordinate, evenly spaced by time, purely
so the points are visually distinguishable on the map instead of stacking
on a single pin. This carries NO positional claim beyond "somewhere very
close to this known coordinate" -- every row is labeled accordingly.
"""
import csv
import math

RAW_CSV = "/home/claude/work/realdata/workingdataset/souza-run_2026-06-26T16-51-42_CM/run_2026-06-26T16-51-42_CM.csv"
OUT_CSV = "/home/claude/work/realdata/workingdataset/souza-run_2026-06-26T16-51-42_CM/souza_placed_points.csv"

# 4°14'24.99"N 9°36'11.24"E
CENTER_LAT = 4 + 14/60 + 24.99/3600
CENTER_LON = 9 + 36/60 + 11.24/3600

TOTAL_SPAN_M = 30.0  # total west-to-east span of the line -- deliberately small/tight
M_PER_DEG_LON = 111320.0 * math.cos(math.radians(CENTER_LAT))

with open(RAW_CSV, newline="") as f:
    rows = list(csv.DictReader(f))

n = len(rows)
out_rows = []
for i, r in enumerate(rows):
    frac = i / (n - 1) if n > 1 else 0.0
    offset_m = (frac - 0.5) * TOTAL_SPAN_M  # -15m (west) to +15m (east)
    lon = CENTER_LON + offset_m / M_PER_DEG_LON
    lat = CENTER_LAT
    out_rows.append({
        "timestamp": r["timestamp"],
        "placed_lat": round(lat, 7),
        "placed_lon": round(lon, 7),
        "placement_method": "NOT_A_RECONSTRUCTION_straight_line_for_visualization_only",
        "path_and_timing_confidence": "PATH: UNKNOWN -- no route/waypoint evidence exists for this run. "
                                       "Points are spread on an arbitrary straight west-to-east line, tightly "
                                       f"centered (+/-{TOTAL_SPAN_M/2:.0f}m) on the one known coordinate, purely "
                                       "so rows are visually distinguishable. Do not read position/direction "
                                       "of any individual point as real movement -- only the aggregate location "
                                       "(near this coordinate) is meaningful.",
        "is_estimated_track": True,
    })

with open(OUT_CSV, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=[
        "timestamp", "placed_lat", "placed_lon", "placement_method",
        "path_and_timing_confidence", "is_estimated_track",
    ])
    w.writeheader()
    w.writerows(out_rows)

print(f"Wrote {len(out_rows)} rows to {OUT_CSV}")
print(f"Center: {CENTER_LAT:.6f}, {CENTER_LON:.6f}")
print(f"Span: {TOTAL_SPAN_M}m west-to-east")
print(f"First point: {out_rows[0]['placed_lat']}, {out_rows[0]['placed_lon']}")
print(f"Last point: {out_rows[-1]['placed_lat']}, {out_rows[-1]['placed_lon']}")
