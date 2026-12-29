#!/usr/bin/env python3
"""
HATMOSPHERE correction demo.

Runs the project's real correction code (correct_data.py, unchanged) on one
walk (Mvan, Yaounde, 2026-07-04) and shows raw vs corrected data.

    python3 demo.py                     # uses the bundled Mvan run
    python3 demo.py path/to/run.csv     # any raw run CSV from the hat

Needs: Python 3.9+ and matplotlib (pip install matplotlib).
Outputs: a summary in the terminal and demo_output.png next to this file.
Nothing is overwritten; the raw CSV is only read.
"""
import csv
import os
import statistics
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import correct_data as cd  # the actual pipeline functions (import has no side effects)

RAW = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "mvan_raw.csv")
PUBLISHED = os.path.join(HERE, "mvan_published_analysis.csv")

with open(RAW, newline="") as fh:
    rows = list(csv.DictReader(fh))
t0 = datetime.fromisoformat(rows[0]["timestamp"])
minutes = [(datetime.fromisoformat(r["timestamp"]) - t0).total_seconds() / 60 for r in rows]

# ---- Where the walk actually starts -----------------------------------------
# The hat warms up indoors before the walk, so the first stretch of every run is
# not outdoor air. For the bundled Mvan run the hat went outside at row 248
# (light jumps from about 130 lux to over 1,400 lux, 41 minutes in). For other
# runs the first GPS fix is used. The logger's own 5-minute warm-up is always skipped.
WALK_START = {"mvan_raw.csv": 248}
def find_walk_start(rows, name):
    if name in WALK_START:
        return WALK_START[name]
    for i, r in enumerate(rows):
        if r.get("gps_fix") == "1":
            return i
    return 0
START = max(find_walk_start(rows, os.path.basename(RAW)), 30)

# ---- 1. Particulate matter: humidity correction (EPA / Barkjohn 2021) -------
pm = [cd.correct_pm(r) for r in rows]          # (pm2.5, pm1, pm10, ratio, flag)
raw25 = [cd.f(r, "pms_pm2_5") for r in rows]
cor25 = [p[0] for p in pm]
rh = [cd.f(r, "bme280_rh_pct") for r in rows]

# ---- 2. Gas sensor: rolling 15-minute baseline, relative response ----------
gas = {}
for label, col in cd.GAS_CHANNELS:
    raw = [cd.f(r, col) for r in rows]
    rel, _ = cd.compute_gas_relative(raw)
    gas[label] = (raw, rel)

# ---- Terminal summary -------------------------------------------------------
def med(v): return statistics.median([x for x in v if x is not None])
def walk(v): return v[START:]
def head_tail(v, n=60):
    v = [x for x in v if x is not None]
    return statistics.median(v[:n]), statistics.median(v[-n:])

print(f"\nRun: {os.path.basename(RAW)}   rows: {len(rows)}   duration: {minutes[-1]:.0f} min")
print(f"Outdoor walk starts at row {START} ({minutes[START]:.0f} min in); the summary below uses only the walk "
      f"({minutes[-1] - minutes[START]:.0f} min).\n")
print("PARTICULATES (PMS5003 PM2.5, ug/m3)")
print(f"  median raw            {med(walk(raw25)):7.1f}")
print(f"  median corrected      {med(walk(cor25)):7.1f}   (corrected = 0.524*raw - 0.0862*RH + 5.75)")
print(f"  median humidity       {med(walk(rh)):7.1f} %  <- high humidity makes the sensor over-read")
print(f"  rows flagged saturated (raw > 500): {sum(1 for p in walk(pm) if p[4] and 'SATURATED' in p[4])}")
print("\nGAS (MiCS-6814, raw ADC counts; no absolute ppm is claimed; the sensor also drifts upward during the indoor warm-up, shown in grey on the chart)")
for label, (raw, rel) in gas.items():
    a, b = head_tail(walk(raw))
    ra, rb = head_tail(walk(rel))
    print(f"  {label.upper():3s} raw counts, first vs last 60 walk rows: {a:6.0f} -> {b:6.0f}  ({b/a:4.1f}x)"
          f"   | vs rolling baseline: {ra:+5.1f}% -> {rb:+5.1f}%")

# ---- Check against the numbers that went into the published map -------------
if RAW.endswith("mvan_raw.csv") and os.path.exists(PUBLISHED):
    with open(PUBLISHED, newline="") as fh:
        pub = list(csv.DictReader(fh))
    ok = len(pub) == len(rows)
    for i, p in enumerate(pub):
        if not ok: break
        if p["pm2_5_corrected_ugm3"] and abs(float(p["pm2_5_corrected_ugm3"]) - round(cor25[i], 2)) > 1e-9: ok = False
        for label in gas:
            pv = p[f"mics_{label}_relative_pct"]
            dv = gas[label][1][i]
            if pv and dv is not None and abs(float(pv) - round(dv, 1)) > 1e-9: ok = False
    print(f"\nMatches the analysis file used in the published map: {'YES' if ok else 'NO'}")

# ---- Chart ------------------------------------------------------------------
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e6e5e0"
RAWC, CORC = "#8c8b86", "#2a78d6"
plt.rcParams.update({"font.family": "DejaVu Sans", "axes.edgecolor": GRID, "axes.labelcolor": MUTED,
                     "xtick.color": MUTED, "ytick.color": MUTED, "axes.facecolor": "#fcfcfb",
                     "figure.facecolor": "#fcfcfb"})

def shade(ax, label=False):
    ax.axvspan(0, minutes[START], color=GRID, alpha=0.7, lw=0)
    if label:
        ax.text(minutes[START] / 2, 0.45, "indoor warm-up", transform=ax.get_xaxis_transform(), ha="center", va="center", fontsize=9, color=MUTED)

def style(ax, title, ylabel):
    ax.set_title(title, loc="left", fontsize=11, color=INK, fontweight="bold")
    ax.set_ylabel(ylabel, fontsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    for s in ("top", "right"): ax.spines[s].set_visible(False)
    ax.tick_params(labelsize=8)

fig = plt.figure(figsize=(11, 9))
gs = fig.add_gridspec(3, 2, hspace=0.55, wspace=0.22)

ax = fig.add_subplot(gs[0, :])
shade(ax, label=True)
ax.plot(minutes, raw25, color=RAWC, lw=1.2)
ax.plot(minutes, cor25, color=CORC, lw=1.6)
ax.axhline(500, color=MUTED, lw=0.8, ls=(0, (4, 3)))
ax.text(minutes[-1], 505, "sensor saturates above 500", ha="right", va="bottom", fontsize=8, color=MUTED)
style(ax, "PM2.5: raw vs humidity-corrected", "µg/m³")
ax.text(0.01, 0.92, "raw sensor", transform=ax.transAxes, color=MUTED, fontsize=9, fontweight="bold")
ax.text(0.01, 0.78, "corrected", transform=ax.transAxes, color=CORC, fontsize=9, fontweight="bold")

for r_i, (label, name) in enumerate([("co", "CO"), ("no2", "NO2")], start=1):
    raw, rel = gas[label]
    a1 = fig.add_subplot(gs[r_i, 0]); a2 = fig.add_subplot(gs[r_i, 1])
    shade(a1)
    a1.plot(minutes, raw, color=RAWC, lw=1.4)
    style(a1, f"{name}: raw sensor counts", "ADC counts")
    a2.plot(minutes, rel, color=CORC, lw=1.4)
    a2.axhline(0, color=MUTED, lw=0.8)
    shade(a2)
    style(a2, f"{name}: % change vs rolling 15-min baseline", "% vs baseline")
    if r_i == 2:
        a1.set_xlabel("minutes since start", fontsize=9); a2.set_xlabel("minutes since start", fontsize=9)

fig.suptitle("HATMOSPHERE correction demo, Mvan walk, Yaoundé", x=0.06, ha="left", fontsize=13,
             color=INK, fontweight="bold", y=0.97)
out = os.path.join(HERE, "demo_output.png")
fig.savefig(out, dpi=140, bbox_inches="tight")
print(f"\nChart saved: {out}\n")
