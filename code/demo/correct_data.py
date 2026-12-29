#!/usr/bin/env python3
"""
HATMOSPHERE data correction pipeline -- run on the 6 confirmed real runs.

Adds a documented, literature-grounded correction/analysis layer on top of
each run's CSV. NEVER modifies or overwrites the original run CSV or
photos -- writes a new "<run>_analysis.csv" alongside it. Nothing is
deleted; everything questionable is flagged, not silently dropped.

=====================================================================
PM1.0 / PM2.5 / PM10 (PMS5003) -- humidity correction
=====================================================================
Source: US EPA / Barkjohn et al. 2021 (AMT) linear correction for
Plantower-based low-cost sensors:
    PM2.5_corrected = 0.524 * PM2.5_raw - 0.0862*RH + 5.75
RH = BME280 relative humidity (per project brief).
- Negative results clamped to 0.
- No published formula exists for PM1.0/PM10 specifically -- the SAME
  multiplicative ratio (corrected_pm25/raw_pm25) is applied to them.
  Documented EXTRAPOLATION, flagged as such, not a separate citation.
- PMS5003's specified linear range tops out ~500 ug/m3. Raw PM2.5 above
  that is flagged SATURATED_UNCERTAIN_MAGNITUDE.
- Validity check: PM1 <= PM2.5 <= PM10; violations flagged.

=====================================================================
MICS-6814 (NO2/CO/NH3) -- relative response only, NOT absolute ppm
=====================================================================
Why absolute ppm is not derivable:
- Datasheet: Vsupply=4.9-5.1V; heater voltages calibrated at that supply
  (RED~2.4V/OX~1.7V/NH3~2.2V via internal R1=130/R2=820/R3=27 ohm divider
  off a single 5V rail). This unit ran at 3.3V -> ~66% rated heater
  voltage -> ~44% rated heating POWER (P~V^2). MOS sensor sensitivity is
  strongly temperature-dependent (Korotcenkov et al., metal-oxide gas
  sensor reviews) -- not a linear scaling correctable without calibrating
  at this exact under-driven point, which wasn't done. No proper load
  resistor divider either, so Rs can't be derived from ADC volts.
=> No absolute ppm claimed anywhere in this pipeline.

Baseline method -- ROLLING, not static per-session:
Testing against a known combustion event showed this sensor drifts
continuously for an hour or more even in preheated sessions (confirmed:
Mvan was still climbing at minute 117 despite a proper preheat). A single
static "calmest window" baseline can land after real drift has passed a
genuine spike, making the spike look like a decrease. Fixed with a
TRAILING ROLLING baseline recomputed per row:
    trailing_window = 15 min of preceding rows (90 rows @ 10s)
    baseline(t) = median(raw values in window), excluding rows already
                  flagged as a spike in a first pass
    relative_response_pct(t) = (raw(t) - baseline(t)) / baseline(t) * 100

Preheat status (confirmed directly, not inferred):
- Mvan, Tropicana, Eggertsville, SIL: sensor was PREHEATED (powered on
  and warming for ~30 min) before logging started. First 15 min of each
  session flagged INSUFFICIENT_BASELINE_HISTORY (rolling window just
  doesn't have enough prior data yet -- a data-availability flag, not a
  sensor-state judgment).
- Yatto, Souza: NO preheat -- logging started from a cold sensor. Even
  preheated sessions show a steep transient lasting longer than these two
  runs' entire duration (16 min and 56 min respectively), so EVERY row in
  these two runs is flagged NO_PROPER_WARMUP_LOW_CONFIDENCE for the gas
  channels. Values are still computed and shown, not hidden -- just
  flagged so they aren't read with the same confidence as the preheated
  four.
Caveat documented, not resolved: MICS-6814 is cross-sensitive to
temperature/RH, and Cameroon (73-89% RH) vs Buffalo (~45% RH) differ
substantially -- some cross-location difference in relative_response
could be humidity-driven sensor behavior rather than gas concentration.

=====================================================================
Spike / event flagging (for map visualization)
=====================================================================
- pm25_spike: corrected PM2.5 > 3x that session's median corrected PM2.5
  AND corrected PM2.5 > 35.5 ug/m3 (US EPA AQI breakpoint into "Unhealthy
  for Sensitive Groups" -- a physically meaningful floor). Testing on the
  real Eggertsville data caught why this floor is necessary: an early
  version flagged rows at ~25-27 ug/m3 corrected as "spikes" purely
  because that session's overall median was very low (quiet park walk),
  even though 25-27 ug/m3 is unremarkable ambient air. Relative-only
  thresholds are scale-blind; the absolute floor prevents a trivial wobble
  in a very clean session from being reported as an event.
- gas_spike (per channel): relative_response_pct exceeds a PER-SESSION
  statistical threshold = max(session_mean + 2*session_stdev, 25%). Each
  session gets a threshold calibrated to its own noise level (e.g. SIL's
  quiet ~15% swings vs. Yatto/Souza's noisier ~80-90% swings) rather than
  one fixed cutoff that would over- or under-fire depending on session.
- combustion_fingerprint_candidate: pm25_spike AND >=1 gas_spike on the
  SAME row (matches the documented PM+CO/NH3 combustion signature).
Thresholds for MAP VISIBILITY (symbology/filtering), not certified
concentration claims.
"""
import csv
import glob
import os
import statistics
from datetime import datetime

DATA_DIR = "/home/claude/work/realdata/workingdataset"
ROW_INTERVAL_SECONDS = 10
ROLLING_WINDOW_SECONDS = 15 * 60
ROLLING_WINDOW_ROWS = ROLLING_WINDOW_SECONDS // ROW_INTERVAL_SECONDS  # 90

PREHEATED_LOCATIONS = {"mvan", "tropicana", "eggertsville", "sil"}
NO_PREHEAT_LOCATIONS = {"yatto", "souza"}
PM_SPIKE_ABS_FLOOR_UGM3 = 35.5  # US EPA AQI breakpoint: Moderate -> Unhealthy for Sensitive Groups

GAS_CHANNELS = [("no2", "mics_no2_raw"), ("co", "mics_co_raw"), ("nh3", "mics_nh3_raw")]

ANALYSIS_COLS = [
    "timestamp",
    "pm2_5_corrected_ugm3", "pm1_0_corrected_ugm3", "pm10_corrected_ugm3",
    "pm_correction_ratio", "pm_flag",
    "mics_no2_relative_pct", "mics_co_relative_pct", "mics_nh3_relative_pct",
    "mics_flag",
    "pm25_spike", "no2_spike", "co_spike", "nh3_spike",
    "combustion_fingerprint_candidate",
]

SESSION_LOG_COLS = [
    "location", "run_folder", "n_rows", "duration_min", "preheated",
    "n_pm_saturated", "n_pm_ordering_violations",
    "no2_spike_threshold_pct", "co_spike_threshold_pct", "nh3_spike_threshold_pct",
    "n_pm25_spikes", "n_gas_spikes_any_channel",
    "n_combustion_fingerprint_candidates",
]


def f(row, key):
    v = row.get(key)
    if v is None or v == "":
        return None
    try:
        return float(v)
    except ValueError:
        return None


def correct_pm(row):
    raw25 = f(row, "pms_pm2_5")
    raw1 = f(row, "pms_pm1_0")
    raw10 = f(row, "pms_pm10")
    rh = f(row, "bme280_rh_pct")
    flags = []

    if raw25 is None or rh is None:
        return None, None, None, None, "MISSING_INPUT"

    corrected25 = 0.524 * raw25 - 0.0862 * rh + 5.75
    if corrected25 < 0:
        corrected25 = 0.0
        flags.append("CLAMPED_NEGATIVE")

    ratio = (corrected25 / raw25) if raw25 > 0 else 1.0
    corrected1 = raw1 * ratio if raw1 is not None else None
    corrected10 = raw10 * ratio if raw10 is not None else None

    if raw25 > 500:
        flags.append("SATURATED_UNCERTAIN_MAGNITUDE")

    if corrected1 is not None and corrected10 is not None:
        if not (corrected1 <= corrected25 <= corrected10 + 1e-6):
            flags.append("ORDERING_VIOLATION")

    return corrected25, corrected1, corrected10, ratio, (";".join(flags) if flags else "")


def rolling_baselines(series, exclude_mask=None):
    """series: list of value_or_None in row order, evenly spaced at
    ROW_INTERVAL_SECONDS. Returns list of baseline (or None) per index,
    using a trailing window of ROLLING_WINDOW_ROWS, optionally excluding
    indices flagged True in exclude_mask (same length as series)."""
    n = len(series)
    baselines = [None] * n
    for i in range(n):
        lo = max(0, i - ROLLING_WINDOW_ROWS)
        window_vals = []
        for j in range(lo, i):
            v = series[j]
            if v is None:
                continue
            if exclude_mask is not None and exclude_mask[j]:
                continue
            window_vals.append(v)
        if window_vals:
            baselines[i] = statistics.median(window_vals)
        else:
            baselines[i] = None
    return baselines


def compute_gas_relative(raw_series):
    """Two-pass rolling baseline: pass 1 raw, flag >100% moves as
    provisional spikes, pass 2 excludes those from the trailing window so
    a spike doesn't inflate its own local baseline."""
    n = len(raw_series)
    pass1_baseline = rolling_baselines(raw_series)
    pass1_rel = []
    for i in range(n):
        rv, bl = raw_series[i], pass1_baseline[i]
        if rv is None or bl is None or bl == 0:
            pass1_rel.append(None)
        else:
            pass1_rel.append((rv - bl) / bl * 100)
    provisional_spike = [(r is not None and r > 100) for r in pass1_rel]

    pass2_baseline = rolling_baselines(raw_series, exclude_mask=provisional_spike)
    final_rel = []
    insufficient_history = []
    for i in range(n):
        rv, bl = raw_series[i], pass2_baseline[i]
        lo = max(0, i - ROLLING_WINDOW_ROWS)
        n_avail = sum(1 for j in range(lo, i) if raw_series[j] is not None)
        insufficient_history.append(n_avail < ROLLING_WINDOW_ROWS // 2)
        if rv is None or bl is None or bl == 0:
            final_rel.append(None)
        else:
            final_rel.append((rv - bl) / bl * 100)

    return final_rel, insufficient_history


def process_run(run_dir):
    folder_name = os.path.basename(run_dir.rstrip("/"))
    location = folder_name.split("-run_")[0].lower()
    csv_files = glob.glob(os.path.join(run_dir, "run_*.csv"))
    if not csv_files:
        print(f"WARNING: no run CSV found in {folder_name}, skipping")
        return None
    csv_path = csv_files[0]

    with open(csv_path, newline="") as fh:
        rows = list(csv.DictReader(fh))

    if not rows:
        return {
            "location": location, "run_folder": folder_name, "n_rows": 0,
            "duration_min": 0, "preheated": location in PREHEATED_LOCATIONS,
            "n_pm_saturated": 0, "n_pm_ordering_violations": 0,
            "no2_spike_threshold_pct": "", "co_spike_threshold_pct": "",
            "nh3_spike_threshold_pct": "",
            "n_pm25_spikes": 0, "n_gas_spikes_any_channel": 0,
            "n_combustion_fingerprint_candidates": 0,
        }

    preheated = location in PREHEATED_LOCATIONS
    if location not in PREHEATED_LOCATIONS and location not in NO_PREHEAT_LOCATIONS:
        print(f"WARNING: location '{location}' (folder {folder_name}) not in either "
              f"preheat list -- defaulting to treating as NOT preheated (conservative).")

    dts = [datetime.fromisoformat(r["timestamp"]) for r in rows]
    duration_min = (dts[-1] - dts[0]).total_seconds() / 60.0

    pm_results = [correct_pm(r) for r in rows]
    corrected_pm25_list = [c25 for c25, *_ in pm_results if c25 is not None]
    pm25_median = statistics.median(corrected_pm25_list) if corrected_pm25_list else None
    n_sat = sum(1 for _, _, _, _, fl in pm_results if fl and "SATURATED" in fl)
    n_order_viol = sum(1 for _, _, _, _, fl in pm_results if fl and "ORDERING_VIOLATION" in fl)

    gas_relative = {}
    gas_insuff = {}
    gas_spike_threshold = {}
    for label, ch in GAS_CHANNELS:
        series = [f(r, ch) for r in rows]
        rel, insuff = compute_gas_relative(series)
        gas_relative[label] = rel
        gas_insuff[label] = insuff
        # Per-session statistical threshold: mean + 2*stdev of this run's
        # OWN relative-response distribution, so sessions with very
        # different characteristic noise levels (e.g. SIL never exceeds
        # ~15%, Yatto/Souza swing past 80% on ordinary drift) each get a
        # threshold calibrated to their own behavior -- a fixed cutoff
        # would either never fire on a quiet session or fire on noise in
        # a volatile one. Floored at +25% absolute so a dead-flat session
        # (tiny stdev) doesn't flag trivial wobble as a "spike."
        valid = [v for v in rel if v is not None]
        if len(valid) >= 10:
            mean_v = statistics.mean(valid)
            std_v = statistics.pstdev(valid)
            gas_spike_threshold[label] = max(mean_v + 2 * std_v, 25.0)
        else:
            gas_spike_threshold[label] = 25.0

    out_rows = []
    n_pm25_spikes = 0
    n_gas_spikes = 0
    n_combo = 0

    for i, r in enumerate(rows):
        c25, c1, c10, ratio, pm_flag = pm_results[i]

        gas_flags = []
        if any(gas_insuff[label][i] for label, _ in GAS_CHANNELS):
            gas_flags.append("INSUFFICIENT_BASELINE_HISTORY")
        if not preheated:
            gas_flags.append("NO_PROPER_WARMUP_LOW_CONFIDENCE")

        no2rel = gas_relative["no2"][i]
        corel = gas_relative["co"][i]
        nh3rel = gas_relative["nh3"][i]

        pm_spike = bool(pm25_median and c25 is not None and pm25_median > 0
                        and c25 > 3 * pm25_median and c25 > PM_SPIKE_ABS_FLOOR_UGM3)
        no2_spike = bool(no2rel is not None and no2rel > gas_spike_threshold["no2"])
        co_spike = bool(corel is not None and corel > gas_spike_threshold["co"])
        nh3_spike = bool(nh3rel is not None and nh3rel > gas_spike_threshold["nh3"])
        combo = pm_spike and (no2_spike or co_spike or nh3_spike)

        n_pm25_spikes += int(pm_spike)
        n_gas_spikes += int(no2_spike or co_spike or nh3_spike)
        n_combo += int(combo)

        out_rows.append({
            "timestamp": r["timestamp"],
            "pm2_5_corrected_ugm3": round(c25, 2) if c25 is not None else "",
            "pm1_0_corrected_ugm3": round(c1, 2) if c1 is not None else "",
            "pm10_corrected_ugm3": round(c10, 2) if c10 is not None else "",
            "pm_correction_ratio": round(ratio, 4) if ratio is not None else "",
            "pm_flag": pm_flag or "",
            "mics_no2_relative_pct": round(no2rel, 1) if no2rel is not None else "",
            "mics_co_relative_pct": round(corel, 1) if corel is not None else "",
            "mics_nh3_relative_pct": round(nh3rel, 1) if nh3rel is not None else "",
            "mics_flag": ";".join(gas_flags),
            "pm25_spike": pm_spike, "no2_spike": no2_spike, "co_spike": co_spike,
            "nh3_spike": nh3_spike, "combustion_fingerprint_candidate": combo,
        })

    out_path = os.path.join(run_dir, folder_name + "_analysis.csv")
    with open(out_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=ANALYSIS_COLS)
        w.writeheader()
        w.writerows(out_rows)

    return {
        "location": location, "run_folder": folder_name, "n_rows": len(rows),
        "duration_min": round(duration_min, 1), "preheated": preheated,
        "n_pm_saturated": n_sat, "n_pm_ordering_violations": n_order_viol,
        "no2_spike_threshold_pct": round(gas_spike_threshold["no2"], 1),
        "co_spike_threshold_pct": round(gas_spike_threshold["co"], 1),
        "nh3_spike_threshold_pct": round(gas_spike_threshold["nh3"], 1),
        "n_pm25_spikes": n_pm25_spikes, "n_gas_spikes_any_channel": n_gas_spikes,
        "n_combustion_fingerprint_candidates": n_combo,
    }


def main():
    run_dirs = sorted(d for d in glob.glob(os.path.join(DATA_DIR, "*")) if os.path.isdir(d))
    log_rows = []
    for run_dir in run_dirs:
        result = process_run(run_dir)
        if result:
            log_rows.append(result)

    log_path = os.path.join(DATA_DIR, "_correction_manifest.csv")
    with open(log_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=SESSION_LOG_COLS)
        w.writeheader()
        w.writerows(log_rows)

    print(f"Processed {len(log_rows)} runs.")
    for r in log_rows:
        print(f"  {r['location']:14s} rows={r['n_rows']:4d} dur={r['duration_min']:6.1f}min "
              f"preheat={str(r['preheated']):5s} pm25_spikes={r['n_pm25_spikes']:3d} "
              f"gas_spikes={r['n_gas_spikes_any_channel']:3d} combo={r['n_combustion_fingerprint_candidates']}")
    print(f"Manifest: {log_path}")


if __name__ == "__main__":
    main()
