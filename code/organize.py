#!/usr/bin/env python3
"""
HATMOSPHERE data organizer + timestamp corrector.

Rules:
- Every CSV row and every photo's original timestamp was recorded on a
  Raspberry Pi system clock that was stuck on Buffalo/Eastern time.
- If a (raw) timestamp is BEFORE 2026-07-10, it is actually Cameroon local
  time recorded incorrectly -> add +5 hours to get true local time.
- If a (raw) timestamp is ON/AFTER 2026-07-10, the clock had already been
  fixed (or it's genuine Buffalo data) -> no correction.
- Some CSVs have trailing rows corrupted to null bytes (SD card / power-loss
  artifact) -> strip those before parsing.
- Every photo gets rotated 180 degrees (camera was mounted upside down).
- Each CSV run gets its own folder containing the corrected CSV (renamed to
  its corrected start time) and a photos/ subfolder with that run's photos,
  matched via the photo_file column, rotated, and renamed to their
  corrected timestamp.
- Orphan photos (not referenced by any surviving CSV row, likely because
  their row was in the corrupted tail) are matched back to a run if their
  corrected timestamp falls inside that run's corrected time range.
  Otherwise they go to _unmatched_photos/.
- Nothing is silently overwritten: original raw timestamp is preserved in
  a new `timestamp_raw_buffalo_clock` column, and original filenames are
  preserved in a manifest.
"""
import csv
import glob
import os
import shutil
from datetime import datetime, timedelta
from PIL import Image

RAW_DIR = "/home/claude/work/raw/hat_data"
PHOTOS_DIR = os.path.join(RAW_DIR, "photos")
OUT_DIR = "/home/claude/work/organized"
CUTOFF = datetime(2026, 7, 10)
OFFSET = timedelta(hours=5)

HEADER_COLS = [
    "timestamp", "scd41_co2_ppm", "scd41_temp_c", "scd41_rh_pct",
    "bme280_temp_c", "bme280_rh_pct", "bme280_pressure_hpa",
    "ltr390_uv_raw", "ltr390_uvi", "ltr390_light_lux",
    "mics_no2_volt", "mics_no2_raw", "mics_co_volt", "mics_co_raw",
    "mics_nh3_volt", "mics_nh3_raw", "pms_pm1_0", "pms_pm2_5", "pms_pm10",
    "gps_fix", "gps_lat", "gps_lon", "gps_alt_m", "gps_sats",
    "mic_rms", "mic_dbfs", "photo_file", "warmed_up",
    "health_scd41", "health_bme280", "health_ltr390", "health_ads1115",
    "health_pms5003", "health_gps", "health_mic",
]
OUT_HEADER = HEADER_COLS + ["timestamp_raw_buffalo_clock"]


def correct_dt(raw_dt):
    """Apply the July-10 cutoff correction to a raw datetime."""
    if raw_dt < CUTOFF:
        return raw_dt + OFFSET, True
    return raw_dt, False


def parse_ts(s):
    return datetime.fromisoformat(s.strip())


def clean_rows(fpath):
    """Read a CSV, strip null-byte-padding tail and any genuinely truncated
    mid-write row (wrong column count, e.g. process killed mid-line), return
    (rows, n_dropped)."""
    with open(fpath, "rb") as f:
        raw = f.read()
    text = raw.replace(b"\x00", b"").decode("utf-8", errors="replace")
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return [], 0
    header = next(csv.reader([lines[0]]))
    n_cols = len(header)
    body_reader = csv.reader(lines[1:])
    rows = []
    n_bad = 0
    for raw_row in body_reader:
        if len(raw_row) != n_cols:
            # genuinely truncated mid-write row -- drop, don't guess values
            n_bad += 1
            continue
        r = dict(zip(header, raw_row))
        ts = r.get("timestamp")
        if not ts:
            n_bad += 1
            continue
        try:
            parse_ts(ts)
        except ValueError:
            n_bad += 1
            continue
        rows.append(r)
    return rows, n_bad


def photo_filename_from_dt(dt):
    return f"photo_{dt.strftime('%Y-%m-%dT%H-%M-%S')}.jpg"


def parse_photo_filename(fname):
    # photo_2026-06-21T18-55-41.jpg
    core = fname[len("photo_"):-len(".jpg")]
    date_part, time_part = core.split("T")
    time_part = time_part.replace("-", ":")
    return datetime.fromisoformat(f"{date_part}T{time_part}")


def run_folder_name(dt, corrected):
    tag = "CM" if corrected else "raw"
    return f"run_{dt.strftime('%Y-%m-%dT%H-%M-%S')}_{tag}"


CORRUPTED_PHOTOS = []  # (src_name, dst_path, size_bytes)


def rotate_and_copy_photo(src_path, dst_path):
    """Rotate 180 and save. If the source is corrupted (e.g. 0-byte from a
    power-loss SD-card artifact), copy it through as-is and log it rather
    than crashing or silently dropping it."""
    try:
        with Image.open(src_path) as img:
            rotated = img.rotate(180)
            rotated.save(dst_path, quality=95)
        return True
    except Exception:
        shutil.copy2(src_path, dst_path)
        CORRUPTED_PHOTOS.append((os.path.basename(src_path), dst_path, os.path.getsize(src_path)))
        return False


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    unmatched_dir = os.path.join(OUT_DIR, "_unmatched_photos")
    os.makedirs(unmatched_dir, exist_ok=True)

    csv_files = sorted(glob.glob(os.path.join(RAW_DIR, "hatlog_*.csv")))
    all_photo_files = set(
        os.path.basename(p) for p in glob.glob(os.path.join(PHOTOS_DIR, "*.jpg"))
    )

    manifest_rows = []
    referenced_photos = set()
    run_windows = []  # (run_folder_path, start_corrected_dt, end_corrected_dt)

    # ---- Pass 1: process each CSV, write corrected CSV, copy its photos ----
    for csv_path in csv_files:
        orig_name = os.path.basename(csv_path)
        rows, n_bad = clean_rows(csv_path)

        if not rows:
            # No usable data rows -- derive a name from the filename's own
            # embedded timestamp so it still gets a sensible, correctable name.
            try:
                stamp = orig_name.replace("hatlog_", "").replace(".csv", "")
                raw_dt = datetime.strptime(stamp, "%Y%m%d_%H%M%S")
                corrected_dt, was_corrected = correct_dt(raw_dt)
            except ValueError:
                corrected_dt, was_corrected = None, False
            folder = run_folder_name(corrected_dt, was_corrected) if corrected_dt else f"run_UNKNOWN_{orig_name}"
            run_dir = os.path.join(OUT_DIR, folder)
            os.makedirs(run_dir, exist_ok=True)
            os.makedirs(os.path.join(run_dir, "photos"), exist_ok=True)
            out_csv = os.path.join(run_dir, folder + ".csv")
            with open(out_csv, "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=OUT_HEADER)
                w.writeheader()
            manifest_rows.append({
                "original_csv": orig_name, "run_folder": folder,
                "n_rows": 0, "n_corrupted_rows_stripped": n_bad,
                "correction_applied": was_corrected,
                "start_corrected": "", "end_corrected": "",
                "n_photos_matched": 0, "note": "EMPTY - no usable data rows",
            })
            continue

        # Determine correction from first row, apply per-row for safety.
        out_rows = []
        photo_map = {}  # original photo_file value -> corrected filename
        first_corr_dt = None
        last_corr_dt = None
        for r in rows:
            raw_dt = parse_ts(r["timestamp"])
            corr_dt, was_corrected = correct_dt(raw_dt)
            if first_corr_dt is None:
                first_corr_dt = corr_dt
            last_corr_dt = corr_dt

            new_row = {col: r.get(col, "") for col in HEADER_COLS}
            new_row["timestamp"] = corr_dt.isoformat()
            new_row["timestamp_raw_buffalo_clock"] = r["timestamp"]

            pf = (r.get("photo_file") or "").strip()
            if pf:
                referenced_photos.add(pf)
                new_pf = photo_filename_from_dt(corr_dt)
                new_row["photo_file"] = new_pf
                photo_map[pf] = new_pf
            out_rows.append(new_row)

        folder = run_folder_name(first_corr_dt, was_corrected)
        run_dir = os.path.join(OUT_DIR, folder)
        photos_out = os.path.join(run_dir, "photos")
        os.makedirs(photos_out, exist_ok=True)

        out_csv = os.path.join(run_dir, folder + ".csv")
        with open(out_csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=OUT_HEADER)
            w.writeheader()
            w.writerows(out_rows)

        n_matched = 0
        for orig_pf, new_pf in photo_map.items():
            src = os.path.join(PHOTOS_DIR, orig_pf)
            if os.path.exists(src):
                rotate_and_copy_photo(src, os.path.join(photos_out, new_pf))
                n_matched += 1

        run_windows.append((run_dir, photos_out, first_corr_dt, last_corr_dt))

        manifest_rows.append({
            "original_csv": orig_name, "run_folder": folder,
            "n_rows": len(rows), "n_corrupted_rows_stripped": n_bad,
            "correction_applied": was_corrected,
            "start_corrected": first_corr_dt.isoformat(),
            "end_corrected": last_corr_dt.isoformat(),
            "n_photos_matched": n_matched, "note": "",
        })

    # ---- Pass 2: handle orphan photos (not referenced by any CSV row) ----
    orphans = sorted(all_photo_files - referenced_photos)
    n_orphan_matched = 0
    n_orphan_unmatched = 0
    for orphan in orphans:
        try:
            raw_dt = parse_photo_filename(orphan)
        except Exception:
            shutil.copy2(os.path.join(PHOTOS_DIR, orphan), os.path.join(unmatched_dir, orphan))
            n_orphan_unmatched += 1
            continue
        corr_dt, _ = correct_dt(raw_dt)
        placed = False
        for run_dir, photos_out, start_dt, end_dt in run_windows:
            if start_dt <= corr_dt <= end_dt:
                new_name = photo_filename_from_dt(corr_dt)
                rotate_and_copy_photo(
                    os.path.join(PHOTOS_DIR, orphan),
                    os.path.join(photos_out, new_name.replace(".jpg", "_orphanmatch.jpg")),
                )
                placed = True
                n_orphan_matched += 1
                break
        if not placed:
            new_name = photo_filename_from_dt(corr_dt)
            rotate_and_copy_photo(
                os.path.join(PHOTOS_DIR, orphan),
                os.path.join(unmatched_dir, new_name),
            )
            n_orphan_unmatched += 1

    # ---- Manifest ----
    manifest_path = os.path.join(OUT_DIR, "_manifest.csv")
    with open(manifest_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=[
            "original_csv", "run_folder", "n_rows", "n_corrupted_rows_stripped",
            "correction_applied", "start_corrected", "end_corrected",
            "n_photos_matched", "note",
        ])
        w.writeheader()
        w.writerows(manifest_rows)

    print(f"Processed {len(csv_files)} CSV files -> {len(run_windows)} runs with data, "
          f"{sum(1 for m in manifest_rows if m['n_rows']==0)} empty.")
    print(f"Total photos: {len(all_photo_files)}, referenced-and-matched: "
          f"{sum(m['n_photos_matched'] for m in manifest_rows)}, "
          f"orphans matched to a run: {n_orphan_matched}, "
          f"orphans unmatched: {n_orphan_unmatched}")
    print(f"Manifest: {manifest_path}")

    if CORRUPTED_PHOTOS:
        corrupt_log = os.path.join(OUT_DIR, "_corrupted_photos.csv")
        with open(corrupt_log, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["original_photo", "copied_to", "size_bytes"])
            w.writerows(CORRUPTED_PHOTOS)
        print(f"WARNING: {len(CORRUPTED_PHOTOS)} photos were corrupted (0-byte, "
              f"same power-loss pattern as the null-byte CSV rows) and could not "
              f"be rotated -- copied through as-is. See {corrupt_log}")

    if CORRUPTED_PHOTOS:
        corrupt_log = os.path.join(OUT_DIR, "_corrupted_photos.csv")
        with open(corrupt_log, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["original_photo", "copied_to", "size_bytes"])
            w.writerows(CORRUPTED_PHOTOS)
        print(f"WARNING: {len(CORRUPTED_PHOTOS)} photos were corrupted (0-byte, "
              f"same power-loss pattern as the null-byte CSV rows) and could not "
              f"be rotated -- copied through as-is. See {corrupt_log}")


if __name__ == "__main__":
    main()
