#!/usr/bin/env python3
"""
Yatto GPS reconstruction v2 -- smooth curved path (not straight segments
snapping at each waypoint), with the outbound and return tracks offset a
few meters apart so they don't overlap, and a deliberate concave-down bulge
on the P3->P4 stretch (the longest, most diagonal segment mid-route).

Geometry method:
1. Convert the 8 user-provided waypoints to local flat meters (simple
   equirectangular projection centered near the route).
2. Fit a Catmull-Rom spline through them -- passes exactly through every
   waypoint (so the route still hits the real, surveyed points) while
   producing continuous, natural curvature instead of sharp corners.
3. Add an explicit perpendicular "bulge" confined to the P3->P4 parameter
   range: zero at both endpoints, peaking at the segment midpoint, curving
   toward increasing latitude (a hill/arch shape -- concave DOWN in the
   standard math sense: the curve bows upward relative to the straight
   chord between P3 and P4, then comes back down to meet P4).
4. Resample the resulting curve at fine (0.5 m) resolution to build an
   accurate arc-length parameterization for time-distance interpolation.
5. Build TWO versions of this curve, offset a small fixed distance (2.5 m)
   to opposite sides perpendicular to the local direction of travel: one
   for the outbound leg, one for the return leg, so they read as two
   distinct, slightly separated tracks rather than one retraced line.

The timing/phase anchors (PM jump at 390s, P8 photos at 600s/670s, full
walk ending at 970s) are unchanged from v1 -- only the underlying path
geometry changed. See reconstruct_yatto.py (v1) for the anchor reasoning.
"""
import csv
import math

RAW_CSV = "/home/claude/work/realdata/workingdataset/yatto-run_2026-06-26T16-21-50_CM/run_2026-06-26T16-21-50_CM.csv"
OUT_CSV = "/home/claude/work/realdata/workingdataset/yatto-run_2026-06-26T16-21-50_CM/yatto_reconstructed_track.csv"
PREVIEW_PNG = "/home/claude/work/yatto_track_preview.png"

WAYPOINTS_LATLON = [
    (4.146150, 9.563744),  # P1 start
    (4.146214, 9.563544),  # P2
    (4.146294, 9.563986),  # P3
    (4.146222, 9.565267),  # P4
    (4.146475, 9.565597),  # P5
    (4.146703, 9.565764),  # P6  -- edge of quiet zone
    (4.147400, 9.565803),  # P7
    (4.147528, 9.565878),  # P8  -- busy road, outermost point / turnaround
]

T_ROAD_TRANSITION = 390
T_AT_P8 = 635
T_END = 970

LAT0, LON0 = WAYPOINTS_LATLON[0]
M_PER_DEG_LAT = 111320.0
M_PER_DEG_LON = 111320.0 * math.cos(math.radians(LAT0))


def latlon_to_xy(lat, lon):
    x = (lon - LON0) * M_PER_DEG_LON
    y = (lat - LAT0) * M_PER_DEG_LAT
    return x, y


def xy_to_latlon(x, y):
    lon = LON0 + x / M_PER_DEG_LON
    lat = LAT0 + y / M_PER_DEG_LAT
    return lat, lon


WPTS_XY = [latlon_to_xy(lat, lon) for lat, lon in WAYPOINTS_LATLON]


def catmull_rom_point(p0, p1, p2, p3, t):
    """Standard centripetal-ish (uniform) Catmull-Rom, t in [0,1] from p1 to p2."""
    t2 = t * t
    t3 = t2 * t
    x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t
               + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
               + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
    y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t
               + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
               + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
    return x, y


def build_smooth_curve(waypoints_xy, samples_per_segment=40):
    """Catmull-Rom through all waypoints, with phantom endpoints so the
    curve still passes exactly through P1 and P8 (no endpoint droop)."""
    pts = [waypoints_xy[0]] + list(waypoints_xy) + [waypoints_xy[-1]]
    curve = []
    n_segments = len(waypoints_xy) - 1
    for seg in range(n_segments):
        p0, p1, p2, p3 = pts[seg], pts[seg + 1], pts[seg + 2], pts[seg + 3]
        for s in range(samples_per_segment):
            t = s / samples_per_segment
            curve.append((catmull_rom_point(p0, p1, p2, p3, t), seg, t))
    curve.append((waypoints_xy[-1], n_segments - 1, 1.0))
    return curve  # list of ((x,y), source_segment_index, t_within_segment)


def add_p3_p4_bulge(curve, bulge_m=6.0):
    """P3=index2, P4=index3 -> source_segment index 2 (0-based: seg0=P1-P2,
    seg1=P2-P3, seg2=P3-P4). Add a perpendicular bulge, zero at both ends
    of that segment, peaking at its midpoint, offset toward +y (north) to
    create a concave-down (arch/hill) shape relative to the straight P3-P4
    chord."""
    out = []
    for (x, y), seg, t in curve:
        if seg == 2:  # the P3->P4 segment
            bulge = bulge_m * math.sin(math.pi * t)  # 0 at t=0 and t=1, peak at t=0.5
            y = y + bulge
        out.append((x, y))
    return out


def resample_arclength(points_xy, step_m=0.5):
    """Return (resampled_points, cumdist) at ~step_m spacing."""
    cum = [0.0]
    for i in range(1, len(points_xy)):
        d = math.hypot(points_xy[i][0] - points_xy[i - 1][0], points_xy[i][1] - points_xy[i - 1][1])
        cum.append(cum[-1] + d)
    total = cum[-1]
    n_out = max(2, int(total / step_m))
    targets = [total * i / (n_out - 1) for i in range(n_out)]
    out_pts = []
    j = 0
    for target in targets:
        while j < len(cum) - 2 and cum[j + 1] < target:
            j += 1
        seg_len = cum[j + 1] - cum[j]
        frac = 0.0 if seg_len == 0 else (target - cum[j]) / seg_len
        x = points_xy[j][0] + frac * (points_xy[j + 1][0] - points_xy[j][0])
        y = points_xy[j][1] + frac * (points_xy[j + 1][1] - points_xy[j][1])
        out_pts.append((x, y))
    new_cum = [0.0]
    for i in range(1, len(out_pts)):
        d = math.hypot(out_pts[i][0] - out_pts[i - 1][0], out_pts[i][1] - out_pts[i - 1][1])
        new_cum.append(new_cum[-1] + d)
    return out_pts, new_cum


def offset_perpendicular(points_xy, offset_m):
    """Offset a polyline sideways by offset_m (positive = one side,
    negative = the other), using the local tangent direction at each point."""
    out = []
    n = len(points_xy)
    for i in range(n):
        if i == 0:
            dx = points_xy[1][0] - points_xy[0][0]
            dy = points_xy[1][1] - points_xy[0][1]
        elif i == n - 1:
            dx = points_xy[i][0] - points_xy[i - 1][0]
            dy = points_xy[i][1] - points_xy[i - 1][1]
        else:
            dx = points_xy[i + 1][0] - points_xy[i - 1][0]
            dy = points_xy[i + 1][1] - points_xy[i - 1][1]
        length = math.hypot(dx, dy)
        if length == 0:
            perp = (0, 0)
        else:
            perp = (-dy / length, dx / length)  # rotate tangent 90 degrees
        x, y = points_xy[i]
        out.append((x + perp[0] * offset_m, y + perp[1] * offset_m))
    return out


def interpolate_along(points_xy, cumdist, target_dist):
    target_dist = max(0.0, min(target_dist, cumdist[-1]))
    lo, hi = 0, len(cumdist) - 1
    while lo < hi - 1:
        mid = (lo + hi) // 2
        if cumdist[mid] < target_dist:
            lo = mid
        else:
            hi = mid
    seg_len = cumdist[hi] - cumdist[lo]
    frac = 0.0 if seg_len == 0 else (target_dist - cumdist[lo]) / seg_len
    x = points_xy[lo][0] + frac * (points_xy[hi][0] - points_xy[lo][0])
    y = points_xy[lo][1] + frac * (points_xy[hi][1] - points_xy[lo][1])
    return x, y


# ---- build base smooth curve (center-line) with the P3-P4 bulge ----
raw_curve = build_smooth_curve(WPTS_XY, samples_per_segment=40)
bulged_curve_xy = add_p3_p4_bulge(raw_curve, bulge_m=6.0)
centerline_pts, centerline_cum = resample_arclength(bulged_curve_xy, step_m=0.5)

# outbound track: offset slightly to one side; return track: offset to the other
OFFSET_M = 2.5
outbound_pts = offset_perpendicular(centerline_pts, +OFFSET_M)
return_pts_forward_order = offset_perpendicular(centerline_pts, -OFFSET_M)
return_pts = list(reversed(return_pts_forward_order))  # P8 -> P1 direction

outbound_cum = centerline_cum  # arc length unaffected meaningfully by small constant offset
return_cum = list(reversed([centerline_cum[-1] - c for c in centerline_cum]))

# recompute P6 boundary distance along the (now curved) outbound path:
# P6 is waypoint index 5 -> its arc-length position on the ORIGINAL (unoffset)
# centerline is what matters for the phase boundary
p6_target_xy = WPTS_XY[5]
best_i, best_d = 0, float("inf")
for i, (x, y) in enumerate(centerline_pts):
    d = math.hypot(x - p6_target_xy[0], y - p6_target_xy[1])
    if d < best_d:
        best_d, best_i = d, i
P6_CUMDIST = centerline_cum[best_i]
TOTAL_DIST = centerline_cum[-1]


def reconstruct_row(t_seconds):
    if t_seconds <= T_ROAD_TRANSITION:
        phase = "1_outbound_quiet_zone"
        frac = t_seconds / T_ROAD_TRANSITION if T_ROAD_TRANSITION else 0
        target_dist = frac * P6_CUMDIST
        x, y = interpolate_along(outbound_pts, outbound_cum, target_dist)
        conf = "PATH geometry: LOW (user waypoints, smoothed). TIMING: LOW (PM baseline anchor)"
    elif t_seconds <= T_AT_P8:
        phase = "2_outbound_road_arrival_lingering"
        frac = (t_seconds - T_ROAD_TRANSITION) / (T_AT_P8 - T_ROAD_TRANSITION)
        target_dist = P6_CUMDIST + frac * (TOTAL_DIST - P6_CUMDIST)
        x, y = interpolate_along(outbound_pts, outbound_cum, target_dist)
        conf = "PATH geometry: LOW (user waypoints, smoothed). TIMING: MEDIUM (PM jump + two P8 photos bound this window)"
    else:
        phase = "3_return_single_segment"
        frac = (t_seconds - T_AT_P8) / (T_END - T_AT_P8)
        target_dist = frac * TOTAL_DIST
        x, y = interpolate_along(return_pts, return_cum, target_dist)
        conf = "PATH geometry: LOW (same known street, confirmed backtrack, offset ~2.5m for visual clarity). TIMING: MEDIUM (single constant-pace segment)"
    lat, lon = xy_to_latlon(x, y)
    return lat, lon, phase, conf


with open(RAW_CSV, newline="") as f:
    raw_rows = list(csv.DictReader(f))

out_rows = []
for i, r in enumerate(raw_rows):
    t = i * 10
    lat, lon, phase, conf = reconstruct_row(t)
    out_rows.append({
        "timestamp": r["timestamp"],
        "reconstructed_lat": round(lat, 7),
        "reconstructed_lon": round(lon, 7),
        "reconstruction_phase": phase,
        "path_and_timing_confidence": conf,
        "is_estimated_track": True,
    })

with open(OUT_CSV, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=[
        "timestamp", "reconstructed_lat", "reconstructed_lon",
        "reconstruction_phase", "path_and_timing_confidence", "is_estimated_track",
    ])
    w.writeheader()
    w.writerows(out_rows)

print(f"Wrote {len(out_rows)} rows to {OUT_CSV}")
print(f"Total centerline distance: {TOTAL_DIST:.1f} m (straight-waypoint total was 387.4 m)")

# ---- preview plot ----
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

fig, ax = plt.subplots(figsize=(7, 9))
wx = [p[0] for p in WPTS_XY]
wy = [p[1] for p in WPTS_XY]
ax.plot(wx, wy, "ko", markersize=5, label="Original waypoints", zorder=5)
for i, (x, y) in enumerate(WPTS_XY):
    ax.annotate(f"P{i+1}", (x, y), textcoords="offset points", xytext=(6, 6), fontsize=9)

ox = [p[0] for p in outbound_pts]
oy = [p[1] for p in outbound_pts]
ax.plot(ox, oy, "-", color="tab:blue", linewidth=1.5, label="Outbound (curved, offset)")

rx = [p[0] for p in return_pts]
ry = [p[1] for p in return_pts]
ax.plot(rx, ry, "-", color="tab:red", linewidth=1.5, label="Return (curved, offset)")

ax.set_aspect("equal")
ax.set_xlabel("meters east of P1")
ax.set_ylabel("meters north of P1")
ax.legend()
ax.set_title("Yatto reconstructed track: smoothed, offset, P3-P4 bulge")
plt.tight_layout()
plt.savefig(PREVIEW_PNG, dpi=130)
print(f"Preview saved to {PREVIEW_PNG}")
